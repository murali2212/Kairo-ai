"""Natural-language switching: resolution table, key refusal, local preference,
persistence, undo, and the models/keys tool providers."""

from __future__ import annotations

import pytest

from kairo.assistant.contracts import UNDO_ARG, Action
from kairo.models import build_model_hub
from kairo.models.aliases import parse_target
from kairo.models.providers import ModelsProvider, provider_from_text
from kairo.models.switcher import ModelSwitcher, pick_local

INSTALLED = [
    "ollama:qwen3:8b",
    "ollama:qwen3:32b",
    "ollama:llama3.1:8b",
    "ollama:qwen2.5vl:7b",
    "ollama:qwen2.5-coder:14b",
    "ollama:nomic-embed-text:latest",
    "ollama:mistral:7b",
]

# phrase, role arg, expected (kind, provider, model, role)
TABLE = [
    ("local", None, ("local", "", None, "all")),
    ("switch to local", None, ("local", "", None, "all")),
    ("go local", None, ("local", "", None, "all")),
    ("use local models", None, ("local", "", None, "all")),
    ("run offline", None, ("local", "", None, "all")),
    ("switch to offline mode", None, ("local", "", None, "all")),
    ("on my laptop", None, ("local", "", None, "all")),
    ("use ollama", None, ("local", "", None, "all")),
    ("cloud", None, ("cloud", "", None, "all")),
    ("go back to cloud", None, ("cloud", "", None, "all")),
    ("back to the cloud please", None, ("cloud", "", None, "all")),
    ("use online models", None, ("cloud", "", None, "all")),
    ("claude", None, ("model", "anthropic", None, "all")),
    ("use Claude", None, ("model", "anthropic", None, "all")),
    ("use Claude for hard tasks", None, ("model", "anthropic", None, "smart")),
    ("claude for complex stuff", None, ("model", "anthropic", None, "smart")),
    ("sonnet", None, ("model", "anthropic", "claude-sonnet-5-5", "all")),
    (
        "claude sonnet for coding",
        None,
        ("model", "anthropic", "claude-sonnet-5-5", "code"),
    ),
    ("opus", None, ("model", "anthropic", "claude-opus-5-5", "all")),
    (
        "switch to opus for reasoning",
        None,
        ("model", "anthropic", "claude-opus-5-5", "smart"),
    ),
    ("haiku", None, ("model", "anthropic", "claude-haiku-5-5", "all")),
    (
        "haiku for quick questions",
        None,
        ("model", "anthropic", "claude-haiku-5-5", "fast"),
    ),
    ("anthropic", None, ("model", "anthropic", None, "all")),
    ("gpt", None, ("model", "openai", None, "all")),
    ("use GPT", None, ("model", "openai", None, "all")),
    ("chatgpt", None, ("model", "openai", None, "all")),
    ("openai", None, ("model", "openai", None, "all")),
    ("gpt-4o", None, ("model", "openai", "gpt-4o", "all")),
    ("GPT 4o", None, ("model", "openai", "gpt-4o", "all")),
    ("gpt-4o mini", None, ("model", "openai", "gpt-4o-mini", "all")),
    ("gpt-4.1", None, ("model", "openai", "gpt-4.1", "all")),
    ("gpt 5", None, ("model", "openai", "gpt-5", "all")),
    ("gpt-5 mini for chat", None, ("model", "openai", "gpt-5-mini", "fast")),
    ("o3", None, ("model", "openai", "o3", "all")),
    ("o3 for hard problems", None, ("model", "openai", "o3", "smart")),
    ("o4-mini", None, ("model", "openai", "o4-mini", "all")),
    ("o4 mini", None, ("model", "openai", "o4-mini", "all")),
    ("gemini", None, ("model", "google", None, "all")),
    ("use gemini for vision", None, ("model", "google", None, "vision")),
    ("gemini for images", None, ("model", "google", None, "vision")),
    ("flash", None, ("model", "google", "gemini-2.5-flash", "all")),
    ("gemini flash", None, ("model", "google", "gemini-2.5-flash", "all")),
    ("flash lite", None, ("model", "google", "gemini-2.5-flash-lite", "all")),
    ("pro", None, ("model", "google", "gemini-2.5-pro", "all")),
    ("gemini pro for coding", None, ("model", "google", "gemini-2.5-pro", "code")),
    ("google", None, ("model", "google", None, "all")),
    ("llama", None, ("model", "groq", "llama-3.3-70b-versatile", "all")),
    ("qwen", None, ("model", "openrouter", "qwen/qwen3-235b-a22b", "all")),
    ("mistral", None, ("model", "mistral", None, "all")),
    ("deepseek", None, ("model", "deepseek", None, "all")),
    ("deepseek r1", None, ("model", "deepseek", "deepseek-reasoner", "all")),
    ("grok", None, ("model", "xai", None, "all")),
    ("groq", None, ("model", "groq", None, "all")),
    ("perplexity", None, ("model", "perplexity", None, "all")),
    ("sonar pro", None, ("model", "perplexity", "sonar-pro", "all")),
    ("openrouter", None, ("model", "openrouter", None, "all")),
    ("codestral", None, ("model", "mistral", "codestral-latest", "all")),
    (
        "anthropic:claude-opus-4-8",
        None,
        ("model", "anthropic", "claude-opus-4-8", "all"),
    ),
    ("ollama:qwen3:8b", None, ("model", "ollama", "qwen3:8b", "all")),
    (
        "groq:llama-3.1-8b-instant",
        "fast",
        ("model", "groq", "llama-3.1-8b-instant", "fast"),
    ),
    ("claude-sonnet-4-6", None, ("model", "anthropic", "claude-sonnet-4-6", "all")),
    (
        "gemini-2.5-flash-lite",
        None,
        ("model", "google", "gemini-2.5-flash-lite", "all"),
    ),
    ("qwen3:8b", None, ("model", "ollama", "qwen3:8b", "all")),
    ("mistral-large-latest", None, ("model", "mistral", "mistral-large-latest", "all")),
    ("grok-4", None, ("model", "xai", "grok-4", "all")),
    ("claude", "smart", ("model", "anthropic", None, "smart")),
    ("claude for everything", "all", ("model", "anthropic", None, "all")),
    ("gpt as my coding model", None, ("model", "openai", None, "code")),
    ("lm studio", None, ("local", "", None, "all")),
    ("llama.cpp", None, ("local", "", None, "all")),
    ("something weird", None, ("unknown", "", None, "all")),
    ("", None, ("unknown", "", None, "all")),
]


