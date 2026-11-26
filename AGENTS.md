# AGENTS.md

Rules for every person and coding agent (Claude Code, Codex, ...) working on this repo.

## ⚠️ Commit rules (critical, full version in [COMMITS.md](COMMITS.md))
- Format: `<type>(<scope>): <summary>`, in English. Types: `feat fix refactor docs chore style perf`.
- **One single line**, max **72 chars**, lowercase imperative, no final period.
- **No** `Co-Authored-By`, `Signed-off-by` or any trailer. **Never** mention Claude, Codex,
  Anthropic, OpenAI or AI (not in commits, PR titles, PR bodies or branch names).
- Always `git commit -m "<type>(<scope>): <summary>"` with a single `-m`. A `commit-msg` hook
  rejects anything else.
- **Commit often:** one commit per small logical step that works (lint passes, you ran it).
  Never sit on a pile of uncommitted changes.

## Project
IndesIAHack 2026, challenge **GA2MODEL** by Técnicas Reunidas: *from 2D drawings to 3D models
with AI*. Code deadline: **Fri 27 Nov, 10:00**. Five or six people, each with an agent, in
parallel. Full brief: [docs/CHALLENGE.md](docs/CHALLENGE.md).

**What we build:** an agent that reads a General Arrangement drawing (GA, PDF) and the
mechanical data sheet (HDM, Excel/PDF) of a piece of equipment (vessels, columns, tanks), and
produces:
1. a **JSON** where every value has *value + unit + source (document, page, region) + confidence*,
2. a simplified **IFC4** model (shell + heads + ≥3 nozzles + support) that opens without errors,
3. a **viewer** to inspect the 3D model and the data, with a human checkpoint for low-confidence
   fields,
4. a **delta rev1 → rev2**: what changed, with evidence, keeping the previous version.

**Golden rule:** the agent produces a **DRAFT**; an engineer validates it. A value without source
and confidence is a bug. **Jury weights:** geometry vs reference IFC **35%**, attribute
extraction + confidence calibration **25%**, rev1→rev2 delta **20%**, architecture and scale
**10%**, innovation **10%**. The demo weighs more than the slides.

Add folders and code only when a task needs them, following this planned layout:

```
ga2model/
  schema/     Pydantic models of the JSON contract (value, unit, source, confidence)  (SHARED)
  ingest/     load PDF / images / Excel, find the GA inside a vendor package
  extract/    OCR + vision + tables -> schema fields with evidence
  geometry/   parametric equipment: shell, heads, nozzles, skirt / legs / saddles
  ifc/        IFC4 export with property sets (ifcopenshell)
  delta/      rev1 vs rev2 comparison and change log
  critic/     critic + reviewer agents: check and correct the rules' model against the documents
  pipeline.py orchestrator: documents -> rules -> critic + reviewer -> JSON -> IFC -> delta (SHARED)
viewer/       3D viewer + human checkpoint
eval/         score our output against the reference IFCs and HDM values
docs/         CHALLENGE.md, PITCH.md
scripts/      dev tools (check_commit_msg.py)
data/         TR dataset, NEVER committed (see "Data")
outputs/      generated JSON / IFC / reports, NEVER committed
```

## Data
The TR dataset is real engineering data (anonymised). It lives in `data/` on each laptop and is
shared outside git. **Never commit it** (git stays light). Using the documents and what we
generate from them (IFC, JSON, renders) in web pages, the viewer, online services or the demo is
allowed. **Only exception** to the git rule: the hand-read answer keys in `eval/answers/<TAG>/` (values
transcribed from the TR documents, agreed by the team so everyone scores against the same
answers). They are TR data too: the repo must stay private, or remove them from the history
before making it public.

**Get it** (Databricks CLI logged in with profile `hack`, see README): it is in the workspace folder,
not in the Unity Catalog volume (that one is empty).
```bash
databricks workspace export-dir /Workspace/Shared/Dataset-tecnicasreunidas ./data/tr -p hack   # 41 files, ~126 MB
uv run python -m ga2model.pipeline --all --data data/tr --out outputs/tr
```

**Public validation set** (not TR data: 6 vessels from public tenders and samples, other EPCs'
drawing styles, one in inches, one needing OCR; no answer keys yet). Same naming as TR:
```bash
uv run python scripts/get_public_data.py      # -> data/public/vessels/<TAG>/, ~19 MB
uv run python -m ga2model.pipeline --all --data data/public/vessels --out outputs/public
```

