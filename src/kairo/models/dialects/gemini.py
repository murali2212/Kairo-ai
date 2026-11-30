"""Google Gemini ``streamGenerateContent`` dialect (``?alt=sse``).

Stream format (ai.google.dev/api/generate-content): every ``data:`` event is a
full ``GenerateContentResponse`` with ``candidates[0].content.parts`` (``text``,
``functionCall {name, args, id?}``, thought parts flagged ``thought: true``),
``finishReason`` on the last chunk and cumulative ``usageMetadata``.

Gemini 3 models attach a ``thoughtSignature`` to function-call parts and
require it back on the next turn; signatures are remembered per call id in the
per-provider ``CallSpec.state`` and replayed.
"""

from __future__ import annotations

import itertools
from collections import OrderedDict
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
    ProviderUnavailable,
    StreamProtocolError,
    error_for_status,
)
from kairo.models.sse import SSEEvent

_SCHEMA_KEYS = {
    "type",
    "description",
    "properties",
    "required",
    "items",
    "enum",
    "format",
    "nullable",
    "minimum",
    "maximum",
    "minItems",
    "maxItems",
    "anyOf",
}
_FINISH = {
    "STOP": "stop",
    "MAX_TOKENS": "length",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
    "PROHIBITED_CONTENT": "content_filter",
}
_SIG_KEY = "gemini_signatures"
_SIG_LIMIT = 256
_ids = itertools.count(1)


