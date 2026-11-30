"""``media.*``: transport control, search-and-play, now playing."""

from __future__ import annotations

from typing import Any, Optional

from kairo.assistant.contracts import ActionResult
from kairo.hands.api import ErrorCode, HandsError, MediaInfo
from kairo.hands.providers.base import Provider, arg_str, bad, ok, tool
from kairo.hands.urls import spotify_search_uri, youtube_search_url

COMMANDS = {
    "play": "play",
    "resume": "play",
    "pause": "pause",
    "stop": "stop",
    "toggle": "toggle",
    "playpause": "toggle",
    "play/pause": "toggle",
    "next": "next",
    "skip": "next",
    "forward": "next",
    "previous": "previous",
    "prev": "previous",
    "back": "previous",
}
_SAID = {
    "play": "Playing.",
    "pause": "Paused.",
    "stop": "Stopped.",
    "toggle": "Done.",
    "next": "Skipped.",
    "previous": "Going back.",
}


def describe(info: MediaInfo) -> str:
    text = info.title
    if info.artist:
        text += f" by {info.artist}"
    if info.app:
        text += f" on {info.app}"
    return text


class MediaProvider(Provider):
    group = "media"

    async def _info(self) -> Optional[MediaInfo]:
        return await self.ctx.call(self.ctx.backend.media.info)

    @tool("media.control")
    async def control(self, args: dict[str, Any]) -> ActionResult:
        raw = arg_str(args, "command").lower().replace(" ", "")
        command = COMMANDS.get(raw)
        if command is None:
            raise bad("Use play, pause, toggle, next or previous.")
        before = await self._info()
        await self.ctx.call(self.ctx.backend.media.command, command)
        after = await self._info()
        verified: Optional[bool] = None
        if after is not None:
            if command == "play":
                verified = after.status == "playing"
            elif command in ("pause", "stop"):
                verified = after.status in ("paused", "stopped")
            elif command == "toggle" and before is not None:
                verified = after.status != before.status
            elif command in ("next", "previous") and before is not None:
                verified = after.title != before.title or None
        message = _SAID[command]
        if command in ("next", "previous", "play") and after is not None:
            message = f"{message[:-1]}: {describe(after)}."
        return ok(message, output={"command": command}, verified=verified)

    @tool("media.play")
    async def play(self, args: dict[str, Any]) -> ActionResult:
        query = arg_str(args, "query")
        if len(query) > 300:
            raise bad("That's too long to search for.")
        service = (arg_str(args, "service", required=False) or "auto").lower()
        if service not in ("auto", "spotify", "youtube"):
            raise bad("Use spotify, youtube or auto.")
        spotify = self.ctx.apps.lookup("spotify").match
        if service == "auto":
            service = "spotify" if spotify is not None else "youtube"
        if service == "spotify":
            if spotify is None:
                raise HandsError(
                    ErrorCode.APP_NOT_INSTALLED, "Spotify isn't installed."
                )
            uri = spotify_search_uri(query)
            where = "Spotify"
        else:
            uri = youtube_search_url(query)
            where = "YouTube"
        await self.ctx.call(self.ctx.backend.launcher.open_uri, uri)
        return ok(
            f"Searching {where} for {query}.",
            output={"service": service, "uri": uri},
        )

    @tool("media.now_playing")
    async def now_playing(self, args: dict[str, Any]) -> ActionResult:
        info = await self._info()
        if info is None or not info.title:
            return ok("Nothing is playing.", output=None)
        state = "" if info.status == "playing" else f" ({info.status})"
        return ok(
            f"{describe(info)}{state}.",
            output={
                "title": info.title,
                "artist": info.artist,
                "album": info.album,
                "app": info.app,
                "status": info.status,
            },
        )


__all__ = ["MediaProvider"]
