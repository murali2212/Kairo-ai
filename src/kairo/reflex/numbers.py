"""Spoken numbers, durations and clock times.

Speech-to-text output spells numbers inconsistently ("thirty", "30", "two point
five", "1,000", "2 lakh"). These helpers turn them into digits so the grammar
only has to match digits.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

_UNITS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fourty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_SCALES = {
    "hundred": 100,
    "thousand": 1_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "million": 1_000_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
    "billion": 1_000_000_000,
}
_NUMBER_WORDS = set(_UNITS) | set(_TENS) | set(_SCALES)
_DIGITS_RE = re.compile(r"^\d+(?:\.\d+)?$")


def _fmt(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.10g}"


def _is_num_word(tok: str) -> bool:
    return tok in _NUMBER_WORDS


def words_to_numbers(text: str) -> str:
    """Replace runs of number words with digits.

    >>> words_to_numbers("set volume to thirty five")
    'set volume to 35'
    >>> words_to_numbers("two point five hours")
    '2.5 hours'
    """
    raw = text.split()
    toks: list[str] = []
    for tok in raw:
        parts = [p for p in tok.split("-") if p]
        if "-" in tok and parts and all(p in _NUMBER_WORDS for p in parts):
            toks.extend(parts)
        else:
            toks.append(tok)
    out: list[str] = []
    i = 0
    n = len(toks)
    while i < n:
        tok = toks[i]
        starts = _is_num_word(tok) or (
            tok in ("a", "an") and i + 1 < n and toks[i + 1] in _SCALES
        )
        digit_scale = bool(
            _DIGITS_RE.match(tok) and i + 1 < n and toks[i + 1] in _SCALES
        )
        if not (starts or digit_scale):
            out.append(tok)
            i += 1
            continue
        value, i = _consume(toks, i)
        out.append(_fmt(value))
    return " ".join(out)


def _consume(toks: list[str], i: int) -> tuple[float, int]:
    """Parse one number starting at ``toks[i]``; returns (value, next index)."""
    total = 0.0
    current = 0.0
    last = ""  # "unit" | "tens" | "scale" | "digit"
    n = len(toks)
    if toks[i] in ("a", "an"):
        current = 1
        last = "unit"
        i += 1
    elif _DIGITS_RE.match(toks[i]):
        current = float(toks[i])
        last = "digit"
        i += 1
    while i < n:
        tok = toks[i]
        if tok in _UNITS:
            if last in ("unit", "digit") or (last == "tens" and current % 10):
                break
            current += _UNITS[tok]
            last = "unit"
        elif tok in _TENS:
            if last in ("unit", "tens", "digit") and current:
                break
            current += _TENS[tok]
            last = "tens"
        elif tok in _SCALES:
            scale = _SCALES[tok]
            if not current:
                current = 1
            if scale == 100:
                current *= 100
            else:
                total += current * scale
                current = 0
            last = "scale"
        elif (
            tok == "and"
            and last == "scale"
            and i + 1 < n
            and (toks[i + 1] in _UNITS or toks[i + 1] in _TENS)
        ):
            pass
        elif (
            tok == "point"
            and last in ("unit", "tens", "digit")
            and i + 1 < n
            and toks[i + 1] in _UNITS
            and _UNITS[toks[i + 1]] < 10
        ):
            digits = ""
            j = i + 1
            while j < n and toks[j] in _UNITS and _UNITS[toks[j]] < 10:
                digits += str(_UNITS[toks[j]])
                j += 1
            current += float("0." + digits)
            i = j
            break
        else:
            break
        i += 1
    return total + current, i


def parse_number(text: str) -> float | None:
    """Parse a whole string as one number (digits or words), else None."""
    text = text.strip().replace(",", "")
    if not text:
        return None
    if _DIGITS_RE.match(text):
        return float(text)
    converted = words_to_numbers(text)
    if _DIGITS_RE.match(converted):
        return float(converted)
    return None


# ---------------------------------------------------------------------------
# Durations: "5 minutes", "1 hour and 30 minutes", "half an hour"
# ---------------------------------------------------------------------------

_DUR_UNITS = {
    "second": 1,
    "seconds": 1,
    "sec": 1,
    "secs": 1,
    "minute": 60,
    "minutes": 60,
    "min": 60,
    "mins": 60,
    "hour": 3600,
    "hours": 3600,
    "hr": 3600,
    "hrs": 3600,
}
_DUR_UNIT_RE = "|".join(sorted(_DUR_UNITS, key=len, reverse=True))
_DUR_PART = re.compile(
    rf"(?:(\d+(?:\.\d+)?)|an?)\s+(?:and\s+(?:a\s+)?half\s+)?({_DUR_UNIT_RE})"
    rf"(?:\s+and\s+a\s+half)?"
)
_DUR_FULL = re.compile(
    rf"^(?:(?:\d+(?:\.\d+)?|an?)\s+(?:and\s+(?:a\s+)?half\s+)?(?:{_DUR_UNIT_RE})"
    rf"(?:\s+and\s+a\s+half)?(?:\s+(?:and\s+)?)?)+$"
)
MAX_TIMER_SECONDS = 24 * 3600


def parse_duration(text: str) -> int | None:
    """Duration phrase (digits already converted) -> seconds, else None."""
    text = text.strip()
    special = {
        "half an hour": 1800,
        "half hour": 1800,
        "a half hour": 1800,
        "quarter of an hour": 900,
        "a quarter of an hour": 900,
        "quarter hour": 900,
        "a couple of minutes": 120,
        "a couple minutes": 120,
    }
    if text in special:
        return special[text]
    if not _DUR_FULL.match(text):
        return None
    total = 0.0
    for m in _DUR_PART.finditer(text):
        qty = float(m.group(1)) if m.group(1) else 1.0
        if "half" in m.group(0):
            qty += 0.5
        total += qty * _DUR_UNITS[m.group(2)]
    seconds = int(round(total))
    if seconds <= 0 or seconds > MAX_TIMER_SECONDS:
        return None
    return seconds


def describe_duration(seconds: int) -> str:
    """5400 -> '1 hour 30 minutes'."""
    parts = []
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    for qty, unit in ((hours, "hour"), (minutes, "minute"), (secs, "second")):
        if qty:
            parts.append(f"{qty} {unit}{'s' if qty != 1 else ''}")
    return " ".join(parts) or "0 seconds"


# ---------------------------------------------------------------------------
# Clock times: "7 am", "7 30 pm", "7:30", "noon"
# ---------------------------------------------------------------------------

_CLOCK = re.compile(
    r"^(\d{1,2})(?:(?::|\.|\s)(\d{2}))?\s*(?:o'?clock\s*)?(am|pm|a m|p m|in the morning"
    r"|in the evening|at night|in the afternoon|tonight)?$"
)


def parse_clock(text: str, now: datetime) -> tuple[datetime, str] | None:
    """Next occurrence of a spoken clock time after ``now`` -> (when, label)."""
    text = text.strip()
    if text in ("noon", "12 noon", "midday"):
        hour, minute, mer = 12, 0, "pm"
    elif text == "midnight":
        hour, minute, mer = 0, 0, "am"
    else:
        m = _CLOCK.match(text)
        if not m:
            return None
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        mer_raw = (m.group(3) or "").replace(" ", "")
        if mer_raw in ("am", "inthemorning"):
            mer = "am"
        elif mer_raw:
            mer = "pm"
        else:
            mer = ""
        if minute > 59 or hour > 23 or (mer and not 1 <= hour <= 12):
            return None
    candidates: list[datetime] = []
    if mer:
        h24 = hour % 12 + (12 if mer == "pm" else 0)
        candidates.append(now.replace(hour=h24, minute=minute, second=0, microsecond=0))
    elif hour > 12 or hour == 0:
        candidates.append(
            now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        )
    else:
        for h24 in (hour % 12, hour % 12 + 12):
            candidates.append(
                now.replace(hour=h24, minute=minute, second=0, microsecond=0)
            )
    best = None
    for cand in candidates:
        if cand <= now:
            cand += timedelta(days=1)
        if best is None or cand < best:
            best = cand
    assert best is not None
    label = best.strftime("%I:%M %p").lstrip("0")
    return best, label


__all__ = [
    "MAX_TIMER_SECONDS",
    "describe_duration",
    "parse_clock",
    "parse_duration",
    "parse_number",
    "words_to_numbers",
]
