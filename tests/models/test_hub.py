"""Hub behaviour on a virtual clock: fallback, TTFT budgets, circuit breaker,
accounting, protocol, keys, listing and prewarm."""

from __future__ import annotations

import logging

import httpx
import pytest

from kairo.assistant.interfaces import ChatMessage, ModelHub
from kairo.models import build_model_hub, build_providers, set_key
from kairo.models.fake import Call, Cut, Fail, Stall, Token, Usage

from .conftest import collect, make_hub, sse, user

pytestmark = pytest.mark.asyncio


def roles(hub, **chains):  # noqa: ANN001, ANN003, ANN202
    hub.config.roles.update(chains)
    return hub


async def test_protocol_tokens_then_done(fake_hub) -> None:  # noqa: ANN001
    assert isinstance(fake_hub, ModelHub)
    roles(fake_hub, fast=["groq:m"])
    fake_hub.fake.script(
        "groq:m", [Token("Hi", 0.2), Token(" there", 0.1), Usage(10, 2)]
    )
    events = await collect(fake_hub.stream("fast", user("x")))
    assert [e.kind for e in events] == ["token", "token", "done"]
    done = events[-1]
    assert done.model == "groq:m"
    assert done.usage["ttft_ms"] == pytest.approx(200.0)
    assert done.usage["total_ms"] == pytest.approx(300.0)
    assert done.usage["tokens"] == 12 and done.usage["estimated"] is False


@pytest.mark.parametrize("kind", ["unavailable", "rate_limited", "auth", "protocol"])
async def test_fallback_on_failure_before_output(fake_hub, kind: str) -> None:  # noqa: ANN001
    roles(fake_hub, fast=["groq:a", "google:b"])
    fake_hub.fake.script("groq:a", [Fail(kind, status=503)])
    fake_hub.fake.script("google:b", [Token("ok")])
    events = await collect(fake_hub.stream("fast", user("x")))
    assert [e.kind for e in events] == ["token", "done"]
    assert events[-1].model == "google:b"
    assert events[-1].usage["fallbacks"][0].startswith("groq:a: ")


async def test_bad_request_does_not_fall_back(fake_hub) -> None:  # noqa: ANN001
    roles(fake_hub, fast=["groq:a", "google:b"])
    fake_hub.fake.script("groq:a", [Fail("bad_request", status=400, message="bad")])
    events = await collect(fake_hub.stream("fast", user("x")))
    assert [e.kind for e in events] == ["error"]
    assert fake_hub.fake.pending("google:b") == 0
    assert fake_hub.breaker("groq").state == "closed"


async def test_mid_stream_failure_reports_error_without_duplicates(fake_hub) -> None:  # noqa: ANN001
    roles(fake_hub, fast=["groq:a", "google:b"])
    fake_hub.fake.script("groq:a", [Token("par"), Cut()])
    events = await collect(fake_hub.stream("fast", user("x")))
    assert [e.kind for e in events] == ["token", "error"]
    assert len(fake_hub.fake.calls) == 1


async def test_ttft_budget_breach_falls_back_but_not_on_last(fake_hub, vclock) -> None:  # noqa: ANN001
    roles(fake_hub, fast=["groq:slow", "google:b"])
    fake_hub.config.ttft_budget_ms["fast"] = 500
    fake_hub.fake.script("groq:slow", [Stall(2.0), Token("late")])
    fake_hub.fake.script("google:b", [Token("quick", 0.1)])
    events = await collect(fake_hub.stream("fast", user("x")))
    assert [e.text for e in events if e.kind == "token"] == ["quick"]
    assert events[-1].usage["ttft_ms"] == pytest.approx(600.0)
    assert "no output within 500 ms" in events[-1].usage["fallbacks"][0]
    # the last model in a chain is never cut off by the budget
    roles(fake_hub, fast=["google:b"])
    fake_hub.fake.script("google:b", [Stall(3.0), Token("slow but only")])
    events = await collect(fake_hub.stream("fast", user("x")))
    assert events[0].text == "slow but only" and events[-1].kind == "done"


