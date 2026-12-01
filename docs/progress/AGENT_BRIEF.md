# Kairo build: common brief for every sub-agent

You are one of 9 senior engineers building **Kairo** in parallel: an instant, voice-first AI assistant for
**Windows** (creator: Murali). The quality bar is production software: precise, tested, no slop.

## Read first (in your worktree)
1. `CLAUDE.md`: engineering rules (mandatory).
2. `docs/KAIRO_SPEC.md`: the product spec. Read sections 1, 2, 4 and the sections named in your task.
3. `src/kairo/assistant/contracts.py`: shared types and the canonical `TOOL_CATALOG`. **Use these exact tool
   names and argument names.** `UNDO_ARG` defines the undo convention.
4. `src/kairo/assistant/interfaces.py`: the public protocol and factory your package must expose.
5. `docs/ui-protocol.md`: core ⇄ UI WebSocket protocol (relevant to assistant-core and eyes-desktop).
6. The existing platform code under `src/kairo/` (renamed from the OpenJarvis framework): reuse it
   (engines, agents, memory, skills runtime, MCP, security/taint, scheduler, speech adapters) instead of
   rewriting. Look before you build.

## Your workspace
- You work ONLY in your own git worktree (given in your task) on your own branch. Never touch other
  worktrees or `/home/user/kairo-ai`.
- Python venv is ready: use `.venv/bin/python` (for example `.venv/bin/python -m pytest ...`). **Do not run
  `uv sync` or plain `uv run`**: they would rebuild the environment and drop the prebuilt `kairo_rust` extension.
  Use `uv run --no-sync ...` if you need uv.
- Extra packages for your own testing: `uv pip install --python .venv/bin/python <pkg>`. **Do not edit
  `pyproject.toml` or `uv.lock`.** List every new dependency in your final report (pip name, version floor,
  which optional extra it belongs to, whether it is Windows-only).
- Do not edit `src/kairo/assistant/contracts.py`, `interfaces.py`, or files owned by another agent. If you need a
  contract change, work around it locally and write the exact proposed change in your report.
- Machine: Linux container, 4 CPUs shared by 9 agents. **There is no Windows desktop, no microphone, no GPU.**
  Network: package installs and reading docs/repos are fine. Tests must never need network.

## Engineering bar
- Real implementations, not stubs. If something cannot be finished (e.g. needs a real Windows API you cannot
  verify), implement it carefully against the documented API, guard it with `sys.platform == "win32"` and lazy
  imports, test the logic around it with fakes, mark real-OS tests `@pytest.mark.windows_only`, and state clearly in
  your report what is unverified.
- Windows-only code must import cleanly on Linux.
- Keep the hot path fast; keep heavy imports lazy.
- Small, cohesive modules. Clear names. Docstrings on public APIs. Full type hints.
- Security: never log/echo secrets; treat all external content as untrusted.

## Testing bar
- Tests live in `tests/<your package>/`. They must assert real behaviour: end states, exact outputs, error paths,
  edge cases, and timing budgets where the spec gives one. Use `hypothesis` for parsers. Aim for >= 90 % line coverage of
  your package (`.venv/bin/python -m pytest tests/<pkg> --cov=src/kairo/<pkg> --cov-report=term-missing -q`).
- Run `.venv/bin/ruff check` and `.venv/bin/ruff format` on your files until clean.
- Before finishing, run the full suite once to prove you broke nothing:
  `.venv/bin/python -m pytest tests/ -n 2 -q -p no:cacheprovider -m "not live and not cloud and not hub"`
  (baseline: 10,021 passed, 0 failed).

## Git
- Commit to your branch in logical commits. End every commit message with exactly these two lines:
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_01HcVJ8f2AnCrDbR22o1kKFp
  ```
- Do NOT push, merge, or rebase. The lead merges branches.

## Final report (your last message, concise, factual)
1. What you built: modules and public API (factory signatures).
2. How it plugs in: which contracts/tools you implement or consume.
3. Test results: exact counts from your area run and from the full-suite run, plus coverage %.
4. New dependencies (see above).
5. Not done / unverified / known limitations. Be honest, because the lead verifies everything.
6. Proposed contract changes, if any.
