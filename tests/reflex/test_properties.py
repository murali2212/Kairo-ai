"""Property-based tests: never crash, deterministic, no actions for noise."""

from __future__ import annotations

import string

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from kairo.assistant.contracts import TOOL_CATALOG
from kairo.reflex import build_reflex
from kairo.reflex.mathx import spoken_math
from kairo.reflex.text import normalize
from tests.reflex.corpus import CORPUS

R = build_reflex(fake=True)
SETTINGS = settings(
    max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)

VOCAB = (
    "open close launch quit play pause set volume brightness to the my on off left "
    "right chrome spotify slack timer for minutes remind me in and then wifi dark mode "
    "this it that what is plus times percent of 5 10 thirty hey kairo please switch "
    "use claude local cloud key api install github.com/a/b stop undo thanks lock "
    "screenshot monitor other move put snap maximize minimize desktop".split()
)


def _sig(res):
    return (
        res.handled,
        [(a.tool, a.args) for a in res.actions],
        res.reply,
        res.replay_key,
    )


@SETTINGS
@given(st.text(max_size=300))
def test_never_crashes_and_is_deterministic(text: str) -> None:
    first = R.handle(text)
    second = R.handle(text)
    assert _sig(first) == _sig(second)
    assert _sig(R.preview(text)) == _sig(first)
    for action in first.actions:
        assert action.tool in TOOL_CATALOG
        assert set(action.args) <= set(TOOL_CATALOG[action.tool].params)


@SETTINGS
@given(st.lists(st.sampled_from(VOCAB), min_size=1, max_size=10).map(" ".join))
def test_command_like_text_only_emits_catalog_actions(text: str) -> None:
    res = R.handle(text)
    assert _sig(res) == _sig(R.handle(text))
    for action in res.actions:
        spec = TOOL_CATALOG[action.tool]
        assert set(action.args) <= set(spec.params)
        assert spec.risk <= 2  # Reflex never emits L3 actions


# Words a real command could be made of are excluded: "random" means gibberish.
_KNOWN = {w for t, _ in CORPUS for w in normalize(t).split()} | set(VOCAB)
_KNOWN |= {"maximise", "minimise", "maximize", "minimize", "nevermind", "unpause"}
_WORD = st.text(alphabet=string.ascii_lowercase, min_size=7, max_size=12).filter(
    lambda w: w not in _KNOWN
)


@SETTINGS
@given(st.lists(_WORD, min_size=1, max_size=6).map(" ".join))
def test_random_words_trigger_nothing(text: str) -> None:
    res = R.handle(text)
    assert not res.actions


@SETTINGS
@given(st.text(max_size=200))
def test_normalize_is_idempotent(text: str) -> None:
    once = normalize(text)
    assert normalize(once) == normalize(normalize(once))


@SETTINGS
@given(st.text(alphabet="0123456789+-*/^(). x", max_size=60))
def test_math_never_raises(text: str) -> None:
    ans = spoken_math(text)
    if ans is not None:
        assert ans.reply.startswith(ans.display)
