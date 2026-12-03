---
name: video-editing
description: Edit videos on the user's PC with FFmpeg - trim, cut by timestamps, remove silences and dead air (jump cuts), join clips, reframe to 9:16 / 1:1 / 4:5 / 16:9 with blur-pad or crop, change speed, burn in captions, add background music with ducking, normalize loudness to -14 LUFS, grab thumbnail frames, and export presets for Instagram Reels, YouTube Shorts, TikTok and YouTube. Use when the user says "edit my video", "cut this clip", "make it vertical", "turn this into a reel/short/TikTok", "remove the silences", "add music", "make the audio louder", or wants CapCut, Premiere Pro or DaVinci Resolve driven for them.
license: Apache-2.0
allowed-tools: files.search files.open files.open_folder files.copy shell.run apps.open uia.find uia.invoke input.click input.type input.hotkey screen.capture screen.ocr notify.toast
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: edit my video; edit this video; cut my video; cut the video; trim the video; trim this clip; make it vertical; turn this into a reel; make reels; make a short; youtube shorts; tiktok video; remove silences; remove dead air; jump cut; add background music; add music to video; reframe; crop to 9:16; speed up the video; slow motion; join these clips; merge videos; normalize audio; export for instagram; capcut; premiere pro; davinci resolve
  kairo-summary: Run skills/video-editing/scripts/video.py (ffmpeg) for trim, cut, silence-cut, concat, reframe 9:16 blur/crop, speed, captions burn-in, music with ducking, -14 LUFS loudness, thumbnails and export presets reels/shorts/tiktok/youtube. Always write a new file, preview with --fast first, and ask before overwriting or deleting anything.
---

# Video editing

Kairo edits video with FFmpeg through one helper script, `scripts/video.py`
(importable and a CLI that prints JSON). The script never modifies its input.

## Workflow

1. **Find the file.** Use `files.search` (e.g. query `*.mp4`, folder Videos or
   Downloads) when the user says "my last recording" or "the clip on my desktop".
   Confirm which file if there is more than one candidate.
2. **Probe it:** `python scripts/video.py probe <file>` gives duration, size,
   fps and whether it has audio. Say what you found in one sentence.
3. **Agree the edit.** Restate the plan briefly ("Cut 0:12 to 0:45, make it
   vertical with a blurred background, add your music quietly under the voice").
   Ask only what you cannot infer (target platform, which part to keep).
4. **Draft fast, then final.** Run with `--fast` (ultrafast encode) to a
   `_draft.mp4`, open it with `files.open`, and ask "Good? Want changes?" Then
   render the final without `--fast`.
5. **Name outputs clearly** next to the source: `<name>_reel.mp4`,
   `<name>_trimmed.mp4`. Never overwrite the original; deleting drafts is a
   `files.delete` (Recycle Bin) and needs the user's yes.

`shell.run` is L2, so Guardian asks the owner before each script run. Batch
operations into as few runs as possible and say what each run will do.

## Commands

| Goal | Command |
|---|---|
| Inspect | `video.py probe in.mp4` |
| Trim | `video.py trim in.mp4 out.mp4 --start 0:12 --end 0:45` (`--copy` = instant, keyframe accurate only) |
| Keep segments | `video.py cut in.mp4 out.mp4 --keep "0-4.5,10-18,1:02-1:20"` |
| Remove segments | `video.py remove in.mp4 out.mp4 --segments "5-12,40-41.5"` |
| List silences | `video.py silences in.mp4 --noise-db -30 --min-silence 0.5` |
| Jump-cut silences | `video.py silence-cut in.mp4 out.mp4 --padding 0.12` |
| Join clips | `video.py concat out.mp4 a.mp4 b.mp4 c.mp4` (scaled to the first clip) |
| Reframe | `video.py reframe in.mp4 out.mp4 --aspect 9:16 --mode blur` (`crop --focus-x 0.3` keeps the left third) |
| Speed | `video.py speed in.mp4 out.mp4 --factor 1.25` (0.5 = slow motion) |
| Burn captions | `video.py captions in.mp4 out.mp4 --subs talk.srt` (an `.ass` keeps its own styling) |
| Music + ducking | `video.py music in.mp4 out.mp4 --music bed.mp3 --music-db -16` |
| Loudness | `video.py loudness in.mp4 out.mp4 --lufs -14` (two-pass EBU R128) |
| Thumbnails | `video.py thumbs in.mp4 frames/ --count 6` or `--times 3.5,12` |
| Platform export | `video.py export in.mp4 out.mp4 --preset reels` (also `shorts`, `tiktok`, `youtube`) |

Add `--dry-run` to print the exact ffmpeg command, `--fast` for drafts.
From Python: `from video import reframe, remove_silences, export_preset`.

## Recipes

- **Long video to Reels/Shorts:** transcribe with the `captions-subtitles`
  skill, pick 3-5 self-contained 20-60 s moments with a strong first line (see
  `content-creation`), `cut` each, `silence-cut`, `export --preset reels`, then
  burn karaoke captions. Name them `<name>_short1.mp4` ...
- **Talking head clean-up:** `silence-cut` with `--noise-db -35` for quiet rooms
  or `-25` for noisy ones; check that breaths and "um" pauses are not too tight
  (raise `--padding` to 0.2 if it feels rushed).
- **Music under speech:** keep music 14-20 dB under the voice (`--music-db -16`).
  Use only music the user owns or that `resource-gathering` cleared for this use.
- **Loudness:** social platforms normalise around -14 LUFS integrated, true peak
  at most -1 dBTP. Podcasts usually target -16 LUFS.
- **Safe zones for 9:16:** keep text and faces out of the top 12% and the
  bottom 20% (platform UI covers them).

## When the user prefers a GUI editor

If the user says "do it in CapCut/Premiere/DaVinci", Kairo drives the app with
Hands (`apps.open`, `uia.find`, `uia.invoke`, `input.hotkey`) and checks each
step with `screen.capture`. See [GUI editor guide](references/gui-editors.md)
for the shortcuts and menu paths per app. If the user wants to learn instead,
switch to the `screen-teaching` skill and point at each control.

## Errors

- "ffmpeg not found": offer to install FFmpeg (`winget install Gyan.FFmpeg`,
  an L2 install the owner confirms), or set `KAIRO_FFMPEG`.
- Variable frame rate phone footage drifting out of sync: re-encode first with
  `reframe ... --mode pad` at the same aspect, or add `-r 30` via `export`.
- HDR (iPhone HLG) looks washed out: tell the user; tone-mapping needs
  `zscale`, which not every FFmpeg build has.
