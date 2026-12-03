---
name: model-management
description: Switch Kairo's AI models and API keys safely - list current models, switch the model for a role (fast, smart, vision, code), go fully local (Ollama, LM Studio, llama.cpp) or back to cloud, use a specific provider for hard tasks, and add, replace or remove API keys through the secure key box (keys are never spoken, typed in chat or shown). Use when the user says "switch to local", "use Claude for hard tasks", "go back to cloud", "change my OpenAI key", "which model are you using", "use a faster model", or "add my Groq key".
license: Apache-2.0
allowed-tools: models.list models.switch models.use_local models.use_cloud keys.request keys.remove ui.open_dashboard
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: switch to local; use local models; go back to cloud; use claude for hard tasks; use gpt; which model are you using; change model; faster model; smarter model; change my openai key; add my api key; replace api key; remove my key; offline mode
  kairo-summary: models.list first, then models.switch {target, role} / models.use_local / models.use_cloud (undoable). Keys only via keys.request (secure dashboard box) - never ask for, repeat or log a key; keys.remove is L2. Confirm what changed in one sentence.
---

# Model management

Kairo has roles: **fast** (quick replies), **smart** (hard reasoning, agents),
**vision** (screen understanding), **code** (programming). Each role has a
fallback chain of `provider:model` entries.

## Steps

1. `models.list` to see the current chain per role and what is available.
2. Map the request:
   - "Switch to local" / "go offline": `models.use_local`. If no local model is
     installed, say so and offer Kairo Local's recommendation for this PC.
   - "Go back to cloud": `models.use_cloud`.
   - "Use Claude for hard tasks": `models.switch {"target": "anthropic:<model>", "role": "smart"}`.
   - "Use a faster model": switch `fast` to a lower-latency option from the
     list (for example a Groq or small local model).
   - "Which model are you using?": answer from `models.list` (role and model, not
     internals).
3. Confirm in one sentence: "Hard tasks now use Claude; everything else is
   unchanged." Switches are undoable ("undo that").

## API keys

- Adding or replacing: `keys.request {"provider": "openai"}`. The dashboard
  opens a secure entry box; the key goes straight to the OS keychain.
- **Never** ask the user to say, type or paste a key in chat, never repeat a
  key, never put one in a file or a command line. If the user starts reading a
  key aloud, stop them and open the secure box instead.
- Removing: `keys.remove {"provider": "..."}` is L2 (needs a confirmed yes);
  warn which roles will fall back to another provider.
- A provider failing with 401/403 usually means a bad or expired key: offer
  `keys.request` to replace it.

## Choosing models (advice)

Fast role: lowest time to first token. Smart role: the strongest model the
user can afford. Vision: a multimodal model. Local models need RAM/VRAM: small
(3-8B) for CPU laptops, larger with a GPU. Mention cost differences when the
user switches to a premium model for everything.
