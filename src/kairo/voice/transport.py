"""WebSocket transport seam for streaming providers.

Adapters take a ``connect(url, headers)`` coroutine so tests can inject a
:class:`FakeWebSocket` and assert the exact frames sent (no network).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable, Mapping, Protocol, runtime_checkable


class TransportClosed(Exception):
    """The peer closed the connection."""


@runtime_checkable
class WebSocketLike(Protocol):
    async def send(self, data: str | bytes) -> None: ...

    async def recv(self) -> str | bytes:
        """Next message; raises :class:`TransportClosed` when closed."""

    async def close(self) -> None: ...


Connector = Callable[[str, Mapping[str, str]], Awaitable[WebSocketLike]]


class _WebsocketsAdapter:
    def __init__(self, ws: Any, closed_exc: type[BaseException]) -> None:
        self._ws = ws
        self._closed_exc = closed_exc

    async def send(self, data: str | bytes) -> None:
        try:
            await self._ws.send(data)
        except self._closed_exc as exc:
            raise TransportClosed(str(exc)) from exc

    async def recv(self) -> str | bytes:
        try:
            return await self._ws.recv()
        except self._closed_exc as exc:
            raise TransportClosed(str(exc)) from exc

    async def close(self) -> None:
        await self._ws.close()


async def websockets_connect(url: str, headers: Mapping[str, str]) -> WebSocketLike:
    """Default connector using the ``websockets`` package (keep-alive pings on)."""
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed

    ws = await connect(
        url, additional_headers=dict(headers), ping_interval=10, max_size=2**24
    )
    return _WebsocketsAdapter(ws, ConnectionClosed)


class FakeWebSocket:
    """In-memory websocket. ``server`` is called with every client message and
    may :meth:`push` replies; tests read :attr:`sent` to check the protocol."""

    def __init__(
        self,
        server: Callable[[FakeWebSocket, str | bytes], Awaitable[None] | None]
        | None = None,
    ) -> None:
        self.url = ""
        self.headers: dict[str, str] = {}
        self.sent: list[str | bytes] = []
        self.closed = False
        self._inbox: asyncio.Queue[str | bytes | None] = asyncio.Queue()
        self._server = server

    def push(self, msg: str | bytes | Mapping[str, Any]) -> None:
        if isinstance(msg, Mapping):
            msg = json.dumps(msg)
        self._inbox.put_nowait(msg)

    def server_close(self) -> None:
        self._inbox.put_nowait(None)

    @property
    def sent_json(self) -> list[dict[str, Any]]:
        return [json.loads(m) for m in self.sent if isinstance(m, str)]

    @property
    def sent_bytes(self) -> list[bytes]:
        return [m for m in self.sent if isinstance(m, bytes)]

    async def send(self, data: str | bytes) -> None:
        if self.closed:
            raise TransportClosed("closed")
        self.sent.append(data)
        if self._server is not None:
            out = self._server(self, data)
            if out is not None:
                await out

    async def recv(self) -> str | bytes:
        msg = await self._inbox.get()
        if msg is None:
            self.closed = True
            raise TransportClosed("server closed")
        return msg

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._inbox.put_nowait(None)


def fake_connector(
    sockets: list[FakeWebSocket], factory: Callable[[], FakeWebSocket]
) -> Connector:
    """Connector that builds a new :class:`FakeWebSocket` per connection."""

    async def connect(url: str, headers: Mapping[str, str]) -> WebSocketLike:
        ws = factory()
        ws.url = url
        ws.headers = dict(headers)
        sockets.append(ws)
        return ws

    return connect


__all__ = [
    "Connector",
    "FakeWebSocket",
    "TransportClosed",
    "WebSocketLike",
    "fake_connector",
    "websockets_connect",
]
