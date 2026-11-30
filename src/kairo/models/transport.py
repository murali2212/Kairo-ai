"""HTTP plumbing: pooled async clients and the streaming backend.

Mirrors the platform engine conventions (``kairo.engine._http_async``): one
long-lived ``httpx.AsyncClient`` per provider origin and event loop so turns
reuse warm TCP/TLS (HTTP/2 when ``h2`` is installed) connections, an injectable
transport for tests, and a narrow set of transport errors mapped to a clean
model-layer error (cancellation keeps propagating).
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
from typing import AsyncIterator

import httpx

from kairo.models.catalog import ProviderSpec, origin_of
from kairo.models.dialects import DIALECTS
from kairo.models.dialects.base import CallSpec, Delta
from kairo.models.errors import (
    ProviderUnavailable,
    error_for_status,
    parse_retry_after,
)
from kairo.models.sse import aiter_sse

# Same set as kairo.engine._http_async.STREAM_TRANSPORT_ERRORS plus write and
# proxy failures (not imported: kairo.engine's package import costs ~200 ms).
TRANSPORT_ERRORS: tuple[type[BaseException], ...] = (
    httpx.ConnectError,
    httpx.TimeoutException,
    httpx.RemoteProtocolError,
    httpx.ReadError,
    httpx.WriteError,
    httpx.ProxyError,
)

HTTP2_AVAILABLE = importlib.util.find_spec("h2") is not None


def scrub(text: str, secret: str | None) -> str:
    """Remove a secret (and its long prefix) from provider-supplied text."""
    if secret and len(secret) >= 6:
        text = text.replace(secret, "***")
        text = text.replace(secret[: max(8, len(secret) // 2)], "***")
    return text


def error_detail(body: bytes) -> str:
    """Short human message from an error body (JSON ``error.message`` if any)."""
    text = body.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text[:300]
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data, dict):
        err = data.get("error", data)
        if isinstance(err, dict):
            msg = err.get("message") or err.get("type") or ""
            return str(msg)[:300]
        return str(err)[:300]
    return text[:300]


class ClientPool:
    """Shared ``httpx.AsyncClient`` per (origin, event loop)."""

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        connect_timeout: float = 5.0,
        cloud_read_timeout: float = 60.0,
        local_read_timeout: float = 300.0,
    ) -> None:
        self._transport = transport
        self._connect = connect_timeout
        self._cloud_read = cloud_read_timeout
        self._local_read = local_read_timeout
        self._clients: dict[str, httpx.AsyncClient] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def client(self, spec: ProviderSpec) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._clients = {}  # previous clients died with their loop
            self._loop = loop
        key = origin_of(spec.base_url)
        client = self._clients.get(key)
        if client is None or client.is_closed:
            read = self._local_read if spec.local else self._cloud_read
            timeout = httpx.Timeout(read, connect=self._connect, pool=self._connect)
            use_h2 = (
                HTTP2_AVAILABLE
                and self._transport is None
                and spec.base_url.startswith("https://")
            )
            client = httpx.AsyncClient(
                timeout=timeout,
                http2=use_h2,
                transport=self._transport,
                limits=httpx.Limits(max_keepalive_connections=8, keepalive_expiry=120),
            )
            self._clients[key] = client
        return client

    async def aclose(self) -> None:
        clients, self._clients = list(self._clients.values()), {}
        for c in clients:
            await c.aclose()


class HttpBackend:
    """Runs one attempt over HTTP with the provider's dialect."""

    def __init__(self, pool: ClientPool) -> None:
        self.pool = pool

    async def stream(self, call: CallSpec) -> AsyncIterator[Delta]:
        spec = call.provider
        if not spec.base_url:
            raise ProviderUnavailable(
                f"{spec.label} has no base URL; set [models.providers.{spec.name}] "
                "base_url in kairo.toml"
            )
        dialect = DIALECTS[spec.dialect]
        req = dialect.build_request(call)
        parser = dialect.parser(call)
        client = self.pool.client(spec)
        try:
            async with client.stream(
                req.method, req.url, headers=req.headers, json=req.json
            ) as resp:
                if not resp.is_success:
                    body = await resp.aread()
                    raise error_for_status(
                        resp.status_code,
                        scrub(error_detail(body), call.key),
                        retry_after=parse_retry_after(resp.headers.get("retry-after")),
                    )
                async for event in aiter_sse(resp.aiter_lines()):
                    for delta in parser.feed(event):
                        yield delta
                for delta in parser.end():
                    yield delta
        except TRANSPORT_ERRORS as exc:
            raise ProviderUnavailable(
                f"{type(exc).__name__} talking to {spec.label}"
            ) from exc


__all__ = [
    "ClientPool",
    "HTTP2_AVAILABLE",
    "HttpBackend",
    "TRANSPORT_ERRORS",
    "error_detail",
    "scrub",
]
