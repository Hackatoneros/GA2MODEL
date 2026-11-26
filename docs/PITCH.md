# Pitch and demo script

One story, one equipment, start to finish: **drawing → data → model → change → decision**.
The demo follows **BF-C-0003** (the TAG with the reference IFC) and one value —
**`shell.tangent_length` = 33 000 mm** — from the HDM text to the 3D shell. Every number below
was measured on main, rules-only, on this machine (see "the numbers, reproducible").

## The 6 minutes

| Time | Beat | On screen | Say / do |
|---|---|---|---|
| 0:00 – 0:45 | Problem | GA + HDM PDFs side by side | Today an engineer transcribes these by hand: every revision, every nozzle, by eye, into a model. Days per drawing, and no trace of *where* each number came from. |
| 0:45 – 1:30 | Input | `eval.show --tag BF-C-0003` (GA with every value boxed) | Our agent reads the same documents a person reads: finds the GA inside the vendor package, OCRs damaged regions, and points at the evidence for every single value. |
| 1:30 – 2:30 | Extraction | Viewer → **Data** tab, click `_tangent_length` | 260 fields out of two PDFs, each with **value + unit + source + confidence**. `Length between tangents: 33000 mm` read from HDM p2, confidence 0.93. Rules alone read 72 % of the values in under 9 seconds per revision; what rules can't read goes to the vision model; what is still unsure goes to the **Review** tab — a human only has to look at ~28 % of BF-C-0003. 180/180 answer-key checks pass (`eval.check`). |
| 2:30 – 3:45 | 3D model | Viewer 3D view (or BIMvision with `model.ifc`) | JSON becomes **IFC4** live: shell + 2:1 heads + 24 nozzles + skirt. The envelope matches the reference IFC TR gave us: TL-TL 33 000 + skirt 8 200 + heads on I.D. 4 150 → ≈44.2 m tall. Open the viewer next to it: the model *is* the data. |
| 3:45 – 5:00 | Change rev1 → rev2 | Delta tab + `report_rev1_rev2.pdf` + diffy `log` | Now rev2 lands. The delta is not a thumbnail diff: 72 field changes, each with old → new, evidence and confidence (A1 grows a perforated pipe, +118 t test weight, 22 values first stated in rev2, flagged *as such*). A **standalone delta IFC** holds only the changed parts, and **diffy** — our git for outputs — commits it with both revisions as parents, hashes included. The PDF report is what an engineer takes to the review meeting. |
| 5:00 – 6:00 | Impact and scale | `versioning log BF-C-0003` + the numbers below | The whole TR dataset — 16 TAGs, 25 revisions — reads, models and diffs in **under 4 minutes**, every artefact hashed in diffy. One pipeline, steps talk through one schema, no manual steps: that is what "hundreds of equipments" looks like. Limits we own: 28 % of the fields are flagged for human review by design (a draft is a draft); scans and Excel HDMS are the next frontier. |

Seconds per equipment (measured): **7–9 s per revision** rules-only (deterministic, offline, free),
**~73 s end-to-end** with the vision model in the loop (Haiku, cached afterwards → instant re-runs).
Share needing the model or a human: rules cover ~72 % of the readings; on BF-C-0003 **74 of 260
fields (28 %)** land in the engineer's review queue — a short list, by design, instead of a blind guess.

## Rehearse (precompute, then the demo is clicks)

```bash
# 1. Precompute the night before (or with --reader auto to include the vision model)
uv run python -m ga2model.pipeline --all --data data/tr --out outputs/tr --reader rules   # < 4 min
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
| Full TR dataset end to end | **3 min 55 s**, rules-only: 16 TAGs, 25 revision runs, 11 delta pairs (json + md + ifc + report md/pdf) |
| BF-C-0003, one revision | 7.4 s (rev1) / 8.9 s (rev2), 0 IFC validation issues |
| Fields per equipment | 260 on BF-C-0003; 3 681 fields across the 30 runs kept in `outputs/` |
| Who reads what (rules-only) | 55 % pdf text, 11 % vector geometry, 4 % Excel, 10 % derived by rules, 20 % left open — the vision model's job in `auto` mode |
| Human queue | 74 of 260 fields (28 %) flagged for review on BF-C-0003 rev1 |
| Hand-read answer key | `eval.check`: **180/180** checks pass on BF-C-0003 rev1+rev2 |
| Rev1 → rev2 (BF-C-0003) | 72 changes; delta IFC with 23 changed elements; 18-page change report (md + pdf) |
| Versioning | every run auto-commits to **diffy**: sha256 per artefact, deltas with two parents, `blame` back to the drawing text |
