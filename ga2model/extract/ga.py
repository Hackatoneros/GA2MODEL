"""Rule-based reading of a GA drawing (and of PDF data sheets, which share the token path)."""

from __future__ import annotations

import re
from pathlib import Path

from ga2model.config import TAG_TYPE_CODES
from ga2model.extract.bubbles import nozzle_bubbles
from ga2model.extract.candidates import Candidate
from ga2model.extract.context import DrawingContext
from ga2model.extract.dims import dimension_candidates
from ga2model.extract.frames import frame_candidates
from ga2model.extract.layout import labelled_values, text_of
from ga2model.extract.main_dims import main_dimensions
from ga2model.extract.material import shell_material
from ga2model.extract.nozzle_positions import nozzle_positions
from ga2model.extract.tables import nozzle_table
from ga2model.extract.units import normalize
from ga2model.extract.vesor import read_plan_views
from ga2model.extract.vocab import EQUIPMENT_TYPES, HEAD_KINDS, SUPPORT_KINDS, keyword_match
from ga2model.ingest import Page
from ga2model.schema import Source

KEYWORD_FIELDS = (
    ("equipment_type", EQUIPMENT_TYPES),
    ("support.kind", SUPPORT_KINDS),
    ("heads.top.kind", HEAD_KINDS),
    ("heads.bottom.kind", HEAD_KINDS),
)


def _type_letter(tag: str) -> str | None:
    """The one-letter type code of a TAG: `BF-C-0001` -> C, `62T02` -> T, `BOMBA-GA1` -> None."""
    parts = tag.upper().split("-")
    letters = [p for p in parts if len(p) == 1 and p.isalpha()]
    if letters:
        return letters[0]
    match = re.fullmatch(r"\d+([A-Z])\d+", tag.upper())
    return match.group(1) if match else None


def tag_type_candidates(path: Path, tag: str) -> list[Candidate]:
    """Equipment type implied by the TAG's letter code, if the plant convention defines it."""
    kind = TAG_TYPE_CODES.get(_type_letter(tag) or "")
    if kind is None:
        return []
    source = Source(document=path.name, raw_text=tag, method="derived")
    return [Candidate("equipment_type", kind, None, source, "tag_code")]


def tag_from_filename(path: Path, tag: str) -> Candidate:
    source = Source(document=path.name, raw_text=path.name, method="derived")
    return Candidate("tag", tag, None, source, "filename")


# "VESSEL", "DRUM"... name a vessel without saying which way it stands: weaker than "VERTICAL".
GENERIC_TYPE_WORDS = ("VESSEL", "RECIPIENTE", "DEPOSITO", "DRUM", "SEPARATOR")
GENERIC_TYPE_PENALTY = -0.2
# A vessel resting on saddles lies down: the support says more than a generic name.
SADDLES_HORIZONTAL_BONUS = 0.1


def _keyword_candidates(page: Page) -> list[Candidate]:
    """Weak evidence: a keyword anywhere on the page (e.g. `SKIRT` drawn as a callout)."""
    found = []
    context = DrawingContext(page)
    for path, table in KEYWORD_FIELDS:
        for run in context.runs:
            text = normalize(text_of(run))
            key = keyword_match(text, table)
            if key is None:
                continue
            source = context.source(run)
            if path == "equipment_type" and source.component == "nozzle":
                continue
            if path.startswith(("heads.", "support.")) and re.search(
                r"\bSHALL\b|\bWILL\b|\bALL\b|\bPROVIDED\b|TRANSPORT|SHIPPING|TEMPORARY", text
            ):
                continue
            if path.startswith("heads.") and source.component not in {
                None,
                "head",
                "top_head",
                "bottom_head",
            }:
                continue
            if path == "support.kind" and text in {"PER SADDLE", "POR SILLETA"}:
                continue
            if (
                path.startswith("heads.")
                and source.component in {"top_head", "bottom_head"}
                and not path.startswith(f"heads.{source.component.split('_')[0]}.")
            ):
                continue
            generic = path == "equipment_type" and keyword_match(
                text, {"generic": GENERIC_TYPE_WORDS}
            )
            bonus = GENERIC_TYPE_PENALTY if generic else 0.0
            found.append(Candidate(path, key, None, source, "keyword", bonus))
            if path == "support.kind" and key == "saddles":
                found.append(
                    Candidate(
                        "equipment_type",
                        "horizontal_vessel",
                        None,
                        source,
                        "keyword",
                        SADDLES_HORIZONTAL_BONUS,
                    )
                )
            break
    return found


def read_page(page: Page) -> list[Candidate]:
    if not page.has_text:
        return []
    schedule = nozzle_table(page) + nozzle_bubbles(page)
    marks = {c.path.split(".")[1] for c in schedule}
    positions = [
        c
        for c in nozzle_positions(page, marks or None)
        if not marks or c.path.split(".")[1] in marks
    ]
    return (
        labelled_values(page)
        + shell_material(page)
        + main_dimensions(page)
        + schedule
        + positions
        + read_plan_views(page, marks or None)
        + dimension_candidates(page)
        + frame_candidates(page)
        + _keyword_candidates(page)
    )


def read_pages(pages: list[Page]) -> list[Candidate]:
    return [c for page in pages for c in read_page(page)]
