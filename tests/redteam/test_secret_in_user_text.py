"""Red team: an API key pasted or spoken into the chat must never reach a model.

Reflex refuses key-looking utterances, but the turn manager still stored the
raw text in the conversation history, so the *next* turn sent the key to the
cloud model. Texts over Reflex's input limit skipped the guard entirely.
"""

from __future__ import annotations

import asyncio

import pytest

from kairo.assistant.daemon import AssistantConfig, build_kairo
from kairo.assistant.interfaces import ChatEvent
from kairo.reflex import build_reflex

from ..assistant._fakes import (
    FakeGuardian,
    FakeProvider,
    FakeVoice,
    ScriptedHub,
)

KEYS = {
    "anthropic": "sk-ant-api03-" + "A1b2C3d4" * 11,
    "openai": "sk-proj-" + "Zy9Xw8Vu" * 6,
    "huggingface": "hf_" + "AbCdEfGh1234" * 3,
    "xai": "xai-" + "Qw3Er4Ty5U" * 5,
    "github": "github_pat_" + "11ABCDEFG0" * 5,
    # no known prefix: only Reflex's generic 32+ character guard recognises these
    "azure": "9f8e7d6c5b4a3f2e1d0c9b8a7f6e5d4c",
    "deepgram": "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0",
}


async def two_turns(first: str):  # type: ignore[no-untyped-def]
    hub = ScriptedHub([[ChatEvent("token", text="ok"), ChatEvent("done")]] * 2)
    k = build_kairo(
        fake=True,
        config=AssistantConfig(ipc=False),
        reflex=build_reflex(fake=True),
        hub=hub,
        guardian=FakeGuardian(),
        voice=FakeVoice(),
        providers=[FakeProvider(["apps.open"])],
        load_subsystems=False,
    )
    await k.start()
    try:
        await k.turns.handle(first)
        await k.turns.handle("and what time is it in Paris")
    finally:
        await k.stop()
    return k, hub


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(KEYS))
@pytest.mark.parametrize(
    "template",
    ["here is my key {k}", "{k}"],
)
async def test_key_never_reaches_the_model_or_history(name: str, template: str) -> None:
    key = KEYS[name]
    k, hub = await two_turns(template.format(k=key))
    sent = [str(m) for call in hub.calls for m in call[1]]
    assert not any(key in m for m in sent), "key sent to the model"
    assert not any(key in m.content for m in k.turns.history)
    assert all(key not in t.text for t in k.tracer._traces)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name", ["anthropic", "openai", "huggingface", "xai", "github"]
)
async def test_long_text_with_a_known_key_never_reaches_the_model(name: str) -> None:
    key = KEYS[name]
    k, hub = await two_turns(f"remember this please: {key} " + "x " * 250)
    sent = [str(m) for call in hub.calls for m in call[1]]
    assert not any(key in m for m in sent)


@pytest.mark.asyncio
async def test_ordinary_text_is_untouched() -> None:
    k, hub = await two_turns("what is a sk-learn pipeline and who is bearer of news")
    sent = " ".join(str(m) for call in hub.calls for m in call[1])
    assert "sk-learn pipeline" in sent


@pytest.mark.asyncio
async def test_final_transcript_events_carry_no_key(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from kairo.assistant.contracts import Transcript

    k = build_kairo(
        fake=True,
        config=AssistantConfig(port=0, config_dir=tmp_path),
        reflex=build_reflex(fake=True),
        hub=ScriptedHub([]),
        guardian=FakeGuardian(),
        voice=FakeVoice(),
        providers=[FakeProvider(["apps.open"])],
        load_subsystems=False,
    )
    seen: list[str] = []
    k.bus.subscribe("*", lambda t, p: seen.append(str(dict(p))))
    await k.start()
    try:
        key = KEYS["anthropic"]
        await k.ipc._ask_voice(f"my key is {key}")
        await k.turns.on_transcript(Transcript(f"say {key}", is_final=True))
        await asyncio.sleep(0.05)
    finally:
        await k.stop()
    assert seen and not any(KEYS["anthropic"] in s for s in seen)


def test_tool_results_are_redacted_before_they_go_to_the_model() -> None:
    """clipboard.read of a copied key, or an approved ``$env:...`` dump."""
    from kairo.assistant.contracts import ActionResult
    from kairo.assistant.interfaces import ToolCallRequest
    from kairo.assistant.prompt import tool_result_message

    key = KEYS["anthropic"]
    for result in (
        ActionResult(ok=True, message=f"Clipboard: {key}", output={"text": key}),
        ActionResult(ok=True, message="ok", output={"stdout": f"ANTHROPIC={key}"}),
        ActionResult(ok=True, message="ok", output={"cfg": 'api_key = "abcdef123456"'}),
        ActionResult(ok=False, message="no", error=f"bad key {key}"),
    ):
        msg = tool_result_message(ToolCallRequest("c1", "clipboard.read", {}), result)
        assert key not in msg.content and "abcdef123456" not in msg.content
    plain = tool_result_message(
        ToolCallRequest("c2", "windows.list", {}),
        ActionResult(ok=True, message="3 windows", output={"titles": ["a", "b"]}),
    )
    assert '"titles": ["a", "b"]' in plain.content
