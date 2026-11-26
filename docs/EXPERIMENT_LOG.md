# Experiment log: critic and reviewer agents on top of the rules

What we tried on 26–27 Nov to make agents served on Databricks read GA drawings, what each run
gave, and what we changed because of it. The outcome is today's pipeline:
**rules → critic + reviewer agents → JSON + IFC** (`ga2model/critic/`, `--critic auto|on|off`).

Times are CET. Scores use the repo's scorer (`eval/score.py`). "Brier" is the confidence error
(lower is better). "Review queue" counts the values below 0.8 confidence, which go to the engineer.

## Where things stand

| | Rules only | Rules + critic + reviewer |
|---|---|---|
| BF-C-0003 vs answer key, rev1 / rev2 | 158/158 · 180/180 | 158/158 · 180/180 |
| BF-C-0003 Brier, rev1 / rev2 | 0.017 · 0.027 | ~0.006 · ~0.011 |
| BF-C-0003 vs reference IFC | height 0.0 %, diameter 0.29 %, 24/24 nozzles, 0 mm elevation error | same |
| WX-V-9001 (synthetic German vessel, exact truth) | 2/72 | 72/72 |
| PL-K-4402 (synthetic Polish compressor, exact truth) | 1/62 | 62/62 |
| Time per revision | ~6 s | ~1.5–5 min (seconds when re-run from the cache) |

**Caveats:**
- Only BF-C-0003 has a hand-read answer key. The two synthetic drawings were written by the same
  person who wrote the agents' instructions.
- Agents vary from run to run. On tags without a key, quality was judged by checking fixes against
  the drawings by hand.

## How the loop works

```
rules-only model (the baseline: kept unless a fix is accepted)
  │  2 critics in parallel, focus "main" (vessel data) and "nozzles"
  │    tools: view_page, zoom (crop + PDF text lines with ids), read_text, search_text, propose
  │    propose = set / clear / confirm + evidence (line ids or a region) + reason + confidence
  │  1 reviewer per critic: checks every proposal in the documents, accept / reject + reason
  │  rejected → back to the critic with the reason, at most 3 rounds
  ▼
finalize: refresh_derived (head depths…), re-anchor tangent-line elevations on the support
height, close the conflicts the agents settled, keep never-accepted fixes as findings
  ▼
publish: memory + engineer review, geometry notes, IFC; critic.json + trace.jsonl per revision
```

Both agents run on Opus 5.5 (`ga2model/config.py`). Every request is cached on disk by its
content, so a re-run replays the same decisions at no cost.

## Log

### 26 Nov 16:57 · Agents only, BF-V-0016
**Question:** can agents do the whole extraction with no rules at all?
**Setup:** a separate sandbox, outside the repo:
- reader agents in parallel (Opus 5.5): general data and nozzles per GA, plus one for the HDM;
- a reconciler per revision (Opus);
- a verifier (Sonnet 5.5, a different model on purpose);
- a delta agent (Opus).
**Result:**
- **Values:** rev1 has 158 values, 8 below 0.8; rev2 has 174, 5 below 0.8. All valid in the repo schema.
- **Against the rules, rev2:** 169 values match and 3 differ, and the agents are right on all 3:
  - design pressure 7.85 barg (the rules read "FV@150ºC" as 147.1 barg);
  - V1 offset 370 mm (= 610 − 240 on detail B1:V1);
  - V1's blind flange is gone in rev2.
- **Cost:** 9 min, 91 calls, 3.2 M input tokens (85 % from the prompt cache), 120 k output.
**Problems:**
- The verifier confirmed almost everything.
- The rev1 plan view's typos made L3's orientation flip between runs.

### 26 Nov 17:41 · Agents only, BF-C-0003 (the tag with an answer key)

| BF-C-0003 | Agents only | Rules |
|---|---|---|
| rev2 fields | 180/180 | 180/180 |
| rev2 Brier | 0.011 | 0.028 |
| rev1 fields | 157/158 | 158/158 |
| rev1 Brier | 0.008 | 0.017 |

