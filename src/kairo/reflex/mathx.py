"""Safe spoken arithmetic: no ``eval``, no ``ast`` execution.

"what's 15 percent of 80", "twenty five times four", "square root of 144",
"2 to the power of 10", "12 into 12" (Indian English for multiply) are rewritten
to a tiny token language and evaluated by a recursive-descent parser over
:class:`fractions.Fraction` (exact) with a float fallback for roots. Sizes are
bounded so no input can make it slow or huge.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Union

Num = Union[Fraction, float]

MAX_TOKENS = 64
MAX_MAGNITUDE = 1e18
MAX_EXPONENT = 512

_LEAD = re.compile(
    r"^(?:what(?:'s| is|s)|whats|how much is|how much will be|calculate|compute|"
    r"solve|evaluate|tell me|what will be|what would be|find)\s+(?:the\s+)?"
)
_TRAIL = re.compile(r"\s*(?:=|equals?|equal to|is equal to|is what)\s*$")

_SPOKEN: tuple[tuple[str, str], ...] = (
    (r"\bcube root of\b|\bcube root\b|∛", " cbrt "),
    (
        r"\bsquare root of\b|\bsquare root\b|\bsqrt of\b|\bsqrt\b|\broot of\b|√",
        " sqrt ",
    ),
    (
        r"\bto the power of\b|\bto the power\b|\braised to the power of\b|"
        r"\braised to\b|\bpower of\b|\bpower\b|\*\*|\^",
        " ^ ",
    ),
    (r"\bsquared\b", " ^ 2 "),
    (r"\bcubed\b", " ^ 3 "),
    (r"\bfactorial\b", " ! "),
    (r"\bmultiplied by\b|\btimes\b|×|\*", " * "),
    (r"(?<=\d)\s*x\s*(?=\d)|(?<=\d)\s+into\s+(?=\d)", " * "),
    (r"\bdivided by\b|\bdivide by\b|\bover\b|÷|/", " / "),
    (r"\bplus\b|\+", " + "),
    (r"\bminus\b|(?<!\S)-(?=\s)|(?<=\d)-(?=\d)", " - "),
    (r"\bmod\b|\bmodulo\b", " mod "),
)
_TOKEN = re.compile(r"\d+(?:\.\d+)?|sqrt|cbrt|mod|[-+*/^()!]")


class MathError(ValueError):
    """The expression is not valid, safe arithmetic."""


@dataclass(frozen=True, slots=True)
class MathAnswer:
    expression: str  # canonical, e.g. "25 * 4"
    display: str  # spoken/shown, e.g. "25 × 4"
    value: Num
    text: str  # formatted value, e.g. "100" or "about 14.2857"

    @property
    def reply(self) -> str:
        return f"{self.display} = {self.text}"


def _as_frac(x: Num) -> Fraction | None:
    if isinstance(x, Fraction):
        return x
    return None


def _check(x: Num) -> Num:
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        raise MathError("not finite")
    if abs(x) > MAX_MAGNITUDE:
        raise MathError("too large")
    return x


def _root(x: Num, n: int) -> Num:
    if x < 0 and n % 2 == 0:
        raise MathError("negative square root")
    f = _as_frac(x)
    if f is not None and f >= 0:
        num = round(f.numerator ** (1 / n))
        den = round(f.denominator ** (1 / n))
        if num**n == f.numerator and den**n == f.denominator:
            return Fraction(num, den)
    sign = -1 if x < 0 else 1
    return sign * abs(float(x)) ** (1 / n)


def _power(a: Num, b: Num) -> Num:
    if abs(b) > MAX_EXPONENT:
        raise MathError("exponent too large")
    if a and abs(float(b)) * math.log10(abs(float(a))) > 18:
        raise MathError("too large")
    fa, fb = _as_frac(a), _as_frac(b)
    if fa is not None and fb is not None and fb.denominator == 1:
        if fa == 0 and fb < 0:
            raise MathError("division by zero")
        return fa ** int(fb)
    if a < 0:
        raise MathError("complex result")
    return float(a) ** float(b)


class _Parser:
    def __init__(self, tokens: list[str]) -> None:
        self.toks = tokens
        self.i = 0

    def peek(self) -> str | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self) -> str:
        tok = self.peek()
        if tok is None:
            raise MathError("unexpected end")
        self.i += 1
        return tok

    def parse(self) -> Num:
        value = self.expr()
        if self.peek() is not None:
            raise MathError(f"unexpected {self.peek()!r}")
        return value

    def expr(self) -> Num:
        value = self.term()
        while self.peek() in ("+", "-"):
            op = self.take()
            rhs = self.term()
            value = _check(value + rhs if op == "+" else value - rhs)
        return value

    def term(self) -> Num:
        value = self.unary()
        while self.peek() in ("*", "/", "mod"):
            op = self.take()
            rhs = self.unary()
            if op == "*":
                value = _check(value * rhs)
            else:
                if rhs == 0:
                    raise MathError("division by zero")
                value = _check(value / rhs if op == "/" else value % rhs)
        return value

    def unary(self) -> Num:
        if self.peek() in ("-", "+"):
            op = self.take()
            value = self.unary()
            return -value if op == "-" else value
        return self.power()

    def power(self) -> Num:
        base = self.postfix()
        if self.peek() == "^":
            self.take()
            return _check(_power(base, self.unary()))
        return base

    def postfix(self) -> Num:
        value = self.primary()
        while self.peek() == "!":
            self.take()
            f = _as_frac(value)
            if f is None or f.denominator != 1 or not 0 <= f <= 20:
                raise MathError("factorial needs a whole number from 0 to 20")
            value = Fraction(math.factorial(int(f)))
        return value

    def primary(self) -> Num:
        tok = self.take()
        if tok in ("sqrt", "cbrt"):
            operand = self.postfix()
            return _check(_root(operand, 2 if tok == "sqrt" else 3))
        if tok == "(":
            value = self.expr()
            if self.take() != ")":
                raise MathError("missing )")
            return value
        if tok[0].isdigit():
            if len(tok) > 20:
                raise MathError("number too long")
            return Fraction(tok)
        raise MathError(f"unexpected {tok!r}")


def format_number(value: Num) -> str:
    """Exact integers with separators; other values to 6 significant digits."""
    f = _as_frac(value)
    if f is not None and f.denominator == 1:
        return f"{int(f):,}"
    x = float(value)
    if x == 0:
        return "0"
    digits = max(0, 6 - int(math.floor(math.log10(abs(x)))) - 1)
    rounded = round(x, digits)
    text = f"{rounded:,.{digits}f}"
    if digits:
        text = text.rstrip("0").rstrip(".")
    exact = Fraction(repr(rounded)) == f if f is not None else rounded == x
    return text if exact else f"about {text}"


def _display(tokens: list[str]) -> str:
    out: list[str] = []
    for i, tok in enumerate(tokens):
        if tok == "*":
            out.append(" × ")
        elif tok == "/":
            out.append(" ÷ ")
        elif tok in ("+",):
            out.append(" + ")
        elif tok == "-":
            unary = i == 0 or tokens[i - 1] in "+-*/^(" or tokens[i - 1] == "mod"
            out.append("-" if unary else " - ")
        elif tok == "mod":
            out.append(" mod ")
        elif tok == "sqrt":
            out.append("√")
        elif tok == "cbrt":
            out.append("∛")
        else:
            out.append(tok)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def tokenize(expr: str) -> list[str]:
    """Spoken/typed expression -> tokens; raises MathError on anything else."""
    s = expr
    for pattern, repl in _SPOKEN:
        s = re.sub(pattern, repl, s)
    s = s.strip()
    pos = 0
    toks: list[str] = []
    for m in _TOKEN.finditer(s):
        if s[pos : m.start()].strip():
            raise MathError("not arithmetic")
        toks.append(m.group(0))
        pos = m.end()
    if s[pos:].strip():
        raise MathError("not arithmetic")
    if len(toks) > MAX_TOKENS:
        raise MathError("too long")
    return toks


def evaluate(expr: str) -> MathAnswer:
    """Evaluate a digits-and-symbols (or spoken) expression; raises MathError."""
    toks = tokenize(expr)
    if not toks:
        raise MathError("empty")
    value = _Parser(toks).parse()
    return MathAnswer(
        expression=" ".join(toks),
        display=_display(toks),
        value=value,
        text=format_number(value),
    )


_PERCENT_OF = re.compile(
    r"^(\d+(?:\.\d+)?)\s*(?:%|percent|per cent)\s+(of|off)\s+(\d+(?:\.\d+)?)$"
)
_WHAT_PERCENT = re.compile(
    r"^(?:(\d+(?:\.\d+)?) is what (?:percent|percentage|%) of (\d+(?:\.\d+)?)|"
    r"what (?:percent|percentage|%) of (\d+(?:\.\d+)?) is (\d+(?:\.\d+)?)|"
    r"(\d+(?:\.\d+)?) out of (\d+(?:\.\d+)?) (?:in|as a) (?:percent|percentage))$"
)


def spoken_math(text: str) -> MathAnswer | None:
    """A whole utterance (numbers already digits) that is only arithmetic, else None.

    A lone number is not arithmetic; an expression needs an operator or function.
    """
    s = text.strip()
    prev = None
    while prev != s:
        prev = s
        s = _LEAD.sub("", s)
        s = _TRAIL.sub("", s)
    if not s or not re.search(r"\d", s) or len(s) > 200:
        return None
    m = _PERCENT_OF.match(s)
    if m:
        pct, kind, base = Fraction(m.group(1)), m.group(2), Fraction(m.group(3))
        value = pct / 100 * base
        if kind == "off":
            value = base - value
        sign = "off" if kind == "off" else "of"
        return MathAnswer(
            expression=f"{m.group(1)} % {sign} {m.group(3)}",
            display=f"{m.group(1)}% {sign} {m.group(3)}",
            value=value,
            text=format_number(value),
        )
    m = _WHAT_PERCENT.match(s)
    if m:
        part_s, whole_s = (
            (m.group(1), m.group(2))
            if m.group(1)
            else (m.group(4), m.group(3))
            if m.group(3)
            else (m.group(5), m.group(6))
        )
        whole = Fraction(whole_s)
        if whole == 0:
            return None
        value = Fraction(part_s) / whole * 100
        return MathAnswer(
            expression=f"{part_s} / {whole_s} * 100",
            display=f"{part_s} as a percent of {whole_s}",
            value=value,
            text=format_number(value) + "%",
        )
    try:
        toks = tokenize(s)
    except MathError:
        return None
    if not any(
        t in ("+", "-", "*", "/", "^", "!", "sqrt", "cbrt", "mod") for t in toks
    ):
        return None
    if len(toks) == 2 and toks[0] in "+-":  # "minus 5" alone is not a sum
        return None
    try:
        return evaluate(s)
    except (MathError, ZeroDivisionError, OverflowError, ValueError):
        return None


__all__ = ["MathAnswer", "MathError", "evaluate", "format_number", "spoken_math"]
