#!/usr/bin/env python3
"""Caption helpers for Kairo's captions-subtitles skill (CLI and importable).

* ``transcribe``: audio/video -> word timings (faster-whisper, local, offline
  after the first model download) -> SRT / VTT / ASS / words JSON.
* ``convert``: SRT/words JSON -> SRT, VTT or styled ASS ("karaoke" word
  highlight for short-form video).
* ``shift``: move every cue by N seconds.
* ``export-text`` / ``import-text``: numbered plain text for translation by the
  model, then merge the translation back onto the original timings.

Standard library only, except ``transcribe`` (needs ``faster-whisper`` and
``ffmpeg``).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence


class CaptionError(ValueError):
    """Bad caption input or a failed transcription."""


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    text: str


@dataclass
class Cue:
    start: float
    end: float
    text: str
    words: list[Word] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Time formats
# ---------------------------------------------------------------------------


def _split(seconds: float) -> tuple[int, int, int, int]:
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return h, m, s, ms


def srt_time(seconds: float) -> str:
    h, m, s, ms = _split(seconds)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def vtt_time(seconds: float) -> str:
    return srt_time(seconds).replace(",", ".")


def ass_time(seconds: float) -> str:
    cs_total = max(0, int(round(seconds * 100)))
    h, rem = divmod(cs_total, 360_000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


_TIME_RE = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})")


def parse_timestamp(text: str) -> float:
    m = _TIME_RE.fullmatch(text.strip())
    if not m:
        raise CaptionError(f"Bad timestamp {text!r}")
    h, mi, s, frac = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(s) + int(frac.ljust(3, "0")) / 1000


# ---------------------------------------------------------------------------
# SRT / VTT
# ---------------------------------------------------------------------------


def to_srt(cues: Iterable[Cue]) -> str:
    blocks = []
    for i, cue in enumerate(cues, start=1):
        text = cue.text.strip() or " "
        blocks.append(f"{i}\n{srt_time(cue.start)} --> {srt_time(cue.end)}\n{text}\n")
    return "\n".join(blocks)


def to_vtt(cues: Iterable[Cue]) -> str:
    body = "\n".join(
        f"{vtt_time(c.start)} --> {vtt_time(c.end)}\n{c.text.strip()}\n" for c in cues
    )
    return "WEBVTT\n\n" + body


def parse_srt(text: str) -> list[Cue]:
    """Parse SRT (or VTT cue blocks); tolerant of CRLF, BOM and missing indexes."""
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [ln for ln in block.split("\n")]
        idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if idx is None:
            continue  # WEBVTT header, NOTE blocks
        left, _, right = lines[idx].partition("-->")
        start = parse_timestamp(left)
        end = parse_timestamp(right.strip().split()[0])
        if end < start:
            raise CaptionError(f"Cue ends before it starts: {lines[idx]!r}")
        cues.append(Cue(start, end, "\n".join(lines[idx + 1 :]).strip()))
    return cues


def shift(cues: Sequence[Cue], seconds: float) -> list[Cue]:
    """Move every cue (and word) by ``seconds``; clamps at zero."""
    out = []
    for c in cues:
        words = [
            Word(max(0.0, w.start + seconds), max(0.0, w.end + seconds), w.text)
            for w in c.words
        ]
        out.append(
            Cue(max(0.0, c.start + seconds), max(0.0, c.end + seconds), c.text, words)
        )
    return out


# ---------------------------------------------------------------------------
# Grouping words into caption cues
# ---------------------------------------------------------------------------


def group_words(
    words: Sequence[Word],
    *,
    max_chars: int = 32,
    max_words: int = 6,
    max_duration: float = 3.0,
    max_gap: float = 0.6,
) -> list[Cue]:
    """Chunk word timings into short, readable cues for short-form video.

    A new cue starts when adding the next word would exceed ``max_chars`` or
    ``max_words``, the cue would last longer than ``max_duration``, there is a
    pause longer than ``max_gap``, or the previous word ended a sentence.
    """
    cues: list[Cue] = []
    current: list[Word] = []

    def flush() -> None:
        if current:
            text = " ".join(w.text.strip() for w in current)
            cues.append(Cue(current[0].start, current[-1].end, text, list(current)))
            current.clear()

    for word in words:
        token = word.text.strip()
        if not token:
            continue
        clean = Word(word.start, max(word.end, word.start), token)
        if current:
            text_len = len(" ".join(w.text for w in current)) + 1 + len(token)
            if (
                text_len > max_chars
                or len(current) >= max_words
                or clean.end - current[0].start > max_duration
                or clean.start - current[-1].end > max_gap
                or current[-1].text[-1] in ".?!"
            ):
                flush()
        current.append(clean)
    flush()
    return cues


# ---------------------------------------------------------------------------
# ASS (styled and karaoke)
# ---------------------------------------------------------------------------


def _ass_color(hex_rgb: str, alpha: int = 0) -> str:
    """``#RRGGBB`` -> ASS ``&HAABBGGRR``."""
    h = hex_rgb.lstrip("#")
    if len(h) != 6 or not all(c in "0123456789abcdefABCDEF" for c in h):
        raise CaptionError(f"Bad colour {hex_rgb!r}; use #RRGGBB")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


