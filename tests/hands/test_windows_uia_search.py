"""The UIA driver against a stand-in ``uiautomation`` module, and the platform
web-search adapter against a stand-in ``WebSearchTool``."""

from __future__ import annotations

import sys
import types
from contextlib import nullcontext
from typing import Any, Optional

import pytest

from kairo.hands.api import HandsError, UiaQuery
from kairo.hands.uia_query import parse_ref
from kairo.hands.windows.uia import UiaAutomation, runtime_path


class R:
    def __init__(self, l: int, t: int, r: int, b: int) -> None:  # noqa: E741
        self.left, self.top, self.right, self.bottom = l, t, r, b


class Pattern:
    def __init__(self, ctl: "Ctl", kind: str) -> None:
        self.ctl, self.kind = ctl, kind

    @property
    def Value(self) -> str:  # noqa: N802
        return self.ctl.value or ""

    def SetValue(self, v: str) -> None:  # noqa: N802
        self.ctl.value = v

    def Invoke(self) -> None:  # noqa: N802
        self.ctl.log.append("invoke")

    def Toggle(self) -> None:  # noqa: N802
        self.ctl.log.append("toggle")


class Ctl:
    def __init__(
        self,
        rid: list[int],
        kind: str,
        name: str,
        aid: str = "",
        value: Optional[str] = None,
        patterns: tuple[str, ...] = (),
        offscreen: bool = False,
    ) -> None:
        self.rid, self.ControlTypeName, self.Name = rid, kind, name
        self.AutomationId, self.ClassName, self.value = aid, "", value
        self.patterns, self.IsOffscreen, self.IsEnabled = patterns, offscreen, True
        self.BoundingRectangle = R(0, 0, 10, 10)
        self.log: list[str] = []
        self.children: list[Ctl] = []

    def GetRuntimeId(self) -> list[int]:  # noqa: N802
        return self.rid

    def GetValuePattern(self) -> Optional[Pattern]:  # noqa: N802
        return Pattern(self, "value") if "value" in self.patterns else None

    def GetInvokePattern(self) -> Optional[Pattern]:  # noqa: N802
        return Pattern(self, "invoke") if "invoke" in self.patterns else None

    def GetTogglePattern(self) -> Optional[Pattern]:  # noqa: N802
        return Pattern(self, "toggle") if "toggle" in self.patterns else None

    def GetSelectionItemPattern(self) -> None:  # noqa: N802
        raise RuntimeError("not supported")

    def GetExpandCollapsePattern(self) -> None:  # noqa: N802
        return None

    def Click(self, simulateMove: bool = True) -> None:  # noqa: N802, N803
        self.log.append("click")


@pytest.fixture
def tree(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    root = Ctl([42, 1], "WindowControl", "Notepad")
    edit = Ctl(
        [42, 7],
        "DocumentControl",
        "Text editor",
        "RichEdit",
        value="hi",
        patterns=("value",),
    )
    save = Ctl([42, 8], "ButtonControl", "Save", "SaveBtn", patterns=("invoke",))
    check = Ctl([42, 9], "CheckBoxControl", "Wrap", patterns=("toggle",))
    plain = Ctl([42, 10], "TextControl", "Status")
    hidden = Ctl([42, 11], "ButtonControl", "Hidden", offscreen=True)
    state: dict[str, Any] = {
        "nodes": [root, edit, save, check, plain, hidden],
        "alive": True,
    }
    mod = types.ModuleType("uiautomation")
    mod.UIAutomationInitializerInThread = nullcontext  # type: ignore[attr-defined]
    mod.ControlFromHandle = lambda h: root if state["alive"] and h == 1 else None  # type: ignore[attr-defined]
    mod.WalkControl = lambda r, maxDepth: [(n, 1) for n in state["nodes"]]  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "uiautomation", mod)
    state.update(edit=edit, save=save, check=check, plain=plain)
    return state


def test_find_get_invoke_set(tree: dict[str, Any]) -> None:
    uia = UiaAutomation()
    found = uia.find(1, UiaQuery(role="button"), 10)
    assert [e.name for e in found] == ["Save"]  # off-screen one skipped
    ref = found[0].ref
    assert parse_ref(ref) == (1, "42.8")
    assert uia.invoke(ref) == "invoke" and tree["save"].log == ["invoke"]
    check = uia.find(1, UiaQuery(name="wrap"), 10)[0]
    assert uia.invoke(check.ref) == "toggle"
    plain = uia.find(1, UiaQuery(role="text"), 10)[0]
    assert uia.invoke(plain.ref) == "click"
    edit = uia.find(1, UiaQuery(automation_id="richedit"), 10)[0]
    assert edit.value == "hi"
    uia.set_value(edit.ref, "new")
    assert uia.get(edit.ref).value == "new"  # type: ignore[union-attr]
    with pytest.raises(HandsError):
        uia.set_value(plain.ref, "x")
    assert len(uia.find(1, UiaQuery(), 2)) == 2


def test_refind_after_runtime_id_change_and_stale(tree: dict[str, Any]) -> None:
    uia = UiaAutomation()
    ref = uia.find(1, UiaQuery(name="Save"), 1)[0].ref
    tree["save"].rid = [42, 99]  # the app rebuilt its UI
    assert uia.get(ref).name == "Save"  # type: ignore[union-attr]
    tree["alive"] = False
    assert uia.get(ref) is None
    with pytest.raises(HandsError):
        uia.invoke(ref)
    with pytest.raises(HandsError):
        uia.set_value(ref, "x")
    with pytest.raises(HandsError):
        uia.find(1, UiaQuery(), 5)


def test_runtime_path_and_missing_module(monkeypatch: pytest.MonkeyPatch) -> None:
    assert runtime_path(Ctl([1, -1], "X", "")) == "1.4294967295"

    class Broken:
        def GetRuntimeId(self) -> None:  # noqa: N802
            raise OSError

    assert runtime_path(Broken()) == "0"
    monkeypatch.setitem(sys.modules, "uiautomation", None)
    with pytest.raises(HandsError) as info:
        UiaAutomation().find(1, UiaQuery(), 1)
    assert info.value.code.value == "unavailable"


@pytest.mark.asyncio
async def test_platform_web_search(monkeypatch: pytest.MonkeyPatch) -> None:
    from kairo.core.types import ToolResult
    from kairo.hands.providers import web

    calls: list[dict[str, Any]] = []

    class FakeTool:
        def __init__(self, max_results: int) -> None:
            self.max_results = max_results

        def execute(self, **params: Any) -> ToolResult:
            calls.append(params)
            if params["query"] == "fail":
                return ToolResult("web_search", "TAVILY key bad", success=False)
            return ToolResult(
                "web_search", "### A\nSource: https://a.example\nSummary: s"
            )

    monkeypatch.setattr("kairo.tools.web_search.WebSearchTool", FakeTool)
    results = await web.platform_web_search("kairo", 3)
    assert [r.url for r in results] == ["https://a.example"]
    assert calls[0] == {"query": "kairo", "max_results": 3}
    with pytest.raises(HandsError) as info:
        await web.platform_web_search("fail", 3)
    assert "key" not in info.value.message.lower()
