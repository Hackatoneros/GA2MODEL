# CHALLENGE.md: GA2MODEL (Técnicas Reunidas · IndesIAHack 2026)

Summary of the official brief ([indesiahack-2026-reto-tecnicas-reunidas.pdf](../indesiahack-2026-reto-tecnicas-reunidas.pdf)),
so agents do not need to read the PDF. If something here and the PDF disagree, the PDF wins.

## The problem
In an EPC project the equipment geometry (vessels, exchangers, pumps, compressors, columns,
reactors) coordinates every discipline: mechanical, static, civil, piping, electrical, I&C. Today
it travels as a **document, not as data**: a vendor issues a GA drawing in PDF, each discipline
reads the dimensions, a drafter remodels it by hand in SP3D / Tekla, and every revision (Rev B, C,
D...) repeats the work. Models get out of sync and errors show up late (clash reviews, on site).

Scale: 300–500 equipments per project · 3–5 GA revisions each · 2–4 h manual modelling per
revision → **1,800–10,000 h** of transcription work per project.

## The ask: an agent that reads like an expert drafter and produces like an engineering system
1. **Read:** orthogonal views, dimensions and units, tables and notes.
2. **Reason:** reconcile views, resolve orientation, handle uncertainty.
3. **Build:** parametric geometry: shell + heads, nozzles, support.
4. **Publish:** IFC + properties, JSON + confidence, revision delta.

Useful result = **geometry + data + traceability + human validation**.
**Golden rule:** the agent generates a **DRAFT**; an engineer validates before production.

## Reference flow
```
01 Ingest (PDF/Excel) → 02 Extract (OCR + vision) → 03 Normalise (JSON + units)
→ 04 Geometry (rules / templates) → 05 Validate (checks + HITL) → 06 Export (IFC + 3D viewer)
```
Low-confidence fields: show the evidence and ask for review. Approved model: promote / notify.

## Inputs
| Id | Document | Status | Contents |
|---|---|---|---|
| IN-01 | GA drawing · PDF | **required** | views, dimensions, nozzles, weights, support, centre of gravity |
| IN-02 | Data sheet (HDM) · Excel/PDF | **required** | pressure, temperature, material, code, tag... |
| IN-03 | Vendor package · PDF | complementary | find the GA inside a document package |
| IN-04 | Plot plan · PDF | complementary | global coordinates and relative position |
| IN-05 | Equipment list · XLSX | complementary | master catalogue, discipline, area, status |

Designs mature with incomplete information: FEED → IFD → Issued for Construction → as-built.

## Dataset (provided by TR, anonymised: no client, project, vendor or title blocks)
- **Mechanical:** pumps and compressors, GA PDFs, several issues per equipment (RevN = issue order).
- **Static · set A:** vessels, columns and tank. Per equipment: GA rev1 + rev2, HDM, nozzle and
  platform orientation (VESOR), auxiliary structure. **Reference IFC for 4 equipments.**
- **Static · set B:** vessels and tank, same documents, no reference IFC.

Naming: `GAD_<TAG>_rev1/rev2` · `HDM_<TAG>` · `VESOR_<TAG>` · `ESTRUCTURA_<TAG>` · `<TAG>.ifc`.
IFC reference: buildingSMART IFC 4.3 Annex E (Examples),
https://standards.buildingsmart.org/IFC/RELEASE/IFC4_3/HTML/annex-e.html

## MVP: four capabilities that must work
| Id | Capability | Done when |
|---|---|---|
| CAP-01 | Autonomous ingestion | accepts a real GA in PDF or high-res image, plus other docs in Excel/PDF |
| CAP-02 | Structured extraction | external dimensions, tag, support and **≥3 nozzles with position and orientation** |
| CAP-03 | Loadable IFC | IFC4 / IFC4.3 (or 2x3): shell + heads + nozzles + support, opens without errors |
| CAP-04 | Incremental update | processes rev2 of a GA and documents the differences vs rev1 |

Recommended: 3D view of the output, technical data and changes.

## Deliverables
| Output | Status | What |
|---|---|---|
| IFC 3D | mandatory | geometry and hierarchy loadable in a viewer |
| JSON | mandatory | value + unit + source + confidence score |
| Viewer | mandatory | visual inspection and human checkpoint |
| Delta | bonus | rev1 → rev2 changes, clear and actionable |

A "mute" geometry is not enough: every value keeps its provenance and confidence.

**Delta example:** N3 moves +200 mm in Z · skirt grows +150 mm · operating weight +800 kg.
Output: updated model + change log + evidence + the previous version kept.

## Approach (free choice, justify the trade-offs)
- **A · Vision + 3D:** reconstruct from orthogonal views. Flexible with clean drawings; sensitive to ambiguity.
- **B · Data + rules:** extract parameters, instantiate parametric families. Robust and explainable; needs templates per type.
- **C · RAG:** retrieve a similar GA and adapt its parameters. Uses history; needs a useful library.
- **D · Hybrid / own:** combine the above. Rewarded for the technical decision, not the technology.

Key questions: robustness · uncertainty · cost · level of detail · generalisation.

## Evaluation
| Weight | Criterion | Measured as |
|---|---|---|
| **35%** | Geometric fidelity | main dimensions and nozzles vs the reference IFC |
| **25%** | Attribute extraction | value + unit correct, and confidence calibration |
| **20%** | Incremental update | precise detection of rev1 → rev2 changes |
| 10% | Architecture and scale | viable for hundreds of equipments and revisions |
| 10% | Technical innovation | solid decisions and unexpected value |

**The demo weighs more than the slides.**

## Final demo: 6 minutes, one story
| Time | Part | Show |
|---|---|---|
| 0:00 | Problem | which manual work it removes |
| 0:45 | Input | the documents, pointing at the evidence |
| 1:30 | Extraction | JSON + confidence |
| 2:30 | 3D | generate the IFC and view it live |
| 3:45 | Change | process rev2 and show the delta |
| 5:00 | Impact and scale | business impact, architecture, limits, next steps |

Narrative: **drawing → data → model → change → decision**. The jury must be able to follow a
value from the drawing to the geometry.
