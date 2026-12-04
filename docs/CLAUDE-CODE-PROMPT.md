# Task for Claude Code: make Kairo a real-time, real-Jarvis assistant (and prove it on this PC)

You are working in the Kairo repo (branch `develop`), on the owner's real Windows laptop. Unlike the cloud sessions that
built this, you have the real microphone, speakers, screen, Chrome profiles and GPU. **Use them. Nothing below counts as
done until you have run it on this PC and seen it work.** Creator/owner: Murali.

## Read first (briefly)
`CLAUDE.md`, `docs/KAIRO_SPEC.md` (sections 2 and 6), `docs/TEST-GUIDE.md`, `docs/progress/STATUS.md`,
`docs/ui-protocol.md`. Run `uv sync --extra dev --extra assistant --extra windows`, build the orb and overlay
(`scripts\windows\start-kairo.cmd` does it), then `uv run pytest tests/assistant tests/reflex tests/voice -q` to confirm a
green baseline before changing anything.

## What the owner reported after the first real test
1. **Voice is bad and Kairo doesn't hear properly.** Misrecognized words; it often does something other than what was asked.
2. **It doesn't stay listening.** If the owner talks for a long time, it stops listening or "turns off". No long-lived,
   human-style conversation; they must repeat the wake word.
3. **It is very slow.** Wants "real speed", like a human conversation (see targets below).
4. **The orb keeps disappearing and coming back** while Kairo is working (for example when asked to look at the screen),
   then returns minutes later.
5. **Tasks don't finish.** "Open Microsoft Store and search games" opened the Store but never searched.
   "Open Chrome with my account" did not open the owner's logged-in profile; they want Kairo to use the PC and browser
   *as them*, signed in.
6. Voice setup they chose and want to **keep**: ElevenLabs, automatically falling back to Kairo's local voice when the
   ElevenLabs quota runs out. Do not break that.

## Likely causes (verify each by measurement, don't assume)
- `desktop/orb/OrbPopup.cs`: listening uses Windows' built-in `System.Speech` recognizer (`EndSilenceTimeout` 250 ms,
  dictation grammar after the wake phrase), `command_wait` 6 s, `hide_after` 8 s of mic quiet. The orb hides on a timer,
  not on Kairo's state. It sends text over `GET /orb/ask` and only speaks **after the whole answer is finished**
  (`link.Ask` then `Speak`), with Windows TTS. No streaming anywhere on this path.
- Kairo's own real-time engine already exists but is off by default: `src/kairo/voice` (streaming STT/TTS adapters, VAD,
  Smart Turn, barge-in, conversation mode, voice-profile fallback; `assistant.voice_engine` in config). It was only tested
  with simulated audio.
- `src/kairo/reflex`: "open microsoft store and search for games" is not handled by Reflex, so it goes to the LLM loop
  (`src/kairo/assistant/brain.py`, `llm.py`), which has generic tools but no reliable "type into this app's search box and
  verify" ability. Chrome profile support doesn't exist (`grep profile-directory` finds nothing in `src/kairo/hands`).
- Default model roles are in `src/kairo/models/catalog.py` (smart/code default to a heavy model). `apps.open` in
  `src/kairo/hands` waits up to 5 s for a window. The app index is built with PowerShell `Get-StartApps` (slow on first use).

## Work order (one milestone at a time; commit after each; show the owner a short plan before big refactors)
**M0. Diagnose, no code changes.** Instrument one turn end to end (the assistant already records per-turn stage spans in
`assistant/observability.py`; add a `kairo assistant diag` command if needed). Record real timings for 10 turns (typed and
spoken): speech end, STT, route, first model token, first spoken audio, tool time. Write the baseline and the top 3
bottlenecks to `docs/progress/PERF.md`. Read how the owner configured ElevenLabs/local fallback and keep it.

**M1. Real-time voice (biggest win).** Make `kairo.voice` the primary audio path: streaming STT with a turn detector tuned
**not** to cut off long speech or mid-sentence pauses (support at least 60 s of continuous talking), conversation mode
(say "hey kairo" once, stay awake for follow-ups until "that's all" or a configurable idle time), barge-in, and
**stream LLM tokens into streaming TTS** phrase by phrase so speech starts before the answer is complete. Remove the
orb to Kairo HTTP hop: the orb becomes a visual client of Kairo's events (`ui.orb_state`, `voice.level`, partial
transcripts). Keep the Windows-speech orb as a fallback. Show the live "what I heard" text in the orb/chat box.
Targets (spec section 2): instant commands done < 300 ms after you stop talking; first spoken audio < 700 ms with cloud
voices, < 1.2 s fully local; barge-in stop < 150 ms.