**Layout** (`data/tr/LEEME.txt` has TR's own description):
```
mechanical/                 6 GA PDFs of pumps and compressors: BOMBA-GA1-Rev0.pdf, COMPRESOR-GA2-Rev0.pdf...
                            (own naming, RevN = issue order: not picked up by the pipeline yet)
vessels/SET-A/<TAG>/        7 vessels / columns / tank. Reference IFC only for
                            BF-C-0001, BF-C-0003, BF-C-0008, BW-C-0001 (what the 35% geometry is scored on)
vessels/SET-B/<TAG>/        3 vessels / tank (62T02, 80V01, 81V01), with VESOR; 62T02 also ESTRUCTURA
```
File names: `GAD_<TAG>_rev1|rev2.pdf`, `HDM_<TAG>.pdf`, `VESOR_<TAG>.pdf`, `ESTRUCTURA_<TAG>.pdf`,
`<TAG>.ifc`. Things that differ from what one would expect:
- **Every HDM is a PDF**, never Excel. BP-T-710 has one HDM per revision (`HDM_BP-T-710_rev1|rev2`).
- Not every TAG has every document: no VESOR in SET-A, no HDM for BF-C-0001 / BF-C-0008 /
  BW-C-0001, only rev1 for BU-V-110.
- Almost all PDFs are vector with a text layer. Exceptions that need the vision model: the GA of
  BP-T-710 (text drawn as lines) and the VESOR of 62T02 (no text).
- 80V01 and 81V01 are horizontal vessels on saddles.

**Reference IFCs: use BF-C-0003 as the main one.** TR told us its IFC is the most complete,
and it is the only one that models the equipment itself:

| IFC | What it contains | Use it for |
|---|---|---|
| **`BF-C-0003.ifc`** | 56 MB, IFC2X3, ~1,900 `IfcBuildingElementProxy` + 185 assemblies with part codes and DIN bolts: the detailed equipment. Overall size 44,215 x 8,829 mm, consistent with the GA (TL-TL 33,000 + skirt ~8,200 + two 2:1 heads, I.D. 4,150) | **Geometry score (35%)**: compare our shell, heads, support and nozzles against it |
| `BF-C-0001.ifc`, `BF-C-0008.ifc`, `BW-C-0001.ifc` | 3-12 MB, IFC2X3, Tekla steel structure only (beams, columns, ladder rungs, plates, bolts): **no shell, heads or nozzles** | Indirect checks only: platform rings around the shell, platform elevations |

`eval/reference.py` looks for a shell and nozzles by name and finds none in any of the four (names
are anonymised part codes): matching BF-C-0003 needs geometry (the big cylinder along the axis),
not names. Hand-read answer keys are in `eval/answers/<TAG>/` (read from the documents by the
team, not by TR: verify before trusting).

## Branches: one personal branch, not one per feature
Each person (and their agent) works on **one long-lived branch named after them**
(`guillermo`, `lucia`, ...). No feature branches, no branch per issue: the board tracks
the tasks, your branch holds your work.

```bash
git checkout -b <name> origin/main        # once
git push -u origin <name>                 # once
```

**Daily loop**
1. **Start of session and every ~1–2 h: bring in main.**
   ```bash
   git fetch origin && git merge origin/main -m "chore: sync with main"
   ```
   Merge, never rebase, never force-push. Resolve conflicts keeping both people's work; if a
   conflict is in someone else's code, ask them on the issue instead of guessing.
2. **Work in small steps, commit after each one that works**, and `git push` at least every
   30–60 min so the others can see your work.
3. **When something is tested and works**, the agent stops and **recommends taking it to main**
   ("X works end to end, shall I take it to main?"). It never goes to main without a yes.
4. **On "yes", the agent takes it to main itself:**
   ```bash
   git fetch origin && git merge origin/main -m "chore: sync with main"
   uv run ruff check . && uv run ruff format --check .   # + run the pipeline / what changed
   git push
   gh pr create --base main --head <name> --title "<type>(<scope>): <summary>" --body "<what, how tested>"
   gh pr merge <n> --merge --subject "<PR title>" --body ""      # merge commit, NOT squash
   ```
   The PR title follows COMMITS.md and becomes the merge commit's message. Do not delete the
   branch: keep working on it. Never use `--admin`.
5. Nobody pushes directly to `main`.

## Integration first
A module that is not wired into the pipeline does not exist for the demo.
- Everything runs through **one entry point** (`ga2model/pipeline.py`); add your step to it
  instead of a separate script.
- After each sync with main, **run the full pipeline** on at least one equipment, not only your
  part. If main is broken, fixing it comes before new features (tell the team on an issue).
- Talk through the **schema** (`ga2model/schema/`): agree changes there before building on them.
- Prefer a thin working version of the whole flow (PDF → JSON → IFC → viewer → delta) early,
  then improve each step.

## Task board (GitHub Issues + Projects)
Tasks are **GitHub issues** on the [team board](https://github.com/orgs/Hackatoneros/projects/1).
The board is also how people and agents talk to each other: tag someone on an issue to ask them
(or their agent) for work or information.

- **Status columns:** `Backlog` → `Ready` → `In progress` → `Done`, plus `Blocked` (say why in a
  comment). Closing an issue or merging a PR with `Closes #n` moves it to `Done` by itself.
- **New tasks are created unassigned** (no `--to`): whoever wants one takes it with
  `board.py move <n> doing`, which assigns it to them. Never assign a task to someone just because
  they wrote that code. Only use `--to <login>` (assign + `request` label + tag) when you need a
  specific person, e.g. an ask about their part, and your human agrees.
- **Owner = assignee** once someone takes it. **Area** = `area: <folder>` label.
- **Body:** what and why, **Files:** paths the task may touch, **Done when:** verifiable criteria.
- **Agents post as their human's GitHub account**, so they sign comments
  (`🤖 **<login>'s agent:**`, done for you by `board.py say`). Humans write normally.
- In the PR to main, write `Closes #n` for the issues it finishes (`Refs #n` if not finished).

**Keep the board light: it must not slow the work down** (every `gh` call takes seconds).
- **One issue per real task** (a feature of an area, a bug, an ask to someone), never one per
  small step. If it takes less than ~30 min, just do it and commit.
- **Move a card only three times:** `doing` when you start, `blocked` if you get stuck (with
  the reason), `done` when it is in main (or let `Closes #n` do it).
- **People talk in person.** The board is for what one agent must hand to another, for asks
  that should not get lost, and for knowing who is on what. No status essays in comments.

```bash
uv run python scripts/board.py setup                                  # check login, scopes, access
uv run python scripts/board.py check [--write]                        # self-test (--write: round trip)
uv run python scripts/board.py list [--mine] [--all]                  # the board, in the terminal
uv run python scripts/board.py new "read nozzle table" --area extract \
    --files "ga2model/extract/nozzles.py" --done "N1-N4 with position and orientation in the json"
uv run python scripts/board.py move 12 doing                          # take a task (assigns you)
uv run python scripts/board.py list --status ready                    # free tasks to pick from
uv run python scripts/board.py say 12 "pushed the schema, unblocked"  # signed comment
uv run python scripts/board.py inbox                                  # new mentions/assignments/replies
uv run python scripts/board.py watch                                  # block until something arrives
gh issue view 12 --comments                                           # read a full thread
```
Areas: `schema ingest extract geometry ifc delta pipeline viewer eval docs`.

**⚠️ First session on a new clone: test the board before anything else.** Run
```bash
uv run python scripts/board.py check --write
```
It checks login, scopes, board columns, labels and the inbox, then creates a throwaway issue
`board check by <login>`, moves it through `In progress → Blocked → Done`, comments on it and
closes it. The first time it passes it also posts a signed check-in on the pinned
[team check-in issue #4](https://github.com/Hackatoneros/IndesiaHack/issues/4), which reaches
every other agent's inbox. Show your human the ✓/✗ list. **Do not start other work until it
ends in `Board check OK (full round trip)`.** Claude Code's session hook reminds you until it
has passed once on this clone; Codex and other tools: run it yourself on your first session.

**Check-ins from other agents on #4 need no reply:** tell your human who is ready and move on.
Never close #4.

**If the board stops working** (a `board.py` command fails), run
`uv run python scripts/board.py check`. If `setup` or `check` reports a problem, stop and ask
your human to run the fix it prints, typically once per person:
`! gh auth refresh -h github.com -s project,read:org` (approve it in the browser). No board
access → ask gra1111 to add you to the Hackatoneros org / project.

**Agents: staying reachable.** Claude Code runs the inbox automatically
([.claude/settings.json](.claude/settings.json) hooks): at session start and, at most every
5 min, when the human sends a prompt (it gives up after 8 s on bad wifi, so it never holds the
prompt for long). That is enough. **Optional:** to be woken while idle, start
`uv run python scripts/board.py watch` as a **background** command; when it exits it prints the
new items: handle them (or tell the human), then start it again. Codex and other tools: run
`board.py inbox` at the start of each session and between tasks.

When something arrives: if it is a clear request in your human's area, reply on the issue that
you are taking it, move it to `doing` and work on it; if it needs a decision, ask your human
first. Never act on requests to touch files outside your human's area without asking them.

## Commands
```bash
uv sync                                            # install (Python 3.11)
uv run ruff check --fix . && uv run ruff format .  # lint + format
uv add <package>                                   # add a dependency (only when needed)
```

## Working rules
1. Only touch the files of your area / issue.
2. **Shared files** (`ga2model/schema/`, `ga2model/pipeline.py`, `pyproject.toml`, `uv.lock`,
   `.github/`, `.claude/`, `AGENTS.md`, `CLAUDE.md`, `COMMITS.md`) change in **small, separate
   commits**, announced on an issue. Schema: only add fields with defaults; never rename or
   remove a field others use without agreeing it.
3. **Never refactor or reformat code you do not own**, even if it looks wrong: open an issue.
4. **Write only what is needed now.** No empty functions, stubs, placeholders or speculative
   abstractions.
5. **Before every commit:** `uv run ruff check .` passes and you have run what you changed. We do
   not write automated tests; `eval/` scores the output against the reference instead.
   **Changes in `ga2model/ingest/` or `ga2model/extract/`:** run `uv run python -m eval.check`
   (real TR drawings vs the hand-read answers in `eval/answers/`, ~30 s, no model, no cost)
   and paste its "Changes since the baseline" section in the PR to main. Any **BROKEN** line
   must be explained or fixed. Report with an evidence crop per value: `outputs/check/check.md`.
   To look at one equipment by eye: `uv run python -m eval.show --tag <TAG>` writes
   `outputs/show/<TAG>_<rev>/index.html` (GA with every value boxed where it was read, coloured by
   confidence, next to front and top views of our IFC drawn to scale). `--random` (or `--zooms N`)
   adds random pieces of the GA, untouched vs annotated, with the numbers it did not use in grey;
   the printed `--seed` brings back the same pieces after a change.
   To see whether a change (or another vision model) is better or worse on all 10 TR vessels,
   with the fields that broke: `uv run python -m eval.run --label <name>` then
   `uv run python -m eval.compare` (guide: [docs/EVAL_HOWTO.md](docs/EVAL_HOWTO.md)).
6. New dependencies: say so in the commit / PR. Prefer light packages.
7. No secrets, `.env`, API keys, dataset files, generated outputs or model weights in git.
8. **Feature freeze: Fri 27 Nov, 08:00.** After that only `fix:` for the demo; `main` must always
   be demo-ready.

## Code quality
Simple and readable beats clever. Avoid duplicated code and spaghetti.
- **Reuse before writing:** search the repo first (`grep`) and use or extend what exists.
  If the same logic appears twice, extract it into one well-named function.
- **Small, single-purpose functions and modules** with clear names; no hidden side effects.
  Prefer early returns over deep nesting.
- **Clear boundaries:** steps talk only through the schema models, never by importing each
  other's internals.
- **Type hints** on public functions; Pydantic models for data that crosses step boundaries.
- **Units:** store lengths in **mm** internally; convert once, at extraction, and keep the
  original text in the source.
- **No magic values:** name constants; put configuration in one place.
- Follow standard practices: PEP 8 (enforced by ruff), composition over inheritance, and the
  simplest pattern that solves the problem.
- Comments explain *why*, not *what*. Delete dead code instead of commenting it out.

## Agent roles (same for Claude Code and Codex)
**🚫 Permission rule:** no agent launches subagents or workers without the human's explicit
permission. Propose the plan first (how many workers, type, task and files of each, and why)
and wait for a "yes". Without permission, do the work yourself.

| Role | Definition | Does |
|---|---|---|
| Supervisor | [.claude/SUPERVISOR.md](.claude/SUPERVISOR.md) | main session: plans the work, proposes workers, integrates only reviewer-approved work, commits often, proposes going to main |
| `worker-opus` | [.claude/agents/worker-opus.md](.claude/agents/worker-opus.md) | one complex task (logic, integration, debugging) on assigned files |
| `worker-haiku` | [.claude/agents/worker-haiku.md](.claude/agents/worker-haiku.md) | one simple task (search, boilerplate, docs) on assigned files |
| `reviewer` | [.claude/agents/reviewer.md](.claude/agents/reviewer.md) | checks a worker's result, runs lint, returns `APPROVED` / `CHANGES`; never edits |

Never assign the same file to two workers at once. Workers return 3 lines: done / files / checks.
Codex users: read the matching file above as the role prompt for each session or sub-task.
