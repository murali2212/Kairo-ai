"""Safe evaluator, unit conversion and the answer ToolProvider."""

from __future__ import annotations

import asyncio
from fractions import Fraction

import pytest

from kairo.assistant.contracts import Action, ToolProvider
from kairo.reflex import build_providers
from kairo.reflex.mathx import MathError, evaluate, format_number, spoken_math
from kairo.reflex.numbers import words_to_numbers
from kairo.reflex.units import convert, parse_conversion


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("what's 15% of 80", "15% of 80 = 12"),
        ("twenty five times four", "25 × 4 = 100"),
        ("square root of 144", "√144 = 12"),
        ("square root of 2", "√2 = about 1.41421"),
        ("2 to the power of 10", "2^10 = 1,024"),
        ("12 into 12", "12 × 12 = 144"),
        ("100 divided by 7", "100 ÷ 7 = about 14.2857"),
        ("5 factorial", "5! = 120"),
        ("(2 + 3) * 4", "(2 + 3) × 4 = 20"),
        ("0.1 + 0.2", "0.1 + 0.2 = 0.3"),
        ("10 - 3 - 2", "10 - 3 - 2 = 5"),
        ("2 ^ 3 ^ 2", "2^3^2 = 512"),
        ("10 mod 3", "10 mod 3 = 1"),
        ("what is minus 5 plus 3", "-5 + 3 = -2"),
        ("cube root of 27", "∛27 = 3"),
        ("1 / 4", "1 ÷ 4 = 0.25"),
        ("20 is what percent of 80", "20 as a percent of 80 = 25%"),
        ("what percent of 50 is 10", "10 as a percent of 50 = 20%"),
        ("20 percent off 500", "20% off 500 = 400"),
    ],
)
def test_spoken_math(text: str, reply: str) -> None:
    ans = spoken_math(words_to_numbers(text))
    assert ans is not None and ans.reply == reply


@pytest.mark.parametrize(
    "text",
    [
        "42",
        "minus 5",
        "what is 9 11",
        "1 2 3",
        "1/0",
        "2 ^ 1000",
        "99999999999 * 99999999999",
        "25 factorial",
        "square root of -4",
        "__import__('os')",
        "2 + x",
        "(2 + 3",
        "what is the time",
        "0 ^ -1",
        "1.5 factorial",
        "0 out of 0 as a percentage",
    ],
)
def test_spoken_math_rejects(text: str) -> None:
    assert spoken_math(words_to_numbers(text)) is None


def test_evaluate_is_exact_and_bounded() -> None:
    assert evaluate("1 / 3 * 3").value == Fraction(1)
    with pytest.raises(MathError):
        evaluate("1 + " * 40 + "1")
    with pytest.raises(MathError):
        evaluate("123456789012345678901 + 1")
    with pytest.raises(MathError):
        evaluate("")
    with pytest.raises(MathError):
        evaluate("2 ** 2 ; import os")


def test_format_number() -> None:
    assert format_number(Fraction(1234567)) == "1,234,567"
    assert format_number(Fraction(1, 2)) == "0.5"
    assert format_number(Fraction(1, 3)) == "about 0.333333"
    assert format_number(0.0) == "0"
    assert format_number(2.0**0.5) == "about 1.41421"


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("convert 5 km to miles", "5 kilometers is 3.10686 miles."),
        ("how many cm in an inch", "1 inch is 2.54 centimeters."),
        (
            "100 fahrenheit in celsius",
            "100 degrees Fahrenheit is 37.7778 degrees Celsius.",
        ),
        ("1 gb in mb", "1 gigabyte is 1,024 megabytes."),
        ("0 c to kelvin", "0 degrees Celsius is 273.15 kelvin."),
        ("2 cups is how many ml", "2 cups is 473.176 milliliters."),
        ("1 acre to square feet", "1 acre is 43,560 square feet."),
        ("1 week in hours", "1 week is 168 hours."),
    ],
)
def test_conversion(text: str, reply: str) -> None:
    conv = parse_conversion(words_to_numbers(text))
    assert conv is not None and conv.reply == reply


@pytest.mark.parametrize(
    "text", ["5 km to kg", "100 dollars to rupees", "5 km to km", "convert 5 to miles"]
)
def test_conversion_rejects(text: str) -> None:
    assert parse_conversion(text) is None


def test_convert_errors() -> None:
    with pytest.raises(ValueError):
        convert(1, "km", "kg")
    with pytest.raises(ValueError):
        convert(1, "parsec", "km")
    assert convert(212, "f", "c") == pytest.approx(100)


def _run(action: Action):
    (provider,) = build_providers()
    return asyncio.run(provider.run(action))


def test_provider_specs() -> None:
    (provider,) = build_providers(fake=True)
    assert isinstance(provider, ToolProvider)
    assert {s.name for s in provider.specs()} == {"answer.math", "answer.convert"}


def test_provider_math() -> None:
    res = _run(Action("answer.math", {"expression": "what is twenty five times four"}))
    assert res.ok and res.message == "25 × 4 = 100" and res.output["value"] == 100
    assert res.verified is True and res.elapsed_ms >= 0
    bad = _run(Action("answer.math", {"expression": "__import__('os').system('x')"}))
    assert not bad.ok and "cannot evaluate" in bad.error
    assert not _run(Action("answer.math", {"expression": 5})).ok
    assert not _run(Action("answer.math", {"expression": "1/0"})).ok


def test_provider_convert() -> None:
    res = _run(Action("answer.convert", {"value": 5, "from": "km", "to": "mi"}))
    assert res.ok and res.output["value"] == pytest.approx(3.10686, rel=1e-5)
    assert res.message == "5 km is 3.10686 miles."
    assert not _run(
        Action("answer.convert", {"value": "x", "from": "km", "to": "mi"})
    ).ok
    assert not _run(Action("answer.convert", {"value": 1, "from": "km", "to": "kg"})).ok
    assert not _run(Action("answer.convert", {"value": 1, "from": None, "to": "kg"})).ok


def test_provider_unknown_tool() -> None:
    res = _run(Action("apps.open", {"name": "x"}))
    assert not res.ok and "unsupported" in res.error
