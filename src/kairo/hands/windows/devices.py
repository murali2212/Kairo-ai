"""Audio (Core Audio via pycaw), brightness, toggles, power and screenshots.

Every third-party import is lazy. Settings without a reliable public API
(night light, Focus/Do Not Disturb, airplane mode) raise NOT_SUPPORTED with
the ``ms-settings:`` page so the provider can open it instead.
"""

from __future__ import annotations

import asyncio
import ctypes
import re
import subprocess
import sys
from typing import Any, Optional

from kairo.hands.api import (
    AudioState,
    ErrorCode,
    HandsError,
    Rect,
    not_supported,
)
from kairo.hands.settings import SETTINGS_URIS
from kairo.hands.windows.shell import CREATE_NO_WINDOW, run_powershell

PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
RADIO_KINDS = {"wifi": 1, "bluetooth": 2}  # Windows.Devices.Radios.RadioKind
RADIO_ON, RADIO_OFF, RADIO_ALLOWED = 1, 2, 1


def com_init() -> None:
    """Initialize COM on this worker thread (idempotent)."""
    try:
        import pythoncom

        pythoncom.CoInitialize()
    except ImportError:
        try:
            import comtypes

            comtypes.CoInitialize()
        except (ImportError, OSError):
            pass
    except Exception:  # RPC_E_CHANGED_MODE: already initialized differently
        pass


class CoreAudio:
    """``Audio`` for the default playback device."""

    def _endpoint(self) -> Any:
        com_init()
        try:
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        except ImportError as exc:
            raise HandsError(
                ErrorCode.UNAVAILABLE, "Volume control (pycaw) isn't installed."
            ) from exc
        try:
            device = AudioUtilities.GetSpeakers()
            endpoint = getattr(device, "EndpointVolume", None)  # pycaw >= 2024
            if endpoint is None:
                from comtypes import CLSCTX_ALL

                iface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                endpoint = iface.QueryInterface(IAudioEndpointVolume)
            return endpoint
        except Exception as exc:
            raise HandsError(
                ErrorCode.NO_DEVICE,
                "There's no speaker or headphones.",
                detail=repr(exc)[:200],
            ) from exc

    def get(self) -> AudioState:
        ev = self._endpoint()
        level = round(float(ev.GetMasterVolumeLevelScalar()) * 100)
        return AudioState(level, bool(ev.GetMute()))

    def set_level(self, level: int) -> None:
        self._endpoint().SetMasterVolumeLevelScalar(max(0, min(100, level)) / 100, None)

    def set_muted(self, muted: bool) -> None:
        self._endpoint().SetMute(1 if muted else 0, None)


class Brightness:
    """``Display`` via screen_brightness_control, else WMI (laptop panels)."""

    def get_brightness(self) -> int:
        try:
            import screen_brightness_control as sbc
        except ImportError:
            out = run_powershell(
                "(Get-CimInstance -Namespace root/WMI -ClassName "
                "WmiMonitorBrightness | Select-Object -First 1).CurrentBrightness",
                timeout=15,
            )
            if out.exit_code == 0 and out.stdout.strip().isdigit():
                return int(out.stdout.strip())
            raise self._unsupported() from None
        try:
            values = sbc.get_brightness(display=0)
        except Exception as exc:
            raise self._unsupported() from exc
        return int(values[0] if isinstance(values, list) else values)

    def set_brightness(self, level: int) -> None:
        level = max(0, min(100, int(level)))
        try:
            import screen_brightness_control as sbc
        except ImportError:
            out = run_powershell(
                "$m = Get-CimInstance -Namespace root/WMI -ClassName "
                "WmiMonitorBrightnessMethods | Select-Object -First 1; "
                "Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness "
                f"-Arguments @{{Timeout=1; Brightness=[byte]{level}}} | Out-Null",
                timeout=15,
            )
            if out.exit_code != 0:
                raise self._unsupported() from None
            return
        try:
            sbc.set_brightness(level, display=0)
        except Exception as exc:
            raise self._unsupported() from exc

    @staticmethod
    def _unsupported() -> HandsError:
        return not_supported(
            "This screen's brightness can't be changed by apps.",
            settings_uri="ms-settings:display",
        )


def parse_netsh_interfaces(text: str) -> list[dict[str, str]]:
    """Rows of ``netsh interface show interface`` (English locale)."""
    rows = []
    for line in (text or "").splitlines():
        m = re.match(r"\s*(Enabled|Disabled)\s+(\S+)\s+(\S+)\s+(.+?)\s*$", line)
        if m:
            rows.append(
                {
                    "admin": m.group(1),
                    "state": m.group(2),
                    "type": m.group(3),
                    "name": m.group(4),
                }
            )
    return rows


def _is_wifi(name: str) -> bool:
    return bool(re.search(r"wi-?fi|wireless|wlan", name, re.I))


