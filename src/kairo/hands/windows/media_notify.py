"""Media sessions (WinRT GSMTC, media-key fallback) and toast notifications
(WinRT, PowerShell fallback)."""

from __future__ import annotations

import asyncio
import base64
import re
from typing import Any, Optional
from xml.sax.saxutils import escape

from kairo.hands.api import ErrorCode, HandsError, MediaInfo
from kairo.hands.keys import Chord
from kairo.hands.windows.shell import run_powershell

# Unpackaged apps need a registered AppUserModelID to show toasts; Windows
# PowerShell's is always registered.
TOAST_AUMID = (
    "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"
)
_STATUS = {3: "stopped", 4: "playing", 5: "paused"}
_MEDIA_KEYS = {
    "play": "playpause",
    "pause": "playpause",
    "toggle": "playpause",
    "next": "nexttrack",
    "previous": "prevtrack",
    "stop": "stop",
}
_WINRT_METHODS = {
    "play": "try_play_async",
    "pause": "try_pause_async",
    "toggle": "try_toggle_play_pause_async",
    "next": "try_skip_next_async",
    "previous": "try_skip_previous_async",
    "stop": "try_stop_async",
}


def toast_xml(title: str, body: str) -> str:
    """ToastGeneric XML with both texts escaped (line breaks normalized)."""
    title, body = (t.replace("\r\n", "\n").replace("\r", "\n") for t in (title, body))
    texts = f"<text>{escape(title)}</text>"
    if body:
        texts += f"<text>{escape(body)}</text>"
    return (
        '<toast><visual><binding template="ToastGeneric">'
        f"{texts}</binding></visual></toast>"
    )


def toast_script(xml: str, aumid: str = TOAST_AUMID) -> str:
    """PowerShell that shows ``xml`` as a toast; the XML travels as Base64."""
    b64 = base64.b64encode(xml.encode("utf-8")).decode("ascii")
    return (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications,"
        " ContentType = WindowsRuntime] > $null; "
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument,"
        " ContentType = WindowsRuntime] > $null; "
        f"$x = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}')); "
        "$d = New-Object Windows.Data.Xml.Dom.XmlDocument; $d.LoadXml($x); "
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        f"'{aumid}').Show([Windows.UI.Notifications.ToastNotification]::new($d))"
    )


def app_from_aumid(aumid: str) -> str:
    """``SpotifyAB.SpotifyMusic_x!Spotify`` -> Spotify, ``chrome.exe`` -> chrome."""
    name = aumid.rsplit("!", 1)[-1] if "!" in aumid else aumid
    name = re.sub(r"\.exe$", "", name.rsplit("\\", 1)[-1], flags=re.I)
    return name


class WinRTMedia:
    """``MediaControl`` over the system media transport controls."""

    def __init__(self, keys: Any) -> None:
        self._keys = keys  # an InputDevice, for the media-key fallback

    async def _session(self) -> Any:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )

        manager = await Manager.request_async()
        return manager.get_current_session()

    async def _info(self) -> Optional[MediaInfo]:
        session = await self._session()
        if session is None:
            return None
        props = await session.try_get_media_properties_async()
        status = int(session.get_playback_info().playback_status)
        return MediaInfo(
            title=props.title or "",
            artist=props.artist or "",
            album=props.album_title or "",
            app=app_from_aumid(session.source_app_user_model_id or ""),
            status=_STATUS.get(status, "unknown"),
        )

    async def _command(self, command: str) -> bool:
        session = await self._session()
        if session is None:
            return False
        return bool(await getattr(session, _WINRT_METHODS[command])())

    def info(self) -> Optional[MediaInfo]:
        try:
            return asyncio.run(self._info())
        except ImportError:
            return None  # no WinRT projection: nothing to read

    def command(self, command: str) -> None:
        if command not in _WINRT_METHODS:
            raise HandsError(ErrorCode.BAD_ARGS, f"Unknown media command {command}.")
        try:
            if asyncio.run(self._command(command)):
                return
        except ImportError:
            pass
        self._keys.press_chords([Chord((), _MEDIA_KEYS[command])])


class WindowsToasts:
    """``Notifier``: WinRT toast, PowerShell fallback."""

    def toast(self, title: str, body: str) -> None:
        xml = toast_xml(title, body)
        try:
            from winrt.windows.data.xml.dom import XmlDocument
            from winrt.windows.ui.notifications import (
                ToastNotification,
                ToastNotificationManager,
            )
        except ImportError:
            res = run_powershell(toast_script(xml), timeout=20)
            if res.exit_code != 0:
                raise HandsError(
                    ErrorCode.FAILED,
                    "Windows didn't show the notification.",
                    detail=res.stderr[:200],
                )
            return
        doc = XmlDocument()
        doc.load_xml(xml)
        create = getattr(
            ToastNotificationManager,
            "create_toast_notifier_with_id",
            getattr(ToastNotificationManager, "create_toast_notifier", None),
        )
        if create is None:
            raise HandsError(ErrorCode.UNAVAILABLE, "Toasts aren't available.")
        create(TOAST_AUMID).show(ToastNotification(doc))


__all__ = [
    "TOAST_AUMID",
    "WinRTMedia",
    "WindowsToasts",
    "app_from_aumid",
    "toast_script",
    "toast_xml",
]
