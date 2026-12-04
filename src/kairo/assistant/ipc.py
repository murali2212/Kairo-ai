"""Core side of the Kairo UI protocol (``docs/ui-protocol.md``).

WebSocket JSON-RPC on ``ws://127.0.0.1:{port}/ws``:

* a random token is written to ``<config dir>/ui_token`` (mode 0600);
* the first client message must be ``hello`` with that token, otherwise the
  connection is closed with code 4401;
* any ``Origin`` other than absent, ``null``, Tauri, or localhost is refused
  with HTTP 403 before the handshake (web pages cannot talk to Kairo);
* calls are answered with ``result`` or ``error`` (4001 bad request,
  4003 forbidden, 4040 unknown method, 5000 internal);
* every bus event on a UI topic is forwarded to every authenticated client;
* websockets keepalive pings run every 20 s, and ``{"type": "ping"}`` gets
  ``{"type": "pong"}``.
"""

from __future__ import annotations

import asyncio
import dataclasses
import enum
import hmac
import json
import logging
import re
import secrets
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Protocol

from kairo.assistant import web
from kairo.assistant.bus import EventBus
from kairo.assistant.contracts import Origin, Topic
from kairo.assistant.observability import redact

logger = logging.getLogger(__name__)

DEFAULT_PORT = 47821
PROTOCOL_VERSION = 1
TOKEN_FILE = "ui_token"
CLIENT_KINDS = frozenset({"orb", "dashboard", "overlay", "cli"})

BAD_REQUEST, FORBIDDEN, UNKNOWN_METHOD, INTERNAL = 4001, 4003, 4040, 5000
CLOSE_UNAUTHORIZED = 4401

UI_TOPICS = frozenset(t.value for t in Topic)

_ALLOWED_ORIGINS = frozenset(
    {"null", "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"}
)
_LOCAL_ORIGIN = re.compile(r"^http://(localhost|127\.0\.0\.1)(:\d{1,5})?$")


def origin_allowed(origin: str | None) -> bool:
    """The protocol's Origin allow-list."""
    if origin is None:
        return True
    origin = origin.strip()
    return origin in _ALLOWED_ORIGINS or bool(_LOCAL_ORIGIN.match(origin))


def jsonable(value: Any) -> Any:
    """Convert dataclasses/enums/tuples to JSON-safe structures."""
    if isinstance(value, enum.Enum):
        return value.value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)
        }
    if isinstance(value, Mapping):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in value]
    if isinstance(value, (bytes, bytearray)):
        return None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def write_token(config_dir: Path) -> tuple[str, Path]:
    """Create a fresh token file (0600) and return ``(token, path)``."""
    from kairo.security.file_utils import secure_write_text

    token = secrets.token_urlsafe(32)
    path = config_dir / TOKEN_FILE
    secure_write_text(path, token, mode=0o600)
    return token, path


def read_token(config_dir: Path) -> str:
    return (config_dir / TOKEN_FILE).read_text(encoding="utf-8").strip()


class CallError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class IPCBackend(Protocol):
    """What the server needs from the daemon (implemented by ``Kairo``)."""

    def ui_state(self) -> dict[str, Any]: ...

    def send_text(self, text: str) -> str: ...

    async def listen(self, on: bool) -> None: ...

    async def cancel(self) -> None: ...

    async def panic(self) -> None: ...

    async def ask(self, text: str, *, origin: Origin = Origin.TEXT) -> Any: ...

    async def run_tool(self, tool: str, args: Mapping[str, Any]) -> Any: ...

    async def resume(self) -> None: ...

    def confirm_respond(self, confirm_id: str, approved: bool) -> bool: ...

    def open_dashboard(self) -> None: ...

    def overlay_event(self, method: str, params: Mapping[str, Any]) -> None: ...

    async def set_key(self, provider: str, key: str) -> None: ...


Method = Callable[[Mapping[str, Any], str], Awaitable[Any]]


