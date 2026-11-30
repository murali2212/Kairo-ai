"""The labelled corpus: exact actions, 100 % precision, documented args, latency."""

from __future__ import annotations

import statistics
import time

import pytest

from kairo.assistant.contracts import TOOL_CATALOG, Origin
from kairo.reflex import Reflex, build_reflex
from tests.reflex.corpus import CORPUS, NEGATIVES, POSITIVES, Reply

_R = build_reflex(fake=True)

# Values the canonical catalog documents for enum-like params. "other" (relative
# monitor) is a proposed addition to windows.place's monitor doc (see report).
ENUMS = {
    ("windows.place", "position"): {
        "left",
        "right",
        "top",
        "bottom",
        "full",
        "center",
        "left-third",
        "right-third",
        "center-third",
        "top-left",
        "top-right",
        "bottom-left",
        "bottom-right",
    },
    ("windows.place", "monitor"): {"laptop", "external", "1", "2", "other"},
    ("media.control", "command"): {"play", "pause", "toggle", "next", "previous"},
    ("media.play", "service"): {"spotify", "youtube", "auto"},
    ("system.toggle", "setting"): {
        "wifi",
        "bluetooth",
        "dark_mode",
        "night_light",
        "focus",
        "airplane",
    },
    ("system.toggle", "state"): {"on", "off", "toggle"},
    ("system.power", "action"): {"lock", "sleep", "signout", "restart", "shutdown"},
    ("system.screenshot", "target"): {"screen", "window", "region"},
    ("models.switch", "role"): {"fast", "smart", "vision", "code", "all"},
}


def _check(text: str, expected: object) -> None:
    res = _R.handle(text)
    got = [(a.tool, a.args) for a in res.actions]
    if expected is None:
        assert not res.handled, f"{text!r} must not be instant, got {got}"
        assert not res.actions
    elif isinstance(expected, Reply):
        assert res.handled and not got, (text, got)
        assert expected.contains in res.reply, (text, res.reply)
    else:
        assert res.handled, f"{text!r} not handled"
        assert got == [(t, a) for t, a in expected], text  # type: ignore[union-attr]


def test_corpus_size_requirements() -> None:
    assert len(CORPUS) >= 400
    assert len(NEGATIVES) >= 80
    assert len({t for t, _ in CORPUS}) == len(CORPUS), "duplicate utterances"


@pytest.mark.parametrize(("text", "expected"), POSITIVES, ids=[t for t, _ in POSITIVES])
def test_positive(text: str, expected: object) -> None:
    _check(text, expected)


@pytest.mark.parametrize("text", NEGATIVES)
def test_must_not_trigger(text: str) -> None:
    _check(text, None)


def test_precision_is_100_percent() -> None:
    false_positives = []
    wrong = []
    for text, expected in CORPUS:
        res = _R.handle(text)
        if not res.handled:
            continue
        got = [(a.tool, a.args) for a in res.actions]
        if expected is None:
            false_positives.append(text)
        elif isinstance(expected, Reply):
            if got or expected.contains not in res.reply:
                wrong.append(text)
        elif got != [(t, a) for t, a in expected]:
            wrong.append(text)
    assert not false_positives and not wrong, (false_positives, wrong)


def test_all_actions_use_catalog_tools_and_documented_args() -> None:
    for text, _ in CORPUS:
        for action in _R.handle(text).actions:
            spec = TOOL_CATALOG.get(action.tool)
            assert spec is not None, (text, action.tool)
            assert set(action.args) <= set(spec.params), (
                text,
                action.tool,
                action.args,
            )
            for key, value in action.args.items():
                allowed = ENUMS.get((action.tool, key))
                if allowed is not None:
                    assert value in allowed, (text, action.tool, key, value)
            if action.tool == "windows.layout":
                for item in action.args["items"]:
                    assert set(item) <= {"app", "position", "monitor"}
                    assert item["position"] in ENUMS[("windows.place", "position")]


def test_actions_carry_origin_and_ids() -> None:
    res = _R.handle("open spotify", origin=Origin.TEXT)
    (action,) = res.actions
    assert action.origin is Origin.TEXT
    assert action.request_id.startswith("req_") and action.action_id.startswith("act_")
    assert res.intent is not None and res.intent.source == "grammar"
    assert res.intent.name == "apps.open"


def _bench_corpus() -> list[str]:
    texts = [t for t, _ in CORPUS]
    extra = [f"{t} please" for t in texts]
    return (texts + extra)[:500]


def test_latency_p95_under_5ms() -> None:
    r: Reflex = build_reflex(fake=True)
    # Two learned replays and a shortcut so the replay paths are exercised too.
    r.handle("when i say focus mode, close slack and open notion")
    utterances = _bench_corpus()
    assert len(utterances) == 500
    for text in utterances[:50]:  # warm caches
        r.handle(text)
    timings = []
    for text in utterances:
        t0 = time.perf_counter()
        r.handle(text)
        timings.append((time.perf_counter() - t0) * 1000.0)
    timings.sort()
    p95 = timings[int(len(timings) * 0.95) - 1]
    p50 = statistics.median(timings)
    assert p95 < 5.0, f"p95={p95:.2f} ms p50={p50:.2f} ms"


def test_reported_elapsed_ms() -> None:
    res = _R.handle("set volume to 30")
    assert 0 < res.elapsed_ms < 50
