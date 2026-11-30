"""Streaming dialects end to end through HttpBackend + Hub (mocked HTTP).

Fixtures are synthesised from the providers' documented stream formats:
OpenAI chat.completion.chunk SSE, Anthropic Messages SSE, Gemini
streamGenerateContent?alt=sse.
"""

from __future__ import annotations

import json

import httpx
import pytest

from kairo.assistant.interfaces import ChatMessage, ToolCallRequest
from kairo.models.tools import tools_from_catalog

from .conftest import ChunkStream, collect, make_hub, split_bytes, sse, user

pytestmark = pytest.mark.asyncio

TOOLS = tools_from_catalog(["windows.place", "apps.open"])


def _chunk(delta=None, finish=None, usage=None, choices=True):  # noqa: ANN001, ANN202
    c: dict = {"id": "chatcmpl-1", "object": "chat.completion.chunk"}
    c["choices"] = (
        [{"index": 0, "delta": delta or {}, "finish_reason": finish}] if choices else []
    )
    if usage:
        c["usage"] = usage
    return c


OPENAI_TOOL_STREAM = sse(
    _chunk({"role": "assistant", "content": ""}),
    _chunk({"content": "Moving "}),
    _chunk({"content": ""}),  # empty delta
    _chunk({"content": "Chrome → left ✓"}),
    _chunk(
        {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "call_a",
                    "type": "function",
                    "function": {"name": "windows__place", "arguments": ""},
                }
            ]
        }
    ),
    _chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"app": "chr'}}]}),
    _chunk(
        {
            "tool_calls": [
                {
                    "index": 1,
                    "id": "call_b",
                    "type": "function",
                    "function": {"name": "apps__open", "arguments": "{}"},
                }
            ]
        }
    ),
    _chunk({"tool_calls": [{"index": 0, "function": {"arguments": 'ome", "posi'}}]}),
    _chunk({"tool_calls": [{"index": 0, "function": {"arguments": 'tion": "left"}'}}]}),
    _chunk(finish="tool_calls"),
    _chunk(
        usage={
            "prompt_tokens": 120,
            "completion_tokens": 30,
            "prompt_tokens_details": {"cached_tokens": 100},
        },
        choices=False,
    ),
    "[DONE]",
)


def _openai_handler(body: bytes, seen: list, status: int = 200):  # noqa: ANN202
    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(
            status,
            stream=ChunkStream(split_bytes(body, 37)),
            headers={"content-type": "text/event-stream"},
        )

    return handler


async def test_openai_tool_calls_assembled_across_chunks() -> None:
    seen: list[httpx.Request] = []
    hub = make_hub(
        _openai_handler(OPENAI_TOOL_STREAM, seen), roles={"smart": ["openai:gpt-4o"]}
    )
    events = await collect(hub.stream("smart", user("left"), tools=TOOLS))
    kinds = [e.kind for e in events]
    assert kinds == ["token", "token", "tool_call", "tool_call", "done"]
    assert (
        "".join(e.text for e in events if e.kind == "token") == "Moving Chrome → left ✓"
    )
    calls = [e.tool_call for e in events if e.kind == "tool_call"]
    assert calls[0] == ToolCallRequest(
        "call_a", "windows.place", {"app": "chrome", "position": "left"}
    )
    assert calls[1] == ToolCallRequest("call_b", "apps.open", {})
    done = events[-1]
    assert done.model == "openai:gpt-4o"
    assert done.usage["input_tokens"] == 120 and done.usage["output_tokens"] == 30
    assert done.usage["finish_reason"] == "tool_calls"
    assert done.usage["estimated"] is False
    assert done.usage["cost_usd"] == pytest.approx(120 / 1e6 * 2.5 + 30 / 1e6 * 10)
    body = json.loads(seen[0].content)
    assert seen[0].headers["authorization"] == "Bearer sk-test-openai-123456"
    assert body["tools"][0]["function"]["name"] == "windows__place"
    assert body["stream_options"] == {"include_usage": True}
    assert body["max_completion_tokens"] == 1024 and body["temperature"] == 0.3


async def test_openai_reasoning_model_omits_temperature() -> None:
    seen: list = []
    hub = make_hub(
        _openai_handler(sse(_chunk({"content": "hi"}, "stop"), "[DONE]"), seen),
        roles={"fast": ["openai:gpt-5-mini"]},
    )
    await collect(hub.stream("fast", user("x")))
    assert "temperature" not in json.loads(seen[0].content)