**M2. Orb behavior.** Visible while Kairo is listening, thinking, working (including screen looks and long tasks) or
speaking; hides only after an idle timeout *after* the turn ends. Driven by Kairo's state events, never by a mic timer.
No flicker or disappearing during tasks.

**M3. Understanding.** Show what was heard in the chat box. When transcription confidence is low or intent is ambiguous,
ask one short clarifying question instead of acting. Never let Reflex run only part of a compound request. Improve the LLM
tool loop so multi-step UI tasks keep going until the goal is verified (screenshot/UIA check, step cap) and report the
true result. Fix: "open Microsoft Store and search for games" must end with search results showing.

**M4. Use the PC like the owner.** Chrome: read profiles from Chrome's `Local State`, ask which one if several, open with
`--profile-directory`, then drive the signed-in browser (choose the most reliable method: keyboard/UIA on the real window,
or a small extension; note Chrome blocks remote debugging on the default profile). Add tools such as `browser.open`,
`browser.search` and a general `ui.search_in_app(app, query)` (focus, find the search box through UIA, type, Enter,
verify). All through Guardian: opening and searching are L1; sending, buying, logging in and deleting stay L2.

**M5. Speed.** After M1 to M4, re-measure and cut the next bottlenecks.
*Fast action model (the owner's request):* use the quickest tool-calling model for action turns ("open", "search", "type",
"click", anything that just needs picking the right tool), and the stronger model only for hard reasoning. Kairo already
supports Groq and Cerebras (both known for very fast output and with free tiers), Gemini Flash, and local models through
Ollama (a small Qwen3 on this GPU). Do not trust marketing: add a `kairo models bench` command that measures, for every
provider the owner has a key for, time-to-first-token, tokens/second and whether tool calls come back valid, then set the
`fast` role order from the measurements with automatic fallback (and keep the local model as the last fallback). Also check
that the `fast` role is really used for action turns (see `src/kairo/models/catalog.py` and `router`), because the heavy
model is the default for `smart` and `code`.
Then continue: fast model for easy turns (the heavy model only for hard ones), warm connections and prompt caching, shorter system prompt, app index cached at startup, smaller
screenshots sent to a fast vision model, parallel tool calls, shorter window-verify waits. Record before/after in `PERF.md`.

**M6. Prove it.** Unit tests for each fix; `windows_only` live tests for the Store search, Chrome profile and orb
visibility; recorded-WAV pipeline tests (a 60 s monologue, 2 s pauses mid-sentence, a barge-in); latency tests with
budgets. Run the full suite (`uv run pytest tests -n 4 -m "not live and not cloud and not hub"`), push your branch, and
make sure the Windows CI workflow passes.

## Acceptance checks the owner will do by voice (make each one pass first, then tell the owner)
1. Talk for about a minute without stopping: everything is transcribed and nothing cuts off.
2. "Hey Kairo" once, then three follow-ups without repeating the wake word.
3. Ask something and measure: it starts speaking within about a second.
4. "Look at my screen and tell me what's on it": the orb stays the whole time and the answer is accurate.
5. "Open Microsoft Store and search for games": results are showing.
6. "Open Chrome with my account": the signed-in profile opens. "Go to Gmail": the inbox, signed in.
7. Mishear on purpose (mumble): Kairo asks to confirm instead of doing the wrong thing.
8. Cut ElevenLabs off (bad key or no network): the voice switches to the local one without crashing.

## Rules
- Guardian stays in the loop for every action. Never add auto-approve. Never weaken a safety rule to pass a test.
- No API keys in logs, commits, test output or chat. Keys live in Windows Credential Manager.
- Keep all existing tests green; add tests for what you change. Branch `feat/realtime`, small commits, push often.
- Be economical: read only what you need, run the tests for the area you touched, the full suite once per milestone.
- When something can't be verified on this PC, say so plainly. When you need the owner to speak or look at the screen, give
  them a short numbered script and wait.
- At the end update `docs/progress/STATUS.md` and `docs/TEST-GUIDE.md`, and give the owner one report: what changed,
  measured before/after latencies, what still isn't good, and what you'd do next.
