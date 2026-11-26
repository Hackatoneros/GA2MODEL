# Pitch and demo script

One story, one equipment, start to finish: **drawing → data → model → change → decision**.
The demo follows **BF-C-0003** (the TAG with the reference IFC) and one value —
**`shell.tangent_length` = 33 000 mm** — from the HDM text to the 3D shell. Every number below
was measured on this machine, rules-only, on 2026-11-26: method, per-stage timings and their
sources are in [BENCHMARKS.md](BENCHMARKS.md), and `eval/bench.py` reproduces them.

## The 6 minutes

| Time | Beat | On screen | Say / do |
|---|---|---|---|
| 0:00 – 0:45 | Problem | GA + HDM PDFs side by side | Today an engineer transcribes these by hand: every revision, every nozzle, by eye, into a model. Days per drawing, and no trace of *where* each number came from. |
| 0:45 – 1:30 | Input | `eval.show --tag BF-C-0003` (GA with every value boxed) | Our agent reads the same documents a person reads: finds the GA inside the vendor package, OCRs damaged regions, and points at the evidence for every single value. |
| 1:30 – 2:30 | Extraction | Viewer → **Data** tab, click `_tangent_length` | 439 fields in the contract out of two PDFs, 344 with a value, each with **value + unit + source + confidence**. `Length between tangents: 33000 mm` read from HDM p2, confidence 0.93. Rules alone fill 78 % of BF-C-0003 (64 % read straight from the PDF text, 8 % derived, 6 % standard defaults) in **6.5 s**; what rules can't read goes to the vision model; what is still unsure goes to the **Review** tab — a human only has to look at **62 fields (14 %)**. 180/180 answer-key checks pass (`eval.check`). |
| 2:30 – 3:45 | 3D model | Viewer 3D view (or BIMvision with `model.ifc`) | JSON becomes **IFC4** live: shell + 2:1 heads + 24 nozzles + skirt. The envelope matches the reference IFC TR gave us: TL-TL 33 000 + skirt 8 200 + heads on I.D. 4 150 → ≈44.2 m tall. Open the viewer next to it: the model *is* the data. |
| 3:45 – 5:00 | Change rev1 → rev2 | Delta tab + `report_rev1_rev2.pdf` + diffy `log` | Now rev2 lands. The delta is not a thumbnail diff: 86 field changes, each with old → new, evidence and confidence (A1 grows a perforated pipe, +118 t test weight, 24 values first stated in rev2, flagged *as such*). A **standalone delta IFC** holds only the changed parts, and **diffy** — our git for outputs — commits it with both revisions as parents, hashes included. The PDF report is what an engineer takes to the review meeting. |
| 5:00 – 6:00 | Impact and scale | `versioning log BF-C-0003` + the numbers below | The whole TR dataset — 16 TAGs, 25 revisions — reads, models and diffs in **4 min 15 s**, every artefact hashed in diffy. One pipeline, steps talk through one schema, no manual steps: that is what "hundreds of equipments" looks like. Limits we own: 18 % of the values it reads are flagged for human review by design (a draft is a draft); scans and Excel HDMS are the next frontier. |

Seconds per equipment (measured): **6.4 s per revision** rules-only, median of 25 real revisions
(1.3–65 s, p90 9.5 s; deterministic, offline, free), **~76 s end-to-end** with the vision model in
the loop (8 calls × 8.7 s, Haiku, cached afterwards → instant re-runs).
Share needing a human: on BF-C-0003 **62 of 439 fields (14 %)** land in the engineer's review queue
— 18 % of the values actually read, median 54 fields per equipment — a short list, by design,
instead of a blind guess.

## Rehearse (precompute, then the demo is clicks)

```bash
# 1. Precompute the night before (or with --reader auto to include the vision model)
uv run python -m ga2model.pipeline --all --data data/tr --out outputs/tr --reader rules   # 4 min 15 s
uv run python -m eval.bench                # per-stage timings -> outputs/bench/bench.md
uv run python -m eval.savings              # hours and euros per project -> outputs/bench/savings.md
uv run python -m eval.check                # 180/180 evidence table into outputs/check/check.md
uv run python -m eval.score                # accuracy, calibration, geometry into outputs/eval/report.md

# 2. Demo live: one tag, live, while the precomputed outputs carry the rest
uv run python -m ga2model.pipeline --tag BF-C-0003 --data data/tr --out outputs/demo --reader auto
uv run uvicorn viewer.app:app --port 8000   # then: http://localhost:8000/#tag=BF-C-0003&rev=rev2&tab=delta
```

Fallback if the wifi or the Databricks token dies on stage: `--reader rules` from step 1 is
deterministic, offline and free — the demo works identically, just say so ("we demo the
deterministic mode; the model adds coverage, not magic").

Never show a number live that you have not printed here first.

## The numbers, reproducible

| Number | Measured |
|---|---|
| Full TR dataset end to end | **4 min 15 s** (255 s), rules-only: 16 TAGs, 25 revision runs, 11 delta pairs (json + md + ifc + report md/pdf), 2.5 GB peak |
| BF-C-0003, one revision | **6.5 s** (rev1) / **9.5 s** (rev2), 0 IFC validation issues |
| Fields per equipment | 439 `Value`s on BF-C-0003 (344 with a value); 8 164 across the 25 runs (5 457 with a value) |
| Who reads what (rules-only) | First source of each value, BF-C-0003 rev1: 64 % pdf text, 8 % derived by rules, 6 % standard defaults, 22 % left open — the vision model's job in `auto` mode |
| Human queue | 62 of 439 fields (14 %; 18 % of the values read) on BF-C-0003 rev1; median **54 fields** per equipment and revision over the 25 runs |
| Hand-read answer key | `eval.check`: **180/180** checks pass on BF-C-0003 rev1+rev2 (32.8 s) |
| Rev1 → rev2 (BF-C-0003) | **86 changes**; delta IFC with **24** changed elements; **21-page** change report (md + pdf), in 5.3 s |
| Against the manual process | TR's **2–4 h per revision** (brief p.6) vs 6.4 s of machine + 54 fields to check ≈ 18 min → **85–92 % less**, **1.5k–9.2k h per project** (`eval.savings`, sources in BENCHMARKS.md) |
| Versioning | every run auto-commits to **diffy**: sha256 per artefact, deltas with two parents, `blame` back to the drawing text |
