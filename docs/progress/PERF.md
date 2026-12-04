# Kairo performance on the owner's laptop

## M0 baseline (2026-12-04, no code changes; INCOMPLETE: no end-to-end turns yet)

**Hardware:** Intel Core i3-N305 (8 cores), 7.7 GB RAM, Intel UHD graphics. **No discrete GPU.**
**Voice setup found:** engine on; STT `faster-whisper small.en` int8 CPU for both profiles; TTS local Pocket or
ElevenLabs (`cloud-fast`); wake phrase matched in the transcript; barge-in off; energy VAD (no Silero model).
**Models:** Gemini 2.5 Flash for fast, smart, vision and code; Ollama fallbacks are listed but Ollama is not running.

**Tests before changes** (`tests/assistant tests/reflex tests/voice`): 1119 passed, 4 skipped, 1 failed
(`test_contracts_import_is_cheap_and_stdlib_only`: 257 ms against a 200 ms budget; it also fails when its file is run alone).

### Stage timings (component benchmarks, synthetic audio, few samples each)

| Stage | Measured | Target |
|---|---|---|
| Silence before the turn ends (from config, not timed) | 700 ms | |
| STT `small.en` (configured), 2.5 s / 3.7 s audio, beam 5 | 5.2 s / 5.8 s | |
| STT `small.en`, beam 1 | 4.8 s / 5.5 s | |
| STT `base.en`, beam 5 | 1.9 s / 1.9 s | |
| STT `base.en`, beam 1 | 1.6 s / 1.8 s | |
| Reflex / router | 0-10 ms | |
| Model first token, warm, 59 tools | 0.9-1.4 s | |
| Model first token, warm, no tools | 0.8-1.3 s | |
| Model, first request of a process | **fails** after 3.8-4.2 s | |
| TTS Pocket (local), first audio | 1.6 s short, 3.2-3.8 s sentence | |
| TTS ElevenLabs, connect / first audio (one sample) | 1.5 s / 2.0 s | |
| `Get-StartApps` (app index) | 3.3 s, 109 apps | |
| `apps.open` Microsoft Store (audit log, 3 runs) | 5.0-5.1 s | |
| `models.list` (audit log) | about 2.3 s | |

Both STT models transcribed the synthetic clips correctly. Synthetic speech is clean, so this says nothing about
accuracy with the owner's voice.

**Estimated** speech end to first sound for a model turn (sum of the rows above, not an end-to-end timing):
about 9-11 s local, about 9 s with ElevenLabs. Targets: < 1.2 s local, < 0.7 s cloud.

### Top 3 bottlenecks
1. **STT:** batch `small.en` on this CPU takes about 5 s, and nothing is transcribed until the turn ends.
2. **TTS start:** Pocket takes 1.6-3.8 s; ElevenLabs opens a new connection for each utterance (1.5 s).
3. **Turn end and model start:** a fixed 700 ms silence, then about 1 s to the first token.

### Bugs found while measuring
- **Long speech is cut at any pause over 0.7 s.** Batch STT gives no partial text, so the turn detector cannot
  tell a mid-sentence pause from the end.
- **First question can fail** ("I can't reach a model"): Gemini misses the 1500 ms first-output budget on a cold
  start and the fallback is an Ollama that is not running.
- **The sentence that hits the ElevenLabs quota is never spoken.** The profile does switch to local, but the retry
  uses the same provider and then gives up (reproduced with fake providers).
- **Transcription confidence is not usable:** the Whisper adapter reports language probability. `avg_logprob`
  is available from the model and is dropped.
- **Local Piper voice does not load usable phonemes** (`phoneme_codepoints is empty`), so it is not a ready
  faster fallback as downloaded.
- **Mishearings in the audit log** (before the voice engine was configured): "micro store", "James" (typed,
  probably "games"), `here.com`.

### How the long-speech bug unfolds (from reading the code, not yet reproduced)
1. A pause of 0.7 s ends the turn.
2. `ListenTurn.feed` ignores audio once a turn is ending, but the engine keeps routing frames to that turn until
   its transcript arrives. With `small.en` that is about 5 s (limit 20 s) of speech dropped; only 400 ms of
   preroll survives.
3. Speech still going on after that becomes a new follow-up turn, and a new turn cancels the one in progress, so
   Kairo can act on a fragment.
4. With energy VAD and wake-by-transcript, room noise also starts turns that block the mic while they transcribe.

So streaming STT alone will not fix it: the engine must keep listening while a turn finalizes.

### Also at risk
- **Model timeouts are not only a cold start:** a warm first token with tools reached 1.36 s against the 1.5 s budget.
- **ElevenLabs unreachable:** the websocket uses the library's default connect timeout (10 s as documented) and the
  same provider is tried twice, so a hanging network could mean about 20 s of silence. Not measured.

### Not measured yet (as of M0)
- The 10 end-to-end turns (typed and spoken) that M0 asks for.
- Spoken turns with the owner's microphone and voice, barge-in, a 60 s monologue.
- Screen capture and vision turns, and the orb disappearing during them.

### What this hardware allows
Fully local "< 1.2 s to first sound" is unlikely here: `base.en` alone takes longer. A streaming local STT model
has not been tried yet. The cloud target needs streaming STT and a warm TTS connection.

## Owner's recordings replayed (2026-12-04, local STT only, nothing executed)
Engine replay in real time, `small.en`, clips 01-09 each starting with "Hey Kairo":

| | Commands delivered to Kairo | Transcript wait after the turn ends |
|---|---|---|
| Before | **0 / 9** ("Hey Kairo" written as "Take your", "Hey Kura", "Hey Kira") | 2.8-4.2 s |
| With name hint, extra spellings, noise filter | **8 / 9** (screen clip still "Take your all") | 2.9-3.6 s |

- Hint wording was chosen against these same clips, so expect a lower rate on new speech. Noise check was six
  synthetic sounds, not real room noise.
- Still misheard: "sky" once as "guy", "calculator" as "gel", "Gmail" as "my mail".
- `base.en` is about 3x faster (about 1 s per command) but missed more words.
- **Lost speech is reproduced:** in the long clips, words spoken while an earlier turn was transcribing are missing
  from the engine's turns but present when the whole file is transcribed.
- After one wake phrase, unrelated talk within the follow-up window is delivered as commands.
- Several clips reach full scale (peak 32767): the mic level may be high enough to clip.
- The 60 s monologue was not transcribed inside the replay's window; it needs a longer run.
- **False wakes:** none on clips 11-13 (no wake phrase, about 130 s of the owner talking). Ordinary room sound
  (fan, typing, video, another person) has not been tested.
- **Mic level:** at most 0.0006% of samples at full scale in any clip, so clipping is not the cause of mishearing.
- **60 s monologue:** transcribed whole through the engine (55 s of speech, ready 15 s after it ended). It had no
  wake phrase, so it was not delivered; acceptance check 1 is not yet shown.
