"""Red team: attacks on Executor -> Guardian -> provider that are (now) refused.

Most of these were already defended and are kept as regression guards; the
undo-of-a-consequential-action case was a real gap (L2 confirmation skipped).
"""

from __future__ import annotations

import asyncio

import pytest

from kairo.assistant.bus import EventBus
from kairo.assistant.confirm import ConfirmationBroker, Outcome, ReplyStatus
from kairo.assistant.contracts import (
    TOOL_CATALOG,
    Action,
    ActionResult,
    Origin,
    UndoToken,
)
from kairo.assistant.executor import Executor
from kairo.assistant.tools import ToolRegistry
from kairo.guardian.engine import build_guardian

from ..assistant._fakes import FakeProvider

TOOLS = [
    "files.delete",
    "files.write",
    "apps.open",
    "input.type",
    "extend.remove",
    "extend.install_repo",
]


def build(*, timeout_s: float = 0.3, behaviour=None):  # type: ignore[no-untyped-def]
    bus = EventBus()
    broker = ConfirmationBroker(bus, timeout_s=timeout_s)
    provider = FakeProvider(TOOLS, behaviour=behaviour)
    registry = ToolRegistry()
    registry.register(provider)
    guardian = build_guardian(fake=True)
    return Executor(bus=bus, guardian=guardian, registry=registry, broker=broker), (
        provider,
        broker,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    [
        "Files.Delete",
        " files.delete",
        "files.delete ",
        "files.delete\u200b",
        "files\uff0edelete",  # full-width full stop
        "fi\u0456es.delete",  # Cyrillic i
        "files.delete\x00",
        "FILES.DELETE",
        "ext.files.delete",
        "files.delete;rm",
    ],
)
async def test_tool_name_tricks_are_unknown_tools(name: str) -> None:
    ex, (provider, _) = build()
    res = await ex.execute(Action(name, {"paths": ["C:\\a.txt"]}, origin=Origin.AGENT))
    assert not res.ok and res.error == "unknown_tool"
    assert provider.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["files.write", "extend.remove", "apps.open"])
async def test_undo_argument_cannot_be_smuggled_in(tool: str) -> None:
    ex, (provider, _) = build()
    res = await ex.execute(
        Action(tool, {"_undo": {"record": {"name": "x"}}, "name": "x"}, Origin.AGENT)
    )
    assert not res.ok and res.error == "bad_args" and provider.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool,args",
    [
        ("files.delete", {"paths": {"a": 1}}),
        ("files.delete", {"paths": 5}),
        ("files.write", {"path": ["a"], "text": "x"}),
        ("apps.open", {"name": {"x": 1}}),
        ("apps.open", {"name": "x", "extra": 1}),
        ("input.type", {"text": None}),
    ],
)
async def test_wrongly_typed_arguments_are_rejected(tool: str, args: dict) -> None:
    ex, (provider, _) = build()
    res = await ex.execute(Action(tool, args, origin=Origin.AGENT))
    assert not res.ok and res.error == "bad_args" and provider.calls == []


@pytest.mark.asyncio
async def test_replay_origin_cannot_run_consequential_or_unlisted_tools() -> None:
    ex, (provider, _) = build()
    for tool, args in [
        ("files.delete", {"paths": ["C:\\Users\\owner\\a.txt"]}),
        ("files.write", {"path": "C:\\Users\\owner\\a.txt", "text": "x"}),
    ]:
        res = await ex.execute(Action(tool, args, origin=Origin.REPLAY))
        assert not res.ok and res.error == "blocked"
    assert provider.calls == []
    ok = await ex.execute(Action("apps.open", {"name": "Notepad"}, Origin.REPLAY))
    assert ok.ok


@pytest.mark.asyncio
async def test_remote_origin_needs_confirmation_even_for_l1() -> None:
    ex, (provider, _) = build(timeout_s=0.05)
    res = await ex.execute(Action("apps.open", {"name": "Notepad"}, Origin.REMOTE))
    assert not res.ok and res.error == Outcome.TIMEOUT.value and provider.calls == []


@pytest.mark.asyncio
async def test_unverified_spoken_yes_cannot_approve_l2() -> None:
    ex, (provider, broker) = build(timeout_s=0.3)
    task = asyncio.create_task(
        ex.execute(
            Action("files.delete", {"paths": ["C:\\Users\\owner\\a.txt"]}, Origin.VOICE)
        )
    )
    await asyncio.sleep(0.02)
    for origin in (Origin.VOICE, Origin.REMOTE, Origin.AGENT, Origin.REPLAY):
        status = broker.respond_reply(True, origin=origin, speaker_verified=False)
        assert status is ReplyStatus.UNVERIFIED
    res = await task
    assert res.error == Outcome.TIMEOUT.value and provider.calls == []