@dataclass(frozen=True)
class AssStyle:
    """Caption look. Defaults: big bold white text, black outline, low centre."""

    font: str = "Arial"
    size: int = 72
    color: str = "#FFFFFF"
    highlight: str = "#FFD400"  # karaoke: colour of the spoken word
    outline_color: str = "#000000"
    outline: float = 4.0
    shadow: float = 0.0
    bold: bool = True
    uppercase: bool = False
    alignment: int = 2  # numpad layout: 2 = bottom centre, 5 = middle centre
    margin_v: int = 380  # px from the bottom on a 1920-high canvas (safe zone)
    play_res: tuple[int, int] = (1080, 1920)


def _ass_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("{", "\\{")
        .replace("}", "\\}")
        .replace("\n", "\\N")
    )


def to_ass(
    cues: Sequence[Cue], style: AssStyle = AssStyle(), *, karaoke: bool = False
) -> str:
    """Render cues as an ASS script.

    With ``karaoke=True`` and word timings, each word fills with
    ``style.highlight`` as it is spoken (``\\kf`` tags), the TikTok/Reels look.
    """
    w, h = style.play_res
    primary = _ass_color(style.highlight if karaoke else style.color)
    secondary = _ass_color(style.color)
    header = "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            f"PlayResX: {w}",
            f"PlayResY: {h}",
            "WrapStyle: 0",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
            "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding",
            f"Style: Default,{style.font},{style.size},{primary},{secondary},"
            f"{_ass_color(style.outline_color)},&H80000000,{-1 if style.bold else 0},"
            f"0,0,0,100,100,0,0,1,{style.outline:g},{style.shadow:g},"
            f"{style.alignment},60,60,{style.margin_v},1",
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
            "Effect, Text",
        ]
    )
    lines = [header]
    for cue in cues:
        if karaoke and cue.words:
            parts = []
            cursor = cue.start
            for word in cue.words:
                gap_cs = int(round((word.start - cursor) * 100))
                if gap_cs > 0:
                    parts.append(f"{{\\k{gap_cs}}}")
                dur_cs = max(1, int(round((word.end - word.start) * 100)))
                token = word.text.upper() if style.uppercase else word.text
                parts.append(f"{{\\kf{dur_cs}}}{_ass_escape(token)} ")
                cursor = word.end
            text = "".join(parts).rstrip()
        else:
            raw = cue.text.upper() if style.uppercase else cue.text
            text = _ass_escape(raw)
        lines.append(
            f"Dialogue: 0,{ass_time(cue.start)},{ass_time(cue.end)},Default,,0,0,0,,"
            f"{text}"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Translation round trip
# ---------------------------------------------------------------------------


def to_numbered_text(cues: Sequence[Cue]) -> str:
    """``[1] text`` per line, for a model to translate line by line."""
    return "\n".join(
        f"[{i}] {c.text.replace(chr(10), ' / ')}" for i, c in enumerate(cues, 1)
    )


_NUMBERED_RE = re.compile(r"^\s*\[(\d+)\]\s*(.*)$")


def apply_numbered_text(cues: Sequence[Cue], translated: str) -> list[Cue]:
    """Put translated ``[n] text`` lines back on the original timings."""
    found: dict[int, str] = {}
    for line in translated.splitlines():
        m = _NUMBERED_RE.match(line)
        if m:
            found[int(m.group(1))] = m.group(2).replace(" / ", "\n").strip()
    missing = [i for i in range(1, len(cues) + 1) if i not in found]
    if missing:
        raise CaptionError(f"Translation is missing lines: {missing[:10]}")
    return [Cue(c.start, c.end, found[i]) for i, c in enumerate(cues, 1)]


def translate_cues(cues: Sequence[Cue], translate: Callable[[str], str]) -> list[Cue]:
    """Translate with any text->text function (e.g. a model call)."""
    return apply_numbered_text(cues, translate(to_numbered_text(cues)))


# ---------------------------------------------------------------------------
# Transcription
# ---------------------------------------------------------------------------


def extract_audio(src: str | Path, dst: str | Path) -> Path:
    """16 kHz mono WAV, the input Whisper models expect."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise CaptionError("ffmpeg not found (Windows: winget install Gyan.FFmpeg)")
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-i",
            str(src),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(dst),
        ],
        capture_output=True,
        text=True,
        errors="replace",
    )
    if proc.returncode != 0:
        raise CaptionError(f"ffmpeg could not read {src}: {proc.stderr[-400:]}")
    return Path(dst)


def transcribe_words(
    src: str | Path,
    *,
    model: str = "small",
    language: str | None = None,
    device: str = "auto",
    compute_type: str = "int8",
) -> tuple[list[Word], str]:
    """Word-level timings with faster-whisper. Returns ``(words, language)``."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise CaptionError(
            "faster-whisper is not installed (pip install 'kairo[desktop]')"
        ) from exc
    with tempfile.TemporaryDirectory() as tmp:
        wav = extract_audio(src, Path(tmp) / "audio.wav")
        whisper = WhisperModel(model, device=device, compute_type=compute_type)
        segments, info = whisper.transcribe(
            str(wav), language=language, word_timestamps=True, vad_filter=True
        )
        words = [
            Word(float(w.start), float(w.end), w.word.strip())
            for seg in segments
            for w in (seg.words or [])
            if w.word.strip()
        ]
    return words, str(getattr(info, "language", language or ""))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def load_words(path: str | Path) -> list[Word]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data["words"] if isinstance(data, dict) else data
    return [Word(float(w["start"]), float(w["end"]), str(w["text"])) for w in items]


