"""Shell sections of different diameters, from the vessel outline drawn in the elevation view.

A column can be wider at the bottom than at the top (`I.D. Ø1950` over most of its height, a
cone, `I.D. Ø2600` above the skirt). The drawing shows it to scale: the two long lines of the
shell outline sit closer to the axis along the narrow section than along the wide one. Along
the tangent-to-tangent dimension the outline is sampled; its plateaus are the sections, the
stretches between them the cones. Each section takes the inside diameter written inside it
(`I.D. Ø1950`), else its drawn outside diameter less the walls.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ga2model.extract.candidates import Candidate
from ga2model.extract.dims import find_dimensions
from ga2model.extract.heads import end_marks
from ga2model.extract.units import normalize, to_float
from ga2model.ingest import Page, Segment
from ga2model.schema import Source

FRAME_MARGIN = 0.03  # share of the sheet width: the border runs this close to its edges
LONG_SHARE = 0.02  # outline lines are at least this share of the tangent length long
BAND_SHARE = 0.25  # and lie within this share of it across from the dimension line
MIN_COVER = 0.3  # an outline row covers at least this share of the tangent length
SAMPLES = 400
SAME_HEIGHT = 0.02  # outline offsets within this share are one plateau
SYMMETRY_PT = 2.0  # the two sides of the outline agree this close
MIN_SECTION_SHARE = 0.05  # a section runs at least this share of the tangent length
MIN_STEP = 0.05  # two sections differ in diameter by at least this share
ID_MATCH = 0.12  # a written I.D. within this share of a section's drawn outside diameter
ID_LABEL = re.compile(r"^(?:I\.?D\.?|D\.?I\.?)$")
ID_REACH = 4.0  # text heights from an `I.D.` word to its number
JOIN_PT = 3.0  # dimension lines in line meet this close
END_REACH = 0.1  # a tangent line mark stands within this share of the tangent length of its end


@dataclass(frozen=True)
class Section:
    length: float
    inner_diameter: float
    top_inner_diameter: float | None  # a cone: the inside diameter at its top end
    source: Source


def _inside_frame(page: Page, segment: Segment) -> bool:
    """Not the sheet's border or title block frame, drawn along the page edges."""
    margin = FRAME_MARGIN * page.width
    return (
        min(segment.x0, segment.x1) > margin
        and max(segment.x0, segment.x1) < page.width - margin
        and margin < segment.y0 < page.height - margin
    )


def _cover(intervals: list[tuple[float, float]], low: float, high: float) -> float:
    total, reach = 0.0, low
    for a, b in sorted(intervals):
        a, b = max(a, reach), min(b, high)
        if b > a:
            total += b - a
            reach = b
    return total


def _rows(segments: list[Segment], low: float, high: float) -> dict[float, list]:
    rows: dict[float, list] = {}
    for s in segments:
        rows.setdefault(round(s.y0 * 2) / 2, []).append((min(s.x0, s.x1), max(s.x0, s.x1)))
    span = high - low
    return {y: v for y, v in rows.items() if _cover(v, low, high) >= MIN_COVER * span}


def _axis(rows: dict[float, list], low: float, high: float) -> float | None:
    """The axis between the two outline rows that best mirror each other."""
    best = None
    ys = sorted(rows)
    for i, a in enumerate(ys):
        for b in ys[i + 1 :]:
            both = [(max(p, q), min(r, t)) for p, r in rows[a] for q, t in rows[b]]
            shared = _cover([(x, y) for x, y in both if y > x], low, high)
            if best is None or shared > best[0]:
                best = (shared, (a + b) / 2)
    return best[1] if best else None


def _profile(segments: list[Segment], axis: float, low: float, high: float) -> list:
    """(x, half height) of the outline along the vessel, None where its sides disagree."""
    out = []
    for i in range(SAMPLES + 1):
        x = low + (high - low) * i / SAMPLES
        over = [s for s in segments if min(s.x0, s.x1) <= x <= max(s.x0, s.x1)]
        up = [axis - s.y0 for s in over if s.y0 < axis]
        down = [s.y0 - axis for s in over if s.y0 > axis]
        sides = [u for u in up if any(abs(u - d) <= SYMMETRY_PT for d in down)]
        out.append((x, max(sides) if sides else None))
    return out


def _plateaus(profile: list, low: float, high: float) -> list[tuple[float, float, float]]:
    """(start x, end x, half height) of the stretches of constant outline."""
    runs: list[list] = []
    for x, h in profile:
        if h is None:
            continue
        if runs and abs(h - runs[-1][2]) <= SAME_HEIGHT * runs[-1][2]:
            runs[-1][1] = x
        else:
            runs.append([x, x, h])
    least = MIN_SECTION_SHARE * (high - low)
    return [tuple(r) for r in runs if r[1] - r[0] >= least]


