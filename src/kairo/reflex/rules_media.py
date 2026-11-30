"""Grammar rules: media playback, volume and brightness."""

from __future__ import annotations

import re

from kairo.reflex.grammar import Ctx, Parse, Step
from kairo.reflex.text import Utterance

# --------------------------------------------------------------------------- media

_MEDIA: dict[str, str] = {}
for _cmd, _phrases in (
    (
        "play",
        (
            "play",
            "resume",
            "resume it",
            "resume music",
            "resume the music",
            "resume the song",
            "resume the video",
            "resume playback",
            "unpause",
            "unpause it",
            "continue playing",
            "play music",
            "play the music",
            "play some music",
            "play something",
            "play songs",
            "play some songs",
            "start the music",
            "start music",
            "resume spotify",
            "play spotify",
        ),
    ),
    (
        "pause",
        (
            "pause",
            "pause it",
            "pause music",
            "pause the music",
            "pause the song",
            "pause the video",
            "pause this",
            "pause this song",
            "pause this video",
            "pause playback",
            "pause spotify",
            "pause youtube",
            "stop the music",
            "stop music",
            "stop the song",
            "stop playing",
            "stop playback",
            "stop the video",
            "hold the music",
        ),
    ),
    (
        "next",
        (
            "next",
            "next song",
            "next track",
            "skip",
            "skip it",
            "skip this",
            "skip this song",
            "skip song",
            "skip the song",
            "skip track",
            "skip this track",
            "play the next song",
            "play next song",
            "next one",
            "change the song",
            "change song",
            "next video",
        ),
    ),
    (
        "previous",
        (
            "previous",
            "previous song",
            "previous track",
            "last song",
            "go back a song",
            "play the previous song",
            "play previous song",
            "previous one",
            "go to the previous song",
            "back one song",
        ),
    ),
    ("toggle", ("play pause", "toggle play", "toggle playback")),
):
    for _p in _phrases:
        _MEDIA[_p] = _cmd
_MEDIA_REPLY = {
    "play": "Playing.",
    "pause": "Paused.",
    "next": "Next track.",
    "previous": "Previous track.",
    "toggle": "Okay.",
}

_PLAY = re.compile(
    r"^play\s+(?P<q>.+?)(?:\s+(?:on|in|using|from|with|through)\s+"
    r"(?P<svc>spotify|youtube music|youtube|you tube|yt))?$"
)
_PLAY_NEG = re.compile(
    r"\b(?:game|games|chess|checkers|cards|poker|ludo|sudoku|quiz|trivia|riddles?|"
    r"pretend|role|along|with me|with us|with you|devil'?s advocate|catch|tag|"
    r"hide and seek|cricket|football|basketball|tennis|questions|rock paper|"
    r"tic tac toe|truth or dare|prank|dumb|fair|safe|cool|hard to get|fool|victim|"
    r"nice|dead|back|recording|voice ?notes?|voicemail|message|messages|"
    r"the part|a part|a trick|tricks|a joke|a role|charades|antakshari|"
    r"against|online|multiplayer)\b"
)
_INSTRUMENT = re.compile(r"^(?:the |a )?(?:guitar|piano|drums|violin|flute|tabla)$")
_COMMAND_IN = re.compile(
    r"\b(?:and|then)\s+(?:open|close|set|turn|launch|start|mute|put|move|snap|"
    r"switch|lock|minimi[sz]e|maximi[sz]e|show|go|take|increase|decrease|volume)\b"
)
_SERVICE = {
    "spotify": "spotify",
    "youtube": "youtube",
    "you tube": "youtube",
    "yt": "youtube",
    "youtube music": "youtube",
}


def _title(text: str) -> str:
    return " ".join(
        w if w in ("by", "of", "the", "a", "and", "on") and i else w[:1].upper() + w[1:]
        for i, w in enumerate(text.split())
    )


