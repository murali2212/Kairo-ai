"""Windows Search (``SystemIndex``) SQL builder with proper escaping (pure).

The query runs through the ``Search.CollatorDSO`` OLE DB provider. User text
only ever appears inside single-quoted string literals, so escaping is:

* string literals: ``'`` -> ``''``;
* ``LIKE`` patterns: additionally ``[`` -> ``[[]``, ``%`` -> ``[%]``,
  ``_`` -> ``[_]`` so user text is matched literally;
* ``CONTAINS`` phrases: double quotes are removed (they delimit the phrase)
  and the phrase is wrapped in ``"..."``.
"""

from __future__ import annotations

import re

CONNECTION_STRING = (
    "Provider=Search.CollatorDSO;Extended Properties='Application=Windows';"
)
MAX_LIMIT = 500


def sql_literal(text: str) -> str:
    """A single-quoted SQL string literal."""
    return "'" + text.replace("'", "''") + "'"


def like_escape(text: str) -> str:
    return text.replace("[", "[[]").replace("%", "[%]").replace("_", "[_]")


def contains_phrase(text: str) -> str:
    phrase = " ".join(text.replace('"', " ").split())
    return f'"{phrase}"'


def scope_url(folder: str) -> str:
    """``file:`` scope URL for a folder (forward slashes, no trailing slash)."""
    path = folder.replace("\\", "/").rstrip("/")
    if re.fullmatch(r"[A-Za-z]:", path):
        path += "/"
    return "file:" + path


def build_search_sql(
    query: str, folder: str, *, content: bool = False, limit: int = 25
) -> str:
    """SQL for a name search (every word must appear in the file name) or a
    full-text content search, scoped to ``folder``. Raises ``ValueError`` for
    an empty query."""
    words = query.split()
    if not words:
        raise ValueError("empty search query")
    top = max(1, min(int(limit), MAX_LIMIT))
    if content:
        cond = f"CONTAINS(*, {sql_literal(contains_phrase(query))})"
    else:
        cond = " AND ".join(
            f"System.FileName LIKE {sql_literal('%' + like_escape(w) + '%')}"
            for w in words
        )
    return (
        f"SELECT TOP {top} System.ItemPathDisplay FROM SystemIndex "
        f"WHERE SCOPE={sql_literal(scope_url(folder))} AND {cond} "
        "ORDER BY System.Search.Rank DESC"
    )


__all__ = [
    "CONNECTION_STRING",
    "build_search_sql",
    "contains_phrase",
    "like_escape",
    "scope_url",
    "sql_literal",
]
