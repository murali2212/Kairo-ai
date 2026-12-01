"""``extend.install_repo`` / ``extend.remove``: execute plans, with rollback.

The installer runs exactly the steps of the :class:`InstallPlan` the owner
confirmed (Guardian gives ``extend.install_repo`` L2). Every change is
journaled; if any step fails, the journal is unwound in reverse and a previous
version (on upgrade) is put back, so a failed install leaves no trace except
its redacted log in ``extensions/.logs``.
"""

from __future__ import annotations

import shutil
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from kairo.extend.fetch import SourceFetcher
from kairo.extend.github import FetchError
from kairo.extend.inspector import Inspection, Inspector
from kairo.extend.mcp_bridge import McpVerifyError, list_server_tools
from kairo.extend.registrations import (
    RegistrationError,
    install_skills,
    register_mcp,
    unregister_mcp,
)
from kairo.extend.runner import CommandRunner, redact
from kairo.extend.store import (
    SCHEMA,
    ExtendPaths,
    extension_lock,
    read_record,
    write_json_atomic,
)
from kairo.extend.types import ExtensionCapabilities, InstallPlan, StepKind
from kairo.extend.urls import RepoRef

INSTALL_STEP_TIMEOUT_S = 900.0


class InstallError(RuntimeError):
    """A plan step failed; the install was rolled back."""


@dataclass(slots=True)
class InstallOutcome:
    ok: bool
    name: str
    message: str  # short, spoken
    plan: InstallPlan | None = None
    record: dict[str, Any] | None = None
    capabilities: ExtensionCapabilities | None = None
    previous: dict[str, Any] | None = None  # record replaced by this install
    warnings: list[str] = field(default_factory=list)
    log_path: str = ""
    already_installed: bool = False
    error: str = ""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _within(path: Path, *roots: Path) -> bool:
    resolved = path.resolve()
    return any(
        resolved.is_relative_to(r.resolve()) and resolved != r.resolve() for r in roots
    )


def describe(caps: ExtensionCapabilities) -> str:
    """Spoken summary of what Kairo can now do with an extension."""
    parts = []
    names = [t.name for t in caps.mcp_tools]
    if names:
        shown = ", ".join(names[:3]) + (" and more" if len(names) > 3 else "")
        parts.append(f"{len(names)} new tool{'s' if len(names) != 1 else ''}: {shown}")
    if caps.skills:
        parts.append(
            f"{len(caps.skills)} skill{'s' if len(caps.skills) != 1 else ''}: "
            + ", ".join(caps.skills[:3])
        )
    if caps.commands:
        parts.append("the command " + ", ".join(caps.commands[:3]))
    if not parts:
        return f"{caps.name} is installed."
    return f"{caps.name} is installed. I can now use " + "; ".join(parts) + "."


class _Journal:
    def __init__(self) -> None:
        self._undo: list[Callable[[], None]] = []

    def add(self, fn: Callable[[], None]) -> None:
        self._undo.append(fn)

    def unwind(self) -> list[str]:
        errors = []
        for fn in reversed(self._undo):
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 - keep unwinding
                errors.append(str(exc))
        self._undo.clear()
        return errors


