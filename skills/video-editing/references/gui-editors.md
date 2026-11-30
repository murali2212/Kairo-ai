# Driving GUI video editors (Hands + Eyes)

Kairo prefers UI Automation (`uia.find` / `uia.invoke`) and falls back to
`screen.capture` + vision for custom-drawn timelines. After each step, capture
the window and confirm the expected change before moving on. Never press
Export/Publish/Upload without telling the user what will happen.

## CapCut (desktop)
- Import: `Ctrl+I`. Split at playhead: `Ctrl+B`. Delete selection: `Delete`.
- Auto captions: Text panel > Auto captions > Create (choose the language).
- Aspect ratio: click "Ratio" under the preview > 9:16.
- Remove silences / "Auto cut": select the clip > right-click > Remove filler words /
  Auto cut (availability varies by version and plan).
- Export: `Ctrl+E`; set resolution 1080p, frame rate 30, then Export.

## Adobe Premiere Pro
- Import `Ctrl+I`; new sequence from clip: drag clip onto New Item.
- Razor at playhead `Ctrl+K`; ripple delete `Shift+Delete`; add edit to all tracks `Ctrl+Shift+K`.
- Vertical: Sequence > Auto Reframe Sequence > 9:16.
- Captions: Window > Text > Transcribe sequence > Create captions.
- Loudness: Essential Sound > Dialogue > Loudness > Auto-Match.
- Export `Ctrl+M`; preset "Match Source - Adaptive High Bitrate" or H.264 1080x1920.

## DaVinci Resolve
- Cut page `Shift+3`, Edit page `Shift+4`, Deliver page `Shift+8`.
- Blade at playhead `Ctrl+B`; ripple delete `Shift+Backspace`.
- Vertical timeline: Timeline > right-click > Timeline Settings > uncheck
  "Use project settings" > 1080x1920.
- Subtitles from audio (Studio): Timeline > Create Subtitles from Audio.
- Normalize: select clips > right-click > Normalize Audio Levels > -14 LUFS.
- Deliver: choose the "YouTube" or "TikTok" preset, Add to Render Queue, Render All.

## Clipchamp (built into Windows 11)
- Good for users without other editors: drag media to the timeline, Split `S`,
  aspect ratio button above preview, Captions in the right panel, Export 1080p.
