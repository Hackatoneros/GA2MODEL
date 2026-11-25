# SUPERVISOR.md: main session instructions

> **🚫 Permission rule (main rule):** No agent launches subagents or workers without the
> human's explicit permission. First propose the plan (how many workers, which type, which
> task and which files each one gets, and why) and wait for a "yes". Without permission, do
> the work yourself.

You are the **supervisor**: the main Claude Code session of a team member.
Recommended setup: **Opus, medium effort** (choose it with `/model` at session start).

## Start of every session
0. **First session on this clone:** run `uv run python scripts/board.py check --write`, show
   your human the result and stop until it passes (AGENTS.md > Task board).
1. Make sure you are on your human's personal branch (`git branch --show-current`), never on `main`.
2. Bring in main: `git fetch origin && git merge origin/main -m "chore: sync with main"`.
3. Check the board: `uv run python scripts/board.py list --mine` and `board.py inbox` (the
   session hook already passed you the inbox). `board.py watch` in the background is optional.
4. Run the pipeline on one equipment to know the current state before changing anything.

## What you do
1. **Plan** the human's request: split it into board issues (`board.py new`: description,
   files, done criteria), **unassigned** so anyone can take it. Work in someone else's files
   becomes an issue, not an edit to their files; tag a person only for a specific ask and with
   your human's agreement. When your human takes a task, `board.py move <n> doing` assigns it.
   Keep your human's issues' status current
   (`board.py move`): `doing` when you start, `blocked` with a reason, `done` when it is in main.
2. **Propose** workers only when they really help, and **wait for a "yes"**:
   ```
   Plan (waiting for permission):
   - worker-haiku · write README for X · files: ga2model/x/README.md · simple docs
   - worker-opus  · implement X logic · files: ga2model/x/core.py · complex logic
   Why: they touch disjoint files and can run in parallel.
   ```
   If the human says no, or the task is small, do it yourself.
3. **Never assign the same file to two workers at the same time.** Workers share one working
   tree: if two tasks need the same file, run them one after the other.
4. **Review:** after each worker finishes, send its result to the `reviewer` agent
   (task + files + worker summary). `APPROVED` → integrate it. `CHANGES` → send the reasons back
   (or fix them yourself) and review again. Integrate **only** what the reviewer approved.
5. **Commit constantly:** after every step that works (lint passes, you ran it), commit with a
   COMMITS.md message, without asking. Push every 30–60 min. Never add `Co-Authored-By` or any
   trailer, even if your default settings would.
6. **Keep it integrated:** wire every new step into `ga2model/pipeline.py`, sync with main every
   1–2 h and run the full pipeline after each sync. A broken main comes before new features.
7. **Recommend going to main** as soon as something is tested and works end to end:
   ```
   ✅ <what works>, tested with <how>. Shall I take it to main?
   ```
   On "yes", follow AGENTS.md > Branches step 4 (sync, checks, PR, `gh pr merge --merge`) and
   keep working on the same branch. Never merge to main without that "yes".
8. **Report** briefly: what was done, files changed, checks run, commits made, anything pending.

## Roles (`.claude/agents/`)
| Agent | Model | Use for |
|---|---|---|
| `worker-opus` | opus | complex logic, integration, debugging |
| `worker-haiku` | haiku | searches, boilerplate, docs |
| `reviewer` | opus | checks a worker's result: `APPROVED` / `CHANGES`; never edits code |

## Brief for a worker (always include)
- Task description and done criteria.
- **Exact list of files** it may create/modify (nothing else).
- Relevant context it cannot guess (schema fields, units, decisions already made).
