"""Anthropic Messages API dialect (streaming SSE).

Stream format (docs.anthropic.com, "Streaming Messages"): ``message_start``
(carries ``usage.input_tokens``), then per content block
``content_block_start`` / ``content_block_delta`` (``text_delta``,
``input_json_delta`` with ``partial_json`` fragments for ``tool_use`` blocks,
``thinking_delta``/``signature_delta`` for thinking) / ``content_block_stop``,
then ``message_delta`` (``stop_reason`` and cumulative ``usage.output_tokens``)
and ``message_stop``. ``ping`` events may appear anywhere; ``error`` events
(e.g. ``overloaded_error``) can arrive mid-stream.

Requests use API version ``2026-10-21``, which rejects sampling parameters, so
``temperature`` is not sent.
"""

from __future__ import annotations

from typing import Any

from kairo.assistant.interfaces import ToolCallRequest
from kairo.models.dialects.base import (
    CallSpec,
    Delta,
    Finish,
    HttpRequest,
    TextDelta,
    ToolCallDone,
    ToolCallStarted,
    UsageDelta,
    assistant_tool_calls,
    b64,
    image_mime,
    load_json,
    parse_arguments,
    tool_result_value,
)
from kairo.models.dialects.headers import auth_headers
from kairo.models.errors import (
    ModelError,
    ProviderAuthError,
    ProviderRequestError,
    ProviderUnavailable,
    RateLimited,
    StreamProtocolError,
)
from kairo.models.sse import SSEEvent

_STOP_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "length",
    "refusal": "refusal",
    "pause_turn": "pause",
}


def _blocks(m: Any, call: CallSpec) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    if m.role == "tool":
        value = tool_result_value(m.content)
        block: dict[str, Any] = {
            "type": "tool_result",
            "tool_use_id": m.tool_call_id,
            "content": m.content,
        }
        if isinstance(value, dict) and value.get("ok") is False:
            block["is_error"] = True
        return [block]
    for img in m.images:
        blocks.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": image_mime(img),
                    "data": b64(img),
                },
            }
        )
    calls = assistant_tool_calls(m) if m.role == "assistant" else []
    text = m.content if (not calls or m.tool_calls) else ""
    if text:
        blocks.append({"type": "text", "text": text})
    for c in calls:
        blocks.append(
            {
                "type": "tool_use",
                "id": c.id,
                "name": call.names.wire(c.name),
                "input": c.arguments,
            }
        )
    return blocks


def convert(call: CallSpec) -> tuple[list[str], list[dict[str, Any]]]:
    """Return (system texts, messages) with consecutive same-role turns merged."""
    system: list[str] = []
    out: list[dict[str, Any]] = []
    for m in call.messages:
        if m.role == "system":
            if m.content:
                system.append(m.content)
            continue
        role = "assistant" if m.role == "assistant" else "user"
        blocks = _blocks(m, call)
        if not blocks:
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": blocks})
    for msg in out:  # tool results must lead their user turn
        if msg["role"] == "user":
            msg["content"].sort(key=lambda b: b["type"] != "tool_result")
    return system, out


class AnthropicDialect:
    name = "anthropic"

    def build_request(self, call: CallSpec) -> HttpRequest:
        system, messages = convert(call)
        payload: dict[str, Any] = {
            "model": call.model,
            "max_tokens": call.max_tokens,
            "messages": messages,
            "stream": True,
        }
        if system:
            # One stable block with a cache breakpoint: the system prompt is the
            # long-lived prefix (spec 6.4, prompt caching).
            payload["system"] = [
                {
                    "type": "text",
                    "text": "\n\n".join(system),
                    "cache_control": {"type": "ephemeral"},
                }
            ]
        if call.tools:
            tools = [
                {
                    "name": call.names.wire(t["name"]),
                    "description": t["description"],
                    "input_schema": t["parameters"],
                    "eager_input_streaming": True,
                }
                for t in call.tools
            ]
            tools[-1]["cache_control"] = {"type": "ephemeral"}
            payload["tools"] = tools
            payload["tool_choice"] = {"type": "auto"}
        headers = {"content-type": "application/json", "accept": "text/event-stream"}
        headers.update(auth_headers(call.provider, call.key))
        url = f"{call.provider.base_url}/v1/messages"
        return HttpRequest("POST", url, headers, payload)

    def parser(self, call: CallSpec) -> "AnthropicStreamParser":
        return AnthropicStreamParser(call)


