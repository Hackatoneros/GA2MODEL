# Evaluation: is the JSON getting better or worse?

Every change to extraction is measured on **real TR data** against the previous state, and a
regression is visible even when the average goes up. Synthetic data is a smoke test only.

## Which tool for what
| Tool | Use it for |
|---|---|
| `eval.check` | quick check after an extraction change: fields vs the answer key, with a crop of the drawing per value (AGENTS.md rule for PRs) |
| `eval.show --tag <TAG>` | by eye: the GA with every value boxed, next to our model |
| `eval.run` + `eval.compare` | history of runs on all 10 vessels, health metrics, delta and calibration scores, which fields flipped |
| `eval.selftest [--model]` | proves the scoring catches errors put in on purpose |

All of them read the same answer keys: `data/tr_truth/<TAG>/truth_<rev>.json` (outside git).

## Daily use
Step-by-step guide with a worked example: [EVAL_HOWTO.md](EVAL_HOWTO.md).
```bash
uv run python -m eval.run --label <what-changed>   # fresh pipeline run on the 10 TR vessels
uv run python -m eval.compare                      # baseline vs latest
uv run python -m eval.run --label <name> --baseline   # when a change is accepted
```
A change is accepted when: no truth field **REGRESSED**, BF-C-0003 accuracy does not drop, and
the health metrics of the other vessels do not get worse (or the core values that changed are
checked against the PDF and are right).

## Three layers
1. **Truth (BF-C-0003)**: the most complete equipment (GAD rev1 + rev2 + HDM). Truth was read
   from the documents independently of our output: 180 fields per revision, 24 nozzles, design
   data, weights, and the rev1 -> rev2 changes (elevations, sizes, orientations, standouts).
   File: `data/tr_truth/BF-C-0003/truth_<rev>.json` (never committed).
   Scored: accuracy, coverage, spurious values, nozzle set precision/recall, accuracy per field
   group, confidence calibration (Brier, ECE) and rev1 -> rev2 delta precision/recall.
2. **Health (all TR vessels, no truth needed)**: core coverage, defaults used, values confirmed
   by more than one document, conflicts, failed engineering checks, complete nozzles, IFC built.
   These say "more complete and more consistent", not "right": a misread raises coverage too.
3. **Value diff**: `eval.compare` lists every core value that changed between two runs, per TAG
   and revision, so a change on equipment without truth can be checked by eye.

## Runs and trace
Each run is stored in `outputs/eval/runs/<date>_<sha>_<label>/` with fresh outputs, git sha,
dirty flag, config snapshot and hashes of the documents and truth (compare warns when they
differ). Nothing is overwritten. Every pipeline run also writes `trace.jsonl` per TAG and
revision: for every field, the candidates read (value, document, page, method, score), the one
kept and why the others lost, or which default filled it.

## Sets
dev: BF-C-0003, BF-V-0016, 80V01, BP-T-710; holdout: 81V01, BF-C-0008 (tune on dev only).
More truth can be added with `eval.label export/import <TAG>` (pre-filled Excel sheet) if an
expert has time.

## Truth conventions (BF-C-0003)
- Elevation follows the schema: from the base of the skirt = GA `EL` (from bottom T.L.) + 8200.
- Top head nozzles B1/V1: flange face = top T.L. + 2000 standout; no plan angle.
- Projection = GA standout (centre line to flange face), shell nozzles only.
- rev1 orientations are "TO BE DEFINED BY CLIENT": truth `null`, outputting one is spurious.
- A list means the documents state several valid values (shell courses 18/20/22/26 mm, rev1
  weights differ between HDM and GA).
- Skirt openings SV1-8, S01, SA1-2 are not vessel nozzles.

## Limits
- One equipment with truth, read by an agent and not yet checked by an expert.
- Numeric tolerance: 1 unit or 0.2 %, whichever is smaller, never below 0.01. Free-text fields
  (nozzle service) are compared exactly, which is harsh.
- Geometry vs the reference IFC: only `BF-C-0003.ifc` models the vessel itself (fabrication
  detail, part labels in a `ProjectName` property); BF-C-0001, BF-C-0008 and BW-C-0001 are steel
  structures (platforms, ladders) for indirect checks only. Scored by `eval/score.py`
  `score_geometry` (#16).
- `ga2model.delta` skips values first stated in a later revision (e.g. rev2 orientations), so
  delta recall on BF-C-0003 cannot pass 0.69 even with a perfect extraction.
