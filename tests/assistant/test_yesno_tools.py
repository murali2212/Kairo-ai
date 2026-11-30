"""Tests for yes/no interpretation and tool argument validation/schemas."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.assistant.contracts import TOOL_CATALOG, ActionSpec, RiskLevel
from kairo.assistant.tools import (
    ArgumentError,
    ToolRegistry,
    param_rules,
    schemas_for,
    tool_schema,
    tools_for_role,
    validate_args,
    validate_extension_args,
)
from kairo.assistant.yesno import Answer, interpret

from ._fakes import FakeProvider


@pytest.mark.parametrize(
    "text",
    [
        "yes",
        "Yeah, go ahead.",
        "yep",
        "sure",
        "OK",
        "do it",
        "Kairo, yes please",
        "no problem",
        "why not",
        "absolutely",
        "send it",
        "just do it",
    ],
)
def test_yes_phrases(text: str) -> None:
    assert interpret(text) is Answer.YES


@pytest.mark.parametrize(
    "text",
    [
        "no",
        "Nope.",
        "don't do it",
        "don’t",
        "do not do it",
        "cancel",
        "never mind",
        "of course not",
        "no thanks",
        "wait",
        "absolutely not",
    ],
)
def test_no_phrases(text: str) -> None:
    assert interpret(text) is Answer.NO


@pytest.mark.parametrize(
    "text", ["", "what's the weather", "yes no", "ok cancel it", "yes, I'm not sure"]
)
def test_unclear(text: str) -> None:
    assert interpret(text) is Answer.UNCLEAR


_NEUTRAL = st.sampled_from(["the", "file", "priya", "email", "now", "kairo", "um"])


@given(st.lists(_NEUTRAL, max_size=6), st.lists(_NEUTRAL, max_size=6))
def test_yes_surrounded_by_neutral_words_is_yes(pre: list[str], post: list[str]):
    assert interpret(" ".join([*pre, "yes", *post])) is Answer.YES


@given(st.text(max_size=200))
def test_interpret_never_crashes(text: str) -> None:
    assert interpret(text) in set(Answer)


# -- tools -------------------------------------------------------------------


def test_required_and_optional_inference() -> None:
    rules = {r.name: r for r in param_rules(TOOL_CATALOG["windows.place"])}
    assert rules["position"].required
    assert not rules["app"].required
    assert not rules["monitor"].required


def test_validate_coerces_types() -> None:
    assert validate_args(TOOL_CATALOG["timer.set"], {"seconds": "30"}) == {
        "seconds": 30
    }
    assert validate_args(TOOL_CATALOG["system.volume"], {"delta": "+10"}) == {
        "delta": 10
    }
    assert validate_args(TOOL_CATALOG["system.volume"], {"level": "50%"}) == {
        "level": 50
    }
    assert validate_args(TOOL_CATALOG["system.volume"], {"mute": "true"}) == {
        "mute": True
    }
    assert validate_args(TOOL_CATALOG["files.delete"], {"paths": "a.txt"}) == {
        "paths": ["a.txt"]
    }
    assert validate_args(TOOL_CATALOG["input.click"], {"x": 1.0, "y": 2}) == {
        "x": 1,
        "y": 2,
    }


@pytest.mark.parametrize(
    ("tool", "args", "fragment"),
    [
        ("apps.open", {}, "missing"),
        ("apps.open", {"name": "x", "bogus": 1}, "unknown"),
        ("apps.open", {"name": ["x"]}, "text"),
        ("apps.open", {"name": "x", "_undo": {}}, "reserved"),
        ("system.volume", {}, "one of"),
        ("system.volume", {"level": 150}, "between"),
        ("system.volume", {"level": True}, "number"),
        ("system.volume", {"delta": "loud"}, "signed"),
        ("system.volume", {"mute": "maybe"}, "true or false"),
        ("timer.set", {"seconds": "soon"}, "integer"),
        ("timer.set", {"seconds": True}, "integer"),
        ("input.click", {"x": 3}, "both x and y"),
        ("windows.layout", {"items": "chrome left"}, "list"),
        ("system.brightness", {"level": "bright"}, "number"),
    ],
)
def test_validate_rejects(tool: str, args: dict, fragment: str) -> None:
    with pytest.raises(ArgumentError, match=fragment):
        validate_args(TOOL_CATALOG[tool], args)


def test_validate_rejects_non_mapping() -> None:
    with pytest.raises(ArgumentError):
        validate_args(TOOL_CATALOG["apps.open"], ["x"])  # type: ignore[arg-type]
    ext = ActionSpec("ext.hello", "Say hi", RiskLevel.L1, {"who": "name"})
    assert validate_extension_args(ext, {"who": "a"}) == {"who": "a"}
    with pytest.raises(ArgumentError):
        validate_extension_args(ext, {"x": 1})
    with pytest.raises(ArgumentError):
        validate_extension_args(ext, {"_undo": 1})
    with pytest.raises(ArgumentError):
        validate_extension_args(ext, "x")  # type: ignore[arg-type]


def test_every_catalog_tool_has_valid_schema() -> None:
    for spec in TOOL_CATALOG.values():
        schema = tool_schema(spec)
        props = schema["parameters"]["properties"]
        assert set(props) == set(spec.params)
        assert set(schema["parameters"]["required"]) <= set(props)
        assert schema["risk"] == int(spec.risk)
    vol = tool_schema(TOOL_CATALOG["system.volume"])["parameters"]["properties"]
    assert vol["level"]["maximum"] == 100 and vol["mute"]["type"] == "boolean"


def test_registry_and_role_subsets() -> None:
    reg = ToolRegistry()
    ext = ActionSpec("ext.hello", "Say hi", RiskLevel.L1, {"who": "name"})
    prov = FakeProvider(["apps.open", "shell.run", "screen.ocr"])
    assert reg.register(prov) == ["apps.open", "shell.run", "screen.ocr"]
    dup = FakeProvider(["apps.open"])
    assert reg.register(dup) == []
    assert reg.register(FakeProvider([], specs=[ext])) == ["ext.hello"]
    assert reg.provider_for("apps.open") is prov
    assert "assistant.undo" in reg and "nope.x" not in reg
    fast = tools_for_role("fast", reg)
    assert "apps.open" in fast and "shell.run" not in fast and "ext.hello" not in fast
    vision = tools_for_role("vision", reg)
    assert "screen.ocr" in vision and "shell.run" not in vision
    smart = tools_for_role("smart", reg)
    assert {"ext.hello", "shell.run", "assistant.cancel"} <= set(smart)
    names = [s["name"] for s in schemas_for(smart, reg)]
    assert names == smart
    assert tool_schema(ext)["parameters"]["required"] == []


def test_registry_survives_broken_provider() -> None:
    class Broken:
        def specs(self):  # type: ignore[no-untyped-def]
            raise RuntimeError("x")

        async def run(self, action):  # type: ignore[no-untyped-def]
            raise AssertionError

    reg = ToolRegistry()
    reg.register_all([Broken()])  # type: ignore[list-item]
    assert reg.available() == [
        "assistant.cancel",
        "assistant.undo",
        "ui.open_dashboard",
    ]
