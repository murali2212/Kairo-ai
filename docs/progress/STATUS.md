# Kairo build status (paused 2026-11-30 for the owner's weekly usage limit)

## Done: merged into `develop`, tested
| Part | Package | Notes |
|---|---|---|
| Assistant core | `kairo.assistant` | bus, executor, brain/LLM loop, tasks, IPC (docs/ui-protocol.md), daemon, `kairo assistant` CLI |
| Guardian | `kairo.guardian` | risk levels, PowerShell/cmd analysis, rules, hash-chained audit, undo, panic |
| Reflex + Router | `kairo.reflex`, `kairo.router` | zero-AI commands, learned replays, shortcuts, routing |
| Hands | `kairo.hands` | Windows control + fake desktop; live tests pass on windows-latest |
| Models + Local | `kairo.models`, `kairo.local` | 18 providers, fallback, vault, voice model switching; local setup untested (needs GPU laptop) |
| Desktop orb + dashboard | `desktop/orb`, `kairo.assistant.web` | Murali's orb with "hey kairo" wake phrase, sends commands to Kairo and speaks replies (Windows speech); double-click opens the dashboard. Built and launched on windows-latest CI; not yet tried on the laptop. Try it: docs/QUICKSTART-WINDOWS.md |

Tests: full suite 12,529 passed / 0 failed (Linux). Windows CI (`Kairo on Windows`): 2,318 passed / 0 failed, orb compiled.

## Paused: work in progress on pushed branches (not reviewed, not merged)
| Branch | Approx. state | Remaining |
|---|---|---|
| `feat/voice` | ~75% | phrase chunker, dictation, final tests, report |
| `feat/eyes-desktop` | ~60% | orb host, double-click dashboard, overlay renderer, protocol client (incl. `ui.key_request`), Playwright screenshots |
| `feat/extend` | ~50% | installer, registrations, install tests |
| `feat/skills` | ~40% | most first-party skills, external catalog, `kairo.skillpack` provider + tests |

## How to resume
1. For each paused branch: check it out in its own worktree, `uv sync --extra dev --extra server`,
   build/install the Rust extension (see README), `git merge develop`, then continue the brief in
   `docs/progress/AGENT_BRIEF.md` plus that part's section of `docs/KAIRO_SPEC.md`.
2. Lead reviews each branch (tests, lint, spot checks), merges into `develop`, runs the full suite.
3. Independent QA / red-team pass, then the test report: `python scripts/kairo_report.py`.
4. Owner laptop checklist: tests marked `windows_only`, `needs_gpu`, `needs_mic`.
