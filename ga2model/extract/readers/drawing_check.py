"""Does our 3D model look like the drawing? The vision model compares them, nozzle by nozzle.

The rules read numbers and the geometry builds a template from them, so a nozzle at the wrong
height, on the wrong side, on the shell instead of on top of another nozzle, or an elbow drawn
straight all pass every other check. Here each tile of the GA goes to the vision model with
front and top views of our IFC and our nozzle list, and it says where the drawing shows
something else. What comes back is used three ways, and never as a value on its own:

1. ground: a value the drawing writes (`EL.+1600`, `135°`) is looked up on the page, next to
   its mark, inside the tile the model saw. Found: it becomes one more reading, with that text
   as its source, and the reconciliation weighs it like any other. Not found: no value.
2. flag: every disagreement left becomes a `drawing check` finding for the engineer.
3. doubt: the value it disagrees with loses confidence, in proportion to how often the check
   is right about that kind of field (`PRECISION`, measured on the TR answer keys).
"""

from __future__ import annotations

import re
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from ga2model.extract.candidates import Candidate
from ga2model.extract.readers import local_vlm
from ga2model.extract.tables import CELL_PARSERS
from ga2model.extract.units import normalize
from ga2model.extract.vocab import NOZZLE_MARK, clean_mark
from ga2model.ingest import Page
from ga2model.schema import BBox, Equipment, Finding, Source, get_value

FIELDS = ("location", "elevation", "orientation", "size", "shape", "missing", "extra")
# How often a disagreement of each kind was right, measured Nov 2026 on BF-C-0003 rev1/rev2
# (360 answers, all correct: every flag on them is a false one) and BF-V-0016 rev1 (checked by
# eye against the GA): orientation 2/3, shape 1/1, location 1/3, elevation 0/1 (the data
# sheet's value, not the GA's), size 0/2, missing 0/11 (skirt openings, not nozzles). It scales
# how much confidence the flagged value loses; 0 = report only.
PRECISION = {"orientation": 0.65, "shape": 0.6, "location": 0.35, "elevation": 0.3, "size": 0.1}
DOUBT = 0.5  # confidence *= 1 - DOUBT * PRECISION[field]
MIN_WARNING_PRECISION = 0.3  # below it a disagreement is reported as info only
WRITTEN_BONUS = 0.12  # model_grounded 0.7 -> 0.82, the score of a label
VALUE_PATHS = {"elevation": "elevation", "orientation": "orientation", "size": "size_dn"}
PARSERS = {"elevation": "elevation", "orientation": "orientation", "size": "size"}
# What the text found on the page must show to be that kind of value.
UNIT_MARK = {
    "elevation": re.compile(r"\bEL|[+-]\s*\d"),
    "orientation": re.compile(r"[°º]"),
    "size": re.compile(r"\"|\bDN|\bNPS|INCH"),
}
PARALLEL = 1  # the model server answers 429 when busy, even at two requests at a time
BUSY_WAIT_S = (10, 30, 60)  # more patience than a reading: the check can wait
HTTP_BUSY = 429
FINDING_PREFIX = "drawing check: "

PROMPT = """You check a 3D model against the engineering drawing it was built from.
Image 1: a tile of the General Arrangement drawing (elevation and/or plan views).
Image 2: front view (looking at 0 deg = up on the plan) and top view of OUR 3D model.
Our nozzles, as data (elevation as the drawing writes it, from the bottom tangent line
unless stated; orientation in plan, 0 deg = the drawing's 0 deg, clockwise):
{nozzles}
Shell: inside diameter {diameter} mm, tangent to tangent {length} mm, support: {support}.

For every nozzle mark you can SEE in image 1, compare what the drawing shows with our data:
- location: shell / top head / bottom head / mounted on another nozzle;
- elevation: the EL written for it, or its height in the elevation view;
- orientation: its angle in the plan view, or the side it is drawn on;
- size; shape: straight, or an elbow / bend / goes out sideways.
Report only real disagreements you can point at in the drawing. In "written" copy the exact
text the drawing writes for the value (e.g. "EL.+1600", "135°", "6\\""), or "" if it is not
written. Report nozzles drawn with a mark but absent from our list as "missing" (skirt
openings, lugs and trunnions are not nozzles). List in "checked" every mark you compared."""

