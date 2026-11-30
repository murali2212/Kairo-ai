"""Grammar rules: toggles, power, screenshots, timers/alarms and system info."""

from __future__ import annotations

import re

from kairo.reflex.grammar import Ctx, Parse, Step
from kairo.reflex.numbers import describe_duration, parse_clock, parse_duration
from kairo.reflex.text import Utterance

# ---------------------------------------------------------------------- toggles

_SETTINGS = {
    "wifi": "wifi",
    "wi-fi": "wifi",
    "wi fi": "wifi",
    "why fi": "wifi",
    "wireless": "wifi",
    "bluetooth": "bluetooth",
    "blue tooth": "bluetooth",
    "dark mode": "dark_mode",
    "dark theme": "dark_mode",
    "night light": "night_light",
    "night shift": "night_light",
    "blue light filter": "night_light",
    "night lite": "night_light",
    "do not disturb": "focus",
    "dnd": "focus",
    "focus mode": "focus",
    "focus assist": "focus",
    "focus": "focus",
    "quiet hours": "focus",
    "airplane mode": "airplane",
    "aeroplane mode": "airplane",
    "flight mode": "airplane",
    "plane mode": "airplane",
    "light mode": "light_mode",
    "light theme": "light_mode",
}
_SET_RE = "|".join(sorted((re.escape(k) for k in _SETTINGS), key=len, reverse=True))
_ON = r"on|off"
_TOGGLE_RES = (
    re.compile(rf"^(?P<s>{_ON})\s+(?:the\s+|my\s+)?(?P<k>{_SET_RE})$"),
    re.compile(
        rf"^(?:turn|switch|put|set)\s+(?P<s>{_ON})\s+(?:the\s+|my\s+)?(?P<k>{_SET_RE})$"
    ),
    re.compile(
        rf"^(?:turn|switch|put|set)\s+(?:the\s+|my\s+)?(?P<k>{_SET_RE})\s+(?P<s>{_ON})$"
    ),
    re.compile(rf"^(?:the\s+)?(?P<k>{_SET_RE})\s+(?P<s>{_ON})$"),
    re.compile(
        rf"^(?P<v>enable|disable|activate|deactivate|start|stop|end|toggle|connect to|"
        rf"connect|disconnect from|disconnect)\s+(?:the\s+|my\s+)?(?P<k>{_SET_RE})$"
    ),
    re.compile(
        r"^(?:switch|change|go|turn|put it)\s+(?:to|into|on to|over to|in)\s+"
        r"(?P<k>dark mode|dark theme|light mode|light theme)$"
    ),
    re.compile(
        r"^(?P<k>dark mode|light mode|do not disturb|airplane mode|"
        r"aeroplane mode|flight mode|night light)$"
    ),
)
_VERB_STATE = {
    "enable": "on",
    "activate": "on",
    "start": "on",
    "connect to": "on",
    "connect": "on",
    "disable": "off",
    "deactivate": "off",
    "stop": "off",
    "end": "off",
    "disconnect from": "off",
    "disconnect": "off",
    "toggle": "toggle",
}
_SETTING_NAMES = {
    "wifi": "Wi-Fi",
    "bluetooth": "Bluetooth",
    "dark_mode": "Dark mode",
    "night_light": "Night light",
    "focus": "Do not disturb",
    "airplane": "Airplane mode",
}


def rule_toggle(u: Utterance, ctx: Ctx) -> Parse | None:
    for r in _TOGGLE_RES:
        m = r.match(u.text)
        if not m:
            continue
        d = m.groupdict()
        setting = _SETTINGS[d["k"]]
        if d.get("s"):
            state = d["s"]
        elif d.get("v"):
            state = _VERB_STATE[d["v"]]
        else:
            state = "on"
        if setting in ("wifi", "bluetooth") and not (d.get("s") or d.get("v")):
            return None
        if d.get("v", "").startswith(("connect", "disconnect")) and setting != "wifi":
            return None
        if setting == "light_mode":
            setting = "dark_mode"
            state = {"on": "off", "off": "on"}.get(state, state)
        name = _SETTING_NAMES[setting]
        reply = f"{name} {state}." if state != "toggle" else f"Toggled {name.lower()}."
        args = {"setting": setting, "state": state}
        return Parse("system.toggle", [Step("system.toggle", args)], reply, dict(args))
    return None


# ------------------------------------------------------------- power/screenshot