@pytest.mark.parametrize(("phrase", "role", "expected"), TABLE)
def test_resolution_table(phrase: str, role: str | None, expected: tuple) -> None:
    t = parse_target(phrase, role)
    assert (t.kind, t.provider, t.model, t.role) == expected


def test_table_is_large() -> None:
    assert len(TABLE) >= 60


def test_local_provider_restriction() -> None:
    assert parse_target("use ollama").local_provider == "ollama"
    assert parse_target("lm studio").local_provider == "lmstudio"


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("fast", "ollama:qwen3:8b"),
        ("smart", "ollama:qwen3:32b"),
        ("code", "ollama:qwen2.5-coder:14b"),
        ("vision", "ollama:qwen2.5vl:7b"),
    ],
)
def test_pick_local(role: str, expected: str) -> None:
    assert pick_local(INSTALLED, role) == expected


def test_pick_local_family_and_empty() -> None:
    assert pick_local(INSTALLED, "smart", "llama") == "ollama:llama3.1:8b"
    assert pick_local(["ollama:nomic-embed-text"], "fast") is None
    assert pick_local(["ollama:qwen3:8b"], "vision") is None
    assert pick_local(["ollama:big:70b"], "fast") == "ollama:big:70b"


def _setup(installed=INSTALLED, keys=None):  # noqa: ANN001, ANN202
    hub = build_model_hub(fake=True)
    if keys is not None:
        for name in list(hub.vault.backend._data):  # type: ignore[attr-defined]
            if name not in keys:
                hub.vault.delete(name)

    async def inv() -> list[str]:
        return list(installed)

    return hub, ModelSwitcher(hub, local_models=inv)


