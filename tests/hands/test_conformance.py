"""Providers vs. the canonical TOOL_CATALOG, factories and the dispatch contract."""

from __future__ import annotations

import inspect
import subprocess
import sys

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    UNDO_ARG,
    Action,
    ToolProvider,
)
from kairo.assistant.interfaces import AppIndex
from kairo.hands import HANDS_GROUPS, build_app_index, build_providers
from kairo.hands.api import HandsError
from kairo.hands.fake import FakeDesktop
from kairo.hands.providers.base import (
    arg_bool,
    arg_list,
    arg_number,
    arg_str,
    arg_text,
    human_list,
)

from .conftest import Hands

GROUP_TOOLS = {n for n in TOOL_CATALOG if n.split(".")[0] in HANDS_GROUPS}


def test_every_catalog_tool_in_hands_groups_is_implemented_once() -> None:
    providers = build_providers(platform="fake")
    claimed = [s.name for p in providers for s in p.specs()]
    assert len(claimed) == len(set(claimed))
    assert set(claimed) == GROUP_TOOLS
    for p in providers:
        assert isinstance(p, ToolProvider)
        for spec in p.specs():
            assert spec is TOOL_CATALOG[spec.name]  # verbatim catalog specs
            assert spec.name.split(".")[0] == p.group


def test_undoable_catalog_tools_have_undoers_and_nothing_else_does() -> None:
    providers = build_providers(platform="fake")
    for p in providers:
        undoable = {s.name for s in p.specs() if s.undoable}
        assert set(p.undoable_tools) == undoable, p.group


def test_handlers_read_only_catalog_params_or_documented_extras() -> None:
    """Every catalog param of a tool is read by its handler's source."""
    extras = {"limit", "content", "region", "timeout", "button", "count"}
    for p in build_providers(platform="fake"):
        for name, handler in p._tools.items():
            own = inspect.getsource(handler)
            src = own + inspect.getsource(type(p))  # shared helpers read args too
            for param in TOOL_CATALOG[name].params:
                assert f'"{param}"' in src, (name, param)
            used = {
                tok.split('"')[1]
                for tok in own.split("args")[1:]
                if tok.startswith(', "') or tok.startswith('.get("')
            }
            assert used <= set(TOOL_CATALOG[name].params) | extras, (name, used)


@pytest.mark.asyncio
async def test_unknown_tool_and_bad_undo(hands: Hands) -> None:
    apps = hands.routes["apps.open"]
    res = await apps.run(Action(tool="apps.fly"))
    assert not res.ok and res.error == "unknown_tool"
    res = await apps.run(Action(tool="apps.list", args={UNDO_ARG: {}}))
    assert res.error == "bad_args" and "can't be undone" in res.message
    res = await apps.run(Action(tool="apps.open", args={UNDO_ARG: "nope"}))
    assert res.error == "bad_args"
    assert res.elapsed_ms >= 0


@pytest.mark.asyncio
async def test_internal_errors_become_results(hands: Hands, desk: FakeDesktop) -> None:
    def boom() -> None:
        raise RuntimeError("secret detail")

    desk.fs.home = boom  # type: ignore[method-assign]
    res = await hands.run("files.open", path="x")
    assert not res.ok and res.error == "internal"
    assert "secret" not in res.message and res.message == "Something went wrong (open)."


def test_factories() -> None:
    desk = FakeDesktop()
    idx = build_app_index(platform="fake", sim=desk)
    assert isinstance(idx, AppIndex) and idx.resolve("chrome") == "Google Chrome"
    assert build_app_index(fake=True).resolve("spotify") == "Spotify"
    with pytest.raises(ValueError):
        build_providers(platform="macos")
    if sys.platform != "win32":
        with pytest.raises(RuntimeError):
            build_providers(platform="windows")
        assert len(build_providers()) == len(HANDS_GROUPS)  # auto -> simulator


def test_importing_hands_is_cheap_and_windows_modules_import_on_linux() -> None:
    code = (
        "import sys, time; t=time.perf_counter(); import kairo.hands; "
        "dt=(time.perf_counter()-t)*1000; "
        "import kairo.hands.windows.backend, kairo.hands.windows.win32, "
        "kairo.hands.windows.apps, kairo.hands.windows.devices, "
        "kairo.hands.windows.shell, kairo.hands.windows.uia; "
        "bad=[m for m in ('win32api','comtypes','uiautomation','pycaw','winrt') "
        "if m in sys.modules]; print(round(dt), bad)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout.split(maxsplit=1)
    assert int(out[0]) < 150, out
    assert out[1].strip() == "[]"


# -- arg helpers ----------


def test_arg_helpers() -> None:
    assert arg_str({"a": " x "}, "a") == "x" and arg_str({"a": 5}, "a") == "5"
    assert arg_str({}, "a", required=False) == ""
    for bad in ({}, {"a": "  "}, {"a": [1]}, {"a": True}):
        with pytest.raises(HandsError):
            arg_str(bad, "a")
    assert arg_text({"t": " keep "}, "t", max_len=10) == " keep "
    with pytest.raises(HandsError):
        arg_text({"t": "x" * 11}, "t", max_len=10)
    with pytest.raises(HandsError):
        arg_text({"t": 5}, "t", max_len=10)
    assert arg_bool({"b": "Yes"}, "b") is True and arg_bool({"b": 0}, "b") is False
    assert arg_bool({}, "b") is None
    assert arg_number({"n": "+5%"}, "n", lo=-10, hi=10, signed=True) == 5.0
    assert arg_number({"n": ""}, "n", lo=0, hi=1) is None
    for bad in ({"n": "-1"}, {"n": 11}, {"n": "abc"}, {"n": float("nan")}):
        with pytest.raises(HandsError):
            arg_number(bad, "n", lo=0, hi=10)
    assert arg_list({"l": "one"}, "l") == ["one"]
    for bad in ({}, {"l": []}, {"l": 3}):
        with pytest.raises(HandsError):
            arg_list(bad, "l")
    assert human_list([]) == "" and human_list(["a"]) == "a"
    assert human_list(["a", "b", "c"]) == "a, b and c"


@given(st.one_of(st.text(max_size=12), st.integers(), st.floats(), st.booleans()))
def test_arg_number_total(value: object) -> None:
    try:
        n = arg_number({"n": value}, "n", lo=-100, hi=100, signed=True)
    except HandsError as exc:
        assert exc.code.value == "bad_args"
        return
    assert n is None or -100 <= n <= 100