class WindowsToggles:
    """``Toggles``: dark mode (registry), Wi-Fi/Bluetooth (WinRT Radios,
    netsh fallback for Wi-Fi)."""

    def settings_uri(self, setting: str) -> str:
        if setting == "focus" and sys.platform == "win32":
            if sys.getwindowsversion().build < 22000:  # type: ignore[attr-defined]
                return "ms-settings:quiethours"
        return SETTINGS_URIS.get(setting, "ms-settings:")

    def get(self, setting: str) -> bool:
        if setting == "dark_mode":
            return self._dark_get()
        if setting in RADIO_KINDS:
            return self._radio(setting, None)
        raise not_supported(
            f"{setting} has no reliable switch for apps.",
            settings_uri=self.settings_uri(setting),
        )

    def set(self, setting: str, on: bool) -> None:
        if setting == "dark_mode":
            self._dark_set(on)
        elif setting in RADIO_KINDS:
            self._radio(setting, on)
        else:
            self.get(setting)

    # -- dark mode -------------------------------------------------------------

    def _dark_get(self) -> bool:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE) as key:
            try:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            except FileNotFoundError:
                return False  # Windows' default is light
        return int(value) == 0

    def _dark_set(self, dark: bool) -> None:
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, PERSONALIZE, 0, winreg.KEY_SET_VALUE
        ) as key:
            for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
                winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 0 if dark else 1)
        result = ctypes.c_size_t()
        ctypes.windll.user32.SendMessageTimeoutW(  # type: ignore[attr-defined]
            0xFFFF, 0x001A, 0, "ImmersiveColorSet", 0x0002, 1000, ctypes.byref(result)
        )

    # -- radios ------------------------------------------------------------------

    def _radio(self, setting: str, on: Optional[bool]) -> bool:
        try:
            return asyncio.run(self._winrt_radio(RADIO_KINDS[setting], on))
        except ImportError:
            if setting == "wifi":
                return self._netsh_wifi(on)
            raise not_supported(
                "Bluetooth control needs the WinRT radio package.",
                settings_uri=self.settings_uri(setting),
            ) from None

    async def _winrt_radio(self, kind: int, on: Optional[bool]) -> bool:
        from winrt.windows.devices.radios import Radio, RadioState

        await Radio.request_access_async()
        radios = [r for r in await Radio.get_radios_async() if int(r.kind) == kind]
        if not radios:
            raise HandsError(ErrorCode.NO_DEVICE, "This PC doesn't have that radio.")
        if on is None:
            return any(int(r.state) == RADIO_ON for r in radios)
        target = RadioState.ON if on else RadioState.OFF
        for radio in radios:
            status = await radio.set_state_async(target)
            if int(status) != RADIO_ALLOWED:
                raise HandsError(
                    ErrorCode.PERMISSION_DENIED,
                    "Windows didn't allow changing that radio.",
                    detail=f"RadioAccessStatus={int(status)}",
                )
        return on

    def _netsh_wifi(self, on: Optional[bool]) -> bool:
        def run(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["netsh", *args],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=CREATE_NO_WINDOW,
            )

        rows = [
            r
            for r in parse_netsh_interfaces(
                run("interface", "show", "interface").stdout
            )
            if _is_wifi(r["name"])
        ]
        if not rows:
            raise HandsError(ErrorCode.NO_DEVICE, "I can't find a Wi-Fi adapter.")
        if on is None:
            return rows[0]["admin"] == "Enabled"
        res = run(
            "interface",
            "set",
            "interface",
            f"name={rows[0]['name']}",
            f"admin={'enabled' if on else 'disabled'}",
        )
        if res.returncode != 0:
            raise not_supported(
                "Switching Wi-Fi this way needs admin rights.",
                settings_uri=self.settings_uri("wifi"),
            )
        return on


class WindowsPower:
    def lock(self) -> None:
        if not ctypes.windll.user32.LockWorkStation():  # type: ignore[attr-defined]
            raise HandsError(ErrorCode.FAILED, "Windows didn't lock.")

    def power(self, action: str) -> None:
        if action == "sleep":
            ctypes.windll.powrprof.SetSuspendState(False, True, False)  # type: ignore[attr-defined]
            return
        flag = {"signout": "/l", "restart": "/r", "shutdown": "/s"}.get(action)
        if flag is None:
            raise HandsError(ErrorCode.BAD_ARGS, f"Unknown power action {action}.")
        argv = ["shutdown.exe", flag] + ([] if flag == "/l" else ["/t", "0"])
        subprocess.Popen(argv, creationflags=CREATE_NO_WINDOW)


class MssCapture:
    """``ScreenCapture`` via mss (PNG bytes)."""

    def capture(self, rect: Optional[Rect]) -> bytes:
        try:
            import mss
            import mss.tools
        except ImportError as exc:
            raise HandsError(
                ErrorCode.UNAVAILABLE, "Screenshots need the mss package."
            ) from exc
        with mss.mss() as sct:
            area = (
                sct.monitors[0]
                if rect is None
                else {
                    "left": rect.x,
                    "top": rect.y,
                    "width": rect.width,
                    "height": rect.height,
                }
            )
            shot = sct.grab(area)
            return mss.tools.to_png(shot.rgb, shot.size)


__all__ = [
    "Brightness",
    "CoreAudio",
    "MssCapture",
    "WindowsPower",
    "WindowsToggles",
    "com_init",
    "parse_netsh_interfaces",
]