async def test_tool_call_counts_as_first_output(fake_hub) -> None:  # noqa: ANN001
    roles(fake_hub, fast=["groq:a", "google:b"])
    fake_hub.config.ttft_budget_ms["fast"] = 500
    fake_hub.fake.script(
        "groq:a", [Call("apps.open", {"name": "x"}, delay=0.4), Token("after", 1.0)]
    )
    events = await collect(fake_hub.stream("fast", user("x"), tools=[]))
    assert [e.kind for e in events] == ["tool_call", "token", "done"]
    assert events[0].tool_call.name == "apps.open"
    assert events[-1].usage["finish_reason"] == "tool_calls"


async def test_circuit_breaker_open_half_open_closed(fake_hub, vclock) -> None:  # noqa: ANN001
    roles(fake_hub, fast=["groq:a", "google:b"])
    fake_hub.fake.script("groq:a", [Fail("unavailable")], times=3)
    for _ in range(3):
        await collect(fake_hub.stream("fast", user("x")))
    br = fake_hub.breaker("groq")
    assert br.state == "open"
    n_calls = len(fake_hub.fake.calls)
    events = await collect(fake_hub.stream("fast", user("x")))
    assert "groq:a: circuit open" in events[-1].usage["fallbacks"]
    assert len(fake_hub.fake.calls) == n_calls + 1  # only google was called
    vclock.advance(30.0)
    assert br.state == "half_open"
    fake_hub.fake.script("groq:a", [Fail("unavailable")])  # failed probe
    await collect(fake_hub.stream("fast", user("x")))
    assert br.state == "open" and br.snapshot().cooldown == 60.0
    vclock.advance(60.0)
    fake_hub.fake.script("groq:a", [Token("back")])
    events = await collect(fake_hub.stream("fast", user("x")))
    assert events[-1].model == "groq:a" and br.state == "closed"


async def test_all_fail_error_lists_reasons(fake_hub) -> None:  # noqa: ANN001
    roles(fake_hub, fast=["groq:a", "perplexity:sonar", "nope:x", "bad"])
    fake_hub.vault.delete("groq")
    events = await collect(
        fake_hub.stream(
            "fast",
            user("x"),
            tools=[{"name": "apps.open", "description": "", "parameters": {}}],
        )
    )
    assert [e.kind for e in events] == ["error"]
    err = events[0].error
    assert "groq:a: no API key" in err
    assert "perplexity:sonar: provider does not support tool calls" in err
    assert "nope:x: unknown provider" in err and "bad: malformed reference" in err


async def test_vision_skips_text_only_models_and_embed_role(fake_hub) -> None:  # noqa: ANN001
    roles(fake_hub, vision=["deepseek:deepseek-chat", "ollama:qwen2.5vl:7b"])
    events = await collect(
        fake_hub.stream("vision", [ChatMessage("user", "what", images=[b"png"])])
    )
    assert events[-1].model == "ollama:qwen2.5vl:7b"
    assert "does not accept images" in events[-1].usage["fallbacks"][0]
    events = await collect(fake_hub.stream("embed", user("x")))
    assert events[-1].kind == "error"
    assert [e.kind for e in await collect(fake_hub.stream("nope", user("x")))] == [
        "error"
    ]
    bad = await collect(fake_hub.stream("fast", user("x"), tools=[{"x": 1}]))
    assert bad[0].kind == "error" and "invalid tool" in bad[0].error


async def test_accounting_records_every_attempt(fake_hub) -> None:  # noqa: ANN001
    roles(fake_hub, smart=["anthropic:claude-sonnet-5-5", "openai:gpt-4o"])
    fake_hub.fake.script("anthropic", [Fail("unavailable", delay=0.05)])
    fake_hub.fake.script("openai", [Token("abcdefgh", 0.1), Usage(1000, 500)])
    events = await collect(fake_hub.stream("smart", user("x")))
    await fake_hub.drain()
    rows = fake_hub.ledger.recent()
    assert [(r.model, r.ok, r.attempt) for r in rows] == [
        ("openai:gpt-4o", True, 1),
        ("anthropic:claude-sonnet-5-5", False, 0),
    ]
    assert rows[0].cost_usd == pytest.approx(1000 / 1e6 * 2.5 + 500 / 1e6 * 10)
    assert rows[0].ttft_ms == pytest.approx(100.0)
    assert rows[1].error.startswith("unavailable")
    assert events[-1].usage["cost_usd"] == rows[0].cost_usd
    summary = fake_hub.ledger.summary()
    assert summary["openai:gpt-4o"]["calls"] == 1
    assert summary["anthropic:claude-sonnet-5-5"]["failures"] == 1