async def test_openai_compatible_message_conversion_with_tool_history() -> None:
    seen: list = []
    hub = make_hub(
        _openai_handler(sse(_chunk({"content": "ok"}, "stop"), "[DONE]"), seen),
        roles={"fast": ["groq:meta-llama/llama-4-scout"]},
    )
    call = ToolCallRequest("c1", "windows.place", {"app": "chrome"})
    msgs = [
        ChatMessage("system", "sys"),
        ChatMessage("user", "look", images=[b"\x89PNG\r\n\x1a\nrest"]),
        ChatMessage("assistant", "doing it", tool_calls=[call]),
        ChatMessage("tool", '{"ok": true}', name="windows.place", tool_call_id="c1"),
    ]
    events = await collect(hub.stream("fast", msgs))
    assert events[-1].kind == "done"
    wire = json.loads(seen[0].content)
    assert seen[0].url == "https://api.groq.com/openai/v1/chat/completions"
    assert wire["max_tokens"] == 1024
    m = wire["messages"]
    assert m[1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert m[2] == {
        "role": "assistant",
        "content": "doing it",
        "tool_calls": [
            {
                "id": "c1",
                "type": "function",
                "function": {"name": "windows__place", "arguments": '{"app":"chrome"}'},
            }
        ],
    }
    assert m[3] == {"role": "tool", "tool_call_id": "c1", "content": '{"ok": true}'}


async def test_legacy_tool_call_message_convention_is_converted() -> None:
    seen: list = []
    hub = make_hub(
        _openai_handler(sse(_chunk({"content": "ok"}, "stop"), "[DONE]"), seen),
        roles={"fast": ["openai:gpt-4o"]},
    )
    legacy = ChatMessage(
        "assistant",
        json.dumps(
            {"tool_call": {"id": "c9", "name": "apps.open", "arguments": {"name": "x"}}}
        ),
        name="apps.open",
        tool_call_id="c9",
    )
    await collect(hub.stream("fast", [ChatMessage("user", "hi"), legacy]))
    tc = json.loads(seen[0].content)["messages"][1]["tool_calls"][0]
    assert tc["id"] == "c9" and tc["function"]["name"] == "apps__open"
    assert json.loads(tc["function"]["arguments"]) == {"name": "x"}


async def test_openai_midstream_disconnect_after_tokens_is_error_not_fallback() -> None:
    body = sse(_chunk({"content": "Hel"}), _chunk({"content": "lo"}))

    def handler(req: httpx.Request) -> httpx.Response:
        if "groq" in str(req.url):
            return httpx.Response(
                200,
                stream=ChunkStream([body], httpx.RemoteProtocolError("peer closed")),
            )
        raise AssertionError("must not fall back after output")

    hub = make_hub(handler, roles={"fast": ["groq:m", "openai:gpt-4o"]})
    events = await collect(hub.stream("fast", user("x")))
    assert [e.kind for e in events] == ["token", "token", "error"]
    assert "RemoteProtocolError" in events[-1].error


async def test_openai_stream_without_done_marker_falls_back() -> None:
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.host)
        if req.url.host == "api.groq.com":
            return httpx.Response(200, content=sse(_chunk({"role": "assistant"})))
        return httpx.Response(
            200, content=sse(_chunk({"content": "B"}, "stop"), "[DONE]")
        )

    hub = make_hub(handler, roles={"fast": ["groq:m", "openai:gpt-4o"]})
    events = await collect(hub.stream("fast", user("x")))
    assert [e.kind for e in events] == ["token", "done"]
    assert calls == ["api.groq.com", "api.openai.com"]
    assert "ended before" in events[-1].usage["fallbacks"][0]


async def test_openai_error_event_in_stream_and_malformed_args() -> None:
    err = sse({"error": {"message": "upstream overloaded", "code": 502}})
    bad = sse(
        _chunk(
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "x",
                        "function": {"name": "apps__open", "arguments": "{not json"},
                    }
                ]
            },
            "tool_calls",
        ),
        "[DONE]",
    )

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=err if req.url.host == "api.groq.com" else bad
        )

    hub = make_hub(handler, roles={"fast": ["groq:m", "openai:gpt-4o"]})
    events = await collect(hub.stream("fast", user("x"), tools=TOOLS))
    assert events[-1].kind == "error"
    assert "malformed tool arguments" in events[-1].error