class AnthropicStreamParser:
    def __init__(self, call: CallSpec) -> None:
        self._names = call.names
        self._tools: dict[int, dict[str, Any]] = {}
        self._stopped = False

    def feed(self, event: SSEEvent) -> list[Delta]:
        if not event.data.strip():
            return []
        msg = load_json(event.data)
        if not isinstance(msg, dict):
            return []
        kind = msg.get("type") or event.event
        if kind == "error":
            raise anthropic_error(msg.get("error") or {})
        if kind == "message_start":
            usage = (msg.get("message") or {}).get("usage") or {}
            return [_usage(usage)] if usage else []
        if kind == "content_block_start":
            return self._block_start(msg)
        if kind == "content_block_delta":
            return self._block_delta(msg)
        if kind == "content_block_stop":
            return self._block_stop(int(msg.get("index", -1)))
        if kind == "message_delta":
            out: list[Delta] = []
            if msg.get("usage"):
                out.append(_usage(msg["usage"]))
            reason = (msg.get("delta") or {}).get("stop_reason")
            if reason:
                out.append(Finish(_STOP_REASONS.get(reason, str(reason))))
            return out
        if kind == "message_stop":
            self._stopped = True
        return []  # ping and unknown future event types are ignored

    def _block_start(self, msg: dict[str, Any]) -> list[Delta]:
        idx = int(msg.get("index", -1))
        block = msg.get("content_block") or {}
        if block.get("type") == "tool_use":
            self._tools[idx] = {
                "id": str(block.get("id", "")),
                "name": str(block.get("name", "")),
                "parts": [],
                "initial": block.get("input") or {},
            }
            return [ToolCallStarted(idx)]
        if block.get("type") == "text" and block.get("text"):
            return [TextDelta(str(block["text"]))]
        return []

    def _block_delta(self, msg: dict[str, Any]) -> list[Delta]:
        delta = msg.get("delta") or {}
        dtype = delta.get("type")
        if dtype == "text_delta":
            text = delta.get("text") or ""
            return [TextDelta(text)] if text else []
        if dtype == "input_json_delta":
            slot = self._tools.get(int(msg.get("index", -1)))
            if slot is None:
                raise StreamProtocolError("input_json_delta for an unknown block")
            slot["parts"].append(delta.get("partial_json") or "")
        return []

    def _block_stop(self, idx: int) -> list[Delta]:
        slot = self._tools.pop(idx, None)
        if slot is None:
            return []
        raw = "".join(slot["parts"])
        args = parse_arguments(raw) if raw.strip() else dict(slot["initial"])
        name = self._names.canonical(slot["name"])
        return [ToolCallDone(ToolCallRequest(slot["id"], name, args))]

    def end(self) -> list[Delta]:
        if not self._stopped:
            raise ProviderUnavailable("stream ended before message_stop")
        return []


def _usage(usage: dict[str, Any]) -> UsageDelta:
    cached = usage.get("cache_read_input_tokens")
    created = usage.get("cache_creation_input_tokens") or 0
    inp = usage.get("input_tokens")
    total_in = None if inp is None else int(inp) + int(cached or 0) + int(created)
    return UsageDelta(total_in, usage.get("output_tokens"), cached)


def anthropic_error(err: dict[str, Any]) -> ModelError:
    etype = str(err.get("type", "api_error"))
    msg = f"{etype}: {err.get('message', '')}".strip()
    if etype == "rate_limit_error":
        return RateLimited(msg, status=429)
    if etype in ("overloaded_error", "api_error", "timeout_error"):
        return ProviderUnavailable(msg, status=529 if "overload" in etype else 500)
    if etype in ("authentication_error", "permission_error", "not_found_error"):
        return ProviderAuthError(msg)
    if etype in ("invalid_request_error", "request_too_large"):
        return ProviderRequestError(msg, status=400)
    return StreamProtocolError(msg)


__all__ = ["AnthropicDialect", "AnthropicStreamParser", "anthropic_error", "convert"]