async def test_estimated_tokens_and_local_cost_zero(fake_hub) -> None:  # noqa: ANN001
    roles(fake_hub, fast=["ollama:qwen3:8b"])
    events = await collect(fake_hub.stream("fast", user("hello world")))
    u = events[-1].usage
    assert u["estimated"] is True and u["cost_usd"] == 0.0 and u["input_tokens"] > 0


async def test_set_chains_persists_and_publishes(tmp_path) -> None:  # noqa: ANN001
    seen: list = []
    path = tmp_path / "kairo.toml"
    path.write_text('[voice]\nprofile = "cloud-fast" # keep me\n', encoding="utf-8")
    hub = build_model_hub(
        fake=True, config_path=path, publish=lambda t, p: seen.append((t, p))
    )
    hub.set_chains({"fast": ["ollama:qwen3:8b"]})
    text = path.read_text(encoding="utf-8")
    assert "# keep me" in text and 'fast = ["ollama:qwen3:8b"]' in text
    assert seen[-1][0] == "models.changed"
    again = build_model_hub(fake=True, config_path=path)
    assert again.current()["fast"] == ["ollama:qwen3:8b"]
    assert again.current()["smart"] == hub.current()["smart"]
    with pytest.raises(ValueError):
        hub.set_chains({"fast": ["no-colon"]})


async def test_set_key_validates_stores_and_never_logs(caplog) -> None:  # noqa: ANN001
    secret = "sk-live-SECRET-0123456789"

    def handler(req: httpx.Request) -> httpx.Response:
        if req.headers.get("authorization") == f"Bearer {secret}":
            return httpx.Response(200, json={"data": [{"id": "gpt-4o"}]})
        return httpx.Response(
            401, json={"error": {"message": f"bad key {secret[:12]}"}}
        )

    hub = make_hub(handler, keys={})
    caplog.set_level(logging.DEBUG)
    out = await hub.set_key("OpenAI", secret)
    assert out == {
        "provider": "openai",
        "stored": True,
        "validated": True,
        "message": "key accepted",
    }
    assert hub.vault.get("openai").reveal() == secret
    with pytest.raises(ValueError, match="rejected"):
        await hub.set_key("openai", "sk-wrong-key-999999")
    with pytest.raises(ValueError):
        await hub.set_key("nosuch", "x")
    with pytest.raises(ValueError):
        await hub.set_key("openai", "   ")
    assert secret not in caplog.text and "sk-wrong" not in caplog.text
    assert secret not in repr(hub.vault.get("openai")) + repr(hub.vault)


async def test_set_key_unreachable_still_stores() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    hub = make_hub(handler, keys={})
    out = await hub.set_key("groq", "gsk-abcdefghijk")
    assert out["validated"] is None and hub.vault.has("groq")


async def test_module_set_key_delegates_to_active_hub() -> None:
    hub = build_model_hub(fake=True)
    out = await set_key("anthropic", "sk-ant-new-key-1")
    assert out["stored"] and hub.vault.get("anthropic").reveal() == "sk-ant-new-key-1"


async def test_list_models_endpoints_and_pagination() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if "anthropic" in url:
            if req.url.params.get("after_id") == "m2":
                return httpx.Response(
                    200, json={"data": [{"id": "m3"}], "has_more": False}
                )
            return httpx.Response(
                200,
                json={
                    "data": [{"id": "m1"}, {"id": "m2"}],
                    "has_more": True,
                    "last_id": "m2",
                },
            )
        if "googleapis" in url:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-2.5-flash",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/embedding-001",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                },
            )
        if "11434" in url:
            assert req.url.path == "/api/tags"
            return httpx.Response(200, json={"models": [{"name": "qwen3:8b"}]})
        return httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]})

    hub = make_hub(handler)
    assert await hub.list_models("anthropic") == ["m1", "m2", "m3"]
    assert await hub.list_models("google") == ["gemini-2.5-flash"]
    assert await hub.list_models("ollama") == ["qwen3:8b"]
    assert await hub.list_models("openai") == ["a", "b"]
    assert await hub.list_models("perplexity") == [
        "sonar",
        "sonar-pro",
        "sonar-reasoning-pro",
    ]
    with pytest.raises(ValueError):
        await hub.list_models("nosuch")


