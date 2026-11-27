"""Nozzles placed from the elevation view, where the plan view or the callouts leave them out.

The elevation view of a vertical vessel looks North (as `reconcile._drawn_sides` assumes): a
nozzle drawn in profile right of the vessel stands at 90 deg, one on the left at 270 deg. Its
flange face is a short vertical line at the nozzle's elevation, `projection` from the axis. The
support dimension (base to bottom T.L.) gives the view's scale and where the T.L. lies, and the
legs or skirt standing on that base give the axis.

- A nozzle with a written elevation and no plan angle gets the side its flange is drawn on.
- A mark the plan writes at two angles, one on a side and one on the axis line (a typo in a
  stack), takes the axis one when the elevation view draws it on the axis.
- A nozzle with a plan angle of 90 or 270 deg and no written elevation gets the height of a
  flange drawn on that side that no labelled nozzle explains. When several such nozzles share
  a side, which is which is not on the drawing: the lower mark is placed higher, as the
  drawing's labelled pairs (`L3` over `L4`) are, and the reading goes to review.
"""

from __future__ import annotations

from dataclasses import dataclass

from ga2model.extract.candidates import Candidate
from ga2model.extract.dims import _leg_lines, _mark_positions, _support_below_tl, find_dimensions
from ga2model.extract.vocab import TANGENT_MARKS
from ga2model.ingest import Page, Segment
from ga2model.schema import Source

SIDES = {90.0: 1, 270.0: -1}  # plan angle -> side of the axis on paper (looking North)
ON_AXIS = (0.0, 180.0)  # plan angles drawn on the vessel axis in that view
FACE_TOL_PT = 2.0  # a flange face stands this close to axis +- projection
FLANGE_PT = (10.0, 80.0)  # and is this long on paper
SAME_HEIGHT_MM = 50.0  # a labelled nozzle this close in elevation explains a drawn flange
SIDE_BONUS = -0.3  # read from the drawing, not written on it
GUESS_BONUS = -0.45  # which unlabelled nozzle a drawn flange is: by mark order
# A mark written at two angles: the view that shows which one outweighs either stack label.
SETTLE_BONUS = 0.05


@dataclass
class _View:
    axis: float  # x of the vessel axis
    tangent: float  # y of the bottom T.L.
    scale: float  # pt per mm

    def y(self, elevation: float) -> float:
        return self.tangent - elevation * self.scale

    def elevation(self, y: float) -> float:
        return round((self.tangent - y) / self.scale)


def _view(page: Page) -> _View | None:
    support = _support_below_tl(find_dimensions(page), _mark_positions(page, TANGENT_MARKS))
    if support is None or support.value_mm <= 0:
        return None
    lines = _leg_lines(page, support)
    if len(lines) < 2:
        return None
    top, base = support.ends
    return _View((min(lines) + max(lines)) / 2, top, (base - top) / support.value_mm)


def _faces(page: Page, x: float) -> list[Segment]:
    return [
        s
        for s in page.segments
        if s.vertical and abs(s.x0 - x) <= FACE_TOL_PT and FLANGE_PT[0] <= s.length <= FLANGE_PT[1]
    ]


def _on_axis(page: Page, view: _View, y: float) -> Segment | None:
    """A flange face drawn level and centred on the vessel axis at height `y`: a nozzle
    standing on the axis line of the view, as a head nozzle at 0 or 180 deg is."""
    for s in page.segments:
        if not s.horizontal or abs(s.y0 - y) > FACE_TOL_PT:
            continue
        centred = abs((s.x0 + s.x1) / 2 - view.axis) <= FACE_TOL_PT
        if centred and FLANGE_PT[0] <= s.length <= FLANGE_PT[1]:
            return s
    return None


def _face_on(page: Page, view: _View, y: float) -> bool:
    """A flange drawn face on, centred on the vessel axis at height `y` (pointing at or away
    from the viewer)."""
    return any(
        abs(c.cx - view.axis) <= FACE_TOL_PT
        and abs(c.cy - y) <= FACE_TOL_PT
        and FLANGE_PT[0] <= 2 * c.r <= FLANGE_PT[1]
        for c in page.circles
    )


def _drawn_at(faces: list[Segment], y: float) -> bool:
    return any(min(s.y0, s.y1) <= y <= max(s.y0, s.y1) for s in faces)


def _source(page: Page, segment: Segment, mark: str, text: str) -> Source:
    low, high = min(segment.y0, segment.y1), max(segment.y0, segment.y1)
    return Source(
        document=page.document,
        page=page.number,
        bbox=(segment.x0 - FACE_TOL_PT, low, segment.x0 + FACE_TOL_PT, high),
        raw_text=f"{mark}: {text}",
        method="vector",
        component="nozzle",
        region_kind="drawing",
    )


def _numbers(cands: list[Candidate], field: str) -> dict[str, tuple[float, Candidate]]:
    found = {}
    for c in cands:
        mark, name = c.path.split(".")[1:3]
        if name == field and isinstance(c.value, int | float) and mark not in found:
            found[mark] = (float(c.value), c)
    return found