def _write(path: str | Path, text: str) -> str:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return str(out)


def _write_outputs(cues: list[Cue], a: argparse.Namespace, style: AssStyle) -> dict:
    written = {}
    if a.srt:
        written["srt"] = _write(a.srt, to_srt(cues))
    if a.vtt:
        written["vtt"] = _write(a.vtt, to_vtt(cues))
    if a.ass:
        written["ass"] = _write(a.ass, to_ass(cues, style, karaoke=a.karaoke))
    return written


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="captions.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def outputs(p: argparse.ArgumentParser) -> None:
        p.add_argument("--srt")
        p.add_argument("--vtt")
        p.add_argument("--ass")
        p.add_argument("--karaoke", action="store_true", help="word highlight (ASS)")
        p.add_argument("--max-chars", type=int, default=32)
        p.add_argument("--max-words", type=int, default=6)
        p.add_argument("--font", default="Arial")
        p.add_argument("--size", type=int, default=72)
        p.add_argument("--highlight", default="#FFD400")
        p.add_argument("--uppercase", action="store_true")
        p.add_argument("--landscape", action="store_true", help="1920x1080 canvas")

    p = sub.add_parser("transcribe", help="audio/video -> captions")
    p.add_argument("src")
    p.add_argument("--model", default="small")
    p.add_argument("--language")
    p.add_argument("--words-json", help="also save word timings")
    outputs(p)
    p = sub.add_parser("convert", help="SRT or words JSON -> SRT/VTT/ASS")
    p.add_argument("src")
    outputs(p)
    p = sub.add_parser("shift", help="move all cues by N seconds")
    p.add_argument("src")
    p.add_argument("dst")
    p.add_argument("--by", type=float, required=True)
    p = sub.add_parser("export-text", help="numbered lines for translation")
    p.add_argument("src")
    p = sub.add_parser("import-text", help="merge a numbered translation")
    p.add_argument("src")
    p.add_argument("translation")
    p.add_argument("dst")

    a = ap.parse_args(argv)
    try:
        if a.cmd in ("transcribe", "convert"):
            style = AssStyle(
                font=a.font,
                size=a.size,
                highlight=a.highlight,
                uppercase=a.uppercase,
                play_res=(1920, 1080) if a.landscape else (1080, 1920),
                margin_v=90 if a.landscape else 380,
            )
            result: dict = {}
            if a.cmd == "transcribe":
                words, lang = transcribe_words(
                    a.src, model=a.model, language=a.language
                )
                result["language"] = lang
                if a.words_json:
                    result["words_json"] = _write(
                        a.words_json,
                        json.dumps({"words": [asdict(w) for w in words]}, indent=1),
                    )
                cues = group_words(words, max_chars=a.max_chars, max_words=a.max_words)
            elif a.src.lower().endswith(".json"):
                cues = group_words(
                    load_words(a.src), max_chars=a.max_chars, max_words=a.max_words
                )
            else:
                cues = parse_srt(Path(a.src).read_text(encoding="utf-8"))
            result.update(cues=len(cues), written=_write_outputs(cues, a, style))
        elif a.cmd == "shift":
            cues = shift(parse_srt(Path(a.src).read_text(encoding="utf-8")), a.by)
            result = {"cues": len(cues), "written": _write(a.dst, to_srt(cues))}
        elif a.cmd == "export-text":
            print(to_numbered_text(parse_srt(Path(a.src).read_text(encoding="utf-8"))))
            return 0
        else:
            cues = apply_numbered_text(
                parse_srt(Path(a.src).read_text(encoding="utf-8")),
                Path(a.translation).read_text(encoding="utf-8"),
            )
            result = {"cues": len(cues), "written": _write(a.dst, to_srt(cues))}
    except (CaptionError, OSError, KeyError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
