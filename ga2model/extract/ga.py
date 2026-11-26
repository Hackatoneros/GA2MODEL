"""Rule-based reading of a GA drawing (and of PDF data sheets, which share the token path)."""

from __future__ import annotations

import re
from pathlib import Path

from ga2model.config import TAG_TYPE_CODES
from ga2model.extract.bubbles import nozzle_bubbles
from ga2model.extract.candidates import Candidate
from ga2model.extract.context import DrawingContext
from ga2model.extract.courses import (
    bom_courses,
    bom_rings,
    chain_rings,
    course_candidates,
    lying_rings,
    side_rings,
)
from ga2model.extract.covers import cover_candidates
from ga2model.extract.dims import dimension_candidates, leg_layout_candidates
from ga2model.extract.frames import frame_candidates
from ga2model.extract.heads import head_thickness
from ga2model.extract.layout import labelled_values, text_of
from ga2model.extract.main_dims import main_dimensions
from ga2model.extract.material import shell_material
from ga2model.extract.nozzle_positions import nozzle_marks, nozzle_positions
from ga2model.extract.sections import section_candidates, shell_sections
from ga2model.extract.sides import side_candidates
from ga2model.extract.tables import nozzle_table, resolve_garbled_marks
from ga2model.extract.units import normalize
from ga2model.extract.vesor import read_plan_views
from ga2model.extract.vocab import (
    EQUIPMENT_TYPES,
    HEAD_KINDS,
    SUPPORT_KINDS,
    keyword_match,
    keyword_matches,
)
from ga2model.ingest import Page, Token
from ga2model.schema import HORIZONTAL_VESSEL, Source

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
# Type values that state which way the vessel stands (column and tank name a kind, not this).
ORIENTATION = {"horizontal_vessel": "horizontal", "vertical_vessel": "vertical"}


OPTIONS = re.compile(r"\b(?:OTHERS|OTROS|ETC)\b")


def _keyword_reading(
    context: DrawingContext, path: str, table: dict[str, tuple[str, ...]], run: list[Token]
) -> Candidate | None:
    text = normalize(text_of(run))
    key = keyword_match(text, table)
    if key is None:
        return None
    # `SUPPORTS (Saddles, skirt, legs, brackets, others)`: a list of options, not a statement.
    if path == "support.kind" and (len(keyword_matches(text, table)) > 1 or OPTIONS.search(text)):
        return None
    source = context.source(run)
    if path == "equipment_type" and source.component == "nozzle":
        return None
    if path.startswith(("heads.", "support.")) and re.search(
        r"\bSHALL\b|\bWILL\b|\bALL\b|\bPROVIDED\b|TRANSPORT|SHIPPING|TEMPORARY", text
    ):
        return None
    if path.startswith("heads.") and source.component not in {
        None,
        "head",
        "top_head",
        "bottom_head",
    }:
        return None
    if path == "support.kind" and text in {"PER SADDLE", "POR SILLETA"}:
        return None
    # A tank's `flat-bottom` says nothing of its roof, and a roof nothing of its bottom.
    if path == "heads.top.kind" and re.search(r"BOTTOM|\bBASE\b|FONDO PLANO", text):
        return None
    if path == "heads.bottom.kind" and re.search(r"\bROOF|\bTECHO", text):
        return None
    if (
        path.startswith("heads.")
        and source.component in {"top_head", "bottom_head"}
        and not path.startswith(f"heads.{source.component.split('_')[0]}.")
    ):
        return None
    generic = path == "equipment_type" and keyword_match(text, {"generic": GENERIC_TYPE_WORDS})
    bonus = GENERIC_TYPE_PENALTY if generic else 0.0
    return Candidate(path, key, None, source, "keyword", bonus)


def _offers_orientations(type_readings: list[Candidate]) -> bool:
    stated = {ORIENTATION[c.value] for c in type_readings if c.value in ORIENTATION and not c.bonus}
    return len(stated) > 1