def _unlabelled_heights(
    page: Page, view: _View, angle: float, reach: float, labelled: list[float]
) -> list[tuple[float, Segment]]:
    """(elevation, face) of the flanges drawn on one side that no labelled nozzle explains,
    highest first."""
    flanges = sorted(
        (
            (view.elevation((s.y0 + s.y1) / 2), s)
            for s in _faces(page, view.axis + SIDES[angle] * reach)
        ),
        key=lambda f: -f[0],
    )
    free: list[tuple[float, Segment]] = []
    for elevation, face in flanges:
        if elevation <= 0 or any(abs(elevation - e) <= SAME_HEIGHT_MM for e in labelled):
            continue
        if not free or abs(free[-1][0] - elevation) > SAME_HEIGHT_MM:
            free.append((elevation, face))
    return free


def side_candidates(page: Page, schedule: list[Candidate], positions: list[Candidate],
                    plan: list[Candidate]) -> list[Candidate]:  # fmt: skip
    view = _view(page)
    if view is None:
        return []
    projections = {m: v for m, (v, _) in _numbers(schedule, "projection").items()}
    written = {
        mark: value
        for mark, (value, c) in _numbers(positions, "elevation").items()
        if c.source.reference == "tangent"  # measured from the bottom T.L., as the view is
    }
    angles: dict[str, set[float]] = {}  # every angle the plan gives a mark (typos give two)
    for c in plan:
        mark, name = c.path.split(".")[1:3]
        if name == "orientation" and isinstance(c.value, int | float):
            angles.setdefault(mark, set()).add(float(c.value))
    found = []
    placed = {  # side angle -> elevations of nozzles known there
        angle: [e for m, e in written.items() if angle in angles.get(m, ())] for angle in SIDES
    }
    # Written elevations first: a flange one of them explains is not free for a guess.
    for mark, elevation in written.items():
        if mark in angles or mark not in projections:
            continue
        reach = projections[mark] * view.scale
        drawn = [
            (angle, face)
            for angle, side in SIDES.items()
            for face in _faces(page, view.axis + side * reach)
            if _drawn_at([face], view.y(elevation))
            and all(abs(elevation - e) > SAME_HEIGHT_MM for e in placed[angle])
        ]
        if len({angle for angle, _ in drawn}) != 1:
            continue
        angle, face = drawn[0]
        where = "right" if SIDES[angle] > 0 else "left"
        source = _source(
            page, face, mark, f"flange drawn {where} of the elevation view: {angle:g}°"
        )
        found.append(Candidate(f"nozzles.{mark}.orientation", angle, "deg", source, "dimension",
                               SIDE_BONUS))  # fmt: skip
        placed[angle].append(elevation)
    for angle in SIDES:
        missing = sorted(
            (m for m, a in angles.items() if angle in a and m not in written and m in projections),
            key=lambda m: (len(m), m),
        )
        if not missing:
            continue
        reach = projections[missing[0]] * view.scale
        free = _unlabelled_heights(page, view, angle, reach, placed[angle])
        if len(free) != len(missing):
            continue
        for mark, (elevation, face) in zip(missing, free, strict=True):
            text = f"unlabelled flange drawn at EL.+{elevation:g} on its side ({angle:g}°)"
            source = _source(page, face, mark, f"{text}, which one by mark order")
            source.reference, source.datum = "tangent", "bottom_tl"
            found.append(Candidate(f"nozzles.{mark}.elevation", float(elevation), "mm", source,
                                   "dimension", GUESS_BONUS))  # fmt: skip
            placed[angle].append(elevation)
    for mark, elevation in written.items():
        # Written at two angles (a typo in a stack): the elevation view shows which one.
        options = angles.get(mark, set())
        axial = options & set(ON_AXIS)
        if len(axial) != 1 or not options & set(SIDES):
            continue
        face = _on_axis(page, view, view.y(elevation))
        if face is None:
            continue
        angle = axial.pop()
        text = f"drawn on the vessel axis in the elevation view: {angle:g}°, not on a side"
        source = _source(page, face, mark, text)
        found.append(
            Candidate(
                f"nozzles.{mark}.orientation", angle, "deg", source, "dimension", SETTLE_BONUS
            )
        )
    settled = {c.path.split(".")[1] for c in found if c.path.endswith(".orientation")}
    found += _spare_slots(page, view, written, angles, projections, placed, settled)
    return found


def _spare_slots(
    page: Page,
    view: _View,
    written: dict[str, float],
    angles: dict[str, set[float]],
    projections: dict[str, float],
    placed: dict[float, list[float]],
    settled: set[str],
) -> list[Candidate]:
    """A nozzle the plan never names, drawn face on on the axis line, takes the axis direction
    whose stack holds a spare mark: one the plan also writes, and the drawing places,
    elsewhere (`L1` under 180° and 270° while `L3` is missing)."""
    elsewhere = {m for angle, _ in placed.items() for m in angles if angle in angles[m]}
    spare = {
        angle
        for angle in ON_AXIS
        for m, options in angles.items()
        if angle in options and len(options) > 1 and m not in settled and m in elsewhere
    }
    if len(spare) != 1:
        return []
    angle = spare.pop()
    found = []
    for mark, elevation in written.items():
        if mark in angles or mark in settled or mark not in projections:
            continue
        if not _face_on(page, view, view.y(elevation)):
            continue
        y = view.y(elevation)
        face = Segment(view.axis, y - FACE_TOL_PT, view.axis, y + FACE_TOL_PT)
        text = f"drawn face on on the axis line, in the {angle:g}° stack's spare place"
        source = _source(page, face, mark, text)
        found.append(
            Candidate(f"nozzles.{mark}.orientation", angle, "deg", source, "dimension", GUESS_BONUS)
        )
    return found
