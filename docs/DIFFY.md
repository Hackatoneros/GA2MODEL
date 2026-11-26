# diffy

**diffy** is the project's version controller: a git-style store for what the pipeline produces,
living in `ga2model/versioning/` (stdlib only, no external tooling). Git tracks our source code;
diffy tracks the *outputs* — every revision of every equipment, and every delta between two
revisions, with the full lineage and the hash of each artefact. When an engineer approves a
revision, diffy is the record of what was approved, and against what it was checked.

Everything is automatic: each pipeline run commits its revision (and the delta, when a pair of
revisions was compared). Nothing is ever overwritten — the artefacts of a revision live in
`outputs/<TAG>/<rev>/`, and a commit stores their sha256, never a copy. The history is an
append-only `log.jsonl` per TAG, so it can be inspected (and diffed) with plain tools.

## Commits

Two kinds of commit, one history per TAG:

- **Revision commit** — one run of one revision: hashes every artefact in `outputs/<TAG>/<rev>/`
  (`equipment.json`, `model.ifc`, ...), the source documents and the draft/approved status,
  and links to the previous commit as its parent.
- **Delta commit** — one revision pair (rev1 → rev2): hashes `delta_<rev1>_<rev2>.json/.md/.ifc`
  and takes **both revision commits as parents**.

Commit identity follows the data, not the derived files: `model.ifc` is regenerated on every run
(its timestamps change), while the same extraction produces the same `equipment.json`. Re-running
an unchanged revision or an unchanged delta re-commits the same entry instead of piling up
duplicates — but a changed value, or a changed delta, creates exactly one new commit.

## Commands

diffy reads the outputs folder from `GA2MODEL_OUTPUTS` (default `outputs/`); point it at
`outputs/tr` after a run with `--out outputs/tr`.

```bash
uv run python -m ga2model.versioning log SYNTH-V101              # history: revisions, deltas, tags
uv run python -m ga2model.versioning status SYNTH-V101 rev2      # working folder vs last commit
uv run python -m ga2model.versioning diff SYNTH-V101 rev1 rev2   # the committed delta + its hashes
uv run python -m ga2model.versioning blame SYNTH-V101 rev2 shell.tangent_length  # one value, its source
uv run python -m ga2model.versioning tag SYNTH-V101 rev2 approved                # point a tag at a commit
```

- `status` returns `clean` when the folder still hashes exactly as committed, else lists the
  modified, missing and untracked files (exit code 1).
- `diff` shows the delta commit (its parents and the sha256 of each delta file) followed by the
  delta markdown, and is `dirty` when the delta was regenerated without a new commit.
- `blame` prints one field with its evidence: value, unit, confidence, status and every source
  (document, page or cell, raw text, method).
- `tag` points a name (e.g. `approved`, `released`) at a commit in `tags.json`. Tags never mutate
  existing commits.

## Files

```
outputs/<TAG>/log.jsonl    # append-only history: commits with files, parents, documents, status
outputs/<TAG>/tags.json   # tag name -> commit id
outputs/<TAG>/<rev>/      # the artefacts of one revision, stored once, never overwritten
```

## Roadmap

The readable change report of [#87](https://github.com/Hackatoneros/IndesiaHack/issues/87)
(`report_<rev1>_<rev2>.md` and `.pdf`) joins the delta commit next to the other delta artefacts:
diffy will hash and list it like any other delta file.