_DEVICE = (
    r"(?:the\s+|my\s+|this\s+)?(?:pc|computer|laptop|system|machine|device|windows)"
)
_POWER_RES = (
    (
        "lock",
        re.compile(
            rf"^(?:lock|lock up|lock down)(?:\s+{_DEVICE}|\s+(?:the\s+|my\s+)?"
            r"screen)?$"
        ),
    ),
    (
        "sleep",
        re.compile(
            rf"^(?:put\s+{_DEVICE}\s+to\s+sleep|sleep\s+{_DEVICE}|"
            rf"{_DEVICE}\s+(?:go\s+)?to\s+sleep)$"
        ),
    ),
    ("restart", re.compile(rf"^(?:restart|reboot)\s+{_DEVICE}$")),
    (
        "shutdown",
        re.compile(
            rf"^(?:shut\s*down|turn\s+off|power\s+off|switch\s+off)\s+"
            rf"{_DEVICE}$"
        ),
    ),
    (
        "signout",
        re.compile(
            r"^(?:sign out|sign me out|log out|log me out|log off|"
            r"sign out of windows|log out of windows)$"
        ),
    ),
)
_SCREENSHOT = re.compile(
    r"^(?:(?:take|grab|capture|get|snap)\s+(?:a\s+|me\s+a\s+)?)?"
    r"(?:screenshot|screen shot|screen grab|screengrab)(?:\s+(?:of\s+)?(?P<what>"
    r"(?:the|this|my|current|active|the current|the active)\s+window|"
    r"(?:the|my|whole|the whole|full|entire|the entire)"
    r"\s+screen|a\s+(?:region|part|portion|section|area)(?:\s+of the screen)?))?$"
    r"|^(?:capture|print)\s+(?:the\s+|my\s+)?screen$"
    r"|^(?:snip|take a snip|snip a region|snip part of the screen)$"
)


def rule_power(u: Utterance, ctx: Ctx) -> Parse | None:
    t = u.text
    for action, regex in _POWER_RES:
        if regex.match(t):
            if action == "lock":
                return Parse("system.lock", [Step("system.lock")], "Locking the PC.")
            replies = {
                "sleep": "Putting the PC to sleep.",
                "restart": "Restarting the PC.",
                "shutdown": "Shutting down the PC.",
                "signout": "Signing out.",
            }
            return Parse(
                "system.power",
                [Step("system.power", {"action": action})],
                replies[action],
                {"action": action},
                compoundable=False,
            )
    m = _SCREENSHOT.match(t)
    if m:
        what = m.groupdict().get("what") or ""
        if t.startswith("snip") or "region" in what or what.startswith("a "):
            target = "region"
        elif what.endswith("window"):
            target = "window"
        else:
            target = "screen"
        return Parse(
            "system.screenshot",
            [Step("system.screenshot", {"target": target})],
            "Screenshot taken." if target != "region" else "Select a region.",
            {"target": target},
            deixis_ok=True,
        )
    return None


# ------------------------------------------------------------------- timers

_DUR = r"(?P<dur>(?:\d+(?:\.\d+)?|an?|half an?|a couple of|quarter of an)\s.+?)"
_TIMER_RES = (
    re.compile(
        rf"^(?:(?:set|start|put|create|make)\s+)?(?:a\s+|an\s+|the\s+|one\s+)?"
        rf"(?:timer|countdown)\s+(?:for\s+|of\s+)?{_DUR}$"
    ),
    re.compile(
        r"^(?:(?:set|start|put|create|make|give me)\s+)?(?:a\s+|an\s+)?"
        r"(?P<n>\d+(?:\.\d+)?)"
        r"\s*(?:-\s*)?(?P<u>second|sec|minute|min|hour|hr)s?\s+(?:timer|countdown)$"
    ),
)
_REMIND_RES = (
    re.compile(
        rf"^remind me\s+(?:in|after)\s+{_DUR}\s+(?:to|that|about)\s+(?P<label>.+)$"
    ),
    re.compile(rf"^remind me\s+(?:to|about)\s+(?P<label>.+?)\s+(?:in|after)\s+{_DUR}$"),
    re.compile(rf"^in\s+{_DUR}\s+remind me\s+(?:to|about)\s+(?P<label>.+)$"),
    re.compile(
        rf"^(?:set\s+)?(?:a\s+)?reminder\s+(?:in|for)\s+{_DUR}\s+(?:to|for|about)\s+"
        r"(?P<label>.+)$"
    ),
)
_CLOCK = (
    r"(?P<clock>\d{1,2}(?:[:.\s]\d{2})?(?:\s*(?:am|pm|a m|p m|o'clock|in the morning|"
)
_CLOCK += r"in the evening|at night|in the afternoon|tonight))?|noon|midnight|12 noon)"
_ALARM_RES = (
    re.compile(
        rf"^(?:(?:set|create|make|put)\s+)?(?:an\s+|a\s+|my\s+)?alarm\s+(?:for\s+|at\s+)"
        rf"{_CLOCK}$"
    ),
    re.compile(rf"^wake me(?: up)?\s+(?:at|by)\s+{_CLOCK}$"),
    re.compile(rf"^remind me\s+at\s+{_CLOCK}\s+(?:to|about)\s+(?P<label>.+)$"),
    re.compile(rf"^remind me\s+(?:to|about)\s+(?P<label>.+?)\s+at\s+{_CLOCK}$"),
)
_WAKE_IN = re.compile(rf"^wake me(?: up)?\s+in\s+{_DUR}$")
_BAD_LABEL = re.compile(
    r"\b(?:tomorrow|tonight|next|every|on (?:monday|tuesday|"
    r"wednesday|thursday|friday|saturday|sunday)|when|if)\b"
)


