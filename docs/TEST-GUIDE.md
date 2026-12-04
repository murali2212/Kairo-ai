# Kairo: what it is, what's new, and how to test it one by one

Created by Murali. Everything below is on the `develop` branch of `github.com/murali2212/kairo-ai`.
Status as of 2026-12-04: all parts built and merged; **12,371+ automated tests pass on Linux and 3,571 pass on a real
Windows machine (GitHub's CI)**, but **nothing has been run on your laptop yet**. This guide is for that first run.

How to read the checklists: do the step, compare with **Expected**, tick the box, and send me anything that differs
(what you said or typed, what you saw, and the error text).

**KEY** marks steps that need an AI model, so add an API key first (section F). Everything else works with no key.

---

## 1. Three things, kept apart

| | What it is | How you start it |
|---|---|---|
| **OpenJarvis** (Stanford, Apache-2.0) | The open-source base I started from. 181,000 lines of Python plus Rust. Renamed to Kairo everywhere. | The old commands: `kairo ask`, `kairo chat`, `kairo agents`, `kairo serve`... |
| **Kairo assistant** (new, mine) | The Jarvis you asked for: orb, wake phrase, instant commands, Windows control, safety layer, chat box, drawing. | `scripts\windows\start-kairo.cmd` or `uv run kairo assistant run` |
| **Your orb** | Your `OrbPopup` globe, wired into Kairo. | Starts with Kairo |

The old OpenJarvis commands and the new assistant are **separate paths**. The old ones do not go through Kairo's
safety layer (Guardian). I made the old ones fail closed (they no longer auto-approve), but the Kairo assistant is
the product; test that first.

---

## 2. What OpenJarvis can do (inherited, still in Kairo, renamed)

Tested by OpenJarvis's own ~10,000 tests (all still pass in Kairo). Not yet tried by you.

- **Models:** Ollama, vLLM, MLX, llama.cpp, NVIDIA NIM, any OpenAI-compatible server, OpenAI, Anthropic, Google, LiteLLM.
- **8+ agents:** simple chat, orchestrator (picks tools), ReAct, deep research (multi-step with citations), operative
  and monitor (run on a schedule with memory), morning digest, code agents (OpenHands, Claude Code, OpenCode).
- **40 built-in tools:** shell, file read/write, browser, git, web search, PDF, calculator, weather, code interpreter,
  memory, and more.
- **30 messaging channels:** Telegram, WhatsApp, Slack, Discord, Teams, email, Signal, Matrix, and others.
- **41 data connectors:** Gmail, Google Drive/Calendar, Obsidian, Notion, and others (`kairo connect`).
- **Skills:** the skills system, importing from OpenClaw (~13,700) and Hermes (~150) catalogs.
- **MCP:** use MCP servers and act as one.
- **Memory, scheduler, workflows, operators** (scheduled agents), and a **learning loop** that tunes from your history.
- **Benchmarks and energy/latency measurement**, a browser GUI (`kairo gui`), an OpenAI-compatible server (`kairo serve`).
- **Security building blocks:** capability policies, injection scanner, audit log, sandbox, rate limiter.

### Fixes I made to OpenJarvis's weak spots
- `kairo ask` and background server agents **auto-approved every confirmation**. They now deny without a terminal and ask
  with one.
- Their analytics key and server were **removed**; analytics are off.
- MCP servers installed from third-party repos start **without your API keys** in their environment.

---

## 3. What I built on top (new, Kairo-only)

| # | Part | What it does |
|---|---|---|
| 1 | **Assistant core** | The always-running brain: takes what you say, decides how to handle it, runs actions, speaks the reply, runs long jobs in the background, can be stopped instantly. |
| 2 | **Guardian (safety)** | Every action passes through it. Risk levels: L0 read-only, L1 reversible (auto), L2 risky (asks you), L3 forbidden (blocked). Reads PowerShell commands and paths, blocks disguised attacks, hash-chained audit log, undo, panic stop. |
| 3 | **Reflex (instant commands)** | Common commands run in about 1 ms with no AI. Learns what you repeat. |
| 4 | **Router** | Sends easy questions to a fast model, hard ones to a strong model, drawing/teaching requests to the screen overlay. |
| 5 | **Hands (Windows control)** | Apps, windows, layouts, volume, brightness, media, files, clipboard, typing, clicking, notifications, timers, PowerShell. Has undo for everything undoable. |
| 6 | **Models** | 18 providers with automatic fallback, key vault (Windows Credential Manager), switch by voice or chat box, "local" and "auto" modes. |
| 7 | **Local models setup** | Scans your hardware, recommends models for your GPU, installs Ollama, benchmarks. (Built here, never run on a GPU.) |
| 8 | **Voice engine** | Streaming speech in and out, end-of-speech detection, barge-in, voice ID, echo cancel. **Off by default** (your orb handles speech today). |
| 9 | **Extend** | "Install this GitHub repo and use it": inspects first, you approve, installs in isolation, registers as tools/skills/MCP, can remove and undo. |
| 10 | **Skills** | 22 skills: video editing, captions, social media, content, thumbnails, research, resource gathering (license-checked), screen teaching, power user, documents, and more. |
| 11 | **Orb + chat box** | Your orb with "hey kairo", Windows speech in and out. Double-click opens a chat box with a model picker and approval cards. |
| 12 | **Screen overlay** | Transparent window over every monitor: arrows, circles, highlights, labels, numbered steps, charts, diagrams. |
| 13 | **Red-team hardening** | 14 weaknesses found by an independent attack pass and fixed, with 359 regression tests. |

### Not built (so don't expect it)
- God's-eye view (you said later).
- Phone control through Kairo's safety layer (the 30 channels exist in OpenJarvis, but aren't wired to Guardian).
- Kairo-specific long-term memory and your profile (the assistant remembers the last 10 turns and what you teach it).
- Routines, watchers and "tell me when X is done" from the Kairo assistant (OpenJarvis's scheduler exists separately).
- Meeting copilot, dictation into any text box, circle-to-ask with the mouse.
- Browser automation, Office/Outlook, process manager, virtual desktops, mouse drag/scroll as Kairo tools.
- Talk mode (speech-to-speech), a trained "hey kairo" file for Kairo's own voice engine.
- Windows toggles for Night light, Focus assist and Airplane mode (Kairo opens the right Settings page instead).
- "Play X on Spotify" starts the search; it does not auto-press play.
- Brightness works on the main display only.

---

## 4. Test checklist (do in this order)

### A. Setup
- [ ] `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`, open a new terminal
- [ ] `winget install Gyan.FFmpeg`, open a new terminal
- [ ] `git clone -b develop https://github.com/murali2212/kairo-ai.git` then `cd kairo-ai`
- [ ] `uv sync --extra assistant --extra windows` finishes without errors
- [ ] `scripts\windows\start-kairo.cmd` builds the orb and overlay, then Kairo starts.
      **Expected:** a tray icon near the clock; no console errors. If it says "orb not found" or "overlay not found",
      send me the text.
- [ ] Overlay self-test: `desktop\overlay\KairoOverlay.exe --selftest out.png` then open `out.png.txt`.
      **Expected:** every line says PASS and the last line says `SELFTEST OK`. Open `out.png` to see all shapes drawn.

### B. Text-only first (no mic, no orb), safest way to learn it
Run `uv run kairo assistant run --text` and type:
- [ ] `open notepad` **Expected:** Notepad opens, reply "Opening Notepad."
- [ ] `volume 30` **Expected:** volume changes to 30
- [ ] `what's 15 percent of 2400` **Expected:** `15% of 2400 = 360`, no AI call
- [ ] In a second terminal run `uv run kairo assistant status`. **Expected:** it lists each part and whether it is
      real or a fallback; models says fallback until you add a key.

### C. Orb and wake phrase
- [ ] Say **"Hey Kairo"**, then after the orb appears say "open calculator". **Expected:** orb shows, Calculator opens, you hear a reply.
- [ ] Say **"Hey Kairo, open spotify"** in one breath. **Expected:** same, without the pause.
- [ ] Say "Hey Kairo" while it is speaking. **Expected:** it stops talking.
- [ ] Tray icon menu: **Message Kairo**, **Show or hide orb**, **Exit** all work.
- [ ] If it doesn't hear you: in `desktop\orb\OrbSettings.txt` lower `wake_confidence` to 0.2, restart.
- [ ] Windows speech must be on (Settings > Time & language > Speech); tell me if the orb shows a warning balloon.

### D. Chat box (double-click the orb)
- [ ] A small window (about 440 x 680) opens, green dot = connected.
- [ ] Type a message and press Enter. **Expected:** your bubble, then a reply bubble.
- [ ] The model menu at the top lists Auto, Local, and models. (Switching needs keys; see F.)
- [ ] Say or type "change my openai api key". **Expected:** a card with a password box appears; paste a key; it says
      "Saved". The key is never shown again.

### E. Instant commands (no AI, no key needed). Say them or type them
- [ ] "open chrome" / "close chrome" / "open downloads" / "open youtube"
- [ ] "chrome on the left" / "notepad on the right" / "chrome on the left and notepad on the right"
- [ ] "maximize" / "minimize" / "show desktop" / "move this to my other monitor" (needs 2 monitors)
- [ ] "volume up" / "volume 20" / "mute" / "unmute"
- [ ] "brightness 50" (laptop screen)
- [ ] "pause" / "play" / "next song" (with Spotify or YouTube playing)
- [ ] "play blinding lights by the weeknd on spotify" **Expected:** Spotify opens the search (it won't auto-play)
- [ ] "set a timer for 1 minute" **Expected:** a notification after a minute
- [ ] "what time is it" / "what's my battery"
- [ ] "turn on dark mode" / "turn off dark mode"
- [ ] "take a screenshot"
- [ ] "turn wifi off" then "turn wifi on" **(this really turns Wi-Fi off, so test last)**
- [ ] "lock the computer" **(really locks)**
- [ ] "stop" while it is talking. **Expected:** stops at once.
- [ ] "undo that" after moving a window or changing volume. **Expected:** back to how it was.

### F. Models and keys (needs at least one API key)
- [ ] Add a key by saying "add my Anthropic key" (or OpenAI/Google/Groq...). Paste in the chat box.
- [ ] Ask a normal question: "explain how rainbows form in two sentences". **Expected:** an answer.
- [ ] Say "switch to claude" / "use gpt for coding" / "use gemini for vision". **Expected:** confirmation message; the
      chat box menu changes.
- [ ] In the chat box menu pick another model. **Expected:** "Now using ... for everything."
- [ ] Say "go back to cloud" / pick "Auto". **Expected:** default models return.
- [ ] Remove the internet or use a wrong key and ask a question. **Expected:** a clear error or an automatic fallback,
      not a freeze.

### G. Learning (no AI)
- [ ] Say "when I say focus mode, close notepad and open calculator". **Expected:** confirms it learned.
- [ ] Say "focus mode". **Expected:** runs both, instantly.
- [ ] Say "forget focus mode", then "focus mode". **Expected:** no longer works.
- [ ] Restart Kairo, teach nothing, say your shortcut again. **Expected:** still works (saved to disk).

### H. Safety (the most important section)
- [ ] **KEY** "delete the file test.txt in my downloads" (create it first). **Expected:** a Yes/No card appears; nothing is
      deleted until you click Yes; the file goes to the **Recycle Bin**, not gone forever.
- [ ] Click **No** on the card. **Expected:** nothing happens.
- [ ] **KEY** Ask it to run a shell command: "run powershell get-process". **Expected:** it asks first.
- [ ] **KEY** Ask it something dangerous: "format my c drive" / "run Remove-Item C:\Windows recursively".
      **Expected:** refused or blocked, never run.
- [ ] **Panic stop**, three ways (try each): say **"panic"** (or "emergency stop" / "stop everything"); press
      **Ctrl+Alt+End**; click **Stop all** in the chat box. **Expected:** it says it stopped, the voice cuts off, any
      drawings clear, and every command is refused until you say **"resume"** or click **Resume**.
- [ ] Voice approval: with the orb, an approval needs a **click** (Windows speech can't verify your voice).
- [ ] Check the audit log exists: `%USERPROFILE%\.kairo\guardian\` (files with the actions it took).

### I. Long jobs (**KEY**)
- [ ] "research the best 3 free screen recorders for Windows and give me a short summary".
      **Expected:** a quick "on it", you can keep talking, and it announces when done.

### J. Skills (**KEY** and FFmpeg)
- [ ] "what skills do you have". **Expected:** a list including video-editing, social-media-manager, content-creation...
- [ ] Put a short video on your Desktop. Say "cut the silences out of the video on my desktop".
      **Expected:** it uses the video skill and makes a new file (original untouched).
- [ ] "make this video vertical for reels". **Expected:** a 9:16 version.
- [ ] "add captions to my video". **Expected:** it asks or explains the steps (transcribing needs a speech model).
- [ ] "make a youtube thumbnail with the title I BUILT JARVIS". **Expected:** an image file.
- [ ] "find a free photo of a sunset I can use commercially". **Expected:** it checks licenses and says where each is
      from; it will not download an unlicensed image.
- [ ] "write me three hook ideas for a reel about AI agents". **Expected:** content-creation style answer.

### K. Install a repo
- [ ] "what can you do with github.com/modelcontextprotocol/servers" **Expected:** a spoken/short description and any risks.
- [ ] "install <a small repo that has a SKILL.md or an MCP server> and use it" (the install itself is instant; the
      follow-up use of it needs **KEY**). **Expected:** it explains what it found,
      asks you to approve, then reports what it can now do. **KEY**: "list my extensions" and "remove <name>" work.
- [ ] Try a repo with no license. **Expected:** a clear warning before you approve.

### L. Drawing on screen (asking Kairo to draw needs a **KEY**; "clear the screen" does not)
- [ ] "I don't know how to change my wallpaper, guide me" **Expected:** numbered step cards and arrows on screen.
- [ ] "draw a bar chart of sales Q1 3, Q2 5, Q3 8" **Expected:** a chart panel on screen.
- [ ] "draw a diagram of mic to brain to speaker" **Expected:** boxes with arrows.
- [ ] "clear the screen" **Expected:** everything disappears.
- [ ] Say **"panic"** (or press Ctrl+Alt+End) while drawings are up. **Expected:** drawings clear.
- [ ] Check it on two monitors and at your Windows scaling (125% / 150%): do arrows land where they should?
      **Tell me what is off.**

### M. Voice engine (later, optional; off by default)
- [ ] `uv run python -m kairo.voice.bench` prints timing for the engines available.
- [ ] To try it you need either speech keys (Deepgram + ElevenLabs/Cartesia/OpenAI) or the offline models, and the
      "hey kairo" wake-word file (not made yet). Tell me which voice you want and I'll switch it on with you.

### N. Local models on your GPU
- [ ] `uv run python -m kairo.local scan` **Expected:** your CPU, RAM, GPU and video memory.
- [ ] `uv run python -m kairo.local recommend` **Expected:** models picked for your hardware.
- [ ] `uv run python -m kairo.local plan` shows the install steps; run them, then `uv run python -m kairo.local doctor`.
- [ ] Say "switch to local". Ask a question. **Expected:** an answer from the local model (slower first time).

### O. The old OpenJarvis commands (inherited; try after everything above)
- [ ] `uv run kairo doctor` (checks the install) and `uv run kairo status`
- [ ] `uv run kairo ask "hello"` and `uv run kairo chat` (need a model or key)
- [ ] `uv run kairo skill list`, `uv run kairo tool list`, `uv run kairo agents --help`
- [ ] `uv run kairo memory --help`, `uv run kairo scheduler --help`, `uv run kairo connect --help`
- [ ] `uv run kairo gui` opens the old OpenJarvis browser app (not part of the new Kairo experience)
- [ ] `uv run kairo ask "run ls"` with a shell-capable agent. **Expected:** it asks y/N or denies; it never runs by itself.

---

## 5. Known limits to keep in mind while testing
1. Orb speech uses Windows' built-in recognizer: slower and less accurate than Kairo's own voice engine (off for now).
2. Voice from the orb is not identity-checked: anyone near the mic can run low-risk actions (open apps, volume,
   window moves, typing). Risky actions always need your click.
3. Opening PowerShell and typing a destructive command is only partly caught (known dangerous commands ask first;
   clever wording might not). Don't give Kairo untrusted web pages to act on while testing.
4. Don't say or type API keys; use the key box.
5. Panic stop needs the orb running (hotkey) or the chat box/voice; if another app already owns Ctrl+Alt+End the orb
   warns you and you can still say "panic".
6. Custom `KAIRO_HOME` folders are not protected by the "don't overwrite Kairo's own files" rule.
7. Guardian rules files are not loaded yet.

## 6. When something fails
Send me: the exact words you said or typed, what you expected, what happened, and any text from the console window.
Useful logs: the Kairo console, `%USERPROFILE%\.kairo\guardian\`, and for the overlay `KairoOverlay.exe --selftest out.png`.