def _written_ids(page: Page) -> list[tuple[float, float, float]]:
    """(x, y, value) of the inside diameters written on the drawing (`I.D. Ø1950`)."""
    found = []
    for word in (t for t in page.tokens if ID_LABEL.match(normalize(t.text))):
        reach = ID_REACH * word.text_height
        near = [
            (abs(t.cx - word.cx) + abs(t.cy - word.cy), value)
            for t in page.tokens
            if t is not word
            and abs(t.cx - word.cx) <= reach
            and abs(t.cy - word.cy) <= reach
            and (value := to_float(normalize(t.text).lstrip("ØO⌀ "))) is not None
            and value >= 100
        ]
        if near:
            found.append((word.cx, word.cy, min(near)[1]))
    return found


def shell_sections(
    page: Page,
    tangent_length: float | None,
    thickness: float | None,
    support_height: float | None = None,
) -> list[Section]:
    """Sections bottom first, when the drawn shell has more than one diameter; else none."""
    if not tangent_length or not page.has_text:
        return []
    every = find_dimensions(page, all_axes=True)
    dims = [d for d in every if abs(d.value_mm - tangent_length) <= 1 and d.segment.horizontal]
    if not dims:
        return []
    dimension_rows = {round(d.segment.y0 * 2) / 2 for d in every if d.segment.horizontal}
    line = max(dims, key=lambda d: d.segment.length).segment
    low, high = sorted((line.x0, line.x1))
    span = high - low
    scale = tangent_length / span
    near = [
        s
        for s in page.segments
        if s.horizontal
        and abs(s.x1 - s.x0) >= LONG_SHARE * span
        and abs(s.y0 - line.y0) <= BAND_SHARE * span
        and round(s.y0 * 2) / 2 not in dimension_rows  # dimension lines are no outline
        and _inside_frame(page, s)
    ]
    axis = _axis(_rows(near, low, high), low, high)
    if axis is None:
        return []
    plateaus = _plateaus(_profile(near, axis, low, high), low, high)
    heights = [h for _, _, h in plateaus]
    if len(plateaus) < 2 or max(heights) < (1 + MIN_STEP) * min(heights):
        return []
    written = _written_ids(page)
    wall = 2 * (thickness or 0.0)

    def inside(start: float, end: float, half: float) -> float:
        outside = 2 * half * scale
        labels = [
            v for x, _, v in written if start <= x <= end and abs(v - outside) <= ID_MATCH * outside
        ]
        return labels[0] if labels else round(outside - wall)

    pieces: list[tuple[float, float, float, float]] = []  # (x0, x1, id at x0, id at x1)
    for i, (start, end, half) in enumerate(plateaus):
        diameter = inside(start, end, half)
        if i:
            pieces.append((pieces[-1][1], start, pieces[-1][3], diameter))  # the cone between
        x0 = low if i == 0 else start
        x1 = high if i == len(plateaus) - 1 else end
        pieces.append((x0, x1, diameter, diameter))
    bottom_left = _support_side(every, line, support_height)
    if bottom_left is None:
        bottom_left = _bottom_is_left(page, low, high)
    if bottom_left is None:
        return []
    source = Source(
        document=page.document,
        page=page.number,
        bbox=(low, axis - max(heights), high, axis + max(heights)),
        raw_text="shell outline drawn to the scale of the tangent length dimension",
        method="vector",
        component="shell",
    )
    sections = []
    for x0, x1, left, right in pieces if bottom_left else reversed(pieces):
        bottom, top = (left, right) if bottom_left else (right, left)
        sections.append(
            Section(round((x1 - x0) * scale), bottom, top if top != bottom else None, source)
        )
    return sections


def _support_side(every: list, line: Segment, support_height: float | None) -> bool | None:
    """The bottom is the end the support height is dimensioned from, in line with the
    tangent length (`34600` then `6200` along one dimension line)."""
    if not support_height:
        return None
    low, high = sorted((line.x0, line.x1))
    for dim in every:
        seg = dim.segment
        if abs(dim.value_mm - support_height) > 1 or not seg.horizontal:
            continue
        ends = (seg.x0, seg.x1)
        if any(abs(e - low) <= JOIN_PT for e in ends):
            return True
        if any(abs(e - high) <= JOIN_PT for e in ends):
            return False
    return None


def _bottom_is_left(page: Page, low: float, high: float) -> bool | None:
    """Which end of the tangent length is the bottom: a `B.T.L.` (or `T.T.L.`) mark standing
    at one end says so."""
    reach = END_REACH * (high - low)
    for end, marks in end_marks([page]).items():
        left = any(abs(t.cx - low) <= reach for t in marks)
        right = any(abs(t.cx - high) <= reach for t in marks)
        if left != right:
            return left if end == "bottom" else right
    return None


def section_candidates(sections: list[Section]) -> list[Candidate]:
    found = []
    for number, section in enumerate(sections, start=1):
        base = f"shell.courses.{number}"
        found += [
            Candidate(f"{base}.length", float(section.length), "mm", section.source, "dimension"),
            Candidate(
                f"{base}.inner_diameter", section.inner_diameter, "mm", section.source, "dimension"
            ),
        ]
        if section.top_inner_diameter is not None:
            found.append(
                Candidate(
                    f"{base}.top_inner_diameter",
                    section.top_inner_diameter,
                    "mm",
                    section.source,
                    "dimension",
                )
            )
    return found
