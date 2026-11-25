# Evaluation plan: is the JSON getting better or worse?

Goal: every change to extraction is measured on **real TR data**, against the previous state, and
a regression is visible even when the average goes up. Synthetic data stays a smoke test only.

## Why hand-labelled truth
The four reference IFCs in SET-A (BF-C-0001, -0003, -0008, BW-C-0001) are **steel-structure
models** (beams, plates, ladders, railings, bolts): no shell, heads or nozzles. They only give
indirect sanity checks (overall height, platform levels). The truth for the JSON therefore comes
from the documents themselves: the GAD nozzle table, dimensions and the HDM design data.

## Evaluation set
| Set | TAGs | Use |
|---|---|---|
| dev | BF-C-0003, BF-V-0016, 80V01, BP-T-710 | tune extraction on these |
| holdout | 81V01, BF-C-0008 | only scored, never tuned on |

Mix: column, vessel, horizontal vessel on saddles, a GA without a text layer, SET-A and SET-B.
A change is accepted when it improves dev **and** does not regress holdout.
Mechanical GAs (BOMBA-GA2, COMPRESOR-GA2) come after vessels, on the fields the schema holds.

## Truth files
`data/tr/vessels/<SET>/<TAG>/truth/truth_<rev>.json` (never committed): `{path: value}` plus
`_meta`. `null` means "not in the documents": outputting a value there counts as spurious.
Core fields only: tag, type, shell, heads kind, support, design data, weights and the **complete
nozzle list** (mark, size, rating, facing, service, elevation, orientation).

Labelling: `uv run python -m eval.label export <TAG>` writes an Excel sheet pre-filled with our
output and its source page; every row is checked against the PDF and gets a status
(`ok / fix / absent / added / unsure`). Rows without status do not count. rev2 is pre-filled
with the rev1 truth, so labelling it is checking what changed. `eval.label import <TAG>`
writes the truth JSON. An expert spot-checks the holdout sheets (`checked_by` in the sheet).

## Metrics (eval/score.py)
- field accuracy, coverage, wrong, missing, **spurious** (value where truth is `null`)
- nozzle set precision / recall by mark
- breakdown by field group, by TAG and dev vs holdout
- confidence calibration: Brier, ECE, accuracy per extraction method
- rev1 -> rev2 delta precision / recall against the change between the two truths

## Runs and comparison
`uv run python -m eval.run --label <name>` re-runs the pipeline on the eval set into
`outputs/eval/runs/<date>_<sha>_<name>/` (fresh outputs, never stale), scores it and stores the
git sha, dirty flag, config snapshot and input hashes. Nothing is overwritten.
`uv run python -m eval.compare <run A> <run B>` prints the metric deltas per set and TAG and the
list of fields that **flipped** (right -> wrong, right -> missing, ...). `baseline` is the frozen
reference run.

## Trace
Each run writes `trace.jsonl` per TAG and revision: for every field, the candidates found
(value, document, page, method, score), the one kept and why the others lost
(weaker agreement, non-preferred document) or which default / derivation filled it.

## Limits
- Truth is as good as the labeller: holdout gets an expert check.
- Six equipments is small: report per-TAG numbers, not only averages.
- Geometry vs reference IFC is only a sanity check until there is a vessel IFC to compare to.