def _str(params: Mapping[str, Any], key: str, *, allow_empty: bool = False) -> str:
    value = params.get(key)
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise CallError(BAD_REQUEST, f"'{key}' must be a non-empty string")
    return value


def _bool(params: Mapping[str, Any], key: str) -> bool:
    value = params.get(key)
    if not isinstance(value, bool):
        raise CallError(BAD_REQUEST, f"'{key}' must be a boolean")
    return value


class IPCServer:
    """WebSocket server bridging the bus and the desktop UI."""

    def __init__(
        self,
        backend: IPCBackend,
        bus: EventBus,
        *,
        config_dir: Path,
        host: str = "127.0.0.1",
        port: int = DEFAULT_PORT,
        hello_timeout_s: float = 5.0,
        ping_interval_s: float | None = 20.0,
    ) -> None:
        self.backend = backend
        self.bus = bus
        self.config_dir = config_dir
        self.host = host
        self.port = port
        self.hello_timeout_s = hello_timeout_s
        self.ping_interval_s = ping_interval_s
        self.token = ""
        self.token_path: Path | None = None
        self._server: Any = None
        self.clients: set[Any] = set()
        self._methods: dict[str, Method] = {
            "state.get": self._m_state,
            "assistant.send_text": self._m_send_text,
            "assistant.listen": self._m_listen,
            "assistant.cancel": self._m_cancel,
            "assistant.panic": self._m_panic,
            "assistant.resume": self._m_resume,
            "confirm.respond": self._m_confirm,
            "ui.open_dashboard": self._m_open_dashboard,
            "overlay.done": self._m_overlay_done,
            "overlay.step": self._m_overlay_step,
            "keys.set": self._m_keys_set,
            "models.list": self._m_models_list,
            "models.switch": self._m_models_switch,
            "voice.get": self._m_voice_get,
            "voice.use": self._m_voice_use,
        }

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> int:
        """Write the token and start listening. Returns the bound port."""
        from websockets.asyncio.server import serve

        self.token, self.token_path = write_token(self.config_dir)
        ws_logger = logging.getLogger("kairo.assistant.ipc.ws")
        if ws_logger.level == logging.NOTSET:
            ws_logger.setLevel(logging.WARNING)  # no per-connection chatter
        self._server = await serve(
            self._handle,
            self.host,
            self.port,
            process_request=self._process_request,
            ping_interval=self.ping_interval_s,
            ping_timeout=self.ping_interval_s,
            max_size=1 << 20,
            logger=ws_logger,
        )
        sock = next(iter(self._server.sockets))
        self.port = sock.getsockname()[1]
        logger.info("UI protocol listening on ws://%s:%d/ws", self.host, self.port)
        return self.port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _process_request(self, connection: Any, request: Any) -> Any:
        try:
            origin = web.one_header(request, "Origin")
        except web.HeaderError:
            origin = "repeated"
        if not origin_allowed(origin):
            logger.warning("rejected UI connection from origin %r", origin)
            return connection.respond(403, "Forbidden origin\n")
        # /ws continues to the WebSocket handshake; other paths are plain HTTP
        # (the desktop orb's /orb/ask and the /dashboard page).
        return await web.handle(
            request,
            port=self.port,
            token=self.token or "",
            ask=self._ask_voice,
            panic=self.backend.panic,
        )

    async def _ask_voice(self, text: str) -> str:
        """One turn from the desktop orb (Windows speech, so not voice-verified)."""
        self.bus.publish(
            Topic.FINAL, {"text": redact(text), "turn_id": "", "source": "orb"}
        )
        outcome = await self.backend.ask(text, origin=Origin.VOICE)
        return str(getattr(outcome, "reply", "") or "")

    # ------------------------------------------------------------ connection
    async def _handle(self, ws: Any) -> None:
        client = await self._authenticate(ws)
        if client is None:
            return
        stream = self.bus.stream(UI_TOPICS, name=f"ipc:{client}")
        sender = asyncio.create_task(self._send_events(ws, stream))
        self.clients.add(ws)
        try:
            async for raw in ws:
                reply = await self._dispatch(raw, client)
                if reply is not None:
                    await ws.send(json.dumps(reply))
        except Exception as exc:
            if not _is_closed_error(exc):
                logger.exception("UI connection error")
        finally:
            self.clients.discard(ws)
            stream.close()
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

    async def _authenticate(self, ws: Any) -> str | None:
        try:
            raw = await asyncio.wait_for(ws.recv(), self.hello_timeout_s)
            msg = json.loads(raw)
        except Exception:
            msg = None
        ok = (
            isinstance(msg, dict)
            and msg.get("type") == "hello"
            and isinstance(msg.get("token"), str)
            and bool(self.token)
            and hmac.compare_digest(msg["token"].encode(), self.token.encode())
        )
        if not ok:
            logger.warning("UI client failed authentication")
            try:
                await ws.close(CLOSE_UNAUTHORIZED, "unauthorized")
            except Exception:
                pass
            return None
        assert isinstance(msg, dict)
        client = msg.get("client")
        client = client if client in CLIENT_KINDS else "unknown"
        await ws.send(
            json.dumps(
                {"type": "welcome", "state": jsonable(self.backend.ui_state())},
            )
        )
        return client

    async def _send_events(self, ws: Any, stream: Any) -> None:
        try:
            async for topic, payload in stream:
                message = {
                    "type": "event",
                    "topic": topic,
                    "payload": jsonable(payload),
                }
                await ws.send(json.dumps(message))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not _is_closed_error(exc):
                logger.exception("UI event fan-out failed")

    async def _dispatch(self, raw: Any, client: str) -> dict[str, Any] | None:
        call_id: Any = None
        try:
            try:
                msg = json.loads(raw)
            except (TypeError, ValueError) as exc:
                raise CallError(BAD_REQUEST, "invalid JSON") from exc
            if not isinstance(msg, dict):
                raise CallError(BAD_REQUEST, "message must be an object")
            if msg.get("type") == "ping":
                return {"type": "pong"}
            call_id = msg.get("id")
            if msg.get("type") != "call":
                raise CallError(BAD_REQUEST, "expected a call")
            if not isinstance(call_id, (int, str)) or isinstance(call_id, bool):
                raise CallError(BAD_REQUEST, "missing call id")
            method = msg.get("method")
            params = msg.get("params", {})
            if params is None:
                params = {}
            if not isinstance(method, str):
                raise CallError(BAD_REQUEST, "missing method")
            if not isinstance(params, dict):
                raise CallError(BAD_REQUEST, "params must be an object")
            handler = self._methods.get(method)
            if handler is None:
                raise CallError(UNKNOWN_METHOD, f"unknown method {method}")
            # Never log params: keys.set carries a secret.
            logger.debug("UI call %s from %s", method, client)
            result = await handler(params, client)
            return {"type": "result", "id": call_id, "result": jsonable(result)}
        except CallError as exc:
            return {
                "type": "error",
                "id": call_id,
                "error": {"code": exc.code, "message": exc.message},
            }
        except Exception:
            logger.exception("UI call failed")
            return {
                "type": "error",
                "id": call_id,
                "error": {"code": INTERNAL, "message": "internal error"},
            }

    # ------------------------------------------------------------ methods
    async def _m_state(self, params: Mapping[str, Any], client: str) -> Any:
        return self.backend.ui_state()

    async def _m_send_text(self, params: Mapping[str, Any], client: str) -> Any:
        return {"turn_id": self.backend.send_text(_str(params, "text"))}

    async def _m_listen(self, params: Mapping[str, Any], client: str) -> Any:
        await self.backend.listen(_bool(params, "on"))
        return {"ok": True}

    async def _m_cancel(self, params: Mapping[str, Any], client: str) -> Any:
        await self.backend.cancel()
        return {"ok": True}

    async def _m_panic(self, params: Mapping[str, Any], client: str) -> Any:
        await self.backend.panic()
        return {"ok": True}

    async def _m_resume(self, params: Mapping[str, Any], client: str) -> Any:
        await self.backend.resume()
        return {"ok": True}

    async def _m_confirm(self, params: Mapping[str, Any], client: str) -> Any:
        found = self.backend.confirm_respond(
            _str(params, "id"), _bool(params, "approved")
        )
        if not found:
            raise CallError(BAD_REQUEST, "no such pending confirmation")
        return {"ok": True}

    async def _m_models_list(self, params: Mapping[str, Any], client: str) -> Any:
        res = await self.backend.run_tool("models.list", {})
        if not getattr(res, "ok", False):
            raise CallError(
                INTERNAL, getattr(res, "message", "") or "models unavailable"
            )
        out = jsonable(getattr(res, "output", None) or {})
        return {**(out if isinstance(out, dict) else {}), "message": res.message}

    async def _m_models_switch(self, params: Mapping[str, Any], client: str) -> Any:
        """Manual model choice from the chat box (Guardian-checked like any action).

        ``target``: "auto" (back to the default per-task routing), "local", or a
        model ("claude", "provider:model", ...). ``role`` defaults to "all".
        """
        target = _str(params, "target").strip()
        role = params.get("role", "all")
        if not isinstance(role, str) or role not in {
            "all",
            "fast",
            "smart",
            "vision",
            "code",
        }:
            raise CallError(
                BAD_REQUEST, "'role' must be all, fast, smart, vision or code"
            )
        if target.lower() in {"auto", "cloud", "default"}:
            res = await self.backend.run_tool("models.use_cloud", {})
        elif target.lower() == "local":
            res = await self.backend.run_tool("models.use_local", {})
        else:
            res = await self.backend.run_tool(
                "models.switch", {"target": target, "role": role}
            )
        return {"ok": bool(getattr(res, "ok", False)), "message": res.message}

    async def _m_voice_get(self, params: Mapping[str, Any], client: str) -> Any:
        return self.backend.voice_status()  # type: ignore[attr-defined]

    async def _m_voice_use(self, params: Mapping[str, Any], client: str) -> Any:
        target = _str(params, "target")
        return await self.backend.use_voice(target)  # type: ignore[attr-defined]

    async def _m_open_dashboard(self, params: Mapping[str, Any], client: str) -> Any:
        self.backend.open_dashboard()
        return {"ok": True}

    async def _m_overlay_done(self, params: Mapping[str, Any], client: str) -> Any:
        self.backend.overlay_event("overlay.done", {"id": _str(params, "id")})
        return {"ok": True}

    async def _m_overlay_step(self, params: Mapping[str, Any], client: str) -> Any:
        direction = params.get("direction")
        if direction not in ("next", "back"):
            raise CallError(BAD_REQUEST, "'direction' must be 'next' or 'back'")
        self.backend.overlay_event("overlay.step", {"direction": direction})
        return {"ok": True}

    async def _m_keys_set(self, params: Mapping[str, Any], client: str) -> Any:
        if client != "dashboard":
            raise CallError(FORBIDDEN, "keys can only be set from the dashboard")
        provider = _str(params, "provider")
        key = _str(params, "key")
        try:
            await self.backend.set_key(provider, key)
        except CallError:
            raise
        except Exception as exc:
            # The message must never include the key.
            logger.error("storing key for %s failed: %s", provider, type(exc).__name__)
            raise CallError(INTERNAL, "could not store the key") from None
        return {"ok": True, "provider": provider}


def _is_closed_error(exc: BaseException) -> bool:
    from websockets.exceptions import ConnectionClosed

    return isinstance(exc, ConnectionClosed)


__all__ = [
    "BAD_REQUEST",
    "CLOSE_UNAUTHORIZED",
    "CallError",
    "DEFAULT_PORT",
    "FORBIDDEN",
    "INTERNAL",
    "IPCBackend",
    "IPCServer",
    "PROTOCOL_VERSION",
    "UNKNOWN_METHOD",
    "jsonable",
    "origin_allowed",
    "read_token",
    "write_token",
]
