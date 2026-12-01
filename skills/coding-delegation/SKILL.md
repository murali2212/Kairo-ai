---
name: coding-delegation
description: "Decide when and how to hand coding work to a coding agent (Claude Code, Codex, OpenHands) running as a background task - writing apps or scripts, fixing bugs, refactoring a repo, adding tests - with a clear brief, scope, acceptance checks and progress updates, while Kairo stays free for voice. Use when the user says \"build me an app\", \"write a script that\", \"fix this bug\", \"refactor my project\", \"use Claude Code\", \"ask Codex to\", or any multi-file programming task."
license: Apache-2.0
allowed-tools: files.search files.open_folder shell.run notify.toast
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: "build me an app; write a script; fix this bug; refactor my project; use claude code; ask codex; openhands; coding task; write code; add tests; debug my code; make a website"
  kairo-summary: "Small one-file snippets: answer directly. Multi-file or long work: create an agent task with a written brief (goal, repo path, constraints, done-when checks, do-not-touch list), pick the worker (Claude Code for repo edits, Codex for scoped tasks, OpenHands for sandboxed runs), report progress, review the diff and test results before telling the user it is done. Pushing/deploying is L2."
---

# Coding delegation

**Do it yourself** when the answer is one snippet or a one-file script under
about 50 lines, or an explanation. **Delegate** when it touches several files,
needs running tests, will take more than a couple of minutes, or the user
names an agent.

## Brief template (send to the worker)
- Goal in one sentence and why.
- Repository path / branch (create a new branch; never work on main).
- Constraints: language, libraries allowed, style, files not to touch.
- Done when: concrete checks (tests pass, command output, screenshot).
- Report back: summary, files changed, how to run it, open questions.

## Choosing the worker
- Claude Code: edits inside an existing repo, refactors, multi-step debugging.
- Codex: well-scoped tasks and quick fixes.
- OpenHands (CodeAct): sandboxed execution when the code should not touch the
  user's machine directly.

## While it runs
The task appears on the task board; tell the user "On it, I'll tell you when
it's done." Relay only meaningful progress. When done: review the diff summary
and the test output, then report in two sentences and offer to open the
folder (`files.open_folder`). Installing dependencies system-wide, pushing to
GitHub, deploying, or deleting files are L2 and need the owner's yes.