def sanitize_schema(schema: Any) -> Any:
    """Keep only the OpenAPI-subset keys Gemini's ``Schema`` accepts."""
    if isinstance(schema, list):
        return [sanitize_schema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key not in _SCHEMA_KEYS:
            continue
        if key == "properties" and isinstance(value, dict):
            out[key] = {k: sanitize_schema(v) for k, v in value.items()}
        elif key in ("items", "anyOf"):
            out[key] = sanitize_schema(value)
        else:
            out[key] = value
    if out.get("required") == []:
        out.pop("required")
    return out


def _signatures(call: CallSpec) -> "OrderedDict[str, str]":
    sigs = call.state.get(_SIG_KEY)
    if not isinstance(sigs, OrderedDict):
        sigs = OrderedDict()
        call.state[_SIG_KEY] = sigs
    return sigs


def convert(call: CallSpec) -> tuple[list[str], list[dict[str, Any]]]:
    system: list[str] = []
    contents: list[dict[str, Any]] = []
    names_by_id: dict[str, str] = {}
    sigs = _signatures(call)
    for m in call.messages:
        if m.role == "system":
            if m.content:
                system.append(m.content)
            continue
        parts: list[dict[str, Any]] = []
        role = "model" if m.role == "assistant" else "user"
        if m.role == "tool":
            name = m.name or names_by_id.get(m.tool_call_id, "")
            value = tool_result_value(m.content)
            response = value if isinstance(value, dict) else {"result": value}
            fr: dict[str, Any] = {"name": call.names.wire(name), "response": response}
            if m.tool_call_id:
                fr["id"] = m.tool_call_id
            parts.append({"functionResponse": fr})
        else:
            calls = assistant_tool_calls(m) if m.role == "assistant" else []
            text = m.content if (not calls or m.tool_calls) else ""
            if text:
                parts.append({"text": text})
            for img in m.images:
                parts.append(
                    {"inlineData": {"mimeType": image_mime(img), "data": b64(img)}}
                )
            for c in calls:
                names_by_id[c.id] = c.name
                part: dict[str, Any] = {
                    "functionCall": {
                        "name": call.names.wire(c.name),
                        "args": c.arguments,
                        "id": c.id,
                    }
                }
                if c.id in sigs:
                    part["thoughtSignature"] = sigs[c.id]
                parts.append(part)
        if not parts:
            continue
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": parts})
    return system, contents


class GeminiDialect:
    name = "gemini"

    def build_request(self, call: CallSpec) -> HttpRequest:
        system, contents = convert(call)
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "maxOutputTokens": call.max_tokens,
                "temperature": call.temperature,
            },
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system)}]}
        if call.tools:
            payload["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": call.names.wire(t["name"]),
                            "description": t["description"],
                            "parameters": sanitize_schema(t["parameters"]),
                        }
                        for t in call.tools
                    ]
                }
            ]
            payload["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
        headers = {"content-type": "application/json", "accept": "text/event-stream"}
        headers.update(auth_headers(call.provider, call.key))
        model = call.model.removeprefix("models/")
        url = f"{call.provider.base_url}/models/{model}:streamGenerateContent?alt=sse"
        return HttpRequest("POST", url, headers, payload)

    def parser(self, call: CallSpec) -> "GeminiStreamParser":
        return GeminiStreamParser(call)


class GeminiStreamParser:
    def __init__(self, call: CallSpec) -> None:
        self._names = call.names
        self._sigs = _signatures(call)
        self._finished = False
        self._calls = 0

    def feed(self, event: SSEEvent) -> list[Delta]:
        if not event.data.strip():
            return []
        chunk = load_json(event.data)
        if isinstance(chunk, list):  # non-SSE JSON array form, tolerated
            return [d for c in chunk for d in self._chunk(c)]
        return self._chunk(chunk)

    def _chunk(self, chunk: Any) -> list[Delta]:
        if not isinstance(chunk, dict):
            return []
        if chunk.get("error"):
            err = chunk["error"]
            code = err.get("code") if isinstance(err, dict) else None
            msg = str(err.get("message", err)) if isinstance(err, dict) else str(err)
            if isinstance(code, int):
                raise error_for_status(code, msg)
            raise StreamProtocolError(msg)
        out: list[Delta] = []
        candidates = chunk.get("candidates") or []
        if not candidates:
            block = (chunk.get("promptFeedback") or {}).get("blockReason")
            if block:
                raise StreamProtocolError(f"prompt blocked by the provider: {block}")
        for cand in candidates[:1]:
            for part in (cand.get("content") or {}).get("parts") or []:
                out.extend(self._part(part))
            reason = cand.get("finishReason")
            if reason:
                self._finished = True
                mapped = _FINISH.get(str(reason), str(reason).lower())
                if mapped == "stop" and self._calls:
                    mapped = "tool_calls"
                out.append(Finish(mapped))
        meta = chunk.get("usageMetadata")
        if isinstance(meta, dict):
            output = meta.get("candidatesTokenCount")
            thoughts = meta.get("thoughtsTokenCount")
            if output is not None or thoughts is not None:
                output = int(output or 0) + int(thoughts or 0)
            out.append(
                UsageDelta(
                    meta.get("promptTokenCount"),
                    output,
                    meta.get("cachedContentTokenCount"),
                )
            )
        return out

    def _part(self, part: dict[str, Any]) -> list[Delta]:
        if part.get("thought"):
            return []
        fc = part.get("functionCall")
        if isinstance(fc, dict):
            cid = str(fc.get("id") or f"call_gm{next(_ids)}")
            sig = part.get("thoughtSignature")
            if isinstance(sig, str):
                self._sigs[cid] = sig
                while len(self._sigs) > _SIG_LIMIT:
                    self._sigs.popitem(last=False)
            idx = self._calls
            self._calls += 1
            name = self._names.canonical(str(fc.get("name", "")))
            args = parse_arguments(fc.get("args") or {})
            return [
                ToolCallStarted(idx),
                ToolCallDone(ToolCallRequest(cid, name, args)),
            ]
        text = part.get("text")
        return [TextDelta(text)] if isinstance(text, str) and text else []

    def end(self) -> list[Delta]:
        if not self._finished:
            raise ProviderUnavailable("stream ended before finishReason")
        return []


__all__ = ["GeminiDialect", "GeminiStreamParser", "convert", "sanitize_schema"]
