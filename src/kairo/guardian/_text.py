"""Text folding shared by the Guardian analysers.

PowerShell accepts typographic dashes and quotes as if they were ASCII, and
attackers use full-width letters and invisible characters to slip past
naive pattern matching. Everything the analysers look at is folded first.
"""

from __future__ import annotations

import unicodedata

# PowerShell treats these exactly like '-', "'" and '"' (see the PowerShell
# language spec, "dash", "single-quote-character", "double-quote-character").
_LOOKALIKES = {
    "–": "-",  # en dash
    "—": "-",  # em dash
    "―": "-",  # horizontal bar
    "−": "-",  # minus sign
    "‐": "-",  # hyphen
    "‑": "-",  # non-breaking hyphen
    "‘": "'",
    "’": "'",
    "‚": "'",
    "‛": "'",
    "“": '"',
    "”": '"',
    "„": '"',
    " ": " ",  # no-break space
    "　": " ",
}
_TABLE = str.maketrans(_LOOKALIKES)


def fold(text: str) -> str:
    """Return *text* NFKC-normalised, with look-alike dashes/quotes mapped to
    ASCII and invisible format characters (zero-width, bidi, tag) removed.

    Case is preserved; callers casefold when they compare.
    """
    if text.isascii():
        return text
    text = unicodedata.normalize("NFKC", text).translate(_TABLE)
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def clip(text: str, limit: int = 80) -> str:
    """Single-line, printable preview of *text* at most *limit* characters."""
    flat = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    return flat if len(flat) <= limit else flat[: limit - 3].rstrip() + "..."