SCHEMA = {
    "type": "object",
    "properties": {
        "checked": {"type": "array", "items": {"type": "string"}},
        "mismatches": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "mark": {"type": "string"},
                    "field": {"type": "string", "enum": list(FIELDS)},
                    "drawing": {"type": "string"},
                    "written": {"type": "string"},
                    "ours": {"type": "string"},
                },
                "required": ["mark", "field", "drawing", "written", "ours"],
            },
        },
    },
    "required": ["checked", "mismatches"],
}


@dataclass
class Mismatch:
    mark: str
    field: str
    drawing: str
    written: str
    ours: str
    page: Page
    tile: BBox
    grounded: float | str | None = None  # the written value, when it was found on the page


@dataclass
class DrawingCheck:
    checked: set[str]
    mismatches: list[Mismatch]
    tiles: int
    skipped: list[str]

    def report(self) -> dict:
        return {
            "checked": sorted(self.checked),
            "agreement": self.agreement,
            "tiles": self.tiles,
            "skipped": self.skipped,
            "mismatches": [
                {
                    "mark": m.mark,
                    "field": m.field,
                    "drawing": m.drawing,
                    "written": m.written,
                    "ours": m.ours,
                    "page": m.page.number,
                }
                for m in self.mismatches
            ],
        }

    @property
    def agreement(self) -> float | None:
        wrong = {m.mark for m in self.mismatches if m.field not in ("missing",)}
        seen = self.checked
        return round(1 - len(wrong & seen) / len(seen), 3) if seen else None


def _number(value) -> str:
    return "-" if value is None else f"{value:g}" if isinstance(value, int | float) else str(value)


def _nozzle_lines(eq: Equipment) -> str:
    base = 0.0 if eq.horizontal else (eq.support.height.number or 0.0)
    lines = []
    for n in eq.nozzles:
        if n.state.value == "deleted":
            continue
        elevation = n.elevation.number
        drawn = None if elevation is None or eq.horizontal else elevation - base
        guessed = bool(n.elevation.sources) and n.elevation.sources[0].method == "default"
        lines.append(
            f"- {n.mark}: {_number(n.location.value)}, EL {_number(drawn)}"
            f"{' (guess)' if guessed else ''}, {_number(n.orientation.value)} deg, "
            f"DN {_number(n.size_dn.value)}, straight"
        )
    return "\n".join(lines)


def _prompt(eq: Equipment) -> str:
    return PROMPT.format(
        nozzles=_nozzle_lines(eq),
        diameter=_number(eq.shell.inner_diameter.value),
        length=_number(eq.shell.tangent_length.value),
        support=f"{_number(eq.support.kind.value)} {_number(eq.support.height.value)} mm",
    )


def check_drawing(
    eq: Equipment, pages: list[Page], views: bytes | None, model: str
) -> DrawingCheck:
    """Ask the model, tile by tile, where the drawing disagrees with our model."""
    prompt = _prompt(eq)
    jobs = [(page, tile) for page in pages if page.has_text for tile in local_vlm.tiles(page)]
    skipped: list[str] = []

    def ask(job: tuple[Page, BBox]) -> dict:
        page, tile = job
        images = [local_vlm.tile_image(page, tile), *([views] if views else [])]
        for wait in (*BUSY_WAIT_S, None):
            try:
                return local_vlm.ask_images(images, prompt, SCHEMA, model)
            except urllib.error.HTTPError as err:
                if err.code != HTTP_BUSY or wait is None:
                    skipped.append(f"{page.document} p{page.number}: HTTP {err.code}")
                    return {}
                time.sleep(wait)
        return {}

    with ThreadPoolExecutor(PARALLEL) as pool:
        answers = list(pool.map(ask, jobs))
    ours = {n.mark for n in eq.nozzles}
    checked: set[str] = set()
    found: dict[tuple[str, str], Mismatch] = {}
    for (page, tile), answer in zip(jobs, answers, strict=True):
        checked |= {clean_mark(normalize(m)) for m in answer.get("checked", [])} & ours
        for item in answer.get("mismatches", []):
            mark = clean_mark(normalize(item.get("mark", "")))
            if not NOZZLE_MARK.match(mark) or item.get("field") not in FIELDS:
                continue
            key = (mark, item["field"])
            found.setdefault(
                key,
                Mismatch(
                    mark,
                    item["field"],
                    item.get("drawing", ""),
                    item.get("written", ""),
                    item.get("ours", ""),
                    page,
                    tile,
                ),
            )
    mismatches = sorted(found.values(), key=lambda m: (m.mark, m.field))
    return DrawingCheck(checked, mismatches, len(jobs), skipped)