@pytest.mark.asyncio
async def test_switch_role_prepends_and_keeps_fallbacks() -> None:
    hub, sw = _setup()
    before = hub.current()["smart"]
    res = await sw.switch("use sonnet for hard tasks")
    assert (
        res.ok
        and res.message == "Now using anthropic:claude-sonnet-5-5 for hard tasks."
    )
    assert hub.current()["smart"] == ["anthropic:claude-sonnet-5-5", *before]
    assert hub.current()["fast"] == before_fast(hub)
    assert res.undo is not None and res.undo.data["roles"]["smart"] == before


def before_fast(hub) -> list[str]:  # noqa: ANN001
    return hub.current()["fast"]


@pytest.mark.asyncio
async def test_switch_all_uses_role_defaults_and_skips_vision_when_needed() -> None:
    hub, sw = _setup()
    res = await sw.switch("claude")
    assert res.ok
    cur = hub.current()
    assert cur["fast"][0] == "anthropic:claude-haiku-5-5"
    assert cur["smart"][0] == "anthropic:claude-opus-5-5"
    res = await sw.switch("deepseek")
    assert res.ok and hub.current()["vision"][0] != "deepseek:deepseek-chat"


@pytest.mark.asyncio
async def test_refuses_without_key_and_changes_nothing() -> None:
    hub, sw = _setup(keys={"openai"})
    before = hub.current()
    res = await sw.switch("use claude for coding")
    assert not res.ok and res.needs_key == "anthropic"
    assert "add my Anthropic key" in res.message
    assert hub.current() == before


@pytest.mark.asyncio
async def test_family_prefers_installed_local() -> None:
    hub, sw = _setup()
    res = await sw.switch("llama")
    assert res.ok and hub.current()["fast"][0] == "ollama:llama3.1:8b"
    hub2, sw2 = _setup(installed=[])
    res2 = await sw2.switch("llama")
    assert res2.ok and hub2.current()["fast"][0] == "groq:llama-3.3-70b-versatile"


@pytest.mark.asyncio
async def test_use_local_then_cloud_round_trip_and_undo(tmp_path) -> None:  # noqa: ANN001
    hub, sw = _setup()
    hub.config.path = tmp_path / "kairo.toml"
    cloud = {r: list(c) for r, c in hub.current().items() if r != "embed"}
    res = await sw.switch("switch to local")
    assert res.ok
    cur = hub.current()
    assert cur["fast"] == ["ollama:qwen3:8b"]
    assert cur["smart"] == ["ollama:qwen3:32b", "ollama:qwen3:8b"]
    assert cur["vision"] == ["ollama:qwen2.5vl:7b", "ollama:qwen3:8b"]
    assert all(r.startswith("ollama:") for c in (cur[k] for k in cloud) for r in c)
    assert hub.config.cloud_roles == cloud
    assert "kairo.toml" in str(hub.config.path) and hub.config.path.exists()
    back = await sw.switch("go back to cloud")
    assert back.ok and {r: hub.current()[r] for r in cloud} == cloud
    undone = sw.restore(back.undo.data)
    assert undone.ok and hub.current()["fast"] == ["ollama:qwen3:8b"]


@pytest.mark.asyncio
async def test_use_local_without_models_and_cloud_without_keys() -> None:
    hub, sw = _setup(installed=[], keys=set())
    res = await sw.use_local()
    assert not res.ok and "No local models" in res.message
    res = await sw.use_cloud()
    assert not res.ok and "No cloud API keys" in res.message


@pytest.mark.asyncio
async def test_unknown_and_missing_ollama_model() -> None:
    hub, sw = _setup()
    assert not (await sw.switch("something weird")).ok
    res = await sw.switch("ollama:phi4:14b")
    assert not res.ok and "ollama pull phi4:14b" in res.message
    res = await sw.switch("lm studio")
    assert not res.ok