def _timer(seconds: int, label: str, reply: str) -> Parse:
    args: dict[str, object] = {"seconds": seconds}
    if label:
        args["label"] = label
    return Parse("timer.set", [Step("timer.set", args)], reply, dict(args))


def rule_timer(u: Utterance, ctx: Ctx) -> Parse | None:
    t = u.num
    for r in _TIMER_RES:
        m = r.match(t)
        if not m:
            continue
        if m.groupdict().get("dur"):
            secs = parse_duration(m.group("dur"))
        else:
            secs = parse_duration(f"{m.group('n')} {m.group('u')}s")
        if secs:
            return _timer(secs, "", f"Timer set for {describe_duration(secs)}.")
        return None
    for r in _REMIND_RES:
        m = r.match(t)
        if not m:
            continue
        secs = parse_duration(m.group("dur"))
        label = m.group("label").strip()
        if not secs or not label or _BAD_LABEL.search(label) or len(label.split()) > 12:
            return None
        return _timer(
            secs,
            label,
            f"Okay, I'll remind you to {label} in {describe_duration(secs)}.",
        )
    m = _WAKE_IN.match(t)
    if m:
        secs = parse_duration(m.group("dur"))
        if secs:
            return _timer(
                secs, "Wake up", f"Okay, I'll wake you in {describe_duration(secs)}."
            )
        return None
    for r in _ALARM_RES:
        m = r.match(t)
        if not m:
            continue
        now = ctx.now()
        hit = parse_clock(m.group("clock"), now)
        if not hit:
            return None
        when, shown = hit
        label = (m.groupdict().get("label") or "").strip()
        if label and (_BAD_LABEL.search(label) or len(label.split()) > 12):
            return None
        secs = int((when - now).total_seconds())
        if label:
            return _timer(secs, label, f"Okay, I'll remind you to {label} at {shown}.")
        return _timer(secs, f"Alarm {shown}", f"Alarm set for {shown}.")
    return None


# ------------------------------------------------------------------- info

_INFO: dict[str, str] = {}
for _what, _phrases in (
    (
        "time",
        (
            "what time is it",
            "what's the time",
            "whats the time",
            "what is the time",
            "time",
            "tell me the time",
            "current time",
            "what's the time now",
            "what is the time now",
            "what's the time right now",
            "do you know the time",
            "what time is it now",
            "what time is it right now",
            "tell me time",
            "time now",
            "the time",
            "what's the current time",
            "what is the current time",
            "check the time",
        ),
    ),
    (
        "date",
        (
            "what's the date",
            "whats the date",
            "what is the date",
            "what is today's date",
            "what's today's date",
            "today's date",
            "todays date",
            "what day is it",
            "what day is today",
            "date today",
            "what's the date today",
            "what is the date today",
            "which day is today",
            "what's today",
            "what is today",
            "date",
            "the date",
            "tell me the date",
            "what day is it today",
            "today's day",
        ),
    ),
    (
        "battery",
        (
            "battery",
            "battery level",
            "battery percentage",
            "how much battery",
            "how much battery do i have",
            "how much battery is left",
            "how much battery left",
            "what's my battery",
            "what's my battery at",
            "what's my battery level",
            "what is my battery level",
            "check battery",
            "check the battery",
            "battery status",
            "how much charge do i have",
            "how much charge is left",
            "how much charge left",
            "battery left",
            "how's my battery",
            "what is the battery percentage",
        ),
    ),
    (
        "disk",
        (
            "how much storage do i have",
            "how much storage is left",
            "how much storage left",
            "how much storage is free",
            "how much space do i have",
            "how much space is left",
            "how much disk space do i have",
            "how much disk space is left",
            "how much free space do i have",
            "disk space",
            "free space",
            "storage left",
            "check storage",
            "check disk space",
            "how full is my disk",
            "how full is my drive",
            "how full is my c drive",
            "how much storage",
            "storage space",
        ),
    ),
    (
        "memory",
        (
            "how much ram am i using",
            "how much ram is free",
            "how much memory am i using",
            "memory usage",
            "ram usage",
            "how much ram is being used",
            "how much memory is free",
            "check memory usage",
        ),
    ),
    (
        "cpu",
        (
            "cpu usage",
            "what's my cpu usage",
            "what is my cpu usage",
            "check cpu usage",
            "how busy is my cpu",
            "processor usage",
        ),
    ),
    (
        "network",
        (
            "am i connected to the internet",
            "am i online",
            "am i connected to wifi",
            "what's my ip",
            "what's my ip address",
            "what is my ip address",
            "network status",
            "check my internet connection",
            "is my internet working",
        ),
    ),
):
    for _p in _phrases:
        _INFO[_p] = _what


def rule_info(u: Utterance, ctx: Ctx) -> Parse | None:
    what = _INFO.get(u.text)
    if what is None:
        return None
    return Parse(
        "system.info",
        [Step("system.info", {"what": what})],
        "",
        {"what": what},
        compoundable=False,
        deixis_ok=True,
    )


__all__ = [
    "rule_info",
    "rule_power",
    "rule_timer",
    "rule_toggle",
]
