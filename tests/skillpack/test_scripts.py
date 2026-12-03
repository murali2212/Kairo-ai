"""Skill helper scripts run for real: FFmpeg edits, captions, images, downloads."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from .conftest import ffprobe, load_script

V = load_script("video-editing/scripts/video.py")
C = load_script("captions-subtitles/scripts/captions.py")
G = load_script("resource-gathering/scripts/gather.py")


def _dur(path: Path) -> float:
    return float(ffprobe(path)["format"]["duration"])


def _video_stream(path: Path) -> dict:
    return next(s for s in ffprobe(path)["streams"] if s["codec_type"] == "video")


# ------------------------------------------------------------------ video


def test_probe_reports_streams(media) -> None:  # type: ignore[no-untyped-def]
    info = V.probe(media["video"])
    assert (info.width, info.height) == (640, 360)
    assert info.has_video and info.has_audio
    assert info.duration == pytest.approx(6.0, abs=0.15)
    assert not V.probe(media["silent"]).has_audio


def test_trim_cuts_the_requested_span(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    out = V.trim(media["video"], tmp_path / "t.mp4", 1.0, 3.0)
    assert _dur(out) == pytest.approx(2.0, abs=0.2)


def test_remove_silences_drops_the_quiet_stretch(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    # talk.mp4 is silent from 2.0 s to 3.5 s: about 1.5 s should go.
    out = V.remove_silences(
        media["video"], tmp_path / "s.mp4", noise_db=-40, min_silence=0.5, padding=0.1
    )
    assert 3.9 < _dur(out) < 5.2
    assert V.probe(out).has_audio


def test_reframe_to_vertical_9_16(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    for mode in ("blur", "crop"):
        out = V.reframe(media["video"], tmp_path / f"{mode}.mp4", "9:16", mode)
        s = _video_stream(out)
        assert s["width"] * 16 == s["height"] * 9  # exact 9:16
        assert _dur(out) == pytest.approx(6.0, abs=0.3)


def test_change_speed_doubles_tempo_for_video_and_audio(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    out = V.change_speed(media["video"], tmp_path / "fast.mp4", 2.0)
    assert _dur(out) == pytest.approx(3.0, abs=0.3)
    assert V.probe(out).has_audio


def test_concat_joins_clips(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    a = V.trim(media["video"], tmp_path / "a.mp4", 0, 2)
    b = V.trim(media["video"], tmp_path / "b.mp4", 2, 4)
    out = V.concat([a, b], tmp_path / "ab.mp4")
    assert _dur(out) == pytest.approx(4.0, abs=0.4)


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None
    or "subtitles"
    not in subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True
    ).stdout,
    reason="this FFmpeg has no subtitles (libass) filter",
)
def test_burn_captions_keeps_size_and_length(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    srt = tmp_path / "c.srt"
    srt.write_text(
        C.to_srt([C.Cue(0.5, 2.0, "Hello Kairo"), C.Cue(2.5, 4.0, "It works")]),
        encoding="utf-8",
    )
    out = V.burn_captions(media["video"], tmp_path / "cap.mp4", srt)
    assert (_video_stream(out)["width"], _video_stream(out)["height"]) == (640, 360)
    assert _dur(out) == pytest.approx(6.0, abs=0.3)


def test_add_music_mixes_under_the_voice(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    out = V.add_music(media["video"], tmp_path / "mix.mp4", media["music"])
    info = V.probe(out)
    assert info.has_audio and info.duration == pytest.approx(6.0, abs=0.3)


def test_normalize_loudness_hits_the_target(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    out = V.normalize_loudness(media["video"], tmp_path / "n.mp4", target_lufs=-14.0)
    measured = V.measure_loudness(out)
    value = getattr(measured, "input_i", None)
    if value is None and isinstance(measured, dict):
        value = measured.get("input_i")
    assert value is not None and abs(float(value) - (-14.0)) < 3.0


def test_extract_thumbnails_writes_images(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    frames = V.extract_thumbnails(media["video"], tmp_path / "th", count=3, width=320)
    assert len(frames) == 3 and all(
        p.exists() and p.stat().st_size > 500 for p in frames
    )


@pytest.mark.parametrize(
    ("preset", "aspect"),
    [("reels", (9, 16)), ("shorts", (9, 16)), ("youtube", (16, 9))],
)
def test_export_presets_have_the_right_shape(media, tmp_path, preset, aspect) -> None:  # type: ignore[no-untyped-def]
    res = V.export_preset(media["video"], tmp_path / f"{preset}.mp4", preset)
    s = _video_stream(
        Path(res.path) if hasattr(res, "path") else tmp_path / f"{preset}.mp4"
    )
    assert s["width"] * aspect[1] == s["height"] * aspect[0]


def test_unknown_preset_is_an_error(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(V.VideoError):
        V.export_preset(media["video"], tmp_path / "x.mp4", "myspace")


def test_dry_run_returns_the_command_without_running_it(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    cmd = V.trim(media["video"], tmp_path / "never.mp4", 0, 1, dry_run=True)
    assert isinstance(cmd, list) and "ffmpeg" in Path(cmd[0]).name
    assert not (tmp_path / "never.mp4").exists()


def test_burn_captions_with_a_hostile_subtitle_filename(media, tmp_path) -> None:  # type: ignore[no-untyped-def]
    if (
        "subtitles"
        not in subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True
        ).stdout
    ):
        pytest.skip("this FFmpeg has no subtitles (libass) filter")
    srt = tmp_path / "it's, a [clip]; test.srt"  # quotes, comma, brackets, semicolon
    srt.write_text(C.to_srt([C.Cue(0.5, 2.0, "Hello")]), encoding="utf-8")
    out = V.burn_captions(media["video"], tmp_path / "out.mp4", srt)
    assert out.exists() and _dur(out) == pytest.approx(6.0, abs=0.3)


def test_silence_parser_pairs_start_and_end() -> None:
    stderr = (
        "[silencedetect @ 0x1] silence_start: 2.0\n"
        "[silencedetect @ 0x1] silence_end: 3.5 | silence_duration: 1.5\n"
    )
    spans = V.parse_silencedetect(stderr, 6.0)
    assert [(round(a, 1), round(b, 1)) for a, b in spans] == [(2.0, 3.5)]


# ---------------------------------------------------------------- captions


def test_srt_roundtrip_and_timecodes() -> None:
    cues = [C.Cue(0.0, 1.5, "Hi"), C.Cue(3661.25, 3662.0, "Later")]
    text = C.to_srt(cues)
    assert "00:00:00,000 --> 00:00:01,500" in text
    assert "01:01:01,250 --> 01:01:02,000" in text
    back = C.parse_srt(text)
    assert [(c.start, c.end, c.text) for c in back] == [
        (0.0, 1.5, "Hi"),
        (3661.25, 3662.0, "Later"),
    ]
    assert C.srt_time(1.0) == "00:00:01,000" and C.vtt_time(1.0) == "00:00:01.000"


def test_group_words_respects_limits() -> None:
    words = [C.Word(i * 0.4, i * 0.4 + 0.35, f"word{i}") for i in range(20)]
    cues = C.group_words(words, max_words=5, max_chars=30)
    assert all(len(c.text.split()) <= 5 and len(c.text) <= 30 for c in cues)
    assert " ".join(c.text for c in cues).split() == [w.text for w in words]
    gap = C.group_words([C.Word(0, 0.3, "a"), C.Word(5, 5.3, "b")])
    assert len(gap) == 2  # a long pause starts a new caption


def test_shift_moves_cues_and_never_goes_negative() -> None:
    moved = C.shift([C.Cue(1.0, 2.0, "x")], -5)
    assert moved[0].start >= 0 and moved[0].end >= moved[0].start


def test_ass_output_escapes_braces_and_has_styles() -> None:
    ass = C.to_ass([C.Cue(0, 1, "{\\b1}hack"), C.Cue(1, 2, "ok")], C.AssStyle())
    assert "[V4+ Styles]" in ass and "Dialogue:" in ass
    assert "{\\b1}hack" not in ass  # override codes in user text are neutralised


def test_translation_keeps_timing_and_numbering() -> None:
    cues = [C.Cue(0, 1, "hello"), C.Cue(1, 2, "world")]
    out = C.translate_cues(cues, lambda numbered: numbered.upper())
    assert [c.text for c in out] == ["HELLO", "WORLD"]
    assert [(c.start, c.end) for c in out] == [(0, 1), (1, 2)]


# -------------------------------------------------------------- thumbnails

PIL = pytest.importorskip("PIL")


def test_thumbnail_and_quote_card_have_exact_sizes(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from PIL import Image

    T = load_script("thumbnails-and-graphics/scripts/thumbnail.py")
    r = T.render_thumbnail(
        tmp_path / "t.png", title="I BUILT JARVIS", accent_words=["JARVIS"], badge="NEW"
    )
    assert Image.open(r.path if hasattr(r, "path") else tmp_path / "t.png").size == (
        1280,
        720,
    )
    q = T.render_quote_card(
        tmp_path / "q.png", quote="Say it. It's done.", author="Kairo"
    )
    assert Image.open(q.path if hasattr(q, "path") else tmp_path / "q.png").size == (
        1080,
        1080,
    )
    with pytest.raises(T.GraphicsError):
        T.render_thumbnail(tmp_path / "bad.png", title="x", bg_color="not-a-color")


# ---------------------------------------------------------------- gathering


def _asset(**kw):  # type: ignore[no-untyped-def]
    base = dict(
        provider="pexels",
        id="42",
        kind="image",
        title="Sunset",
        download_url="https://images.example/sunset.jpg",
        page_url="https://pexels.example/photo/42",
        creator="Ada",
        license="pexels",
    )
    return G.Asset(**{**base, **kw})


def _client(body: bytes = b"\xff\xd8JPEGDATA", status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status, content=body, headers={"content-type": "image/jpeg"}
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_download_saves_file_with_attribution_sidecar_and_credits(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = G.download(_asset(), tmp_path, client=_client())
    assert path.read_bytes() == b"\xff\xd8JPEGDATA"
    meta = json.loads(path.with_name(path.name + ".attribution.json").read_text())
    assert meta["creator"] == "Ada" and meta["attribution"]
    assert path.name in (tmp_path / "CREDITS.md").read_text()


def test_download_refuses_unlicensed_and_noncommercial_when_commercial(
    tmp_path,
) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(Exception, match="(?i)refused|forbid"):
        G.download(_asset(license="by-nc"), tmp_path, client=_client(), commercial=True)
    with pytest.raises(Exception, match="(?i)refused|forbid|unknown|licen"):
        G.download(_asset(license=""), tmp_path, client=_client())
    assert list(tmp_path.iterdir()) == []  # nothing saved


def test_download_enforces_size_limit_and_http_errors(tmp_path) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(Exception):
        G.download(_asset(), tmp_path, client=_client(b"x" * 5000), max_bytes=100)
    with pytest.raises(Exception):
        G.download(_asset(), tmp_path, client=_client(status=404))
    assert not any(p.suffix == ".jpg" for p in tmp_path.iterdir())


def test_download_never_writes_outside_the_target_folder(tmp_path) -> None:  # type: ignore[no-untyped-def]
    evil = _asset(id="../../etc/passwd", title="../../../x")
    path = G.download(evil, tmp_path / "dl", client=_client())
    assert (tmp_path / "dl").resolve() in path.resolve().parents
