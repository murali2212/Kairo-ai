# Kairo build status (updated 2026-12-03)

Goal: an instant, voice-first Jarvis-style assistant for Windows. Any API key or local model, full
PC control with safety, learns what you repeat, teaches by drawing on screen, installs repos on request.
Design: `docs/KAIRO_SPEC.md`. Try it on Windows: `docs/QUICKSTART-WINDOWS.md`.

## Done and merged into `develop`
| Part | Package | Notes |
|---|---|---|
| Assistant core | `kairo.assistant` | bus, executor (every action goes through Guardian), brain/LLM loop, tasks, UI protocol, chat page, `/orb/ask` |
| Guardian | `kairo.guardian` | risk levels, PowerShell/cmd analysis, rules, hash-chained audit, undo, panic. Fails closed |
| Reflex + Router | `kairo.reflex`, `kairo.router` | zero-AI commands, learned replays, shortcuts, routing |
| Hands | `kairo.hands` | Windows control + simulated desktop; live tests pass on windows-latest |
| Models + Local | `kairo.models`, `kairo.local` | 18 providers, fallback, key vault, switch by voice or in the chat box; local setup untested (needs GPU laptop) |
| Voice | `kairo.voice` | streaming STT/TTS, VAD, smart turn, barge-in, voice ID, echo cancel. **Off by default** (`assistant.voice_engine`): the orb uses Windows speech today. Needs a trained "hey kairo" model and keys/models |
| Extend | `kairo.extend` | inspect/install/list/remove a GitHub repo as tools, skills or MCP server; secrets scrubbed from its servers |
| Desktop orb + chat box | `desktop/orb`, `assistant/web.py`, `static/chat.html` | Murali's orb, "hey kairo", double-click opens a chat box with a model picker |
| Safety hardening | `kairo.security.confirm` | inherited `kairo ask` / server agents no longer auto-approve confirmations |
| Panic stop | `brain.py`, `web.py`, `OrbPopup.cs`, `chat.html` | three triggers: say "panic"/"emergency stop", Ctrl+Alt+End (orb hotkey), Stop all button in the chat box; halts everything until "resume"; cannot be overridden by a taught shortcut or swallowed by a pending confirmation |
| Skills | `skills/`, `kairo.skillpack` | 22 first-party skills (video editing, captions, social media, content, thumbnails, research, resource gathering with license checks, screen teaching, power-user, documents, repo install and more) with real FFmpeg/image/download tests; `skills.list`/`skills.use`; the brain injects the top matches. FFmpeg must be installed on the PC |
| On-screen drawing | `desktop/overlay`, `kairo.eyes` | transparent click-through overlay on every monitor (arrows, circles, highlights, steps, charts, diagrams); Kairo starts it. Compiled and self-tested (pixel checks) on windows-latest; Python drawing toolkit + `overlay.draw`/`clear`, `screen.capture`/`ocr` tools |

## Known residual risks (accepted, documented)
- Keystroke route into a terminal is a deny-list: `apps.open PowerShell` then typing `del <file>` then Enter is still auto-allowed (needs focused-window awareness).
- Guardian's protected Kairo state folders are the default locations; a custom `KAIRO_HOME` is not protected.
- An API key with no known prefix inside an utterance over 400 characters can reach the model.
- Unknown voices can still run L1 actions (voice ID is enforced for L2 confirmation only).
- Guardian rules files are not loaded by the daemon yet (default policy only).
- Not yet tried on real hardware: mic, wake word, GPU/local models, how the overlay looks on screen.

## Not started
| Part | State | Remaining |
|---|---|---|
| Final polish | not started | run on the laptop and fix what real use shows |
| Red-team pass | `tests/redteam/` | independent attack pass: 14 findings fixed with regression tests (Kairo's own state files, keystroke route into a terminal, move/copy write checks, runnable extensions, taint gaps, secrets in history/tool results, taught shortcuts overriding stop/undo, undo skipping Guardian, long-command prompts, MCP env, local web edge cases). Everyday actions still run instantly |

## Tests
Full suite 13,382 passed / 0 failed (Linux). Windows CI (`Kairo on Windows`): runs the assistant layer on a real
Windows desktop; the last known failure (a stale test path) is fixed.

## Working agreement (token budget)
One agent at a time, small integration fixes done directly, area tests while iterating, full suite once, CI
failures read through annotations only. See "How to resume".

## How to resume
1. Say "continue Kairo". Check `date -u` against the usage limit first.
2. QA/red team, then the final report.
3. Laptop checklist: tests marked `windows_only`, `needs_gpu`, `needs_mic`; try the orb with a real mic.
