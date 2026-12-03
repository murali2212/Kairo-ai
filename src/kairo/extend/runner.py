"""Injectable command runner used by the inspector and installer.

Every external command Kairo runs for an extension (``git``, ``uv``, ``npm``,
an installed CLI) goes through a :class:`CommandRunner`, so tests can swap in
fakes and production gets one place that enforces:

* argv lists only (never a shell),
* a sanitized environment (no API keys from Kairo's own environment),
* a hard timeout that kills the whole process tree,
* bounded, secret-redacted output.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Protocol, Sequence, runtime_checkable

# Variables a child needs to find tools, proxies and certificates. API keys
# and tokens from Kairo's environment are never passed through.
ENV_PASSTHROUGH: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TMPDIR",
    "TZ",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "https_proxy",
    "http_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    "UV_CACHE_DIR",
    "UV_PYTHON_INSTALL_DIR",
    "XDG_CACHE_HOME",
    # Windows essentials
    "SYSTEMROOT",
    "SystemRoot",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "APPDATA",
    "LOCALAPPDATA",
    "USERPROFILE",
    "TEMP",
    "TMP",
    "PROGRAMDATA",
)

DEFAULT_TIMEOUT_S = 300.0
MAX_OUTPUT_CHARS = 200_000

_URL_CREDS = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s@]+@")
_ENV_SECRET = re.compile(
    r"(?P<key>\b[A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD)\b\s*[=:]\s*)\S+"
)
_scanner = None


def redact(text: str) -> str:
    """Remove credentials from *text* (API keys, tokens, URL user-info)."""
    global _scanner
    if not text:
        return text
    if _scanner is None:
        from kairo.security.scanner import SecretScanner

        _scanner = SecretScanner()
    out = _scanner.redact(text)
    out = _URL_CREDS.sub(r"\g<scheme>[REDACTED]@", out)
    return _ENV_SECRET.sub(r"\g<key>[REDACTED]", out)


def safe_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """A minimal environment for child processes, plus *extra*."""
    env = {k: v for k in ENV_PASSTHROUGH if (v := os.environ.get(k)) is not None}
    if extra:
        env.update(extra)
    return env


def resolve_exe(name: str, env: Mapping[str, str] | None = None) -> str:
    """Full path of a bare command name (``npm`` -> ``...\\npm.cmd`` on Windows).

    Starting a process without a shell does not search ``PATHEXT``, so on Windows
    ``npm``/``npx``/``uv`` shims (``.cmd``) are only found this way.
    """
    if os.path.isabs(name) or os.sep in name or (os.altsep and os.altsep in name):
        return name
    path = (env or {}).get("PATH") or os.environ.get("PATH")
    return shutil.which(name, path=path) or name


@dataclass(slots=True)
class CommandResult:
    """Outcome of one command. Output is already redacted."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    elapsed_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    def summary(self, limit: int = 400) -> str:
        """Short tail of the error output for user-facing messages."""
        if self.timed_out:
            return "timed out"
        text = (self.stderr.strip() or self.stdout.strip())[-limit:]
        return text or f"exit code {self.returncode}"


@runtime_checkable
class CommandRunner(Protocol):
    """Runs one argv command and returns a :class:`CommandResult`."""

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
    ) -> CommandResult: ...


def _kill_tree(proc: subprocess.Popen[str]) -> None:
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            capture_output=True,
            check=False,
        )
    else:
        from kairo.security.subprocess_sandbox import kill_process_tree

        kill_process_tree(proc.pid)
    try:
        proc.kill()
    except OSError:
        pass


@dataclass(slots=True)
class SubprocessRunner:
    """Real runner: sanitized env, process-group kill on timeout, redaction.

    ``env`` passed to :meth:`run` is layered on top of :func:`safe_env`, never
    on top of Kairo's own environment.
    """

    max_output: int = MAX_OUTPUT_CHARS
    calls: list[tuple[str, ...]] = field(default_factory=list)

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
    ) -> CommandResult:
        args = tuple(str(a) for a in argv)
        if not args:
            raise ValueError("empty command")
        self.calls.append(args)
        started = time.monotonic()
        kwargs: dict[str, object] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        else:
            kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
                [resolve_exe(args[0], env), *args[1:]],
                cwd=str(cwd) if cwd else None,
                env=safe_env(env),
                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                **kwargs,  # type: ignore[arg-type]
            )
        except OSError as exc:
            return CommandResult(
                args, 127, "", redact(f"could not start {args[0]}: {exc}")
            )
        timed_out = False
        try:
            out, err = proc.communicate(input=stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_tree(proc)
            try:
                out, err = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:  # pragma: no cover - stuck pipes
                out, err = "", ""
        return CommandResult(
            argv=args,
            returncode=proc.returncode if proc.returncode is not None else -1,
            stdout=redact((out or "")[-self.max_output :]),
            stderr=redact((err or "")[-self.max_output :]),
            timed_out=timed_out,
            elapsed_s=time.monotonic() - started,
        )


__all__ = [
    "CommandResult",
    "CommandRunner",
    "DEFAULT_TIMEOUT_S",
    "ENV_PASSTHROUGH",
    "SubprocessRunner",
    "redact",
    "safe_env",
]