@pytest.mark.asyncio
async def test_inventory_failure_is_empty() -> None:
    hub = build_model_hub(fake=True)

    async def boom() -> list[str]:
        raise OSError("down")

    assert await ModelSwitcher(hub, local_models=boom).installed_local() == []
    # the fake hub's inventory is the Ollama models named in its chains
    assert "ollama:qwen3:8b" in await ModelSwitcher(hub).installed_local()


@pytest.mark.parametrize(
    ("text", "provider"),
    [
        ("OpenAI", "openai"),
        ("my claude key", "anthropic"),
        ("gemini", "google"),
        ("the Groq API key", "groq"),
        ("azure openai", "azure-openai"),
        ("xai", "xai"),
        ("nothing", None),
    ],
)
def test_provider_from_text(text: str, provider: str | None) -> None:
    assert provider_from_text(text) == provider


@pytest.mark.asyncio
async def test_tool_provider_actions_and_undo() -> None:
    published: list = []
    hub = build_model_hub(fake=True)

    async def inv() -> list[str]:
        return INSTALLED

    prov = ModelsProvider(
        hub,
        switcher=ModelSwitcher(hub, local_models=inv),
        publish=lambda t, p: published.append((t, dict(p))),
    )
    before = hub.current()
    r = await prov.run(Action("models.switch", {"target": "gpt-4o", "role": "fast"}))
    assert r.ok and hub.current()["fast"][0] == "openai:gpt-4o" and r.elapsed_ms >= 0
    u = await prov.run(Action(r.undo.tool, {UNDO_ARG: r.undo.data}))
    assert u.ok and hub.current() == before
    assert (await prov.run(Action("models.use_local"))).ok
    assert (await prov.run(Action("models.use_cloud"))).ok
    lst = await prov.run(Action("models.list"))
    assert lst.ok and lst.output["providers"]["ollama"]["has_key"] is None
    assert lst.output["installed_local"] == INSTALLED
    assert not (await prov.run(Action("models.switch", {}))).ok
    req = await prov.run(Action("keys.request", {"provider": "my OpenAI key"}))
    assert req.ok and "secure box" in req.message
    assert [t for t, _ in published] == ["ui.open_dashboard", "ui.key_request"]
    assert published[1][1]["provider"] == "openai" and published[1][1]["replace"]
    assert "key" not in {k for k in published[1][1] if k != "provider"} - {"replace"}
    assert not (await prov.run(Action("keys.request", {"provider": "ollama"}))).ok
    assert not (await prov.run(Action("keys.request", {"provider": "zzz"}))).ok
    rm = await prov.run(Action("keys.remove", {"provider": "openai"}))
    assert rm.ok and not hub.vault.has("openai")
    again = await prov.run(Action("keys.remove", {"provider": "openai"}))
    assert again.ok and "no OpenAI key" in again.message
    assert not (await prov.run(Action("keys.remove", {"provider": "?"}))).ok
    assert not (await prov.run(Action("nope.tool"))).ok


@pytest.mark.asyncio
async def test_tool_provider_async_publish_and_failure_is_reported() -> None:
    hub = build_model_hub(fake=True)
    got: list = []

    async def publish(topic, payload):  # noqa: ANN001, ANN202
        got.append(topic)

    prov = ModelsProvider(hub, publish=publish)
    assert (await prov.run(Action("keys.request", {"provider": "groq"}))).ok
    assert got == ["ui.open_dashboard", "ui.key_request"]

    class Broken(ModelSwitcher):
        async def switch(self, target, role="all"):  # noqa: ANN001, ANN201
            raise RuntimeError("boom")

    prov2 = ModelsProvider(hub, switcher=Broken(hub))
    res = await prov2.run(Action("models.switch", {"target": "x"}))
    assert not res.ok and res.error == "boom"
