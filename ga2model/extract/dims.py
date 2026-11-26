"""Read dimensions from the vector drawing: tie each dimension text to its dimension line.

Tangent-line (TL) and base marks say what each dimension measures: on a vertical vessel the
vertical dimensions (TL-TL, base-TL), on a horizontal one the horizontal TL-TL dimension.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from ga2model.extract.candidates import Candidate
from ga2model.extract.context import DrawingContext
from ga2model.extract.main_dims import MIN_SHELL_ID_MM
from ga2model.extract.units import normalize, parse_length, to_float
from ga2model.extract.vocab import BASE_MARKS, DIAMETER_PREFIX, TANGENT_MARKS
from ga2model.ingest import Page, Segment, Token

MIN_DIM_LINE_PT = 15.0
SEARCH_PT = 12.0  # max distance between a dimension text and its line
MARK_TOL_PT = 8.0  # dimension end to TL/base mark
ON_LINE_PT = 2.0  # a line broken for its text runs through the text centre
LOOSE_REACH = 1.5  # machine GAs: text heights between a number and its line (large lettering)
GAP_SLACK_PT = 4.0  # and its pieces stop this close to the text
# Legs in the elevation view, as shares of the support height on paper.
LEG_LINE_SHARE = 0.6  # leg lines run at least this far up from the base
LEG_BASE_TOL = 0.05  # and end this close to the base (the base plate)
LEG_TOP_REACH = 0.5  # and stop within this far above the tangent line (not a centre line)
LEG_REACH = 3.0  # and stand within this far of the support dimension
LEG_ON_AXIS = 0.3  # a leg line this close to the axis, as a share of the half spread
LEGS_DIAGONAL_DEG = 45.0  # first leg angle when two columns show
LEGS_SQUARE_DEG = 0.0  # and when one stands on the axis
LEG_LAYOUT_BONUS = -0.2  # read from how the legs project: the engineer checks it


@dataclass
class Dimension:
    token: Token
    value_mm: float
    segment: Segment
    kind: str  # "plain" or "diameter"

    @property
    def ends(self) -> tuple[float, float]:
        s = self.segment
        if s.vertical:
            return min(s.y0, s.y1), max(s.y0, s.y1)
        return min(s.x0, s.x1), max(s.x0, s.x1)


def _dimension_value(text: str) -> tuple[float, str] | None:
    norm = normalize(text)
    diameter = DIAMETER_PREFIX.match(norm)
    if diameter:
        value = to_float(diameter.group(1))
        return None if value is None else (value, "diameter")
    # The number may come glued to its tangent-line label: `5700(T.L. To T.L.)` -> `5700(T.L.`.
    plain = re.fullmatch(r"(\d[\d.,]*)(?:\(T\.?L\.?)?", norm)
    if plain:
        value = parse_length(plain.group(1))
        return None if value is None else (value, "plain")
    return None


@dataclass
class _Lines:
    """Possible dimension lines of one direction, sorted by their offset across the line (x of a
    vertical line, y of a horizontal one): a number then only looks at the few lines within
    SEARCH_PT of it instead of every segment of the page (up to ~10^5)."""

    offsets: list[float]
    lines: list[tuple[int, Segment]]  # (order on the page, segment): ties keep page order

    @classmethod
    def of(cls, items: list[tuple[float, int, Segment]]) -> _Lines:
        items.sort(key=lambda item: (item[0], item[1]))
        return cls([offset for offset, _, _ in items], [(i, seg) for _, i, seg in items])

    def near(self, offset: float, reach: float = SEARCH_PT) -> list[tuple[int, Segment]]:
        start = bisect_left(self.offsets, offset - reach)
        return self.lines[start : bisect_right(self.offsets, offset + reach)]


def _dimension_lines(segments: list[Segment]) -> tuple[_Lines, _Lines]:
    """(vertical, horizontal) segments long enough to carry a dimension."""
    vertical, horizontal = [], []
    for i, seg in enumerate(segments):
        if seg.length < MIN_DIM_LINE_PT:
            continue
        if seg.vertical:
            vertical.append((seg.x0, i, seg))
        elif seg.horizontal:
            horizontal.append((seg.y0, i, seg))
    return _Lines.of(vertical), _Lines.of(horizontal)


def _line_for(
    token: Token, vertical: _Lines, horizontal: _Lines, reach: float = SEARCH_PT
) -> Segment | None:
    """Nearest segment parallel to the text that spans the text's centre."""
    offset, along = (token.cx, token.cy) if token.vertical else (token.cy, token.cx)
    best, best_key = None, (reach, -1)
    for order, seg in (vertical if token.vertical else horizontal).near(offset, reach):
        text_length = token.height if token.vertical else token.bbox[2] - token.bbox[0]
        if seg.length < 2 * text_length:
            continue
        start, end = (seg.y0, seg.y1) if token.vertical else (seg.x0, seg.x1)
        dist = abs((seg.x0 if token.vertical else seg.y0) - offset)
        spans = min(start, end) <= along <= max(start, end)
        if spans and (dist, order) < best_key:  # nearest first, then page order (as before)
            best, best_key = seg, (dist, order)
    return best


