# GA2MODEL upgrade roadmap: best methods for each pipeline stage

Status: research synthesis, 2026-11-25. It comes from a repo audit plus 7 research reports, one per stage.
Labels: **[E]** = published or documented evidence (linked). **[R]** = our own reasoning or inference, not yet measured. **UNVERIFIED** = taken from an abstract, a snippet or a vendor claim.

Score weights: geometry 35% · attributes + calibration 25% · delta 20% · architecture 10% · innovation 10%.
Freeze: Fri 27 Nov 08:00.

Every upgrade below has a **Why** line: the problem it solves in *our* pipeline or data, and the score it moves. If an item has no clear why, it doesn't get built.

---

## Glossary: what the specific terms and numbers mean

**Careful: "token" means two different things in this document.**
- **Text token (PDF token)**: one word or number read from the PDF together with its position (a box on the page). In code it is a `Token` object (`ingest/pages.py`). "A page gives 0 tokens" means we read **no text at all** from it, so the rule readers have nothing to work with.
- **Model token (LLM token)**: the unit a language or vision model reads and writes, roughly ¾ of a word or 3–4 characters. "2048 answer tokens" means the model may write about 1,500 words before it is cut off. "Image tokens" are the same idea for pictures: Qwen splits an image into 28×28-pixel patches, and each one is a token. More image tokens means more detail the model can see.

**Drawings and documents**

| Term | Meaning |
|---|---|
| GA | General Arrangement drawing: the main drawing of the vessel, with its views, dimensions and nozzle table |
| HDM | Mechanical data sheet: design pressure, temperature, weights, materials |
| VESOR | Nozzle orientation plan: the vessel seen from above, with each nozzle's angle |
| Vector PDF / text layer | A PDF exported from CAD stores lines as geometry and text as real characters, so it can be read exactly, with no OCR errors |
| SHX / stroke text | AutoCAD fonts that the PDF export draws as **little line segments** instead of characters. A human sees text; a program sees only lines. That is the case for BP-T-710 and the 62T02 VESOR |
| Raster | A picture (scan or image). It has no text layer at all |
| OCR | Optical character recognition: turning pixels of text into characters with positions |
| TL, BTL, TTL | Tangent line: where the cylindrical shell meets a head. BTL = bottom TL, TTL = top TL. TL-TL = shell length |
| BOS / B.O.B.P. | Bottom of skirt / bottom of base plate: where the vessel stands |
| Datum | The zero that an elevation is measured from (a TL, the base plate or the plant grade). "+500 TO T.L." means 500 mm above the tangent line. The same number means a different height for a different datum |
| Ordinate chain | A row of dimensions all measured from one origin (0, 450, 1200, 2600…) instead of each one from the previous |
| NTS | "Not to scale": a sketch whose drawn lengths don't match the numbers written on it |
| Skirt, legs, saddles, lugs | Supports: a cylinder under a vertical vessel; posts; cradles under a horizontal vessel; brackets welded to the shell |
| 2:1 ellipsoidal, hemispherical, F&D, Klöpper | Head shapes. Depth ratio = head depth ÷ diameter: 0.25 for 2:1, 0.5 for hemispherical, 0.169 for ASME F&D (torispherical), 0.194 for Klöpper (the DIN version) |
| DN / NPS, class 150 | Nozzle size (metric / inch) and flange pressure rating |
| pt | PDF point = 1/72 inch ≈ 0.35 mm on the printed sheet. Our thresholds (12 pt, 15 pt…) are distances on the paper, not on the real vessel |
| DPI, px/mm | Resolution when we render a PDF page to an image. At 3.8 px/mm, 2.5 mm text is ≈10 px tall, about the smallest a model can still read reliably |

**Our pipeline**

| Term | Meaning |
|---|---|
| Reader | One piece of code that extracts values in one way (label reader, table reader, dimension reader, VLM…) |
| Candidate | One reading of a field by one reader, with its source and a raw score |
| Base score (prior) | The confidence we give a reader before anything else, e.g. table 0.88, keyword 0.6. Today these are **hand-set guesses**, not measured |
| Fusion / reconcile | Merging all candidates for one field into one value and one confidence |
| Noisy-OR | The rule we use to combine documents: P(right) = 1 − ∏(1 − score of each document). Two documents at 0.8 give 0.96. It assumes the documents are **independent**, which fails when one is copied from the other |
| Default (0.2) | A value we assume because nothing was read (e.g. support height 2000 mm). 0.2 means "almost certainly needs a human" |
| Review threshold (0.8) | Below this confidence, a field goes to the human review queue |
| Tile | A piece of the page sent to the VLM. A 2×2 grid = 4 overlapping pieces, so small text is big enough to read |
| Grounding | Checking that a value the VLM says it read actually exists as **text tokens** on the page, and using their position as the source. Grounded = we found it (score 0.7); ungrounded = we didn't (0.35). On a page with no text tokens, *nothing* can be grounded, so every VLM answer gets 0.35 whether it is right or wrong. That is why §4.1 needs OCR |
| Hallucination | A model writing a value that isn't on the drawing |
| VLM | Vision-language model: reads an image and answers in text (Qwen-VL, GPT-4o…) |
| Zero-shot / fine-tuned | Used as downloaded / further trained on our own labelled examples |
| LoRA | A cheap way to fine-tune a big model by training only a small add-on |

**Scores and metrics**

