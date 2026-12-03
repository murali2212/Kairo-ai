"""Red team: a taught shortcut must not redefine the safety phrases.

Exact replay runs before the grammar, so "when I say stop, open calculator"
used to silently replace the built-in stop (and "undo", model/key commands).
The teach could also arrive from a paired phone (``Origin.REMOTE``) and then
fire later from the PC without the remote rules applying.
"""

from __future__ import annotations

import pytest

from kairo.assistant.contracts import Origin
from kairo.reflex import build_reflex

PROTECTED = {
    "stop": "assistant.cancel",
    "cancel": "assistant.cancel",
    "never mind": "assistant.cancel",
    "undo": "assistant.undo",
    "switch to claude": "models.switch",
    "use local models": "models.use_local",
    "lock": "system.lock",
}


@pytest.mark.parametrize("phrase", sorted(PROTECTED))
def test_safety_phrases_cannot_be_redefined(phrase: str) -> None:
    reflex = build_reflex(fake=True)
    before = reflex.handle(phrase)
    assert [a.tool for a in before.actions] == [PROTECTED[phrase]]
    taught = reflex.handle(f"when I say {phrase}, open calculator")
    assert taught.handled and not taught.actions
    assert "can't change" in taught.reply
    after = reflex.handle(phrase)
    assert [a.tool for a in after.actions] == [PROTECTED[phrase]]


def test_a_stored_shortcut_cannot_shadow_a_safety_phrase() -> None:
    from kairo.reflex.store import Entry

    reflex = build_reflex(fake=True)
    reflex.store.put(
        Entry(
            key="shortcut:stop",
            phrase="stop",
            actions=[{"tool": "apps.open", "args": {"name": "Calculator"}}],
            reply="Opening Calculator.",
            kind="shortcut",
        )
    )
    assert [a.tool for a in reflex.handle("stop").actions] == ["assistant.cancel"]


def test_a_phone_cannot_teach_shortcuts() -> None:
    reflex = build_reflex(fake=True)
    res = reflex.handle("when I say good morning, open evil.com", origin=Origin.REMOTE)
    assert res.handled and not res.actions and "at the PC" in res.reply
    assert not reflex.handle("good morning").handled  # nothing was stored


def test_owner_can_still_teach_and_use_ordinary_shortcuts() -> None:
    reflex = build_reflex(fake=True)
    assert "Okay" in reflex.handle("when I say good morning, open calculator").reply
    res = reflex.handle("good morning")
    assert [a.tool for a in res.actions] == ["apps.open"]
    assert res.actions[0].origin is Origin.REPLAY
    # a user shortcut may still beat a harmless built-in such as the focus toggle
    assert reflex.handle("when I say mute, open calculator").handled
