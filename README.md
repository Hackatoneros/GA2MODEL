# IndesIAHack 2026 · GA2MODEL

Técnicas Reunidas challenge: **from 2D drawings to 3D models with AI**. An agent reads a General
Arrangement drawing (GA) and the mechanical data sheet (HDM) of a vessel, extracts traceable
geometry and data (value + unit + source + confidence), generates an **IFC4** model, shows it in
a viewer with a human checkpoint, and explains what changed between **rev1 and rev2**.
Python 3.11 monorepo. Details in [AGENTS.md](AGENTS.md#project) and
[docs/CHALLENGE.md](docs/CHALLENGE.md).

```
GA + HDM (PDF / Excel) → extraction → JSON with confidence → IFC → viewer → delta rev1 vs rev2
```

## Quick start
Needs [uv](https://docs.astral.sh/uv/getting-started/installation/) (`curl -LsSf https://astral.sh/uv/install.sh | sh`)
and the GitHub CLI logged in with board access (`gh auth login -s project,read:org`).

```bash
git clone https://github.com/Hackatoneros/IndesiaHack.git
cd IndesiaHack
uv sync                                                                   # env + deps
uv run pre-commit install --hook-type pre-commit --hook-type commit-msg   # FIRST STEP: git hooks
git checkout -b <your-name> origin/main && git push -u origin <your-name> # your branch
uv run python scripts/board.py check --write                              # "Board check OK (full round trip)"
```

Put the TR dataset in `data/` (shared outside git, never committed). The shared copy is in the
Databricks **workspace** folder `/Workspace/Shared/Dataset-tecnicasreunidas` (not in the Unity
Catalog volume, which is empty). With the [Databricks CLI](https://docs.databricks.com/dev-tools/cli/install.html)
logged in (`databricks auth login --host https://adb-7405608071222425.5.azuredatabricks.net --profile hack`):

```bash
databricks workspace export-dir /Workspace/Shared/Dataset-tecnicasreunidas ./data/tr -p hack   # ~126 MB, 41 files
uv run python -m ga2model.pipeline --all --data data/tr --out outputs/tr                        # real data only
```

The hooks run ruff on every commit and reject commit messages that break
[COMMITS.md](COMMITS.md) (one line, conventional, **no Co-Authored-By**).

## How we work
Read [AGENTS.md](AGENTS.md) (rules for people and agents) and [COMMITS.md](COMMITS.md).

- **One personal branch per person**, not one per feature. Bring main in often
  (`git fetch origin && git merge origin/main -m "chore: sync with main"`).
- **Commit small and often**; push at least every 30–60 min.
- When something works, your agent proposes taking it to main. On your "yes" it opens the PR and
  merges it itself with a **merge commit** (no squash), keeping your branch alive.
- Keep everything **integrated**: one pipeline, run end to end after every sync.
- Tasks and asks between people: issues on the [team board](https://github.com/orgs/Hackatoneros/projects/1),
  driven by `uv run python scripts/board.py` (see [AGENTS.md](AGENTS.md#task-board-github-issues--projects)).
- **Feature freeze Fri 27 Nov 08:00. Code deadline Fri 27 Nov 10:00.**

## Protecting `main` on GitHub (repo admin, once)
Settings → Rules → Rulesets → **New branch ruleset**:
- Target: default branch (`main`), Enforcement: **Active**, no bypass list.
- ✅ **Restrict deletions**, ✅ **Block force pushes**.
- ✅ **Require a pull request before merging**, required approvals: **0** (each person merges
  their own PR; this only blocks direct pushes). Allowed merge methods: **Merge**.

Also in Settings → General → Pull Requests: allow **merge commits**, set the default merge
commit message to **"Pull request title"**, and leave "Automatically delete head branches" **off**
(personal branches are reused).

## Run it
By default (`--reader auto`) the pipeline reads with rules on the PDF text layer and vector lines
**plus** the vision model `databricks-claude-opus-5-5` on the team's Databricks workspace, for the
key fields and what the rules miss. The token comes from the Databricks CLI (`databricks auth login
-p hack`, it lasts ~1 h); with no token or no network it says so and runs rules only. Force one with
`--reader rules` (offline, free, deterministic) or `--reader rules+local`.

Another model on the same workspace is one variable away:

```bash
GA2MODEL_VLM_MODEL=databricks-claude-haiku-5-5 uv run python -m ga2model.pipeline --tag BF-C-0003
databricks serving-endpoints list -p hack    # every endpoint the workspace serves
```

Haiku 5.5 is the cheap option for big `--all` runs: measured on the 6 hand-labelled TR GAs it
matched Sonnet / Opus 5.5 at a fraction of the cost (Opus 5.5: ~6 s per drawing tile, BF-C-0003
rev1 end to end in 73 s).

For outlined or damaged PDF text, install the English language data once with
`uv run python scripts/setup_ocr.py` (about 4 MB, cached outside git). PyMuPDF then runs OCR
locally only on unreadable regions and caches their located words. `GA2MODEL_TESSDATA` can point
to an existing language-data directory. OCR readings remain in the engineer's review queue.

```bash
uv run python -m eval.synthetic                               # synthetic sample in data/SYNTH-V101 (until the TR data is in data/)
uv run python -m eval.synthetic_horizontal                    # horizontal vessel on saddles in data/SYNTH-H201
uv run python -m ga2model.pipeline --tag SYNTH-V101           # rev1 + rev2 -> outputs/SYNTH-V101/ (JSON, IFC, delta)
uv run python -m ga2model.pipeline --all                      # every TAG found in data/
uv run python -m eval.score                                   # outputs/eval/report.md (accuracy, calibration, geometry, delta)
uv run python -m eval.check                                   # real TR drawings vs eval/answers: outputs/check/check.md
uv run python -m eval.check --save-baseline                   # make this run the reference the next ones compare to
uv run python -m eval.show --tag BF-C-0003                    # by eye: GA with every value boxed + our model's views
uv run python -m eval.show --random                           # random TAG + 6 random zooms: drawing vs what was read
GA2MODEL_OUTPUTS=outputs/tr uv run python -m ga2model.versioning log BF-C-0003   # diffy: the outputs history (docs/DIFFY.md)
uv run uvicorn viewer.app:app --port 8000                     # viewer + review queue at http://localhost:8000
```

Another vision model instead of Opus (`GA2MODEL_VLM_URL`, `GA2MODEL_VLM_MODEL`, `GA2MODEL_VLM_KEY`): any
server with an OpenAI-compatible API. Tested with llama.cpp (CUDA build) + Qwen2.5-VL-7B Q4 on an 8 GB laptop GPU:

```bash
llama-server -m Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf --mmproj mmproj-Qwen2.5-VL-7B-Instruct-Q8_0.gguf -ngl 99 -c 8192 --port 8080
uv run python -m ga2model.pipeline --all --reader rules+local
```
GGUFs: `ggml-org/Qwen2.5-VL-7B-Instruct-GGUF` on Hugging Face. Ollama works too:
`GA2MODEL_VLM_URL=http://localhost:11434/v1 GA2MODEL_VLM_MODEL=qwen2.5vl:7b`. Answers are cached in
`outputs/cache/vlm/`, so re-runs (and the demo) are instant.

## Layout
See [AGENTS.md](AGENTS.md#project). `ga2model/` (schema, ingest, extract, geometry, ifc, delta,
pipeline), `viewer/`, `eval/`.
