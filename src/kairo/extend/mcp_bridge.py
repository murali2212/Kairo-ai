"""Start an extension's MCP server with the platform MCP client.

Used to verify an install (start, ``initialize``, ``tools/list``, stop) and to
call its tools for ``ext.<name>.<tool>`` actions. The platform
``StdioTransport`` inherits Kairo's whole environment; extension servers get
the sanitized environment from :func:`kairo.extend.runner.safe_env` instead.
"""

from __future__ import annotations

import concurrent.futures
import subprocess
import threading
from pathlib import Path
from typing import Any

from kairo.extend.runner import resolve_exe, safe_env
from kairo.extend.types import McpToolInfo
from kairo.mcp.client import MCPClient
from kairo.mcp.transport import StdioTransport


class McpVerifyError(RuntimeError):
    pass


class SafeStdioTransport(StdioTransport):
    """``StdioTransport`` with a sanitized env and a fixed working directory."""

    def __init__(
        self,
        command: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        response_timeout: float = 30.0,
    ) -> None:
        self._cwd = cwd
        self._env = safe_env(env)
        super().__init__(command, response_timeout=response_timeout)

    def _start(self) -> None:
        command = [resolve_exe(self._command[0], self._env), *self._command[1:]]
        self._process = subprocess.Popen(  # noqa: S603 - argv list from the plan
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self._cwd) if self._cwd else None,
            env=self._env,
        )
        self._reader_thread = threading.Thread(
            target=self._read_stdout, name="kairo-ext-mcp-stdout", daemon=True
        )
        self._reader_thread.start()
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr,
            args=(self._process,),
            name="kairo-ext-mcp-stderr",
            daemon=True,
        )
        self._stderr_thread.start()


def open_client(
    server: dict[str, Any], *, timeout: float, cwd: Path | None = None
) -> MCPClient:
    """Start *server* (``{"command", "args"}``) and run the MCP handshake."""
    command = [str(server["command"]), *[str(a) for a in server.get("args", [])]]
    try:
        transport = SafeStdioTransport(command, cwd=cwd, response_timeout=timeout)
    except OSError as exc:
        raise McpVerifyError(f"could not start the MCP server: {exc}") from exc
    client = MCPClient(transport)
    try:
        client.initialize()
    except Exception as exc:
        client.close()
        raise McpVerifyError(f"the MCP server did not start: {exc}") from exc
    return client


def list_server_tools(
    server: dict[str, Any], *, timeout: float, cwd: Path | None = None
) -> list[McpToolInfo]:
    """Start the server, list its tools and stop it, all within *timeout*."""

    def work() -> list[McpToolInfo]:
        client = open_client(server, timeout=timeout, cwd=cwd)
        try:
            specs = client.list_tools()
        finally:
            client.close()
        return [
            McpToolInfo(s.name, s.description, dict(s.parameters or {})) for s in specs
        ]

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = pool.submit(work)
    try:
        return future.result(timeout=timeout + 5)
    except concurrent.futures.TimeoutError as exc:
        raise McpVerifyError("the MCP server did not answer in time") from exc
    except McpVerifyError:
        raise
    except Exception as exc:
        raise McpVerifyError(f"listing MCP tools failed: {exc}") from exc
    finally:
        pool.shutdown(wait=False)


__all__ = ["McpVerifyError", "SafeStdioTransport", "list_server_tools", "open_client"]
