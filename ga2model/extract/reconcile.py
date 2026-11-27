"""Merge candidates from all documents into one `Equipment`, with confidence and findings.

Confidence of a field = agreement of independent documents (noisy-OR of the best score per
document), cut when another document disagrees, then adjusted by engineering consistency checks.
Missing values the geometry needs are filled with named defaults at low confidence, so they
land in the human review queue instead of being guessed silently.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import replace
from difflib import SequenceMatcher

from ga2model.config import AGREE_ABS_MM, AGREE_REL
from ga2model.extract.candidates import Candidate
from ga2model.extract.units import STANDARD_DN, normalize
from ga2model.extract.vocab import TYPO_MATCH, TYPO_MIN_LEN
from ga2model.schema import (
    HORIZONTAL_VESSEL,
    MECHANICAL_TYPES,
    DocumentRef,
    Equipment,
    Finding,
    Nozzle,
    Source,
    Value,
    find_head,
    get_value,
    iter_values,
    set_value,
)

CONFLICT_PENALTY = 0.5  # confidence *= 1 - penalty * rival strength
CHECK_FAIL_FACTOR = 0.7
DERIVED_FACTOR = 0.95

# Documents trusted first when they disagree: design data lives in the HDM, everything that a
# revision changes (geometry, nozzles, weights) in the GA of that revision.
PREFERRED_DOC = {"design": "HDM"}
DEFAULT_DOC = "GAD"

HEAD_DEPTH_RATIO = {
    "ellipsoidal_2_1": 0.25,
    "hemispherical": 0.5,
    "torispherical": 0.194,
    "flat": 0.0,
    "conical": 0.5,
    "dome": 0.134,  # crown radius = diameter, the middle of API 650's 0.8 D to 1.2 D
}
DEFAULT_HEAD_KIND = "ellipsoidal_2_1"
# Storage tanks: a fixed cone roof at the API 650 minimum slope of 1:16 (rise = radius / 16)
# and a flat bottom, unless the documents say otherwise.
TANK = "tank"
TANK_HEAD_KINDS = {"top": "conical", "bottom": "flat"}
TANK_CONE_ROOF_RATIO = 1 / 32
DEFAULT_EQUIPMENT_TYPE = "vertical_vessel"
DEFAULT_SHELL_THICKNESS_MM = 12.0
# Placeholders of last resort: the geometry cannot be built without them, so a missing
# reading becomes a flagged low-confidence default the engineer corrects in review (#61).
PLACEHOLDER_INNER_DIAMETER_MM = 1000.0
PLACEHOLDER_TANGENT_LENGTH_MM = 5000.0
DEFAULT_SUPPORT_HEIGHT_MM = 2000.0
DEFAULT_SADDLE_CLEARANCE_MM = 600.0  # base of the saddles to the bottom of the shell
DEFAULT_SADDLE_SPACING_RATIO = 0.6  # of TL-TL: saddles about 0.2 L in from each tangent line
DEFAULT_PROJECTION_OUTSIDE_MM = 200.0  # flange face beyond the shell outer surface
HEAD_NOZZLE_OFFSET_RATIO = 0.5  # of the outer radius
DEFAULT_LEG_ANGLE_DEG = 45.0  # first leg, when the drawing does not show how legs stand
SAME_DIRECTION_DEG = 1.0  # a head nozzle stands on a side outlet drawn in its direction
MID_RUN_CONFIDENCE = 0.4  # standing on a run is read; mid-run is only where to put it
HEAD_FACE_STANDOUT_MM = 200.0  # a head nozzle's face above the head, when not read
MIN_HEAD_STANDOUT_MM = 50.0  # a face closer to the head than this is inside it
MIN_STANDOUTS = 3  # read standouts needed to tell what a schedule measures them from
FRAME_MATCHES = 3  # nozzles a page must match another document on to take its elevation frame
# A page alone takes the tangent line frame when as written at most half its nozzles are on
# the vessel and moved there at least 80 %; a head nozzle may stand this far above its head.
OFF_VESSEL_SHARE = 0.5
ON_VESSEL_SHARE = 0.8
HEAD_STANDOUT_ALLOWANCE_MM = 1500.0
MIN_SIDE_GAP_PT = 100.0  # label columns this far apart sit on the two sides of the vessel
EAST_DEG, WEST_DEG = 90.0, 270.0
MIN_SIDE_LABELS = 2
DEFAULT_CONFIDENCE = 0.2
# A plate thicker than this share of the shell diameter (or this many mm) is a misreading.
THICKNESS_PATHS = ("shell.thickness", "heads.top.thickness", "heads.bottom.thickness")
MAX_THICKNESS_SHARE = 0.1
MAX_THICKNESS_MM = 300.0
CROWN_SHARE = (0.7, 2.5)  # a dome roof's sphere radius, in tank diameters (API 650: 0.8 - 1.2)
COURSES_SHORT_OF_TL = 0.02  # shell courses stop short of the TLs by the heads' straight flanges
SKIRT_SHORT_OF_HEIGHT = 0.1  # a skirt meets its head below the tangent line
# Guessed orientations are turned apart so no two nozzles are drawn inside each other.
SPREAD_STEP_DEG = 10.0
SPREAD_STEPS = 9  # up to 90 deg either way from the guess
CLEAR_MM = 50.0  # between two flanges
FLANGE_OD_RATIO = 1.3  # flange outside diameter ~ 1.3 DN + 100 mm (B16.5 class 150/300)
FLANGE_OD_ADD_MM = 100.0
FALLBACK_DN = 100.0
# Machine packages: readings of vessel parts on their drawings (a motor's Ø, a "head" note) are
# noise, and the envelope defaults below only stand until the drawing gives the real size.
VESSEL_ONLY_PATHS = ("shell.", "heads.", "support.")
DEFAULT_PACKAGE_MM = {
    "pump": {"length": 3000.0, "width": 1200.0, "height": 1500.0, "base_height": 300.0},
    "compressor": {"length": 6000.0, "width": 3000.0, "height": 3500.0, "base_height": 500.0},
}
PACKAGE_WIDTH_RATIO = 0.4  # of the length, when only the length is read
SHAFT_HEIGHT_RATIO = 0.4  # of the machines' height over the base: where the shaft line runs
TERMINAL_CLEARANCE_MM = 150.0  # the lowest terminal point stands at least this far above the base


def _agree(a: float | str, b: float | str, relative: bool = True) -> bool:
    if isinstance(a, int | float) and isinstance(b, int | float):
        share = AGREE_REL * max(abs(a), abs(b)) if relative else 0.0
        return abs(a - b) <= max(AGREE_ABS_MM, share)
    return normalize(str(a)) == normalize(str(b))


def _words(text: str) -> set[str]:
    """Words of a description, singular: `MANHOLES` and `MANHOLE` are one word."""
    return {
        re.sub(r"(?<=[A-Z]{3})S$", "", w)
        for w in re.findall(r"[A-Z0-9/-]+", text)
        if any(c.isalnum() for c in w)
    }


def _same_word(a: str, b: str) -> bool:
    return a == b or (
        min(len(a), len(b)) >= TYPO_MIN_LEN and SequenceMatcher(None, a, b).ratio() >= TYPO_MATCH
    )


def _same_service(a: str, b: str) -> bool:
    """One description says what the other does, maybe with more words, in another order or
    with a typo: `Manholes` and `MANHOLE W/BLIND FLANGE & DAVIT`, `MINIMUN FLOW RETURN` and
    `Return Minimum Flow`. Data sheets name the service shorter than the GA."""
    short, long = sorted((_words(normalize(a)), _words(normalize(b))), key=len)
    return bool(short) and all(any(_same_word(w, o) for o in long) for w in short)


def _clusters(path: str, cands: list[Candidate]) -> list[list[Candidate]]:
    service = path.endswith(".service")
    # A share of an elevation depends on where it is measured from: 0.5% of 40 m is 200 mm,
    # more than a nozzle moves between revisions. Positions agree to the millimetre.
    relative = not path.endswith(".elevation")
    clusters: list[list[Candidate]] = []
    for cand in sorted(cands, key=lambda c: -c.score):
        home = next(
            (
                cl
                for cl in clusters
                if _agree(cl[0].value, cand.value, relative)
                or (service and _same_service(str(cl[0].value), str(cand.value)))
            ),
            None,
        )
        if home is None:
            clusters.append([cand])
        else:
            home.append(cand)
    if service:  # the fullest description speaks for its cluster
        for cluster in clusters:
            cluster.sort(key=lambda c: (-len(_words(normalize(str(c.value)))), -c.score))
    return clusters


def _strength(cluster: list[Candidate]) -> float:
    """Noisy-OR over documents: repeated readings in one document count once."""
    best_per_doc: dict[str, float] = {}
    for cand in cluster:
        best_per_doc[cand.source.document] = max(
            best_per_doc.get(cand.source.document, 0), cand.score
        )
    doubt = 1.0
    for score in best_per_doc.values():
        doubt *= 1 - score
    return 1 - doubt


def _preferred(path: str, cluster: list[Candidate]) -> bool:
    wanted = PREFERRED_DOC.get(path.split(".")[0], DEFAULT_DOC)
    return any(c.doc_kind == wanted and not c.superseded for c in cluster)


def _context_rank(path: str, cluster: list[Candidate]) -> int:
    owners = {c.source.component for c in cluster}
    if path == "weights.operating":
        return int(
            any(
                not re.search(r"\bUPSET\b|\bEMERGENCY\b", normalize(c.source.raw_text))
                for c in cluster
            )
        )
    if path.startswith("shell."):
        return 2 if "shell" in owners else 1 if "head" in owners else 0
    if path.startswith("support."):
        if path == "support.kind" and any(
            c.value == "foundation" and c.source.reference == "base" for c in cluster
        ):
            return 3
        return 2 if owners & {"support", "skirt", "legs", "saddles", "foundation"} else 0
    if path.startswith("heads."):
        if f"{path.split('.')[1]}_head" in owners:
            return 3
        return 2 if owners & {"head", "top_head", "bottom_head"} else 0
    if path == "equipment_type":
        return 2 if "saddles" in owners else 0
    if path.startswith("nozzles."):
        # A radius or an angle written in the schedule beats one read off a plan view, whose
        # circle may be the foundation's and whose labels may belong to the next bubble.
        if path.endswith((".offset", ".orientation")) and any(
            c.source.region_kind == "nozzle_schedule" for c in cluster
        ):
            return 3
        return 2 if "nozzle" in owners else 1
    return 0


def _sources(cluster: list[Candidate]) -> list[Source]:
    seen, out = set(), []
    for cand in sorted(cluster, key=lambda c: -c.score):
        key = (cand.source.document, cand.source.page, cand.source.bbox, cand.source.cell)
        if key not in seen:
            seen.add(key)
            out.append(cand.source)
    return out


def _describe(cluster: list[Candidate]) -> str:
    docs = ", ".join(sorted({c.source.document for c in cluster}))
    unit = cluster[0].unit or ""
    return f"{cluster[0].value} {unit}".strip() + f" ({docs})"


def resolve(path: str, cands: list[Candidate]) -> tuple[Value, Finding | None]:
    clusters = sorted(
        _clusters(path, cands),
        key=lambda cl: (_context_rank(path, cl), _preferred(path, cl), _strength(cl)),
    )
    clusters.reverse()
    best = clusters[0]
    confidence = _strength(best)
    documents = {c.source.document for c in best}
    checks = [f"sources agree: {len(documents)}"]
    finding = None
    if len(clusters) > 1:
        rival = clusters[1]
        # An older document that says otherwise tells what changed, not that the reading is
        # in doubt: no penalty, and an info finding instead of a conflict.
        outdated = all(c.superseded for c in rival) and not any(c.superseded for c in best)
        if _context_rank(path, rival) == _context_rank(path, best) and not outdated:
            confidence *= 1 - CONFLICT_PENALTY * _strength(rival)
        checks.append(f"{'changed since' if outdated else 'conflict'}: {_describe(rival)}")
        finding = Finding(
            path=path,
            severity="info" if outdated else "conflict",
            message=f"{path}: {_describe(best)} vs {_describe(rival)}"
            + (" (older document)" if outdated else ""),
            sources=_sources(best) + _sources(rival),
        )
    value = Value(
        value=best[0].value,
        unit=best[0].unit,
        confidence=round(confidence, 3),
        sources=_sources(best),
        checks=checks,
    )
    return value, finding


def explain(path: str, cands: list[Candidate]) -> list[dict]:
    """The clusters `resolve` weighed for `path`, winner first, with why each other one lost."""
    clusters = sorted(
        _clusters(path, cands),
        key=lambda cl: (_context_rank(path, cl), _preferred(path, cl), _strength(cl)),
    )
    clusters.reverse()
    best = clusters[0]
    out = []
    for i, cluster in enumerate(clusters):
        reason = "kept"
        if i:
            beaten_by_doc = _preferred(path, best) and not _preferred(path, cluster)
            reason = "non-preferred document" if beaten_by_doc else "weaker agreement"
        out.append(
            {
                "value": cluster[0].value,
                "unit": cluster[0].unit,
                "strength": round(_strength(cluster), 3),
                "reason": reason,
                "readings": [
                    {
                        "document": c.source.document,
                        "page": c.source.page,
                        "origin": c.origin,
                        "score": round(c.score, 3),
                        "raw_text": c.source.raw_text,
                    }
                    for c in cluster
                ],
            }
        )
    return out


def trace(eq: Equipment, candidates: list[Candidate]) -> list[dict]:
    """One record per field: final value, and the candidates behind it or what filled it."""
    by_path: dict[str, list[Candidate]] = defaultdict(list)
    for cand in candidates:
        by_path[cand.path].append(cand)
    records = []
    for path, value in iter_values(eq):
        if not value.known and path not in by_path:
            continue
        first = value.sources[0] if value.sources else None
        records.append(
            {
                "path": path,
                "value": value.value,
                "unit": value.unit,
                "confidence": value.confidence,
                "method": first.method if first else None,
                "checks": value.checks,
                "filled_by": first.raw_text if first and path not in by_path else None,
                "clusters": explain(path, by_path[path]) if path in by_path else [],
            }
        )
    return records


def _derived(value: float | str | None, unit: str | None, inputs: list[Value], note: str) -> Value:
    confidence = min((v.confidence for v in inputs), default=DEFAULT_CONFIDENCE)
    source = Source(document="(derived)", raw_text=note, method="derived")
    evidence = [s for v in inputs for s in v.sources if not s.document.startswith("(")]
    if evidence:
        source = evidence[0].model_copy(
            deep=True,
            update={
                "method": "derived",
                "raw_text": f"{note}; input: {evidence[0].raw_text}",
                "reference": None,
                "original_value": None,
                "original_unit": None,
            },
        )
    return Value(
        value=value,
        unit=unit,
        confidence=round(confidence * DERIVED_FACTOR, 3),
        sources=[source, *evidence],
        checks=[f"derived: {note}"],
    )


def _default(value: float | str, unit: str | None, note: str) -> Value:
    source = Source(document="(default)", raw_text=note, method="default")
    return Value(value=value, unit=unit, confidence=DEFAULT_CONFIDENCE, sources=[source])


def _fill(eq: Equipment, path: str, value: Value) -> None:
    current = get_value(eq, path)
    if current is None or not current.known:
        set_value(eq, path, value)


def _derive_type(eq: Equipment) -> None:
    """Saddles only carry horizontal vessels, so a read saddle support settles the type."""
    if eq.support.kind.value == "saddles":
        note = "saddle support"
        if eq.equipment_type.review == "draft" and eq.equipment_type.value != HORIZONTAL_VESSEL:
            eq.equipment_type = _derived(HORIZONTAL_VESSEL, None, [eq.support.kind], note)
    elif (
        eq.support.kind.value in {"legs", "skirt"}
        and eq.equipment_type.value == HORIZONTAL_VESSEL
        and eq.equipment_type.review == "draft"
        and eq.support.kind.sources
        and eq.support.kind.sources[0].component in {"legs", "skirt"}
    ):
        eq.equipment_type = _derived("vertical_vessel", None, [eq.support.kind], "vertical support")
    _fill(eq, "equipment_type", _default(DEFAULT_EQUIPMENT_TYPE, None, "no type keyword found"))


def _derive_support(eq: Equipment) -> None:
    if not eq.horizontal:
        _fill(eq, "support.height", _default(DEFAULT_SUPPORT_HEIGHT_MM, "mm", "not found"))
        _fill(eq, "support.kind", _default("skirt", None, "not found"))
        if eq.support.kind.value != "legs":
            eq.support.orientation = Value()  # how legs project: nothing to say for a skirt
        else:
            note = "not read: legs on the diagonals"
            _fill(eq, "support.orientation", _default(DEFAULT_LEG_ANGLE_DEG, "deg", note))
        return
    eq.support.orientation = Value()
    _fill(eq, "support.kind", _default("saddles", None, "horizontal vessel"))
    diameter, thickness = eq.shell.inner_diameter.number, eq.shell.thickness.number
    if diameter is not None and thickness is not None:
        height = round(diameter / 2 + thickness + DEFAULT_SADDLE_CLEARANCE_MM, 1)
        note = f"axis = OD/2 + {DEFAULT_SADDLE_CLEARANCE_MM:g}"
        _fill(eq, "support.height", _default(height, "mm", note))
    length = eq.shell.tangent_length.number
    if length is not None:
        spacing = round(length * DEFAULT_SADDLE_SPACING_RATIO, 1)
        note = f"{DEFAULT_SADDLE_SPACING_RATIO} x TL-TL"
        _fill(eq, "support.spacing", _default(spacing, "mm", note))


def _projections_to_axis(eq: Equipment) -> None:
    """Projections the table measures from the shell face (a nozzle `LENGTH`) become the schema's
    distance from the vessel axis, adding the shell outer radius; the read value stays in the
    source."""
    diameter, thickness = eq.shell.inner_diameter.number, eq.shell.thickness.number
    if diameter is None or thickness is None:
        return
    outer = diameter / 2 + thickness
    for nozzle in eq.nozzles:
        value = nozzle.projection
        source = value.sources[0] if value.sources else None
        if value.number is None or source is None or source.reference != "shell_face":
            continue
        # A copy: the reading's source is shared with its candidate, which may be reconciled again.
        value.sources[0] = source = source.model_copy()
        source.original_value, source.original_unit = value.number, value.unit
        source.reference = "axis"
        value.value = round(value.number + outer, 1)
        value.checks.append(f"from the shell face: + outer radius {outer:g} mm")


def _plan_offsets_to_mm(eq: Equipment) -> None:
    """Head nozzle offsets measured in a plan view are shares of the vessel radius there: the
    plan circle is the shell, so the shell outer radius sets their scale."""
    diameter, thickness = eq.shell.inner_diameter.number, eq.shell.thickness.number
    if diameter is None or thickness is None:
        return
    outer = diameter / 2 + thickness
    for nozzle in eq.nozzles:
        value = nozzle.offset
        source = value.sources[0] if value.sources else None
        if value.number is None or source is None or source.reference != "plan_radius":
            continue
        value.sources[0] = source = source.model_copy()
        source.original_value, source.original_unit = value.number, "vessel radius"
        source.reference = "axis"
        value.value, value.unit = float(round(value.number * outer)), "mm"
        value.checks.append(f"plan share x shell outer radius {outer:g} mm")


def _keep_cover_flange(eq: Equipment) -> None:
    """A body flange diameter belongs to a flat cover and stands out of the shell; a reading
    on any other top head is the flange of something else."""
    head = find_head(eq, "top")
    if head is None or head.flange_diameter.number is None:
        return
    diameter, thickness = eq.shell.inner_diameter.number, eq.shell.thickness.number
    outside = (diameter or 0.0) + 2 * (thickness or 0.0)
    if head.kind.value != "flat" or head.flange_diameter.number <= outside:
        head.flange_diameter = Value()


def _roof_sphere(radius: float, diameter: float) -> bool:
    """A dome roof's sphere is about as wide as the tank: a smaller radius is a detail's."""
    return CROWN_SHARE[0] * diameter <= radius <= CROWN_SHARE[1] * diameter


def _course_thickness(eq: Equipment) -> Value | None:
    """The thickness most of the shell is built with, when its courses are read."""
    lengths: dict[float, float] = defaultdict(float)
    inputs = []
    for course in eq.shell.courses:
        if course.thickness.number is not None and course.length.number is not None:
            lengths[course.thickness.number] += course.length.number
            inputs.append(course.thickness)
    if not lengths:
        return None
    thickness = max(lengths, key=lambda t: lengths[t])
    return _derived(thickness, "mm", inputs, "shell courses: thickness of most of the length")


def _course_diameters(eq: Equipment) -> tuple[Value, Value] | None:
    """Inside diameters at the bottom and top tangent lines of a shell of several diameters."""
    courses = eq.shell.courses
    if not courses or any(c.inner_diameter.number is None for c in courses):
        return None
    last = courses[-1]
    top = last.top_inner_diameter if last.top_inner_diameter.known else last.inner_diameter
    return courses[0].inner_diameter, top


def _main_diameter_from_courses(eq: Equipment) -> None:
    """A shell of several diameters: its main inside diameter is the longest section's, the
    same in every revision (a read `I.D. 2600` of the short bottom section, or a ring's
    `I.D. 2846`, is not the shell's); the reading it replaces is reported."""
    courses = [c for c in eq.shell.courses if c.inner_diameter.number and c.length.number]
    if not courses or len(courses) != len(eq.shell.courses):
        return
    read = eq.shell.inner_diameter
    longest = max(courses, key=lambda c: c.length.number)
    if read.number and _agree(read.number, longest.inner_diameter.number):
        return
    note = "the longest shell section's inside diameter"
    eq.shell.inner_diameter = _derived(
        longest.inner_diameter.number, "mm", [longest.inner_diameter], note
    )
    if read.number:
        eq.findings.append(
            Finding(
                path="shell.inner_diameter",
                severity="conflict",
                message=f"shell.inner_diameter: {read.number:g} mm read is not the main "
                f"(longest) section's; {longest.inner_diameter.number:g} mm used",
                sources=read.sources,
            )
        )


def _derive(eq: Equipment) -> None:
    _derive_type(eq)
    _main_diameter_from_courses(eq)
    if (from_courses := _course_thickness(eq)) is not None:
        _fill(eq, "shell.thickness", from_courses)
    _fill(eq, "shell.thickness", _default(DEFAULT_SHELL_THICKNESS_MM, "mm", "not found"))
    _fill(eq, "shell.inner_diameter", _default(PLACEHOLDER_INNER_DIAMETER_MM, "mm", "placeholder"))
    _fill(eq, "shell.tangent_length", _default(PLACEHOLDER_TANGENT_LENGTH_MM, "mm", "placeholder"))
    _derive_support(eq)
    if eq.design.material.known:  # a course without its own grade is of the shell material
        for number, course in enumerate(eq.shell.courses, start=1):
            if not course.material.known:
                note = "course material not stated: shell material"
                derived = _derived(eq.design.material.value, None, [eq.design.material], note)
                _fill(eq, f"shell.courses.{number}.material", derived)
    ends = _course_diameters(eq)  # a shell of several diameters: each head closes its own
    for position in ("top", "bottom"):
        diameter = eq.shell.inner_diameter
        if ends:
            diameter = ends[0] if position == "bottom" else ends[1]
        head = find_head(eq, position)
        crown = head.crown_radius if head else Value()
        if crown.number and diameter.number and not _roof_sphere(crown.number, diameter.number):
            head.crown_radius = crown = Value()  # a detail's radius, not the roof's
        if crown.number:
            note = "a roof sphere radius is written: dome roof"
            _fill(eq, f"heads.{position}.kind", _derived("dome", None, [crown], note))
        tank = eq.equipment_type.value == TANK
        kind, note = (
            (TANK_HEAD_KINDS[position], "not found: tank cone roof 1:16 / flat bottom")
            if tank
            else (DEFAULT_HEAD_KIND, "not found")
        )
        _fill(eq, f"heads.{position}.kind", _default(kind, None, note))
        head = find_head(eq, position)
        if head.kind.value == "dome" and crown.number and diameter.number:
            rise = crown.number - math.sqrt(crown.number**2 - (diameter.number / 2) ** 2)
            note = "dome roof: rise of a sphere of the crown radius over the shell"
            rise_value = _derived(round(rise, 1), "mm", [crown, diameter], note)
            _fill(eq, f"heads.{position}.depth", rise_value)
        ratio = HEAD_DEPTH_RATIO.get(str(head.kind.value), HEAD_DEPTH_RATIO[DEFAULT_HEAD_KIND])
        if tank and head.kind.value == "conical":
            ratio = TANK_CONE_ROOF_RATIO
        if diameter.number is not None:
            note = f"{head.kind.value}: depth = {ratio} x ID"
            depth = round(diameter.number * ratio, 1)
            _fill(eq, f"heads.{position}.depth", _derived(depth, "mm", [head.kind, diameter], note))
    eq.heads.sort(key=lambda h: h.position != "top")
    _keep_cover_flange(eq)
    _nozzles_to_base(eq)
    _projections_to_axis(eq)
    _plan_offsets_to_mm(eq)
    _derive_nozzles(eq)


def _nozzles_to_base(eq: Equipment) -> None:
    """Move nozzle elevations the drawing measured from the bottom tangent line to the schema's
    base datum, once, so the shell/head split and the geometry use one frame. On a horizontal
    vessel the elevation axis already starts at the first tangent line: nothing to move."""
    for nozzle in eq.nozzles:
        _normalize_elevation(eq, nozzle.elevation)


def _tangent_lines(eq: Equipment) -> tuple[float, float] | None:
    """Positions of the two tangent lines on the nozzle `elevation` axis (Z, or X if horizontal)."""
    length = eq.shell.tangent_length.number
    start = 0.0 if eq.horizontal else eq.support.height.number
    if start is None or length is None:
        return None
    return start, start + length


def _read_projection(nozzle: Nozzle) -> float | None:
    value = nozzle.projection
    if value.number is None or not value.sources or value.sources[0].method == "default":
        return None
    return value.number


def _axial_standouts(eq: Equipment, radius_out: float | None) -> bool:
    """The schedule measures standouts from the vessel axis: most read standouts reach past
    the shell (a standout from the shell face is a few hundred mm)."""
    if eq.horizontal or radius_out is None:
        return False
    read = [p for n in eq.nozzles if (p := _read_projection(n)) is not None]
    return len(read) >= MIN_STANDOUTS and sum(p > radius_out for p in read) > len(read) / 2


def _standout_from_tangent(eq: Equipment, nozzle: Nozzle, axial: bool) -> bool:
    """A standout shorter than the shell radius in a schedule measured from the axis cannot
    belong to a shell nozzle: it is a head nozzle, measured from the tangent line. With no
    elevation drawn it is on the top head (bottom head nozzles are dimensioned in the skirt)."""
    projection = _read_projection(nozzle)
    radius_out = (eq.shell.inner_diameter.number or 0) / 2 + (eq.shell.thickness.number or 0)
    return axial and projection is not None and projection < radius_out


def _face_past_head(nozzle: Nozzle, tls: tuple[float, float]) -> Value | None:
    """A horizontal vessel's head nozzle drawn past a tangent line, with its standout from that
    line: its face stands the standout beyond it, along the axis."""
    projection = _read_projection(nozzle)
    where = nozzle.location.value
    if (
        projection is None
        or where not in ("top_head", "bottom_head")
        or not _was_read(nozzle.location)
    ):
        return None
    top = where == "top_head"
    face = tls[1] + projection if top else tls[0] - projection
    side, sign = ("right", "+") if top else ("left", "-")
    note = f"{side} head nozzle: its tangent line {sign} standout"
    return _derived(round(face, 1), "mm", [nozzle.projection, nozzle.location], note)


def _through_skirt(eq: Equipment, nozzle: Nozzle, bottom_tl: float, radius_out: float) -> bool:
    """A bottom head nozzle below its head, on a skirt, whose read standout reaches past the
    shell: the pipe cannot go on down inside the skirt, so it turns out level through it."""
    if eq.horizontal or eq.support.kind.value != "skirt":
        return False
    head = find_head(eq, "bottom")
    depth = head.depth.number if head and head.depth.number is not None else 0.0
    projection, elevation = _read_projection(nozzle), nozzle.elevation.number
    return (
        projection is not None
        and elevation is not None
        and projection > radius_out
        and elevation < bottom_tl - depth
    )


def _was_read(value: Value) -> bool:
    return value.known and bool(value.sources) and value.sources[0].method != "default"


def _carrier(eq: Equipment, nozzle: Nozzle) -> Nozzle | None:
    """The gooseneck a top head nozzle stands on (a vent on its level run): a side outlet of
    the top head drawn in the nozzle's direction, with the nozzle's face above its run."""
    face = nozzle.elevation.number
    if face is None or nozzle.location.value != "top_head" or not _was_read(nozzle.orientation):
        return None
    for other in eq.nozzles:
        run = other.elevation.number
        if other is nozzle or other.location.value != "top_head" or run is None:
            continue
        if other.outlet.value != "side" or not _was_read(other.orientation):
            continue
        gap = abs((other.orientation.number - nozzle.orientation.number + 180) % 360 - 180)
        if gap <= SAME_DIRECTION_DEG and face > run:
            return other
    return None


def _drawn_sides(eq: Equipment) -> dict[str, float]:
    """Plan angle of the side each nozzle is drawn on, for nozzles whose orientation is not
    stated: an elevation view of a vertical vessel is seen looking North, so a nozzle labelled
    right of the vessel is on the East (90 deg) and one labelled left on the West (270 deg).
    The labels of one page split in two columns at the widest gap, the vessel between them."""
    if eq.horizontal:
        return {}
    labels: dict[tuple[str, int | None], list[tuple[float, str]]] = defaultdict(list)
    for nozzle in eq.nozzles:
        if nozzle.orientation.known or not nozzle.elevation.sources:
            continue
        source = nozzle.elevation.sources[0]
        if source.bbox is None or source.method not in {"pdf_text", "ocr", "vector"}:
            continue
        x = (source.bbox[0] + source.bbox[2]) / 2
        labels[source.document, source.page].append((x, nozzle.mark))
    sides: dict[str, float] = {}
    for found in labels.values():
        found.sort()
        at = _side_split([x for x, _mark in found])
        if at is None:
            continue
        sides.update({mark: WEST_DEG for _x, mark in found[:at]})
        sides.update({mark: EAST_DEG for _x, mark in found[at:]})
    return sides


def _side_split(xs: list[float]) -> int | None:
    """Where sorted label positions split into a left and a right column: at the widest gap,
    with at least two labels on each side and each column narrower than the gap. A lone
    label far away (a detail elsewhere on the sheet) is no side of the vessel."""
    for gap, at in sorted(((xs[i] - xs[i - 1], i) for i in range(1, len(xs))), reverse=True):
        left, right = xs[:at], xs[at:]
        if gap < MIN_SIDE_GAP_PT:
            return None
        if min(len(left), len(right)) < MIN_SIDE_LABELS:
            continue
        if max(left[-1] - left[0], right[-1] - right[0]) < gap:
            return at
    return None


def _derive_nozzles(eq: Equipment) -> None:
    tls = _tangent_lines(eq)
    radius_out = None
    if eq.shell.inner_diameter.number is not None and eq.shell.thickness.number is not None:
        radius_out = eq.shell.inner_diameter.number / 2 + eq.shell.thickness.number
    head_nozzles = {"top_head": 0, "bottom_head": 0}
    axial = _axial_standouts(eq, radius_out)
    drawn_side = _drawn_sides(eq)
    for nozzle in eq.nozzles:
        base = f"nozzles.{nozzle.mark}"
        if nozzle.state.value == "deleted":
            for field_name in type(nozzle).model_fields:
                if field_name not in {"mark", "state", "kind"}:
                    setattr(nozzle, field_name, Value())
            continue
        if nozzle.kind.value == "surface_sensor":
            continue
        if nozzle.state.value == "hold":
            for field_name in type(nozzle).model_fields:
                value = getattr(nozzle, field_name)
                if isinstance(value, Value) and value.review == "draft":
                    value.confidence = min(value.confidence, 0.6)
        _normalize_elevation(eq, nozzle.elevation)
        if nozzle.elevation.number is None and tls and _standout_from_tangent(eq, nozzle, axial):
            _fill(
                eq,
                f"{base}.elevation",
                _derived(
                    round(tls[1] + nozzle.projection.number, 1),
                    "mm",
                    [nozzle.projection, eq.shell.tangent_length, eq.support.height],
                    "top head nozzle: top T.L. + standout",
                ),
            )
        if nozzle.elevation.number is None and tls and eq.horizontal:
            _fill(eq, f"{base}.elevation", _face_past_head(nozzle, tls) or Value())
        elevation = nozzle.elevation.number
        if not nozzle.location.known:
            if tls and elevation is not None:
                where = (
                    "top_head"
                    if elevation > tls[1]
                    else "bottom_head"
                    if elevation < tls[0]
                    else "shell"
                )
                note = "elevation vs tangent lines"
                _fill(eq, f"{base}.location", _derived(where, None, [nozzle.elevation], note))
            else:
                _fill(eq, f"{base}.location", _default("shell", None, "no elevation"))
        location = nozzle.location.value
        if location == "shell" and elevation is None and tls:
            # Never a silent drop (#65): a shell nozzle without an elevation sits at half
            # the TL-TL as a flagged placeholder the engineer corrects in review.
            mid = round((tls[0] + tls[1]) / 2, 1)
            _fill(eq, f"{base}.elevation", _default(mid, "mm", "no elevation read: half the shell"))
        if location == "shell" and radius_out is not None:
            projection = round(radius_out + DEFAULT_PROJECTION_OUTSIDE_MM, 1)
            _fill(eq, f"{base}.projection", _default(projection, "mm", "shell OD/2 + 200"))
        carrier = _carrier(eq, nozzle) if location in head_nozzles else None
        if carrier is not None and carrier.projection.number is not None:
            inputs = [carrier.projection, carrier.orientation, nozzle.orientation]
            note = f"stands on {carrier.mark}'s level run (same direction, face beyond it): mid-run"
            offset = _derived(round(carrier.projection.number / 2), "mm", inputs, note)
            offset.confidence = min(offset.confidence, MID_RUN_CONFIDENCE)  # where along: a guess
            _fill(eq, f"{base}.offset", offset)
        if location in head_nozzles:
            # First nozzle of a head on the axis, the rest spread out so they do not overlap.
            first = head_nozzles[location] == 0
            offset = 0.0 if first else round(radius_out or 0.0) * HEAD_NOZZLE_OFFSET_RATIO
            head_nozzles[location] += 1
            _fill(eq, f"{base}.offset", _default(offset, "mm", "head nozzle position not found"))
            if tls:
                _clear_of_head(eq, nozzle, tls)
        if (
            location == "bottom_head"
            and tls
            and radius_out is not None
            and _through_skirt(eq, nozzle, tls[0], radius_out)
        ):
            inputs = [nozzle.projection, nozzle.elevation, eq.support.kind]
            note = "below its head on a skirt, reaching past the shell: out through the skirt"
            _fill(eq, f"{base}.outlet", _derived("side", None, inputs, note))
        side = drawn_side.get(nozzle.mark)
        if side is not None:
            note = "not stated: side it is drawn on in the elevation view"
            _fill(eq, f"{base}.orientation", _default(side, "deg", note))
        _fill(eq, f"{base}.orientation", _default(0.0, "deg", "not found"))
    if radius_out is not None:
        _spread_default_orientations(eq, radius_out)
    eq.nozzles.sort(key=lambda n: (len(n.mark), n.mark))


def _head_shape(eq: Equipment, top: bool) -> tuple[str, float, float] | None:
    """(kind, outer radius, outer depth) of a head, as the geometry draws it."""
    head = find_head(eq, "top" if top else "bottom")
    ends = _course_diameters(eq)
    diameter = (ends[1] if top else ends[0]) if ends else eq.shell.inner_diameter
    if head is None or head.depth.number is None or diameter.number is None:
        return None
    wall = (head.thickness.number if head.thickness.known else eq.shell.thickness.number) or 0.0
    return str(head.kind.value), diameter.number / 2 + wall, head.depth.number + wall


def _head_height(kind: str, radius: float, depth: float, offset: float) -> float:
    """How far a head's outer surface stands out of its tangent line at `offset` from the axis
    (the outline the geometry revolves: a sphere for a dome, a cone, else an ellipse)."""
    if offset >= radius or depth <= 0:
        return 0.0
    if kind == "dome":
        sphere = (radius**2 + depth**2) / (2 * depth)
        return depth - sphere + math.sqrt(sphere**2 - offset**2)
    if kind == "conical":
        return depth * (1 - offset / radius)
    return depth * math.sqrt(1 - (offset / radius) ** 2)


def _offset_at_height(kind: str, radius: float, depth: float, height: float) -> float:
    """Distance from the axis where a head's outer surface stands `height` out of its tangent
    line (0 < height < depth): the inverse of `_head_height`."""
    if kind == "dome":
        sphere = (radius**2 + depth**2) / (2 * depth)
        return math.sqrt(sphere**2 - (sphere - depth + height) ** 2)
    if kind == "conical":
        return radius * (1 - height / depth)
    return radius * math.sqrt(1 - (height / depth) ** 2)


def _clear_of_head(eq: Equipment, nozzle: Nozzle, tls: tuple[float, float]) -> None:
    """A head nozzle whose read face would lie inside the head at its guessed offset (a roof
    nozzle written `23135` on a dome rising to 24200 at its centre) stands where the head's
    surface is a standout below its face."""
    if not _was_read(nozzle.elevation) or _was_read(nozzle.offset):
        return
    top = nozzle.location.value == "top_head"
    shape = _head_shape(eq, top)
    if shape is None:
        return
    kind, radius, depth = shape
    face = nozzle.elevation.number - tls[1] if top else tls[0] - nozzle.elevation.number
    guessed = _head_height(kind, radius, depth, nozzle.offset.number or 0.0)
    height = face - HEAD_FACE_STANDOUT_MM
    if face >= guessed + MIN_HEAD_STANDOUT_MM or not 0 < height < depth:
        return
    head = find_head(eq, "top" if top else "bottom")
    note = "its face would be inside the head: where the head stands a standout below the face"
    at = round(_offset_at_height(kind, radius, depth, height))
    offset = _derived(at, "mm", [nozzle.elevation, head.depth], note)
    offset.confidence = min(offset.confidence, MID_RUN_CONFIDENCE)  # how far out: a guess
    nozzle.offset = offset


def _flange_radius(nozzle: Nozzle) -> float:
    return (FLANGE_OD_RATIO * (nozzle.size_dn.number or FALLBACK_DN) + FLANGE_OD_ADD_MM) / 2


def _clash(a: Nozzle, angle: float, b: Nozzle, radius_out: float) -> bool:
    """Two shell nozzles closer at the shell than their flanges are wide."""
    turn = abs((angle - b.orientation.number + 180) % 360 - 180)
    arc = radius_out * math.radians(turn)
    gap = abs(a.elevation.number - b.elevation.number)
    return math.hypot(arc, gap) < _flange_radius(a) + _flange_radius(b) + CLEAR_MM


def _spread_default_orientations(eq: Equipment, radius_out: float) -> None:
    """A defaulted orientation (the side a nozzle is drawn on, or 0) is a guess, but two
    nozzles at one guessed spot would be drawn inside each other: turn each guessed one, in
    steps from its guess, to the first angle clear of the nozzles already placed."""
    shell = [
        n
        for n in eq.nozzles
        if n.location.value == "shell"
        and _was_read(n.elevation)
        and n.orientation.number is not None
        and n.state.value != "deleted"
    ]
    placed = [n for n in shell if _was_read(n.orientation)]
    guessed = [n for n in shell if not _was_read(n.orientation)]
    # The largest keep their guess: a manhole stays on its side, instruments move around it.
    guessed.sort(key=lambda n: -(n.size_dn.number or 0.0))
    for nozzle in guessed:
        guess = nozzle.orientation.number
        turns = [k * SPREAD_STEP_DEG * sign for k in range(SPREAD_STEPS + 1) for sign in (1, -1)]
        angle = next(
            (
                (guess + turn) % 360
                for turn in turns
                if not any(_clash(nozzle, (guess + turn) % 360, o, radius_out) for o in placed)
            ),
            guess,
        )
        if angle != guess:
            note = f"{nozzle.orientation.sources[0].raw_text}; turned to clear the nozzles there"
            nozzle.orientation = _default(round(angle, 1), "deg", note)
        placed.append(nozzle)


def _normalize_elevation(eq: Equipment, value: Value) -> None:
    if not value.known or value.review != "draft" or not value.sources:
        return
    source = value.sources[0]
    if source.datum == "bottom_tl" and source.reference is None:
        source.reference = "bottom_tangent"
    if source.reference not in {"tangent", "bottom_tangent", "top_tangent"}:
        return
    printed = source.original_value if source.original_value is not None else value.number
    if not isinstance(printed, int | float):
        return
    offset = 0.0 if eq.horizontal else eq.support.height.number
    if offset is None:
        value.confidence = min(value.confidence, DEFAULT_CONFIDENCE)
        return
    if source.reference == "top_tangent":
        offset += eq.shell.tangent_length.number or 0.0
    for evidence in value.sources:
        if evidence.reference == source.reference and evidence.original_value is None:
            evidence.original_value = printed
            evidence.original_unit = value.unit
    value.value = printed + offset
    if (
        not eq.horizontal
        and eq.support.height.sources
        and eq.support.height.sources[0].method == "default"
    ):
        value.confidence = min(value.confidence, eq.support.height.confidence)
    value.checks = [
        check for check in value.checks if not check.startswith("reference conversion:")
    ]
    value.checks.append(
        f"reference conversion: {source.reference} -> canonical, offset {offset:g} mm"
    )


def _check(eq: Equipment, value: Value, path: str, ok: bool, name: str, message: str) -> None:
    was_failed = f"fail: {name}" in value.checks
    value.checks = [c for c in value.checks if c not in {f"ok: {name}", f"fail: {name}"}]
    if ok:
        value.checks.append(f"ok: {name}")
        return
    value.checks.append(f"fail: {name}")
    if not was_failed:
        value.confidence = round(value.confidence * CHECK_FAIL_FACTOR, 3)
    eq.findings.append(
        Finding(path=path, severity="warning", message=message, sources=value.sources)
    )


def _check_courses(eq: Equipment) -> None:
    """Courses stack along their whole part: their lengths add up to the TL-TL (shell) or to
    the support height (skirt), less the heads' straight flanges (shell) or the joint of the
    skirt on its head below the tangent line. If not, a course was missed or misread: every
    course length loses confidence and one warning says by how much."""
    for group, total, name, short in (
        ("shell", eq.shell.tangent_length, "TL-TL", COURSES_SHORT_OF_TL),
        ("support", eq.support.height, "skirt height", SKIRT_SHORT_OF_HEIGHT),
    ):
        lengths = [course.length for course in getattr(eq, group).courses]
        if not lengths or total.number is None or any(v.number is None for v in lengths):
            continue
        summed = sum(v.number for v in lengths)
        check = f"courses add up to the {name}"
        ok = _agree(summed, total.number) or (total.number * (1 - short) <= summed <= total.number)
        for value in lengths:
            was_failed = f"fail: {check}" in value.checks
            value.checks = [c for c in value.checks if not c.endswith(check)]
            value.checks.append(f"{'ok' if ok else 'fail'}: {check}")
            if not ok and not was_failed:
                value.confidence = round(value.confidence * CHECK_FAIL_FACTOR, 3)
        if not ok:
            message = f"{group} courses add up to {summed:g} mm, the {name} is {total.number:g} mm"
            eq.findings.append(
                Finding(
                    path=f"{group}.courses.1.length",
                    severity="warning",
                    message=message,
                    sources=[s for v in lengths for s in v.sources],
                )
            )


def _run_checks(eq: Equipment) -> None:
    _check_courses(eq)
    tls = _tangent_lines(eq)
    for nozzle in eq.nozzles:
        path = f"nozzles.{nozzle.mark}"
        size = nozzle.size_dn.number
        if size is not None and nozzle.size_dn.sources[0].method != "default":
            ok = size in STANDARD_DN
            _check(
                eq,
                nozzle.size_dn,
                f"{path}.size_dn",
                ok,
                "standard DN",
                f"DN{size} is not standard",
            )
        elevation = nozzle.elevation.number
        if tls and elevation is not None and nozzle.location.value == "shell":
            ok = tls[0] <= elevation <= tls[1]
            msg = f"{nozzle.mark} at {elevation} mm is outside the shell ({tls[0]}-{tls[1]} mm)"
            _check(eq, nozzle.elevation, f"{path}.elevation", ok, "inside shell", msg)
    empty, operating, test = (eq.weights.empty, eq.weights.operating, eq.weights.test)
    if empty.number is not None and operating.number is not None:
        ok = empty.number < operating.number
        msg = "empty weight is not below operating weight"
        _check(eq, operating, "weights.operating", ok, "empty < operating", msg)
    if empty.number is not None and test.number is not None:
        ok = empty.number < test.number
        _check(
            eq, test, "weights.test", ok, "empty < test", "empty weight is not below test weight"
        )


def refresh_derived(eq: Equipment) -> Equipment:
    """Recompute automatic dependants after an engineer changes their inputs."""
    paths = ["support.height", "support.spacing"]
    paths += [f"heads.{h.position}.depth" for h in eq.heads]
    paths += [f"shell.courses.{n}.material" for n in range(1, len(eq.shell.courses) + 1)]
    paths += [
        f"nozzles.{n.mark}.{field}"
        for n in eq.nozzles
        for field in ("location", "projection", "offset", "outlet")
    ]
    for path in paths:
        value = get_value(eq, path)
        if (
            value
            and value.review == "draft"
            and value.sources
            and value.sources[0].method in {"derived", "default"}
        ):
            set_value(eq, path, Value())
    checked = {
        *(f"nozzles.{n.mark}.{field}" for n in eq.nozzles for field in ("size_dn", "elevation")),
        "weights.operating",
        "weights.test",
        "shell.courses.1.length",
        "support.courses.1.length",
    }
    eq.findings = [f for f in eq.findings if f.severity != "warning" or f.path not in checked]
    if eq.mechanical:
        _derive_package(eq)
    else:
        _derive(eq)
    _run_checks(eq)
    return eq


def _derive_package(eq: Equipment) -> None:
    """Envelope of a machine package: what the drawing gave, flagged defaults for the rest."""
    length = eq.package.length
    if length.number is not None and not eq.package.width.known:
        width = round(length.number * PACKAGE_WIDTH_RATIO, 1)
        note = f"{PACKAGE_WIDTH_RATIO} x package length"
        _fill(eq, "package.width", _derived(width, "mm", [length], note))
    defaults = DEFAULT_PACKAGE_MM.get(str(eq.equipment_type.value), DEFAULT_PACKAGE_MM["pump"])
    for field, value in defaults.items():
        _fill(eq, f"package.{field}", _default(value, "mm", f"typical {eq.equipment_type.value}"))
    base, height = eq.package.base_height, eq.package.height
    if eq.package.shaft_height.known or base.number is None or not height.number:
        return
    shaft = round(base.number + SHAFT_HEIGHT_RATIO * (height.number - base.number), 1)
    note = f"{SHAFT_HEIGHT_RATIO} of the height over the base"
    inputs = [base, height]
    # Terminal points are measured from the shaft line: the lowest one is still on the package.
    lowest = min((n.z for n in eq.nozzles if n.z.number is not None), key=lambda v: v.number,
                 default=None)  # fmt: skip
    if lowest is not None and -lowest.number + TERMINAL_CLEARANCE_MM > shaft:
        shaft = -lowest.number + TERMINAL_CLEARANCE_MM
        note = (
            f"lowest terminal point {lowest.number:g} below the shaft + {TERMINAL_CLEARANCE_MM:g}"
        )
        inputs = [lowest]
    _fill(eq, "package.shaft_height", _derived(shaft, "mm", inputs, note))


def _to_base(eq: Equipment, cand: Candidate) -> Candidate:
    """An elevation reading moved to the schema origin, from where its source says it was
    measured."""
    value = Value(value=cand.value, unit=cand.unit, sources=[cand.source.model_copy(deep=True)])
    _normalize_elevation(eq, value)
    return replace(cand, value=value.value, source=value.sources[0])


def _unframed(cand: Candidate) -> bool:
    return cand.source.reference is None and cand.source.datum is None


def _infer_frames(
    eq: Equipment, elevations: dict[str, list[Candidate]]
) -> dict[tuple[str, int | None], str]:
    """Move the elevations of a page that does not say what they are measured from (a data
    sheet sketch with `EL.+0.00` on the tangent line but no `T.L.` word, a GA whose `B.T.L.`
    is drawn as lines) to the bottom tangent line when, moved there, they match another
    document on FRAME_MATCHES nozzles and on more nozzles than as read; or, with no other
    document to match, when as read most of them would leave the vessel (below its bottom head,
    under grade) and moved nearly all land on it. Returns the check to add to the fields of
    each moved page."""
    offset = None if eq.horizontal else eq.support.height.number
    if not offset:
        return {}
    pages = {(c.source.document, c.source.page) for cs in elevations.values() for c in cs}
    inferred = {}
    for page in sorted(p for p in pages if p[1] is not None):
        as_read = moved = 0
        own_values = []
        for cands in elevations.values():
            own = [
                c.value
                for c in cands
                if _unframed(c) and (c.source.document, c.source.page) == page
            ]
            own_values += own[:1]
            others = [c.value for c in cands if not _unframed(c) and c.source.document != page[0]]
            as_read += any(_agree(v, o) for v in own for o in others)
            moved += any(_agree(v + offset, o) for v in own for o in others)
        matched = moved >= FRAME_MATCHES and moved > as_read
        if not matched and not _lands_when_moved(eq, own_values, offset):
            continue
        for path, cands in elevations.items():
            elevations[path] = [
                _to_base(eq, replace(c, source=c.source.model_copy(update={"datum": "bottom_tl"})))
                if _unframed(c) and (c.source.document, c.source.page) == page
                else c
                for c in cands
            ]
        inferred[page] = (
            f"frame inferred: {page[0]} p{page[1]} read from the bottom tangent line, where it "
            f"matches the other documents on {moved} nozzles ({as_read} as written)"
            if matched
            else f"frame inferred: {page[0]} p{page[1]} read from the bottom tangent line, "
            "where its nozzles land on the vessel (as written most would be off it)"
        )
    return inferred


def _lands_when_moved(eq: Equipment, values: list[float], offset: float) -> bool:
    """Elevations as written put most nozzles off the vessel (under its bottom head, below
    grade) and moved up by the support height nearly all on it: they were measured from the
    bottom tangent line."""
    tls = _tangent_lines(eq)
    diameter = eq.shell.inner_diameter.number
    if tls is None or diameter is None or len(values) < FRAME_MATCHES:
        return False
    head = HEAD_DEPTH_RATIO[DEFAULT_HEAD_KIND] * diameter
    low, high = tls[0] - head, tls[1] + head + HEAD_STANDOUT_ALLOWANCE_MM
    on_as_read = sum(low <= v <= high for v in values)
    on_moved = sum(low <= v + offset <= high for v in values)
    return on_as_read <= OFF_VESSEL_SHARE * len(values) and on_moved >= ON_VESSEL_SHARE * len(
        values
    )


def _assemble_mechanical(eq: Equipment, by_path: dict[str, list[Candidate]], tag: str) -> Equipment:
    """A machine package: its connections are read like nozzles, without the vessel frame."""
    for path in sorted(p for p in by_path if p.startswith("nozzles.")):
        value, finding = resolve(path, by_path[path])
        set_value(eq, path, value)
        if finding:
            eq.findings.append(finding)
    if not eq.tag.known:
        eq.tag = _default(tag, None, "from file name")
    _derive_package(eq)
    _run_checks(eq)
    return eq


def _one_course_set(by_path: dict[str, list[Candidate]]) -> None:
    """Courses come as a set: two documents dividing the shell differently (a data sheet's
    early sketch, the GA's bill of materials) cannot be merged course by course. Keep the
    preferred document's set (the GA) and drop the other's."""
    for group in ("shell", "support"):
        paths = [p for p in by_path if p.startswith(f"{group}.courses.")]
        docs = {c.doc_kind for p in paths for c in by_path[p]}
        if len(docs) < 2:
            continue
        keep = DEFAULT_DOC if DEFAULT_DOC in docs else sorted(docs)[0]
        for path in paths:
            by_path[path] = [c for c in by_path[path] if c.doc_kind == keep]
            if not by_path[path]:
                del by_path[path]


def _plausible(eq: Equipment, path: str, cand: Candidate) -> bool:
    """Readings no vessel can have: a shell plate thicker than a tenth of its diameter is a
    length or a course size read as a thickness (`3000 x 26 THK` read as 3000)."""
    diameter = eq.shell.inner_diameter.number
    if path not in THICKNESS_PATHS or not isinstance(cand.value, int | float):
        return True
    limit = MAX_THICKNESS_SHARE * diameter if diameter else MAX_THICKNESS_MM
    return 0 < cand.value <= min(limit, MAX_THICKNESS_MM)


# Characters OCR mixes up in nozzle bubbles: `N4B` read `N4E`, `N13` read `N43` or `NI3`.
OCR_CONFUSIONS = {"E": "B", "B": "E", "4": "1", "1": "4", "I": "1", "L": "1", "O": "0", "0": "O"}


def _misread_mark(mark: str, inventory: set[str]) -> str | None:
    """The one inventory mark that a mark read off a bubble becomes by one OCR confusion."""
    found = {
        mark[:i] + OCR_CONFUSIONS[c] + mark[i + 1 :]
        for i, c in enumerate(mark)
        if i and c in OCR_CONFUSIONS
    } & inventory
    return found.pop() if len(found) == 1 else None


def assemble(
    tag: str, revision: str, candidates: list[Candidate], documents: list[DocumentRef]
) -> Equipment:
    eq = Equipment(revision=revision, documents=documents)
    inventory = {
        c.path.split(".")[1]
        for c in candidates
        if c.path.startswith("nozzles.")
        and c.path.endswith((".state", ".kind", ".size_dn", ".service"))
    }
    by_path: dict[str, list[Candidate]] = defaultdict(list)
    for cand in candidates:
        if cand.path.startswith("nozzles.") and inventory:
            mark = cand.path.split(".")[1]
            known = mark if mark in inventory else _misread_mark(mark, inventory)
            if known is None:
                continue
            if known != mark:
                cand.path = cand.path.replace(f".{mark}.", f".{known}.", 1)
                cand.source.raw_text = f"{cand.source.raw_text} (bubble read {mark})"
        by_path[cand.path].append(cand)
    types = by_path.get("equipment_type")
    if types and resolve("equipment_type", types)[0].value in MECHANICAL_TYPES:
        by_path = {p: c for p, c in by_path.items() if not p.startswith(VESSEL_ONLY_PATHS)}
    _one_course_set(by_path)
    for path in sorted(p for p in by_path if not p.startswith("nozzles.")):
        cands = [c for c in by_path[path] if _plausible(eq, path, c)]
        if not cands:
            continue
        value, finding = resolve(path, cands)
        set_value(eq, path, value)
        if finding:
            eq.findings.append(finding)
    if eq.mechanical:
        return _assemble_mechanical(eq, by_path, tag)
    _derive_type(eq)
    _derive_support(eq)
    elevations = {
        p: [_to_base(eq, c) for c in cands]
        for p, cands in by_path.items()
        if p.startswith("nozzles.") and p.endswith(".elevation")
    }
    inferred = _infer_frames(eq, elevations)
    for path in sorted(p for p in by_path if p.startswith("nozzles.")):
        value, finding = resolve(path, elevations.get(path, by_path[path]))
        value.checks += dict.fromkeys(
            inferred[(s.document, s.page)]
            for s in value.sources
            if (s.document, s.page) in inferred
        )
        set_value(eq, path, value)
        if finding:
            eq.findings.append(finding)
    if not eq.tag.known:
        eq.tag = _default(tag, None, "from file name")
    eq.nozzles = [n for n in eq.nozzles if n.kind.value != "auxiliary"]
    _derive(eq)
    _run_checks(eq)
    return eq