async def test_prewarm_opens_connections_and_loads_local() -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(f"{req.method} {req.url}")
        return httpx.Response(200, json={})

    hub = make_hub(handler, keys={"groq": "gsk-1234567"})
    hub.config.roles = {"fast": ["groq:m", "ollama:qwen3:8b", "google:g"]}
    res = await hub.prewarm(["fast"], load_local=True)
    assert res["groq"]["ok"] and res["ollama"]["ok"]
    assert res["google"] == {"ok": False, "reason": "no API key"}
    assert "GET https://api.groq.com/openai/v1/models" in seen
    assert "POST http://localhost:11434/api/generate" in seen
    await hub.aclose()


async def test_connection_reuse_single_client_per_origin() -> None:
    hub = make_hub(
        lambda r: httpx.Response(
            200,
            content=sse(
                {"choices": [{"delta": {"content": "x"}, "finish_reason": "stop"}]},
                "[DONE]",
            ),
        )
    )
    hub.config.roles["fast"] = ["openai:gpt-4o"]
    spec = hub.provider("openai")
    await collect(hub.stream("fast", user("a")))
    c1 = hub.pool.client(spec)
    await collect(hub.stream("fast", user("b")))
    assert hub.pool.client(spec) is c1


async def test_build_providers_reuses_daemon_hub() -> None:
    hub = build_model_hub(fake=True)
    published: list = []
    (prov,) = build_providers(hub=hub, publish=lambda t, p: published.append(t))
    assert prov.hub is hub
    assert {s.name for s in prov.specs()} >= {"models.switch", "keys.request"}


async def test_request_body_tool_names_are_wire_safe(fake_hub) -> None:  # noqa: ANN001
    roles(fake_hub, fast=["groq:a"])
    await collect(
        fake_hub.stream(
            "fast",
            user("x"),
            tools=[
                {
                    "type": "function",
                    "function": {"name": "windows.place", "parameters": {}},
                }
            ],
        )
    )
    call = fake_hub.fake.calls[-1]
    assert call.names.wire("windows.place") == "windows__place"
    assert call.tools[0]["parameters"] == {"type": "object", "properties": {}}


async def test_real_hub_defaults_and_module_set_key_without_hub(
    monkeypatch, tmp_path
) -> None:  # noqa: ANN001
    import sys
    import types

    import kairo.models as models_pkg

    store: dict = {}
    fake_keyring = types.SimpleNamespace(
        get_password=lambda s, u: store.get((s, u)),
        set_password=lambda s, u, p: store.__setitem__((s, u), p),
        delete_password=lambda s, u: store.pop((s, u)),
    )
    monkeypatch.setitem(sys.modules, "keyring", fake_keyring)
    monkeypatch.setenv("KAIRO_HOME", str(tmp_path))
    monkeypatch.setenv("GROQ_API_KEY", "gsk-from-env-1")
    hub = build_model_hub()
    assert hub.config.path == tmp_path / "kairo.toml"
    assert hub.ledger.path == str(tmp_path / "model_usage.sqlite")
    assert store[("kairo", "groq")] == "gsk-from-env-1"
    await hub.aclose()
    monkeypatch.setattr(models_pkg, "_active_hub", None)

    class Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):  # noqa: ANN001, ANN201
            return httpx.Response(200, json={"data": []})

    from kairo.models import transport as tr

    orig = tr.ClientPool.__init__
    monkeypatch.setattr(
        tr.ClientPool,
        "__init__",
        lambda self, transport=None, **kw: orig(self, Transport(), **kw),
    )
    out = await set_key("mistral", "mk-new-123456")
    assert out["validated"] is True and store[("kairo", "mistral")] == "mk-new-123456"
