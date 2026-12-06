# Set up Kairo on this Windows laptop (full environment, then verify it works)

You are Claude Code running on the owner's Windows laptop. You know nothing about this project yet, so read this whole
message first. The owner is **Murali**. Do the work yourself in this terminal: install what is missing, run the commands,
read the output, fix problems, and verify. Do not just describe steps.

## What Kairo is
**Kairo** is an instant, voice-first "Jarvis" assistant for Windows that Murali is building. Public repo:
`https://github.com/murali2212/kairo-ai`. **Use the `develop` branch** (the `main` branch only has an old first import).
You say "Hey Kairo, ..." to an orb (a small floating globe). Kairo understands, controls the PC (apps, windows, volume,
files, typing, clicking), draws arrows/charts on screen, edits video with FFmpeg skills, installs GitHub repos as tools, and
works with any AI provider (ElevenLabs for voice; Anthropic, OpenAI, Google, Groq, Cerebras or local models through Ollama
for thinking). A safety layer called Guardian checks every action; risky ones ask the owner first.

It is mostly Python (managed by **uv**) plus two small C# programs built with the compiler that ships with Windows:
`desktop\orb\OrbPopup.cs` (the orb: wake phrase "hey kairo", Windows speech) and `desktop\overlay\KairoOverlay.cs`
(on-screen drawing). `scripts\windows\start-kairo.cmd` builds both on first run, then starts Kairo.

## Where to put it
The owner has a folder on the **C: drive** called something like **"Murli project"** (the spelling may differ: "Murali
project"). If your current directory is already inside it, use that. Otherwise find it:
`Get-ChildItem C:\ -Directory -Filter "*Mur*" -ErrorAction SilentlyContinue`. If there is more than one match, show the list
and ask the owner which one. Clone Kairo **inside** that folder as `kairo-ai`:
`<that folder>\kairo-ai`. Never put it on D: and never delete or overwrite anything already in the folder.

## What to install (check first with `Get-Command`; install only what is missing)
1. **Git**: `winget install --id Git.Git -e`
2. **uv** (it installs Python itself; the project needs Python 3.11 to 3.13):
   `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
3. **FFmpeg** (the video skills): `winget install --id Gyan.FFmpeg -e`
4. **Ollama** (optional, for local models; ask the owner before installing because the models are large):
   `winget install --id Ollama.Ollama -e`

After installing, refresh PATH inside your own session so you do not need a restart:
`$env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [Environment]::GetEnvironmentVariable("Path","User")`.
Then confirm `git --version`, `uv --version`, `ffmpeg -version`.
Do NOT change Windows Defender, UAC, firewall or the system execution policy, do not edit the registry, and do not install
anything not listed here without asking.

## Build and run
```
git clone -b develop https://github.com/murali2212/kairo-ai.git
cd kairo-ai
uv sync --extra dev --extra assistant --extra windows
```
Optional voice-engine extras (Kairo's own streaming voice; try it, and if one package fails to build, skip that package,
say which, and continue): `uv sync --extra dev --extra assistant --extra windows --extra voice-engine --extra voice-local`.

Then:
1. `desktop\orb\build.cmd` and `desktop\overlay\build.cmd`. Both must print "Built ...exe". The compiler lives under
   `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe`; if it is missing, tell the owner.
2. Overlay self-test: `desktop\overlay\KairoOverlay.exe --selftest out.png`, then read `out.png.txt`. Expect lines of PASS and
   `SELFTEST OK`. (It is a Windows GUI program: wait for it to finish, then read the file.)
3. Run the tests on this machine, including the Windows-only ones that never ran before:
   `uv run pytest tests/assistant tests/guardian tests/reflex tests/router tests/hands tests/voice tests/models tests/local tests/extend tests/mcp tests/eyes tests/skillpack tests/redteam -q -p no:cacheprovider -m "not live and not cloud and not hub"`.
   Report counts. For any failure, read the error, find the cause, fix it if it is a real bug (small, careful change plus a
   test), or explain clearly if it is an environment problem.
4. Start it: `scripts\windows\start-kairo.cmd`. Expect a tray icon near the clock and no red errors in the console.
   Also try the text mode: `uv run kairo assistant run --text`, type `open notepad`, `volume 30`,
   `what's 15 percent of 2400`, and check the results.

## Windows settings to check (tell the owner what to switch, do not change security settings yourself)
- Microphone access: Settings > Privacy & security > Microphone: on, and "Let desktop apps access your microphone" on.
- Speech: Settings > Time & language > Speech: a speech language (English) is installed.
- Edge is used for the chat box window; confirm `msedge.exe` exists.

## API keys
Never ask the owner to paste a key into this chat and never write a key to a file, log or commit. Keys are added inside
Kairo: say or type "add my ElevenLabs key" (also Anthropic, OpenAI, Google, Groq, Cerebras) and a secure box appears in the
chat window; the key goes to Windows Credential Manager. Tell the owner which keys they will want: an ElevenLabs key for
voice, and at least one fast model key (Groq or Cerebras, both have free tiers) plus a strong model key for hard tasks.

## Optional: local models
If the owner agrees: `uv run python -m kairo.local scan`, `recommend`, `plan`, then `doctor`. Report the GPU found, the
recommended models, and the speed measured.

## Rules
- Keep everything inside the project folder, except the tools listed above.
- Do not push to GitHub unless the owner asks. If asked, use a new branch, never force-push, and never commit keys.
- Use the repo's own docs when stuck: `CLAUDE.md`, `docs\QUICKSTART-WINDOWS.md`, `docs\TEST-GUIDE.md`,
  `docs\progress\STATUS.md`.
- Be economical: run commands, read short outputs, fix one thing at a time.
- If something cannot be verified, say so plainly.

## When the environment works
Give the owner a short report: what was installed (with versions), test counts, whether the orb, overlay and text mode work,
what is still missing (keys, mic permission, speech language), and the exact next steps. Then ask whether to continue with
the improvement task in `docs\CLAUDE-CODE-PROMPT.md` (real-time voice, speed, orb behaviour, Microsoft Store and Chrome
tasks). Do not start that task until the owner says yes.
