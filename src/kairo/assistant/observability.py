"""Structured logging with secret redaction, and per-turn trace spans.

* :class:`RedactingFilter` strips API keys/tokens from every log record
  (message, args and exception text) before any handler formats it.
* :class:`JsonFormatter` writes one JSON object per line.
* :class:`TurnTrace` records stage timings for one request (spec 6.13), and
  :class:`Tracer` keeps a ring buffer of recent traces plus p50/p95 per stage
  for the latency report and ``kairo assistant status``.
"""

from __future__ import annotations

import json
import logging
import re
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator, Mapping

from kairo.assistant.contracts import new_id, now_ms

# Patterns beyond kairo.security.credential_stripper: provider key formats and
# "key=..." style assignments.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-(?:ant-|proj-|or-)?[A-Za-z0-9_\-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"xox[abprs]-[0-9A-Za-z\-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    re.compile(
        r"(?<![\w/])(?:github_pat_|hf_|xai-|pplx-|r8_|fw_|csk-|nvapi-|tvly-"
        r"|[sr]k_(?:live|test)_)[A-Za-z0-9_\-]{12,}"
    ),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9_\-.=]{16,}"),
    re.compile(
        r"(?i)((?:api[_-]?key|token|secret|password|authorization)"
        r"[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]{6,}"
    ),
)
REDACTED = "[REDACTED]"
SECRET_ARG_NAMES = frozenset(
    {"key", "api_key", "apikey", "token", "secret", "password", "authorization"}
)


def redact(text: str) -> str:
    """Return ``text`` with anything that looks like a credential replaced."""
    for pat in _SECRET_PATTERNS:
        if pat.groups:
            text = pat.sub(lambda m: m.group(1) + REDACTED, text)
        else:
            text = pat.sub(REDACTED, text)
    return text


def redact_args(args: Mapping[str, Any]) -> dict[str, Any]:
    """Copy of tool arguments safe for events and logs (secret-named keys masked)."""
    out: dict[str, Any] = {}
    for k, v in args.items():
        if k.lower() in SECRET_ARG_NAMES:
            out[k] = REDACTED
        elif isinstance(v, str):
            out[k] = redact(v)
        else:
            out[k] = v
    return out


class RedactingFilter(logging.Filter):
    """Logging filter that redacts secrets in place. Attach to handlers."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # malformed format args: keep the raw message
            msg = str(record.msg)
        record.msg = redact(msg)
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line: ts, level, logger, msg and ``kairo_*`` extras."""

    def format(self, record: logging.LogRecord) -> str:
        obj: dict[str, Any] = {
            "ts": round(record.created, 3),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key.startswith("kairo_"):
                obj[key[6:]] = value
        if record.exc_text:
            obj["exc"] = record.exc_text
        elif record.exc_info:
            obj["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(obj, default=str)


def setup_logging(*, level: int = logging.INFO, json_lines: bool = False) -> None:
    """Install redaction on every root handler (adding a stderr handler if none)."""
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            JsonFormatter()
            if json_lines
            else logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        root.addHandler(handler)
    for handler in root.handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(RedactingFilter())
        if json_lines:
            handler.setFormatter(JsonFormatter())
    logging.getLogger("kairo.assistant").setLevel(level)


# ---------------------------------------------------------------------------
# Tracing
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class TurnTrace:
    """Stage timings (ms) for one request, keyed by stage name."""

    turn_id: str = field(default_factory=lambda: new_id("turn_"))
    text: str = ""
    route: str = ""
    started_ms: float = field(default_factory=now_ms)
    spans: dict[str, float] = field(default_factory=dict)
    marks: dict[str, float] = field(default_factory=dict)
    total_ms: float = 0.0
    ok: bool = True

    @contextmanager
    def span(self, stage: str) -> Iterator[None]:
        start = now_ms()
        try:
            yield
        finally:
            self.spans[stage] = self.spans.get(stage, 0.0) + (now_ms() - start)

    def mark(self, name: str) -> None:
        """Record the first time ``name`` happened, relative to the turn start."""
        self.marks.setdefault(name, now_ms() - self.started_ms)

    def finish(self, *, ok: bool = True) -> None:
        self.total_ms = now_ms() - self.started_ms
        self.ok = ok

    def as_dict(self) -> dict[str, Any]:
        return {
            "turn_id": self.turn_id,
            "route": self.route,
            "total_ms": round(self.total_ms, 3),
            "spans": {k: round(v, 3) for k, v in self.spans.items()},
            "marks": {k: round(v, 3) for k, v in self.marks.items()},
            "ok": self.ok,
        }


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(len(sorted_values) - 1, max(0, round(pct * (len(sorted_values) - 1))))
    return sorted_values[idx]


class Tracer:
    """Ring buffer of finished turn traces with per-stage percentiles."""

    def __init__(self, capacity: int = 500) -> None:
        self._traces: deque[TurnTrace] = deque(maxlen=capacity)
        self._log = logging.getLogger("kairo.assistant.trace")

    def begin(self, text: str = "", turn_id: str | None = None) -> TurnTrace:
        trace = TurnTrace(text=text)
        if turn_id:
            trace.turn_id = turn_id
        return trace

    def end(self, trace: TurnTrace, *, ok: bool = True) -> None:
        trace.finish(ok=ok)
        self._traces.append(trace)
        self._log.debug(
            "turn %s route=%s total=%.1fms",
            trace.turn_id,
            trace.route,
            trace.total_ms,
            extra={"kairo_trace": trace.as_dict()},
        )

    def recent(self, n: int = 20) -> list[dict[str, Any]]:
        return [t.as_dict() for t in list(self._traces)[-n:]]

    def latency_report(self) -> dict[str, dict[str, float]]:
        """``{stage: {"p50", "p95", "n"}}`` over spans, marks and total."""
        samples: dict[str, list[float]] = {}
        for t in self._traces:
            samples.setdefault("total", []).append(t.total_ms)
            for k, v in t.spans.items():
                samples.setdefault(k, []).append(v)
            for k, v in t.marks.items():
                samples.setdefault(k, []).append(v)
        report: dict[str, dict[str, float]] = {}
        for stage, values in samples.items():
            values.sort()
            report[stage] = {
                "p50": round(_percentile(values, 0.50), 3),
                "p95": round(_percentile(values, 0.95), 3),
                "n": float(len(values)),
            }
        return report


__all__ = [
    "JsonFormatter",
    "REDACTED",
    "RedactingFilter",
    "Tracer",
    "TurnTrace",
    "redact",
    "redact_args",
    "setup_logging",
]