ANTHROPIC_EVENTS = [
    (
        "message_start",
        {
            "type": "message_start",
            "message": {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "content": [],
                "usage": {
                    "input_tokens": 50,
                    "cache_read_input_tokens": 200,
                    "output_tokens": 1,
                },
            },
        },
    ),
    ("ping", {"type": "ping"}),
    (
        "content_block_start",
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "thinking", "thinking": ""},
        },
    ),
    (
        "content_block_delta",
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "thinking_delta", "thinking": "hmm"},
        },
    ),
    ("content_block_stop", {"type": "content_block_stop", "index": 0}),
    (
        "content_block_start",
        {
            "type": "content_block_start",
            "index": 1,
            "content_block": {"type": "text", "text": ""},
        },
    ),
    (
        "content_block_delta",
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "text_delta", "text": "Sure — "},
        },
    ),
    (
        "content_block_delta",
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "text_delta", "text": "日本語"},
        },
    ),
    ("content_block_stop", {"type": "content_block_stop", "index": 1}),
    (
        "content_block_start",
        {
            "type": "content_block_start",
            "index": 2,
            "content_block": {
                "type": "tool_use",
                "id": "toolu_1",
                "name": "windows__place",
                "input": {},
            },
        },
    ),
    (
        "content_block_delta",
        {
            "type": "content_block_delta",
            "index": 2,
            "delta": {"type": "input_json_delta", "partial_json": ""},
        },
    ),
    (
        "content_block_delta",
        {
            "type": "content_block_delta",
            "index": 2,
            "delta": {
                "type": "input_json_delta",
                "partial_json": '{"app": "code", "pos',
            },
        },
    ),
    (
        "content_block_delta",
        {
            "type": "content_block_delta",
            "index": 2,
            "delta": {"type": "input_json_delta", "partial_json": 'ition": "right"}'},
        },
    ),
    ("content_block_stop", {"type": "content_block_stop", "index": 2}),
    (
        "message_delta",
        {
            "type": "message_delta",
            "delta": {"stop_reason": "tool_use"},
            "usage": {"output_tokens": 42},
        },
    ),
    ("message_stop", {"type": "message_stop"}),
]


def _anthropic_body(events=ANTHROPIC_EVENTS) -> bytes:  # noqa: ANN001
    return sse(*[e[1] for e in events], event_names=[e[0] for e in events])


async def test_anthropic_stream_text_tool_use_and_usage() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(
            200, stream=ChunkStream(split_bytes(_anthropic_body(), 29))
        )

    hub = make_hub(handler, roles={"smart": ["anthropic:claude-sonnet-5-5"]})
    call = ToolCallRequest("toolu_0", "apps.open", {"name": "code"})
    msgs = [
        ChatMessage("system", "You are Kairo."),
        ChatMessage("user", "open code", images=[b"\xff\xd8\xff\xe0jpeg"]),
        ChatMessage("assistant", "", tool_calls=[call]),
        ChatMessage("tool", '{"ok": false, "error": "x"}', tool_call_id="toolu_0"),
    ]
    events = await collect(hub.stream("smart", msgs, tools=TOOLS))
    assert [e.kind for e in events] == ["token", "token", "tool_call", "done"]
    assert events[0].text + events[1].text == "Sure — 日本語"
    assert events[2].tool_call == ToolCallRequest(
        "toolu_1", "windows.place", {"app": "code", "position": "right"}
    )
    usage = events[-1].usage
    assert usage["input_tokens"] == 250 and usage["output_tokens"] == 42
    assert usage["finish_reason"] == "tool_calls"
    req = seen[0]
    assert str(req.url) == "https://api.anthropic.com/v1/messages"
    assert req.headers["x-api-key"] == "sk-ant-test-123456"
    assert req.headers["anthropic-version"] == "2026-10-21"
    body = json.loads(req.content)
    assert "temperature" not in body
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["tools"][0]["name"] == "windows__place"
    assert body["tools"][0]["input_schema"]["required"] == ["app", "position"]
    assert body["messages"][0]["content"][0]["source"]["media_type"] == "image/jpeg"
    assert body["messages"][1]["content"] == [
        {
            "type": "tool_use",
            "id": "toolu_0",
            "name": "apps__open",
            "input": {"name": "code"},
        }
    ]
    result = body["messages"][2]["content"][0]
    assert result["type"] == "tool_result" and result["is_error"] is True


@pytest.mark.parametrize(
    ("etype", "fallback"),
    [
        ("overloaded_error", True),
        ("rate_limit_error", True),
        ("invalid_request_error", False),
    ],
)
async def test_anthropic_error_event_before_output(etype: str, fallback: bool) -> None:
    err = sse(
        {"type": "message_start", "message": {"usage": {"input_tokens": 3}}},
        {"type": "error", "error": {"type": etype, "message": "nope"}},
        event_names=["message_start", "error"],
    )
    ok = sse(_chunk({"content": "fine"}, "stop"), "[DONE]")

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=err if "anthropic" in str(req.url) else ok)

    hub = make_hub(handler, roles={"smart": ["anthropic:claude-x", "openai:gpt-4o"]})
    events = await collect(hub.stream("smart", user("x")))
    if fallback:
        assert [e.kind for e in events] == ["token", "done"]
        assert events[-1].model == "openai:gpt-4o"
    else:
        assert [e.kind for e in events] == ["error"]
        assert etype in events[0].error


