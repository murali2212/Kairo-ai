"""Per-call usage accounting stored in a local SQLite file.

One row per attempt (successful or not): role, ``provider:model``, tokens,
cost, time to first output and total time. The dashboard and ``kairo bench``
read it through :meth:`UsageLedger.summary` / :meth:`UsageLedger.recent`.
Writes run in a worker thread so the event loop never blocks on disk.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
import weakref
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    role TEXT NOT NULL,
    model TEXT NOT NULL,
    provider TEXT NOT NULL,
    ok INTEGER NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    estimated INTEGER NOT NULL,
    cost_usd REAL,
    ttft_ms REAL,
    total_ms REAL NOT NULL,
    attempt INTEGER NOT NULL,
    finish_reason TEXT NOT NULL,
    error TEXT NOT NULL
)
"""


@dataclass(slots=True)
class UsageRecord:
    role: str
    model: str  # provider:model
    provider: str
    ok: bool
    input_tokens: int = 0
    output_tokens: int = 0
    estimated: bool = False  # token counts estimated (provider did not report)
    cost_usd: float | None = None
    ttft_ms: float | None = None
    total_ms: float = 0.0
    attempt: int = 0  # 0 = first model in the chain
    finish_reason: str = ""
    error: str = ""
    ts: float = 0.0


class UsageLedger:
    """SQLite-backed ledger; ``path=":memory:"`` keeps it in memory (tests)."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._finalizer = weakref.finalize(self, self._conn.close)
        with self._lock:
            self._conn.execute(_SCHEMA)
            self._conn.commit()

    def add(self, rec: UsageRecord) -> None:
        row = asdict(rec)
        row["ts"] = rec.ts or time.time()
        row["ok"] = int(rec.ok)
        row["estimated"] = int(rec.estimated)
        cols = ", ".join(row)
        marks = ", ".join(f":{k}" for k in row)
        with self._lock:
            self._conn.execute(
                f"INSERT INTO model_calls ({cols}) VALUES ({marks})", row
            )
            self._conn.commit()

    async def aadd(self, rec: UsageRecord) -> None:
        await asyncio.to_thread(self.add, rec)

    def recent(self, limit: int = 50) -> list[UsageRecord]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT role, model, provider, ok, input_tokens, output_tokens, "
                "estimated, cost_usd, ttft_ms, total_ms, attempt, finish_reason, "
                "error, ts FROM model_calls ORDER BY id DESC LIMIT ?",
                (limit,),
            )
            rows = cur.fetchall()
        return [
            UsageRecord(
                r[0],
                r[1],
                r[2],
                bool(r[3]),
                r[4],
                r[5],
                bool(r[6]),
                r[7],
                r[8],
                r[9],
                r[10],
                r[11],
                r[12],
                r[13],
            )
            for r in rows
        ]

    def summary(self, since: float | None = None) -> dict[str, dict[str, Any]]:
        """Totals per ``provider:model``: calls, failures, tokens, cost, mean TTFT."""
        query = (
            "SELECT model, COUNT(*), SUM(1 - ok), SUM(input_tokens), "
            "SUM(output_tokens), SUM(cost_usd), AVG(ttft_ms), AVG(total_ms) "
            "FROM model_calls WHERE ts >= ? GROUP BY model ORDER BY model"
        )
        with self._lock:
            rows = self._conn.execute(query, (since or 0.0,)).fetchall()
        return {
            r[0]: {
                "calls": r[1],
                "failures": r[2],
                "input_tokens": r[3],
                "output_tokens": r[4],
                "cost_usd": r[5],
                "avg_ttft_ms": r[6],
                "avg_total_ms": r[7],
            }
            for r in rows
        }

    def close(self) -> None:
        with self._lock:
            self._finalizer()


__all__ = ["UsageLedger", "UsageRecord"]
