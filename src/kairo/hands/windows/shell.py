"""Process running: PowerShell for ``shell.run`` and internal helpers.

:func:`run_process` is OS-neutral (unit-tested on Linux): it enforces a
timeout, kills the whole process tree on expiry, and caps captured output.
PowerShell commands are passed with ``-EncodedCommand`` (Base64 UTF-16LE), so
no quoting of user text is ever needed.
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import time
from typing import Optional, Sequence

from kairo.hands.api import ShellResult

CREATE_NO_WINDOW = 0x08000000
_PREAMBLE = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    "$ProgressPreference = 'SilentlyContinue'; "
)


def encode_powershell(script: str) -> str:
    return base64.b64encode((_PREAMBLE + script).encode("utf-16-le")).decode("ascii")


def powershell_argv(script: str, exe: str = "powershell.exe") -> list[str]:
    return [
        exe,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-OutputFormat",
        "Text",
        "-EncodedCommand",
        encode_powershell(script),
    ]


def _kill_tree(pid: int) -> None:
    try:
        import psutil
    except ImportError:  # pragma: no cover - psutil is a core dependency
        return
    try:
        proc = psutil.Process(pid)
        for child in proc.children(recursive=True):
            try:
                child.kill()
            except psutil.Error:
                pass
        proc.kill()
    except psutil.Error:
        pass


def _clip(data: bytes, limit: int) -> tuple[str, bool]:
    text = data.decode("utf-8", "replace")
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def run_process(
    argv: Sequence[str],
    *,
    cwd: Optional[str] = None,
    timeout: float = 30.0,
    limit: int = 64 * 1024,
    env: Optional[dict[str, str]] = None,
) -> ShellResult:
    """Run ``argv`` (no shell), capture stdout/stderr (each capped at ``limit``
    characters) and kill the process tree after ``timeout`` seconds."""
    start = time.perf_counter()
    flags = CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        proc = subprocess.Popen(
            list(argv),
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=flags,
        )
    except OSError as exc:
        return ShellResult(None, "", f"could not start: {exc}", elapsed_ms=0.0)
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc.pid)
        out, err = proc.communicate()
    stdout, t1 = _clip(out or b"", limit)
    stderr, t2 = _clip(err or b"", limit)
    return ShellResult(
        None if timed_out else proc.returncode,
        stdout,
        stderr,
        timed_out=timed_out,
        truncated=t1 or t2,
        elapsed_ms=(time.perf_counter() - start) * 1000.0,
    )


def run_powershell(
    script: str,
    *,
    timeout: float = 30.0,
    cwd: Optional[str] = None,
    limit: int = 4 * 1024 * 1024,
) -> ShellResult:
    return run_process(powershell_argv(script), cwd=cwd, timeout=timeout, limit=limit)


class PowerShell:
    """``Shell`` over ``powershell.exe -NoProfile -NonInteractive``."""

    def run(
        self, command: str, *, cwd: Optional[str], timeout: float, limit: int
    ) -> ShellResult:
        if cwd is not None and not os.path.isdir(cwd):
            return ShellResult(None, "", f"no such folder: {cwd}")
        return run_powershell(command, timeout=timeout, cwd=cwd, limit=limit)


__all__ = [
    "PowerShell",
    "encode_powershell",
    "powershell_argv",
    "run_powershell",
    "run_process",
]