def _without_options(path: str, readings: list[Candidate], template: bool) -> list[Candidate]:
    """Drop the readings of a page that offers alternatives instead of stating one.

    Data sheet templates print every option (`ON ONE LEG (Vertical Equipment)` next to
    `(Horizontal Equipment)` and `(One saddle)`): a page naming exclusive values of a field
    says nothing about which one this equipment has. On a page that offers both orientations
    the supports are options too, since each support belongs to one orientation."""
    if path == "support.kind" and (template or len({c.value for c in readings}) > 1):
        return []
    roofs = [c for c in readings if "ROOF" in normalize(c.source.raw_text)]
    if path.startswith("heads.") and len({c.value for c in roofs}) > 1:  # `Cone roof  Dome roof`
        return [c for c in readings if c not in roofs]
    if path == "equipment_type" and template:
        return [c for c in readings if c.value not in ORIENTATION]
    return readings


def _keyword_candidates(page: Page) -> list[Candidate]:
    """Weak evidence: a keyword anywhere on the page (e.g. `SKIRT` drawn as a callout)."""
    found = []
    context = DrawingContext(page)
    readings_of = {
        path: [
            reading
            for run in context.runs
            if (reading := _keyword_reading(context, path, table, run))
        ]
        for path, table in KEYWORD_FIELDS
    }
    template = _offers_orientations(readings_of["equipment_type"])
    for path, _ in KEYWORD_FIELDS:
        readings = _without_options(path, readings_of[path], template)
        if not readings:
            continue
        first = readings[0]
        found.append(first)
        if path == "support.kind" and first.value == "saddles":
            found.append(
                Candidate(
                    "equipment_type",
                    "horizontal_vessel",
                    None,
                    first.source,
                    "keyword",
                    SADDLES_HORIZONTAL_BONUS,
                )
            )
    return found


def read_page(page: Page) -> list[Candidate]:
    if not page.has_text:
        return []
    bubbles = nozzle_bubbles(page)
    drawn = {mark for mark, _ in nozzle_marks(page)} | {c.path.split(".")[1] for c in bubbles}
    schedule = resolve_garbled_marks(nozzle_table(page), drawn) + bubbles
    marks = {c.path.split(".")[1] for c in schedule}
    sizes = {
        c.path.split(".")[1]: float(c.value)
        for c in schedule
        if c.path.endswith(".size_dn") and isinstance(c.value, int | float)
    }
    positions = [
        c
        for c in nozzle_positions(page, marks or None)
        if not marks or c.path.split(".")[1] in marks
    ]
    plan = read_plan_views(page, marks or None, sizes)
    return (
        labelled_values(page)
        + shell_material(page)
        + course_candidates(page)
        + main_dimensions(page)
        + schedule
        + positions
        + plan
        + side_candidates(page, schedule, positions, plan)
        + dimension_candidates(page)
        + leg_layout_candidates(page)
        + cover_candidates(page)
        + frame_candidates(page)
        + _keyword_candidates(page)
    )


def _best(found: list[Candidate], path: str) -> float | str | None:
    readings = [c for c in found if c.path == path]
    return max(readings, key=lambda c: c.score).value if readings else None


def read_pages(pages: list[Page]) -> list[Candidate]:
    found = [c for page in pages for c in read_page(page)]
    found += head_thickness(pages, _best(found, "equipment_type") == HORIZONTAL_VESSEL)
    rings = [ring for page in pages if page.has_text for ring in bom_rings(page)]
    rings = rings or [ring for page in pages if page.has_text for ring in chain_rings(page)]
    rings = rings or [ring for page in pages if page.has_text for ring in side_rings(page)]
    rings = rings or [ring for page in pages if page.has_text for ring in lying_rings(page)]
    length, height = (
        _number(_best(found, "shell.tangent_length")),
        _number(_best(found, "support.height")),
    )
    if rings:
        top_first = _best(found, "equipment_type") != HORIZONTAL_VESSEL
        found += bom_courses(rings, length, height, top_first)
    if not any(".courses." in c.path for c in found):
        thickness = _number(_best(found, "shell.thickness"))
        for page in pages:
            if sections := shell_sections(page, length, thickness, height):
                found += section_candidates(sections)
                break
    return found


def _number(value: float | str | None) -> float | None:
    return float(value) if isinstance(value, int | float) else None