**Rev1 miss:** the empty weight, 148,000 kg against the key's 245,800, at 0.35 confidence, so
it went to review.

**Fixes needed on the way:**
- **Head depth:** derive it when it isn't printed; otherwise the model is 2.5 % too short.
- **Skirt openings:** leave them out of the nozzle list; rev1 had 11 spurious nozzles.
- **Text values:** copy them as printed; the agents had corrected "MINIMUN".
- **Long answers:** submit in batches of 40–60. One ~400-field answer took over 10 min and died
  twice when the session restarted.

### 26 Nov 18:02 · Critic + reviewer on the rules' output
**Question:** instead of replacing the rules, can agents correct them quickly?
**Setup:** a critic (Opus) works through the review queue, the conflicts, missing fields and
implausible values. A reviewer (Sonnet) accepts or rejects each fix, for at most 3 rounds. The
rules' output stays the baseline.
**Result:** about 3–4 min per tag, both revisions in parallel.

| Review queue | rev1 | rev2 |
|---|---|---|
| BF-V-0016 | 42 → 10 | 40 → 7 |
| BF-C-0003 | 64 → 25 | 58 → 6 |
| BF-C-0008 | 42 → 6 | 70 → 7 |

- **BF-C-0003:** still 100 %. Brier went from 0.017 to 0.005 (rev1) and from 0.027 to 0.011 (rev2).
- **Real fixes:**
  - BF-V-0016: V1 offset 305 → 370 mm; rev1's flat top cover 8 → 71 mm; hydrotest weights added.
  - BF-C-0008 rev2: every nozzle elevation was still in the tangent-line frame; now +4,700 mm, matching rev1.
**Lesson:** at first both agents copied tangent-line elevations unchanged, and the reviewer
accepted them. Fixed by telling both agents where the tangent lines sit in the model, with the
base at Z = 0 (the "frame note").

### 26 Nov 18:27 · Every fix checked by hand
All 109 value-changing fixes were checked against the drawings:
- **92 correct.**
- **15 changed nothing.** Now refused, or turned into a confirm.
- **2 wrong:**
  - BF-C-0008 rev1 empty weight 10,000: that is the FABRICATED row; the erection row is 24,000.
  - BF-V-0016 rev1 D1 projection 410: the cited line was "Operating weight".

**Rules added:**
- The empty weight is the erection weight.
- Thicknesses are base metal, without the clad layer.
- The reviewer must reject evidence that points to the wrong place.
- A set must rest on text or a dimension that **names that object**; a plan view never gives
  elevations.

The last rule came from a re-run where the reviewer accepted a swap of BF-V-0016 rev1's L1 and
L2 elevations. The critic had argued it from the order of the bubbles in the plan view.

### 26 Nov 18:34 · Reviewer on Opus instead of Sonnet
**Result:** 5 values changed against the hand-checked state, all correct.
- **Evidence:** Opus sent back 4 right values whose evidence pointed off the page or at
  unrelated text; the critic re-cited them in round 2.
- **Unsettled values:** it refused to pick one thickness for BF-C-0008's two-course shell,
  which the drawing doesn't settle.
- **Time:** 82–244 s per tag, the same as with Sonnet (137–270 s).
- **BF-C-0003:** Brier 0.0055 (rev1) and 0.0105 (rev2), against 0.017 and 0.027 for the rules.

**Decision:** the reviewer runs on Opus.

### 26 Nov 18:41 · Decisions in the trace
The viewer's "Why this value?" now shows each fix's round, action, evidence, and both agents'
reasons and confidences.
- An accepted fix replaces the reading used.
- A rejected one shows as a reading not used, with the reviewer's reason.

**Bug found:** fixed values had no unit. A fix now keeps its field's unit.

### 26 Nov 18:50 · Synthetic stress test 1: WX-V-9001 (German vessel)
A drawing made to dodge every rule:
- single-letter nozzle marks and a transposed nozzle list;
- German labels, "4.250" thousands and "1,5" decimals;
- elevations measured down from the top tangent line;
- compass bearings, and a plan view with no text and north to the right;
- PN flanges;
- distractor pressures.