def _broken_line_for(token: Token, vertical: _Lines, horizontal: _Lines) -> Segment | None:
    """A dimension line drawn in two pieces with its text in the gap (ANSI style): the line runs
    through the text centre, one piece stops just before the text and the other starts just
    after it. The text may lie along the line or across it (level text on a vertical line)."""
    for lines, along_y in ((horizontal, False), (vertical, True)):
        offset, along = (token.cx, token.cy) if along_y else (token.cy, token.cx)
        half = (token.bbox[3] - token.bbox[1] if along_y else token.bbox[2] - token.bbox[0]) / 2
        starts, ends = [], []
        for _, seg in lines.near(offset):
            if abs((seg.x0 if along_y else seg.y0) - offset) > ON_LINE_PT:
                continue
            low, high = sorted((seg.y0, seg.y1) if along_y else (seg.x0, seg.x1))
            if along - half - GAP_SLACK_PT <= high <= along:
                starts.append(low)
            elif along <= low <= along + half + GAP_SLACK_PT:
                ends.append(high)
        if starts and ends:
            low, high = min(starts), max(ends)
            return (
                Segment(offset, low, offset, high)
                if along_y
                else Segment(low, offset, high, offset)
            )
    return None


def _between_marks(segment: Segment, mark_x: list[float]) -> bool:
    """A horizontal line running from one TL mark to another (by x position)."""
    if not segment.horizontal:
        return False
    left, right = sorted((segment.x0, segment.x1))
    start, end = _near(left, mark_x), _near(right, mark_x)
    return start is not None and end is not None and start != end


def find_dimensions(page: Page, *, all_axes: bool = False, loose: bool = False) -> list[Dimension]:
    """`loose` (machine GAs): a number may also sit in the gap of a line drawn in two pieces, or
    further off its line in proportion to its lettering."""
    tangent_x = _mark_x(page, TANGENT_MARKS)
    vertical, horizontal = _dimension_lines(page.segments)
    dims = []
    for token in page.tokens:
        parsed = _dimension_value(token.text)
        if parsed is None:
            continue
        reach = max(SEARCH_PT, LOOSE_REACH * token.text_height) if loose else SEARCH_PT
        segment = _line_for(token, vertical, horizontal, reach)
        if segment is None and loose:
            segment = _broken_line_for(token, vertical, horizontal)
        if segment is None:
            continue
        # Plain horizontal numbers are mostly table cells: keep them only on a TL-to-TL line.
        if (
            all_axes
            or token.vertical
            or parsed[1] == "diameter"
            or _between_marks(segment, tangent_x)
        ):
            dims.append(Dimension(token, parsed[0], segment, parsed[1]))
    return dims


def _mark_positions(page: Page, marks: tuple[str, ...]) -> list[float]:
    return [t.cy for t in page.tokens if not t.vertical and normalize(t.text) in marks]


def _mark_x(page: Page, marks: tuple[str, ...]) -> list[float]:
    return [t.cx for t in page.tokens if not t.vertical and normalize(t.text) in marks]


def _near(value: float, positions: list[float]) -> float | None:
    hits = [p for p in positions if abs(p - value) <= MARK_TOL_PT]
    return min(hits, key=lambda p: abs(p - value)) if hits else None


def _meaning(
    dim: Dimension, tangents: list[float], bases: list[float], tangent_x: list[float]
) -> str | None:
    if dim.kind == "diameter":
        # A small Ø dimension is a pipe or a hole, not the shell.
        return "shell.inner_diameter" if dim.value_mm >= MIN_SHELL_ID_MM else None
    if _between_marks(dim.segment, tangent_x):
        return "shell.tangent_length"
    if not dim.segment.vertical:
        return None
    top, bottom = dim.ends  # page y grows downwards: `bottom` is the lower end on paper
    top_tl, bottom_tl = _near(top, tangents), _near(bottom, tangents)
    if top_tl is not None and bottom_tl is not None and top_tl != bottom_tl:
        return "shell.tangent_length"
    if top_tl is not None and _near(bottom, bases) is not None:
        return "support.height"
    return None


