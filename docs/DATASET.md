# DATASET.md: TR dataset inventory

Where the dataset lives, what each equipment brings, and the conventions that matter for
ingestion, extraction and eval. **Format notes only** — no design values from the
documents (anonymised TR data, `data/` is never committed). Companion tool:
`uv run python -m eval.reference` summarises the 4 reference IFCs.

## Location and sync

The dataset lives in the Databricks **workspace**, not in the Unity Catalog volume
(`raw_vol` is empty):

```
/Shared/Dataset-tecnicasreunidas          (profile: hack)
```

```bash
databricks workspace export-dir /Shared/Dataset-tecnicasreunidas data/tr -p hack --overwrite
```

~126 MB, 41 files. On Git Bash add `MSYS_NO_PATHCONV=1` (workspace paths start with `/`).

## Documents per equipment

- GAD: rev1 + rev2 for every static equipment **except BU-V-110 (rev1 only)**.
- HDM: all PDFs (no Excel anywhere).
  - SET-A: only BF-C-0003, BF-V-0016 and BP-T-710 have one; **BP-T-710 has two**
  (`HDM_<TAG>_rev1.pdf` + `_rev2.pdf`, see #32).
  - SET-B: all three have one (9-11 pages each, ES/EN).
- VESOR: SET-B only. ESTRUCTURA: only 62T02.
- mechanical/: 6 GAs, own naming `<TYPE>-GA<n>-Rev<n>.pdf` (BOMBA-GA1 Rev0+Rev1,
  BOMBA-GA2 Rev0, COMPRESOR-GA1 Rev0+Rev1, COMPRESOR-GA2 Rev0); not part of the
  static-equipment MVP and not picked up by `discover()` yet (see #32).
- GAD page counts: one page for most; BF-C-0003 has 2 (rev1) / 3 (rev2), BU-V-110 has 3.
- 80V01 and 81V01 are horizontal KO drums on saddles; BU-V-110 also shows a key plan with
  saddle C/C dimensions.

| TAG | set | type hint | GAD | HDM | VESOR | ESTRUCT. | ref IFC |
|---|---|---|---|---|---|---|---|
| BF-C-0001 | A | column | rev1, rev2 | — | — | — | yes (steel str.) |
| BF-C-0003 | A | column | rev1, rev2 | 1 p. | — | — | yes (**vessel**) |
| BF-C-0008 | A | column | rev1, rev2 | — | — | — | yes (steel str.) |
| BF-V-0016 | A | vessel | rev1, rev2 | 1 p. | — | — | — |
| BU-V-110 | A | vessel (h) | rev1 | — | — | — | — |
| BW-C-0001 | A | column | rev1, rev2 | — | — | — | yes (steel str.) |
| BP-T-710 | A | tank | rev1, rev2 | rev1, rev2 (2 p.) | — | — | — |
| 62T02 | B | tank | rev1, rev2 | 1 p. | 1 p. | 1 p. | — |
| 80V01 | B | KO drum (h) | rev1, rev2 | 1 p. | 1 p. | — | — |
| 81V01 | B | KO drum (h) | rev1, rev2 | 1 p. | 1 p. | — | — |

## Text layers and scan status

Almost everything has an extractable text layer. Exceptions and traps:

- **GAD_BP-T-710 (rev1 and rev2)**: text drawn as outlines, ~390 chars/page of real
  text. Needs OCR or the vision model; the HDMs are fine.
- **VESOR_62T02**: no text at all (image-only page).
- **VESOR_80V01 / VESOR_81V01**: title-only text; the orientation plan itself is graphic.
- **Mojibake regions**: rev2 of BF-C-0008 and BW-C-0001 embed fonts whose text extracts
  as garbage in parts of the drawing (e.g. `ϭϳϬϬϰϬϯ` in captions/notes). Those regions
  must be treated as images (OCR / vision), never trusted as plain text.

## The 4 reference IFCs (SET-A only)

All IFC2X3 (not IFC4), length unit millimetre, site named `Undefined`, no RefDirection.
Per-file summary via `uv run python -m eval.reference` (cached under `outputs/cache/`,
tessellating BF-C-0003 takes minutes).

| file | what it really contains |
|---|---|
| BF-C-0001, BF-C-0008, BW-C-0001 | the **auxiliary steel structure** only: IfcBeam / IfcPlate / IfcColumn / IfcMember / IfcMechanicalFastener / IfcElementAssembly + IfcGrid, ~1600-3700 products, names VIGA / RAIL / PLACA with the steel profile in ObjectType |
| BF-C-0003 | the **vessel at fabrication detail**: 1909 IfcBuildingElementProxy with part codes (C0020639...) as names; the part label (VIROLA, ANILLO, CARTELA, PAD, BRIDA LWN RF..., bolts/nuts) lives in an unnamed property set, key `ProjectName` |

Consequences for scoring (#16): geometric fidelity is only measurable against
BF-C-0003; for the other three only overall size and platform levels of the structure
are comparable. Name-based shell/nozzle detection finds nothing in any reference —
nozzle marks are not IFC names. `eval.reference` therefore also reports entity counts,
bbox, origin and `ProjectName` part-type counts.

## Nozzle table formats (per vendor, none identical)

- BF-C-0003: `TUBULADURAS / NOZZLE DATA`, ES/EN column pairs: MARK, service, schedule,
  projection/standout, reinforcement width/thk.
- BF-C-0008: `NOZZLE - QUANTITY - NOMINAL SIZE - TYPE - FACE - RATING - SCHEDULE -
  THICKNESS`; marks like A1, A2.
- BF-V-0016: `NOZZLES LIST - RATING - TYPE - SCH. - FACE - PROYECTION - REINF. -
  OBSERVATIONS`; rows keyed by service description, not marks.
- 80V01 / 81V01 (both revs): `NOZZLE LIST - Flange - Face - Standout (to center / T.L.) -
  Description - Remark`.
- 62T02 (HDM): `Mark - Size - Service - Rating` (marks N4, T2, P1, P2...); the GA shows
  the same data on the tank orthographic views.
- Every HDM repeats the table as `NOZZLES MECHANICAL INFORMATION` with QA note refs (V.x).

Nozzle marks are letter+digit per equipment (N1, M1, B1, V1, P1, A1...), and **columns are
not in a stable order across vendors**: identify columns by their header text, never by
position (see #14).

## Elevation datums

- Vessels/columns: elevations referenced to tangent lines — `TO/FROM T.L.`, `T.T.L.`,
  `L.T.S.`, `W.P. AT T.L.` (BU-V-110), and cumulative `EL. +` chains on BW-C-0001.
- Platforms: `PLTF TOS` levels; the reference steel models carry T.O.S. storey levels.
- Tanks (62T02, BP-T-710): grade-based datum, flat-bottom tank convention
  (DIN EN 14015); the 62T02 stair starts elevated from grade.

Record the datum per equipment before comparing revisions or scoring against our IFC
(#22 tracks the datum field in the schema).
