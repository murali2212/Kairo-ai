"""Undo journal: a persisted, size-capped stack of (action, undo token).

The executor reverses the newest entry by calling the owning provider with
``Action(tool=token.tool, args={UNDO_ARG: token.data})`` (see
``kairo.assistant.contracts.UNDO_ARG``); when that succeeds, Guardian pops
the matching entry. The file is rewritten atomically (temp + replace).
Entries whose undo data is not JSON-serialisable are kept in memory only.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from kairo.assistant.contracts import Action, ActionResult, Origin, UndoToken

logger = logging.getLogger(__name__)

DEFAULT_MAX_ENTRIES = 100
_VERSION = 1


@dataclass(slots=True)
class JournalEntry:
    action: Action
    result: ActionResult
    ts: float
    persistent: bool = True


def _action_to_json(action: Action) -> dict[str, Any]:
    return {
        "tool": action.tool,
        "args": action.args,
        "origin": action.origin.value,
        "tainted": action.tainted,
        "speaker_verified": action.speaker_verified,
        "request_id": action.request_id,
        "action_id": action.action_id,
    }


def _entry_to_json(entry: JournalEntry) -> dict[str, Any]:
    undo = entry.result.undo
    assert undo is not None
    return {
        "ts": entry.ts,
        "action": _action_to_json(entry.action),
        "result": {
            "ok": entry.result.ok,
            "message": entry.result.message,
            "verified": entry.result.verified,
        },
        "undo": {"tool": undo.tool, "data": undo.data, "description": undo.description},
    }


def _entry_from_json(raw: dict[str, Any]) -> JournalEntry:
    a, r, u = raw["action"], raw.get("result", {}), raw["undo"]
    action = Action(
        tool=str(a["tool"]),
        args=dict(a.get("args") or {}),
        origin=Origin(a.get("origin", Origin.TEXT.value)),
        tainted=bool(a.get("tainted", False)),
        speaker_verified=bool(a.get("speaker_verified", False)),
        request_id=str(a.get("request_id", "")),
        action_id=str(a.get("action_id", "")),
    )
    token = UndoToken(
        str(u["tool"]), dict(u.get("data") or {}), str(u.get("description", ""))
    )
    result = ActionResult(
        ok=bool(r.get("ok", True)),
        message=str(r.get("message", "")),
        undo=token,
        verified=r.get("verified"),
    )
    return JournalEntry(action, result, float(raw.get("ts", 0.0)))


class UndoJournal:
    """Thread-safe undo stack. ``path=None`` keeps it in memory."""

    def __init__(
        self,
        path: str | Path | None,
        *,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        clock: Any = time.time,
    ) -> None:
        self.path = Path(path) if path is not None else None
        self.max_entries = max(1, int(max_entries))
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: list[JournalEntry] = []
        if self.path is not None:
            self._load()

    def _load(self) -> None:
        assert self.path is not None
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            entries = [_entry_from_json(e) for e in data.get("entries", [])]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            bad = self.path.with_name(self.path.name + ".corrupt")
            logger.warning(
                "Undo journal %s is unreadable (%s); starting empty", self.path, exc
            )
            try:
                os.replace(self.path, bad)
            except OSError:
                pass
            return
        self._entries = entries[-self.max_entries :]

    def _save(self) -> None:
        if self.path is None:
            return
        payload = {
            "version": _VERSION,
            "entries": [_entry_to_json(e) for e in self._entries if e.persistent],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def push(self, action: Action, result: ActionResult) -> None:
        """Record a successful, undoable action."""
        if result.undo is None:
            raise ValueError("result has no undo token")
        entry = JournalEntry(action, result, float(self._clock()))
        try:
            json.dumps(_entry_to_json(entry))
        except (TypeError, ValueError):
            entry.persistent = False
            logger.warning(
                "Undo data for %s is not serialisable; kept in memory", action.tool
            )
        with self._lock:
            self._entries.append(entry)
            del self._entries[: -self.max_entries]
            self._save()

    def last_undoable(self) -> Optional[tuple[Action, ActionResult]]:
        with self._lock:
            if not self._entries:
                return None
            e = self._entries[-1]
            return e.action, e.result

    def pop(self) -> Optional[tuple[Action, ActionResult]]:
        """Remove and return the newest entry."""
        with self._lock:
            if not self._entries:
                return None
            e = self._entries.pop()
            self._save()
            return e.action, e.result

    def pop_matching(self, tool: str, data: Any) -> bool:
        """Remove the newest entry whose undo token is (tool, data)."""
        with self._lock:
            for i in range(len(self._entries) - 1, -1, -1):
                undo = self._entries[i].result.undo
                if undo is not None and undo.tool == tool and undo.data == data:
                    del self._entries[i]
                    self._save()
                    return True
            return False

    def mark_undone(self, action_id: str) -> bool:
        """Drop the entry for *action_id* (it has been reversed)."""
        with self._lock:
            for i in range(len(self._entries) - 1, -1, -1):
                if self._entries[i].action.action_id == action_id:
                    del self._entries[i]
                    self._save()
                    return True
            return False

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


__all__ = ["DEFAULT_MAX_ENTRIES", "JournalEntry", "UndoJournal"]
