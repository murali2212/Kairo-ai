#!/usr/bin/env python3
"""FFmpeg helpers for Kairo's video-editing skill (CLI and importable).

Every operation writes a new file and never touches the input. Run
``python video.py <command> --help`` for options; add ``--dry-run`` to print
the ffmpeg command instead of running it. Results are printed as JSON.

Requires ``ffmpeg`` and ``ffprobe`` on PATH (Windows: ``winget install
Gyan.FFmpeg``) or the ``KAIRO_FFMPEG`` / ``KAIRO_FFPROBE`` environment variables.
Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Sequence

Segment = tuple[float, float]


class VideoError(RuntimeError):
    """An ffmpeg/ffprobe failure or an invalid request."""


# ---------------------------------------------------------------------------
# Settings and presets
# ---------------------------------------------------------------------------

ASPECTS: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
    "16:9": (1920, 1080),
}


@dataclass(frozen=True)
class Encode:
    """Output encoding settings (H.264 + AAC, web friendly)."""

    crf: int = 20
    preset: str = "medium"
    audio_bitrate: str = "160k"
    fps: float | None = None
    max_rate: str | None = None

    def video_args(self) -> list[str]:
        args = ["-c:v", "libx264", "-preset", self.preset, "-crf", str(self.crf)]
        args += ["-pix_fmt", "yuv420p"]
        if self.max_rate:
            args += ["-maxrate", self.max_rate, "-bufsize", self.max_rate]
        if self.fps:
            args += ["-r", f"{self.fps:g}"]
        return args

    def audio_args(self) -> list[str]:
        return ["-c:a", "aac", "-b:a", self.audio_bitrate, "-ar", "48000"]


@dataclass(frozen=True)
class Preset:
    """A platform export target."""

    name: str
    aspect: str
    fps: float
    max_seconds: float
    lufs: float
    encode: Encode = field(default_factory=Encode)
    notes: str = ""


# Limits as published by the platforms in 2025-2026; re-check before relying
# on them for a client deliverable (they change often).
PRESETS: dict[str, Preset] = {
    "reels": Preset(
        "reels",
        "9:16",
        30,
        180,
        -14,
        Encode(crf=20, max_rate="12M"),
        "Instagram Reels: 1080x1920, up to 3 min; keep text out of the bottom 20%.",
    ),
    "shorts": Preset(
        "shorts",
        "9:16",
        30,
        180,
        -14,
        Encode(crf=20, max_rate="12M"),
        "YouTube Shorts: vertical or square, up to 3 min.",
    ),
    "tiktok": Preset(
        "tiktok",
        "9:16",
        30,
        600,
        -14,
        Encode(crf=20, max_rate="12M"),
        "TikTok: 1080x1920; in-app uploads up to 10 min (longer via web).",
    ),
    "youtube": Preset(
        "youtube",
        "16:9",
        30,
        12 * 3600,
        -14,
        Encode(crf=18, audio_bitrate="192k"),
        "YouTube long-form: 1920x1080, H.264 high quality, AAC 192k.",
    ),
}


# ---------------------------------------------------------------------------
# Running ffmpeg
# ---------------------------------------------------------------------------


def _tool(name: str) -> str:
    env = os.environ.get(f"KAIRO_{name.upper()}")
    if env:
        return env
    found = shutil.which(name)
    if not found:
        raise VideoError(
            f"{name} not found. Install FFmpeg (Windows: 'winget install "
            f"Gyan.FFmpeg') or set KAIRO_{name.upper()}."
        )
    return found


def _run(cmd: Sequence[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        list(cmd), capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-12:])
        raise VideoError(f"{Path(cmd[0]).name} failed ({proc.returncode}):\n{tail}")
    return proc


def ffmpeg_cmd(*args: str) -> list[str]:
    """``ffmpeg -hide_banner -y <args>``."""
    return [_tool("ffmpeg"), "-hide_banner", "-nostdin", "-y", *args]


@dataclass
class MediaInfo:
    """What ffprobe says about a file."""

    path: str
    duration: float
    width: int = 0
    height: int = 0
    fps: float = 0.0
    video_codec: str = ""
    audio_codec: str = ""
    has_video: bool = False
    has_audio: bool = False


def probe(path: str | Path) -> MediaInfo:
    """Duration, size, frame rate and codecs of ``path``."""
    src = Path(path)
    if not src.is_file():
        raise VideoError(f"No such file: {src}")
    out = _run(
        [
            _tool("ffprobe"),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(src),
        ]
    ).stdout
    data = json.loads(out)
    info = MediaInfo(path=str(src), duration=float(data["format"].get("duration", 0)))
    for stream in data.get("streams", []):
        kind = stream.get("codec_type")
        if kind == "video" and not info.has_video:
            if stream.get("disposition", {}).get("attached_pic"):
                continue  # cover art in audio files
            info.has_video = True
            info.width = int(stream.get("width", 0))
            info.height = int(stream.get("height", 0))
            info.video_codec = stream.get("codec_name", "")
            num, _, den = str(stream.get("avg_frame_rate", "0/1")).partition("/")
            info.fps = float(num) / float(den or 1) if float(den or 1) else 0.0
        elif kind == "audio" and not info.has_audio:
            info.has_audio = True
            info.audio_codec = stream.get("codec_name", "")
    return info


def _out(dst: str | Path, src: str | Path) -> Path:
    out = Path(dst)
    if out.resolve() == Path(src).resolve():
        raise VideoError(
            "Output must differ from the input (inputs are never overwritten)"
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    return out


def _execute(cmd: list[str], out: Path, dry_run: bool) -> Path | list[str]:
    if dry_run:
        return cmd
    _run(cmd)
    return out


def _ts(seconds: float) -> str:
    return f"{max(0.0, seconds):.3f}"


# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------


def trim(
    src: str | Path,
    dst: str | Path,
    start: float = 0.0,
    end: float | None = None,
    *,
    copy: bool = False,
    encode: Encode = Encode(),
    dry_run: bool = False,
) -> Path | list[str]:
    """Keep ``[start, end)``. ``copy=True`` is instant but cuts on keyframes."""
    out = _out(dst, src)
    if end is not None and end <= start:
        raise VideoError("end must be after start")
    args = ["-ss", _ts(start), "-i", str(src)]
    if end is not None:
        args += ["-t", _ts(end - start)]
    if copy:
        args += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
    else:
        args += [*encode.video_args(), *encode.audio_args()]
    args += ["-movflags", "+faststart", str(out)]
    return _execute(ffmpeg_cmd(*args), out, dry_run)


def merge_segments(segments: Sequence[Segment], *, gap: float = 0.0) -> list[Segment]:
    """Sort, drop empty, and merge segments that overlap or are ``gap`` apart."""
    cleaned = sorted((float(a), float(b)) for a, b in segments if b > a)
    merged: list[Segment] = []
    for a, b in cleaned:
        if merged and a <= merged[-1][1] + gap:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def invert_segments(cuts: Sequence[Segment], duration: float) -> list[Segment]:
    """The parts of ``[0, duration]`` not covered by ``cuts``."""
    keep: list[Segment] = []
    cursor = 0.0
    for a, b in merge_segments(cuts):
        a, b = max(0.0, a), min(duration, b)
        if a > cursor:
            keep.append((cursor, a))
        cursor = max(cursor, b)
    if cursor < duration:
        keep.append((cursor, duration))
    return [(a, b) for a, b in keep if b - a > 1e-3]


def cut_segments(
    src: str | Path,
    dst: str | Path,
    keep: Sequence[Segment],
    *,
    encode: Encode = Encode(),
    dry_run: bool = False,
) -> Path | list[str]:
    """Keep only the listed ``(start, end)`` segments, joined in order."""
    out = _out(dst, src)
    segments = merge_segments(keep)
    if not segments:
        raise VideoError("No segments to keep")
    info = probe(src)
    parts: list[str] = []
    labels: list[str] = []
    for i, (a, b) in enumerate(segments):
        if info.has_video:
            parts.append(
                f"[0:v]trim=start={_ts(a)}:end={_ts(b)},setpts=PTS-STARTPTS[v{i}]"
            )
            labels.append(f"[v{i}]")
        if info.has_audio:
            parts.append(
                f"[0:a]atrim=start={_ts(a)}:end={_ts(b)},asetpts=PTS-STARTPTS[a{i}]"
            )
            labels.append(f"[a{i}]")
    v, a = int(info.has_video), int(info.has_audio)
    outs = ("[v]" if v else "") + ("[a]" if a else "")
    parts.append(f"{''.join(labels)}concat=n={len(segments)}:v={v}:a={a}{outs}")
    args = ["-i", str(src), "-filter_complex", ";".join(parts)]
    if v:
        args += ["-map", "[v]", *encode.video_args()]
    if a:
        args += ["-map", "[a]", *encode.audio_args()]
    args += ["-movflags", "+faststart", str(out)]
    return _execute(ffmpeg_cmd(*args), out, dry_run)


_SILENCE_RE = re.compile(r"silence_(start|end): (-?[0-9.]+)")


def parse_silencedetect(stderr: str, duration: float) -> list[Segment]:
    """Turn ffmpeg ``silencedetect`` log lines into ``(start, end)`` pairs."""
    silences: list[Segment] = []
    start: float | None = None
    for kind, value in _SILENCE_RE.findall(stderr):
        t = max(0.0, float(value))
        if kind == "start":
            start = t
        elif start is not None:
            silences.append((start, t))
            start = None
    if start is not None:  # silence runs to the end of the file
        silences.append((start, duration))
    return silences


def detect_silences(
    src: str | Path, *, noise_db: float = -30.0, min_silence: float = 0.5
) -> list[Segment]:
    """Silent stretches quieter than ``noise_db`` lasting >= ``min_silence`` s."""
    info = probe(src)
    if not info.has_audio:
        raise VideoError("The file has no audio track to analyse")
    proc = _run(
        ffmpeg_cmd(
            "-i",
            str(src),
            "-af",
            f"silencedetect=noise={noise_db}dB:d={min_silence}",
            "-f",
            "null",
            "-",
        )
    )
    return parse_silencedetect(proc.stderr, info.duration)


def remove_silences(
    src: str | Path,
    dst: str | Path,
    *,
    noise_db: float = -30.0,
    min_silence: float = 0.5,
    padding: float = 0.12,
    encode: Encode = Encode(),
    dry_run: bool = False,
) -> Path | list[str]:
    """Jump-cut: drop silences, keeping ``padding`` seconds around speech."""
    info = probe(src)
    silences = detect_silences(src, noise_db=noise_db, min_silence=min_silence)
    shrunk = [(a + padding, b - padding) for a, b in silences if b - a > 2 * padding]
    keep = invert_segments(shrunk, info.duration)
    return cut_segments(src, dst, keep, encode=encode, dry_run=dry_run)


def concat(
    inputs: Sequence[str | Path],
    dst: str | Path,
    *,
    encode: Encode = Encode(),
    dry_run: bool = False,
) -> Path | list[str]:
    """Join clips end to end, scaling all to the first clip's size and fps.

    Clips without audio get silence so the result always has one audio track.
    """
    if len(inputs) < 2:
        raise VideoError("concat needs at least two inputs")
    infos = [probe(p) for p in inputs]
    for p in inputs:
        _out(dst, p)
    out = Path(dst)
    first = next((i for i in infos if i.has_video), None)
    if first is None:
        raise VideoError("concat needs at least one video input")
    w, h = first.width, first.height
    fps = first.fps or 30
    args: list[str] = []
    for p in inputs:
        args += ["-i", str(p)]
    parts: list[str] = []
    labels: list[str] = []
    for i, info in enumerate(infos):
        parts.append(
            f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:g},format=yuv420p[v{i}]"
        )
        if info.has_audio:
            parts.append(
                f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{i}]"
            )
        else:
            parts.append(
                f"anullsrc=r=48000:cl=stereo,atrim=duration={_ts(info.duration)}[a{i}]"
            )
        labels.append(f"[v{i}][a{i}]")
    parts.append(f"{''.join(labels)}concat=n={len(inputs)}:v=1:a=1[v][a]")
    args += ["-filter_complex", ";".join(parts), "-map", "[v]", "-map", "[a]"]
    args += [*encode.video_args(), *encode.audio_args(), "-movflags", "+faststart"]
    args.append(str(out))
    out.parent.mkdir(parents=True, exist_ok=True)
    return _execute(ffmpeg_cmd(*args), out, dry_run)


def reframe_filter(aspect: str, mode: str = "blur", *, focus_x: float = 0.5) -> str:
    """Video filter that converts any input to ``aspect`` (see :data:`ASPECTS`).

    ``blur``: fit the whole frame over a blurred, zoomed copy (no cropping).
    ``crop``: fill the frame, cropping around ``focus_x`` (0 = left, 1 = right).
    ``pad``: fit the whole frame on black bars.
    """
    if aspect not in ASPECTS:
        raise VideoError(f"Unknown aspect {aspect!r}; use one of {sorted(ASPECTS)}")
    w, h = ASPECTS[aspect]
    if mode == "blur":
        return (
            f"split=2[bg][fg];[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},boxblur=20:2[bgb];[fg]scale={w}:{h}:"
            f"force_original_aspect_ratio=decrease[fgs];"
            f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1"
        )
    if mode == "crop":
        fx = min(1.0, max(0.0, focus_x))
        return (
            f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:(iw-{w})*{fx:g}:(ih-{h})/2,setsar=1"
        )
    if mode == "pad":
        return (
            f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
        )
    raise VideoError(f"Unknown reframe mode {mode!r}; use blur, crop or pad")


def reframe(
    src: str | Path,
    dst: str | Path,
    aspect: str = "9:16",
    mode: str = "blur",
    *,
    focus_x: float = 0.5,
    encode: Encode = Encode(),
    dry_run: bool = False,
) -> Path | list[str]:
    """Convert to a new aspect ratio (9:16, 1:1, 4:5, 16:9)."""
    out = _out(dst, src)
    vf = reframe_filter(aspect, mode, focus_x=focus_x)
    args = ["-i", str(src), "-filter_complex", f"[0:v]{vf}[v]", "-map", "[v]"]
    args += ["-map", "0:a?", *encode.video_args(), *encode.audio_args()]
    args += ["-movflags", "+faststart", str(out)]
    return _execute(ffmpeg_cmd(*args), out, dry_run)


def atempo_chain(factor: float) -> str:
    """``atempo`` filters whose product is ``factor`` (each within 0.5-2.0)."""
    if factor <= 0:
        raise VideoError("speed factor must be positive")
    parts: list[str] = []
    remaining = factor
    while remaining > 2.0:
        parts.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        parts.append("atempo=0.5")
        remaining /= 0.5
    parts.append(f"atempo={remaining:.6g}")
    return ",".join(parts)


def change_speed(
    src: str | Path,
    dst: str | Path,
    factor: float,
    *,
    encode: Encode = Encode(),
    dry_run: bool = False,
) -> Path | list[str]:
    """Speed up (factor > 1) or slow down (< 1) video and audio together."""
    out = _out(dst, src)
    info = probe(src)
    parts = [f"[0:v]setpts=PTS/{factor:.6g}[v]"]
    maps = ["-map", "[v]"]
    if info.has_audio:
        parts.append(f"[0:a]{atempo_chain(factor)}[a]")
        maps += ["-map", "[a]"]
    args = ["-i", str(src), "-filter_complex", ";".join(parts), *maps]
    args += [*encode.video_args(), *encode.audio_args(), "-movflags", "+faststart"]
    args.append(str(out))
    return _execute(ffmpeg_cmd(*args), out, dry_run)


def escape_filter_path(path: str | Path) -> str:
    """Quote a path as one ffmpeg filter option value (Windows-safe).

    ffmpeg unescapes twice: the filter's own option parser (``\\``, ``:`` and
    ``'`` need a backslash) and then the filtergraph parser (inside quotes a
    backslash is literal, and a quote is written ``'\\''``). Returns the value
    already wrapped in single quotes, so it can follow ``subtitles=`` directly.
    """
    p = Path(path).resolve().as_posix()
    p = p.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    return "'" + p.replace("'", "'\\''") + "'"


DEFAULT_CAPTION_STYLE = (
    "FontName=Arial,FontSize=14,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
    "BorderStyle=1,Outline=2,Shadow=0,Alignment=2,MarginV=60"
)


def burn_captions(
    src: str | Path,
    dst: str | Path,
    subtitles: str | Path,
    *,
    style: str | None = DEFAULT_CAPTION_STYLE,
    encode: Encode = Encode(),
    dry_run: bool = False,
) -> Path | list[str]:
    """Render .srt or .ass captions into the picture.

    ``style`` (ASS ``force_style``) applies to SRT only; .ass files keep the
    styling they carry (use it for karaoke captions).
    """
    out = _out(dst, src)
    subs = Path(subtitles)
    if not subs.is_file():
        raise VideoError(f"No such subtitle file: {subs}")
    escaped = escape_filter_path(subs)
    if subs.suffix.lower() == ".ass":
        vf = f"ass={escaped}"
    else:
        vf = f"subtitles={escaped}"
        if style:
            vf += f":force_style='{style}'"
    args = ["-i", str(src), "-vf", vf, "-map", "0:v", "-map", "0:a?"]
    args += [*encode.video_args(), "-c:a", "copy", "-movflags", "+faststart", str(out)]
    return _execute(ffmpeg_cmd(*args), out, dry_run)


def add_music(
    src: str | Path,
    dst: str | Path,
    music: str | Path,
    *,
    music_db: float = -16.0,
    duck: bool = True,
    fade_out: float = 2.0,
    encode: Encode = Encode(),
    dry_run: bool = False,
) -> Path | list[str]:
    """Lay ``music`` under the video, looped to length, ducked under speech.

    Ducking uses ``sidechaincompress`` keyed by the original audio, so the
    music dips whenever someone talks and comes back in the pauses.
    """
    out = _out(dst, src)
    info = probe(src)
    if not Path(music).is_file():
        raise VideoError(f"No such music file: {music}")
    fade_start = max(0.0, info.duration - fade_out)
    music_chain = (
        f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,"
        f"volume={music_db}dB,atrim=duration={_ts(info.duration)},"
        f"afade=t=out:st={_ts(fade_start)}:d={_ts(fade_out)}"
    )
    if info.has_audio:
        voice = "[0:a]aformat=sample_rates=48000:channel_layouts=stereo"
        if duck:
            graph = (
                f"{voice},asplit=2[voice][key];{music_chain}[music];"
                "[music][key]sidechaincompress=threshold=0.03:ratio=10:"
                "attack=15:release=350[ducked];"
                "[voice][ducked]amix=inputs=2:duration=first:"
                "dropout_transition=0:normalize=0[a]"
            )
        else:
            graph = (
                f"{voice}[voice];{music_chain}[music];[voice][music]amix=inputs=2:"
                "duration=first:dropout_transition=0:normalize=0[a]"
            )
    else:
        graph = f"{music_chain}[a]"
    args = ["-i", str(src), "-stream_loop", "-1", "-i", str(music)]
    args += ["-filter_complex", graph, "-map", "0:v", "-map", "[a]"]
    args += ["-c:v", "copy", *encode.audio_args(), "-t", _ts(info.duration)]
    args += ["-movflags", "+faststart", str(out)]
    return _execute(ffmpeg_cmd(*args), out, dry_run)


_LOUDNORM_JSON = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.S)


def measure_loudness(
    src: str | Path,
    *,
    target_lufs: float = -14.0,
    true_peak: float = -1.0,
    lra: float = 11.0,
) -> dict[str, float]:
    """First loudnorm pass: integrated loudness (LUFS), true peak, LRA."""
    proc = _run(
        ffmpeg_cmd(
            "-i",
            str(src),
            "-af",
            f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}:print_format=json",
            "-f",
            "null",
            "-",
        )
    )
    match = _LOUDNORM_JSON.search(proc.stderr)
    if not match:
        raise VideoError("Could not read loudnorm measurements")
    raw = json.loads(match.group(0))
    return {k: float(v) for k, v in raw.items() if k != "normalization_type"}


def normalize_loudness(
    src: str | Path,
    dst: str | Path,
    *,
    target_lufs: float = -14.0,
    true_peak: float = -1.0,
    lra: float = 11.0,
    encode: Encode = Encode(),
    dry_run: bool = False,
) -> Path | list[str]:
    """Two-pass EBU R128 normalisation (-14 LUFS suits social platforms)."""
    out = _out(dst, src)
    m = measure_loudness(src, target_lufs=target_lufs, true_peak=true_peak, lra=lra)
    af = (
        f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}:"
        f"measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
        f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:"
        f"offset={m['target_offset']}:linear=true"
    )
    args = ["-i", str(src), "-af", af, "-map", "0:v?", "-map", "0:a"]
    args += ["-c:v", "copy", *encode.audio_args(), "-movflags", "+faststart", str(out)]
    return _execute(ffmpeg_cmd(*args), out, dry_run)


def extract_thumbnails(
    src: str | Path,
    out_dir: str | Path,
    *,
    count: int = 5,
    times: Sequence[float] | None = None,
    width: int = 1280,
) -> list[Path]:
    """Save JPEG frames: at ``times`` or ``count`` evenly spaced points."""
    info = probe(src)
    if not info.has_video:
        raise VideoError("The file has no video track")
    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    if times is None:
        if count < 1:
            raise VideoError("count must be >= 1")
        step = info.duration / (count + 1)
        times = [step * (i + 1) for i in range(count)]
    paths: list[Path] = []
    for i, t in enumerate(times, start=1):
        if not 0 <= t <= info.duration:
            raise VideoError(f"time {t} is outside the video (0-{info.duration:.2f}s)")
        out = folder / f"thumb_{i:02d}.jpg"
        _run(
            ffmpeg_cmd(
                "-ss",
                _ts(t),
                "-i",
                str(src),
                "-frames:v",
                "1",
                "-vf",
                f"scale={width}:-2",
                "-q:v",
                "2",
                str(out),
            )
        )
        paths.append(out)
    return paths


@dataclass
class ExportResult:
    path: Path
    preset: str
    warnings: list[str]


def export_preset(
    src: str | Path,
    dst: str | Path,
    preset: str,
    *,
    mode: str = "blur",
    encode: Encode | None = None,
) -> ExportResult:
    """Reframe, normalise loudness and encode for a platform preset."""
    if preset not in PRESETS:
        raise VideoError(f"Unknown preset {preset!r}; use one of {sorted(PRESETS)}")
    p = PRESETS[preset]
    out = _out(dst, src)
    info = probe(src)
    enc = encode or p.encode
    warnings: list[str] = []
    if info.duration > p.max_seconds:
        warnings.append(
            f"{info.duration:.1f}s is longer than the {p.name} limit "
            f"({p.max_seconds:.0f}s); trim it before posting"
        )
    vf = reframe_filter(p.aspect, mode)
    args = ["-i", str(src), "-filter_complex", f"[0:v]{vf},fps={p.fps:g}[v]"]
    args += ["-map", "[v]", *enc.video_args()]
    if info.has_audio:
        m = measure_loudness(src, target_lufs=p.lufs)
        af = (
            f"loudnorm=I={p.lufs}:TP=-1:LRA=11:measured_I={m['input_i']}:"
            f"measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:"
            f"measured_thresh={m['input_thresh']}:offset={m['target_offset']}:"
            "linear=true"
        )
        args += ["-map", "0:a", "-af", af, *enc.audio_args()]
    else:
        warnings.append("No audio track; platforms favour clips with sound")
    args += ["-movflags", "+faststart", str(out)]
    _run(ffmpeg_cmd(*args))
    return ExportResult(path=out, preset=p.name, warnings=warnings)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_segments(text: str) -> list[Segment]:
    """``"0-4.5,10:00-10:30"`` -> ``[(0, 4.5), (600, 630)]``."""
    segments: list[Segment] = []
    for chunk in filter(None, (c.strip() for c in text.split(","))):
        a, sep, b = chunk.partition("-")
        if not sep:
            raise VideoError(f"Bad segment {chunk!r}; use start-end")
        segments.append((parse_time(a), parse_time(b)))
    return segments


def parse_time(text: str) -> float:
    """Seconds from ``"90"``, ``"1:30"``, ``"00:01:30.5"``."""
    parts = text.strip().split(":")
    if not 1 <= len(parts) <= 3 or not all(parts):
        raise VideoError(f"Bad time {text!r}")
    try:
        values = [float(p) for p in parts]
    except ValueError as exc:
        raise VideoError(f"Bad time {text!r}") from exc
    seconds = 0.0
    for v in values:
        seconds = seconds * 60 + v
    return seconds


def _report(result: object) -> dict:
    if isinstance(result, list):
        return {"dry_run": True, "command": result}
    if isinstance(result, ExportResult):
        data = asdict(probe(result.path))
        data.update(preset=result.preset, warnings=result.warnings)
        return data
    return asdict(probe(result))  # type: ignore[arg-type]


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="video.py", description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print the ffmpeg command")
    ap.add_argument("--fast", action="store_true", help="ultrafast encode (drafts)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def io(name: str, help_: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_)
        p.add_argument("src")
        p.add_argument("dst")
        return p

    sub.add_parser("probe", help="show duration/size/codecs").add_argument("src")
    p = io("trim", "keep start..end")
    p.add_argument("--start", default="0")
    p.add_argument("--end")
    p.add_argument("--copy", action="store_true", help="no re-encode (keyframe cut)")
    p = io("cut", "keep listed segments, e.g. '0-5,12-20'")
    p.add_argument("--keep", required=True)
    p = io("remove", "remove listed segments, e.g. '5-12'")
    p.add_argument("--segments", required=True)
    p = io("silence-cut", "remove silences (jump cut)")
    p.add_argument("--noise-db", type=float, default=-30.0)
    p.add_argument("--min-silence", type=float, default=0.5)
    p.add_argument("--padding", type=float, default=0.12)
    p = sub.add_parser("silences", help="list silent stretches")
    p.add_argument("src")
    p.add_argument("--noise-db", type=float, default=-30.0)
    p.add_argument("--min-silence", type=float, default=0.5)
    p = sub.add_parser("concat", help="join clips")
    p.add_argument("dst")
    p.add_argument("inputs", nargs="+")
    p = io("reframe", "change aspect ratio")
    p.add_argument("--aspect", default="9:16", choices=sorted(ASPECTS))
    p.add_argument("--mode", default="blur", choices=["blur", "crop", "pad"])
    p.add_argument("--focus-x", type=float, default=0.5)
    p = io("speed", "change speed")
    p.add_argument("--factor", type=float, required=True)
    p = io("captions", "burn in .srt/.ass captions")
    p.add_argument("--subs", required=True)
    p.add_argument("--style", default=DEFAULT_CAPTION_STYLE)
    p = io("music", "add background music with ducking")
    p.add_argument("--music", required=True)
    p.add_argument("--music-db", type=float, default=-16.0)
    p.add_argument("--no-duck", action="store_true")
    p = io("loudness", "normalise loudness (EBU R128)")
    p.add_argument("--lufs", type=float, default=-14.0)
    p = sub.add_parser("thumbs", help="extract thumbnail frames")
    p.add_argument("src")
    p.add_argument("out_dir")
    p.add_argument("--count", type=int, default=5)
    p.add_argument("--times", help="comma-separated seconds")
    p = io("export", "platform export preset")
    p.add_argument("--preset", required=True, choices=sorted(PRESETS))
    p.add_argument("--mode", default="blur", choices=["blur", "crop", "pad"])

    a = ap.parse_args(argv)
    enc = Encode(preset="ultrafast", crf=23) if a.fast else Encode()
    kw = {"encode": enc, "dry_run": a.dry_run}
    try:
        if a.cmd == "probe":
            out: object = asdict(probe(a.src))
        elif a.cmd == "silences":
            out = {
                "silences": detect_silences(
                    a.src, noise_db=a.noise_db, min_silence=a.min_silence
                )
            }
        elif a.cmd == "thumbs":
            times = [parse_time(t) for t in a.times.split(",")] if a.times else None
            paths = extract_thumbnails(a.src, a.out_dir, count=a.count, times=times)
            out = {"frames": [str(p) for p in paths]}
        elif a.cmd == "export":
            out = _report(
                export_preset(
                    a.src, a.dst, a.preset, mode=a.mode, encode=enc if a.fast else None
                )
            )
        else:
            if a.cmd == "trim":
                end = parse_time(a.end) if a.end else None
                r = trim(a.src, a.dst, parse_time(a.start), end, copy=a.copy, **kw)
            elif a.cmd == "cut":
                r = cut_segments(a.src, a.dst, _parse_segments(a.keep), **kw)
            elif a.cmd == "remove":
                keep = invert_segments(
                    _parse_segments(a.segments), probe(a.src).duration
                )
                r = cut_segments(a.src, a.dst, keep, **kw)
            elif a.cmd == "silence-cut":
                r = remove_silences(
                    a.src,
                    a.dst,
                    noise_db=a.noise_db,
                    min_silence=a.min_silence,
                    padding=a.padding,
                    **kw,
                )
            elif a.cmd == "concat":
                r = concat(a.inputs, a.dst, **kw)
            elif a.cmd == "reframe":
                r = reframe(a.src, a.dst, a.aspect, a.mode, focus_x=a.focus_x, **kw)
            elif a.cmd == "speed":
                r = change_speed(a.src, a.dst, a.factor, **kw)
            elif a.cmd == "captions":
                r = burn_captions(a.src, a.dst, a.subs, style=a.style or None, **kw)
            elif a.cmd == "music":
                r = add_music(
                    a.src, a.dst, a.music, music_db=a.music_db, duck=not a.no_duck, **kw
                )
            else:  # loudness
                r = normalize_loudness(a.src, a.dst, target_lufs=a.lufs, **kw)
            out = _report(r)
    except VideoError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
