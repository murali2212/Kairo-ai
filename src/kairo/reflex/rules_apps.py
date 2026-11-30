"""Grammar rules: apps, sites, folders, windows, hotkeys and the Kairo dashboard."""

from __future__ import annotations

import re

from kairo.reflex.apps import clean_slot, resolve_folder, resolve_site
from kairo.reflex.grammar import ACTIVE_WORDS, Ctx, Parse, Step, target_app
from kairo.reflex.text import Utterance, has_deixis

_POS_MAP = {
    "left": "left",
    "right": "right",
    "top": "top",
    "bottom": "bottom",
    "center": "center",
    "centre": "center",
    "middle": "center",
    "full screen": "full",
    "fullscreen": "full",
    "full": "full",
    "whole screen": "full",
    "left third": "left-third",
    "right third": "right-third",
    "middle third": "center-third",
    "center third": "center-third",
    "top left": "top-left",
    "top right": "top-right",
    "bottom left": "bottom-left",
    "bottom right": "bottom-right",
}
_POS_WORDS = "|".join(sorted((re.escape(k) for k in _POS_MAP), key=len, reverse=True))
POS = (
    rf"(?:(?:on|to|at|in|into)\s+)?(?:the\s+|my\s+)?(?P<pos>{_POS_WORDS})"
    r"(?:\s+(?:side|half|part|corner|portion))?"
    r"(?:\s+(?:of|on)\s+(?:the\s+|my\s+)?(?:screen|monitor|display))?"
)
_MON_MAP = {
    "other": "other",
    "next": "other",
    "second": "2",
    "2nd": "2",
    "2": "2",
    "two": "2",
    "first": "1",
    "1": "1",
    "one": "1",
    "primary": "1",
    "main": "1",
    "external": "external",
    "big": "external",
    "bigger": "external",
    "laptop": "laptop",
    "laptop's": "laptop",
    "built in": "laptop",
    "builtin": "laptop",
}
MON = (
    r"(?:on|to|onto|in|of)\s+(?:the\s+|my\s+)?(?:"
    r"(?P<mon>other|next|second|2nd|first|primary|main|external|big|bigger|laptop|"
    r"laptop's|built in|builtin)\s*(?:monitor|screen|display)|"
    r"(?:monitor|screen|display)\s+(?P<monnum>1|2|one|two)|"
    r"(?P<lap>laptop)|(?P<ext>monitor|external))"
)

_PLACE = re.compile(
    r"^(?:(?:put|move|snap|place|throw|send|drag|shift|keep|push|dock|bring|make)\s+)?"
    rf"(?P<app>.+?)\s+{POS}(?:\s+{MON})?$"
)
_PLACE_ACTIVE = re.compile(
    rf"^(?:put|move|snap|place|throw|send|shift|dock|push|drag)\s+{POS}(?:\s+{MON})?$"
)
_TO_MONITOR = re.compile(
    r"^(?:move|put|send|throw|shift|take|drag|push|bring)\s+(?P<app>.+?)\s+"
    rf"(?:over\s+|back\s+)?{MON}$"
)
_FULL_ACTIVE = re.compile(
    r"^(?:go |make it |make this |make this window |make the window |make it go )?"
    r"full ?screen(?: mode)?$"
)
_FULL_APP = re.compile(r"^(?:go\s+)?full ?screen\s+(?P<app>.+)$")
_MAXIMIZE = re.compile(r"^(?:maximi[sz]e|enlarge)(?:\s+(?P<app>.+))?$")
_MINIMIZE = re.compile(r"^minimi[sz]e(?:\s+(?P<app>.+))?$")
_SHOW_DESKTOP = re.compile(
    r"^(?:show(?: me)?(?: the| my)? desktop|go to(?: the| my)? desktop|"
    r"minimi[sz]e (?:everything|all(?: the)?(?: windows| apps)?)|"
    r"hide (?:everything|all(?: the)? windows)|clear (?:the|my) desktop view)$"
)
_OPEN = re.compile(
    r"^(?:open(?: up)?|launch|start(?: up)?|run|fire up|bring up|pull up|load|"
    r"go to|goto|visit|take me to|switch to|switch over to|show me|show|"
    r"get me to|navigate to)\s+(?P<slot>.+)$"
)
_CLOSE = re.compile(
    r"^(?:close|quit|exit|kill|shut down|shut|terminate|end)\s+(?P<slot>.+)$"
)
_SITE_MARKER = re.compile(r"(?:\.\w{2,}\b|\bdot com\b|\bwebsite\b|\bsite\b|\bweb\b)")

