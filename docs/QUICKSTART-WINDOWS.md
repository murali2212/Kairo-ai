# Try Kairo on Windows (early build)

What works today:
- The orb with the "Hey Kairo" wake phrase, and a chat box when you double-click it.
- Instant commands (apps, windows, volume, brightness, media, timers, math, shortcuts you teach).
- Full Windows control with safety checks and undo; risky actions ask first.
- Any AI provider for everything else; switch models by voice or from the chat box.
- Skills: video editing, captions, social media, content, thumbnails, research, and more.
- "Install this GitHub repo and use it".
- On-screen drawing: arrows, circles, highlights, numbered steps, charts and diagrams on your screen.

Not tried on real hardware yet (first test is yours): the microphone and wake word, local models on a GPU,
and how the drawings look on screen.

## One-time setup
1. Install **uv**: `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"` (then open a new terminal).
2. Install **FFmpeg** (needed by the video skills): `winget install Gyan.FFmpeg` (then open a new terminal).
3. Get the code: `git clone -b develop https://github.com/murali2212/kairo-ai.git` and `cd kairo-ai`.
4. Install: `uv sync --extra assistant --extra windows`.

The first run builds the orb and the screen overlay with the compiler that ships with Windows
(`desktop\orb\build.cmd`, `desktop\overlay\build.cmd`). You don't need to do that by hand.

## Run
`scripts\windows\start-kairo.cmd`, or `uv run kairo assistant run`.

- Say **"Hey Kairo, open Spotify"** (or "Hey Kairo", pause, then the command). The orb shows,
  Kairo acts, and the orb speaks the reply. You can also type in the terminal window.
- **Double-click the orb** to open the chat box: message Kairo, pick the model at the top
  (Auto, Local, or one model for everything), approve risky actions with a click.
- Add a key by typing "add my Anthropic key" (or OpenAI, Google, ...): a secure box appears in
  the chat and the key goes to Windows Credential Manager. Without a key, instant commands still
  work; open questions need a model.
- Say "switch to local" once Ollama is installed (`uv run python -m kairo.local plan`).
- Ask it to show you: "I don't know how to change my wallpaper, guide me" draws arrows and steps
  on screen. "Clear the screen" removes them.
- "Install github.com/<owner>/<repo> and use it": Kairo inspects the repo first, tells you what it
  is and any risks, and installs only after you approve.
- **Stop**: say or type "stop" to cancel the current thing. **Panic stop** halts everything: say "panic", press
  **Ctrl+Alt+End**, or click **Stop all** in the chat box. Say "resume" (or click Resume) to continue.

## Settings
`desktop\orb\OrbSettings.txt`: wake phrases, sensitivity, `speak_replies`, `command_wait`.
Restart Kairo after changing it.

## Notes
- Windows speech recognition must be available (Settings > Time & language > Speech).
- Voice commands from the orb are not voice-verified, so risky actions ask for a click in the chat box.
- Kairo's own streaming voice engine (`kairo.voice`) is built but off by default; it needs a trained
  "hey kairo" model and keys or local speech models.
- If nothing is drawn on screen: check the Kairo terminal for "screen overlay not found", and run
  `desktop\overlay\build.cmd`. The overlay's self-test: `desktop\overlay\KairoOverlay.exe --selftest out.png`
  writes `out.png.txt` with PASS/FAIL lines.
