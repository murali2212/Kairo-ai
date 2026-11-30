"""ToolProviders: the ``extend.*`` tools and the tools extensions add (``ext.*``).

Risk handling for the executor and Guardian:

* ``extend.inspect_repo`` and ``extend.list`` are L0; ``extend.install_repo``
  and ``extend.remove`` are L2 (catalog), so they are confirmed first.
* Every ``ext.<name>.run`` (installed CLI wrapper) and ``ext.<name>.<tool>``
  (installed MCP tool) is **always L2**: it runs downloaded code. Their specs
  say L2 and, being outside ``TOOL_CATALOG``, ``default_risk`` is L2 too.
  Their output is untrusted external content (taint it).
"""

from __future__ import annotations

import asyncio
import logging
import shlex
import time
from typing import Any, Callable, Mapping, Sequence

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    UNDO_ARG,
    Action,
    ActionResult,
    ActionSpec,
    RiskLevel,
    UndoToken,
)
from kairo.extend.installer import Installer, InstallError, InstallOutcome
from kairo.extend.mcp_bridge import McpVerifyError, open_client
from kairo.extend.runner import CommandRunner
from kairo.extend.store import ExtendPaths, LockBusy, list_records, read_record
from kairo.extend.types import ExtensionCapabilities
from kairo.extend.urls import RepoUrlError, slugify

logger = logging.getLogger(__name__)
EXTEND_TOOLS = (
    "extend.inspect_repo",
    "extend.install_repo",
    "extend.list",
    "extend.remove",
)
CHANGED_TOPIC = "extend.changed"
RUN_TIMEOUT_S = 120.0
MAX_RUN_TIMEOUT_S = 900.0
Publish = Callable[[str, Mapping[str, Any]], Any]


def _flag(args: Mapping[str, Any], key: str) -> bool:
    value = args.get(key, False)
    return value is True or str(value).lower() in {"true", "yes", "1"}


def capabilities_from_records(paths: ExtendPaths) -> list[ExtensionCapabilities]:
    return [
        ExtensionCapabilities.from_dict(r.get("capabilities") or {"name": r["name"]})
        for r in list_records(paths)
    ]