| Term | Meaning |
|---|---|
| Precision / recall / F1 | Precision = how many of the things we reported are right; recall = how many of the real things we found; F1 = their combination (1.0 = perfect). "F1 0.96" ≈ 96% |
| CER | Character error rate: the share of characters OCR gets wrong. 8% ≈ 1 wrong character in 12, so a 4-digit number is wrong quite often |
| Calibration | Whether confidence matches reality: of all fields at 0.9, are about 90% right? |
| Brier score | Mean of (confidence − correct)², with correct = 1 or 0. 0 = perfect; lower is better. Needs no bins |
| ECE | Expected calibration error: group fields into confidence bins and measure the average gap between confidence and accuracy. 0 = perfect. It gets noisy when bins hold few fields |
| Platt / beta / isotonic calibration | Small functions fitted on (confidence, correct) data that map our raw confidence to a calibrated one. Platt and beta have 2–3 parameters (safe with little data); isotonic is free-form (needs a lot) |
| Leave-one-vessel-out | Fit on all vessels but one, test on that one, repeat. It stops fields of the same vessel from leaking between training and testing |
| Risk-coverage curve | For each threshold: what share of fields we accept automatically (coverage) and how many of those are wrong (risk). It is used to choose the review threshold |
| Chamfer / Hausdorff distance | Sample points on both 3D models. Chamfer = the average distance from each point to the nearest point on the other model; Hausdorff = the worst such distance. In mm; lower is better |
| Voxel IoU | Fill both models with 50 mm cubes; IoU = shared cubes ÷ all cubes. 1.0 = identical shapes |
| Hungarian assignment | An algorithm that finds the best one-to-one pairing between two lists (our nozzles vs reference nozzles) by minimising total distance |
| TEDS / TEDS-struct, OmniDocBench, OCRBench, DocVQA | Public benchmark scores for table structure, document parsing and OCR. They are on documents, **not** on vessel drawings, so they only hint at how a model will do on ours |
| Kasa / Taubin fit | Two formulas for fitting a circle to points. Kasa is fast but comes out too small on short arcs; Taubin is less biased |

**IFC and models**

| Term | Meaning |
|---|---|
| IFC, IFC2X3 / IFC4 | The open BIM file format, in two versions. TR's references are IFC2X3, ours is IFC4 |
| GlobalId (uuid5) | Each IFC element's unique id. We derive it from TAG + part name, so the same part keeps the same id across revisions, and diff tools can match them |
| IfcTank / IfcPipeFitting / IfcBuildingElementProxy / IfcDistributionPort | IFC classes for the vessel / the nozzle / a generic "something" / the connection point where a pipe attaches |
| Tekla / ST-DEVELOPER | The CAD tools that made TR's reference IFCs (mostly steel structure) |
| GNN | Graph neural network: learns on nodes and links, here PDF lines and texts and how they connect |

---

## Note on the `guillermo` branch (checked 2026-11-25, not yet in main)

The proposals below are ours and stay as written. Where the `guillermo` branch (10 commits ahead of main, last one `c540e02`) already has something similar or relevant, a comment marked 🔀 says what it does. Talk to Guillermo before working on an item that has one.

---

## 0. Fix these first: they cost points no matter which method we use

The audit and research found these defects. Fixing them is worth more than any model upgrade, because the more powerful methods below would still feed into these bugs.

