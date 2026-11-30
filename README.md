# Kairo

**Say it. It's done.** Kairo is an instant, voice-first AI assistant for Windows.
It works with any AI provider or local model and can operate your whole PC, safely.

> Created by **Murali** ([@murali2212](https://github.com/murali2212)).
> Status: **early build (v0.1)**. See [`docs/KAIRO_SPEC.md`](docs/KAIRO_SPEC.md) for the full design.

## What Kairo does

- **Instant**: common commands run in about 0.2 s with no AI call, and anything you repeat becomes an instant reflex.
- **Natural voice**: "Hey Kairo", talk over it, interrupt it; streaming speech in and out.
- **Any brain**: OpenAI, Anthropic, Google, Groq, OpenRouter, DeepSeek, Mistral, xAI and more, or local models (Ollama, LM Studio, llama.cpp, vLLM). Say *"switch to local"* or *"use Claude for hard tasks"* and it changes.
- **Full Windows control**: apps, windows, files, settings, media, browser, any app's buttons, screen reading.
- **Teaches by drawing**: arrows, circles, highlights, charts and diagrams drawn right on your screen.
- **Extends itself**: *"install this GitHub repo and use it"*. Kairo inspects it and adds it as a tool, skill or MCP server, after asking you.
- **Skills**: video editing, social media, content creation, research, documents and more.
- **Safe**: risky actions ask first, everything is logged and undoable, and a panic key stops everything.
- **Out of your way**: a small orb appears when you call it. Double-click the orb to open the dashboard.

## Quick start (developers)

```bash
uv sync --extra dev --extra server
uv run maturin develop --release -m rust/crates/kairo-python/Cargo.toml
uv run pytest tests/ -n auto -q -m "not live and not cloud and not hub"
uv run kairo            # chat in the terminal
```

## Repository layout

| Path | What |
|---|---|
| `src/kairo/assistant/` | The Kairo assistant core: contracts, daemon, event bus, executor, UI protocol |
| `src/kairo/voice/` | Real-time voice engine |
| `src/kairo/reflex/`, `src/kairo/router/` | Instant fast path, learned replay, routing |
| `src/kairo/hands/` | Windows computer control (plus a simulator for tests) |
| `src/kairo/guardian/` | Safety: risk levels, confirmations, undo, audit, panic |
| `src/kairo/models/`, `src/kairo/local/` | Model roles, switching, key vault, local model setup |
| `src/kairo/eyes/` | Screen capture, OCR, overlay drawing |
| `src/kairo/extend/` | Self-extension: install repos as tools, skills or MCP servers |
| `skills/` | Bundled skills (SKILL.md format) |
| `src/kairo/*` (other) | Platform: engines, agents, memory, skills runtime, MCP, channels, scheduler |
| `frontend/` | Dashboard and desktop app (Tauri) |

## License

Apache-2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE) for third-party attributions.
