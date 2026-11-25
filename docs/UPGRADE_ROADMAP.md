# GA2MODEL upgrade roadmap: best methods for each pipeline stage

Status: research synthesis, 2026-11-25. It comes from a repo audit plus 7 research reports, one per stage.
Labels: **[E]** = published or documented evidence (linked). **[R]** = our own reasoning or inference, not yet measured. **UNVERIFIED** = taken from an abstract, a snippet or a vendor claim.

Score weights: geometry 35% · attributes + calibration 25% · delta 20% · architecture 10% · innovation 10%.
Freeze: Fri 27 Nov 08:00.

---

## 0. Fix these first: they cost points no matter which method we use

The audit and research found these defects. Fixing them is worth more than any model upgrade.

| # | Problem | Where | Impact | Fix |
|---|---|---|---|---|
| F1 | **The nozzle location frame is wrong.** The bottom tangent line is placed at `support.height`, which defaults to 2000 mm. But nozzle elevations are relative to the drawing datum, usually the TL. So "+500 TO T.L." is checked against [2000, 2000+L] and gets classed `bottom_head`. | [reconcile.py:201-207](../ga2model/extract/reconcile.py#L201-L207) | Geometry and attributes: nozzles are wrongly placed or dropped | Classify in the **BTL frame**: z_TL = v (datum BTL), v+L (TTL), v−support (base). `0 ≤ z_TL ≤ L` means shell. Convert to schema datum only at IFC time. |
| F2 | **Every elevation has an unknown datum** (issue #22). | [nozzle_positions.py:8-9](../ga2model/extract/nozzle_positions.py#L8-L9) | Geometry | Tag each elevation `datum ∈ {BTL, TTL, BOS, grade/plant-EL, unknown}` from its callout text ("TO T.L.", "EL.", "B.O.B.P.") or its chain-origin mark. |
| F3 | **Support height is always the default 2000.** | reconcile.py:48,168 | Geometry | Use, in order: EL(BTL) − EL(BOS); then the base↔BTL dimension (dims.py:140); then the HDM skirt height; the default comes last, flagged, and must never feed F1. |
| F4 | **Of the 4 reference TAGs, only BF-C-0003 produces an IFC.** BF-C-0001/0008 and BW-C-0001 have no shell ID. | pipeline.py:69 | Geometry (35%) is scored on these | Find why the ID is missed (vocabulary or layout). Fall back to OD − 2t, or to the circle diameter × drawing scale (D3 + D11). |
| F5 | **The geometry eval is circular, and the reference parser fails on Tekla IFCs.** No Name or ObjectType contains SHELL; the files are mostly steel (VIGA, COLUMNA, TRAMEX…). | eval/synthetic.py:341, eval/reference.py:4 | We cannot measure geometry at all | See §6.3: filter the steel, hand-annotate the 4 references, then compute Chamfer and IoU. |
| F6 | **The delta silently drops fields present in only one revision.** Its tolerance (1 mm) is also tighter than the extraction tolerance (max(1 mm, 0.5%)), so noise shows up as false changes. | delta/compare.py | Delta (20%) precision and recall | Report adds and removes for every field path. Set the delta tolerance ≥ the extraction tolerance. Use a confidence gate (§7). |
| F7 | **Pumps and compressors go through the vessel pipeline.** BU-V-110 is typed vertical but has saddles. | reconcile.py:158-163 | Attributes | Let supports and geometry override the keyword type (§2). |

---

## 1. Ingestion: PDF text and vector layer

**Today:** PyMuPDF text and vector layer only. A raster or stroke-text page gives 0 tokens.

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

**Upgrade:** OCR tokens join the same `Token` stream with `source="ocr"` and lower confidence. Every existing reader then works unchanged on stroke-text pages, and VLM grounding finally has tokens to match (see §4). [R]

**Smaller upgrades:**
- **Circle fit:** move from Kasa to **Taubin**. Refit joined arcs as one point set instead of averaging their radii. Kasa is biased small on short arcs [E: [Al-Sharadqah & Chernov 2009](https://doi.org/10.1214/09-EJS419)].
- **Rotation:** read the rotation from `rawdict` line `dir` instead of the box test [E: [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/recipes-text.html), [#3581](https://github.com/pymupdf/PyMuPDF/issues/3581)].
- **Partial curves:** detect Bezier arcs and ellipses, not only full circles.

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

**Smaller upgrades [R]:**
- **Equipment type:** count keyword hits per type, weight the title block above the rest of the page, and let geometry decide ties: L/D ratio, saddles mean horizontal (fixes F7).
- **Ambiguous "1,500":** resolve the comma by whether the value is plausible for that field, and lower the confidence.
- **Table reader:** log the tables it rejected, so reviewers can see them.

---

## 3. Dimensions, elevations and VESOR angles

**Today:** regex for the main dimensions, dimension-line association with a median scale, ordinate chains, and radial stubs for VESOR.

**State of the art [E]:**
- **Fine-tuned detectors:** YOLOv11-obb + Donut reaches F1 0.963 on numerical annotations [[2510.21862](https://arxiv.org/abs/2510.21862)], and Donut reaches F1 97.3% on GD&T [[2505.01530](https://arxiv.org/abs/2505.01530)]. Both are trained on labelled mechanical-part rasters.
- **Graph neural networks on vector data:** a GCN groups primitives into "dimension sets" [[2212.00290](https://arxiv.org/abs/2212.00290)], and VectorGraphNET runs a GAT on PDF vectors [[2410.01336](https://arxiv.org/abs/2410.01336)]. No public model links dimension lines to their text on vector PDFs: that is an **open gap**.
- **General VLMs are brittle on dense drawings:** GPT-4o scores 48.9% on DrawingVQA [[CVPR 2026](https://openaccess.thecvf.com/content/CVPR2026F/supplemental/Jung_DrawingVQA_A_Real-World_CVPRF_2026_supplemental.pdf)], the best model reaches 52.65% on LED-BENCH [[2610.19571](https://arxiv.org/abs/2610.19571)], and MechVQA calls them "brittle" [[ICML 2026](https://proceedings.mlr.press/v306/kou26c.html)].

**Upgrades, in order:**
1. **Datum model (F1–F3).** This is the biggest win.
2. **Scale per view.** Cluster dimension lines by view (bounding-box clusters) and fit the scale per cluster instead of once per page. Detail views and NTS views then stop corrupting the scale. [R]
3. **Cross-view consistency as a hard check [R].** Examples:
   - TL-TL must equal the sum of the ordinate chain.
   - The GA ID must match the HDM ID.
   - The radial order of VESOR stubs must match the GA nozzle list.
   - The circle diameter × scale must match the ID or OD.

   Each check feeds the calibrator (§5).
4. **Horizontal vessels:** keep plain horizontal numbers on horizontal vessels (today they are dropped unless they lie between TL marks).
5. **VESOR:** report a `north_offset` when the N arrow and the 0° label disagree. Lower confidence when only one cardinal label exists: conventions differ (0° = N/E/W, CW/CCW) [E: [PV Elite](https://docs.hexagonppm.com/r/en-US/PV-Elite-Quick-Start/Version-25/448053)].
6. **Strongest long-term option [R]:** a **GNN on the vector graph of the PDF**, with link prediction between dimension text and dimension lines. Train it on drawings from our own synthetic generator, which gives labels for free (§8). This is the state-of-the-art direction (vector-native, no OCR loss), and nobody has published it for vessel GAs.

---

## 4. Vision-language model (gap-filler)

**Today:** Qwen2.5-VL-7B with 2×2 tiles at 1600 px, matching answers against tokens anywhere on the page, and confidence 0.7 / 0.35.

**The main flaw [R]:** on stroke-text pages (BP-T-710, 62T02) there are no tokens to match, so every VLM answer gets 0.35, right or wrong. Confidence carries no information exactly where the VLM is needed. Matching against any token on the page can also "ground" a wrong value to an unrelated number.

| Model | Evidence | Verdict |
|---|---|---|
| Qwen2.5-VL-7B (current) | DocVQA 95.7, OCRBench 864 (self-reported) [E: [2502.13923](https://arxiv.org/abs/2502.13923)]; 45.5 on OCRBench v2, with text-localization failures [E: [OCRBench v2](https://99franklin.github.io/ocrbench_v2/)] | Fallback |
| **Qwen3-VL-8B-Instruct** | Apache-2.0; stronger OCR on tilted text and 2D grounding (card claims) [E: [HF](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct), [2511.21631](https://arxiv.org/abs/2511.21631)]; official GGUF and llama.cpp support since 2025-10 | **Swap.** Same API, one environment variable. Keep only if it scores better on BP-T-710 / 62T02 |
| InternVL3/3.5-8B | 53.0 on OCRBench v2 (vs 45.5) [E] | Benchmark it next to Qwen3-VL |
| Closed APIs (GPT/Gemini/Claude) | Still about 53% on LED-BENCH [E] | Rejected: confidentiality |

**Upgrades:**
1. Feed §1 OCR tokens to the grounding step.
2. Ask for a **`bbox_2d` per value**, and accept a match only if the token lies inside that box and inside the tile. Qwen3-VL uses 0–1000 relative coordinates, Qwen2.5-VL absolute pixels [E: [Qwen3-VL cookbook, secondary](https://deepwiki.com/QwenLM/Qwen3-VL/5.2-spatial-understanding-and-2d-grounding)].
3. **Confidence from agreement:** overlapping tiles and a re-read of rotated crops must agree [E: [2509.09722](https://arxiv.org/abs/2509.09722)]. Agreement can still be high when the model is wrong [E: [2608.05675](https://arxiv.org/abs/2608.05675)], so calibrate it (§5).
4. **Resolution:** derive the tile grid from the sheet size so text is ≥15 px tall (a 3×3 grid on A1). Raise the DPI cap to 300. Start llama.cpp with `--image-min-tokens 1024 --image-max-tokens 4096` and batch ≥4096 [E: [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md)].
5. **Truncation:** set `max_tokens` to 4096, or ask for nozzles in a separate request (40 nozzles × 8 keys overflows 2048).

---

## 5. Fusion and calibration (part of the 25% attribute score)

**Today:** hand-set priors per method, noisy-OR across documents, a rival penalty, ×0.7 when a check fails and +20% when it passes. Nothing is calibrated.

**State of the art [E]:**
- **Learning source accuracies without labels:** Dawid-Skene [[1979](https://ideas.repec.org/a/bla/jorssc/v28y1979i1p20-28.html)] and Snorkel's label model, which also models correlations [[1711.10160](https://arxiv.org/abs/1711.10160)].
- **Sources that copy each other** make naive voting overconfident [[Dong 2009](https://lunadong.com/publication/dependence_vldb.pdf)]. Here, a GA value may be retyped from the HDM.
- **Calibration with small data:** use beta calibration or Platt scaling [[Kull 2017](https://proceedings.mlr.press/v54/kull17a.html)]; isotonic regression overfits with little data [[Niculescu-Mizil 2005](https://mlanthology.org/icml/2005/niculescumizil2005icml-predicting)].
- **ECE is unstable** with few samples and fixed bins [[Nixon 2019](https://arxiv.org/abs/1904.01685), [Roelofs 2022](https://home.cs.colorado.edu/~mozer/Research/Selected%20Publications/reprints/Roelofsetal2022.pdf)].
- **Review cutoff:** use risk-coverage curves for selective prediction, or Learn-then-Test for a guaranteed cutoff [[2110.01052](https://arxiv.org/abs/2110.01052)].

**Upgrade (about half a day):**
1. Dump one row per field (`raw_conf, method, n_docs, has_rival, check_pass/fail, correct`) for the synthetic vessels plus the 4 IFC-backed references (§6.3 truth).
2. Fit a **beta calibration** map, per method where there are enough rows, pooled otherwise. Validate with **leave-one-vessel-out** cross-validation.
3. Report Brier, ECE with 5 equal-width bins (what the jury uses) and ECE with equal-mass bins, before and after, with the count in each bin.
4. Choose `REVIEW_THRESHOLD` from the risk-coverage curve, for example the cutoff where accepted fields have ≤5% error (our target).
5. **Drop the +20% pass boost.** A check like "standard DN" also passes for most wrong values [R]. Feed checks to the calibrator as features instead.
6. **Later:** a Snorkel/Dawid-Skene-style label model so the method priors are learned, not hand-set.

---

## 6. Geometry and IFC (35%)

### 6.1 Template: keep, and refine
Plant tools build vessels from primitives too (cylinder, dishes, boxes, separate NOZZLE elements) [E: [AVEVA E3D](https://help.aveva.com/AVEVA_Everything3D/2.1/EUG/EUG4.04.06.html)]. Learned CAD synthesis (CAD-Recode, cadrille, CAD2Program) is state of the art on mechanical-part datasets only [E: [2412.14042](https://arxiv.org/pdf/2412.14042.pdf), [2505.22914](https://arxiv.org/html/2505.22914v2), [2412.11892](https://arxiv.org/html/2412.11892v2)]. It is not applicable here.

### 6.2 Correctness fixes
- **Head depth:**
  - The 0.194 ratio is the **DIN 28011 Klöpper** value (R=D, r=0.1D), not ASME F&D.
  - ASME F&D (R=D, r=0.06D) gives **0.169**. We derived it from h = R − √((R−r)² − (D/2−r)²) [R].
  - Add `asme_fd: 0.169`, rename the current entry `klopper`, and pick by vocabulary ("F&D", "Klöpper", "torisférico").
- **Nozzles:** keep IfcPipeFitting, but nest an **IfcDistributionPort** at the flange face [E: [IFC4.3](https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcDistributionPort.htm)]. It is semantically correct and costs little.
- **GlobalIds and solids:** uuid5 GlobalIds are compliant: they must stay stable for the object's lifetime [E: [IFC4.3](https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/concepts/Object_Attributes/content.html)]. Swept solids with no boolean operations are the robust choice.
- **Lugs:** model them as boxes on the shell instead of a skirt.

### 6.3 Non-circular geometry eval (about 1 day, essential for F5)
1. **Filter:** tessellate the references with `ifcopenshell.geom` in world coordinates. Drop IfcMechanicalFastener, and drop beams, columns, members and plates with steel names (VIGA, COLUMNA, RUNG, RAIL, TRAMEX, GUSSET, PLACA). For BF-C-0003 (ST-DEVELOPER), use property values such as ProjectName=VIROLA. Circular profiles (D385, D270…) are likely the shell or nozzles. UNVERIFIED.
2. **Truth:** annotate OD, TL-TL, height and nozzle positions by hand for the 4 references in the viewer, and store them in `truth/`.
3. **Metrics:**
   - relative error on height, OD and TL-TL;
   - nozzles matched by **Hungarian assignment** within a distance tolerance;
   - after centroid and main-axis alignment, **median Chamfer and Hausdorff** on 8,192 points plus **voxel IoU** at 50 mm (trimesh). These are standard metrics in CAD reconstruction [E: [cadrille](https://arxiv.org/pdf/2505.22914), [CADFit](https://arxiv.org/pdf/2605.01171)].
   - Note: `get_volume` returns NaN on non-watertight meshes, so use voxels [E].

---

## 7. Revision delta (20%)

Industry tools match parts by GUID (IfcDiff, Solibri, Archicad) and draw overlay clouds on 2D drawings (AutoCAD DWG Compare, Bluebeam) [E: links in research/06]. Matching by GUID alone is criticised; content-based matching is the research direction [E: [Shi et al., Cardiff](https://orca.cardiff.ac.uk/106396/1/AUTCON-D-16-00279R1%20-%20Copy.pdf); [Esser, TUM 2022](https://mediatum.ub.tum.de/doc/1662949/1662949.pdf)].

**Upgrades:**
1. **(F6)** Report adds and removes for every path. Set the delta tolerance ≥ the extraction tolerance.
2. **Confidence-gated deltas:** report "changed" if both sides are ≥ the threshold, else "possible change" with both pieces of evidence. This gives a direct gain in precision. [R]
3. **Nozzle matching:** keep marks as identity, but run **Hungarian assignment** (`scipy.optimize.linear_sum_assignment`) on the left-over unmatched nozzles, using size, elevation, angle and projection with a cost cap. That catches renames and moves instead of counting a removal plus an addition. Check first whether the TR revisions actually rename marks.
4. **Cascade note:** use a ±tolerance match instead of exact equality, and extend it to the X axis for horizontal vessels.
5. **Revision block:** parse its text and cite the row in the delta notes as corroboration.
6. **Validation:** run IfcDiff on our two IFCs as a third-party check. Our stable GUIDs make this work as-is. UNVERIFIED on our files.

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

This is post-freeze work, but it is the path from "rules + zero-shot VLM" to state of the art.

---

## Priority

| Tier | When | Items |
|---|---|---|
| **T0** | before the freeze (Fri 08:00) | F1, F2, F3, F4, F6 · §6.3 eval on the 4 references · rapidfuzz · Klöpper/F&D head fix · delta confidence gate |
| **T1** | if time allows | §1 OCR fallback (PaddleOCR) → §4 grounding fix · Qwen3-VL swap · §5 beta calibration + risk-coverage threshold · scale per view · cross-view checks |
| **T2** | after the hackathon | Docling for HDM tables · Hungarian nozzle matching · IfcDistributionPort · learned priors (label model) · §8 synthetic training + vector GNN |

## Limits of this research
- No cited benchmark contains vessel GA drawings. Every accuracy figure comes from neighbouring domains: mechanical parts, AEC drawings and documents.
- Many 2026 papers were read from their abstracts only. Self-reported vendor and model-card numbers are marked as such.
- Items marked [R] are hypotheses until measured on `data/tr` through the §6.3 eval.
- Full per-stage reports (with every reference): scratchpad `research/01..07_*.md`. Copy them to `docs/research/` if you want to keep them.
