"""Shared types for the wire dialects.

A dialect turns a :class:`CallSpec` into an HTTP request and parses the
provider's stream into a small set of :data:`Delta` values. The hub turns those
into the public ``ChatEvent`` protocol.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Mapping, Protocol, Sequence, Union

from kairo.assistant.interfaces import ChatMessage, ToolCallRequest
from kairo.models.catalog import ProviderSpec
from kairo.models.errors import StreamProtocolError
from kairo.models.sse import SSEEvent
from kairo.models.tools import ToolNameMap


@dataclass(slots=True)
class TextDelta:
    text: str


@dataclass(slots=True)
class ToolCallStarted:
    """A tool call began streaming (counts as first output for TTFT)."""

    index: int


@dataclass(slots=True)
class ToolCallDone:
    call: ToolCallRequest


@dataclass(slots=True)
class UsageDelta:
    """Cumulative counts; ``None`` fields mean "not reported in this chunk"."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None


@dataclass(slots=True)
class Finish:
    reason: str  # stop | tool_calls | length | content_filter | refusal | ...


Delta = Union[TextDelta, ToolCallStarted, ToolCallDone, UsageDelta, Finish]
OUTPUT_DELTAS = (TextDelta, ToolCallStarted, ToolCallDone)


@dataclass(slots=True)
class CallSpec:
    """Everything one attempt needs."""

    provider: ProviderSpec
    model: str
    messages: Sequence[ChatMessage]
    tools: Sequence[
        Mapping[str, Any]
    ] = ()  # normalized {"name","description","parameters"}
    names: ToolNameMap = field(default_factory=ToolNameMap)
    max_tokens: int = 1024
    temperature: float = 0.3
    key: str | None = None  # revealed secret; never logged
    state: dict[str, Any] = field(default_factory=dict)  # per-provider dialect memory
    role: str = ""


@dataclass(slots=True)
class HttpRequest:
    method: str
    url: str
    headers: dict[str, str]
    json: dict[str, Any]


class DialectParser(Protocol):
    """Stateful parser for one response stream."""

    def feed(self, event: SSEEvent) -> list[Delta]: ...

    def end(self) -> list[Delta]:
        """Called at end of stream. Raises ``ProviderUnavailable`` if the stream
        was cut off before its terminal marker."""


class Dialect(Protocol):
    name: str

    def build_request(self, call: CallSpec) -> HttpRequest: ...

    def parser(self, call: CallSpec) -> DialectParser: ...


class Backend(Protocol):
    """Runs one attempt and yields deltas (HTTP for real providers, scripted for
    the fake model)."""

    def stream(self, call: CallSpec) -> AsyncIterator[Delta]: ...


# ---------------------------------------------------------------------------
# Helpers shared by dialects
# ---------------------------------------------------------------------------


def image_mime(data: bytes) -> str:
    """Sniff the image type from magic bytes (PNG is the contract default)."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def is_assistant_tool_call(m: ChatMessage) -> bool:
    """Legacy convention (see :func:`assistant_tool_calls`): an assistant
    message whose ``name`` and ``tool_call_id`` are set records a tool call."""
    return m.role == "assistant" and bool(m.name) and bool(m.tool_call_id)


def assistant_tool_calls(m: ChatMessage) -> list[ToolCallRequest]:
    """Tool calls recorded on an assistant message.

    Primary form: ``ChatMessage.tool_calls``. Also accepted (older brain
    loops): the single-call convention of :func:`is_assistant_tool_call`, with
    ``content`` holding either the JSON arguments or
    ``{"tool_call": {"id", "name", "arguments"}}``.
    """
    calls = getattr(m, "tool_calls", None)
    if calls:
        return list(calls)
    if not is_assistant_tool_call(m):
        return []
    try:
        wrapped = json.loads(m.content) if m.content.strip() else {}
    except json.JSONDecodeError:
        wrapped = None
    if isinstance(wrapped, dict) and isinstance(wrapped.get("tool_call"), dict):
        tc = wrapped["tool_call"]
        return [
            ToolCallRequest(
                str(tc.get("id") or m.tool_call_id),
                str(tc.get("name") or m.name),
                parse_arguments(tc.get("arguments")),
            )
        ]
    return [ToolCallRequest(m.tool_call_id, m.name, parse_arguments(m.content))]


def parse_arguments(raw: str | Mapping[str, Any] | None) -> dict[str, Any]:
    """Tool arguments as a dict. Empty -> ``{}``; invalid JSON raises."""
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        return dict(raw)
    text = raw.strip()
    if not text:
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise StreamProtocolError(f"malformed tool arguments: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise StreamProtocolError("tool arguments must be a JSON object")
    return value


def tool_result_value(content: str) -> Any:
    """Tool results are strings in ``ChatMessage``; decode JSON when it is JSON."""
    try:
        return json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return content


def load_json(data: str) -> Any:
    try:
        return json.loads(data)
    except json.JSONDecodeError as exc:
        raise StreamProtocolError(f"provider sent invalid JSON: {exc.msg}") from exc


__all__ = [
    "Backend",
    "CallSpec",
    "Delta",
    "Dialect",
    "DialectParser",
    "Finish",
    "HttpRequest",
    "OUTPUT_DELTAS",
    "TextDelta",
    "ToolCallDone",
    "ToolCallStarted",
    "UsageDelta",
    "assistant_tool_calls",
    "b64",
    "image_mime",
    "is_assistant_tool_call",
    "load_json",
    "parse_arguments",
    "tool_result_value",
]