def _reference(eq: Equipment, document: str) -> tuple[str | None, str | None]:
    """(reference, datum) the drawing's own elevation labels use, so a value it writes is
    converted like them."""
    for nozzle in eq.nozzles:
        for source in nozzle.elevation.sources:
            if source.document == document and source.method != "default":
                return source.reference, source.datum
    return None, None


def grounded_readings(eq: Equipment, check: DrawingCheck) -> list[Candidate]:
    """The values the drawing writes where it disagrees with us, found on the page."""
    found = []
    for m in check.mismatches:
        if m.field not in VALUE_PATHS or not m.written.strip():
            continue
        parser, unit, _ = CELL_PARSERS[PARSERS[m.field]]
        value = parser(m.written)
        if value is None:
            continue
        path = f"nozzles.{m.mark}.{VALUE_PATHS[m.field]}"
        candidate = local_vlm.grounded_candidate(path, value, unit, m.page, m.tile, m.written)
        if candidate is None or not UNIT_MARK[m.field].search(normalize(candidate.source.raw_text)):
            continue  # a bare number on the page (`260`) could be any field: not this value
        # Written on the drawing next to its mark: as strong as a label read by the rules,
        # above a direction or a height measured on the drawing lines.
        candidate.bonus = WRITTEN_BONUS
        candidate.source.component = "nozzle"
        m.grounded = value
        if m.field == "elevation":
            candidate.source.reference, candidate.source.datum = _reference(eq, m.page.document)
        if m.field == "orientation":
            candidate.source.reference = "plan_zero"
        found.append(candidate)
    return found


def apply_check(eq: Equipment, check: DrawingCheck) -> None:
    """Findings for every disagreement, and doubt on the value it is about."""
    eq.findings = [f for f in eq.findings if not f.message.startswith(FINDING_PREFIX)]
    for m in check.mismatches:
        field = VALUE_PATHS.get(m.field, m.field)
        path = f"nozzles.{m.mark}.{field}"
        value = get_value(eq, path)
        precision = PRECISION.get(m.field, 0.0)
        corrected = value is not None and m.grounded is not None and value.value == m.grounded
        if corrected:
            value.checks.append(f"drawing check: read from the drawing, {m.written}")
        elif value is not None and value.known and value.review == "draft" and precision:
            value.confidence = round(value.confidence * (1 - DOUBT * precision), 3)
            value.checks.append(f"drawing check disagrees: {m.drawing}")
        source = Source(
            document=m.page.document,
            page=m.page.number,
            bbox=m.tile,
            raw_text=m.written or m.drawing,
            method="model",
        )
        eq.findings.append(
            Finding(
                path=path if value is not None else f"nozzles.{m.mark}",
                severity="warning"
                if precision >= MIN_WARNING_PRECISION and not corrected
                else "info",
                message=f"{FINDING_PREFIX}{m.mark} {m.field}: drawing shows {m.drawing}; "
                + (f"now read as {m.written}" if corrected else f"ours: {m.ours}"),
                sources=[source],
            )
        )