class Installer:
    def __init__(
        self,
        paths: ExtendPaths,
        inspector: Inspector,
        fetcher: SourceFetcher,
        runner: CommandRunner,
        *,
        lock_timeout: float = 600.0,
        step_timeout: float = INSTALL_STEP_TIMEOUT_S,
    ) -> None:
        self.paths = paths
        self.inspector = inspector
        self.fetcher = fetcher
        self.runner = runner
        self.lock_timeout = lock_timeout
        self.step_timeout = step_timeout

    # ---------------------------------------------------------------- install
    def install(
        self,
        url: str,
        *,
        allow_scripts: bool = False,
        name: str = "",
        commit: str = "",
        force: bool = False,
    ) -> InstallOutcome:
        insp = self.inspector.inspect(
            url, allow_scripts=allow_scripts, name=name, commit=commit
        )
        if commit and insp.source.commit != commit:
            return InstallOutcome(
                False,
                insp.plan.name,
                "The repository changed since I inspected it. Please check it again.",
                plan=insp.plan,
                error="commit mismatch",
            )
        return self.install_inspection(insp, url=url, force=force)

    def reinstall(self, record: dict[str, Any]) -> InstallOutcome:
        """Reinstall a removed extension from the cached snapshot of its commit."""
        src = record.get("source", {})
        ref = self.inspector.parse(src.get("url", ""))
        source = self.fetcher.cached(ref, record.get("commit", ""))
        if source is None:
            return InstallOutcome(
                False,
                record.get("name", ""),
                "I can't restore it: its downloaded copy is gone.",
                error="no cache",
            )
        insp = self.inspector.inspect_source(
            ref,
            source,
            allow_scripts=bool(record.get("allow_scripts")),
            name=record.get("name", ""),
        )
        return self.install_inspection(insp, url=src.get("url", ""), force=True)

    def install_inspection(
        self, insp: Inspection, *, url: str, force: bool = False
    ) -> InstallOutcome:
        plan = insp.plan
        if not plan.installable:
            return InstallOutcome(
                False,
                plan.name,
                f"I can't install it. {plan.blocked_reason}",
                plan=plan,
                error=plan.blocked_reason,
            )
        with extension_lock(self.paths, plan.name, self.lock_timeout):
            existing = read_record(self.paths, plan.name)
            if (
                existing
                and not force
                and existing.get("commit") == plan.commit
                and bool(existing.get("allow_scripts")) == plan.allow_scripts
                and existing.get("source", {}).get("canonical") == insp.ref.canonical
            ):
                caps = ExtensionCapabilities.from_dict(
                    existing.get("capabilities", {"name": plan.name})
                )
                return InstallOutcome(
                    True,
                    plan.name,
                    f"{plan.name} is already installed and up to date.",
                    plan=plan,
                    record=existing,
                    capabilities=caps,
                    already_installed=True,
                )
            return self._install_locked(insp, url, existing)

    def _install_locked(
        self, insp: Inspection, url: str, existing: dict[str, Any] | None
    ) -> InstallOutcome:
        plan = insp.plan
        self.paths.logs.mkdir(parents=True, exist_ok=True)
        log_path = self.paths.logs / f"{plan.name}-{int(time.time() * 1000)}.log"
        journal = _Journal()
        warnings = list(plan.warnings)
        backup = None
        try:
            if existing is not None:
                backup = self._stash(existing, journal)
            caps, regs = self._execute(insp, journal, log_path, warnings)
            record = self._record(insp, url, caps, regs, existing, log_path)
            write_json_atomic(Path(plan.target_dir) / "extension.json", record)
        except (
            InstallError,
            RegistrationError,
            McpVerifyError,
            FetchError,
            OSError,
        ) as exc:
            reason = redact(str(exc))
            self._log(log_path, f"FAILED: {reason}\nrolling back")
            errors = journal.unwind()
            if errors:
                self._log(log_path, "rollback errors: " + "; ".join(errors))
            return InstallOutcome(
                False,
                plan.name,
                f"Installing {plan.name} failed, so I undid it. {reason}",
                plan=plan,
                warnings=warnings,
                log_path=str(log_path),
                error=reason,
            )
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
        return InstallOutcome(
            True,
            plan.name,
            "Done. " + describe(caps),
            plan=plan,
            record=record,
            capabilities=caps,
            previous=existing,
            warnings=warnings,
            log_path=str(log_path),
        )

    def _log(self, path: Path, text: str) -> None:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(redact(text) + "\n")

    def _stash(self, existing: dict[str, Any], journal: _Journal) -> Path:
        """Move the current install aside; restore it if the new one fails."""
        name = existing["name"]
        backup = self.paths.trash / f"{name}-{uuid.uuid4().hex[:8]}"
        backup.mkdir(parents=True)
        moved: list[tuple[Path, Path]] = []
        for i, raw in enumerate(existing.get("installed_paths", [])):
            path = Path(raw)
            if path.exists() and _within(
                path, self.paths.extensions, self.paths.skills_root()
            ):
                dest = backup / str(i)
                shutil.move(str(path), str(dest))
                moved.append((dest, path))
        servers = [
            r["detail"]
            for r in existing.get("registrations", [])
            if r["kind"] == "mcp_server"
        ]
        unregister_mcp(self.paths, name)

        def restore() -> None:
            for dest, original in moved:
                if original.exists():
                    shutil.rmtree(original, ignore_errors=True)
                original.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dest), str(original))
            for server in servers:
                register_mcp(self.paths, name, _server_entry(server))
            shutil.rmtree(backup, ignore_errors=True)

        journal.add(restore)
        return backup

    def _run(self, step_argv: list[str], cwd: str, log_path: Path, what: str) -> None:
        self._log(log_path, "$ " + " ".join(step_argv))
        res = self.runner.run(
            step_argv, cwd=Path(cwd) if cwd else None, timeout=self.step_timeout
        )
        self._log(log_path, res.stdout + res.stderr)
        if not res.ok:
            raise InstallError(f"{what} failed: {res.summary(300)}")

    def _execute(
        self, insp: Inspection, journal: _Journal, log_path: Path, warnings: list[str]
    ) -> tuple[ExtensionCapabilities, list[dict[str, Any]]]:
        plan = insp.plan
        target = Path(plan.target_dir)
        caps = ExtensionCapabilities(name=plan.name)
        regs: list[dict[str, Any]] = []
        for step in plan.steps:
            self._log(log_path, f"# {step.kind.value}: {step.description}")
            if step.kind == StepKind.COPY_SOURCE:
                if target.exists():
                    shutil.rmtree(target)
                journal.add(lambda: shutil.rmtree(target, ignore_errors=True))
                target.mkdir(parents=True)
                shutil.copytree(
                    insp.tree,
                    step.data["to"],
                    symlinks=False,
                    ignore=shutil.ignore_patterns(".git"),
                )
            elif step.kind in (
                StepKind.CREATE_VENV,
                StepKind.PIP_INSTALL,
                StepKind.NPM_INSTALL,
            ):
                self._run(step.argv, step.cwd, log_path, step.description.rstrip("."))
            elif step.kind == StepKind.INSTALL_SKILLS:
                root = Path(step.data["target_root"])
                journal.add(lambda root=root: shutil.rmtree(root, ignore_errors=True))
                installed, notes = install_skills(
                    insp.tree,
                    step.data["skills"],
                    root,
                    with_scripts=bool(step.data.get("with_scripts")),
                )
                warnings.extend(notes)
                caps.skills = installed
                for skill in installed:
                    regs.append(
                        {"kind": "skill", "name": skill, "detail": {"root": str(root)}}
                    )
            elif step.kind == StepKind.REGISTER_COMMANDS:
                for cmd, argv in step.data["commands"].items():
                    exe = Path(argv[0])
                    if exe.is_absolute() and not exe.exists():
                        raise InstallError(f"the command {cmd} was not created")
                    if len(argv) > 1 and not Path(argv[-1]).exists():
                        raise InstallError(
                            f"the command {cmd} points at a missing file"
                        )
                caps.commands = list(step.data["commands"])
                caps.tools.append(step.data["tool"])
                regs.append(
                    {
                        "kind": "command",
                        "name": step.data["tool"],
                        "detail": {"commands": step.data["commands"]},
                    }
                )
            elif step.kind == StepKind.REGISTER_MCP:
                server = step.data["server"]
                undo = register_mcp(self.paths, plan.name, server)
                journal.add(lambda: unregister_mcp(self.paths, plan.name))
                caps.mcp_server = server["name"]
                regs.append(
                    {
                        "kind": "mcp_server",
                        "name": server["name"],
                        "detail": {**server, "config": undo},
                    }
                )
            elif step.kind == StepKind.VERIFY_MCP:
                server = next(r["detail"] for r in regs if r["kind"] == "mcp_server")
                self._log(
                    log_path, "$ " + " ".join([server["command"], *server["args"]])
                )
                caps.mcp_tools = list_server_tools(
                    _server_entry(server),
                    timeout=float(step.data.get("timeout", 20.0)),
                    cwd=target,
                )
                self._log(
                    log_path, "tools: " + ", ".join(t.name for t in caps.mcp_tools)
                )
                caps.tools += [f"ext.{plan.name}.{t.name}" for t in caps.mcp_tools]
        if not regs:
            raise InstallError("nothing usable was installed")
        return caps, regs

    def _record(
        self,
        insp: Inspection,
        url: str,
        caps: ExtensionCapabilities,
        regs: list[dict[str, Any]],
        existing: dict[str, Any] | None,
        log_path: Path,
    ) -> dict[str, Any]:
        ref: RepoRef = insp.ref
        plan, report = insp.plan, insp.report
        paths = [plan.target_dir]
        paths += sorted({r["detail"]["root"] for r in regs if r["kind"] == "skill"})
        now = _now()
        return {
            "schema": SCHEMA,
            "name": plan.name,
            "source": {
                "url": url,
                "clone_url": ref.clone_url,
                "canonical": ref.canonical,
                "host": ref.host,
                "owner": ref.owner,
                "repo": ref.repo,
                "ref": ref.ref,
                "subdir": ref.subdir,
            },
            "commit": plan.commit,
            "license": report.license,
            "kinds": [k.value for k in report.kinds],
            "flags": [f.code for f in report.flags],
            "allow_scripts": plan.allow_scripts,
            "plan": plan.to_dict(),
            "installed_paths": paths,
            "registrations": regs,
            "capabilities": caps.to_dict(),
            "installed_at": (existing or {}).get("installed_at", now),
            "updated_at": now,
            "log": str(log_path),
        }

    # ----------------------------------------------------------------- remove
    def remove(self, name: str) -> dict[str, Any]:
        """Uninstall *name* exactly. Returns the removed record."""
        with extension_lock(self.paths, name, self.lock_timeout):
            record = read_record(self.paths, name)
            if record is None:
                raise InstallError(f"No extension called {name} is installed")
            unregister_mcp(self.paths, name)
            roots = (self.paths.extensions, self.paths.skills_root())
            for raw in record.get("installed_paths", []):
                path = Path(raw)
                if _within(path, *roots):
                    shutil.rmtree(path, ignore_errors=True)
            return record


def _server_entry(detail: dict[str, Any]) -> dict[str, Any]:
    return {k: detail[k] for k in ("name", "command", "args") if k in detail}


__all__ = ["InstallError", "InstallOutcome", "Installer", "describe"]
