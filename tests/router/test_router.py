"""Router: accuracy on a held-out corpus, roles, escalation, corrections."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kairo.assistant.contracts import Route, RouteDecision
from kairo.assistant.interfaces import RouteContext, RouterEngine
from kairo.reflex import build_reflex
from kairo.reflex.text import normalize
from kairo.router import ACK_THRESHOLD_MS, Router, build_router, needs_ack
from kairo.router.classifier import NaiveBayes, features
from kairo.router.rules import action_clauses, apply_rules, strip_lead
from kairo.router.seed import SEED
from tests.router.corpus import CORPUS

ROUTER = build_router(reflex=build_reflex(fake=True))
PLAIN = build_router(fake=True)


def test_protocol_and_seed_shape() -> None:
    assert isinstance(ROUTER, RouterEngine)
    labels = {label for _, label in SEED}
    assert labels == {"easy", "show", "work", "agent"}
    assert len(SEED) >= 300
    assert len(CORPUS) >= 150


def test_heldout_is_disjoint_from_seed() -> None:
    seed = {normalize(t) for t, _ in SEED}
    assert not [t for t, _ in CORPUS if normalize(t) in seed]


def test_heldout_accuracy_at_least_90_percent() -> None:
    wrong = [
        (t, want, ROUTER.route(t).route.value)
        for t, want in CORPUS
        if ROUTER.route(t).route.value != want
    ]
    accuracy = 1 - len(wrong) / len(CORPUS)
    assert accuracy >= 0.90, (accuracy, wrong)


def test_classifier_alone_generalises() -> None:
    nb = NaiveBayes().fit(SEED)
    items = [(t, label) for t, label in CORPUS if label != "instant"]
    acc = sum(nb.predict(normalize(t))[0] == label for t, label in items) / len(items)
    assert acc >= 0.85


@pytest.mark.parametrize(
    ("text", "route", "role"),
    [
        ("open spotify", Route.INSTANT, "fast"),
        ("what's the capital of peru", Route.EASY, "fast"),
        ("teach me how to use git", Route.SHOW, "vision"),
        ("where is the save button", Route.SHOW, "vision"),
        ("explain how vaccines work with a diagram", Route.SHOW, "vision"),
        ("summarize this page", Route.WORK, "vision"),
        ("compare these two phones for me", Route.WORK, "vision"),
        ("explain blockchain in detail", Route.WORK, "smart"),
        ("fix the bug in my payment code", Route.AGENT, "code"),
        ("write a python script to clean my csv", Route.AGENT, "code"),
        ("research the best budget phones", Route.AGENT, "smart"),
        ("send an email to priya about the invoice", Route.AGENT, "smart"),
        (
            "open chrome and search for flights then email the cheapest to me and "
            "book it and add it to my calendar",
            Route.AGENT,
            "smart",
        ),
    ],
)
def test_routes_and_roles(text: str, route: Route, role: str) -> None:
    d = ROUTER.route(text)
    assert (d.route, d.model_role) == (route, role), d.reason
    assert d.reason


def test_without_reflex_commands_are_easy() -> None:
    assert PLAIN.route("open spotify").route is Route.EASY
    assert PLAIN.route("").route is Route.EASY


def test_expected_ms_and_ack() -> None:
    assert ROUTER.route("open spotify").expected_ms < ACK_THRESHOLD_MS
    assert not needs_ack(ROUTER.route("open spotify"))
    assert not needs_ack(ROUTER.route("what's the capital of peru"))
    for text in ("teach me git", "summarize this page", "write an essay on rain"):
        assert needs_ack(ROUTER.route(text)), text
    fast = build_router(latency_ms={Route.WORK: 900.0})
    assert fast.route("summarize this page").expected_ms == 900.0


def _d(route: Route, role: str) -> RouteDecision:
    return RouteDecision(route=route, model_role=role)


@pytest.mark.parametrize(
    ("start", "expected"),
    [
        ((Route.INSTANT, "fast"), (Route.EASY, "fast")),
        ((Route.EASY, "fast"), (Route.WORK, "smart")),
        ((Route.EASY, "vision"), (Route.WORK, "vision")),
        ((Route.WORK, "smart"), (Route.AGENT, "smart")),
        ((Route.WORK, "vision"), (Route.AGENT, "smart")),
        ((Route.WORK, "code"), (Route.AGENT, "code")),
        ((Route.SHOW, "vision"), (Route.SHOW, "smart")),
        ((Route.SHOW, "smart"), None),
        ((Route.AGENT, "fast"), (Route.AGENT, "smart")),
        ((Route.AGENT, "smart"), None),
        ((Route.AGENT, "code"), None),
    ],
)
def test_escalate(start, expected) -> None:
    nxt = ROUTER.escalate(_d(*start), "verification failed")
    if expected is None:
        assert nxt is None
    else:
        assert nxt is not None and (nxt.route, nxt.model_role) == expected
        assert "verification failed" in nxt.reason
        assert nxt.expected_ms == ROUTER.latency[nxt.route]


def test_escalation_chain_terminates() -> None:
    d: RouteDecision | None = ROUTER.route("open spotify")
    seen = []
    while d is not None:
        seen.append(d.route)
        d = ROUTER.escalate(d, "again")
    assert seen == [Route.INSTANT, Route.EASY, Route.WORK, Route.AGENT]


def test_context_screen_reference_and_failures() -> None:
    plain = PLAIN.route("what is the capital of peru")
    assert plain.route is Route.EASY
    screen = PLAIN.route(
        "what is the capital of peru", RouteContext(has_screen_reference=True)
    )
    assert (screen.route, screen.model_role) == (Route.WORK, "vision")
    failed = PLAIN.route("what is the capital of peru", RouteContext(recent_failures=1))
    assert (failed.route, failed.model_role) == (Route.WORK, "smart")
    top = PLAIN.route("research electric cars", RouteContext(recent_failures=2))
    assert top.route is Route.AGENT  # already at the top: unchanged


def test_learn_correction_and_persistence(tmp_path: Path) -> None:
    path = tmp_path / "router.json"
    r = build_router(store_path=path)
    text = "Kairo, sort out my weekend"
    before = r.route(text).route
    target = Route.AGENT if before is not Route.AGENT else Route.WORK
    r.learn_correction(text, target)
    assert r.route(text).route is target
    assert r.route("sort out my weekend please").route is target  # normalised key
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["corrections"] == [
        {"text": "sort out my weekend", "route": target.value}
    ]
    assert not list(tmp_path.glob("*.tmp"))
    again = build_router(store_path=tmp_path)  # directory -> router.json
    assert again.path == path
    assert again.route(text).route is target
    again.learn_correction(text, "easy")
    assert build_router(store_path=path).route(text).route is Route.EASY


def test_corrections_generalise_through_the_classifier() -> None:
    r = build_router()
    phrase = "zorbify the quarterly widgets"
    for _ in range(3):
        r.learn_correction(f"{phrase} {_}", Route.SHOW)
    assert r.route("zorbify the widgets").route is Route.SHOW


def test_learn_correction_errors(tmp_path: Path) -> None:
    r = build_router()
    with pytest.raises(ValueError):
        r.learn_correction("   ", Route.EASY)
    with pytest.raises(ValueError):
        r.learn_correction("hello", "nonsense")
    bad = tmp_path / "router.json"
    bad.write_text("{oops", encoding="utf-8")
    assert build_router(store_path=bad).corrections == {}


def test_routing_is_fast() -> None:
    texts = [t for t, _ in CORPUS]
    timings = []
    for t in texts:
        t0 = time.perf_counter()
        PLAIN.route(t)
        timings.append((time.perf_counter() - t0) * 1000)
    timings.sort()
    assert timings[int(len(timings) * 0.95)] < 10.0


@settings(max_examples=200, deadline=None)
@given(st.text(max_size=300))
def test_route_never_crashes_and_is_deterministic(text: str) -> None:
    a, b = PLAIN.route(text), PLAIN.route(text)
    assert (a.route, a.model_role, a.reason) == (b.route, b.model_role, b.reason)
    assert a.model_role in {"fast", "smart", "vision", "code"}
    assert a.expected_ms > 0


# ---------------------------------------------------------------- units


def test_rules_units() -> None:
    assert strip_lead("hey um so open chrome") == "open chrome"
    assert action_clauses("open chrome and play music then mute") == 3
    assert apply_rules("") is None
    assert apply_rules("um") is None
    hit = apply_rules("hello there")
    assert hit is not None and hit.route is Route.EASY
    assert apply_rules("what is this") is None  # points at the screen


def test_classifier_units() -> None:
    nb = NaiveBayes()
    with pytest.raises(ValueError):
        nb.predict("anything")
    assert nb.predict_proba("x") == {}
    nb.fit([("hello there", "easy"), ("write a long report", "agent")])
    proba = nb.predict_proba("write a report")
    assert abs(sum(proba.values()) - 1) < 1e-9
    assert nb.predict("write a report")[0] == "agent"
    assert nb.labels == ["agent", "easy"]
    feats = features("open chrome and send an email to everyone in the whole team now")
    assert "open_chrome" in feats and "__long" in feats and "__first_open" in feats


def test_router_class_is_constructible_directly() -> None:
    r = Router()
    assert r.route("hello").route is Route.EASY
