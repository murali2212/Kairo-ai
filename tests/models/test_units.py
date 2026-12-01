"""Unit tests: SSE parser, tool-name mapping, schemas, vault, config, breaker,
pricing, clock, catalog, ledger."""

from __future__ import annotations

import asyncio
import logging
import sys
import types

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kairo.assistant.contracts import TOOL_CATALOG
from kairo.models.accounting import UsageLedger, UsageRecord
from kairo.models.breaker import CircuitBreaker
from kairo.models.catalog import PROVIDERS, parse_ref, resolve_provider
from kairo.models.clock import Clock, VirtualClock
from kairo.models.config import ModelConfig, default_config_path
from kairo.models.errors import error_for_status, parse_retry_after
from kairo.models.pricing import cost_usd, price_for
from kairo.models.sse import SSEDecoder, aiter_sse, iter_sse
from kairo.models.tools import (
    WIRE_NAME_RE,
    ToolNameMap,
    decode_name,
    encode_name,
    tools_from_catalog,
)
from kairo.models.vault import KeyringBackend, KeyVault, MemoryBackend, Secret

# ------------------------------------------------------------------ SSE


def test_sse_basic_multiline_comments_and_crlf() -> None:
    lines = [
        ": comment",
        "event: a",
        "data: one",
        "data:two",
        "id: 7",
        "",
        "data: x\r",
        "",
        "retry: 5",
        "data: tail",
    ]
    evs = list(iter_sse(lines))
    assert [(e.event, e.data, e.id) for e in evs] == [
        ("a", "one\ntwo", "7"),
        ("", "x", "7"),
        ("", "tail", "7"),
    ]


def test_sse_blank_without_data_resets_event() -> None:
    d = SSEDecoder()
    assert d.feed("event: ping") is None and d.feed("") is None
    d.feed("data: z")
    assert d.feed("").event == ""


@given(
    st.lists(
        st.text(
            alphabet=st.characters(
                blacklist_categories=("Cs",), blacklist_characters="\r\n"
            ),
            max_size=30,
        ),
        min_size=1,
        max_size=8,
    )
)
def test_sse_data_round_trip(payloads: list[str]) -> None:
    lines: list[str] = []
    for p in payloads:
        lines += [f"data: {p}", ""]
    assert [e.data for e in iter_sse(lines)] == payloads


@pytest.mark.asyncio
async def test_aiter_sse_flushes_tail() -> None:
    async def gen():  # noqa: ANN202
        for line in ["data: a", "", "data: b"]:
            yield line

    assert [e.data async for e in aiter_sse(gen())] == ["a", "b"]


# ------------------------------------------------------------ tool names


def test_catalog_names_map_readably() -> None:
    assert encode_name("windows.place") == "windows__place"
    assert encode_name("windows.show_desktop") == "windows__show_desktop"
    for name in TOOL_CATALOG:
        wire = encode_name(name)
        assert WIRE_NAME_RE.match(wire) and decode_name(wire) == name
        assert "." not in wire


def test_escaped_names() -> None:
    for name in ["a_.b", "x__y", "_lead", "trail_", "ünïcode.tool", "has space", "a-b"]:
        wire = encode_name(name)
        assert wire.startswith("x-") and decode_name(wire) == name
    assert decode_name("x-ab-zzzzzz") == "ab-zzzzzz"  # invalid escape kept


@settings(max_examples=300)
@given(
    st.text(
        alphabet=st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=40
    )
)
def test_encode_decode_round_trip(name: str) -> None:
    wire = encode_name(name)
    assert decode_name(wire) == name
    assert all(c.isascii() and (c.isalnum() or c in "_-") for c in wire)


@given(
    st.lists(
        st.text(
            alphabet=st.characters(blacklist_categories=("Cs",)),
            min_size=1,
            max_size=80,
        ),
        max_size=12,
        unique=True,
    )
)
def test_name_map_is_bijective_and_wire_safe(names: list[str]) -> None:
    m = ToolNameMap(names)
    wires = [m.wire(n) for n in names]
    assert len(set(wires)) == len(names)
    for n, w in zip(names, wires):
        assert WIRE_NAME_RE.match(w), w
        assert m.canonical(w) == n