def rule_media(u: Utterance, ctx: Ctx) -> Parse | None:
    cmd = _MEDIA.get(u.text)
    if cmd:
        return Parse(
            "media.control",
            [Step("media.control", {"command": cmd})],
            _MEDIA_REPLY[cmd],
            {"command": cmd},
            deixis_ok=True,
        )
    m = _PLAY.match(u.text)
    if not m:
        return None
    q = m.group("q").strip()
    if (
        _PLAY_NEG.search(q)
        or _INSTRUMENT.match(q)
        or _COMMAND_IN.search(q)
        or len(q.split()) > 10
        or q in ("it", "something", "anything", "music", "songs")
        or q.startswith(("with ", "for ", "around ", "a game", "games "))
    ):
        return None
    service = _SERVICE.get(m.group("svc") or "", "auto")
    q = re.sub(r"^(?:the song|song|the track|track)\s+", "", q)
    q = re.sub(r"\s+(?:song|track)$", "", q) if len(q.split()) > 1 else q
    by = re.match(r"^(?P<song>.+?)\s+by\s+(?P<artist>.+)$", q)
    if by:
        query = f"{by.group('song')} {by.group('artist')}"
        shown = f"{_title(by.group('song'))} by {_title(by.group('artist'))}"
    else:
        query, shown = q, _title(q)
    if not query.strip():
        return None
    args = {"query": query, "service": service}
    where = {"spotify": " on Spotify", "youtube": " on YouTube"}.get(service, "")
    return Parse(
        "media.play", [Step("media.play", args)], f"Playing {shown}{where}.", dict(args)
    )


# ---------------------------------------------------------------- volume/brightness

_N = r"(?P<n>\d{1,3})(?:\s*%|\s+percent)?"
_BY = rf"(?:\s+(?:by\s+{_N}|(?P<amt>a bit|a little|a little bit|a lot|slightly|more)))?"


def _level_rules(noun: str) -> tuple[re.Pattern[str], ...]:
    return (
        re.compile(
            rf"^(?:(?:set|change|turn|put|make|adjust|bring|keep)\s+)?(?:the\s+|my\s+)?"
            rf"(?:system\s+|computer\s+|pc\s+|screen\s+|display\s+|speaker\s+)?"
            rf"(?:{noun})(?:\s+level)?\s+(?:to\s+|at\s+|on\s+)?{_N}$"
        ),
        re.compile(
            rf"^(?:(?:turn|bring|put)\s+)?(?:the\s+)?(?:screen\s+)?(?:{noun})\s+"
            rf"(?P<dir>up|down)\s+to\s+{_N}$"
        ),
    )


_VOL_NOUN = r"volume|sound|audio"
_BRI_NOUN = r"brightness"
_VOL_LEVEL = _level_rules(_VOL_NOUN)
_BRI_LEVEL = _level_rules(_BRI_NOUN)


def _delta_rules(noun: str, up: str, down: str) -> tuple[re.Pattern[str], ...]:
    return (
        re.compile(
            rf"^(?:(?:turn|crank|bring|put)\s+)?(?:the\s+)?(?:screen\s+)?(?:{noun})\s+"
            rf"(?P<dir>up|down){_BY}$"
        ),
        re.compile(
            rf"^(?:turn|crank|bring)\s+(?P<dir>up|down)\s+(?:the\s+)?(?:screen\s+)?"
            rf"(?:{noun}){_BY}$"
        ),
        re.compile(
            rf"^(?P<verb>{up}|{down})\s+(?:the\s+)?(?:screen\s+|system\s+)?"
            rf"(?:{noun}){_BY}$"
        ),
    )


_VOL_DELTA = _delta_rules(
    _VOL_NOUN, "increase|raise|boost|up", "decrease|lower|reduce|drop|cut|down"
)
_BRI_DELTA = _delta_rules(
    _BRI_NOUN, "increase|raise|boost|up", "decrease|lower|reduce|drop|dim|cut|down"
)
_UP_VERBS = frozenset("increase raise boost up".split())

