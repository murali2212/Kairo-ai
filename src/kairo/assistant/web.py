"""Plain-HTTP routes served next to the UI WebSocket (same port, see ipc.py).

* ``GET /orb/ask?text=...`` (header ``X-Kairo-Token``): used by the desktop orb
  (desktop/orb). It runs one turn as if spoken and returns the reply as text.
* ``GET /chat`` (alias ``/dashboard``): the chat box the orb opens on double-click.
  It holds no secrets; the page reads the token from the URL fragment, which
  browsers never send to a server.

Both routes reject requests whose ``Host`` is not this machine's loopback
address on our port (DNS-rebinding defence) and any cross-site ``Origin``.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
from importlib import resources
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, urlsplit

logger = logging.getLogger(__name__)

MAX_TEXT = 2000
ASK_TIMEOUT_S = 90.0
AskFn = Callable[[str], Awaitable[str]]

_SECURITY_HEADERS = [
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
]
_DASHBOARD_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "connect-src ws://127.0.0.1:* ws://localhost:*; img-src data:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def _response(status: int, body: bytes, content_type: str, extra=()) -> Any:  # noqa: ANN001
    from websockets.datastructures import Headers
    from websockets.http11 import Response

    reasons = {
        200: "OK",
        400: "Bad Request",
        401: "Unauthorized",
        403: "Forbidden",
        404: "Not Found",
        405: "Method Not Allowed",
        504: "Gateway Timeout",
    }
    headers = Headers(
        [("Content-Type", content_type), ("Content-Length", str(len(body)))]
        + _SECURITY_HEADERS
        + list(extra)
    )
    return Response(status, reasons.get(status, "OK"), headers, body)


def _text(status: int, message: str) -> Any:
    return _response(status, message.encode("utf-8"), "text/plain; charset=utf-8")


class HeaderError(ValueError):
    """A header that must appear once appeared several times."""


def one_header(request: Any, name: str) -> str | None:
    """The value of a header that must not repeat (``Host``, ``Origin``, token).

    A repeated header is how proxies and servers disagree about a request, so
    it is refused instead of picking one of the values.
    """
    values = request.headers.get_all(name)
    if len(values) > 1:
        raise HeaderError(name)
    return values[0] if values else None


def token_matches(given: str, token: str) -> bool:
    """Constant-time token check that tolerates any bytes in the header."""
    return bool(token) and hmac.compare_digest(
        given.encode("utf-8", "surrogateescape"), token.encode("utf-8")
    )


def host_allowed(host: str | None, port: int) -> bool:
    """Only loopback names on our own port (blocks DNS rebinding)."""
    if not host:
        return False
    host = host.strip().lower()
    return host in {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}


def chat_html() -> bytes:
    return resources.files("kairo.assistant").joinpath("static/chat.html").read_bytes()


async def handle(
    request: Any,
    *,
    port: int,
    token: str,
    ask: AskFn,
    panic: Callable[[], Awaitable[None]] | None = None,
) -> Any | None:
    """Answer a non-WebSocket request, or return None to let ``/ws`` through."""
    parts = urlsplit(request.path)
    path = parts.path
    try:
        host = one_header(request, "Host")
        given = one_header(request, "X-Kairo-Token") or ""
    except HeaderError:
        return _text(400, "Repeated header\n")
    if not host_allowed(host, port):  # also for /ws: rebinding must not reach it
        return _text(403, "Forbidden host\n")
    if path == "/ws":
        return None
    if path in ("/chat", "/dashboard"):
        return _response(
            200,
            chat_html(),
            "text/html; charset=utf-8",
            [("Content-Security-Policy", _DASHBOARD_CSP)],
        )
    if path == "/orb/health":
        return _text(200, "ok\n")
    if path == "/orb/panic":
        if not token_matches(given, token):
            return _text(401, "Missing or wrong Kairo token\n")
        if panic is None:
            return _text(503, "Panic is not available\n")
        await panic()
        return _text(200, "Stopped. Say resume when you want me back.")
    if path == "/orb/ask":
        if not token_matches(given, token):
            return _text(401, "Missing or wrong Kairo token\n")
        text = (parse_qs(parts.query).get("text") or [""])[0].strip()
        if not text or len(text) > MAX_TEXT:
            return _text(400, "Say something (up to 2000 characters)\n")
        try:
            reply = await asyncio.wait_for(ask(text), ASK_TIMEOUT_S)
        except asyncio.TimeoutError:
            return _text(504, "That's taking too long; I'll keep working on it.\n")
        except Exception:
            logger.exception("orb ask failed")
            return _text(200, "Sorry, something went wrong.")
        return _text(200, reply or "Done.")
    return _text(404, "Not found\n")
