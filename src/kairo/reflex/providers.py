"""``ToolProvider`` for ``answer.math`` and ``answer.convert``.

Lets the LLM use the same safe evaluator and unit tables as the instant grammar,
so answers never depend on the model doing arithmetic in its head.
"""

from __future__ import annotations

import time
from typing import Sequence

from kairo.assistant.contracts import TOOL_CATALOG, Action, ActionResult, ActionSpec
from kairo.reflex.mathx import MathError, evaluate, format_number, spoken_math
from kairo.reflex.numbers import words_to_numbers
from kairo.reflex.units import UNITS, convert

_TOOLS = ("answer.math", "answer.convert")


class AnswerProvider:
    """Side-effect-free quick answers (risk L0)."""

    def specs(self) -> Sequence[ActionSpec]:
        return [TOOL_CATALOG[t] for t in _TOOLS]

    async def run(self, action: Action) -> ActionResult:
        t0 = time.perf_counter()
        result = self._run(action)
        result.elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return result

    def _run(self, action: Action) -> ActionResult:
        if action.tool == "answer.math":
            expr = action.args.get("expression")
            if not isinstance(expr, str) or not expr.strip():
                return ActionResult(ok=False, error="expression must be a string")
            text = words_to_numbers(expr.lower())
            try:
                ans = spoken_math(text) or evaluate(text)
            except (MathError, ZeroDivisionError, OverflowError, ValueError) as exc:
                return ActionResult(ok=False, error=f"cannot evaluate: {exc}")
            return ActionResult(
                ok=True,
                message=ans.reply,
                output={"value": float(ans.value), "text": ans.text},
                verified=True,
            )
        if action.tool == "answer.convert":
            args = action.args
            src, dst = args.get("from"), args.get("to")
            try:
                value = float(args.get("value"))  # type: ignore[arg-type]
            except (TypeError, ValueError):
                return ActionResult(ok=False, error="value must be a number")
            if not isinstance(src, str) or not isinstance(dst, str):
                return ActionResult(ok=False, error="from and to must be unit names")
            try:
                out = convert(value, src.strip().lower(), dst.strip().lower())
            except ValueError as exc:
                return ActionResult(ok=False, error=str(exc))
            text = format_number(out).removeprefix("about ")
            unit = UNITS.get(dst.strip().lower())
            name = unit.plural if unit else dst
            return ActionResult(
                ok=True,
                message=f"{format_number(value)} {src} is {text} {name}.",
                output={"value": out, "text": text},
                verified=True,
            )
        return ActionResult(ok=False, error=f"unsupported tool: {action.tool}")


__all__ = ["AnswerProvider"]
