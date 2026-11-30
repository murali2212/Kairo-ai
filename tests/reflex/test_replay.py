"""Learned replay, named shortcuts, invalidation, persistence and concurrency."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from kairo.assistant.contracts import UNDO_ARG, Action, ActionResult, Origin
from kairo.reflex import Reflex, StaticAppIndex, build_reflex, matching
from kairo.reflex.store import Entry, ReplayStore

OK = ActionResult(ok=True, message="Done.", verified=True)
WORKSPACE = [
    Action("apps.open", {"name": "Visual Studio Code"}),
    Action("windows.place", {"app": "Visual Studio Code", "position": "left"}),
    Action("web.open", {"url": "https://github.com"}),
]


def _learn(r: Reflex, text: str, actions: list[Action], msg: str = "Done.") -> bool:
    return r.learn(text, actions, [ActionResult(ok=True, message=msg)] * len(actions))


def _tools(res) -> list[tuple[str, dict]]:
    return [(a.tool, a.args) for a in res.actions]


def test_learn_then_replay(reflex: Reflex) -> None:
    assert not reflex.handle("set up my coding workspace").handled
    assert _learn(reflex, "set up my coding workspace", WORKSPACE, "Workspace ready.")
    res = reflex.handle("Hey Kairo, set up my coding workspace please")
    assert res.handled and res.replay_key
    assert _tools(res) == [(a.tool, a.args) for a in WORKSPACE]
    assert all(a.origin is Origin.REPLAY for a in res.actions)
    assert res.intent is not None and res.intent.source == "replay"
    assert res.reply == "Workspace ready. Workspace ready. Workspace ready."
    # learning the same thing again is not new
    assert not _learn(reflex, "set up my coding workspace", WORKSPACE)


def test_replay_actions_are_fresh_copies(reflex: Reflex) -> None:
    _learn(reflex, "set up my coding workspace", WORKSPACE)
    first = reflex.handle("set up my coding workspace")
    first.actions[0].args["name"] = "tampered"
    second = reflex.handle("set up my coding workspace")
    assert second.actions[0].args["name"] == "Visual Studio Code"
    assert first.actions[0].action_id != second.actions[0].action_id


def test_order_insensitive_key_and_paraphrase(reflex: Reflex) -> None:
    acts = [
        Action("apps.open", {"name": "Microsoft Teams"}),
        Action("web.open", {"url": "https://calendar.google.com"}),
    ]
    assert _learn(reflex, "start my daily standup routine", acts)
    assert reflex.handle("launch my daily standup routine").handled  # verb synonym
    assert reflex.handle("my daily standup routine start").handled  # word order
    para = reflex.handle("start my daily standup routine today")  # soft extra word
    assert para.handled and _tools(para) == [(a.tool, a.args) for a in acts]
    assert not reflex.handle("start my weekly standup routine").handled
    assert not reflex.handle("start my daily standup routine and email priya").handled


def test_hard_tokens_block_paraphrase() -> None:
    learned = matching.content_tokens("start my daily standup routine")
    acts = [{"tool": "apps.open", "args": {"name": "Teams"}}]
    hard = matching.hard_words(acts)
    assert matching.similar(learned + ["today"], learned, hard) >= matching.THRESHOLD
    assert matching.similar(learned + ["not"], learned, hard) == 0.0
    assert matching.similar(learned + ["2"], learned, hard) == 0.0
    assert matching.similar(learned + ["teams"], learned, hard) == 0.0
    assert matching.similar([], [], hard) == 0.0


def test_argument_order_is_kept(reflex: Reflex) -> None:
    acts = [
        Action(
            "windows.layout",
            {
                "items": [
                    {"app": "Google Chrome", "position": "left"},
                    {"app": "Microsoft Edge", "position": "right"},
                ]
            },
        )
    ]
    assert _learn(reflex, "research layout with chrome then edge", acts)
    assert reflex.handle("research layout with chrome then edge").handled
    swapped = reflex.handle("research layout with edge then chrome")
    assert not swapped.handled  # same words, sides would flip


def test_slot_swap_to_another_installed_app() -> None:
    idx = StaticAppIndex(["Google Chrome", "Microsoft Edge"])
    r = build_reflex(app_index=idx, fake=True)
    acts = [
        Action("apps.open", {"name": "Google Chrome"}),
        Action("windows.place", {"app": "Google Chrome", "position": "right"}),
    ]
    assert r.learn(
        "set up chrome for reading",
        acts,
        [ActionResult(ok=True, message="Google Chrome is ready.")] * 2,
    )
    res = r.handle("set up edge for reading")
    assert res.handled
    assert _tools(res) == [
        ("apps.open", {"name": "Microsoft Edge"}),
        ("windows.place", {"app": "Microsoft Edge", "position": "right"}),
    ]
    assert "Microsoft Edge" in res.reply and "Chrome" not in res.reply
    assert not r.handle("set up firefox for reading").handled  # not installed
    assert not r.handle("set up chrome for writing").handled


def test_template_needs_exactly_one_app() -> None:
    idx = StaticAppIndex()
    two = [
        {
            "tool": "windows.layout",
            "args": {
                "items": [
                    {"app": "Google Chrome", "position": "left"},
                    {"app": "Spotify", "position": "right"},
                ]
            },
        }
    ]
    assert matching.make_template("chrome and spotify setup", two, idx) == ("", "")
    one = [{"tool": "apps.open", "args": {"name": "Spotify"}}]
    assert matching.make_template("spotify spotify party", one, idx) == ("", "")
    assert matching.make_template("party time", one, idx) == ("", "")
    assert matching.make_template("party with spotify", one, idx) == (
        "party with {app}",
        "Spotify",
    )
    assert matching.match_template(["party", "with"], "party with {app}") is None
    assert matching.match_template(["x"], "no slot") is None


@pytest.mark.parametrize(
    ("actions", "results"),
    [
        ([Action("files.delete", {"paths": ["a"]})], [OK]),  # L2
        ([Action("input.click", {"x": 1, "y": 2})], [OK]),  # reads context
        ([Action("web.search", {"query": "x"})], [OK]),  # not replayable
        ([Action("apps.open", {"name": "Slack"}, tainted=True)], [OK]),
        ([Action("apps.open", {"name": "Slack", UNDO_ARG: {}})], [OK]),
        ([Action("apps.open", {"name": object()})], [OK]),  # not serialisable
        ([Action("no.such_tool", {})], [OK]),
        ([Action("apps.open", {"name": "Slack"})], [ActionResult(ok=False)]),
        (
            [Action("apps.open", {"name": "Slack"})],
            [ActionResult(ok=True, verified=False)],
        ),
        ([Action("apps.open", {"name": "Slack"})], []),
        ([], []),
    ],
)
def test_learn_rejects_unsafe_or_failed(reflex: Reflex, actions, results) -> None:
    assert not reflex.learn("get ready for the day", actions, results)
    assert not reflex.handle("get ready for the day").handled


@pytest.mark.parametrize(
    "text",
    [
        "open this for me",  # deixis
        "open spotify",  # the grammar already does it
        "my key is sk-proj-abcdefgh12345678ijkl",  # secret
        "",
        "when i say party, open spotify",
        "forget party",
        " ".join(["word"] * 20),
    ],
)
def test_learn_rejects_texts(reflex: Reflex, text: str) -> None:
    assert not _learn(reflex, text, [Action("apps.open", {"name": "Slack"})])


def test_failed_verification_invalidates(reflex: Reflex) -> None:
    acts = [Action("apps.open", {"name": "Slack"})]
    _learn(reflex, "get ready for the day", acts)
    res = reflex.handle("get ready for the day")
    assert res.handled
    # the daemon reports that the replay did not verify
    assert (
        reflex.learn(
            "get ready for the day", acts, [ActionResult(ok=True, verified=False)]
        )
        is False
    )
    assert not reflex.handle("get ready for the day").handled
    _learn(reflex, "get ready for the day", acts)
    key = reflex.handle("get ready for the day").replay_key
    assert reflex.invalidate(key)
    assert not reflex.invalidate(key)
    assert not reflex.handle("get ready for the day").handled


def test_forget_learned(reflex: Reflex) -> None:
    _learn(reflex, "get ready for the day", [Action("apps.open", {"name": "Slack"})])
    assert reflex.forget("get ready for the day")
    assert not reflex.forget("get ready for the day")
    assert not reflex.handle("get ready for the day").handled


# ------------------------------------------------------------- shortcuts


def test_named_shortcut_teach_run_forget(reflex: Reflex) -> None:
    taught = reflex.handle("When I say focus mode, close Slack and open Notion.")
    assert taught.handled and not taught.actions
    assert "focus mode" in taught.reply
    assert taught.intent is not None and taught.intent.name == "reflex.teach"
    expected = [("apps.close", {"name": "Slack"}), ("apps.open", {"name": "Notion"})]
    for phrase in (
        "focus mode",
        "start focus mode",
        "activate focus mode",
        "do focus mode",
    ):
        res = reflex.handle(phrase)
        assert _tools(res) == expected, phrase
        assert res.intent is not None and res.intent.name == "shortcut"
    gone = reflex.handle("forget the focus mode shortcut")
    assert gone.handled and "focus mode" in gone.reply and not gone.actions
    res = reflex.handle("focus mode")
    assert not res.handled  # bare "focus mode" is not the system toggle either


def test_shortcut_without_comma_and_precedence(reflex: Reflex) -> None:
    assert reflex.handle(
        "when i say movie time open netflix and dim the screen"
    ).handled
    assert _tools(reflex.handle("movie time")) == [
        ("web.open", {"url": "https://www.netflix.com"}),
        ("system.brightness", {"delta": -10}),
    ]
    reflex.handle("when i say dark mode, open spotify")
    assert _tools(reflex.handle("dark mode")) == [("apps.open", {"name": "Spotify"})]


def test_shortcut_rejections(reflex: Reflex) -> None:
    # body not understood, or not replayable (system.power is L2): the AI handles it
    assert not reflex.handle("when i say bedtime, shut down the computer").handled
    assert not reflex.handle("when i say bedtime, do my homework").handled
    assert not reflex.handle("when i say this, open chrome").handled
    assert not reflex.handle("bedtime").handled
    assert reflex.forget("bedtime") is False
    assert not reflex.handle("forget bedtime").handled


def test_shortcut_is_not_invalidated(reflex: Reflex) -> None:
    reflex.handle("when i say party, open spotify")
    key = reflex.handle("party").replay_key
    assert key and not reflex.invalidate(key)
    assert reflex.handle("party").handled
    assert not _learn(reflex, "party", [Action("apps.open", {"name": "Slack"})])
    assert reflex.forget("party")


def test_preview_does_not_save_or_forget(reflex: Reflex) -> None:
    prev = reflex.preview("when i say party, open spotify")
    assert prev.handled and "party" in prev.reply
    assert not reflex.handle("party").handled
    reflex.handle("when i say party, open spotify")
    assert reflex.preview("forget party").handled
    assert reflex.handle("party").handled
    assert _tools(reflex.preview("open spotify")) == [
        ("apps.open", {"name": "Spotify"})
    ]


def test_remote_origin_is_kept_on_replay(reflex: Reflex) -> None:
    reflex.handle("when i say party, open spotify")
    res = reflex.handle("party", origin=Origin.REMOTE)
    assert all(a.origin is Origin.REMOTE for a in res.actions)


def test_secret_never_echoed(reflex: Reflex) -> None:
    secret = "sk-proj-abcdefgh12345678ijkl"
    res = reflex.handle(f"my openai key is {secret}")
    assert res.handled
    assert _tools(res) == [("keys.request", {"provider": "openai"})]
    blob = repr(res)
    assert secret not in blob and "abcdefgh" not in blob
    other = reflex.handle(f"please remember {secret}")
    assert other.handled and not other.actions and secret not in repr(other)


def test_unhandled_open_carries_hint(reflex: Reflex) -> None:
    res = reflex.handle("open my thesis notes")
    assert not res.handled
    assert res.intent is not None and res.intent.name == "apps.open"
    assert res.intent.slots == {"name": "my thesis notes"}
    assert res.intent.confidence < 0.5
    assert reflex.handle("blah blah").intent is None


# ------------------------------------------------------------- persistence


def test_persistence_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "kairo" / "reflex.json"
    r1 = build_reflex(store_path=path, fake=True)
    assert _learn(r1, "set up my coding workspace", WORKSPACE)
    r1.handle("when i say party, open spotify")
    assert path.exists()
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["version"] == 1 and len(doc["entries"]) == 2
    assert not list(path.parent.glob("*.tmp"))
    r2 = build_reflex(store_path=path, fake=True)
    assert _tools(r2.handle("set up my coding workspace")) == [
        (a.tool, a.args) for a in WORKSPACE
    ]
    assert r2.handle("party").handled
    # a change made by r2 is seen by r1 without restarting
    assert r2.forget("party")
    assert not r1.handle("party").handled


def test_store_directory_path_and_corrupt_file(tmp_path: Path) -> None:
    store = ReplayStore(tmp_path)
    assert store.path == tmp_path / "reflex.json"
    (tmp_path / "reflex.json").write_text("{not json", encoding="utf-8")
    assert ReplayStore(tmp_path).entries() == []
    store2 = ReplayStore(tmp_path / "reflex.json")
    store2.put(Entry(key="k", phrase="p", actions=[{"tool": "apps.open", "args": {}}]))
    assert len(ReplayStore(tmp_path / "reflex.json")) == 1
    store2.clear()
    assert len(store2) == 0
    assert not store2.remove("k")


def test_in_memory_store() -> None:
    store = ReplayStore(None)
    e = Entry(key="k", phrase="p", actions=[])
    assert store.put(e) and store.get("k") is e and list(store) == [e]
    assert store.remove("k") and store.get("k") is None


NAMES = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel"]


def test_concurrent_learning_loses_nothing(tmp_path: Path) -> None:
    path = tmp_path / "reflex.json"
    engines = [build_reflex(store_path=path, fake=True) for _ in range(4)]
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            r = engines[n % len(engines)]
            for i in range(10):
                ok = _learn(
                    r,
                    f"routine {NAMES[n]} step {i}",
                    [Action("apps.open", {"name": "Slack"})],
                )
                assert ok
                assert r.handle(f"routine {NAMES[n]} step {i}").handled
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    fresh = ReplayStore(path)
    assert len(fresh) == 80
    for n in range(8):
        assert (
            build_reflex(store_path=path, fake=True)
            .handle(f"routine {NAMES[n]} step 9")
            .handled
        )


def test_concurrent_handle_is_safe(reflex: Reflex) -> None:
    _learn(reflex, "get ready for the day", [Action("apps.open", {"name": "Slack"})])
    results: list[bool] = []

    def worker() -> None:
        for _ in range(200):
            results.append(reflex.handle("get ready for the day").handled)
            results.append(reflex.handle("open spotify").handled)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 1600 and all(results)
