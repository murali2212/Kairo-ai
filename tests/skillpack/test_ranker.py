"""Relevance and speed of the skill ranker."""

from __future__ import annotations

import time

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.skillpack import SkillPack, match_skills
from kairo.skillpack.ranker import SkillDoc, SkillRanker, tokenize


@pytest.fixture(scope="module")
def pack() -> SkillPack:
    return SkillPack.load(include_user=False)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("cut my video into reels", "video-editing"),
        ("post this on instagram", "social-media-manager"),
        ("I don't know how to change my wallpaper, guide me", "screen-teaching"),
        ("add captions to this clip", "captions-subtitles"),
        ("make a thumbnail for my youtube video", "thumbnails-and-graphics"),
        ("find me royalty free background music", "resource-gathering"),
        ("my wifi is not working", "windows-power-user"),
        ("switch to local models", "model-management"),
        ("install this github repo", "repo-install"),
        ("organize my downloads folder", "file-organizer"),
        ("summarise this pdf", "documents-office"),
        ("explain how an engine works with a diagram", "explain-with-visuals"),
        ("which laptop should I buy", "shopping-research"),
        ("plan a trip to goa", "travel-planning"),
        ("write a hook for my next reel", "content-creation"),
        ("research the latest on solar panels", "web-research"),
        ("teach me fractions", "learning-tutor"),
        ("make a presentation about our sales", "presentation-builder"),
        ("check my email", "email-and-calendar"),
        ("take notes of this meeting", "meeting-notes"),
        ("build me an app with Claude Code", "coding-delegation"),
        ("analyse this spreadsheet of sales", "data-analysis-and-charts"),
    ],
)
def test_relevance(pack: SkillPack, query: str, expected: str) -> None:
    matches = pack.match(query, top_k=3)
    assert matches and matches[0].name == expected, [m.name for m in matches]


def test_match_shape_for_prompt_builder(pack: SkillPack) -> None:
    from kairo.assistant.prompt import SkillMatcher

    m = match_skills("cut my video into reels", 2, pack=pack)
    assert len(m) == 2 and m[0].score >= m[1].score
    assert m[0].short_instructions.startswith("Run skills/video-editing")
    assert "turn this into a reel" in m[0].matched_phrases or m[0].matched_terms
    snippet = SkillMatcher(lambda q, k: match_skills(q, k, pack=pack)).snippet(
        "post this on instagram"
    )
    assert snippet.startswith("Relevant skills")
    assert "- social-media-manager:" in snippet


def test_unrelated_and_empty(pack: SkillPack) -> None:
    assert pack.match("") == []
    assert pack.match("zxqv blorf") == []
    assert pack.match("edit video", top_k=0) == []
    assert SkillRanker([]).rank("video") == []


def test_tokenize() -> None:
    assert tokenize("Cutting my Videos!") == ["cut", "video"]
    assert tokenize("I don't know") == ["not", "know"]
    assert tokenize("post on insta") == ["post", "instagram"]
    assert tokenize("parties trimmed") == ["party", "trim"]


def test_phrase_bonus_breaks_ties() -> None:
    docs = [
        SkillDoc("alpha", "guide for screens", ("guide me",)),
        SkillDoc("beta", "guide for screens", ()),
    ]
    r = SkillRanker(docs).rank("please guide me", top_k=2, min_score=0)
    assert [m.name for m in r] == ["alpha", "beta"]
    assert r[0].matched_phrases == ("guide me",)


def _synthetic(n: int) -> list[SkillDoc]:
    words = (
        "video audio social image file email model chart web travel shop "
        "code teach screen word excel slide meeting music caption"
    ).split()
    return [
        SkillDoc(
            f"skill-{i}",
            " ".join(words[(i + j) % len(words)] for j in range(40)),
            tuple(
                f"{words[i % len(words)]} {words[(i + k) % len(words)]}"
                for k in range(12)
            ),
        )
        for i in range(n)
    ]


def test_benchmark_100_skills_under_5ms() -> None:
    ranker = SkillRanker(_synthetic(100))
    queries = [
        "cut my video into reels and add music",
        "I don't know how, guide me",
        "post this caption on social",
        "make a chart from excel",
    ] * 25
    ranker.rank(queries[0])  # warm
    worst = 0.0
    for q in queries:
        t = time.perf_counter()
        ranker.rank(q, top_k=3)
        worst = max(worst, time.perf_counter() - t)
    assert worst * 1000 < 5.0, f"worst {worst * 1000:.2f} ms"


@given(st.text(max_size=120))
def test_rank_never_crashes(query: str) -> None:
    ranker = SkillRanker(_synthetic(10))
    out = ranker.rank(query, top_k=3)
    assert len(out) <= 3
    assert all(a.score >= b.score for a, b in zip(out, out[1:]))
