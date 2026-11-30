"""Incremental Server-Sent Events parser (WHATWG HTML "event stream" format).

Fed one line at a time (``httpx.Response.aiter_lines`` already splits on
``\\n``, ``\\r\\n`` and ``\\r``). Handles ``event:``/``data:``/``id:`` fields,
multi-line ``data``, comments (``:``), a single optional space after the
colon, and dispatch on blank lines or end of stream.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import AsyncIterable, AsyncIterator, Iterable, Iterator

_LINE_BREAK = re.compile(r"\r\n|\r|\n")


@dataclass(frozen=True, slots=True)
class SSEEvent:
    event: str  # "" when the stream did not name the event ("message")
    data: str
    id: str = ""


class SSEDecoder:
    """Stateful line-by-line decoder."""

    def __init__(self) -> None:
        self._event = ""
        self._data: list[str] = []
        self._id = ""
        self._has_data = False

    def feed(self, line: str) -> SSEEvent | None:
        """Consume one line (without its terminator). Returns an event when a
        blank line completes one."""
        line = line.rstrip("\r\n")
        if not line:
            return self._dispatch()
        if line.startswith(":"):
            return None
        name, sep, value = line.partition(":")
        if sep and value.startswith(" "):
            value = value[1:]
        if name == "event":
            self._event = value
        elif name == "data":
            self._data.append(value)
            self._has_data = True
        elif name == "id":
            if "\x00" not in value:
                self._id = value
        # "retry" and unknown fields are ignored.
        return None

    def flush(self) -> SSEEvent | None:
        """Dispatch a trailing event that was not followed by a blank line."""
        return self._dispatch()

    def _dispatch(self) -> SSEEvent | None:
        if not self._has_data:
            self._event = ""
            return None
        ev = SSEEvent(self._event, "\n".join(self._data), self._id)
        self._event = ""
        self._data = []
        self._has_data = False
        return ev


def iter_sse(lines: Iterable[str]) -> Iterator[SSEEvent]:
    """Decode a complete iterable of lines (used by tests and fixtures)."""
    dec = SSEDecoder()
    for line in lines:
        for part in _LINE_BREAK.split(line):
            ev = dec.feed(part)
            if ev is not None:
                yield ev
    tail = dec.flush()
    if tail is not None:
        yield tail


async def aiter_sse(lines: AsyncIterable[str]) -> AsyncIterator[SSEEvent]:
    """Decode an async stream of lines into events."""
    dec = SSEDecoder()
    async for line in lines:
        ev = dec.feed(line)
        if ev is not None:
            yield ev
    tail = dec.flush()
    if tail is not None:
        yield tail


__all__ = ["SSEDecoder", "SSEEvent", "aiter_sse", "iter_sse"]
