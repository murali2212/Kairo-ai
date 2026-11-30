"""OpenAI chat-completions dialect (streaming SSE).

Used by OpenAI, Azure OpenAI (v1 API), every OpenAI-compatible cloud (Groq,
Cerebras, OpenRouter, DeepSeek, Mistral, xAI, Together, Fireworks, Perplexity)
and local servers (Ollama ``/v1``, LM Studio, llama.cpp ``llama-server``, vLLM).

Stream format (platform.openai.com/docs/api-reference/chat-streaming): each
``data:`` line is a ``chat.completion.chunk``; ``choices[0].delta`` carries
``content`` and ``tool_calls`` fragments keyed by ``index`` (the first fragment
of a call has ``id`` and ``function.name``; later ones append to
``function.arguments``); ``finish_reason`` closes the choice; with
``stream_options.include_usage`` a final chunk has ``usage`` and empty
``choices``; the stream ends with ``data: [DONE]``.
"""

from __future__ import annotations

import json
import re
from typing import Any

from kairo.assistant.interfaces import ChatMessage, ToolCallRequest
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
)
from kairo.models.dialects.headers import auth_headers
from kairo.models.errors import (
    ProviderUnavailable,
    StreamProtocolError,
    error_for_status,
)
from kairo.models.sse import SSEEvent

# OpenAI reasoning models reject a non-default temperature.
_REASONING = re.compile(r"^(o\d|gpt-5)", re.IGNORECASE)


def _content(m: ChatMessage) -> Any:
    if not m.images:
        return m.content
    parts: list[dict[str, Any]] = []
    if m.content:
        parts.append({"type": "text", "text": m.content})
    for img in m.images:
        url = f"data:{image_mime(img)};base64,{b64(img)}"
        parts.append({"type": "image_url", "image_url": {"url": url}})
    return parts


def convert_messages(call: CallSpec) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    prev_was_assistant = False
    for m in call.messages:
        calls = assistant_tool_calls(m) if m.role == "assistant" else []
        if calls:
            wire_calls = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {
                        "name": call.names.wire(c.name),
                        "arguments": _dumps(c.arguments),
                    },
                }
                for c in calls
            ]
            text = m.content if m.tool_calls else ""  # legacy form: content is JSON
            if prev_was_assistant and out:
                last = out[-1]
                last.setdefault("tool_calls", []).extend(wire_calls)
                if text:
                    last["content"] = (last.get("content") or "") + text
            else:
                out.append(
                    {
                        "role": "assistant",
                        "content": text or None,
                        "tool_calls": wire_calls,
                    }
                )
            prev_was_assistant = True
            continue
        if m.role == "tool":
            out.append(
                {"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content}
            )
        else:
            msg: dict[str, Any] = {"role": m.role, "content": _content(m)}
            if m.name and m.role == "user":
                msg["name"] = m.name
            out.append(msg)
        prev_was_assistant = m.role == "assistant"
    return out


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class OpenAIDialect:
    name = "openai"

    def build_request(self, call: CallSpec) -> HttpRequest:
        spec = call.provider
        payload: dict[str, Any] = {
            "model": call.model,
            "messages": convert_messages(call),
            "stream": True,
        }
        native_openai = spec.name in ("openai", "azure-openai")
        if native_openai:
            payload["max_completion_tokens"] = call.max_tokens
        else:
            payload["max_tokens"] = call.max_tokens
        if not (native_openai and _REASONING.match(call.model)):
            payload["temperature"] = call.temperature
        if call.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": call.names.wire(t["name"]),
                        "description": t["description"],
                        "parameters": t["parameters"],
                    },
                }
                for t in call.tools
            ]
            payload["tool_choice"] = "auto"
        if spec.stream_usage:
            payload["stream_options"] = {"include_usage": True}
        headers = {"content-type": "application/json", "accept": "text/event-stream"}
        headers.update(auth_headers(spec, call.key))
        return HttpRequest(
            "POST", f"{spec.base_url}/chat/completions", headers, payload
        )

    def parser(self, call: CallSpec) -> "OpenAIStreamParser":
        return OpenAIStreamParser(call)