def test_tools_from_catalog_schemas() -> None:
    tools = {t["function"]["name"]: t["function"] for t in tools_from_catalog()}
    assert len(tools) == len(TOOL_CATALOG)
    place = tools["windows.place"]["parameters"]
    assert place["required"] == ["app", "position"]
    assert (
        tools["system.volume"]["parameters"]["properties"]["level"]["type"] == "integer"
    )
    assert "required" not in tools["system.volume"]["parameters"]
    assert tools["files.delete"]["parameters"]["properties"]["paths"]["type"] == "array"
    draw = tools["overlay.draw"]["parameters"]["properties"]["commands"]
    assert draw["items"] == {"type": "object"}
    assert (
        tools["timer.set"]["parameters"]["properties"]["seconds"]["type"] == "integer"
    )
    assert tools["input.click"]["parameters"]["properties"]["x"]["type"] == "number"
    assert (
        tools["system.volume"]["parameters"]["properties"]["mute"]["type"] == "boolean"
    )
    with pytest.raises(KeyError):
        tools_from_catalog(["nope.tool"])


# ----------------------------------------------------------------- vault


def test_secret_never_shows_value() -> None:
    s = Secret("sk-very-secret")
    assert "sk-very" not in repr(s) + str(s) + f"{s}" + repr([s])
    assert s.reveal() == "sk-very-secret" and s == Secret("sk-very-secret")
    assert hash(s) == hash(Secret("sk-very-secret")) and bool(s)


def test_vault_import_env_and_no_leak(caplog) -> None:  # noqa: ANN001
    caplog.set_level(logging.DEBUG)
    v = KeyVault(MemoryBackend({"openai": "sk-keep-me-1"}))
    env = {
        "OPENAI_API_KEY": "sk-env-openai-9",
        "GOOGLE_API_KEY": "AIza-google-9",
        "GROQ_API_KEY": "  ",
        "ANTHROPIC_API_KEY": "sk-ant-env-9",
    }
    assert sorted(v.import_env(env)) == ["anthropic", "google"]
    assert v.get("openai").reveal() == "sk-keep-me-1"
    assert v.import_env(env, overwrite=True).count("openai") == 1
    assert v.get("openai").reveal() == "sk-env-openai-9"
    for secret in ("sk-env-openai-9", "AIza-google-9", "sk-ant-env-9", "sk-keep-me-1"):
        assert secret not in caplog.text
        assert secret not in repr(v) + repr(v.backend)
    with pytest.raises(ValueError):
        v.set("openai", "  ")
    v.set("groq", Secret("gsk-1"))
    assert v.has("groq") and v.delete("groq") and not v.delete("groq")


def test_keyring_backend_uses_service_kairo(monkeypatch) -> None:  # noqa: ANN001
    store: dict = {}

    class Err(Exception):
        pass

    def delete(svc: str, user: str) -> None:
        if (svc, user) not in store:
            raise Err()
        del store[(svc, user)]

    def get(svc: str, user: str) -> str | None:
        if user == "boom":
            raise RuntimeError("locked sk-should-not-leak")
        return store.get((svc, user))

    fake = types.SimpleNamespace(
        get_password=get,
        delete_password=delete,
        set_password=lambda s, u, p: store.__setitem__((s, u), p),
    )
    monkeypatch.setitem(sys.modules, "keyring", fake)
    v = KeyVault.default()
    assert isinstance(v.backend, KeyringBackend) and "kairo" in repr(v.backend)
    v.set("openai", "sk-kr-1")
    assert store == {("kairo", "openai"): "sk-kr-1"}
    assert v.get("openai").reveal() == "sk-kr-1" and v.get("boom") is None
    assert v.delete("openai") and not v.delete("openai")


