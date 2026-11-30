# Kairo: Product & Technical Specification

> **Kairo** (from *kairos*, "the perfect moment") is a Windows-first, voice-first personal AI assistant.
> It answers instantly, works with any AI provider or local model, and can operate your whole computer safely.

Status: **v1.0 spec, approved direction, pre-build** · Platform focus: **Windows 10/11** · License (planned): Apache-2.0

---

## Table of contents

1. [Vision and goals](#1-vision-and-goals)
2. [Performance targets](#2-performance-targets)
3. [What we reuse and what we build](#3-what-we-reuse-and-what-we-build)
4. [System architecture](#4-system-architecture)
5. [Life of a request](#5-life-of-a-request)
6. [Component specs](#6-component-specs)
   - 6.1 Kairo Voice (real-time duplex voice engine)
   - 6.2 Reflex (instant fast path and learned replay)
   - 6.3 Router
   - 6.4 Model layer (any API key, any local model)
   - 6.5 Hands (Windows computer control)
   - 6.6 Eyes (screen intelligence)
   - 6.7 Agents and task board
   - 6.8 Memory
   - 6.9 Routines, watchers and proactive help
   - 6.10 Guardian (safety and permissions)
   - 6.11 Desktop app
   - 6.12 Remote access (phone)
   - 6.13 Observability
7. [Tech stack](#7-tech-stack)
8. [Repository layout](#8-repository-layout)
9. [Configuration](#9-configuration)
10. [Testing and reports](#10-testing-and-reports)
11. [Build phases and acceptance criteria](#11-build-phases-and-acceptance-criteria)
12. [Risks and mitigations](#12-risks-and-mitigations)
13. [Glossary](#13-glossary)

---

## 1. Vision and goals

**One sentence:** say what you need, and Kairo does it on your Windows PC instantly, the way JARVIS would.

### Goals
| # | Goal | What it means in practice |
|---|---|---|
| G1 | **Instant** | Common commands finish in under 0.3 s; conversation starts speaking in about 0.5 s; repeated tasks need no AI at all. |
| G2 | **Natural voice** | Wake word, talk over it, interrupt it, it never cuts you off mid-thought; feels like a phone call, not a walkie-talkie. |
| G3 | **Any brain** | Works with any API key (OpenAI, Anthropic, Google, Groq, OpenRouter, DeepSeek, Mistral, xAI, Together and more) and any local model (Ollama, LM Studio, llama.cpp, vLLM). Mix them per task. |
| G4 | **Full Windows control** | Apps, windows, files, settings, browser, any app's buttons and text, screen understanding, mouse and keyboard. |
| G5 | **Manages every task** | Quick commands, long multi-step jobs in the background, research, coding, routines, reminders, watchers. |
| G6 | **Learns you** | Remembers preferences, facts, and how you like things done; turns repeated requests into instant reflexes. |
| G7 | **Safe with full power** | Only your voice can run system actions; risky actions ask first; everything is logged and undoable; one key stops everything. |
| G8 | **Private by default** | Local-only mode available; analytics off; keys in Windows Credential Manager. |
| G9 | **Tested and measured** | Every feature has automated tests; every phase ships an HTML report with pass/fail, coverage and latency numbers. |

### Non-goals for v1
- macOS and Linux desktop control (the architecture allows it later; the driver interface is OS-neutral).
- Training our own foundation models.
- Mobile apps (phone access is through messaging channels instead).

---

## 2. Performance targets

All numbers are **p50 / p95** on the reference setup (a Windows 11 laptop, cloud "fast" voice profile, unless noted). `kairo bench` measures every one of them.

| Metric | Target p50 | Target p95 |
|---|---|---|
| Hotkey press to "listening" indicator | < 30 ms | < 60 ms |
| End of speech to fast-path action done (e.g. "open Spotify") | < 250 ms | < 400 ms |
| End of speech to learned replay done | < 150 ms | < 300 ms |
| End of speech to first spoken audio (cloud profile) | < 500 ms | < 800 ms |
| End of speech to first spoken audio (local GPU profile) | < 700 ms | < 1100 ms |
| Barge-in: user starts talking to Kairo goes silent | < 150 ms | < 250 ms |
| Spoken "on it" acknowledgement for long tasks | < 400 ms | < 600 ms |
| Kairo core cold start (no local model loaded) | < 3 s | < 5 s |
| Kairo core idle RAM (no local models) | < 350 MB | — |
| Idle CPU while listening for wake word | < 3 % of one core | — |

---

## 3. What we reuse and what we build

### Reused (as dependencies or ported ideas, with credit)
| Source | License | How we use it |
|---|---|---|
| **[OpenJarvis](https://github.com/open-jarvis/OpenJarvis)** (Stanford) | Apache-2.0 | **Pinned dependency via its SDK.** Model engines (cloud and local), agents (orchestrator, deep research, operative, ReAct, CodeAct), memory backends, skills (agentskills.io; imports from OpenClaw and Hermes), MCP client/server, scheduler, 30+ messaging channels, security primitives (capabilities, approval store, taint, injection scanner, audit), telemetry. Not forked. |
| **[atticus-mac](https://github.com/SaarthurR/atticus-mac)** | MIT | **Ideas and logic ported into Kairo's own code:** learn-once-then-replay, no-AI instant commands, easy/work/show routing with escalation, risky-action patterns, circle-to-ask, point-at-screen, teach-me drawings, dictation, Meeting Copilot, watchers, fake-OS test harness. |
| **[atticus-windows](https://github.com/FindlayHi/atticus-windows)** | (verify before reuse) | Reference for Windows-specific control code. Reviewed in Phase 3. |
| **[Pipecat Smart Turn v3.2](https://github.com/pipecat-ai/smart-turn)** | BSD-2 | End-of-turn detection from raw audio (8 MB ONNX). |
| **Silero VAD** | MIT | Voice activity detection. |
| **openWakeWord** | Apache-2.0 | Custom "Hey Kairo" wake word. |
| **sherpa-onnx** | Apache-2.0 | Windows-friendly local speech runtime (streaming STT, TTS, VAD, speaker ID) on ONNX Runtime. |
| **Kyutai** ([moshi](https://github.com/kyutai-labs/moshi), [delayed-streams-modeling](https://github.com/kyutai-labs/delayed-streams-modeling)) | MIT / Apache; weights CC-BY 4.0 | Design lessons from full-duplex Moshi; Kyutai TTS and Pocket TTS as local voice options; optional "talk mode". |

### Built new (the parts no existing project has)
1. **Kairo Voice**: real-time duplex voice engine with barge-in, echo cancellation, speculative start, voice ID.
2. **Reflex**: the zero-AI fast path and learned-replay engine, generalized for Windows.
3. **Hands**: complete Windows control driver (UI Automation, Win32, WinRT, PowerShell).
4. **Eyes**: cross-app screen intelligence for Windows.
5. **Guardian**: unified safety layer (risk levels, spoken confirmation, voice-ID gate, undo journal, panic key).
6. **Kairo Desktop**: Tauri overlay, tray, hotkeys, task board, settings.
7. **Kairo Local**: hardware-aware local model installer and doctor.
8. **Test infrastructure**: fake-Windows simulator, audio fixtures, latency bench, report generator.

### Lessons from Moshi, and how Kairo does better
Moshi is a single 7B speech-to-speech model that listens and talks at once (about 200 ms on an L4 GPU). Kairo keeps a modular chain (STT, LLM, TTS) so it can use tools and any brain, but recreates Moshi's *feel*:

| Moshi trait | Kairo equivalent | Where Kairo goes further |
|---|---|---|
| Full duplex (hears while speaking) | Mic stays open while speaking, with echo cancellation | Works on any laptop, CPU-only included |
| Instant reaction | Speculative start on partial transcript plus sub-sentence streaming TTS | Fast path and replay skip the LLM entirely |
| Interruptible | Barge-in stops audio in < 150 ms and trims memory to what was actually heard | Distinguishes "mm-hmm" (keep talking) from a real interruption |
| Inner monologue | Text stream is first-class | Text drives tools, agents, and memory |
| — (no tools, fixed brain, 24 GB GPU, no Windows support) | Tools, any model, Windows-native, custom voices, multilingual cloud voices | Optional local "talk mode" can still use Moshi on a big GPU |

---

## 4. System architecture

```
┌──────────────────────────── KAIRO DESKTOP (Tauri / WebView2) ────────────────────────────┐
│ Overlay box and orb · tray · global hotkeys · settings · task board · logs · onboarding  │
└───────────────────────────────▲──────────────────────────────────────────────────────────┘
                                │ local WebSocket JSON-RPC (127.0.0.1, per-install token)
┌───────────────────────────────┴────────────── KAIRO CORE (Python 3.12 daemon) ───────────┐
│                                                                                           │
│  ┌───────────── KAIRO VOICE ─────────────┐     ┌──────────── EVENT BUS (async) ────────┐  │
│  │ WASAPI in → AEC → wake word → VAD →   │◀──▶│ typed events, back-pressure, tracing   │  │
│  │ Smart Turn → streaming STT → voice ID │     └───────────────▲────────────────────────┘ │
│  │ streaming TTS → WASAPI out (barge-in) │                     │                           │
│  └───────────────────────────────────────┘                     │                           │
│                                                                │                           │
│  ┌──────────── REFLEX ────────────┐  ┌──── ROUTER ────┐  ┌──── GUARDIAN ────────────────┐ │
│  │ ① learned replay (0 AI)        │─▶│ instant / easy │  │ risk levels · confirmations  │ │
│  │ ② instant grammar (0 AI)       │  │ / work / show  │  │ voice-ID gate · undo journal │ │
│  │ ③ hand off                     │  │ / agent        │  │ audit log · panic key        │ │
│  └────────────────────────────────┘  └───────┬────────┘  └──────────────▲───────────────┘ │
│                                              │                           │ every action   │
│  ┌──── BRAIN (fast model, streaming) ────┐   │   ┌──────── HANDS ────────┴──────────────┐ │
│  │ answers, tool calls, quick plans      │◀──┘   │ apps · windows · input · UIA · files │ │
│  └───────────────┬───────────────────────┘       │ system settings · media · clipboard  │ │
│                  │ heavy work                    │ browser · PowerShell · notifications │ │
│  ┌───────────────▼───────────────────────┐       ├──────── EYES ───────────────────────┤ │
│  │ AGENTS & TASK BOARD (via OpenJarvis)  │──────▶│ capture · OCR · UIA tree · vision    │ │
│  │ planner · parallel sub-agents · MCP   │       │ circle-to-ask · point · teach-me     │ │
│  │ Claude Code / Codex / OpenHands       │       └──────────────────────────────────────┘ │
│  └───────────────────────────────────────┘                                               │
│  ┌──── MEMORY ────┐ ┌── ROUTINES & WATCHERS ──┐ ┌──── MODEL LAYER ─────────────────────┐ │
│  │ SQLite + vec   │ │ schedules · triggers ·  │ │ providers · roles · fallback chains  │ │
│  │ profile, facts │ │ "tell me when…"         │ │ key vault · prewarm · cost/latency   │ │
│  └────────────────┘ └─────────────────────────┘ └──────────────────────────────────────┘ │
├───────────────────────────────────────────────────────────────────────────────────────────┤
│                     OPENJARVIS (pinned dependency, imported through its SDK)              │
└───────────────────────────────────────────────────────────────────────────────────────────┘
         Optional sidecars: Ollama / LM Studio / llama.cpp server · moshi-server · MCP servers
```

**Key design rules**
1. **The hot path never waits on heavy code.** Voice, Reflex, Router and Hands live in the always-running Kairo process, warm and preloaded. OpenJarvis agents are only entered for heavy work.
2. **Stream everything.** Audio, transcripts, tokens, tool results and TTS are all streams; no stage waits for the previous one to finish completely.
3. **Every action goes through Guardian.** No tool can touch the system except through the policy check.
4. **Everything is swappable.** STT, TTS, LLM, wake word and control drivers sit behind small interfaces with registries.
5. **Local-first data.** Memory, logs and audio stay on the PC. Cloud calls happen only to the providers you configure.

**Processes on Windows**
| Process | Role | Starts |
|---|---|---|
| `kairo-core.exe` (Python, bundled) | The daemon: voice, brain, tools, memory | At login (Task Scheduler entry), or on demand |
| `Kairo.exe` (Tauri) | UI only; reconnects if core restarts | At login |
| Optional `ollama.exe` / `llama-server.exe` | Local models | Managed by Kairo Local |

---

## 5. Life of a request

### Example A: "Hey Kairo, open Spotify and play Blinding Lights"
| t (ms) | Stage | What happens |
|---|---|---|
| 0 | Wake | openWakeWord fires; overlay shows listening; earcon plays |
| 0–1400 | Speech | Streaming STT emits partials; Reflex pre-parses partials but **does not act** until final |
| 1400 | End of turn | Silero sees silence, Smart Turn confirms completion (~65 ms) |
| ~1480 | Final transcript | Reflex matches the instant grammar: `open_app(Spotify)` + `media.play(query)` |
| ~1490 | Guardian | L1 (reversible), auto-approved, logged |
| ~1600 | Hands | Spotify launched via its AppUserModelID; search URI `spotify:search:...` plays the track |
| ~1650 | Voice | Cached TTS clip "Playing Blinding Lights." (pre-rendered for common replies) |

**End of speech to action ≈ 200 ms, no LLM call.**

### Example B: "Summarize the PDF on my desktop and email it to Priya"
| Stage | What happens |
|---|---|
| End of turn, then the Router | Classifies as `agent`: multi-step, includes sending |
| Ack (< 400 ms) | Fast model streams "On it: reading the PDF now." |
| Task board | Creates task #12, which is visible in the overlay |
| Agent | OpenJarvis orchestrator: `file.find`, `pdf.read`, `llm.summarize` (smart model), `email.draft` |
| Guardian | `email.send` is **L2**: a confirm card plus spoken "Send it to Priya? Say yes." |
| Voice ID | "Yes" is verified as the owner's voice, then it sends |
| Memory | Stores "Priya = priya@...", plus the procedure for later replay |

---

## 6. Component specs

### 6.1 Kairo Voice: the real-time duplex voice engine

**Pipeline (all streaming, 20 ms frames, 16 kHz mono internally, 24/48 kHz output):**
```
Mic (WASAPI shared, low-latency) → resample → AEC (WebRTC APM, far-end = our TTS output)
  → noise suppression → wake word (openWakeWord) [only when idle]
  → Silero VAD → Smart Turn v3.2 (end-of-turn) → streaming STT (partials + finals, word timings)
  → speaker verification (ECAPA embedding vs enrolled owner)
  → transcript events → Reflex / Router
LLM token stream → sentence/phrase chunker → streaming TTS → playback queue → WASAPI out
                                                     ▲ barge-in controller (stop, flush, trim)
```

**Modes**
| Mode | Trigger | Behavior |
|---|---|---|
| Hold-to-talk | `Ctrl+Alt+Space` (configurable) | Listen while held; release ends the turn immediately (no turn detection wait) |
| Wake word | "Hey Kairo" | Hands-free; follow-up window of 8 s with no wake word needed |
| Conversation | "Let's talk" / toggle | Always-open duplex conversation until "that's all" |
| Dictation | Hold `Ctrl+Win` (configurable) | Speech goes into the focused text field, cleaned up (fillers removed, punctuation) |
| Talk mode (optional) | Toggle | Speech-to-speech provider (OpenAI Realtime, Gemini Live, local Moshi) for chit-chat; hands off to the normal chain when an action is needed |

**Latency techniques**
- **Speculative start:** when Smart Turn probability is > 0.6 but not final, prefetch: start the LLM request on the partial transcript; cancel if the user keeps talking. Actions never run speculatively.
- **Phrase-level TTS:** first TTS request at the first natural break of ≥ 4 words (comma or clause), not the full sentence.
- **Pre-rendered clips:** common replies ("Done.", "Opening {app}.", "On it.") cached per voice, with app names rendered on first use.
- **Warm connections:** HTTP/2 or WebSocket sessions to STT, TTS and LLM providers kept open with keep-alive pings.
- **Acknowledgement:** if the Router predicts > 1.5 s to the answer, a short ack is spoken immediately.

**Barge-in and backchannels**
- While Kairo speaks, VAD + AEC keep listening. User speech of > 250 ms with verified owner voice causes Kairo to **stop within 150 ms**, flush the TTS queue, and record only the words actually played (using TTS word timings) into the conversation history.
- Short backchannels ("mm-hmm", "yeah", "ok") under 600 ms with no new content **do not interrupt**.
- "Stop" / "Wait" / "Cancel" are hard interrupts that also cancel running fast actions.

**Voice profiles (auto-selected by `kairo voice bench`, switchable in Settings)**
| Profile | STT | TTS | Notes |
|---|---|---|---|
| **Cloud Fast** (default) | Deepgram streaming | ElevenLabs Flash v2.5 or Cartesia Sonic | Lowest latency; needs keys; multilingual |
| **Local GPU** | NVIDIA Nemotron Speech Streaming / Parakeet realtime (via sherpa-onnx or ONNX Runtime + CUDA/DirectML) | Kyutai TTS, Chatterbox Flash or Kokoro | Free, private; NVIDIA GPU recommended |
| **Local CPU** | Moonshine v2 (sherpa-onnx) | Kyutai Pocket TTS or Piper | Works on any laptop; offline |
| **Hybrid** | Local STT | Cloud TTS | Private input, premium voice |

Fallback: if a cloud provider errors or exceeds its latency budget twice, the session drops to the next profile and the UI shows it.

**Voice identity**
- Enrollment: 3 phrases during onboarding, giving a stored ECAPA embedding (local only).
- Gate: L2+ actions require the owner's voice score ≥ threshold *or* an on-screen click. Unknown voices get L0 (read-only) answers only.

**Audio on Windows:** `sounddevice` on WASAPI, exclusive mode optional; device hot-swap handling (headset plugged in); per-device AEC calibration.

### 6.2 Reflex: the instant fast path and learned replay

Reflex runs on the **final transcript** before any LLM. It has three layers, checked in order:

**① Learned replay (0 AI)**
- When an AI-handled task succeeds and every step was a *replayable action* (launch, window move, settings toggle, URL open, media, type text, UIA click by stable automation ID), Kairo saves `{normalized_phrase → steps, verify checks, reply}`.
- Matching: normalized key (filler words stripped, word order insensitive) plus a small local embedding similarity for paraphrases (threshold-gated), plus **slot swap** ("Chrome on the left" learned, so "Edge on the left" works).
- After replay, **verify** (did the window actually move? is the app running?). If verification fails, the task falls through to the AI, and the AI's new successful path replaces the old one.
- Never learned: anything L2+, anything that reads screen or context ("this", "that", "here"), anything depending on transient state.
- User-taught shortcuts: "When I say *focus mode*, close Slack and open my to-do list" creates a named reflex.

**② Instant grammar (0 AI)**
| Category | Examples |
|---|---|
| Apps | open/close/switch to *app*, open *website*, open *folder* (Downloads, Documents, …) |
| Windows | snap left/right/top, maximize, minimize, *app* on left and *app* on right, move to other monitor, show desktop |
| Media | play/pause/next/previous, volume N / up / down / mute, "play *song* on Spotify / YouTube" |
| System | dark/light mode, brightness N, Wi-Fi/Bluetooth on/off, Do Not Disturb (Focus), night light, lock, sleep, screenshot |
| Quick answers | math (spoken words too), unit and currency conversion (cached rates), time/date, timers, alarms, battery |
| Conversation | thanks / ok / never mind (no AI call) |

**③ Hand-off** to the Router with the parsed intent attached, so the LLM gets a head start.

Implementation: compiled regex grammar plus a slot parser, app name index (Start menu, `shell:AppsFolder`, AUMIDs), and fuzzy matching for misheard names. Target: < 5 ms per match.

### 6.3 Router
Decides **where** a request goes and **which model** handles it.

| Route | When | Handled by |
|---|---|---|
| `instant` | Reflex matched | Reflex |
| `easy` | Short question, chit-chat, single tool call | `fast` model role |
| `show` | "Teach me", "how do I", "where is", "draw/explain" | `vision` + Eyes overlay |
| `work` | Multi-step, but bounded (≤ ~5 tools) | `smart` model role, Brain loop |
| `agent` | Long, research, coding, documents, anything with send/buy | OpenJarvis agent + task board |

- Stage 1: rules (ported from Atticus `ask_route`, extended).
- Stage 2: tiny local classifier (embedding + logistic head, < 10 ms) trained on labeled examples; it improves from your own corrections.
- **Escalation:** if the result fails verification, the user says "that's wrong", or the model reports low confidence, retry once on the next-stronger model and record the miss for routing training.

### 6.4 Model layer: any API key, any local model

**Providers (v1)**
| Type | Providers |
|---|---|
| Native adapters | OpenAI, Anthropic, Google Gemini |
| OpenAI-compatible | Groq, Cerebras, OpenRouter, DeepSeek, Mistral, xAI, Together, Fireworks, Perplexity, Azure OpenAI, any custom base URL |
| Local | Ollama, LM Studio, llama.cpp `llama-server`, vLLM (WSL2), any OpenAI-compatible local server |
| Long tail | LiteLLM (through OpenJarvis's pinned, patched version) |

**Roles:** each role maps to an ordered fallback chain.
```toml
[models.roles]
fast   = ["groq:llama-3.3-70b", "google:gemini-flash", "ollama:qwen3:8b"]
smart  = ["anthropic:claude-sonnet", "openai:gpt", "ollama:qwen3:32b"]
vision = ["google:gemini-flash", "openai:gpt", "ollama:qwen2.5vl:7b"]
code   = ["anthropic:claude-sonnet", "deepseek:chat"]
embed  = ["local:bge-small"]
```
*(Model names are examples; `kairo models` lists what your keys can access.)*

**Behavior**
- Automatic fallback on error, timeout, rate limit, or latency budget breach; circuit breaker per provider.
- Prewarm: TLS sessions opened at startup; one tiny request to populate provider-side prompt caches.
- Prompt caching where supported (Anthropic, OpenAI, Gemini); stable system prompt prefix.
- Unified tool-calling schema translated per provider; JSON-mode fallback for local models without native tool calls.
- Per-call accounting: tokens, cost, time to first token, total time, stored locally and shown in the dashboard.

**Key vault:** keys are stored in **Windows Credential Manager** (via `keyring`), never in config files. `kairo keys add openai` prompts securely. Optional environment-variable import.

**Kairo Local: local model setup (built now, tested on your GPU laptop)**
- `kairo local scan`: detects CPU, RAM, GPU vendor/model/VRAM (NVML for NVIDIA, DXGI for all), disk space, CUDA/DirectML availability.
- `kairo local recommend`: picks models per role from a catalog by hardware tier:

| Tier | Hardware | fast | smart | vision | voice |
|---|---|---|---|---|---|
| T0 | CPU only, 8–16 GB RAM | 3–4B Q4 | (cloud) | (cloud) | Local CPU profile |
| T1 | 6–8 GB VRAM | 7–8B Q4 | 14B Q4 (slow) | 7B VL Q4 | Local GPU (small) |
| T2 | 12–16 GB VRAM | 8B Q5 | 14B–24B Q4 | 7B VL | Local GPU |
| T3 | 24 GB+ VRAM | 8B Q8 | 32B Q4 | 32B VL Q4 | Local GPU + optional Moshi talk mode |

- `kairo local install`: installs or uses existing Ollama (or llama.cpp), pulls the chosen models, writes the role chains, and benchmarks tokens/sec.
- `kairo doctor`: checks everything (models reachable, GPU used, voice models loaded, latency within targets) and prints fixes.
- **Not executed in the build environment** (no GPU). These tests are marked `@needs_gpu` and run on your laptop.

### 6.5 Hands: Windows computer control

All actions are **tools** with a typed schema, a risk level, an undo handler (where possible) and a verify check.

| Module | Capabilities | Windows tech |
|---|---|---|
| `apps` | Find/launch/close/switch apps, including Store apps; list running | `shell:AppsFolder`, AUMID, `ShellExecuteEx`, `psutil`, Win32 |
| `windows` | List, focus, move, resize, snap, maximize/minimize, multi-monitor layouts, virtual desktops | Win32 (`SetWindowPos`, `MonitorFromWindow`), DWM, `pyvda` |
| `input` | Type text, hotkeys, mouse move/click/drag/scroll | `SendInput` |
| `uia` | Read any app's UI tree, find elements by name/role/automation ID, click, set values, invoke menus | UI Automation (`uiautomation` / `pywinauto` UIA backend) |
| `files` | Search by name **and content**, open, copy, move, rename, zip, convert; delete goes to the **Recycle Bin** | Windows Search index (`SystemIndex` via OLE DB) plus Kairo's own content index, `send2trash` |
| `system` | Volume and devices, brightness, Wi-Fi, Bluetooth, dark mode, night light, Focus/DND, power plan, lock/sleep/shutdown, battery | Core Audio (`pycaw`), WMI, `netsh`, WinRT Radios, registry |
| `media` | Play/pause/skip, now playing, per-app media sessions; Spotify/YouTube search-and-play | WinRT `GlobalSystemMediaTransportControlsSessionManager`, URI schemes |
| `clipboard` | Read/write text, images and files; clipboard history | Win32 clipboard, WinRT |
| `notify` | Toast notifications with buttons; read incoming notifications (with permission) | WinRT `ToastNotification`, `UserNotificationListener` |
| `browser` | Automate Edge/Chrome with your profile: navigate, read, fill forms, shop, extract | Playwright (CDP) on a dedicated profile, `browser_axtree` from OpenJarvis |
| `shell` | Run PowerShell/cmd with captured output; sandboxed by default | `subprocess`, Constrained Language Mode option, OpenJarvis sandbox |
| `office` | Outlook mail/calendar, Word/Excel/PowerPoint basics | COM automation (`pywin32`), or Microsoft Graph / Google through OpenJarvis connectors and MCP |
| `processes` | List, kill, resource usage | `psutil` |

**Driver interface (OS-neutral, so macOS/Linux can be added later):**
```python
class WindowDriver(Protocol):
    async def list_windows(self) -> list[WindowInfo]: ...
    async def focus(self, win: WindowRef) -> None: ...
    async def place(self, win: WindowRef, rect: Rect, monitor: MonitorRef | None = None) -> None: ...
```
`hands/windows/` implements it for real; `hands/fake/` implements it for tests (see §10).

### 6.6 Eyes: screen intelligence
| Feature | How it works |
|---|---|
| **Look and answer** ("what's wrong with this code?") | Capture the active window (Windows.Graphics.Capture / `dxcam`), plus the UIA text of the focused element, sent to the `vision` model |
| **Circle to ask** | Hold the hotkey and draw on the overlay; the crop of that region plus your question goes to `vision` |
| **Point at it** ("where do I turn on night light?") | Find the target via UIA (preferred) or vision coordinates; the overlay draws an animated pointer and highlight |
| **Teach me** | Step-by-step guide: highlight, explain, wait for you to click, then the next step (Back/Next) |
| **Explain and draw** | Generates a labeled sketch (SVG) step by step on an overlay card while speaking |
| **Computer-use agent** | For apps without good UIA: screenshot, vision plan, click/type, verify, loop. UIA-first, vision as fallback, always behind Guardian |
| **OCR** | Built-in **Windows.Media.Ocr** (fast, offline) for reading text in images or the screen |

### 6.7 Agents and task board
- **Engine:** OpenJarvis agents through the SDK: `orchestrator` (multi-turn tools), `deep_research` (citations), `operative` / `monitor_operative` (long-running), `native_openhands` (CodeAct), Claude Code / Codex / OpenCode as worker agents.
- **Planner:** turns a request into a DAG of steps; independent steps run **in parallel** as sub-agents; a checker step verifies results before reporting.
- **Task board:** every agent job is a task with a status (queued, running, needs you, done, failed), live step log, files produced, cost and time. Visible in the overlay and in `kairo tasks`.
- **Non-blocking:** you can keep talking to Kairo while tasks run; Kairo announces completion ("Your PDF summary is ready").
- **Tools available to agents:** all Hands/Eyes tools (through Guardian), MCP servers, skills (agentskills.io format; importable from OpenClaw/Hermes catalogs), web search, code execution (sandboxed).

### 6.8 Memory
| Store | Contents | Tech |
|---|---|---|
| Profile | Name, contacts, preferences ("I like dark mode", "use Edge") | SQLite table |
| Facts | Things you told Kairo, with source and date | SQLite + `sqlite-vec` embeddings |
| Episodes | Summarized past conversations and tasks | SQLite + vec, rolling compression |
| Procedures | Learned replays and successful agent plans | Reflex store + OpenJarvis skills |
| Files index | Content embeddings of chosen folders (Documents, Desktop, …) | Incremental indexer, local embeddings |

- Retrieval: hybrid (BM25 + vector) with recency weighting; only the top few memories are injected per turn, to stay fast.
- Control: "What do you know about me?", "Forget that", per-folder indexing opt-in, export/erase all.
- Everything stays on disk in `%LOCALAPPDATA%\Kairo\`.

### 6.9 Routines, watchers and proactive help
| Feature | Examples |
|---|---|
| Schedules | "Every weekday at 8, summarize my calendar and unread email" |
| Triggers | When an app opens/closes, a file appears in Downloads, battery < 20 %, Wi-Fi network changes, a meeting starts |
| Watchers | "Tell me when the download finishes", "when Codex is done", "when this page changes" |
| Named routines | "Focus mode", "Start my workday", "Gaming mode" |
| Proactive (opt-in) | Meeting in 5 minutes with a doc link; low battery while presenting; "you've had this error three times, want me to fix it?" |
| Meeting Copilot | Live notes during calls; press a hotkey for "what should I say next?"; notes saved locally |

Built on the OpenJarvis scheduler, plus Kairo's Windows event sources (WMI events, `ReadDirectoryChangesW`, WinRT power/network events).

### 6.10 Guardian: safety and permissions

**Risk levels**
| Level | Meaning | Examples | Default handling |
|---|---|---|---|
| **L0** | Read-only | Read screen, list files, search, answer | Auto |
| **L1** | Reversible | Open/close apps, move windows, volume, create files, type text | Auto + logged + undo entry |
| **L2** | Consequential | Delete (to Recycle Bin), send email/messages, post, buy, install/uninstall, admin/UAC, run downloaded programs, change security settings, modify system files | **Confirm** (spoken "yes" from verified owner voice, or click) |
| **L3** | Forbidden | Disable Defender/firewall, format drives, exfiltrate credentials, mass delete outside user folders, edit boot config | **Blocked** (can be unlocked per rule by the owner in Settings) |

**Mechanisms**
- **Policy engine:** every tool call becomes `(tool, args, origin, taint)`, then a decision (allow / confirm / block). Rules are editable ("always allow moving files inside Downloads").
- **Risk detection:** structured tool risk levels **plus** pattern rules for shell commands and UI clicks (ported and extended from Atticus: delete/send/buy/pay/submit/install/…), plus PowerShell AST checks.
- **Taint tracking:** text from web pages, emails and files is marked untrusted (OpenJarvis `taint`); instructions inside it can never trigger L2 actions without confirmation (prompt-injection defense). OpenJarvis `injection_scanner` runs on fetched content.
- **Voice-ID gate:** L2 confirmations need the owner's voice or a click; unknown speakers get read-only access.
- **Undo journal:** file operations snapshot or recycle; settings changes store the previous value; "Kairo, undo that" reverts the last L1/L2 action where possible.
- **Audit log:** append-only JSONL of every decision and action (who, what, why, result), viewable in the app.
- **Panic key:** `Ctrl+Alt+End` (configurable) immediately stops audio, cancels all tasks and agents, and releases input.
- **Sandboxing:** code execution and untrusted scripts run in the OpenJarvis subprocess sandbox (Windows Sandbox / Docker optional).
- **Secrets:** Credential Manager; secrets are never sent to models; credential stripper on logs.
- **Remote origin** (phone): defaults one level stricter (L1 needs confirmation).

### 6.11 Kairo Desktop (Tauri app)
| Element | Description |
|---|---|
| **Overlay box** | Floating, always-on-top glass panel near the cursor or a corner: live transcript, streaming answer, action chips, confirm cards. Minimizes to a small animated orb |
| **Orb states** | Idle / listening / thinking / speaking / working (tasks) / needs you |
| **Tray** | Mute mic, pause Kairo, switch voice profile, open settings, quit |
| **Hotkeys** | Hold-to-talk `Ctrl+Alt+Space`, dictation, circle-to-ask, panic `Ctrl+Alt+End`; all configurable |
| **Settings** | Models and keys, voice (profile, voice choice, wake word, sensitivity), permissions and rules, memory, routines, privacy, hotkeys, appearance, updates |
| **Task board** | Running and finished tasks with logs, files and costs |
| **Dashboard** | Latency (p50/p95 per stage), cost per provider, reflex hit rate |
| **Onboarding** | Mic test, voice enrollment, add keys or pick local, permission explainer, hotkey practice |
| **Updates** | Signed auto-updates (Tauri updater) |

Tech: Tauri 2 + React + TypeScript + Tailwind; WebView2 (built into Windows 10/11). Installer: MSI/NSIS.

### 6.12 Remote access (phone)
- Telegram first (simplest), then WhatsApp, through OpenJarvis channels.
- Pairing by a one-time code shown on the PC; only paired accounts are accepted.
- Remote requests run through the same Guardian with stricter defaults; screenshots and files can be sent back on request.

### 6.13 Observability
- Every request has a trace ID; spans per stage (VAD, STT, Reflex, LLM time to first token, TTS first audio, tool time).
- Local metrics store; `kairo bench` and the dashboard read from it.
- Logs in `%LOCALAPPDATA%\Kairo\logs` with secrets stripped.
- **No external analytics by default.** Opt-in only, never sends words, audio, files or screen.

### 6.14 Owner requirements added in v1.1
| Requirement | Design |
|---|---|
| **Orb, not a dashboard** | Calling Kairo shows only the small orb (Murali's globe design, supplied as HTML and hosted by `OrbView`). The dashboard is hidden until the orb is **double-clicked** or the owner says "open dashboard". See `docs/ui-protocol.md`. |
| **Switch models by voice** | "Switch to local", "use Claude for hard tasks", "go back to cloud", "change my OpenAI key". Reflex parses these with no AI and calls `models.switch` / `models.use_local` / `models.use_cloud` / `keys.request`. Keys are never spoken or shown; the dashboard opens a secure entry box. |
| **"Install this repo and use it"** | `kairo.extend`: inspect a GitHub repo without running its code, explain what it is, build an install plan (Python/Node/MCP server/skills/CLI), ask for confirmation (L2), install it into an isolated folder, and register it as tools, skills or an MCP server so Kairo can use it right away. Every install can be listed and removed. |
| **Skills for everything** | Bundled first-party skills (`skills/`, agentskills.io SKILL.md format) for video editing, captions, social media management, content creation, thumbnails, web research and resource gathering, screen teaching with drawings, diagrams and charts, documents, Windows power use, coding delegation, data analysis, email and calendar, meetings, shopping research and more, plus a license-checked catalog of external skills (OpenClaw, Hermes, Anthropic and others). Kairo picks relevant skills per request and injects only those. |
| **Guide me / draw it** | "I don't know how", "guide me", "show me" route to SHOW: Eyes finds the target and the overlay draws arrows, circles, highlights, step callouts, charts and diagrams on screen (see 6.6). |
| **God's Eye view** (planned) | Reserved for a later phase: a live, whole-system view of everything Kairo knows and does (screens, tasks, agents, devices, timeline). The event bus and UI protocol already carry the data it needs. |

---

## 7. Tech stack

| Layer | Choice | Why |
|---|---|---|
| Core language | **Python 3.12** (asyncio + `uvloop`-compatible loop on Windows: `winloop`) | Audio/ML ecosystem, OpenJarvis compatibility (>= 3.11, < 3.14) |
| Packaging | `uv` for dev; **PyInstaller / Nuitka** bundled `kairo-core.exe` for release | One-click install, no Python needed for users |
| Base framework | OpenJarvis (pinned) | Engines, agents, memory, skills, MCP, channels |
| Local inference runtime | ONNX Runtime (CUDA / **DirectML**) + sherpa-onnx for speech; Ollama / llama.cpp for LLMs | DirectML covers NVIDIA, AMD and Intel GPUs on Windows |
| Audio | `sounddevice` (WASAPI), WebRTC APM for AEC/NS, `soxr` resampling | Low latency on Windows |
| Windows APIs | `pywin32`, `comtypes`, `uiautomation`/`pywinauto`, `pycaw`, `winrt-*` (pywinrt), `dxcam`/`mss`, `pyvda`, `send2trash`, `keyring`, `psutil`, WMI | Native control |
| Browser | Playwright (Edge/Chrome via CDP) | Reliable automation |
| Storage | SQLite + `sqlite-vec`, local embeddings (bge-small ONNX) | Fast, embedded, no server |
| IPC | WebSocket JSON-RPC on 127.0.0.1 with token | Simple, debuggable |
| Desktop UI | Tauri 2, React, TypeScript, Tailwind | Small, fast, native on WebView2 |
| Testing | `pytest`, `pytest-asyncio`, `hypothesis`, `respx`, Playwright (UI), GitHub Actions `windows-latest` | Real Windows CI + local simulation |
| Lint/format | `ruff`, `mypy` (strict on core), `eslint`, `prettier` | Quality gates |

---

## 8. Repository layout
```
kairo/
├─ README.md · LICENSE · NOTICE (third-party credits) · pyproject.toml · uv.lock
├─ docs/
│  ├─ KAIRO_SPEC.md            ← this document
│  ├─ architecture/            diagrams, ADRs (architecture decision records)
│  └─ guides/                  install, local models, voice, permissions
├─ src/kairo/
│  ├─ core/                    daemon, event bus, config, tracing, IPC server
│  ├─ voice/                   audio io, aec, wake, vad, turn, stt/, tts/, voice_id, barge_in, profiles
│  ├─ reflex/                  grammar, slots, app index, replay store, matcher, verify
│  ├─ router/                  rules, classifier, escalation
│  ├─ brain/                   fast loop, prompt builder, tool calling, streaming
│  ├─ models/                  provider adapters, roles, fallback, key vault, accounting, prewarm
│  ├─ local/                   hardware scan, catalog, installer, doctor
│  ├─ hands/
│  │  ├─ api.py                OS-neutral driver protocols
│  │  ├─ windows/              apps, windows, input, uia, files, system, media, clipboard, notify, shell, office
│  │  └─ fake/                 simulated Windows for tests
│  ├─ eyes/                    capture, ocr, circle, point, teach, computer_use
│  ├─ agents/                  OpenJarvis bridge, planner, task board, workers
│  ├─ memory/                  profile, facts, episodes, file index, retrieval
│  ├─ routines/                schedules, triggers, watchers, meeting copilot
│  ├─ guardian/                levels, policy, patterns, taint bridge, confirm, undo, audit, panic
│  ├─ remote/                  channel bridge, pairing
│  └─ cli/                     kairo (chat, ask, voice, bench, doctor, keys, models, local, tasks)
├─ desktop/                    Tauri app (src-tauri/ + web UI)
├─ tests/
│  ├─ unit/ · integration/ · scenarios/ · security/
│  ├─ audio_fixtures/          recorded WAVs with expected transcripts and turn boundaries
│  ├─ windows_live/            tests that need a real Windows desktop (CI windows-latest + laptop)
│  └─ needs_hardware/          @needs_gpu, @needs_mic tests (run on your laptop)
├─ bench/                      latency benchmarks, voice bench, reflex bench
├─ reports/                    generated HTML test and latency reports
└─ .github/workflows/          ci-linux.yml, ci-windows.yml, release.yml
```

---

## 9. Configuration
`%APPDATA%\Kairo\kairo.toml` (keys are **not** stored here):
```toml
[general]
name = "Kairo"
language = "en"
local_only = false

[voice]
profile = "cloud-fast"          # cloud-fast | local-gpu | local-cpu | hybrid | auto
wake_word = "hey kairo"
hold_to_talk = "ctrl+alt+space"
barge_in = true
voice_id_required_for = "L2"

[voice.cloud-fast]
stt = "deepgram"
tts = "elevenlabs-flash"
voice = "default"

[models.roles]
fast  = ["groq:...", "google:...", "ollama:..."]
smart = ["anthropic:...", "openai:...", "ollama:..."]

[guardian]
panic_key = "ctrl+alt+end"
remote_stricter = true

[[guardian.rules]]
allow = "files.move"
where = "path within ~/Downloads"

[memory]
index_folders = ["~/Documents", "~/Desktop"]

[privacy]
analytics = false
```

---

## 10. Testing and reports

### Test layers
| Layer | What | Where it runs |
|---|---|---|
| **Unit** | Every module: grammar, slot parsing, matcher, policy decisions, provider adapters (mocked HTTP), config, memory retrieval | Here (Linux) + Windows CI |
| **Contract** | Every LLM/STT/TTS provider adapter against recorded responses: streaming, tool calls, errors, rate limits, fallback | Here + CI |
| **Live smoke** | Real calls for each provider **you give a key for** (marked `@live`) | Here, once keys are added securely |
| **Voice pipeline** | Recorded WAV fixtures through VAD, turn detection, STT and Reflex; barge-in simulations with synthetic overlap; measures per-stage latency | Here (CPU models) + laptop |
| **Fake Windows** | `hands/fake` simulates apps, windows, monitors, UIA trees, files, settings, media; scenario tests assert end state ("Spotify left half, Chrome right half") | Here |
| **Real Windows** | `windows_live/` tests on GitHub Actions `windows-latest`: launch Notepad/Calculator, move windows, UIA read/click, clipboard, files to Recycle Bin, volume (virtual device), toasts, OCR | Windows CI + laptop |
| **Scenarios (end-to-end)** | Natural requests through the whole stack with scripted LLM responses (deterministic) and with real models (`@live`) | Here + CI + laptop |
| **Security** | Prompt-injection corpus (web/email/file), L2 bypass attempts, L3 block checks, taint propagation, voice-ID gate, panic key, secret leakage scan | Here + CI |
| **Performance** | `kairo bench`: Reflex < 5 ms, replay, time to first token per provider, TTS first audio, end-to-end p50/p95 against §2 targets | Here (non-audio) + laptop (audio) |
| **UI** | Tauri web UI component tests + Playwright screenshots of overlay states, settings, task board | Here + CI |
| **Hardware** | `@needs_gpu` (local models, Local GPU voice), `@needs_mic` (real mic, AEC, wake word in a room) | **Your laptop only** |

### Reports
Each phase produces `reports/phase-N/index.html` (also published as a private shareable page):
- Summary: total / passed / failed / skipped / **pending-on-laptop**
- Per-feature table mapping every feature in this spec to its tests and status
- Coverage (target ≥ 85 % lines on `core`, `reflex`, `router`, `guardian`, `models`)
- Latency charts: p50/p95 per stage against targets (pass/fail coloring)
- Security results
- Known issues and next steps

A failing test is never hidden: the report lists it with its output.

---

## 11. Build phases and acceptance criteria

| Phase | Builds | Acceptance criteria |
|---|---|---|
| **1. Core and fast path** | Repo, CI (Linux + Windows), daemon, event bus, config, IPC, model layer (all providers, roles, fallback, key vault), OpenJarvis bridge, Reflex (grammar + replay store), Router v1, CLI `kairo chat/ask`, Guardian v1 (levels, policy, audit) | All providers pass contract tests; fallback works; Reflex p95 < 5 ms; replay learns and verifies on fake Windows; CI green on Windows; Phase 1 report |
| **2. Kairo Voice** | Audio IO, AEC, wake word, VAD, Smart Turn, STT/TTS adapters (cloud + local), streaming chunker, barge-in, voice ID, profiles, `kairo voice`, `kairo voice bench` | Audio fixture suite passes; barge-in < 150 ms in simulation; end-to-end latency measured per profile; CPU profile works offline; GPU tests marked pending |
| **3. Hands (Windows)** | All §6.5 modules, fake-Windows simulator, Guardian v2 (patterns, undo, panic, voice-ID gate) | Every tool has unit + fake + real-Windows CI tests; undo works for L1/L2 file and settings actions; L3 blocks verified |
| **4. Agents and task board** | OpenJarvis agent bridge, planner with parallel sub-agents, task board, MCP, skills import, Claude Code/Codex workers | Scenario suite (10+ multi-step tasks) passes with scripted models; live runs with your keys; tasks never block voice |
| **5. Memory, routines, proactive** | Memory stores and retrieval, file index, schedules, triggers, watchers, Meeting Copilot, remote (Telegram) | Retrieval quality tests; routines fire on simulated events; remote pairing and stricter policy verified |
| **6. Eyes and desktop app** | Capture, OCR, circle-to-ask, point, teach-me, computer-use agent; Tauri overlay, tray, hotkeys, settings, onboarding, dashboard | UI screenshot tests; Eyes scenarios on Windows CI; installer builds |
| **7. Local models and hardening** | Kairo Local (scan, recommend, install, doctor), security suite, performance tuning, MSI installer, auto-update, docs | All non-hardware tests green; full final report; **laptop test checklist** for GPU, mic and local models |

Each phase ends with: green tests, the HTML report, a short demo note, and a tagged release on GitHub.

---

## 12. Risks and mitigations
| Risk | Mitigation |
|---|---|
| Cloud latency varies by region and time | Latency-budget fallback, warm connections, `voice bench` auto-select, local fallback profile |
| OpenJarvis changes break us | Pin exact version; bridge layer with its own tests; upgrade deliberately |
| UIA doesn't expose some apps (games, custom UIs) | Vision computer-use fallback; app-specific adapters; URI schemes and CLIs where available |
| False wake-ups or unwanted actions | Voice ID, wake word sensitivity tuning, L2 confirmations, undo, audit, panic key |
| Prompt injection from web/email | Taint tracking, injection scanner, L2 confirmation on tainted origin, no secrets in prompts |
| Antivirus flags input-automation and bundled exe | Code signing, documented behavior, no obfuscation |
| GPU/driver variety on Windows | DirectML path covers AMD/Intel/NVIDIA; CPU profile always works; `kairo doctor` |
| Build environment has no Windows desktop, mic or GPU | Fake-Windows simulator here; real Windows via GitHub Actions; hardware tests clearly marked for the laptop |
| Third-party licenses | NOTICE file; only permissive licenses (MIT/Apache/BSD; CC-BY weights credited); license check in CI |

---

## 13. Glossary
| Term | Meaning |
|---|---|
| **AEC** | Acoustic echo cancellation: removes Kairo's own voice from the mic so you can interrupt it |
| **Barge-in** | Interrupting Kairo while it talks |
| **VAD** | Voice activity detection: is someone speaking right now? |
| **Turn detection** | Has the person finished their thought? (Smart Turn) |
| **STT / TTS** | Speech-to-text / text-to-speech |
| **Reflex** | Kairo's no-AI instant layer (grammar + learned replays) |
| **UIA** | Windows UI Automation: the API to read and press any app's buttons |
| **AUMID** | AppUserModelID: Windows' ID for launching any installed app, Store apps included |
| **Guardian** | Kairo's safety layer |
| **p50 / p95** | Median / 95th-percentile timing |
| **Role** | A job a model does (fast, smart, vision, code, embed) mapped to a fallback chain |
