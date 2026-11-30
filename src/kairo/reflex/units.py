"""Offline unit conversion ("5 km to miles", "how many cm in an inch").

Only physical units: currency needs live rates, so it is left to the AI.
Data sizes use binary multiples (1 GB = 1024 MB), as Windows reports them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kairo.reflex.mathx import format_number


@dataclass(frozen=True, slots=True)
class Unit:
    key: str
    kind: str
    factor: float  # to the kind's base unit (temperature: handled specially)
    singular: str
    plural: str


_U: list[tuple[str, str, float, str, str, tuple[str, ...]]] = [
    # length (metre)
    (
        "mm",
        "length",
        0.001,
        "millimeter",
        "millimeters",
        ("mm", "millimeter", "millimeters", "millimetre", "millimetres"),
    ),
    (
        "cm",
        "length",
        0.01,
        "centimeter",
        "centimeters",
        ("cm", "cms", "centimeter", "centimeters", "centimetre", "centimetres"),
    ),
    (
        "m",
        "length",
        1.0,
        "meter",
        "meters",
        ("m", "meter", "meters", "metre", "metres"),
    ),
    (
        "km",
        "length",
        1000.0,
        "kilometer",
        "kilometers",
        (
            "km",
            "kms",
            "kilometer",
            "kilometers",
            "kilometre",
            "kilometres",
            "kilo meter",
            "kilo meters",
        ),
    ),
    ("in", "length", 0.0254, "inch", "inches", ("inch", "inches")),
    ("ft", "length", 0.3048, "foot", "feet", ("ft", "foot", "feet")),
    ("yd", "length", 0.9144, "yard", "yards", ("yd", "yard", "yards")),
    ("mi", "length", 1609.344, "mile", "miles", ("mile", "miles")),
    # mass (kilogram)
    ("mg", "mass", 1e-6, "milligram", "milligrams", ("mg", "milligram", "milligrams")),
    ("g", "mass", 0.001, "gram", "grams", ("g", "gm", "gms", "gram", "grams")),
    (
        "kg",
        "mass",
        1.0,
        "kilogram",
        "kilograms",
        ("kg", "kgs", "kilo", "kilos", "kilogram", "kilograms"),
    ),
    ("t", "mass", 1000.0, "tonne", "tonnes", ("tonne", "tonnes", "ton", "tons")),
    ("oz", "mass", 0.028349523125, "ounce", "ounces", ("oz", "ounce", "ounces")),
    ("lb", "mass", 0.45359237, "pound", "pounds", ("lb", "lbs", "pound", "pounds")),
    ("st", "mass", 6.35029318, "stone", "stone", ("stone", "stones")),
    # volume (litre)
    (
        "ml",
        "volume",
        0.001,
        "milliliter",
        "milliliters",
        ("ml", "milliliter", "milliliters", "millilitre", "millilitres"),
    ),
    (
        "l",
        "volume",
        1.0,
        "liter",
        "liters",
        ("l", "liter", "liters", "litre", "litres", "ltr"),
    ),
    ("gal", "volume", 3.785411784, "gallon", "gallons", ("gallon", "gallons", "gal")),
    ("cup", "volume", 0.2365882365, "cup", "cups", ("cup", "cups")),
    (
        "tbsp",
        "volume",
        0.01478676478125,
        "tablespoon",
        "tablespoons",
        ("tbsp", "tablespoon", "tablespoons"),
    ),
    (
        "tsp",
        "volume",
        0.00492892159375,
        "teaspoon",
        "teaspoons",
        ("tsp", "teaspoon", "teaspoons"),
    ),
    (
        "floz",
        "volume",
        0.0295735295625,
        "fluid ounce",
        "fluid ounces",
        ("fluid ounce", "fluid ounces", "fl oz"),
    ),
    # temperature
    (
        "c",
        "temp",
        1.0,
        "degree Celsius",
        "degrees Celsius",
        (
            "c",
            "celsius",
            "centigrade",
            "degrees celsius",
            "degree celsius",
            "degrees c",
            "degree c",
        ),
    ),
    (
        "f",
        "temp",
        1.0,
        "degree Fahrenheit",
        "degrees Fahrenheit",
        (
            "f",
            "fahrenheit",
            "farenheit",
            "degrees fahrenheit",
            "degree fahrenheit",
            "degrees f",
            "degree f",
        ),
    ),
    ("k", "temp", 1.0, "kelvin", "kelvin", ("kelvin", "kelvins")),
    # time (second)
    ("s", "time", 1.0, "second", "seconds", ("second", "seconds", "sec", "secs")),
    ("min", "time", 60.0, "minute", "minutes", ("minute", "minutes", "min", "mins")),
    ("h", "time", 3600.0, "hour", "hours", ("hour", "hours", "hr", "hrs")),
    ("d", "time", 86400.0, "day", "days", ("day", "days")),
    ("wk", "time", 604800.0, "week", "weeks", ("week", "weeks")),
    # speed (metre / second)
    (
        "kmh",
        "speed",
        1000 / 3600,
        "kilometer per hour",
        "kilometers per hour",
        (
            "kmph",
            "km/h",
            "kmh",
            "kilometers per hour",
            "kilometres per hour",
            "kilometer per hour",
            "km per hour",
        ),
    ),
    (
        "mph",
        "speed",
        1609.344 / 3600,
        "mile per hour",
        "miles per hour",
        ("mph", "miles per hour", "mile per hour"),
    ),
    (
        "mps",
        "speed",
        1.0,
        "meter per second",
        "meters per second",
        ("m/s", "meters per second", "metres per second", "meter per second"),
    ),
    ("kn", "speed", 1852 / 3600, "knot", "knots", ("knot", "knots")),
    # data (byte)
    ("kb", "data", 1024.0, "kilobyte", "kilobytes", ("kb", "kilobyte", "kilobytes")),
    (
        "mb",
        "data",
        1024.0**2,
        "megabyte",
        "megabytes",
        ("mb", "megabyte", "megabytes", "mega byte", "mega bytes", "megs"),
    ),
    (
        "gb",
        "data",
        1024.0**3,
        "gigabyte",
        "gigabytes",
        ("gb", "gigabyte", "gigabytes", "gig", "gigs", "giga byte", "giga bytes"),
    ),
    (
        "tb",
        "data",
        1024.0**4,
        "terabyte",
        "terabytes",
        ("tb", "terabyte", "terabytes", "tera byte", "tera bytes"),
    ),
    # area (square metre)
    (
        "sqft",
        "area",
        0.09290304,
        "square foot",
        "square feet",
        ("sq ft", "square feet", "square foot", "sqft"),
    ),
    (
        "sqm",
        "area",
        1.0,
        "square meter",
        "square meters",
        ("sq m", "square meter", "square meters", "square metre", "square metres"),
    ),
    ("acre", "area", 4046.8564224, "acre", "acres", ("acre", "acres")),
    ("ha", "area", 10000.0, "hectare", "hectares", ("hectare", "hectares")),
]

UNITS: dict[str, Unit] = {}
_ALIASES: dict[str, Unit] = {}
for _key, _kind, _factor, _sing, _plur, _aliases in _U:
    _unit = Unit(_key, _kind, _factor, _sing, _plur)
    UNITS[_key] = _unit
    for _alias in _aliases:
        _ALIASES[_alias] = _unit

_UNIT_RE = "|".join(re.escape(a) for a in sorted(_ALIASES, key=len, reverse=True))
_NUM = r"(\d+(?:\.\d+)?|an?)"
_PATTERNS = (
    re.compile(
        rf"^(?:convert\s+)?{_NUM}\s*({_UNIT_RE})\s+(?:to|in|into|as|in to)\s+"
        rf"({_UNIT_RE})$"
    ),
    re.compile(
        rf"^how (?:many|much)\s+({_UNIT_RE})\s+(?:are |is )?(?:there )?"
        rf"(?:in|make|is|are in)\s+{_NUM}\s*({_UNIT_RE})$"
    ),
    re.compile(rf"^{_NUM}\s*({_UNIT_RE})\s+(?:is|equals|=)\s+how many\s+({_UNIT_RE})$"),
)
_LEAD = re.compile(r"^(?:what(?:'s| is|s)|whats|how much is|tell me)\s+")


@dataclass(frozen=True, slots=True)
class Conversion:
    value: float
    src: Unit
    dst: Unit
    result: float

    @property
    def reply(self) -> str:
        v, r = format_number(self.value), format_number(self.result)
        r = r.removeprefix("about ")
        src = self.src.singular if self.value == 1 else self.src.plural
        dst = self.dst.singular if self.result == 1 else self.dst.plural
        return f"{v} {src} is {r} {dst}."


def _to_c(v: float, u: str) -> float:
    return v if u == "c" else (v - 32) * 5 / 9 if u == "f" else v - 273.15


def _from_c(v: float, u: str) -> float:
    return v if u == "c" else v * 9 / 5 + 32 if u == "f" else v + 273.15


def convert(value: float, src: str, dst: str) -> float:
    """Convert ``value`` from unit ``src`` to ``dst`` (unit keys or aliases)."""
    a = UNITS.get(src) or _ALIASES.get(src)
    b = UNITS.get(dst) or _ALIASES.get(dst)
    if a is None or b is None:
        raise ValueError(f"unknown unit: {src if a is None else dst}")
    if a.kind != b.kind:
        raise ValueError(f"cannot convert {a.plural} to {b.plural}")
    if a.kind == "temp":
        return _from_c(_to_c(value, a.key), b.key)
    return value * a.factor / b.factor


def parse_conversion(text: str) -> Conversion | None:
    """A whole utterance (numbers as digits) that asks a unit conversion."""
    s = _LEAD.sub("", text.strip())
    for i, pat in enumerate(_PATTERNS):
        m = pat.match(s)
        if not m:
            continue
        if i == 1:
            dst_s, num_s, src_s = m.group(1), m.group(2), m.group(3)
        else:
            num_s, src_s, dst_s = m.group(1), m.group(2), m.group(3)
        src, dst = _ALIASES[src_s], _ALIASES[dst_s]
        if src.kind != dst.kind or src.key == dst.key:
            return None
        value = 1.0 if num_s in ("a", "an") else float(num_s)
        if abs(value) > 1e12:
            return None
        return Conversion(value, src, dst, convert(value, src.key, dst.key))
    return None


__all__ = ["Conversion", "UNITS", "Unit", "convert", "parse_conversion"]