**Result:** rules 2/72, critic + reviewer **72/72**, in one round, ~2 min, 75 fixes.
**Caveats:**
- The first score was 70/72. One miss was a bug in how evidence was stored (fixed in code); the
  other was the truth file, widened to accept "P265GH (1.0425)".
- The 3D heads came out flat, because nothing re-derived head depths after the agents changed
  the head kinds. Fixed at 19:11 by running `refresh_derived` after the fixes, and by
  regenerating the geometry notes and closing the conflicts the agents settled.

### 26 Nov 19:21 · Synthetic stress test 2: PL-K-4402 (Polish compressor package)
A drawing with:
- Polish only, and Roman-numeral connection marks;
- coordinates in centimetres with comma decimals, measured from the coupling centre;
- the Y axis flipped, and a plan view that is a picture only;
- a "3 900 kg" distractor equal to a datum distance.

**Result:** rules 1/62, critic + reviewer **62/62** on the first and only run (145 s). Every
connection lands on its true point in the 3D. No change was made after the run.

**Before the run**, the instructions were given the app's package frame (general, not specific
to this drawing).

**Found in the app:** every compressor gets a gearbox in the 3D →
[#128](https://github.com/Hackatoneros/IndesiaHack/issues/128).

### 26 Nov 19:49 · Zero-shot on new examples (EXAMPLE-1 fractionator, EXAMPLE-2 blowdown drum)
- **EXAMPLE-2** (7 pages, partly scanned) came out well. The agents set every main dimension,
  design data and weights, and removed a nozzle struck through in the latest revision.
- **EXAMPLE-1** (8 m diameter, 54.5 m tall) was good on the data, with gaps:
  - 13 schedule rows never became nozzles;
  - the support height kept a stray 27 mm;
  - the shell narrowing through a cone was not modelled.
- **Circular reasoning:** the reviewer kept the 27 mm because "the frame note puts the tangent
  line at 27", a note computed from that same value.

**Fixes (20:28):**
- The frame note is labelled "not evidence".
- Every schedule row becomes a nozzle (EXAMPLE-1 went from 9 to 83).
- The critic can write shell courses with their own diameters (EXAMPLE-1 is now stepped: 4950 →
  cone → 8000).
- HOLD values are accepted at lower confidence.
- Tangent-line elevations are kept and move when the support height changes.
- The critic is split in two (main / nozzles), because one critic ran out of turns on 7 pages.

**Regressions caught by the answer keys:** the new rules first added BF-C-0003's skirt openings
as nozzles and translated the Polish service names. Both rules were fixed before keeping them.

### 26 Nov 21:56 · Moved into the team pipeline
`ga2model/critic/` plus `pipeline.py --critic auto|on|off`, with `rules` as the default reader.
- **Fallback:** if the agents fail (no token, network), the rules' model is published and the run
  says so.
- **Merged:** [PR #145](https://github.com/Hackatoneros/IndesiaHack/pull/145), board issue
  [#144](https://github.com/Hackatoneros/IndesiaHack/issues/144).

### 26 Nov 22:38 · Every IFC with the new pipeline
- **Coverage:** 18 tags, 30 revisions, ~50 min with 6 tags at a time.
- **Proposals:** ~2,450 of ~2,580 accepted.
- **IFC:** 0 issues after one fix.
- **BF-C-0003:** 100 % fields; geometry vs reference: height 0.0 %, diameter 0.29 %, 24/24
  nozzles, 0 mm elevation error.

**Bug:** on EXAMPLE-1 the critic set the skirt height to −4000 from a "2700 (HOLD)". The IFC
writer then wrote an empty, invalid shape.
- The critic now refuses non-positive main dimensions
  ([PR #150](https://github.com/Hackatoneros/IndesiaHack/pull/150)).
- The writer side is [#147](https://github.com/Hackatoneros/IndesiaHack/issues/147).

### 27 Nov 00:16 · "It works worse since the merge": investigation
On the keyed tags, the merged pipeline scores the same as the sandbox app (72/72, 62/62, BF-C-0003
100 %, same Brier). The gap was perceived, not a regression in the agents:
1. **More tags:** the sandbox app showed only the 7 tags the instructions were tuned on; the team
   app shows 18. The weakest new ones are the horizontal vessels, BP-T-710 rev1 and BOMBA-GA1.
2. **Rules regression:** a rules change broke BF-V-0016 rev1 L2, which fell to the half-shell
   default.
3. **Variance:** the agents vary from run to run.
4. **No geometry notes:** the merged critic ran before publish, so it never saw what the 3D could
   not place.

### 27 Nov 00:44 · Fixes for the above
[PR #152](https://github.com/Hackatoneros/IndesiaHack/pull/152):
- **Geometry notes:** the critic sees them before it starts.
- **Empty evidence regions:** a region with no text, around a value printed on that page, is sent
  back at once with the lines to cite.
- **Retries:** after a rejection, the critic re-cites, or reads the drawing's value, instead of
  dropping the fix.
- **Centreline rule:** a dimension to a dash-dot centreline places every nozzle drawn on that
  line (BU-V-110's A/B pairs).
- **Side-view reader:** written elevations claim their flanges before unlabelled nozzles are
  guessed, so BF-V-0016 rev1 L2 reads EL.+285 again.

**Rejected proposals:**

| Tag | Before | After |
|---|---|---|
| 80V01 rev1 / rev2 | 22 / 20 | 5 / 1 |
| BU-V-110 | 8 | 2 |
| 81V01 rev2 | 6 | 1 |
| EXAMPLE-2 | 7 | 11 (run-to-run variance) |

All keyed tags stay at 100 %.

## Lessons
- **State the frame:** tell the agents where the model's frame is (base at Z = 0, where the
  tangent lines sit). Without it, both agents copy drawing elevations unchanged.
- **Mark derived context:** anything computed from the model's own values must be labelled "not
  evidence", or the reviewer argues in a circle.
- **Reviewer strength matters more than the critic's.** Sonnet let wrong fixes through when the
  number was printed somewhere. Opus checks that the evidence is where the value is read, at no
  extra time.
- **Evidence must name the object.** Patterns, symmetry and bubble order in a plan view produced
  every wrong accepted fix we found.
- **Define ambiguous terms once** (empty weight, clad thickness). Agents otherwise pick a
  different meaning per drawing.
- **Re-run the app's own steps after the agents** (re-derive, re-anchor, geometry notes), or the
  3D looks wrong while the JSON is right.
- **Guard what the 3D cannot draw** (non-positive dimensions) in code, not in the prompt.
- **Keep batches small:** long single answers die on restarts. Small batches plus the disk cache
  make any run resumable.
- **Only answer keys catch regressions.** Two of the regressions above showed only on keyed tags.
  More keys (TR or synthetic) are the cheapest way to make agent changes safe.

## Open
- **BF-V-0016 rev1 L2:** the rev1 GA says EL.+285; the HDM (one for both revisions) says +300,
  and the critic picks the HDM's 1300. The revision's own drawing should probably win.
- **Weak tags:** BP-T-710 rev1 (13/31 elevations), BOMBA-GA1 (no connection positions), and the
  T3 heater on 80V01/81V01 (no position).
- **Issues:** #128 (compressor gearbox) and #147 (IFC writer on invalid dimensions).
- **EXAMPLE-1:** its three shell material zones don't fit in the one material field, so the
  shell material stays an open conflict.

## Reproduce
```bash
databricks auth login -p hack
uv run python -m ga2model.pipeline --tag BF-C-0003 --out outputs/try           # rules + agents
uv run python -m ga2model.pipeline --tag BF-C-0003 --out outputs/try --critic off  # rules only
uv run python -m eval.check                                                     # rules vs keys
```
Each revision folder has `critic.json`, with every proposal, verdict and reason. The viewer's
"Why this value?" shows the same decisions. The sandbox (agents-only pipeline, synthetic drawing
generators and their exact truth files) is not in the repo; ask coolgolf1.
