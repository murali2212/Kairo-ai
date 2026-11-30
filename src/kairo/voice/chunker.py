"""Phrase chunker: LLM token stream -> speakable phrases for streaming TTS.

* The first phrase goes out at the first natural break (``, ; : —`` or a
  sentence end or newline) once it has at least ``min_first_words`` words, so
  speech starts early.
* After that, phrases end at sentence boundaries and newlines (list items).
* ``.`` is not a boundary in abbreviations (Dr., e.g., U.S.), decimals and
  versions (3.5, v2.1), URLs, ellipses or numbered-list markers.
* Fenced code blocks are not read out; the first one becomes
  "I've put the code on screen.".

Decisions only use text that has arrived, never guesses about what comes
next, so the output does not depend on how the stream was tokenised.
"""

from __future__ import annotations

from typing import Iterable

from kairo.voice.speech_text import CODE_PLACEHOLDER, clean_for_speech, count_words

ABBREVIATIONS = frozenset(
    "mr mrs ms dr prof sr jr st mt vs e.g i.e cf approx dept est fig no nos vol "
    "ft lb oz min max sec jan feb mar apr jun jul aug sep sept oct nov dec "
    "mon tue wed thu fri sat sun".split()
)
# Can end a sentence; a boundary only if the next word is capitalised.
AMBIGUOUS = frozenset("a.m p.m u.s u.k u.n inc ltd co corp etc".split())
_SOFT = ",;:—"
_SENTENCE = ".!?…"
_UNKNOWN = object()


class PhraseChunker:
    def __init__(self, *, min_first_words: int = 4, max_words: int = 40) -> None:
        self.min_first_words = min_first_words
        self.max_words = max_words
        self._buf = ""
        self._in_code = False
        self._code_said = False
        self._first_done = False
        self._line_start = True

    def push(self, token: str) -> list[str]:
        self._buf += token
        return self._drain(final=False)

    def flush(self) -> list[str]:
        out = self._drain(final=True)
        self._buf = ""
        return out

    def feed_all(self, tokens: Iterable[str]) -> list[str]:
        out: list[str] = []
        for tok in tokens:
            out += self.push(tok)
        return out + self.flush()

    # ------------------------------------------------------------------
    def _drain(self, *, final: bool) -> list[str]:
        out: list[str] = []
        while True:
            if self._in_code:
                i = self._buf.find("```")
                if i < 0:
                    if final:
                        self._buf = ""
                        self._leave_code(out)
                    else:
                        self._buf = self._buf[-2:]  # may be the start of a fence
                    return out
                self._buf = self._buf[i + 3 :]
                self._leave_code(out)
                continue
            fence = self._buf.find("```")
            if fence >= 0:
                self._scan(self._buf[:fence], hard_end=True, out=out, consumed_all=True)
                self._buf = self._buf[fence + 3 :]
                self._in_code = True
                continue
            limit = len(self._buf)
            if not final:  # trailing backticks might be half a fence
                limit -= len(self._buf) - len(self._buf.rstrip("`"))
            prose = self._buf[:limit]
            used = self._scan(prose, hard_end=final, out=out, consumed_all=final)
            self._buf = self._buf[used:]
            return out

    def _leave_code(self, out: list[str]) -> None:
        self._in_code = False
        self._line_start = False
        if not self._code_said:
            self._code_said = True
            out.append(CODE_PLACEHOLDER)

    def _emit(self, raw: str, out: list[str]) -> None:
        text = clean_for_speech(raw)
        if text and count_words(text) > 0:
            out.append(text)
            self._first_done = True
        elif text and out:  # stray punctuation: attach to the previous phrase
            out[-1] = clean_for_speech(out[-1] + text)

    def _scan(
        self, p: str, *, hard_end: bool, out: list[str], consumed_all: bool
    ) -> int:
        """Emit phrases from ``p``; return how many chars were consumed."""
        start = 0
        k = 0
        n = len(p)
        while k < n:
            c = p[k]
            end: int | None = None
            if c == "\n":
                end = k + 1
                hard = True
            elif c in _SENTENCE or c in _SOFT:
                nxt = p[k + 1] if k + 1 < n else (None if hard_end else _UNKNOWN)
                if nxt is _UNKNOWN:
                    break
                if nxt is None or nxt.isspace():
                    verdict = self._is_boundary(p, k, self._line_start, hard_end)
                    if verdict is _UNKNOWN:
                        break
                    if verdict:
                        end, hard = k + 1, c in _SENTENCE
            elif c.isspace() and count_words(p[start:k]) >= self.max_words:
                end, hard = k + 1, True
            if end is not None:
                candidate = p[start:end]
                words = count_words(clean_for_speech(candidate))
                ready = hard if self._first_done else words >= self.min_first_words
                if ready or (
                    not self._first_done and hard and words >= self.min_first_words
                ):
                    self._emit(candidate, out)
                    start = end
            k += 1
        if consumed_all and k >= n:
            if p[start:].strip():
                self._emit(p[start:], out)
            start = n
        consumed = p[:start]
        if consumed:
            self._line_start = consumed.endswith("\n") or (
                self._line_start and not consumed.strip()
            )
        return start

    def _is_boundary(self, p: str, k: int, line_start: bool, hard_end: bool) -> object:
        c = p[k]
        if c in _SOFT:
            return True
        if c in "!?…":
            return True
        # c == "."
        if k > 0 and p[k - 1] == ".":
            return True  # end of an ellipsis
        j = k
        while j > 0 and (p[j - 1].isalnum() or p[j - 1] == "."):
            j -= 1
        token = p[j:k]
        low = token.lower()
        if not token:
            return True
        nl = p.rfind("\n", 0, j)
        at_line_start = not p[nl + 1 : j].strip() and (nl >= 0 or line_start)
        if token.isdigit() and at_line_start:
            return False  # "1. item" list marker
        if low in ABBREVIATIONS:
            return False
        if len(token) == 1 and token.isalpha() and token.isupper():
            return False  # initial: "J. R. R. Tolkien"
        if low in AMBIGUOUS:
            m = k + 1
            while m < len(p) and p[m].isspace():
                m += 1
            if m >= len(p):
                return True if hard_end else _UNKNOWN
            return p[m].isupper()
        return True


def chunk_text(text: str, **kw: int) -> list[str]:
    """Chunk a complete text (convenience for tests and cached replies)."""
    return PhraseChunker(**kw).feed_all([text])


__all__ = ["ABBREVIATIONS", "AMBIGUOUS", "PhraseChunker", "chunk_text"]