async def test_anthropic_truncated_stream_after_text_errors() -> None:
    body = _anthropic_body(ANTHROPIC_EVENTS[:8])
    hub = make_hub(
        lambda r: httpx.Response(200, content=body),
        roles={"smart": ["anthropic:claude-x", "openai:gpt-4o"]},
    )
    events = await collect(hub.stream("smart", user("x")))
    assert [e.kind for e in events] == ["token", "token", "error"]
    assert "message_stop" in events[-1].error


GEMINI_BODY = sse(
    {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [
                        {"text": "thinking...", "thought": True},
                        {"text": "Ça va "},
                    ],
                }
            }
        ]
    },
    {"candidates": [{"content": {"role": "model", "parts": [{"text": ""}]}}]},
    {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [
                        {
                            "functionCall": {
                                "name": "apps__open",
                                "args": {"name": "spotify"},
                            },
                            "thoughtSignature": "c2lnLTE=",
                        }
                    ],
                },
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 11,
            "candidatesTokenCount": 7,
            "thoughtsTokenCount": 3,
        },
    },
)


async def test_gemini_stream_function_call_and_signature_replay() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, stream=ChunkStream(split_bytes(GEMINI_BODY, 50)))

    hub = make_hub(handler, roles={"fast": ["google:gemini-2.5-flash"]})
    events = await collect(hub.stream("fast", user("play"), tools=TOOLS))
    assert [e.kind for e in events] == ["token", "tool_call", "done"]
    assert events[0].text == "Ça va "
    call = events[1].tool_call
    assert call.name == "apps.open" and call.arguments == {"name": "spotify"}
    assert events[-1].usage["output_tokens"] == 10
    assert events[-1].usage["finish_reason"] == "tool_calls"
    req = seen[0]
    assert req.url.path.endswith("/models/gemini-2.5-flash:streamGenerateContent")
    assert req.url.params["alt"] == "sse" and "key" not in req.url.params
    assert req.headers["x-goog-api-key"] == "AIza-test-123456"
    body = json.loads(req.content)
    decl = body["tools"][0]["functionDeclarations"][0]
    assert decl["name"] == "windows__place"
    assert "additionalProperties" not in json.dumps(decl)
    assert body["systemInstruction"] == {"parts": [{"text": "be brief"}]}
    # second turn replays the thought signature and maps the tool result
    history = [
        *user("play"),
        ChatMessage("assistant", "", tool_calls=[call]),
        ChatMessage("tool", '"done"', name="apps.open", tool_call_id=call.id),
    ]
    await collect(hub.stream("fast", history, tools=TOOLS))
    contents = json.loads(seen[1].content)["contents"]
    fc_part = contents[1]["parts"][0]
    assert fc_part["thoughtSignature"] == "c2lnLTE="
    assert contents[2]["parts"][0]["functionResponse"] == {
        "name": "apps__open",
        "response": {"result": "done"},
        "id": call.id,
    }


async def test_gemini_http_errors_map_and_fall_back() -> None:
    hits: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        hits.append(req.url.host)
        if "googleapis" in req.url.host:
            return httpx.Response(
                429,
                json={"error": {"code": 429, "message": "quota"}},
                headers={"retry-after": "12"},
            )
        return httpx.Response(
            200, content=sse(_chunk({"content": "x"}, "stop"), "[DONE]")
        )

    hub = make_hub(
        handler, roles={"fast": ["google:gemini-2.5-flash", "openai:gpt-4o"]}
    )
    events = await collect(hub.stream("fast", user("x")))
    assert (
        events[-1].kind == "done"
        and "HTTP 429: quota" in events[-1].usage["fallbacks"][0]
    )
    assert hub.breaker("google").state == "open"  # Retry-After opens it


async def test_gemini_blocked_prompt_and_missing_finish() -> None:
    blocked = sse({"promptFeedback": {"blockReason": "SAFETY"}})
    hub = make_hub(
        lambda r: httpx.Response(200, content=blocked),
        roles={"fast": ["google:gemini-2.5-flash"]},
    )
    events = await collect(hub.stream("fast", user("x")))
    assert events[-1].kind == "error" and "SAFETY" in events[-1].error
