"""``system.*``: volume, brightness, toggles, power, lock, screenshots, info."""

from __future__ import annotations

import ntpath
import posixpath
from typing import Any, Optional

from kairo.assistant.contracts import ActionResult
from kairo.hands.api import ErrorCode, HandsError, Rect
from kairo.hands.geometry import parse_rect
from kairo.hands.providers.base import (
    Provider,
    arg_bool,
    arg_number,
    arg_str,
    bad,
    fail,
    ok,
    tool,
    undoer,
)
from kairo.hands.providers.files import os_errors

SETTINGS = {
    "wifi": "wifi",
    "wi-fi": "wifi",
    "wireless": "wifi",
    "bluetooth": "bluetooth",
    "bt": "bluetooth",
    "dark_mode": "dark_mode",
    "dark": "dark_mode",
    "darkmode": "dark_mode",
    "dark_theme": "dark_mode",
    "night_light": "night_light",
    "nightlight": "night_light",
    "blue_light": "night_light",
    "focus": "focus",
    "focus_assist": "focus",
    "do_not_disturb": "focus",
    "dnd": "focus",
    "airplane": "airplane",
    "airplane_mode": "airplane",
    "flight_mode": "airplane",
}
LABELS = {
    "wifi": "Wi-Fi",
    "bluetooth": "Bluetooth",
    "dark_mode": "Dark mode",
    "night_light": "Night light",
    "focus": "Focus",
    "airplane": "Airplane mode",
}
POWER = {
    "lock": "Locking the PC.",
    "sleep": "Going to sleep.",
    "signout": "Signing out.",
    "restart": "Restarting.",
    "shutdown": "Shutting down.",
}
_POWER_ALIASES = {
    "sign_out": "signout",
    "logoff": "signout",
    "logout": "signout",
    "reboot": "restart",
    "shut_down": "shutdown",
    "power_off": "shutdown",
    "suspend": "sleep",
}
INFO_KINDS = (
    "battery",
    "time",
    "date",
    "cpu",
    "memory",
    "disk",
    "network",
    "uptime",
    "os",
)


def _key(text: str) -> str:
    return "_".join(text.strip().lower().replace("-", " ").split())


def format_info(what: str, d: dict[str, Any]) -> str:
    if what == "battery":
        if not d.get("present", True):
            return "This PC has no battery."
        plug = ", charging" if d.get("plugged") else ""
        return f"Battery {d['percent']:.0f}%{plug}."
    if what == "cpu":
        return f"CPU at {d['percent']:.0f}%."
    if what == "memory":
        return (
            f"Memory {d['percent']:.0f}% used "
            f"({d['used_gb']:.1f} of {d['total_gb']:.1f} GB)."
        )
    if what == "disk":
        drive = f"{d['drive']} " if d.get("drive") else ""
        return f"Disk {drive}{d['free_gb']:.0f} GB free of {d['total_gb']:.0f} GB."
    if what == "network":
        if not d.get("connected"):
            return "You're offline."
        name = f" to {d['name']}" if d.get("name") else ""
        return f"Connected{name}."
    if what == "uptime":
        mins = int(d["seconds"]) // 60
        h, m = divmod(mins, 60)
        return (
            f"Up for {h} hour{'s' if h != 1 else ''} {m} minute{'s' if m != 1 else ''}."
        )
    if what == "os":
        return f"{d.get('name', 'Windows')} {d.get('version', '')}".strip() + "."
    return str(d)