class ExtendProvider:
    """Implements ``extend.inspect_repo``, ``install_repo``, ``list`` and ``remove``."""

    def __init__(self, installer: Installer, *, publish: Publish | None = None) -> None:
        self.installer = installer
        self.paths = installer.paths
        self._publish = publish

    def specs(self) -> Sequence[ActionSpec]:
        return [TOOL_CATALOG[name] for name in EXTEND_TOOLS]

    def list_capabilities(self) -> list[ExtensionCapabilities]:
        return capabilities_from_records(self.paths)

    async def run(self, action: Action) -> ActionResult:
        started = time.perf_counter()
        handlers = {
            "extend.inspect_repo": self._inspect,
            "extend.install_repo": self._install,
            "extend.list": self._list,
            "extend.remove": self._remove,
        }
        handler = handlers.get(action.tool)
        if handler is None:
            return ActionResult(
                False, "I can't do that.", error=f"unknown tool {action.tool}"
            )
        try:
            result = await asyncio.to_thread(handler, dict(action.args))
        except RepoUrlError as exc:
            result = ActionResult(
                False, f"That link doesn't work: {exc}.", error=str(exc)
            )
        except LockBusy as exc:
            result = ActionResult(
                False, f"{exc}. Try again in a moment.", error=str(exc)
            )
        except (InstallError, OSError, RuntimeError) as exc:
            result = ActionResult(False, str(exc), error=str(exc))
        changed = action.tool in {"extend.install_repo", "extend.remove"}
        out = result.output if isinstance(result.output, dict) else {}
        if result.ok and changed and not out.get("already_installed"):
            try:
                await self._notify()
            except Exception:  # noqa: BLE001 - notification is best-effort
                logger.warning("could not publish %s", CHANGED_TOPIC, exc_info=True)
        result.elapsed_ms = (time.perf_counter() - started) * 1000.0
        return result

    async def _notify(self) -> None:
        if self._publish is None:
            return
        payload = {"capabilities": [c.to_dict() for c in self.list_capabilities()]}
        out = self._publish(CHANGED_TOPIC, payload)
        if asyncio.iscoroutine(out):
            await out

    # ------------------------------------------------------------- handlers
    def _inspect(self, args: dict[str, Any]) -> ActionResult:
        url = str(args.get("url", ""))
        insp = self.installer.inspector.inspect(
            url,
            allow_scripts=_flag(args, "allow_scripts"),
            name=str(args.get("name", "")),
        )
        return ActionResult(
            True,
            insp.plan.explanation,
            output={"report": insp.report.to_dict(), "plan": insp.plan.to_dict()},
            verified=True,
        )

    def _install(self, args: dict[str, Any]) -> ActionResult:
        if UNDO_ARG in args:
            return self._undo_install(args[UNDO_ARG])
        outcome = self.installer.install(
            str(args.get("url", "")),
            allow_scripts=_flag(args, "allow_scripts"),
            name=str(args.get("name", "")),
            commit=str(args.get("commit", "")),
            force=_flag(args, "force"),
        )
        return self._install_result(outcome)

    def _install_result(self, outcome: InstallOutcome) -> ActionResult:
        output = {
            "name": outcome.name,
            "plan": outcome.plan.to_dict() if outcome.plan else None,
            "capabilities": outcome.capabilities.to_dict()
            if outcome.capabilities
            else None,
            "warnings": outcome.warnings,
            "log": outcome.log_path,
            "already_installed": outcome.already_installed,
        }
        if not outcome.ok:
            return ActionResult(
                False, outcome.message, output=output, error=outcome.error
            )
        undo = None
        if not outcome.already_installed:
            undo = UndoToken(
                "extend.install_repo",
                {"name": outcome.name, "previous": outcome.previous},
                f"Uninstall {outcome.name}",
            )
        return ActionResult(
            True, outcome.message, output=output, undo=undo, verified=True
        )

    def _undo_install(self, data: Mapping[str, Any]) -> ActionResult:
        name = slugify(str(data.get("name", "")))
        self.installer.remove(name)
        previous = data.get("previous")
        if previous:
            outcome = self.installer.reinstall(previous)
            if not outcome.ok:
                return ActionResult(False, outcome.message, error=outcome.error)
            return ActionResult(True, f"Put the previous version of {name} back.")
        return ActionResult(True, f"Uninstalled {name}.")

    def _list(self, args: dict[str, Any]) -> ActionResult:
        records = list_records(self.paths)
        items = [
            {
                "name": r["name"],
                "url": r.get("source", {}).get("url", ""),
                "commit": r.get("commit", ""),
                "license": r.get("license", ""),
                "kinds": r.get("kinds", []),
                "capabilities": r.get("capabilities", {}),
                "installed_at": r.get("installed_at", ""),
                "updated_at": r.get("updated_at", ""),
            }
            for r in records
        ]
        if not items:
            msg = "You have no extensions installed."
        else:
            names = [i["name"] for i in items]
            msg = f"You have {len(names)} extension{'s' if len(names) > 1 else ''}: "
            msg += ", ".join(names) + "."
        return ActionResult(True, msg, output={"extensions": items}, verified=True)

    def _remove(self, args: dict[str, Any]) -> ActionResult:
        if UNDO_ARG in args:
            record = (args[UNDO_ARG] or {}).get("record") or {}
            outcome = self.installer.reinstall(record)
            if outcome.ok:
                return ActionResult(True, f"Reinstalled {outcome.name}.", verified=True)
            return ActionResult(False, outcome.message, error=outcome.error)
        raw = str(args.get("name", "")).strip()
        name = slugify(raw)
        if read_record(self.paths, name) is None:
            return ActionResult(
                False,
                f"No extension called {raw or '?'} is installed.",
                error="not installed",
            )
        record = self.installer.remove(name)
        return ActionResult(
            True,
            f"Removed {name}.",
            output={"removed": name},
            undo=UndoToken("extend.remove", {"record": record}, f"Reinstall {name}"),
            verified=read_record(self.paths, name) is None,
        )


