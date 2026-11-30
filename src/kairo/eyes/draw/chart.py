"""Chart data validation for ``chart`` drawings (bar, line, pie)."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

__all__ = ["CHART_TYPES", "MAX_LABELS", "MAX_SERIES", "validate_chart_data"]

CHART_TYPES = ("bar", "line", "pie")
MAX_LABELS = 50
MAX_SERIES = 8
_MAX_LABEL = 40


def _err(msg: str) -> ValueError:
    from kairo.eyes.draw.validate import DrawError

    return DrawError(msg)


def _text(value: Any, limit: int, what: str) -> str:
    from kairo.eyes.draw.validate import clean_text

    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        raise _err(f"{what} must be text")
    return clean_text(value, limit)


def validate_chart_data(data: Mapping[str, Any]) -> dict[str, Any]:
    """Check and normalise ``{"type", "title", "labels", "series"}``.

    Rules: 1-50 labels; 1-8 series, each with exactly one finite value per
    label; a pie has one series of non-negative values with a positive sum.
    """
    kind = data.get("type")
    if kind not in CHART_TYPES:
        raise _err(f"chart type must be one of {', '.join(CHART_TYPES)}")
    labels = data.get("labels")
    if not isinstance(labels, Sequence) or isinstance(labels, (str, bytes)):
        raise _err("chart labels must be a list")
    if not 1 <= len(labels) <= MAX_LABELS:
        raise _err(f"chart needs 1-{MAX_LABELS} labels")
    clean_labels = [_text(lb, _MAX_LABEL, "chart label") for lb in labels]
    series = data.get("series")
    if not isinstance(series, Sequence) or isinstance(series, (str, bytes)):
        raise _err("chart series must be a list")
    if not 1 <= len(series) <= MAX_SERIES:
        raise _err(f"chart needs 1-{MAX_SERIES} series")
    out_series = []
    for i, s in enumerate(series):
        if not isinstance(s, Mapping):
            raise _err("each series must be an object with name and values")
        values = s.get("values")
        if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
            raise _err(f"series {i + 1} values must be a list")
        if len(values) != len(labels):
            raise _err(
                f"series {i + 1} has {len(values)} values for {len(labels)} labels"
            )
        nums = []
        for v in values:
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise _err(f"series {i + 1} values must be numbers")
            if not math.isfinite(float(v)):
                raise _err(f"series {i + 1} values must be finite")
            nums.append(float(v))
        name = _text(s.get("name", ""), _MAX_LABEL, "series name") or f"Series {i + 1}"
        out_series.append({"name": name, "values": nums})
    if kind == "pie":
        if len(out_series) != 1:
            raise _err("a pie chart takes exactly one series")
        vals = out_series[0]["values"]
        if any(v < 0 for v in vals) or sum(vals) <= 0:
            raise _err("pie values must be >= 0 with a positive total")
    return {
        "type": kind,
        "title": _text(data.get("title", ""), 80, "chart title"),
        "labels": clean_labels,
        "series": out_series,
    }