class SystemProvider(Provider):
    group = "system"

    # -- volume ----------------------------------------------------------------

    @tool("system.volume")
    async def volume(self, args: dict[str, Any]) -> ActionResult:
        audio = self.ctx.backend.audio
        level = arg_number(args, "level", lo=0, hi=100)
        delta = arg_number(args, "delta", lo=-100, hi=100, signed=True)
        mute = arg_bool(args, "mute")
        before = await self.ctx.call(audio.get)
        if level is None and delta is None and mute is None:
            state = "muted" if before.muted else f"{before.level}%"
            return ok(
                f"Volume is {state}.",
                output={"level": before.level, "muted": before.muted},
            )
        target = before.level
        if level is not None:
            target = int(round(level))
        elif delta is not None:
            target = max(0, min(100, before.level + int(round(delta))))
        if level is not None or delta is not None:
            await self.ctx.call(audio.set_level, target)
        if mute is not None:
            want_mute = mute
        elif (level is not None and level > 0) or (delta is not None and delta > 0):
            want_mute = False  # like the volume keys: raising the volume unmutes
        else:
            want_mute = before.muted
        if want_mute != before.muted:
            await self.ctx.call(audio.set_muted, want_mute)
        after = await self.ctx.call(audio.get)
        verified = after.level == target and after.muted == want_mute
        msg = "Muted." if want_mute else f"Volume {after.level}%."
        if mute is False and level is None and delta is None:
            msg = f"Unmuted, volume {after.level}%."
        return ok(
            msg,
            output={"level": after.level, "muted": after.muted},
            undo=self.token(
                "system.volume",
                {"level": before.level, "muted": before.muted},
                f"volume back to {before.level}%",
            ),
            verified=verified,
        )

    @undoer("system.volume")
    async def undo_volume(self, data: dict[str, Any]) -> ActionResult:
        audio = self.ctx.backend.audio
        level, muted = int(data["level"]), bool(data["muted"])
        await self.ctx.call(audio.set_level, level)
        await self.ctx.call(audio.set_muted, muted)
        after = await self.ctx.call(audio.get)
        return ok(
            f"Volume back to {level}%{' (muted)' if muted else ''}.",
            verified=after.level == level and after.muted == muted,
        )

    # -- brightness --------------------------------------------------------------

    @tool("system.brightness")
    async def brightness(self, args: dict[str, Any]) -> ActionResult:
        display = self.ctx.backend.display
        level = arg_number(args, "level", lo=0, hi=100)
        delta = arg_number(args, "delta", lo=-100, hi=100, signed=True)
        before = await self.ctx.call(display.get_brightness)
        if level is None and delta is None:
            return ok(f"Brightness is {before}%.", output={"level": before})
        target = (
            int(round(level))
            if level is not None
            else max(0, min(100, before + int(round(delta or 0))))
        )
        await self.ctx.call(display.set_brightness, target)
        after = await self.ctx.call(display.get_brightness)
        return ok(
            f"Brightness {after}%.",
            output={"level": after},
            undo=self.token(
                "system.brightness", {"level": before}, f"brightness back to {before}%"
            ),
            verified=abs(after - target) <= 1,
        )

    @undoer("system.brightness")
    async def undo_brightness(self, data: dict[str, Any]) -> ActionResult:
        display = self.ctx.backend.display
        level = int(data["level"])
        await self.ctx.call(display.set_brightness, level)
        after = await self.ctx.call(display.get_brightness)
        return ok(f"Brightness back to {level}%.", verified=abs(after - level) <= 1)

    # -- toggles ---------------------------------------------------------------------

    async def _unsupported(self, setting: str, exc: HandsError) -> ActionResult:
        uri = exc.data.get("settings_uri") or await self.ctx.call(
            self.ctx.backend.toggles.settings_uri, setting
        )
        if uri:
            await self.ctx.call(self.ctx.backend.launcher.open_uri, uri)
            label = LABELS[setting].lower()
            msg = f"I can't switch {label} directly, so I opened its settings."
        else:
            msg = f"I can't switch {LABELS[setting].lower()} on this PC."
        return fail(ErrorCode.NOT_SUPPORTED, msg, output={"settings_uri": uri})

    @tool("system.toggle")
    async def toggle(self, args: dict[str, Any]) -> ActionResult:
        raw = _key(arg_str(args, "setting"))
        invert = raw in ("light_mode", "light", "light_theme")
        setting = "dark_mode" if invert else SETTINGS.get(raw)
        if setting is None:
            raise bad(
                "I can switch Wi-Fi, Bluetooth, dark mode, night light, focus "
                "or airplane mode."
            )
        state = (arg_str(args, "state", required=False) or "toggle").lower()
        if state not in ("on", "off", "toggle", "true", "false"):
            raise bad("Say on, off or toggle.")
        toggles = self.ctx.backend.toggles
        try:
            before = await self.ctx.call(toggles.get, setting)
            if state == "toggle":
                want = not before
            else:
                want = state in ("on", "true")
                want = (not want) if invert else want
            if want != before:
                await self.ctx.call(toggles.set, setting, want)
            after = await self.ctx.call(toggles.get, setting)
        except HandsError as exc:
            if exc.code is ErrorCode.NOT_SUPPORTED:
                return await self._unsupported(setting, exc)
            raise
        label = LABELS[setting]
        msg = (
            f"{label} {'on' if after else 'off'}."
            if want != before
            else (f"{label} is already {'on' if after else 'off'}.")
        )
        return ok(
            msg,
            output={"setting": setting, "on": after},
            undo=self.token(
                "system.toggle",
                {"setting": setting, "on": before},
                f"{label} back {'on' if before else 'off'}",
            ),
            verified=after == want,
        )

    @undoer("system.toggle")
    async def undo_toggle(self, data: dict[str, Any]) -> ActionResult:
        setting, on = str(data["setting"]), bool(data["on"])
        toggles = self.ctx.backend.toggles
        await self.ctx.call(toggles.set, setting, on)
        after = await self.ctx.call(toggles.get, setting)
        return ok(
            f"{LABELS.get(setting, setting)} back {'on' if on else 'off'}.",
            verified=after == on,
        )

    # -- power -----------------------------------------------------------------------

    @tool("system.power")
    async def power(self, args: dict[str, Any]) -> ActionResult:
        raw = _key(arg_str(args, "action"))
        action = _POWER_ALIASES.get(raw, raw)
        if action not in POWER:
            raise bad("Use lock, sleep, signout, restart or shutdown.")
        power = self.ctx.backend.power
        if action == "lock":
            await self.ctx.call(power.lock)
        else:
            await self.ctx.call(power.power, action)
        return ok(POWER[action], output={"action": action})

    @tool("system.lock")
    async def lock(self, args: dict[str, Any]) -> ActionResult:
        await self.ctx.call(self.ctx.backend.power.lock)
        return ok(POWER["lock"])

    # -- screenshot --------------------------------------------------------------------

    @tool("system.screenshot")
    async def screenshot(self, args: dict[str, Any]) -> ActionResult:
        target = (arg_str(args, "target", required=False) or "screen").lower()
        rect: Optional[Rect] = None
        if target == "window":
            wm = self.ctx.backend.windows
            handle = await self.ctx.call(wm.foreground)
            win = await self.ctx.call(wm.get_window, handle) if handle else None
            if win is None:
                raise HandsError(ErrorCode.NO_WINDOW, "No window is active to capture.")
            rect = win.rect
        elif target == "region":
            if args.get("region") is None:
                raise bad("Which region? Give x, y, width and height.")
            try:
                rect = parse_rect(args["region"])
            except ValueError as exc:
                raise bad(str(exc)) from None
        elif target != "screen":
            raise bad("Use screen, window or region.")
        png = await self.ctx.call(self.ctx.backend.capture.capture, rect)
        fs = self.ctx.backend.fs
        mod = ntpath if fs.flavor == "windows" else posixpath
        folder = (await self.ctx.call(fs.known_folders)).get(
            "screenshots"
        ) or await self.ctx.call(fs.home)
        name = self.ctx.now().strftime("Kairo %Y-%m-%d %H%M%S.png")
        path = mod.join(folder, name)
        with os_errors(path):
            await self.ctx.call(fs.mkdirs, folder)
            await self.ctx.call(fs.write_bytes, path, png)
        st = await self.ctx.call(fs.stat, path)
        return ok(
            f"Saved a screenshot to {mod.basename(folder)}.",
            output={
                "path": path,
                "bytes": len(png),
                "rect": rect.as_list() if rect else None,
            },
            verified=bool(st and st.size == len(png)),
        )

    # -- info ---------------------------------------------------------------

    @tool("system.info")
    async def info(self, args: dict[str, Any]) -> ActionResult:
        what = _key(arg_str(args, "what", required=False) or "time")
        what = {
            "ram": "memory",
            "storage": "disk",
            "wifi": "network",
            "internet": "network",
            "power": "battery",
            "processor": "cpu",
            "version": "os",
            "day": "date",
            "clock": "time",
        }.get(what, what)
        if what not in INFO_KINDS:
            raise bad(
                "Ask about battery, time, date, CPU, memory, disk, network, "
                "uptime or OS."
            )
        now = self.ctx.now()
        if what == "time":
            text = now.strftime("%I:%M %p").lstrip("0")
            return ok(f"It's {text}.", output={"time": now.strftime("%H:%M:%S")})
        if what == "date":
            text = f"{now:%A}, {now:%B} {now.day}, {now.year}"
            return ok(f"It's {text}.", output={"date": now.date().isoformat()})
        data = await self.ctx.call(self.ctx.backend.info.info, what)
        return ok(format_info(what, data), output=data)


__all__ = ["SystemProvider", "format_info"]