_HOTKEYS: dict[str, tuple[str, str]] = {}
for _phrases, _keys, _reply in (
    (
        (
            "close this window",
            "close the window",
            "close current window",
            "close the current window",
            "close active window",
            "close the active window",
            "close window",
        ),
        "alt+f4",
        "Closing the window.",
    ),
    (
        (
            "close this tab",
            "close the tab",
            "close tab",
            "close current tab",
            "close the current tab",
        ),
        "ctrl+w",
        "Closing the tab.",
    ),
    (
        ("new tab", "open a new tab", "open new tab", "open a tab", "new browser tab"),
        "ctrl+t",
        "New tab.",
    ),
    (
        (
            "reopen the closed tab",
            "reopen closed tab",
            "reopen the last tab",
            "restore the closed tab",
            "reopen tab",
            "reopen the tab",
        ),
        "ctrl+shift+t",
        "Reopening the tab.",
    ),
    (("new window", "open a new window", "open new window"), "ctrl+n", "New window."),
    (
        (
            "refresh",
            "refresh the page",
            "refresh page",
            "refresh this page",
            "reload",
            "reload the page",
            "reload page",
            "reload this page",
        ),
        "f5",
        "Refreshing.",
    ),
    (
        (
            "switch windows",
            "switch window",
            "alt tab",
            "next window",
            "switch to the next window",
        ),
        "alt+tab",
        "Switching windows.",
    ),
    (("select all", "select everything"), "ctrl+a", "Selected all."),
    (
        ("copy", "copy the selection", "copy selection", "copy the selected text"),
        "ctrl+c",
        "Copied.",
    ),
    (("paste", "paste it", "paste here", "paste that"), "ctrl+v", "Pasted."),
    (
        ("save", "save it", "save the file", "save this file", "save file"),
        "ctrl+s",
        "Saved.",
    ),
    (("scroll down", "page down"), "pagedown", "Scrolling down."),
    (("scroll up", "page up"), "pageup", "Scrolling up."),
    (("zoom in",), "ctrl+plus", "Zooming in."),
    (("zoom out",), "ctrl+minus", "Zooming out."),
    (("reset zoom", "reset the zoom", "actual size"), "ctrl+0", "Zoom reset."),
    (
        ("open start menu", "open the start menu", "start menu", "show start menu"),
        "win",
        "Start menu.",
    ),
):
    for _phrase in _phrases:
        _HOTKEYS[_phrase] = (_keys, _reply)

_DASHBOARD = frozenset(
    {
        "open dashboard",
        "open the dashboard",
        "open your dashboard",
        "open kairo dashboard",
        "open the kairo dashboard",
        "show dashboard",
        "show the dashboard",
        "show me the dashboard",
        "show me your dashboard",
        "show your dashboard",
        "dashboard",
        "open kairo",
        "open the kairo app",
        "open settings",
        "open your settings",
        "open kairo settings",
        "open the settings",
        "show settings",
        "show your settings",
        "show me the settings",
        "open kairo's settings",
        "go to dashboard",
        "go to the dashboard",
        "go to settings",
        "open the dashboard please",
        "bring up the dashboard",
        "pull up the dashboard",
    }
)


def _monitor(m: re.Match[str]) -> str | None:
    d = m.groupdict()
    if d.get("mon"):
        return _MON_MAP[d["mon"]]
    if d.get("monnum"):
        return _MON_MAP[d["monnum"]]
    if d.get("lap"):
        return "laptop"
    if d.get("ext"):
        return "external"
    return None


def _place_args(app: str, pos: str | None, monitor: str | None) -> dict[str, str]:
    args = {"app": app, "position": pos or "full"}
    if monitor:
        args["monitor"] = monitor
    return args


_MON_NAMES = {
    "other": "the other screen",
    "laptop": "the laptop screen",
    "external": "the external monitor",
}


def _place_reply(app: str, args: dict[str, str], moved_only: bool) -> str:
    who = "The window" if app == "active" else app
    mon = args.get("monitor")
    screen = _MON_NAMES.get(mon or "", f"screen {mon}")
    if moved_only:
        return f"Moving {who.lower() if app == 'active' else who} to {screen}."
    pos = args["position"].replace("-", " ")
    where = "full screen" if pos == "full" else f"on the {pos}"
    if mon:
        where += f" of {screen}"
    return f"{who} {where}."


def rule_dashboard(u: Utterance, ctx: Ctx) -> Parse | None:
    if u.text in _DASHBOARD:
        return Parse(
            "ui.open_dashboard", [Step("ui.open_dashboard")], "Opening the dashboard."
        )
    return None


def rule_hotkey(u: Utterance, ctx: Ctx) -> Parse | None:
    hit = _HOTKEYS.get(u.text)
    if hit is None:
        return None
    keys, reply = hit
    return Parse(
        "input.hotkey",
        [Step("input.hotkey", {"keys": keys})],
        reply,
        {"keys": keys},
        deixis_ok=True,
    )


