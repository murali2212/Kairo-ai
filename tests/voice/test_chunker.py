from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from kairo.voice.chunker import PhraseChunker, chunk_text
from kairo.voice.dictation import clean_dictation
from kairo.voice.speech_text import CODE_PLACEHOLDER, clean_for_speech, count_words


def stream(text: str, cuts: list[int]) -> list[str]:
    c = PhraseChunker()
    out: list[str] = []
    prev = 0
    for cut in sorted(set(cuts)) + [len(text)]:
        out += c.push(text[prev:cut])
        prev = cut
    return out + c.flush()


def test_first_chunk_at_first_break_with_four_words() -> None:
    chunks = chunk_text(
        "Sure, I can help with that, and here is more. Next sentence here."
    )
    assert chunks == [
        "Sure, I can help with that,",
        "and here is more.",
        "Next sentence here.",
    ]


def test_short_sentence_waits_for_four_words() -> None:
    assert chunk_text("Hi! Here we go now. Bye.") == ["Hi! Here we go now.", "Bye."]


def test_after_first_only_sentence_boundaries() -> None:
    chunks = chunk_text("One two three four. A, b, c, d, e, f. End")
    assert chunks == ["One two three four.", "A, b, c, d, e, f.", "End"]


def test_abbreviations_decimals_versions_urls() -> None:
    text = (
        "Dr. Smith and Mrs. Jones met in the U.S. office today. "
        "Python 3.5 and v2.1 shipped, e.g. last week. "
        "See https://docs.python.org/3/library/asyncio.html for more. Done."
    )
    assert chunk_text(text) == [
        "Dr. Smith and Mrs. Jones met in the U.S. office today.",
        "Python 3.5 and v2.1 shipped, e.g. last week.",
        "See docs.python.org for more.",
        "Done.",
    ]


def test_ambiguous_abbreviation_ends_sentence_before_capital() -> None:
    assert chunk_text("We meet at 5 p.m. Then we eat dinner together.") == [
        "We meet at 5 p.m.",
        "Then we eat dinner together.",
    ]
    assert chunk_text("Made in the U.S. by hand, it is great.") == [
        "Made in the U.S. by hand,",
        "it is great.",
    ]


def test_numbered_and_bulleted_lists() -> None:
    text = "Here are the steps to follow:\n1. Open Chrome\n2. Click **Save**\n"
    text += "- Then rest\n"
    assert chunk_text(text) == [
        "Here are the steps to follow:",
        "Open Chrome",
        "Click Save",
        "Then rest",
    ]


def test_code_block_is_summarised_once() -> None:
    text = (
        "Here is the fix you need.\n```python\nprint('a. b. c.')\n```\n"
        "And another:\n```\nx = 1\n```\nThat is all."
    )
    assert chunk_text(text) == [
        "Here is the fix you need.",
        CODE_PLACEHOLDER,
        "And another:",
        "That is all.",
    ]


def test_unterminated_code_block_on_flush() -> None:
    assert chunk_text("Try this one now:\n```bash\nrm -rf build") == [
        "Try this one now:",
        CODE_PLACEHOLDER,
    ]


def test_markdown_cleaning() -> None:
    assert clean_for_speech(
        "## Title\n> quote with [a link](http://x.y/z) and `npm i`"
    ) == ("Title quote with a link and npm i")
    assert (
        clean_for_speech("**bold** and _it_ ~~gone~~ | a | b |")
        == "bold and it gone, a, b,"
    )
    assert clean_for_speech("snake_case stays") == "snake_case stays"
    assert count_words("— , !") == 0


def test_max_words_forces_a_break() -> None:
    words = " ".join(f"w{i}" for i in range(100))
    chunks = chunk_text(words, max_words=40)
    assert [count_words(c) for c in chunks] == [40, 40, 20]


def test_empty_and_whitespace() -> None:
    assert chunk_text("") == []
    assert chunk_text("   \n\n ") == []


_WORDS = st.sampled_from(
    [
        "hello",
        "world",
        "Dr.",
        "e.g.",
        "U.S.",
        "3.5",
        "v2.1",
        "p.m.",
        "and",
        "the",
        "Kairo",
        "https://a.io/x.html",
        "1,000",
        "10:30",
        "**bold**",
        "`code`",
        "J.",
        "etc.",
        "ok",
        "...",
    ]
)
_SEPS = st.sampled_from(
    [" ", " ", " ", ". ", ", ", "! ", "? ", "\n", "\n1. ", "\n- ", "; "]
)


@st.composite
def texts(draw: st.DrawFn) -> str:
    parts = draw(st.lists(st.tuples(_WORDS, _SEPS), min_size=1, max_size=40))
    text = "".join(w + s for w, s in parts)
    if draw(st.booleans()):
        text += "```py\nx = 1. y\n```\nafter it."
    return text


@settings(max_examples=300, deadline=None)
@given(texts(), st.lists(st.integers(min_value=0, max_value=400), max_size=30))
def test_chunks_do_not_depend_on_tokenisation(text: str, cuts: list[int]) -> None:
    assert stream(text, [c for c in cuts if c <= len(text)]) == chunk_text(text)


@settings(max_examples=300, deadline=None)
@given(texts())
def test_no_words_lost_or_reordered(text: str) -> None:
    prose = text.split("```")[0]
    chunks = chunk_text(prose)

    def words(t: str) -> list[str]:
        return [w.strip(".,;:!?…") for w in t.split() if any(ch.isalnum() for ch in w)]

    assert words(" ".join(chunks)) == words(clean_for_speech(prose))
    assert all(c.strip() for c in chunks)


@settings(max_examples=200, deadline=None)
@given(texts())
def test_first_chunk_has_four_words_unless_text_is_short(text: str) -> None:
    prose = text.split("```")[0]
    chunks = chunk_text(prose)
    if len(chunks) > 1:
        assert count_words(chunks[0]) >= 4


@settings(max_examples=200, deadline=None)
@given(texts())
def test_never_splits_inside_decimals_or_abbreviations(text: str) -> None:
    prose = text.split("```")[0].replace("\n", " ")  # newlines are hard breaks
    for chunk in chunk_text(prose)[:-1]:
        assert not chunk.endswith(("Dr.", "e.g.", "J."))
        assert not chunk.endswith(("3.", "v2."))


def test_dictation_cleanup() -> None:
    assert clean_dictation("um so I I think we should, uh, ship it") == (
        "So I think we should ship it."
    )
    assert clean_dictation("hello new line you know world") == "Hello.\nWorld."
    assert clean_dictation("  ") == ""
    assert clean_dictation("Is it done?") == "Is it done?"
