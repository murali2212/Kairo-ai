"""Minimal client for the UI protocol (used by ``kairo assistant send/status``)."""

from __future__ import annotations

import asyncio
import itertools
import json
from pathlib import Path
from typing import Any, Mapping

from kairo.assistant.ipc import DEFAULT_PORT, PROTOCOL_VERSION, read_token


class IPCClientError(RuntimeError):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class IPCClient:
    """``async with IPCClient(...) as c: await c.call("state.get")``."""

    def __init__(
        self,
        *,
        port: int = DEFAULT_PORT,
        host: str = "127.0.0.1",
        token: str | None = None,
        config_dir: Path | None = None,
        client: str = "cli",
    ) -> None:
        self.url = f"ws://{host}:{port}/ws"
        self._token = token
        self._config_dir = config_dir
        self._client = client
        self._ids = itertools.count(1)
        self._ws: Any = None
        self._pending: dict[Any, asyncio.Future[Any]] = {}
        self.events: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()
        self.state: dict[str, Any] = {}
        self._reader: asyncio.Task[None] | None = None

    async def __aenter__(self) -> "IPCClient":
        await self.connect()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def connect(self) -> None:
        from websockets.asyncio.client import connect

        token = self._token
        if token is None:
            if self._config_dir is None:
                from kairo.core.paths import get_config_dir

                self._config_dir = get_config_dir()
            token = read_token(self._config_dir)
        self._ws = await connect(self.url, max_size=1 << 20)
        await self._ws.send(
            json.dumps(
                {
                    "type": "hello",
                    "token": token,
                    "client": self._client,
                    "version": PROTOCOL_VERSION,
                }
            )
        )
        welcome = json.loads(await self._ws.recv())
        if welcome.get("type") != "welcome":
            raise IPCClientError(4401, "unexpected handshake reply")
        self.state = welcome.get("state", {})
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self._ws:
                msg = json.loads(raw)
                kind = msg.get("type")
                if kind == "event":
                    self.events.put_nowait((msg["topic"], msg.get("payload", {})))
                elif kind in ("result", "error"):
                    fut = self._pending.pop(msg.get("id"), None)
                    if fut is not None and not fut.done():
                        if kind == "result":
                            fut.set_result(msg.get("result"))
                        else:
                            err = msg.get("error", {})
                            fut.set_exception(
                                IPCClientError(
                                    err.get("code", 0), err.get("message", "")
                                )
                            )
        except Exception as exc:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError(str(exc) or "connection closed"))
            self._pending.clear()

    async def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout: float = 10.0,
    ) -> Any:
        call_id = next(self._ids)
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[call_id] = fut
        await self._ws.send(
            json.dumps(
                {
                    "type": "call",
                    "id": call_id,
                    "method": method,
                    "params": params or {},
                }
            )
        )
        return await asyncio.wait_for(fut, timeout)

    async def next_event(
        self, topic: str | None = None, *, timeout: float = 5.0
    ) -> tuple[str, dict[str, Any]]:
        """Next event (optionally of one topic)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError(f"no {topic or 'event'} within {timeout}s")
            item = await asyncio.wait_for(self.events.get(), remaining)
            if topic is None or item[0] == topic:
                return item

    async def close(self) -> None:
        if self._ws is not None:
            await self._ws.close()
        if self._reader is not None:
            await asyncio.gather(self._reader, return_exceptions=True)


__all__ = ["IPCClient", "IPCClientError"]