_VOL_WORDS = {
    "louder": 10,
    "a bit louder": 5,
    "a little louder": 5,
    "little louder": 5,
    "make it louder": 10,
    "much louder": 20,
    "turn it up": 10,
    "turn it up a bit": 5,
    "quieter": -10,
    "a bit quieter": -5,
    "a little quieter": -5,
    "softer": -10,
    "make it quieter": -10,
    "make it softer": -10,
    "much quieter": -20,
    "turn it down": -10,
    "turn it down a bit": -5,
    "lower": -10,
}
_VOL_MUTE = {
    "mute": True,
    "mute it": True,
    "mute the sound": True,
    "mute sound": True,
    "mute the volume": True,
    "mute volume": True,
    "mute audio": True,
    "mute the audio": True,
    "mute the speakers": True,
    "mute the computer": True,
    "mute the pc": True,
    "mute everything": True,
    "silence": True,
    "unmute": False,
    "unmute it": False,
    "unmute the sound": False,
    "unmute sound": False,
    "unmute the volume": False,
    "unmute volume": False,
    "unmute audio": False,
    "sound on": False,
    "turn the sound back on": False,
    "turn on the sound": False,
    "turn the sound on": False,
}
_MAX_RE = re.compile(
    r"^(?:(?:set|turn|put)\s+)?(?:the\s+)?(?P<noun>volume|sound|brightness)\s+"
    r"(?:to\s+|at\s+|all the way\s+)?(?P<lvl>max|maximum|full|100|min|minimum|zero|"
    r"0|up all the way|down all the way|lowest|highest)$|"
    r"^(?P<lvl2>max|maximum|full|min|minimum|zero|lowest|highest)\s+"
    r"(?P<noun2>volume|sound|brightness)$|"
    r"^turn (?:the\s+)?(?P<noun3>volume|sound|brightness) all the way "
    r"(?P<dir3>up|down)$"
)
_BRI_WORDS = {
    "brighter": 10,
    "make it brighter": 10,
    "make the screen brighter": 10,
    "a bit brighter": 5,
    "screen brighter": 10,
    "dimmer": -10,
    "dim the screen": -10,
    "make the screen dimmer": -10,
    "make the screen darker": -10,
    "dim screen": -10,
    "a bit dimmer": -5,
    "dim the display": -10,
}


def _amount(m: re.Match[str]) -> int:
    if m.groupdict().get("n"):
        return int(m.group("n"))
    amt = m.groupdict().get("amt") or ""
    return (
        20
        if amt == "a lot"
        else 5
        if amt in ("a bit", "a little", "a little bit", "slightly")
        else 10
    )


def _level(tool: str, noun: str, level: int) -> Parse | None:
    if not 0 <= level <= 100:
        return None
    return Parse(
        tool, [Step(tool, {"level": level})], f"{noun} {level}.", {"level": level}
    )


def _delta(tool: str, noun: str, delta: int) -> Parse:
    word = "up" if delta > 0 else "down"
    return Parse(
        tool,
        [Step(tool, {"delta": delta})],
        f"{noun} {word}.",
        {"delta": delta},
        deixis_ok=True,
    )


def rule_volume_brightness(u: Utterance, ctx: Ctx) -> Parse | None:
    t = u.num
    if u.text in _VOL_WORDS:
        return _delta("system.volume", "Volume", _VOL_WORDS[u.text])
    if u.text in _VOL_MUTE:
        mute = _VOL_MUTE[u.text]
        return Parse(
            "system.volume",
            [Step("system.volume", {"mute": mute})],
            "Muted." if mute else "Unmuted.",
            {"mute": mute},
            deixis_ok=True,
        )
    if u.text in _BRI_WORDS:
        return _delta("system.brightness", "Brightness", _BRI_WORDS[u.text])
    m = _MAX_RE.match(t)
    if m:
        noun = m.group("noun") or m.group("noun2") or m.group("noun3")
        lvl = m.group("lvl") or m.group("lvl2") or ""
        top = lvl in ("max", "maximum", "full", "100", "up all the way", "highest") or (
            m.group("dir3") == "up"
        )
        tool, name = (
            ("system.brightness", "Brightness")
            if noun == "brightness"
            else ("system.volume", "Volume")
        )
        return _level(tool, name, 100 if top else 0)
    for rules, tool, name in (
        (_VOL_LEVEL, "system.volume", "Volume"),
        (_BRI_LEVEL, "system.brightness", "Brightness"),
    ):
        for r in rules:
            m = r.match(t)
            if m:
                return _level(tool, name, int(m.group("n")))
    for rules, tool, name in (
        (_VOL_DELTA, "system.volume", "Volume"),
        (_BRI_DELTA, "system.brightness", "Brightness"),
    ):
        for r in rules:
            m = r.match(t)
            if m:
                d = m.groupdict()
                up = d.get("dir") == "up" or d.get("verb") in _UP_VERBS
                amount = _amount(m)
                if not 0 < amount <= 100:
                    return None
                return _delta(tool, name, amount if up else -amount)
    return None


__all__ = ["rule_media", "rule_volume_brightness"]