def rule_windows(u: Utterance, ctx: Ctx) -> Parse | None:
    t = u.text
    if _SHOW_DESKTOP.match(t):
        return Parse(
            "windows.show_desktop",
            [Step("windows.show_desktop")],
            "Showing the desktop.",
        )
    m = _FULL_ACTIVE.match(t)
    if m:
        app = (ctx.prev_app or "active") if "it" in t.split() else "active"
        return _place(app, "full", None)
    m = _FULL_APP.match(t)
    if m:
        app = target_app(m.group("app"), ctx)
        return _place(app, "full", None) if app else None
    for regex in (_MAXIMIZE, _MINIMIZE):
        m = regex.match(t)
        if m:
            slot = m.group("app") or "this"
            app = target_app(slot, ctx)
            if not app:
                return None
            tool = "windows.maximize" if regex is _MAXIMIZE else "windows.minimize"
            verb = "Maximized" if regex is _MAXIMIZE else "Minimized"
            who = "the window" if app == "active" else app
            return Parse(
                tool,
                [Step(tool, {"app": app})],
                f"{verb} {who}.",
                {"app": app},
                deixis_ok=True,
                app=None if app == "active" else app,
            )
    m = _PLACE_ACTIVE.match(t)
    if m:
        return _place("active", _POS_MAP[m.group("pos")], _monitor(m))
    m = _TO_MONITOR.match(t)
    if m:
        app = target_app(m.group("app"), ctx)
        if app:
            return _place(app, None, _monitor(m))
    m = _PLACE.match(t)
    if m:
        slot = m.group("app")
        app = target_app(slot, ctx)
        if app:
            return _place(app, _POS_MAP[m.group("pos")], _monitor(m))
    return None


def _place(app: str, pos: str | None, monitor: str | None) -> Parse:
    args = _place_args(app, pos, monitor)
    reply = _place_reply(app, args, moved_only=pos is None)
    return Parse(
        "windows.place",
        [Step("windows.place", args)],
        reply,
        dict(args),
        deixis_ok=True,
        app=None if app == "active" else app,
    )


def rule_open(u: Utterance, ctx: Ctx) -> Parse | None:
    m = _OPEN.match(u.text)
    if not m:
        return None
    slot = m.group("slot")
    if has_deixis(slot) or len(slot.split()) > 6:
        return None
    pm = re.match(rf"^(?P<app>.+?)\s+{POS}(?:\s+{MON})?$", slot)
    if pm and not _SITE_MARKER.search(pm.group("app")):
        app = ctx.apps.resolve(pm.group("app"))
        if app:
            placed = _place(app, _POS_MAP[pm.group("pos")], _monitor(pm))
            return Parse(
                "apps.open",
                [Step("apps.open", {"name": app}), *placed.steps],
                f"Opening {app}. {placed.reply}",
                {"name": app},
                app=app,
            )
    mm = re.match(rf"^(?P<app>.+?)\s+{MON}$", slot)
    if mm:
        app = ctx.apps.resolve(mm.group("app"))
        if app:
            placed = _place(app, None, _monitor(mm))
            return Parse(
                "apps.open",
                [Step("apps.open", {"name": app}), *placed.steps],
                f"Opening {app}. {placed.reply}",
                {"name": app},
                app=app,
            )
    return _open_target(slot, ctx)


def _open_target(slot: str, ctx: Ctx) -> Parse | None:
    explicit_site = bool(_SITE_MARKER.search(slot))
    if not explicit_site:
        app = ctx.apps.resolve(slot)
        if app:
            return Parse(
                "apps.open",
                [Step("apps.open", {"name": app})],
                f"Opening {app}.",
                {"name": app},
                app=app,
            )
        folder = resolve_folder(slot)
        if folder:
            return Parse(
                "files.open_folder",
                [Step("files.open_folder", {"name": folder})],
                f"Opening {folder}.",
                {"name": folder},
            )
    url = resolve_site(slot)
    if url:
        name = clean_slot(slot)
        name = name if "." in name else " ".join(w.capitalize() for w in name.split())
        return Parse(
            "web.open",
            [Step("web.open", {"url": url})],
            f"Opening {name}.",
            {"url": url},
        )
    return None


def rule_close(u: Utterance, ctx: Ctx) -> Parse | None:
    m = _CLOSE.match(u.text)
    if not m:
        return None
    slot = m.group("slot")
    if slot in ACTIVE_WORDS or has_deixis(slot):
        return None
    app = ctx.apps.resolve(slot)
    if not app:
        return None
    return Parse(
        "apps.close",
        [Step("apps.close", {"name": app})],
        f"Closing {app}.",
        {"name": app},
        app=app,
    )


__all__ = [
    "MON",
    "POS",
    "rule_close",
    "rule_dashboard",
    "rule_hotkey",
    "rule_open",
    "rule_windows",
]