class OpenAIStreamParser:
    def __init__(self, call: CallSpec) -> None:
        self._names = call.names
        self._slots: dict[int, dict[str, Any]] = {}
        self._ids: dict[str, int] = {}
        self._last_index = -1
        self._finished = False
        self._done = False
        self._emitted_calls = False

    def feed(self, event: SSEEvent) -> list[Delta]:
        data = event.data.strip()
        if not data:
            return []
        if data == "[DONE]":
            self._done = True
            return self._flush_calls()
        chunk = load_json(data)
        if not isinstance(chunk, dict):
            return []
        if chunk.get("error"):
            raise _stream_error(chunk["error"])
        out: list[Delta] = []
        for choice in (chunk.get("choices") or [])[:1]:
            delta = choice.get("delta") or {}
            text = delta.get("content")
            if isinstance(text, str) and text:
                out.append(TextDelta(text))
            for frag in delta.get("tool_calls") or []:
                out.extend(self._tool_fragment(frag))
            reason = choice.get("finish_reason")
            if reason:
                self._finished = True
                out.extend(self._flush_calls())
                out.append(Finish(str(reason)))
        usage = chunk.get("usage") or (chunk.get("x_groq") or {}).get("usage")
        if isinstance(usage, dict):
            details = usage.get("prompt_tokens_details") or {}
            out.append(
                UsageDelta(
                    input_tokens=usage.get("prompt_tokens"),
                    output_tokens=usage.get("completion_tokens"),
                    cached_tokens=details.get("cached_tokens"),
                )
            )
        return out

    def _tool_fragment(self, frag: dict[str, Any]) -> list[Delta]:
        idx = frag.get("index")
        cid = frag.get("id")
        if not isinstance(idx, int):
            if cid and cid not in self._ids:
                idx = len(self._slots)
            else:
                idx = self._ids.get(cid, self._last_index) if cid else self._last_index
            idx = max(idx, 0)
        out: list[Delta] = []
        slot = self._slots.get(idx)
        if slot is None:
            slot = {"id": "", "name": "", "args": []}
            self._slots[idx] = slot
            out.append(ToolCallStarted(idx))
        if cid:
            slot["id"] = cid
            self._ids[cid] = idx
        fn = frag.get("function") or {}
        if fn.get("name"):
            slot["name"] += fn["name"] if not slot["name"] else ""
        args = fn.get("arguments")
        if isinstance(args, str):
            slot["args"].append(args)
        elif isinstance(args, dict):  # some local servers send an object
            slot["args"].append(_dumps(args))
        self._last_index = idx
        return out

    def _flush_calls(self) -> list[Delta]:
        if self._emitted_calls or not self._slots:
            return []
        self._emitted_calls = True
        out: list[Delta] = []
        for i in sorted(self._slots):
            slot = self._slots[i]
            if not slot["name"]:
                raise StreamProtocolError("tool call without a function name")
            out.append(
                ToolCallDone(
                    ToolCallRequest(
                        id=slot["id"] or f"call_{i}",
                        name=self._names.canonical(slot["name"]),
                        arguments=parse_arguments("".join(slot["args"])),
                    )
                )
            )
        return out

    def end(self) -> list[Delta]:
        if not (self._done or self._finished):
            raise ProviderUnavailable("stream ended before the response was complete")
        return self._flush_calls()


def _stream_error(err: Any) -> Exception:
    if isinstance(err, dict):
        msg = str(err.get("message") or err.get("type") or "provider error")
        code = err.get("code")
        status = code if isinstance(code, int) else None
        if status:
            return error_for_status(status, msg)
        return StreamProtocolError(msg)
    return StreamProtocolError(str(err))


__all__ = ["OpenAIDialect", "OpenAIStreamParser", "convert_messages"]
