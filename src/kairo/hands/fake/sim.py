"""Deterministic in-memory Windows desktop for tests (``platform="fake"``).

:class:`FakeDesktop` holds the whole simulated machine: monitors (laptop
panel + external monitor), installed and running apps, windows with rects,
states, z-order and focus, a :class:`~kairo.hands.fake.vfs.VirtualFS` with a
Recycle Bin, audio/brightness/toggles, the clipboard, a media player,
notifications, a virtual clock for timers, a typed-text sink and a UI
Automation tree per window. ``kairo.hands.fake.backend`` exposes it through
the same backend protocols as the real Windows driver.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Optional

from kairo.hands.api import Monitor, Rect, ShellResult, WindowState
from kairo.hands.fake.vfs import VirtualFS
from kairo.hands.geometry import center_rect, monitor_for_rect
from kairo.hands.urls import SearchResult

EPOCH = 1_767_605_400.0  # 2026-01-05 09:30:00 (simulated local time)
EPOCH_LOCAL = datetime(2026, 1, 5, 9, 30, 0)

InvokeFn = Callable[["FakeDesktop", "FakeWindow", "UiaNode"], None]


@dataclass
class UiaNode:
    id: str
    role: str
    name: str = ""
    automation_id: str = ""
    value: Optional[str] = None
    enabled: bool = True
    rect: Optional[Rect] = None  # relative to the window's top-left
    children: list[UiaNode] = field(default_factory=list)
    on_invoke: Optional[InvokeFn] = None
    class_name: str = ""

    def walk(self):  # type: ignore[no-untyped-def]
        yield self
        for c in self.children:
            yield from c.walk()


@dataclass
class FakeAppSpec:
    name: str
    exe: str
    aumid: str = ""
    size: tuple[int, int] = (1200, 800)
    min_size: tuple[int, int] = (300, 200)
    title: str = ""
    single_window: bool = True  # launching again focuses the existing window
    confirm_close_when_dirty: bool = False
    uia: Optional[Callable[[], UiaNode]] = None
    text_target: str = ""  # UIA node id that receives typed text


@dataclass
class FakeWindow:
    handle: int
    spec: FakeAppSpec
    pid: int
    title: str
    rect: Rect
    state: WindowState = WindowState.NORMAL
    normal_rect: Optional[Rect] = None
    restore_maximized: bool = False
    uia: Optional[UiaNode] = None
    dirty: bool = False


@dataclass
class FakeMediaSession:
    app: str
    playlist: list[tuple[str, str]]
    index: int = 0
    status: str = "paused"


# -- built-in app UIA trees -------------------------------------------------------


def _notepad_tree() -> UiaNode:
    return UiaNode(
        "root",
        "window",
        "Notepad",
        children=[
            UiaNode(
                "menubar",
                "menubar",
                "Application",
                rect=Rect(0, 30, 300, 30),
                children=[
                    UiaNode("file", "menuitem", "File", rect=Rect(5, 30, 40, 30)),
                    UiaNode("edit", "menuitem", "Edit", rect=Rect(50, 30, 40, 30)),
                    UiaNode("view", "menuitem", "View", rect=Rect(95, 30, 40, 30)),
                ],
            ),
            UiaNode(
                "doc",
                "document",
                "Text editor",
                automation_id="RichEditD2DPT",
                value="",
                rect=Rect(0, 60, 800, 500),
                class_name="RichEditD2DPT",
            ),
        ],
    )


def _calc_press(token: str) -> InvokeFn:
    def press(desk: FakeDesktop, win: FakeWindow, node: UiaNode) -> None:
        assert win.uia is not None
        display = next(n for n in win.uia.walk() if n.id == "display")
        state = desk.calc_state.setdefault(win.handle, {"acc": 0, "entry": ""})
        if token.isdigit():
            state["entry"] = (str(state["entry"]) + token).lstrip("0") or "0"
            shown = state["entry"]
        elif token == "+":
            state["acc"] = int(state["acc"]) + int(state["entry"] or 0)
            state["entry"] = ""
            shown = str(state["acc"])
        elif token == "=":
            state["acc"] = int(state["acc"]) + int(state["entry"] or 0)
            state["entry"] = ""
            shown = str(state["acc"])
            state["acc"] = 0
        else:  # clear
            state.update(acc=0, entry="")
            shown = "0"
        display.name = f"Display is {shown}"

    return press


def _calculator_tree() -> UiaNode:
    words = ["Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven"]
    words += ["Eight", "Nine"]
    buttons = [
        UiaNode(
            f"num{d}",
            "button",
            words[d],
            automation_id=f"num{d}Button",
            rect=Rect(10 + 60 * (d % 4), 200 + 50 * (d // 4), 55, 45),
            on_invoke=_calc_press(str(d)),
        )
        for d in range(10)
    ]
    buttons += [
        UiaNode(
            "plus",
            "button",
            "Plus",
            "plusButton",
            rect=Rect(250, 200, 55, 45),
            on_invoke=_calc_press("+"),
        ),
        UiaNode(
            "equals",
            "button",
            "Equals",
            "equalButton",
            rect=Rect(250, 250, 55, 45),
            on_invoke=_calc_press("="),
        ),
        UiaNode(
            "clear",
            "button",
            "Clear",
            "clearButton",
            rect=Rect(250, 300, 55, 45),
            on_invoke=_calc_press("C"),
        ),
    ]
    display = UiaNode(
        "display",
        "text",
        "Display is 0",
        "CalculatorResults",
        rect=Rect(10, 80, 300, 60),
    )
    return UiaNode("root", "window", "Calculator", children=[display, *buttons])


def _settings_tree() -> UiaNode:
    return UiaNode(
        "root",
        "window",
        "Settings",
        children=[
            UiaNode(
                "search",
                "edit",
                "Find a setting",
                "SearchBox",
                value="",
                rect=Rect(20, 60, 300, 32),
            ),
            UiaNode(
                "dark",
                "checkbox",
                "Dark mode",
                "DarkToggle",
                value="off",
                rect=Rect(20, 120, 60, 30),
            ),
        ],
    )


def standard_apps() -> list[FakeAppSpec]:
    return [
        FakeAppSpec(
            "Google Chrome",
            "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
            size=(1400, 900),
            min_size=(500, 300),
            single_window=False,
        ),
        FakeAppSpec(
            "Spotify",
            "C:\\Users\\Owner\\AppData\\Roaming\\Spotify\\Spotify.exe",
            aumid="SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify",
            size=(1100, 750),
            min_size=(800, 600),
        ),
        FakeAppSpec(
            "Notepad",
            "C:\\Windows\\System32\\notepad.exe",
            aumid="Microsoft.WindowsNotepad_8wekyb3d8bbwe!App",
            size=(900, 600),
            title="Untitled - Notepad",
            single_window=False,
            confirm_close_when_dirty=True,
            uia=_notepad_tree,
            text_target="doc",
        ),
        FakeAppSpec(
            "Calculator",
            "C:\\Program Files\\WindowsApps\\CalculatorApp.exe",
            aumid="Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
            size=(320, 500),
            min_size=(320, 500),
            uia=_calculator_tree,
        ),
        FakeAppSpec(
            "Visual Studio Code",
            "C:\\Users\\Owner\\AppData\\Local\\Programs\\Microsoft VS Code\\Code.exe",
            size=(1400, 900),
        ),
        FakeAppSpec(
            "Visual Studio 2022",
            "C:\\Program Files\\Microsoft Visual Studio\\"
            "2022\\Community\\Common7\\IDE\\devenv.exe",
            size=(1500, 950),
        ),
        FakeAppSpec(
            "Microsoft Edge",
            "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
            single_window=False,
        ),
        FakeAppSpec(
            "File Explorer",
            "C:\\Windows\\explorer.exe",
            size=(1000, 650),
            title="Home",
            single_window=False,
        ),
        FakeAppSpec(
            "Settings",
            "C:\\Windows\\ImmersiveControlPanel\\SystemSettings.exe",
            aumid="windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows."
            "immersivecontrolpanel",
            size=(1000, 700),
            uia=_settings_tree,
        ),
    ]


def standard_monitors() -> list[Monitor]:
    laptop = Monitor(
        0,
        1,
        "Built-in Display",
        Rect(0, 0, 1920, 1200),
        Rect(0, 0, 1920, 1152),
        internal=True,
        primary=True,
        scale=1.5,
    )
    external = Monitor(
        1,
        2,
        "DELL U2720Q",
        Rect(1920, 0, 2560, 1440),
        Rect(1920, 0, 2560, 1392),
        scale=1.0,
    )
    return [laptop, external]


ShellHandler = Callable[[str, Optional[str], float], Optional[ShellResult]]


class FakeDesktop:
    """The simulated machine. All state is public so tests can assert on it."""

    def __init__(
        self,
        *,
        apps: Optional[list[FakeAppSpec]] = None,
        monitors: Optional[list[Monitor]] = None,
    ) -> None:
        self.time = EPOCH
        self.monitors: list[Monitor] = monitors or standard_monitors()
        self.installed: dict[str, FakeAppSpec] = {
            a.name: a for a in (apps if apps is not None else standard_apps())
        }
        self.windows: dict[int, FakeWindow] = {}
        self.zorder: list[int] = []  # front first
        self.focus: Optional[int] = None
        self.processes: dict[int, FakeAppSpec] = {}
        self._next_handle, self._next_pid = 0x10010, 4100
        self.fs = VirtualFS(clock=lambda: self.time)
        self.volume, self.muted, self.has_audio = 40, False, True
        self.brightness, self.brightness_supported = 70, True
        self.toggles: dict[str, bool] = {
            "wifi": True,
            "bluetooth": True,
            "dark_mode": False,
        }
        self.clipboard: Optional[str] = None
        self.media: list[FakeMediaSession] = []
        self.notifications: list[tuple[str, str]] = []
        self.opened_uris: list[str] = []
        self.typed: list[tuple[Optional[int], str]] = []
        self.chords: list[str] = []
        self.clicks: list[tuple[int, int, str, int]] = []
        self.invoked: list[str] = []
        self.power_log: list[str] = []
        self.locked = False
        self.shell_handlers: list[ShellHandler] = []
        self.shell_log: list[tuple[str, Optional[str]]] = []
        self.calc_state: dict[int, dict[str, object]] = {}
        self.default_browser = "Microsoft Edge"
        self.web_results: dict[str, list[SearchResult]] = {}  # query -> results
        self._sleepers: list[tuple[float, asyncio.Future[None]]] = []

    # -- clock -----------------------------------------------------------------

    def now(self) -> datetime:
        return EPOCH_LOCAL + timedelta(seconds=self.time - EPOCH)

    async def sleep(self, seconds: float) -> None:
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._sleepers.append((self.time + seconds, fut))
        await fut

    async def advance(self, seconds: float) -> None:
        """Move the clock forward and run everything that became due."""
        self.time += seconds
        due = [(t, f) for t, f in self._sleepers if t <= self.time]
        self._sleepers = [(t, f) for t, f in self._sleepers if t > self.time]
        for _, fut in sorted(due, key=lambda x: x[0]):
            if not fut.done():
                fut.set_result(None)
        for _ in range(10):
            await asyncio.sleep(0)

    # -- apps and windows ----------------------------------------------------------

    @property
    def primary(self) -> Monitor:
        return next((m for m in self.monitors if m.primary), self.monitors[0])

    def running(self, name: str) -> list[FakeWindow]:
        return [
            self.windows[h] for h in self.zorder if self.windows[h].spec.name == name
        ]

    def launch(self, name: str, *, title: str = "") -> FakeWindow:
        spec = self.installed[name]
        existing = self.running(name)
        if existing and spec.single_window:
            self.activate(existing[0].handle)
            return existing[0]
        pid = existing[0].pid if existing else self._new_pid(spec)
        offset = 32 * (len(self.windows) % 8)
        work = self.primary.work
        base = center_rect(work, *spec.size)
        rect = Rect(base.x + offset, base.y + offset, base.width, base.height)
        self._next_handle += 4
        win = FakeWindow(
            self._next_handle,
            spec,
            pid,
            title or spec.title or spec.name,
            rect,
            uia=spec.uia() if spec.uia else None,
        )
        self.windows[win.handle] = win
        self.zorder.insert(0, win.handle)
        self.focus = win.handle
        return win

    def _new_pid(self, spec: FakeAppSpec) -> int:
        self._next_pid += 4
        self.processes[self._next_pid] = spec
        return self._next_pid

    def work_area_for(self, rect: Rect) -> Rect:
        return monitor_for_rect(self.monitors, rect).work

    def move(self, handle: int, rect: Rect) -> None:
        win = self.windows[handle]
        if win.state is not WindowState.NORMAL:
            self.set_state(handle, WindowState.NORMAL)
        w = max(rect.width, win.spec.min_size[0])
        h = max(rect.height, win.spec.min_size[1])
        win.rect = Rect(rect.x, rect.y, w, h)
        win.normal_rect = win.rect

    def set_state(self, handle: int, state: WindowState) -> None:
        win = self.windows[handle]
        if state is win.state:
            return
        if state is WindowState.MAXIMIZED:
            if win.state is WindowState.NORMAL:
                win.normal_rect = win.rect
            restore = win.normal_rect or win.rect
            win.rect = self.work_area_for(restore)
            win.state = state
            self.activate(handle)
        elif state is WindowState.MINIMIZED:
            if win.state is WindowState.NORMAL:
                win.normal_rect = win.rect
            win.restore_maximized = win.state is WindowState.MAXIMIZED
            win.rect = win.normal_rect or win.rect
            win.state = state
            if self.focus == handle:
                self.focus = next(
                    (
                        h
                        for h in self.zorder
                        if h != handle
                        and self.windows[h].state is not WindowState.MINIMIZED
                    ),
                    None,
                )
        else:
            win.rect = win.normal_rect or win.rect
            win.state = state
            win.restore_maximized = False

    def activate(self, handle: int) -> None:
        win = self.windows[handle]
        if win.state is WindowState.MINIMIZED:
            self.set_state(
                handle,
                WindowState.MAXIMIZED if win.restore_maximized else WindowState.NORMAL,
            )
        self.zorder.remove(handle)
        self.zorder.insert(0, handle)
        self.focus = handle

    def close(self, handle: int) -> None:
        win = self.windows[handle]
        if win.spec.confirm_close_when_dirty and win.dirty:
            return  # the app shows "Save changes?" and stays open
        del self.windows[handle]
        self.zorder.remove(handle)
        self.calc_state.pop(handle, None)
        if not any(w.pid == win.pid for w in self.windows.values()):
            self.processes.pop(win.pid, None)
        if self.focus == handle:
            self.focus = next(
                (
                    h
                    for h in self.zorder
                    if self.windows[h].state is not WindowState.MINIMIZED
                ),
                None,
            )

    def window_at(self, x: int, y: int) -> Optional[FakeWindow]:
        for h in self.zorder:
            win = self.windows[h]
            if win.state is not WindowState.MINIMIZED and win.rect.contains(x, y):
                return win
        return None

    # -- media helpers -----------------------------------------------------------------

    def play_music(self, app: str, tracks: list[tuple[str, str]]) -> FakeMediaSession:
        session = FakeMediaSession(app, tracks, 0, "playing")
        self.media.insert(0, session)
        return session

    async def search(self, query: str, limit: int) -> list[SearchResult]:
        """Scripted web search: ``web_results[query.lower()]``."""
        return list(self.web_results.get(" ".join(query.lower().split()), []))[:limit]

    def run_shell(
        self, command: str, cwd: Optional[str], timeout: float
    ) -> ShellResult:
        self.shell_log.append((command, cwd))
        for handler in self.shell_handlers:
            out = handler(command, cwd, timeout)
            if out is not None:
                return out
        words = command.strip().split(None, 1)
        verb = words[0].lower() if words else ""
        rest = words[1] if len(words) > 1 else ""
        if verb in ("echo", "write-output"):
            return ShellResult(0, rest.strip("'\"") + "\n", "")
        if verb == "start-sleep":
            secs = float(rest.split()[-1]) if rest else 0.0
            if secs > timeout:
                return ShellResult(None, "", "", timed_out=True)
            return ShellResult(0, "", "")
        msg = (
            f"{words[0] if words else ''} : The term '{words[0] if words else ''}' is "
            "not recognized as the name of a cmdlet, function, script file, or "
            "operable program."
        )
        return ShellResult(1, "", msg)


__all__ = [
    "EPOCH",
    "FakeAppSpec",
    "FakeDesktop",
    "FakeMediaSession",
    "FakeWindow",
    "UiaNode",
    "standard_apps",
    "standard_monitors",
]
