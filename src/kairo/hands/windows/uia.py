"""UI Automation driver over the ``uiautomation`` package.

Element refs are ``uia:<hwnd>:<runtime id joined by '.'>``. Runtime ids are
stable for an element's lifetime; when an app rebuilds its UI the driver
falls back to the remembered (role, name, automation id) to find the same
element again (approach from atticus-windows, MIT). Walks are bounded in node
count and time so a huge tree (a browser page) cannot stall the assistant.
"""

from __future__ import annotations

import time
from typing import Any, Iterator, Optional

from kairo.hands.api import ErrorCode, HandsError, Rect, UiaQuery, UIElement
from kairo.hands.uia_query import element_matches, make_ref, normalize_role, parse_ref

MAX_NODES = 3000
MAX_SECONDS = 3.0
MAX_DEPTH = 40
_PRESS_PATTERNS = (
    ("GetInvokePattern", "Invoke", "invoke"),
    ("GetTogglePattern", "Toggle", "toggle"),
    ("GetSelectionItemPattern", "Select", "select"),
    ("GetExpandCollapsePattern", "Expand", "expand"),
)


def _auto() -> Any:
    try:
        import uiautomation
    except ImportError as exc:
        raise HandsError(
            ErrorCode.UNAVAILABLE, "UI Automation (uiautomation) isn't installed."
        ) from exc
    return uiautomation


def runtime_path(control: Any) -> str:
    try:
        rid = list(control.GetRuntimeId())
    except Exception:
        rid = []
    return ".".join(str(int(v) & 0xFFFFFFFF) for v in rid) or "0"


class UiaAutomation:
    """``UiaDriver`` implementation."""

    def __init__(self) -> None:
        self._known: dict[str, tuple[str, str, str]] = {}  # ref -> role, name, id

    def _walk(self, root: Any) -> Iterator[Any]:
        auto = _auto()
        end = time.monotonic() + MAX_SECONDS
        for n, (control, _depth) in enumerate(
            auto.WalkControl(root, maxDepth=MAX_DEPTH)
        ):
            if n >= MAX_NODES or time.monotonic() > end:
                return
            yield control

    def _element(self, control: Any, hwnd: int) -> UIElement:
        r = control.BoundingRectangle
        rect = Rect.from_ltrb(r.left, r.top, r.right, r.bottom) if r else None
        value: Optional[str] = None
        try:
            pattern = control.GetValuePattern()
            if pattern is not None:
                value = str(pattern.Value)
        except Exception:
            value = None
        ref = make_ref(hwnd, runtime_path(control))
        role = normalize_role(control.ControlTypeName or "")
        el = UIElement(
            ref,
            " ".join((control.Name or "").split()),
            role,
            control.AutomationId or "",
            control.ClassName or "",
            value,
            rect,
            bool(control.IsEnabled),
            hwnd,
        )
        self._known[ref] = (role, el.name, el.automation_id)
        return el

    def find(self, window: int, query: UiaQuery, limit: int) -> list[UIElement]:
        auto = _auto()
        with auto.UIAutomationInitializerInThread():
            root = auto.ControlFromHandle(window)
            if root is None:
                raise HandsError(ErrorCode.NO_WINDOW, "That window is gone.")
            out = []
            for control in self._walk(root):
                try:
                    if control.IsOffscreen:
                        continue
                    el = self._element(control, window)
                except Exception:
                    continue
                if element_matches(el, query):
                    out.append(el)
                    if len(out) >= limit:
                        break
            return out

    def _locate(self, ref: str) -> Optional[Any]:
        auto = _auto()
        hwnd, path = parse_ref(ref)
        root = auto.ControlFromHandle(hwnd)
        if root is None:
            return None
        known = self._known.get(ref)
        fallback = None
        for control in self._walk(root):
            if runtime_path(control) == path:
                return control
            if known and fallback is None:
                role = normalize_role(control.ControlTypeName or "")
                name = " ".join((control.Name or "").split())
                if (role, name, control.AutomationId or "") == known:
                    fallback = control
        return fallback

    def get(self, ref: str) -> Optional[UIElement]:
        auto = _auto()
        with auto.UIAutomationInitializerInThread():
            control = self._locate(ref)
            return (
                None if control is None else self._element(control, parse_ref(ref)[0])
            )

    def invoke(self, ref: str) -> str:
        auto = _auto()
        with auto.UIAutomationInitializerInThread():
            control = self._locate(ref)
            if control is None:
                raise HandsError(ErrorCode.STALE, "That element is gone.")
            for getter, method, label in _PRESS_PATTERNS:
                try:
                    pattern = getattr(control, getter)()
                    if pattern is not None:
                        getattr(pattern, method)()
                        return label
                except Exception:
                    continue
            control.Click(simulateMove=False)
            return "click"

    def set_value(self, ref: str, value: str) -> None:
        auto = _auto()
        with auto.UIAutomationInitializerInThread():
            control = self._locate(ref)
            if control is None:
                raise HandsError(ErrorCode.STALE, "That element is gone.")
            try:
                pattern = control.GetValuePattern()
            except Exception:
                pattern = None
            if pattern is None:
                raise HandsError(
                    ErrorCode.NOT_SUPPORTED,
                    f"{control.Name or 'That'} doesn't take text.",
                )
            pattern.SetValue(value)


__all__ = ["UiaAutomation", "runtime_path"]