def _support_below_tl(dims: list[Dimension], tangents: list[float]) -> Dimension | None:
    """The support height on a vertical vessel: the longest vertical dimension that starts at
    the shell's lower TL and runs down. That TL is one where a dimension from above (the shell)
    ends and one going down starts, so a "T.L." written in a detail does not count. Shorter
    dimensions from the same TL are skirt sections; the ground or base mark under it is
    written in too many ways to rely on."""
    vertical = [d for d in dims if d.segment.vertical]
    best = None
    for tl in tangents:
        from_above = any(abs(d.ends[1] - tl) <= MARK_TOL_PT and d.ends[0] < tl for d in vertical)
        below = [
            d
            for d in vertical
            if abs(d.ends[0] - tl) <= MARK_TOL_PT and d.ends[1] > tl + MARK_TOL_PT
        ]
        if from_above and below:
            longest = max(below, key=lambda d: d.segment.length)
            if best is None or tl > best[0]:  # the lowest such TL: page y grows downwards
                best = (tl, longest)
    return best[1] if best else None


def dimension_candidates(page: Page) -> list[Candidate]:
    context = DrawingContext(page)
    dims = find_dimensions(page)
    tangents = _mark_positions(page, TANGENT_MARKS)
    bases = _mark_positions(page, BASE_MARKS)
    tangent_x = _mark_x(page, TANGENT_MARKS)
    support = _support_below_tl(dims, tangents)
    found = []
    for dim in dims:
        path = _meaning(dim, tangents, bases, tangent_x)
        if path is None and dim is support:
            path = "support.height"
        if path is None:
            continue
        source = context.source([dim.token])
        if path == "shell.inner_diameter" and source.component not in {None, "shell", "head"}:
            continue
        source.method = "ocr" if dim.token.method == "ocr" else "vector"
        source.endpoints = [(dim.segment.x0, dim.segment.y0), (dim.segment.x1, dim.segment.y1)]
        # A page can contain several scales. Without a resolved view, scale agreement cannot
        # establish which piece a diameter belongs to.
        bonus = 0.0 if source.component in {"shell", "head"} else -0.2
        found.append(Candidate(path, dim.value_mm, "mm", source, "dimension", bonus))
    return found


def _leg_lines(page: Page, support: Dimension) -> list[float]:
    """x of the long vertical lines that stand on the support's base: the legs' edges."""
    top, base = support.ends
    height = base - top
    lines = []
    for seg in page.segments:
        low, high = min(seg.y0, seg.y1), max(seg.y0, seg.y1)
        if not seg.vertical or high - low < LEG_LINE_SHARE * height:
            continue
        if abs(high - base) > LEG_BASE_TOL * height or low < top - LEG_TOP_REACH * height:
            continue
        if MARK_TOL_PT < abs(seg.x0 - support.segment.x0) <= LEG_REACH * height:
            lines.append(seg.x0)
    return lines


def leg_layout_candidates(page: Page) -> list[Candidate]:
    """Which way four legs stand, from the elevation view, which looks along a plant axis:
    legs at 45, 135, 225 and 315 deg show as two columns either side of the vessel axis, legs
    at 0, 90, 180 and 270 deg as three, the middle one on the axis."""
    dims = find_dimensions(page)
    support = _support_below_tl(dims, _mark_positions(page, TANGENT_MARKS))
    if support is None:
        return []
    lines = _leg_lines(page, support)
    if len(lines) < 4:
        return []
    axis, half = (min(lines) + max(lines)) / 2, (max(lines) - min(lines)) / 2
    on_axis = any(abs(x - axis) <= LEG_ON_AXIS * half for x in lines)
    angle = LEGS_SQUARE_DEG if on_axis else LEGS_DIAGONAL_DEG
    columns = "one on the vessel axis" if on_axis else "two either side of the axis"
    source = DrawingContext(page).source(
        [support.token],
        component="legs",
        raw_text=f"legs seen as columns in the elevation view, {columns}: first leg at {angle:g}°",
    )
    source.method = "vector"
    return [Candidate("support.orientation", angle, "deg", source, "dimension", LEG_LAYOUT_BONUS)]