def test_vault_default_without_keyring(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setitem(sys.modules, "keyring", None)
    assert isinstance(KeyVault.default().backend, MemoryBackend)


# --------------------------------------------------------- catalog/config


def test_catalog_entries_complete() -> None:
    needed = {
        "openai",
        "anthropic",
        "google",
        "groq",
        "cerebras",
        "openrouter",
        "deepseek",
        "mistral",
        "xai",
        "together",
        "fireworks",
        "perplexity",
        "azure-openai",
        "custom",
        "ollama",
        "lmstudio",
        "llamacpp",
        "vllm",
    }
    assert needed <= set(PROVIDERS)
    assert PROVIDERS["anthropic"].dialect == "anthropic"
    assert PROVIDERS["google"].dialect == "gemini"
    assert not PROVIDERS["ollama"].needs_key and PROVIDERS["openai"].needs_key
    assert parse_ref("ollama:qwen3:8b").model == "qwen3:8b"
    with pytest.raises(ValueError):
        parse_ref("nocolon")


def test_resolve_provider_overrides_and_env() -> None:
    env = {"OLLAMA_HOST": "127.0.0.1:9999"}
    assert resolve_provider("ollama", env=env).base_url == "http://127.0.0.1:9999/v1"
    over = {
        "azure-openai": {"base_url": "https://r.openai.azure.com/openai/v1/"},
        "lab": {
            "base_url": "http://box:8000/v1",
            "tools": False,
            "headers": {"X-T": "1"},
            "vision": "all",
        },
    }
    assert resolve_provider("azure-openai", over, env={}).base_url.endswith(
        "/openai/v1"
    )
    lab = resolve_provider("lab", over, env={})
    assert lab.dialect == "openai" and lab.key_name == "LAB_API_KEY"
    assert not lab.tools and lab.extra_headers == {"X-T": "1"}
    assert lab.supports_vision("anything")
    assert resolve_provider("nope", over, env={}) is None


def test_config_load_save_round_trip(tmp_path) -> None:  # noqa: ANN001
    p = tmp_path / "kairo.toml"
    p.write_text(
        '[general]\nname = "Kairo"\n\n[models.roles]\nfast = "groq:x"\n'
        "[models.ttft_budget_ms]\nfast = 900\nsmart = -1\n"
        '[models.providers.custom]\nbase_url = "http://h/v1"\n',
        encoding="utf-8",
    )
    cfg = ModelConfig.load(p)
    assert cfg.roles["fast"] == ["groq:x"] and "smart" in cfg.roles
    assert cfg.ttft_budget_ms["fast"] == 900 and cfg.ttft_budget_ms["smart"] == 6000
    assert cfg.providers["custom"]["base_url"] == "http://h/v1"
    cfg.cloud_roles = {"fast": ["groq:x"]}
    cfg.save()
    again = ModelConfig.load(p)
    assert again.cloud_roles == {"fast": ["groq:x"]}
    assert 'name = "Kairo"' in p.read_text(encoding="utf-8")
    again.cloud_roles = {}
    again.save()
    assert "cloud_roles" not in p.read_text(encoding="utf-8")
    assert ModelConfig.load(tmp_path / "missing.toml").roles["fast"]
    ModelConfig().save()  # no path: no-op


def test_default_config_path(monkeypatch, tmp_path) -> None:  # noqa: ANN001
    monkeypatch.setenv("KAIRO_HOME", str(tmp_path))
    assert default_config_path() == tmp_path / "kairo.toml"
    monkeypatch.delenv("KAIRO_HOME")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert default_config_path() == tmp_path / "Kairo" / "kairo.toml"


# ------------------------------------------------- errors/pricing/breaker


def test_error_mapping() -> None:
    assert error_for_status(429, "x", retry_after=3).kind == "rate_limited"
    assert (
        error_for_status(503, "").fallback and error_for_status(500, "").status == 500
    )
    assert error_for_status(401, "").counts_for_breaker is False
    assert error_for_status(400, "").fallback is False
    assert parse_retry_after("2.5") == 2.5 and parse_retry_after("soon") is None
    assert parse_retry_after(None) is None and parse_retry_after("-1") is None


def test_pricing() -> None:
    assert price_for("anthropic", "claude-opus-5-5") == (4.0, 20.0)
    assert price_for("openai", "gpt-4o-mini-2024") == (0.15, 0.60)  # longest prefix
    assert price_for("ollama", "anything") == (0.0, 0.0)
    assert price_for("together", "unknown-model") is None
    assert cost_usd("groq", "llama-3.3-70b-versatile", 1_000_000, 1_000_000) == 1.38
    assert cost_usd("cerebras", "x", 10, 10) is None
    assert price_for("openai", "gpt-5.4") is not None  # platform table fallback


def test_breaker_threshold_and_retry_after() -> None:
    clock = VirtualClock()
    br = CircuitBreaker(clock, failure_threshold=2, cooldown=10)
    br.record_failure()
    assert br.allow() and br.state == "closed"
    br.record_failure()
    assert br.state == "open" and not br.allow()
    clock.advance(10)
    assert br.allow() and not br.allow()  # single half-open probe
    br.release()
    assert br.allow()
    br.record_success()
    assert br.state == "closed"
    br.record_failure(retry_after=5)
    assert br.state == "open"
    clock.advance(5)
    assert br.state == "half_open"


# ------------------------------------------------------------ clock/ledger


@pytest.mark.asyncio
async def test_virtual_clock_ordering_and_timeout() -> None:
    clock = VirtualClock()
    order: list[str] = []

    async def sleeper(name: str, s: float) -> None:
        await clock.sleep(s)
        order.append(f"{name}@{clock.now():.1f}")

    await asyncio.gather(sleeper("b", 2), sleeper("a", 1), sleeper("z", 0))
    assert order == ["z@0.0", "a@1.0", "b@2.0"]
    with pytest.raises(TimeoutError):
        await clock.wait_for(clock.sleep(5), 1)
    assert clock.now() == pytest.approx(3.0)
    assert await clock.wait_for(asyncio.sleep(0, result=7), None) == 7
    assert await Clock().wait_for(asyncio.sleep(0, result=1), 1) == 1
    assert await Clock().wait_for(asyncio.sleep(0, result=2), None) == 2
    await Clock().sleep(0)


def test_ledger_on_disk(tmp_path) -> None:  # noqa: ANN001
    led = UsageLedger(tmp_path / "sub" / "u.sqlite")
    led.add(UsageRecord("fast", "groq:m", "groq", True, 10, 5, cost_usd=0.1, ts=100.0))
    led.add(UsageRecord("fast", "groq:m", "groq", False, error="x", ts=200.0))
    assert led.summary()["groq:m"]["calls"] == 2
    assert led.summary(since=150.0)["groq:m"]["failures"] == 1
    assert [r.ok for r in led.recent()] == [False, True]
    led.close()


def test_parse_target_is_fast() -> None:
    """Reflex resolves spoken switch commands without AI: budget 1 ms each."""
    import time

    from kairo.models.aliases import parse_target

    phrases = ["use claude for hard tasks", "switch to local", "gpt-4o", "qwen3:8b"]
    t0 = time.perf_counter()
    for _ in range(250):
        for p in phrases:
            parse_target(p)
    per_call_ms = (time.perf_counter() - t0) * 1000 / 1000
    assert per_call_ms < 1.0, per_call_ms


@pytest.mark.asyncio
async def test_hub_overhead_budget() -> None:
    """Per-stream hub overhead (fake backend, 20 tokens) stays under 2 ms."""
    import time

    from kairo.assistant.interfaces import ChatMessage
    from kairo.models import build_model_hub
    from kairo.models.fake import Token

    hub = build_model_hub(fake=True)
    hub.config.roles["fast"] = ["groq:m"]
    msgs = [ChatMessage("user", "hi")]
    hub.fake.script("groq:m", [Token("x")] * 20, times=200)
    t0 = time.perf_counter()
    for _ in range(200):
        async for _ev in hub.stream("fast", msgs):
            pass
    per_stream_ms = (time.perf_counter() - t0) * 1000 / 200
    await hub.aclose()
    assert per_stream_ms < 2.0, per_stream_ms


def test_import_is_cheap() -> None:
    import subprocess

    code = (
        "import sys, time; t=time.perf_counter(); import kairo.models; "
        "print((time.perf_counter()-t)*1000); "
        "print(','.join(m for m in ('httpx', 'keyring', 'numpy') if m in sys.modules))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    ms, heavy = (out.stdout.strip().splitlines() + [""])[:2]
    # Generous wall-clock budget (shared CI runners are slow); the real guard is
    # that no heavy dependency loads at import time.
    assert float(ms) < 150.0, ms
    assert heavy == "", heavy