| # | Problem | Where | Fix | Why we need it |
|---|---|---|---|---|
| F1 | **The nozzle location frame is wrong.** The bottom tangent line is placed at `support.height`, which defaults to 2000 mm. But nozzle elevations are relative to the drawing datum, usually the TL. So "+500 TO T.L." is checked against [2000, 2000+L] and gets classed `bottom_head`. | [reconcile.py:201-207](../ga2model/extract/reconcile.py#L201-L207) | Classify in the **BTL frame**: z_TL = v (datum BTL), v+L (TTL), v−support (base). `0 ≤ z_TL ≤ L` means shell. Convert to the schema datum only at IFC time. | A misclassified nozzle gets placed on the wrong part, or dropped when its shell elevation is unknown (model.py:296). That hits the nozzle-position geometry score (35%) and the attribute score (25%) on every vertical vessel. |
| F2 | **Every elevation has an unknown datum** (issue #22). | [nozzle_positions.py:8-9](../ga2model/extract/nozzle_positions.py#L8-L9) | Tag each elevation `datum ∈ {BTL, TTL, BOS, grade/plant-EL, unknown}` from its callout text ("TO T.L.", "EL.", "B.O.B.P.") or its chain-origin mark. | GAs mix TL-relative and plant elevations (e.g. +102.350 m) on the same sheet [R]. TR also asked us to handle negative elevations (BRIEFING). Without a datum, F1 and the IFC Z-coordinates cannot be correct. |
| F3 | **Support height is always the default 2000.** | reconcile.py:48,168 | Use, in order: EL(BTL) − EL(BOS); then the base↔BTL dimension (dims.py:140); then the HDM skirt height; the default comes last, flagged, and must never feed F1. | The skirt height shifts the whole vessel in Z, so every part's height error against the reference IFC comes from this one value. Today a vessel with a 3500 mm skirt is drawn 1500 mm too low. |
| F4 | **Of the 4 reference TAGs, only BF-C-0003 produces an IFC.** BF-C-0001/0008 and BW-C-0001 have no shell ID. | pipeline.py:69 | Find why the ID is missed (vocabulary or layout). Fall back to OD − 2t, or to the circle diameter × drawing scale (D3 + D11). | **These 4 vessels are what the 35% geometry score is computed on.** With no IFC we score zero on 3 of them, whatever else we improve. This is the single biggest score item. |
| F5 | **The geometry eval is circular, and the reference parser fails on Tekla IFCs.** No Name or ObjectType contains SHELL; the files are mostly steel (VIGA, COLUMNA, TRAMEX…). | eval/synthetic.py:341, eval/reference.py:4 | See §6.3: filter the steel, hand-annotate the 4 references, then compute Chamfer and IoU. | The synthetic 0% error is true by construction, so it proves nothing. Without a real measurement we can't tell whether any upgrade helps, and we can't show the jury a credible number. |
| F6 | **The delta silently drops fields present in only one revision.** Its tolerance (1 mm) is also tighter than the extraction tolerance (max(1 mm, 0.5%)), so noise shows up as false changes. | delta/compare.py | Report adds and removes for every field path. Set the delta tolerance ≥ the extraction tolerance. Use a confidence gate (§7). | The delta (20%) is scored on precision and recall. Dropped fields are missed changes (lost recall). Noise reported as change is false positives (lost precision). |
| F7 | **Pumps and compressors go through the vessel pipeline.** BU-V-110 is typed vertical but has saddles. | reconcile.py:158-163 | Let supports and geometry override the keyword type (§2). | A wrong type puts the wrong frame (Z vs X axis) on the whole model, so every part is mis-oriented. It is also an attribute error that is easy to see in the demo. |

> 🔀 **Guillermo's branch:** relevant to F4, F5 and F7.
> - **F4/F5:** his AGENTS.md says TR told them BF-C-0003 is the most complete reference and the only one that models the equipment itself (about 1,900 proxies, 44,215 × 8,829 mm, consistent with the GA). BF-C-0001/0008 and BW-C-0001 would be steel structure only. If that holds, F4 weighs less for the direct 35% score: we already produce BF-C-0003. It still matters for the demo and for indirect checks, such as platform rings around the shell OD. He also notes that matching BF-C-0003 needs geometry (the big cylinder along the axis), not names.
> - **F7:** `tag_type_candidates` reads the type from the TAG letter code (C → column, T → tank; V left out, base score 0.75). This covers part of F7; saddles → horizontal is not covered.

---

## 1. Ingestion: PDF text and vector layer

**Today:** PyMuPDF text and vector layer only. A raster or stroke-text page gives 0 text tokens: we read no words at all from it, so every rule reader returns nothing for that page.

**Probe of the real files [R, measured]:**
- `GAD_BP-T-710_rev1` has 391 characters of text and 23,767 vector drawings.
- `VESOR_62T02` has 0 characters and 7,015 drawings.
- Both draw their text as strokes (SHX). There is no raster image and no SHX comment layer: the AutoCAD "Include SHX text" option was off [E: [Autodesk](https://www.autodesk.com/blogs/autocad/autocad-2018-pdf-enhancements/)].

| Option | Evidence | Speed | Verdict |
|---|---|---|---|
| PyMuPDF text layer (current) | Exact strings and coordinates, 0% character error [R] | ms per page | **Keep as primary** |
| **PaddleOCR-VL-1.5 (0.9B)** on the rendered page | 94.5% on OmniDocBench v1.5; claims to beat Qwen3-VL-235B [E, self-reported: [2601.21957](https://arxiv.org/abs/2601.21957)] | Fast, local | **Adopt** as the fallback for pages with few tokens |
| PP-OCRv5 (classic det+rec) | Detects rotated and vertical text [E: [2507.05595](https://arxiv.org/abs/2507.05595)]; the orientation classifier only handles 0/180° [E: [docs](https://paddlepaddle.github.io/PaddleOCR/main/en/version3.x/module_usage/textline_orientation_classification.html)] | Very fast on CPU | Alternative if VL is too heavy; read vertical text with a 90° rotated second pass |
| eDOCr / eDOCr2 (drawing-specific) | eDOCr: F1 ~0.94, character error ~8%, raster only [E: [Frontiers 2023](https://www.frontiersin.org/articles/10.3389/fmtec.2023.1154132)]; eDOCr2 adds Qwen2-VL checking [E: [Machines 2025](https://mdpi.com/2075-1702/13/3/254), numbers UNVERIFIED] | Medium | Worth comparing: MIT licence, built for mechanical drawings |
| Werk24 / cloud APIs | "95%+", self-reported, cloud only | — | **Rejected**: TR documents can't be uploaded |

### Upgrade 1.1: OCR fallback for pages with few tokens
OCR tokens join the same `Token` stream with `source="ocr"` and lower confidence. Every existing reader then works unchanged on stroke-text pages.

**Why:**
- Today BP-T-710 and the 62T02 VESOR yield almost nothing to the rule readers, so those TAGs depend entirely on the VLM.
- OCR gives real text with **positions**, so values keep a source bbox (the golden rule: "a value without source and confidence is a bug").
- It also gives VLM grounding the tokens it lacks (§4).
- Vendor and older-revision GAs in the real world are often scans, so this is also what makes the tool generalise beyond TR's clean vector set.

### Upgrade 1.2: Taubin circle fit
Move from Kasa to **Taubin**. Refit joined arcs as one point set instead of averaging their radii.

**Why:**
- The shell diameter and nozzle sizes are partly read from these circles (and the F4 fallback depends on them).
- Kasa is biased toward smaller circles on short arcs [E: [Al-Sharadqah & Chernov 2009](https://doi.org/10.1214/09-EJS419)].
- Cut circles of nozzles hidden behind other lines are exactly short arcs.
- It costs a few lines. Check it on a reference shell diameter before switching.

### Upgrade 1.3: rotation from `rawdict` `dir`
Read the rotation from `rawdict` line `dir` instead of the box test [E: [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/recipes-text.html), [#3581](https://github.com/pymupdf/PyMuPDF/issues/3581)].

**Why:** the vertical flag decides which numbers are ordinate-chain elevations (D12). The current box test can mislabel horizontal words that sit inside a large vertical line box, and 180° text is never flagged.

### Upgrade 1.4: partial Bezier arcs and ellipses
Detect partial Bezier arcs and ellipses, not only full circles.

**Why:** nozzles drawn at an angle appear as ellipses, and partial arcs are missed today. Each missed shape is a missed nozzle or a missed shell outline.

---

## 2. Tables, labels and key-value pairs

**Today:** grouping by geometry, exact-prefix ES/EN vocabulary, and a ruling/header-based nozzle table reader.

| Option | Evidence | Verdict |
|---|---|---|
| Geometric rules (current) | Same idea as Camelot/pdfplumber "stream"/"lattice" | Keep as the fast path |
| **rapidfuzz** fuzzy second pass on labels and table headers | Catches typos, abbreviations and plurals [E: [RapidFuzz](https://github.com/rapidfuzz/RapidFuzz)] | **Adopt.** About 1 h of work. Record it as its own `method` with a lower prior |
| **Docling / TableFormer** for HDM PDF tables | TEDS-struct 96.8 on FinTabNet [E: [2203.01017](https://arxiv.org/abs/2203.01017), [Docling](https://arxiv.org/abs/2408.09869)]; trained on documents, not drawings | **Adopt for HDM PDFs** (they are datasheets, i.e. documents). Not for GA sheets |
| **Qwen3-VL** on table crops | Best extraction F1 of 0.911 on an AEC-drawing benchmark; general-document models suffer "domain interference" [E: [2607.18997](https://arxiv.org/abs/2607.18997), abstract only] | Use as the gap-filler for tables the rules reject, grounded back to tokens |
| Camelot / Tabula | F1 0.28–0.30 on academic PDFs [E: [2303.09957](https://arxiv.org/abs/2303.09957)] | Skip: no gain over our rules |
| LayoutLMv3 / Donut fine-tuning | Strong, but needs labelled data | Later, with synthetic labels (§8) |

### Upgrade 2.1: rapidfuzz fuzzy matching
**Why:**
- The vocabulary is hand-written from the drawings we have seen. A new vendor writes "PROYECTION", "Diam. int." or "TANGENT TO TANGENT" and the exact-prefix match finds nothing, so the field silently falls to a default.
- That is the overfitting TR warned us about ("don't overfit to the tank").
- Fuzzy matching lifts coverage on unseen drawings for about 1 h of work. Because it is a separate method, the calibrator (§5) learns how much to trust it.

### Upgrade 2.2: Docling/TableFormer for the HDM PDFs
**Why:**
- **Every HDM in the TR set is a PDF**, not Excel (AGENTS.md). Today they go through the GA token path, which was built for drawings, not datasheet tables.
- HDM values are the preferred source for every `design.*` field (pressure, temperature, weights). A reader that recovers the table structure fixes a whole family of attribute fields at once.
- TableFormer is near state of the art on document tables, which is exactly what an HDM is.

### Upgrade 2.3: Qwen3-VL on rejected tables
**Why:** when the nozzle-table header anchor fails (wrapped or merged headers, 90° rotated tables), we lose **every** nozzle on that sheet, and with them a requirement (≥3 nozzles in the IFC). Qwen3-VL had the best extraction F1 on AEC drawings, and grounding keeps it honest.

### Upgrade 2.4: geometry decides the equipment type
Count keyword hits per type, weight the title block above the rest of the page, and let geometry decide ties: L/D ratio, saddles mean horizontal.

**Why:** fixes F7. Today the first keyword on the page wins, so "VERTICAL" in a note can mislabel a horizontal vessel and rotate the whole model.

> 🔀 **Guillermo's branch:** the TAG letter code is now one more type candidate (see F7). It combines well with this: the TAG code, title-block hits and geometry are three independent signals for the fusion step.

### Upgrade 2.5: resolve ambiguous "1,500" by plausibility
Resolve the comma by whether the value is plausible for that field, and lower the confidence when it stays ambiguous.

**Why:** Spanish and English documents use opposite separators. A 1000× error on a weight or a pressure is the kind of silent wrong value an engineer stops trusting the tool over.

### Upgrade 2.6: log rejected tables
**Why:** the reviewer can then see a table that was found but not parsed. A silent miss becomes a visible warning ("if something is missing the model warns", BRIEFING).

---

## 3. Dimensions, elevations and VESOR angles

**Today:** regex for the main dimensions, dimension-line association with a median scale, ordinate chains, and radial stubs for VESOR.

**State of the art [E]:**
- **Fine-tuned detectors:** YOLOv11-obb + Donut reaches F1 0.963 on numerical annotations [[2510.21862](https://arxiv.org/abs/2510.21862)], and Donut reaches F1 97.3% on GD&T [[2505.01530](https://arxiv.org/abs/2505.01530)]. Both are trained on labelled mechanical-part rasters.
- **Graph neural networks on vector data:** a GCN groups primitives into "dimension sets" [[2212.00290](https://arxiv.org/abs/2212.00290)], and VectorGraphNET runs a GAT on PDF vectors [[2410.01336](https://arxiv.org/abs/2410.01336)]. No public model links dimension lines to their text on vector PDFs: that is an **open gap**.
- **General VLMs are brittle on dense drawings:** GPT-4o scores 48.9% on DrawingVQA [[CVPR 2026](https://openaccess.thecvf.com/content/CVPR2026F/supplemental/Jung_DrawingVQA_A_Real-World_CVPRF_2026_supplemental.pdf)], the best model reaches 52.65% on LED-BENCH [[2610.19571](https://arxiv.org/abs/2610.19571)], and MechVQA calls them "brittle" [[ICML 2026](https://proceedings.mlr.press/v306/kou26c.html)].

So for dimensions, **better rules plus consistency checks beat simply swapping in a bigger model**.

> 🔀 **Guillermo's branch:** performance work on the dimension reader: it now only looks up dimension lines near each number (sorted offsets + bisect, instead of every segment on the page), and segment lengths are cached. This doesn't change the method, but it makes the per-view clustering in 3.2 cheaper to add.

### Upgrade 3.1: datum model (F1–F3)
**Why:** this is the biggest win in the stage. See §0.

### Upgrade 3.2: scale per view
Cluster dimension lines by view (bounding-box clusters) and fit the scale per cluster instead of once per page.

**Why:**
- A GA sheet holds several views (elevation, detail views at 1:10, NTS sketches), but today one median scale is fitted for the whole page.
- Every dimension in a detail view then fails the scale check and loses 0.25 confidence, even when it is right.
- Correct values get pushed into review, and bad scale fits stop catching real misreads.

### Upgrade 3.3: cross-view consistency as a hard check [R]
Examples:
- TL-TL must equal the sum of the ordinate chain.
- The GA ID must match the HDM ID.
- The radial order of VESOR stubs must match the GA nozzle list.
- The circle diameter × scale must match the ID or OD.

**Why:**
- With no labels on real data, agreement between independent views is the **only way to detect errors on TR drawings without ground truth**.
- Each passed or failed check is also a strong, cheap feature for the calibrator (§5), which moves the calibration part of the 25%.
- It is also a convincing demo: "the model checked its own reading three ways".

### Upgrade 3.4: horizontal dimensions on horizontal vessels
Keep plain horizontal numbers on horizontal vessels (today they are dropped unless they lie between TL marks).

**Why:** 80V01 and 81V01 are horizontal vessels on saddles. On those, the shell length is a horizontal dimension, so today we throw away their main dimensions.

### Upgrade 3.5: VESOR north offset and orientation confidence
Report a `north_offset` when the N arrow and the 0° label disagree. Lower confidence when only one cardinal label exists.

**Why:** conventions differ between companies (0° = N/E/W, CW/CCW) [E: [PV Elite](https://docs.hexagonppm.com/r/en-US/PV-Elite-Quick-Start/Version-25/448053)]. A wrong 0° rotates **every nozzle** around the vessel. That is a large geometry error from one bit of information, so it should never be accepted at high confidence silently.

### Upgrade 3.6: vector-graph GNN (long term) [R]
A **GNN on the vector graph of the PDF**, with link prediction between dimension text and dimension lines, trained on drawings from our synthetic generator, which gives labels for free (§8).

**Why:**
- The hand thresholds (12 pt, 15 pt, 6 pt × 90 pt…) are the most fragile part of the system: a different CAD template or plot scale breaks them.
- A learned model generalises across drawing styles, which is what TR asked for.
- It works on the native vector data, with no OCR loss.
- Nobody has published it for vessel GAs, so it is real innovation (10%).

---

## 4. Vision-language model (gap-filler)

**Today:** Qwen2.5-VL-7B with 2×2 tiles at 1600 px, matching answers against tokens anywhere on the page, and confidence 0.7 / 0.35.

**The main flaw [R]:** on stroke-text pages (BP-T-710, 62T02) there are no text tokens to match. Grounding looks for the VLM's answer among the words we read from the PDF, and on these pages that list is empty. So every VLM answer gets the "ungrounded" 0.35, right or wrong. Confidence carries no information exactly where the VLM is needed. Matching against any token on the page can also "ground" a wrong value to an unrelated number.

| Model | Evidence | Verdict |
|---|---|---|
| Qwen2.5-VL-7B (current) | DocVQA 95.7, OCRBench 864 (self-reported) [E: [2502.13923](https://arxiv.org/abs/2502.13923)]; 45.5 on OCRBench v2, with text-localization failures [E: [OCRBench v2](https://99franklin.github.io/ocrbench_v2/)] | Fallback |
| **Qwen3-VL-8B-Instruct** | Apache-2.0; stronger OCR on tilted text and 2D grounding (card claims) [E: [HF](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct), [2511.21631](https://arxiv.org/abs/2511.21631)]; official GGUF and llama.cpp support since 2025-10 | **Swap.** Same API, one environment variable. Keep only if it scores better on BP-T-710 / 62T02 |
| InternVL3/3.5-8B | 53.0 on OCRBench v2 (vs 45.5) [E] | Benchmark it next to Qwen3-VL |
| Closed APIs (GPT/Gemini/Claude) | Still about 53% on LED-BENCH [E] | Rejected: confidentiality |

> 🔀 **Guillermo's branch:** the vision reader can call models served in **Databricks** (Bearer token `GA2MODEL_VLM_KEY`, retries on dropped connections, schema put in the prompt for servers that reject JSON-schema mode, including newer Claude models). If serving stays inside the team's Databricks workspace, closed models may be acceptable for confidentiality (confirm with the team). They are worth benchmarking against Qwen3-VL on BP-T-710 / 62T02.

### Upgrade 4.1: OCR tokens for grounding
Feed §1 OCR tokens to the grounding step.

**Why:** this turns VLM confidence on stroke-text pages from a constant (0.35) back into a real signal: grounded means the text is really there. Without it, calibration on those TAGs is impossible.

### Upgrade 4.2: a box per value
Ask for a **`bbox_2d` per value**, and accept a match only if the token lies inside that box and inside the tile. Qwen3-VL uses 0–1000 relative coordinates, Qwen2.5-VL absolute pixels [E: [Qwen3-VL cookbook, secondary](https://deepwiki.com/QwenLM/Qwen3-VL/5.2-spatial-understanding-and-2d-grounding)].

**Why:**
- Today a wrong "1500" can be "grounded" to any 1500 anywhere on the sheet: false confidence, the worst outcome for calibration.
- The box also gives the reviewer an evidence crop for model-sourced values, as every value needs a source.

> 🔀 **Guillermo's branch:** grounding now has to fall **inside the tile the model saw**, and a number must have one of its field's markers nearby (I.D, TL, SKIRT, ESPESOR…). Elevation-like numbers are rejected for non-nozzle fields. That already removes most "match anywhere on the sheet" errors. A box per value would tighten it further, from tile-sized to value-sized.

### Upgrade 4.3: confidence from agreement
Overlapping tiles and a re-read of rotated crops must agree [E: [2509.09722](https://arxiv.org/abs/2509.09722)].

**Why:**
- Verbalized VLM confidence is overconfident [E: [Groot 2024](https://arxiv.org/abs/2405.02917)], so we need an external signal.
- Agreement between independent reads is the cheapest one available. Agreement can still be high when the model is wrong [E: [2608.05675](https://arxiv.org/abs/2608.05675)], so it goes through the calibrator (§5), not straight into the confidence.

> 🔀 **Guillermo's branch:** `KEY_FIELDS`: the model now always re-reads type, ID, TL-TL, thickness, support and heads, even when the rules found them. A confident rule mistake then shows up as a conflict for review. This is the same "independent second reading" idea, applied between model and rules. Agreement between tiles would add model-vs-model agreement on top.

### Upgrade 4.4: resolution and tiling
Derive the tile grid from the sheet size so text is ≥15 px tall (a 3×3 grid on A1). Raise the DPI cap to 300. Start llama.cpp with `--image-min-tokens 1024 --image-max-tokens 4096` and batch ≥4096 [E: [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md)].

**Why:**
- With 2×2 tiles on an A1 sheet, 2.5 mm text is about 10 px, at the edge of legibility, which is where models hallucinate digits.
- llama.cpp silently downscales images above its image-token cap, and Qwen grounding needs ≥1024 image tokens, so without the flags the resolution we render is thrown away. An image token is one 28×28-pixel patch: a 1600×1130 px tile is about 57 × 40 ≈ 2,300 patches. Under a lower cap the server shrinks the tile, and small text turns into a blur.

### Upgrade 4.5: longer answers or a separate nozzle request
Set `max_tokens` to 4096, or ask for nozzles in a separate request.

**Why:** 40 nozzles × 8 keys overflows 2048 answer tokens. Each nozzle row in JSON (`{"mark": "N1", "size": "6\"", "rating": "150", …}`) costs roughly 50–70 model tokens, so 40 rows plus the other fields go past 2048. The JSON is then cut off, fails to parse, and the **whole answer is dropped** (and not cached). We lose exactly the big vessels where the VLM is most useful.

> 🔀 **Guillermo's branch:** `MAX_ANSWER_TOKENS` is already 4096 (reasoning models spend part of it before answering). A separate nozzle request is still worth it for very large schedules.

### Upgrade 4.6: Qwen3-VL-8B
**Why:**
- It is the newer generation of the same family with the same API and licence, and claims better OCR on tilted text and better grounding: exactly our weak spots (rotated dimension text, bbox output).
- One environment variable to try. Keep it only if it measures better on BP-T-710 / 62T02.

---

## 5. Fusion and calibration (part of the 25% attribute score)

**Today:** hand-set priors per method, noisy-OR across documents, a rival penalty, ×0.7 when a check fails and +20% when it passes. Nothing is calibrated.

**State of the art [E]:**
- **Learning source accuracies without labels:** Dawid-Skene [[1979](https://ideas.repec.org/a/bla/jorssc/v28y1979i1p20-28.html)] and Snorkel's label model, which also models correlations [[1711.10160](https://arxiv.org/abs/1711.10160)].
- **Sources that copy each other** make naive voting overconfident [[Dong 2009](https://lunadong.com/publication/dependence_vldb.pdf)]. Here, a GA value may be retyped from the HDM.
- **Calibration with small data:** use beta calibration or Platt scaling [[Kull 2017](https://proceedings.mlr.press/v54/kull17a.html)]; isotonic regression overfits with little data [[Niculescu-Mizil 2005](https://mlanthology.org/icml/2005/niculescumizil2005icml-predicting)].
- **ECE is unstable** with few samples and fixed bins [[Nixon 2019](https://arxiv.org/abs/1904.01685), [Roelofs 2022](https://home.cs.colorado.edu/~mozer/Research/Selected%20Publications/reprints/Roelofsetal2022.pdf)].
- **Review cutoff:** use risk-coverage curves for selective prediction, or Learn-then-Test for a guaranteed cutoff [[2110.01052](https://arxiv.org/abs/2110.01052)].

**Why this stage matters:**
- The jury scores **calibration explicitly** (Brier/ECE in our own eval mirrors that).
- Our confidences are hand-set guesses: the config comment itself says "calibrate on set A truth", and that was never done.
- A model whose 0.9 is right 90% of the time is what lets an engineer skip reviewing those fields. That is the product's value (the agent drafts, the engineer validates).

> 🔀 **Guillermo's branch:** `model_ungrounded` was raised from 0.35 to **0.55**, measured as right 100% of the time on 241 fields. But 239 of those fields are synthetic and only 2 real. That is exactly the synthetic-optimism risk this section warns about: worth refitting once real rows exist (5.1).

### Upgrade 5.1: dump one row per field
Fields: `raw_conf, method, n_docs, has_rival, check_pass/fail, correct`, for the synthetic vessels plus the 4 IFC-backed references (§6.3 truth).

**Why:** a calibrator can't be fitted without (confidence, correct) pairs. The 4 references are our only real truth, so they must be used.

> 🔀 **Guillermo's branch:** hand-read answers for 6 rev1 GAs (main dimensions, heads, support) are kept **outside git** in `data/tr_truth/`. They are not from TR, so verify before trusting. They are real-data rows for this calibration and for §6.3 step 2.

### Upgrade 5.2: beta calibration with leave-one-vessel-out validation
Fit a beta calibration map, per method where there are enough rows, pooled otherwise.

**Why:**
- With few rows, 2–3 parameters is the most we can fit without overfitting (isotonic would memorise).
- Fields of the same vessel are correlated, so a normal split would leak and make the numbers look better than they are.

### Upgrade 5.3: report Brier and both ECEs, with counts
Report Brier, ECE with 5 equal-width bins (what the jury uses) and ECE with equal-mass bins, before and after, with the count in each bin.

**Why:** with about 10 vessels some bins hold a handful of rows, so ECE alone can swing a lot by chance [E: Roelofs]. Brier needs no bins. Showing before/after is also the evidence for the jury that calibration did something.

### Upgrade 5.4: choose the review threshold from a risk-coverage curve
For example, the cutoff where accepted fields have ≤5% error (our target).

**Why:** 0.8 was picked by hand. The curve shows the real trade-off: how many fields the engineer must review versus how many wrong values slip through. That is a strong slide for the human-checkpoint part of the demo.

### Upgrade 5.5: drop the +20% pass boost
Feed checks to the calibrator as features instead.

**Why:** a check like "standard DN" also passes for most wrong values (a misread DN is usually still a standard size) [R]. So the boost inflates confidence on exactly the values that are wrong, which pushes ECE the wrong way.

### Upgrade 5.6 (later): learned priors
A Snorkel/Dawid-Skene-style label model learns the method priors instead of hand-setting them.

**Why:** with more TAGs, learned per-method accuracies (and correlations between readers on the same page) replace guesses. This also answers "how does it scale?" for the architecture score.

---

## 6. Geometry and IFC (35%)

### 6.1 Template: keep, and refine
Plant tools build vessels from primitives too (cylinder, dishes, boxes, separate NOZZLE elements) [E: [AVEVA E3D](https://help.aveva.com/AVEVA_Everything3D/2.1/EUG/EUG4.04.06.html)]. Learned CAD synthesis (CAD-Recode, cadrille, CAD2Program) is state of the art on mechanical-part datasets only [E: [2412.14042](https://arxiv.org/pdf/2412.14042.pdf), [2505.22914](https://arxiv.org/html/2505.22914v2), [2412.11892](https://arxiv.org/html/2412.11892v2)]. It is not applicable here.

**Why we keep it:** with the extracted dimensions right, a primitive model *is* the right answer: the reference is built the same way. The geometry score is limited by extraction (§0–3), not by the template.

### 6.2 Correctness fixes

#### Upgrade 6.2.1: head depth (Klöpper vs ASME F&D)
- The 0.194 ratio is the **DIN 28011 Klöpper** value (R=D, r=0.1D), not ASME F&D.
- ASME F&D (R=D, r=0.06D) gives **0.169**. We derived it from h = R − √((R−r)² − (D/2−r)²) [R].
- Add `asme_fd: 0.169`, rename the current entry `klopper`, and pick by vocabulary ("F&D", "Klöpper", "torisférico").

**Why:** on a 3 m vessel that is a 75 mm height error per head (150 mm overall) on every torispherical vessel. It is directly measured by the height metric, and it is a one-line fix.

#### Upgrade 6.2.2: nozzle ports
Keep IfcPipeFitting, but nest an **IfcDistributionPort** at the flange face [E: [IFC4.3](https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcDistributionPort.htm)].

**Why:** ports are how downstream piping tools connect pipes to the vessel. It makes the IFC genuinely usable by TR, not just viewable: a strong architecture and innovation point for little code.

#### Upgrade 6.2.3: lugs as boxes on the shell
Model lugs as boxes on the shell instead of a skirt.

**Why:** a lug-supported vessel drawn with a skirt has a large wrong volume under it. That hurts IoU and the height metric, and an engineer notices it at first glance.

**Already right:** uuid5 GlobalIds are compliant: they must stay stable for the object's lifetime [E: [IFC4.3](https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/concepts/Object_Attributes/content.html)]. They also make the delta diffable by standard tools. Swept solids with no boolean operations always open without errors, which is a stated requirement.

### 6.3 Non-circular geometry eval (about 1 day, essential for F5)

> 🔀 **Guillermo's branch:** BF-C-0003 is said to be the most complete reference and the one that models the equipment (see the note under §0). Start the eval there, matching the shell by geometry. `data/tr_truth/` can seed step 2.

**Why:** this is our only measurement of the 35% criterion. Every other upgrade in this document needs it to prove that it helped. And it tells us *where* the geometry error comes from: height (F3), diameter (F4) or nozzles (F1).

1. **Filter:** tessellate the references with `ifcopenshell.geom` in world coordinates. Drop IfcMechanicalFastener, and drop beams, columns, members and plates with steel names (VIGA, COLUMNA, RUNG, RAIL, TRAMEX, GUSSET, PLACA). For BF-C-0003 (ST-DEVELOPER), use property values such as ProjectName=VIROLA. Circular profiles (D385, D270…) are likely the shell or nozzles. UNVERIFIED.
   - **Why:** BF-C-0008 alone has about 1,400 steel elements. Without filtering, any comparison measures the platforms, not the vessel.
2. **Truth:** annotate OD, TL-TL, height and nozzle positions by hand for the 4 references in the viewer, and store them in `truth/`.
   - **Why:** this also gives the real (confidence, correct) rows that calibration needs (§5.1).
3. **Metrics:**
   - relative error on height, OD and TL-TL;
   - nozzles matched by **Hungarian assignment** within a distance tolerance;
   - after centroid and main-axis alignment, **median Chamfer and Hausdorff** on 8,192 points plus **voxel IoU** at 50 mm (trimesh). These are standard metrics in CAD reconstruction [E: [cadrille](https://arxiv.org/pdf/2505.22914), [CADFit](https://arxiv.org/pdf/2605.01171)].
   - Note: `get_volume` returns NaN on non-watertight meshes, so use voxels [E].
   - **Why these metrics:** they are the ones the literature uses, so the numbers are comparable and defensible. Hungarian matching avoids depending on nozzle names, which differ between Tekla and our output.

---

## 7. Revision delta (20%)

Industry tools match parts by GUID (IfcDiff, Solibri, Archicad) and draw overlay clouds on 2D drawings (AutoCAD DWG Compare, Bluebeam) [E: links in research/06]. Matching by GUID alone is criticised; content-based matching is the research direction [E: [Shi et al., Cardiff](https://orca.cardiff.ac.uk/106396/1/AUTCON-D-16-00279R1%20-%20Copy.pdf); [Esser, TUM 2022](https://mediatum.ub.tum.de/doc/1662949/1662949.pdf)].

### Upgrade 7.1: add/remove on every path, delta tolerance ≥ extraction tolerance (F6)
**Why:** see F6. These are recall and precision errors on a 20% criterion.

### Upgrade 7.2: confidence-gated deltas
Report "changed" if both sides are ≥ the threshold, else "possible change" with both pieces of evidence.

**Why:**
- Most false deltas will come from extraction noise on low-confidence values, not from real revisions.
- Gating removes them from the "changed" list (precision) without hiding them (they stay visible as "possible").
- That matches how an engineer actually reviews a revision.

### Upgrade 7.3: Hungarian matching for left-over nozzles
Keep marks as identity, but run **Hungarian assignment** (`scipy.optimize.linear_sum_assignment`) on the unmatched nozzles, using size, elevation, angle and projection with a cost cap.

**Why:**
- A renumbered or misread mark (N3 → N4, N1 vs NI) today counts as one removal plus one addition: two errors instead of one correct "renamed/moved".
- Hungarian on left-overs fixes that without touching the good matches.
- Check first whether the TR revisions actually rename marks; if not, skip it.

### Upgrade 7.4: tolerant cascade note, also for horizontal vessels
Use a ±tolerance match instead of exact equality, and extend it to the X axis for horizontal vessels.

**Why:**
- The cascade note explains that "all nozzles moved +150 because the skirt grew 150". It turns N separate deltas into one root cause: the most useful delta output for an engineer.
- Exact float equality breaks with 1 mm of noise, and horizontal vessels get no explanation at all today.

### Upgrade 7.5: cite the revision block
Parse the revision block's text and cite the matching row in the delta notes as corroboration.

**Why:** the drawing's own revision table is the author's statement of what changed. Citing it gives evidence for our deltas and catches changes we missed. The text is already extracted.

### Upgrade 7.6: run IfcDiff on our two IFCs
**Why:** an independent, standard tool confirming our delta is a cheap, credible check for the jury. Our stable GUIDs make it work as-is. UNVERIFIED on our files.

---

## 8. The biggest strategic upgrade: use the synthetic generator as a training-data factory [R]

The strongest published methods all need labelled drawings: YOLO+Donut (F1 ~0.96), fine-tuned Florence-2 (+52% relative F1 over zero-shot), and the GNN dimension-set models. We have no labels on real data, but `eval/synthetic.py` already writes GA PDFs **with exact truth**.

To make that work:
- Randomise its style: fonts (including SHX-like stroke text), scales, layouts, table styles, head types, supports, and rotation and noise for raster versions.
- Generate thousands of labelled sheets.
- Fine-tune:
  - a small detector (YOLOv11-obb) for dimension, table, nozzle-bubble and view regions;
  - a Qwen3-VL LoRA for reading crops;
  - the vector-graph GNN from §3.6.
- Check against the 4 real references (§6.3) for the synthetic→real gap.

**Why:**
- Lack of labels is **the** reason we are stuck with hand thresholds and zero-shot VLMs, both of which the research shows top out well below fine-tuned models (zero-shot VLMs score about 50% on drawing benchmarks; fine-tuned detectors about 96%).
- The generator removes that barrier at no annotation cost.
- It is also what scales to new equipment types (pumps, compressors), which TR flagged.
- This is post-freeze work, but it is the path from "rules + zero-shot VLM" to state of the art.

---

## Priority

| Tier | When | Items | Why this tier |
|---|---|---|---|
| **T0** | before the freeze (Fri 08:00) | F1, F2, F3, F4, F6 · §6.3 eval on the 4 references · rapidfuzz · Klöpper/F&D head fix · delta confidence gate | Bugs that cap the score, plus the measurement that proves every other change. All are cheap. |
| **T1** | if time allows | §1 OCR fallback (PaddleOCR) → §4 grounding fix · Qwen3-VL swap · §5 beta calibration + risk-coverage threshold · scale per view · cross-view checks | They unlock the stroke-text TAGs and turn confidence into a measured number: the 25% criterion and the demo story. |
| **T2** | after the hackathon | Docling for HDM tables · Hungarian nozzle matching · IfcDistributionPort · learned priors (label model) · §8 synthetic training + vector GNN | Bigger builds that raise accuracy and generality but need days of work and an eval to tune against. |

> 🔀 **Guillermo's branch:** his vision-model and grounding work (§4) is not in main yet. Bring it in before building the §4 upgrades on top, so nobody edits `local_vlm.py` twice.

## Limits of this research
- No cited benchmark contains vessel GA drawings. Every accuracy figure comes from neighbouring domains: mechanical parts, AEC drawings and documents.
- Many 2026 papers were read from their abstracts only. Self-reported vendor and model-card numbers are marked as such.
- Items marked [R] are hypotheses until measured on `data/tr` through the §6.3 eval.
- Full per-stage reports (with every reference): scratchpad `research/01..07_*.md`. Copy them to `docs/research/` if you want to keep them.
