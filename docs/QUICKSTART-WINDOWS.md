# Try Kairo on Windows (early build)

What works today: the orb with the "Hey Kairo" wake phrase, instant commands (apps, windows,
volume, brightness, media, timers, math, shortcuts you teach), Windows control with safety
checks and undo, any AI provider for everything else, and a chat box.
Still being built: Kairo's own fast voice engine, on-screen drawing, skills, "install this repo".

## One-time setup
1. Install **uv**: `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"` (then open a new terminal).
2. Get the code: `git clone -b develop https://github.com/murali2212/kairo-ai.git` and `cd kairo-ai`.
3. Install: `uv sync --extra assistant --extra windows`.
4. Build the orb (uses the compiler built into Windows): `desktop\orb\build.cmd`.

## Run
`scripts\windows\start-kairo.cmd`, or `uv run kairo assistant run`.

- Say **"Hey Kairo, open Spotify"** (or "Hey Kairo", pause, then the command). The orb shows,
  Kairo acts, and the orb speaks the reply. You can also type in the terminal window.
- **Double-click the orb** to open the chat box: message Kairo, pick the model at the top
  (Auto, Local, or one model for everything), approve risky actions with a click.
- Add a key by typing "add my Anthropic key" (or OpenAI, Google, ...): a secure box appears in
  the chat and the key goes to Windows Credential Manager. Without a key, instant commands still work; open questions need a model.
- Say "switch to local" once Ollama is installed (`uv run python -m kairo.local plan`).
- **Stop**: say or type "stop". Say or type "resume" after a full stop.

## Settings
`desktop\orb\OrbSettings.txt`: wake phrases, sensitivity, `speak_replies`, `command_wait`.
Restart Kairo after changing it.

## Notes
- Windows speech recognition must be available (Settings > Time & language > Speech).
- Voice commands from the orb are not voice-verified, so risky actions ask for a click in the chat box.