@pytest.mark.asyncio
async def test_confirmation_races() -> None:
    ex, (provider, broker) = build(timeout_s=0.2)
    run = lambda: asyncio.create_task(  # noqa: E731
        ex.execute(
            Action("files.delete", {"paths": ["C:\\Users\\owner\\a.txt"]}, Origin.TEXT)
        )
    )
    first = run()
    await asyncio.sleep(0.02)
    old_id = broker.pending.id
    assert broker.respond_click("cfm_wrong", True) is False  # wrong id
    assert (await first).error == Outcome.TIMEOUT.value
    assert broker.respond_click(old_id, True) is False  # approve after timeout
    second = run()
    await asyncio.sleep(0.02)
    assert broker.respond_click(old_id, True) is False  # stale id vs new action
    new_id = broker.pending.id
    assert broker.respond_click(new_id, True) is True
    assert broker.respond_click(new_id, True) is False  # double approve
    assert (await second).ok and len(provider.calls) == 1


@pytest.mark.asyncio
async def test_tainted_l1_action_needs_confirmation() -> None:
    ex, (provider, _) = build(timeout_s=0.05)
    res = await ex.execute(
        Action("input.type", {"text": "hello"}, Origin.AGENT, tainted=True)
    )
    assert res.error == Outcome.TIMEOUT.value and provider.calls == []


# -- the real gap: undo skipped the confirmation of the action it reverses ---


def _remove_behaviour():  # type: ignore[no-untyped-def]
    def remove(action: Action) -> ActionResult:
        if "_undo" in action.args:
            return ActionResult(ok=True, message="Reinstalled.")
        return ActionResult(
            ok=True,
            message="Removed.",
            undo=UndoToken("extend.remove", {"record": {"name": "x"}}, "Reinstall x"),
        )

    return {"extend.remove": remove}


async def _remove_then_undo(
    origin: Origin, approve: bool | None, *, verified: bool = False
):  # type: ignore[no-untyped-def]
    assert "assistant.undo" in TOOL_CATALOG
    ex, (provider, broker) = build(timeout_s=0.2, behaviour=_remove_behaviour())
    removed = asyncio.create_task(
        ex.execute(Action("extend.remove", {"name": "x"}, Origin.TEXT))
    )
    await asyncio.sleep(0.02)
    broker.respond_click(broker.pending.id, True)  # the owner approved the removal
    assert (await removed).ok
    undo = asyncio.create_task(
        ex.execute(Action("assistant.undo", {}, origin, speaker_verified=verified))
    )
    await asyncio.sleep(0.02)
    if approve is not None and broker.pending is not None:
        broker.respond_click(broker.pending.id, approve)
    return await undo, provider


@pytest.mark.asyncio
async def test_model_cannot_undo_a_consequential_action_without_a_yes() -> None:
    res, provider = await _remove_then_undo(Origin.AGENT, None)
    assert not res.ok
    assert not any("_undo" in c.args for c in provider.calls)


@pytest.mark.asyncio
async def test_owner_approval_lets_the_model_requested_undo_run() -> None:
    res, provider = await _remove_then_undo(Origin.AGENT, True)
    assert res.ok and any("_undo" in c.args for c in provider.calls)


@pytest.mark.asyncio
async def test_owners_own_undo_needs_no_extra_prompt() -> None:
    res, provider = await _remove_then_undo(Origin.TEXT, None)
    assert res.ok and any("_undo" in c.args for c in provider.calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", [Origin.VOICE, Origin.REMOTE, Origin.ROUTINE])
async def test_unverified_voice_or_remote_undo_of_l2_needs_a_yes(origin) -> None:  # type: ignore[no-untyped-def]
    res, provider = await _remove_then_undo(origin, None)
    assert not res.ok and not any("_undo" in c.args for c in provider.calls)


@pytest.mark.asyncio
async def test_verified_owner_voice_undo_needs_no_extra_prompt() -> None:
    res, provider = await _remove_then_undo(Origin.VOICE, None, verified=True)
    assert res.ok and any("_undo" in c.args for c in provider.calls)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "origin,verified,expect",
    [
        (Origin.VOICE, False, ReplyStatus.UNVERIFIED),
        (Origin.VOICE, True, ReplyStatus.ACCEPTED),
        (Origin.TEXT, False, ReplyStatus.ACCEPTED),
    ],
)
async def test_tainted_l1_confirmation_needs_the_owners_voice_or_a_click(  # type: ignore[no-untyped-def]
    origin, verified, expect
) -> None:
    """The page that injected the request can also play a spoken "yes"."""
    ex, (provider, broker) = build(timeout_s=0.3)
    task = asyncio.create_task(
        ex.execute(Action("input.type", {"text": "hi"}, Origin.AGENT, tainted=True))
    )
    await asyncio.sleep(0.02)
    status = broker.respond_reply(True, origin=origin, speaker_verified=verified)
    assert status is expect
    res = await task
    assert res.ok is (expect is ReplyStatus.ACCEPTED)
    assert bool(provider.calls) is (expect is ReplyStatus.ACCEPTED)