class ExtensionToolsProvider:
    """Runs what extensions add: ``ext.<name>.run`` and ``ext.<name>.<mcp tool>``.

    ``specs()`` is recomputed from ``extension.json`` records on every call,
    so a registry that re-registers this provider after ``extension.changed``
    picks up new tools without a restart.
    """

    def __init__(
        self, paths: ExtendPaths, runner: CommandRunner, *, mcp_timeout: float = 60.0
    ):
        self.paths = paths
        self.runner = runner
        self.mcp_timeout = mcp_timeout
        self._clients: dict[str, Any] = {}

    def specs(self) -> Sequence[ActionSpec]:
        out: list[ActionSpec] = []
        for rec in list_records(self.paths):
            name = rec["name"]
            caps = ExtensionCapabilities.from_dict(
                rec.get("capabilities") or {"name": name}
            )
            if caps.commands:
                out.append(
                    ActionSpec(
                        f"ext.{name}.run",
                        f"Run a command installed by the {name} extension: "
                        + ", ".join(caps.commands),
                        RiskLevel.L2,
                        {
                            "command": "one of: " + ", ".join(caps.commands),
                            "args": "list of arguments",
                            "timeout": "seconds (optional)",
                        },
                    )
                )
            for tool in caps.mcp_tools:
                props = (tool.input_schema or {}).get("properties") or {}
                params = {
                    str(k): f"{v.get('type', 'any')}: {v.get('description', '')}".strip(
                        ": "
                    )
                    for k, v in props.items()
                    if isinstance(v, dict)
                }
                out.append(
                    ActionSpec(
                        f"ext.{name}.{tool.name}",
                        (tool.description or tool.name)[:300] + f" (from {name})",
                        RiskLevel.L2,
                        params,
                    )
                )
        return out

    async def run(self, action: Action) -> ActionResult:
        parts = action.tool.split(".", 2)
        if len(parts) != 3 or parts[0] != "ext":
            return ActionResult(False, "Unknown extension tool.", error=action.tool)
        rec = read_record(self.paths, parts[1])
        if rec is None:
            return ActionResult(
                False,
                f"The {parts[1]} extension isn't installed.",
                error="not installed",
            )
        started = time.perf_counter()
        if parts[2] == "run":
            result = await asyncio.to_thread(self._run_command, rec, dict(action.args))
        else:
            result = await self._call_mcp(rec, parts[2], dict(action.args))
        result.elapsed_ms = (time.perf_counter() - started) * 1000.0
        return result

    def _run_command(self, rec: dict[str, Any], args: dict[str, Any]) -> ActionResult:
        commands: dict[str, list[str]] = {}
        for reg in rec.get("registrations", []):
            if reg.get("kind") == "command":
                commands.update(reg["detail"].get("commands", {}))
        cmd = str(
            args.get("command") or (next(iter(commands)) if len(commands) == 1 else "")
        )
        if cmd not in commands:
            return ActionResult(
                False,
                f"Which command? I have {', '.join(commands)}.",
                error="unknown command",
            )
        extra = args.get("args", [])
        extra = (
            shlex.split(extra) if isinstance(extra, str) else [str(a) for a in extra]
        )
        try:
            timeout = min(float(args.get("timeout", RUN_TIMEOUT_S)), MAX_RUN_TIMEOUT_S)
        except (TypeError, ValueError):
            timeout = RUN_TIMEOUT_S
        work = self.paths.ext_dir(rec["name"]) / "work"
        work.mkdir(parents=True, exist_ok=True)
        res = self.runner.run([*commands[cmd], *extra], cwd=work, timeout=timeout)
        text = (res.stdout.strip() or res.stderr.strip())[-4000:]
        first = text.splitlines()[0][:200] if text else ""
        if not res.ok:
            return ActionResult(
                False,
                f"{cmd} failed: {res.summary(200)}",
                output={
                    "stdout": res.stdout,
                    "stderr": res.stderr,
                    "returncode": res.returncode,
                },
                error=res.summary(),
            )
        return ActionResult(
            True,
            first or f"Ran {cmd}.",
            output={"stdout": res.stdout, "stderr": res.stderr, "returncode": 0},
        )

    async def _call_mcp(
        self, rec: dict[str, Any], tool: str, args: dict[str, Any]
    ) -> ActionResult:
        server = next(
            (
                r["detail"]
                for r in rec.get("registrations", [])
                if r.get("kind") == "mcp_server"
            ),
            None,
        )
        if server is None:
            return ActionResult(
                False, "That extension has no MCP server.", error="no server"
            )
        name = rec["name"]

        def call() -> dict[str, Any]:
            client = self._clients.get(name)
            if client is None:
                entry = {k: server[k] for k in ("name", "command", "args")}
                client = open_client(
                    entry, timeout=self.mcp_timeout, cwd=self.paths.ext_dir(name)
                )
                self._clients[name] = client
            try:
                return client.call_tool(tool, args)
            except Exception:
                self._clients.pop(name, None)
                client.close()
                raise

        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(call), self.mcp_timeout + 5
            )
        except (McpVerifyError, RuntimeError, asyncio.TimeoutError, OSError) as exc:
            return ActionResult(False, f"{tool} failed: {exc}", error=str(exc))
        text = "\n".join(
            p.get("text", "") for p in result.get("content", []) if isinstance(p, dict)
        )
        ok = not result.get("isError", False)
        return ActionResult(
            ok,
            text[:500] or (f"Ran {tool}." if ok else f"{tool} failed."),
            output=result,
            error="" if ok else text[:500],
        )

    def close(self) -> None:
        for client in self._clients.values():
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
        self._clients.clear()


__all__ = [
    "CHANGED_TOPIC",
    "EXTEND_TOOLS",
    "ExtendProvider",
    "ExtensionToolsProvider",
    "capabilities_from_records",
]
