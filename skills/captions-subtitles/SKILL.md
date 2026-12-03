---
name: captions-subtitles
description: Transcribe speech in a video or audio file and make captions - word-level SRT/VTT, styled ASS, TikTok/Reels-style "karaoke" captions where each word lights up as it is spoken, caption timing fixes, and translated subtitles in another language. Runs locally with faster-whisper. Use when the user says "add captions", "subtitle this", "transcribe this video", "make animated captions", "translate the subtitles to Spanish", "the subtitles are out of sync", or wants an SRT file.
license: Apache-2.0
allowed-tools: files.search files.open files.write shell.run
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: add captions; add subtitles; subtitle this; caption my video; transcribe this video; transcribe audio; srt file; animated captions; karaoke captions; word by word captions; translate subtitles; translate captions; subtitles out of sync; fix subtitle timing
  kairo-summary: Use skills/captions-subtitles/scripts/captions.py - transcribe (faster-whisper word timings) to SRT/VTT/ASS, --karaoke for word-highlight ASS, shift to fix sync, export-text/import-text to translate with the model while keeping timings. Burn in with video.py captions.
---

# Captions and subtitles

Helper: `scripts/captions.py` (CLI + importable). Burning captions into the
picture is done by the `video-editing` skill (`video.py captions`).

## 1. Transcribe

```
python scripts/captions.py transcribe talk.mp4 --srt talk.srt --ass talk.ass --karaoke --words-json talk.words.json
```

- Uses faster-whisper locally (the same engine as Kairo's speech module), with
  word timestamps and a VAD filter. `--model small` is a good CPU default;
  `medium` is more accurate but about 3x slower; `--language hi` skips language
  detection.
- First run downloads the model (about 500 MB for `small`): tell the user.
- Keep `talk.words.json`; re-chunking or restyling later needs no new transcription.

Before burning in, skim the SRT for names, brand words and numbers Whisper often
gets wrong. Fix them in the words JSON or SRT (`files.write`), then convert again.

## 2. Style for the platform

| Platform | Settings |
|---|---|
| Reels / Shorts / TikTok | `--karaoke --size 72 --max-words 4 --uppercase` (default 1080x1920 canvas, text above the bottom 20% UI zone) |
| YouTube 16:9 | `--landscape --size 54 --max-chars 42` (two short lines max) |
| Accessibility / LinkedIn | plain SRT uploaded as a separate caption file, not burned in |

Re-chunk without re-transcribing:
`captions.py convert talk.words.json --ass reel.ass --karaoke --max-words 3 --highlight "#00E5FF"`.

Readability rules: at most about 32 characters per line for vertical video,
cues of 1-3 s, no cue shorter than about 0.7 s, break at punctuation, never
split a name across cues.

## 3. Fix timing

Audio and subtitles drift by a constant amount: `captions.py shift in.srt out.srt --by -0.4`
(negative = earlier). If the drift grows over time, the frame rate differs:
re-transcribe the final cut instead of shifting.

## 4. Translate

1. `captions.py export-text talk.srt > lines.txt` gives `[1] text` lines.
2. Translate the lines yourself (the model), keeping every `[n]` number and
   roughly the same length per line; keep names untranslated.
3. Save the translation (`files.write`), then
   `captions.py import-text talk.srt lines.es.txt talk.es.srt`.
   The tool refuses if any numbered line is missing.

## 5. Deliver

- Burn in: `video.py captions reel.mp4 reel_captioned.mp4 --subs reel.ass`.
- Or give the SRT/VTT to upload alongside the video (better for search and
  accessibility on YouTube and LinkedIn).
