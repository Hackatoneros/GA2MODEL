"""Layout of a machine package (pump or compressor with its driver on a base) from its GA.

- Base dimensions are read where the drawing labels them (`8000 (BASE FRAME)`, `3100 (BASE
  FRAME)`): the larger is the length along the shaft, the smaller the width.
- Without labels, the longest horizontal dimension drawn to scale is the length and the longest
  vertical one standing beside it (the plan view's width) the width, at a lower score so they go
  to the review queue. "To scale" means the number agrees with the drawing scale fitted over all
  the dimensions of the page, so a detail or a table value does not pass for it.
- Two dimensions meeting end to end that add up to the base length or width split it at the
  shaft: across, that places the shaft line (`shaft_offset`); along, the reference plane a
  terminal point table measures its X from (`datum_x`).
- Terminal point tables (`TP900 ... X (mm) Y (mm) Z (mm)`) give each connection's flange face
  from the drawing's datum. Positions the drawing marks preliminary (`2280*`) score lower.
- Heights are not guessed: GA sheets of packages also draw auxiliary units (lube oil coolers,
  panels) taller than the machine, so an unlabelled vertical dimension says little.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, replace
from statistics import median
from typing import NamedTuple

from ga2model.extract.callouts import Callout, Lines, find_callouts
from ga2model.extract.candidates import Candidate
from ga2model.extract.dims import Dimension, find_dimensions
from ga2model.extract.layout import oriented_rows, phrases, rows, text_of
from ga2model.extract.units import normalize, parse_length, to_float
from ga2model.extract.vocab import keyword_match, marks_of
from ga2model.ingest import Page, Token, union_bbox
from ga2model.schema import Source

BASE_LABELS: dict[str, tuple[str, ...]] = {
    "base": ("BASE FRAME", "BASEFRAME", "BASEPLATE", "BASE PLATE", "BANCADA", "SKID")
}
MIN_PACKAGE_MM = 300.0  # smaller numbers are details, not the package
# Machine GAs draw arrowheads apart from the line, which shortens short lines more than long
# ones: their value / length ratios spread wider than a vessel's. Table cells read as
# dimensions are still far off.
SCALE_TOL = 0.12
MIN_SCALED = 3  # dimensions needed before a scale is trusted
UNLABELLED_BONUS = -0.3  # an unlabelled envelope dimension is a guess for the engineer to confirm
WIDTH_REACH = 0.2  # of the length line: how far beside it the same view's width stands
MEET_PT = 3.0  # two dimensions meet end to end
ARROW_GAP = 2.5  # text heights: lines that stop at arrowheads drawn apart leave this gap
SUM_TOL = 0.005  # two parts add up to the whole
COORD_AXES = ("X", "Y", "Z")
COORD_UNITS = ("(MM)", "MM", "[MM]")
COORD = re.compile(r"^[-+]?\d+(?:[.,]\d+)?\*?$")
COORD_REACH = 0.75  # of the axis column spacing: a value under its axis header
ROW_REACH = 0.7  # of a text height: a value on its mark's row
MARK_ALIGN_PT = 3.0  # marks of one table column start at the same x
PRELIMINARY_BONUS = -0.1  # `2280*`: a position the drawing says it will confirm later
ENVELOPE = ("package.length", "package.width")
FOUNDATION_LABEL = re.compile(r"\((?:FOUNDATION|CIMENTACION)\)")  # `18000* (FOUNDATION)`
OUTLET_DOWN = re.compile(r"FOUNDATION PENETRATION|NOZZLES? (?:POINTING )?DOWN(?:WARDS?)?\b")
EXTENSION_REACH = 3.0  # text heights: an extension line this far past a dimension line's end
EXTENSION_MIN = 2.5  # text heights: shorter lines there are the arrowhead's back
EXTENSION_SLACK_PT = 0.5
FRAME_TOL = 0.01  # a dimension of the base's length or width, to this share
VIEW_MARGIN = 0.15  # of the base drawn: connections stand this far out of it
SHAFT_LINE_MIN = 2  # dimensions ending on one level before it is taken for the shaft line
LEVEL_PT = 0.5
SIDE_MIN_MM = 150.0  # off the shaft line by more than a flange's radius: a side to vote on
FLANGE_MAX_MM = 750.0  # radius: larger circles are casings and drums, not a flange
ON_CIRCLE_PT = 1.5
CALLOUT_BONUS = -0.15  # where a callout's arrow touches the part: within a flange's radius
ONE_VIEW_NOTE = "drawn in one view only: taken on the shaft line across it"
DATUM_NOTE = "connections placed from their callouts: X from the left end of the base"


def _source(page: Page, tokens: list[Token], method: str = "pdf_text") -> Source:
    return Source(
        document=page.document,
        page=page.number,
        bbox=union_bbox([t.bbox for t in tokens]),
        raw_text=text_of(tokens),
        method=method,
    )


def _labelled_base(page: Page) -> list[tuple[float, Source]]:
    found = []
    for row in oriented_rows(page.tokens):
        for phrase in phrases(row):
            text = normalize(text_of(phrase))
            if not keyword_match(text, BASE_LABELS):
                continue
            for token in phrase:
                value = parse_length(token.text) if token.text[:1].isdigit() else None
                if value is not None and value >= MIN_PACKAGE_MM:
                    found.append((value, _source(page, phrase)))
                    break
    return found


def _to_scale(dims: list[Dimension]) -> list[Dimension]:
    """Dimensions whose number agrees with the page's dominant drawing scale."""
    ratios = [
        d.value_mm / d.segment.length for d in dims if d.segment.length > 0 and d.value_mm > 0
    ]
    if len(ratios) < MIN_SCALED:
        return []
    best = max(ratios, key=lambda r: sum(abs(o / r - 1) <= SCALE_TOL for o in ratios))
    members = [r for r in ratios if abs(r / best - 1) <= SCALE_TOL]
    if len(members) < MIN_SCALED:
        return []
    scale = median(members)
    return [
        d
        for d in dims
        if d.segment.length
        and d.value_mm > 0
        and abs(d.value_mm / d.segment.length / scale - 1) <= SCALE_TOL
    ]


def _dimension_source(page: Page, *dims: Dimension) -> Source:
    return _source(page, [d.token for d in dims], "vector")


def _offset(dim: Dimension) -> float:
    """Position of a dimension line across its direction (y of a level line, x of a vertical)."""
    return dim.segment.y0 if dim.segment.horizontal else dim.segment.x0


def _beside(width: Dimension, length: Dimension) -> bool:
    """A vertical dimension next to the ends of a level one, over it: one view's width and
    length (the length dimension runs under its view)."""
    left, right = length.ends
    reach = WIDTH_REACH * (right - left)
    x = width.segment.x0
    return left - reach <= x <= right + reach and width.ends[1] <= _offset(length) + MEET_PT


def _unlabelled_envelope(page: Page, scaled: list[Dimension]) -> list[Candidate]:
    horizontal = [d for d in scaled if d.segment.horizontal]
    if not horizontal:
        return []
    longest = max(horizontal, key=lambda d: d.value_mm)
    found = [
        Candidate(
            "package.length",
            longest.value_mm,
            "mm",
            _dimension_source(page, longest),
            "dimension",
            UNLABELLED_BONUS,
        )
    ]
    views = [d for d in horizontal if abs(d.value_mm - longest.value_mm) <= MEET_PT]
    widths = [
        d
        for d in scaled
        if d.segment.vertical
        and d.value_mm < longest.value_mm
        and any(_beside(d, view) for view in views)
    ]
    if widths:
        width = max(widths, key=lambda d: d.value_mm)
        source = _dimension_source(page, width)
        found.append(
            Candidate("package.width", width.value_mm, "mm", source, "dimension", UNLABELLED_BONUS)
        )
    return found


def _splits(dims: list[Dimension], whole: float, horizontal: bool) -> list[tuple[Dimension, ...]]:
    """Pairs of dimensions on one line, meeting end to end, that add up to `whole`: (first,
    second) from left to right or from top to bottom of the page."""
    line = [d for d in dims if d.segment.horizontal == horizontal]
    pairs = []
    for first in line:
        for second in line:
            gap = max(MEET_PT, ARROW_GAP * first.token.height, ARROW_GAP * second.token.height)
            if (
                first is not second
                and abs(_offset(first) - _offset(second)) <= MEET_PT
                and -MEET_PT <= second.ends[0] - first.ends[1] <= gap
                and abs(first.value_mm + second.value_mm - whole) <= SUM_TOL * whole
            ):
                pairs.append((first, second))
    return pairs


def _shaft_offset(page: Page, scaled: list[Dimension], width: float) -> list[Candidate]:
    """The width split in two at the shaft: Y of the shaft from the base centreline (+Y is the
    top of the plan view, the first piece of the pair)."""
    found = []
    for top, bottom in _splits(scaled, width, horizontal=False):
        value = (bottom.value_mm - top.value_mm) / 2
        source = _dimension_source(page, top, bottom)
        found.append(Candidate("package.shaft_offset", value, "mm", source, "dimension"))
    return found


def _datum_x(page: Page, scaled: list[Dimension], length: float) -> list[Candidate]:
    """The length split in two at the reference plane: X of the datum from the left end."""
    found = []
    for left, right in _splits(scaled, length, horizontal=True):
        source = _dimension_source(page, left, right)
        found.append(Candidate("package.datum_x", left.value_mm, "mm", source, "dimension"))
    return found


def _foundation(page: Page) -> list[Candidate]:
    """The longest `(FOUNDATION)` dimension: the block under the whole train."""
    found = []
    for row in oriented_rows(page.tokens):
        for phrase in phrases(row):
            if not FOUNDATION_LABEL.search(normalize(text_of(phrase))):
                continue
            value = next((parse_length(t.text) for t in phrase if t.text[:1].isdigit()), None)
            if value is not None and value >= MIN_PACKAGE_MM:
                found.append((value, _source(page, phrase)))
    if not found:
        return []
    value, source = max(found, key=lambda f: f[0])
    return [Candidate("package.foundation_length", value, "mm", source, "label")]


def _process_outlet(page: Page) -> list[Candidate]:
    """`FOUNDATION PENETRATION FOR COMPRESSOR NOZZLES`: the process flanges point down."""
    for row in oriented_rows(page.tokens):
        for phrase in phrases(row):
            if OUTLET_DOWN.search(normalize(text_of(phrase))):
                source = _source(page, phrase)
                return [Candidate("package.process_outlet", "down", None, source, "label")]
    return []


def _coordinate_columns(header: list[Token]) -> dict[str, float] | None:
    """x centre of each axis column of a terminal point table header (`X (mm) Y (mm) Z (mm)`)."""
    columns = {}
    for at, token in enumerate(header):
        axis = normalize(token.text)
        if axis not in COORD_AXES:
            continue
        unit = header[at + 1] if at + 1 < len(header) else None
        if unit is None or normalize(unit.text) not in COORD_UNITS:
            return None
        columns[axis] = (token.bbox[0] + unit.bbox[2]) / 2
    return columns if len(columns) == len(COORD_AXES) else None


def _table_marks(page: Page, header: list[Token], first_column: float) -> list[tuple[str, Token]]:
    """The marks leading the rows under the header: the column of marks left of the
    coordinates with the most members, read down while the rows keep coming."""
    top = max(t.bbox[3] for t in header)
    marks = [
        (found[0], t)
        for t in page.tokens
        if not t.vertical
        and t.cy > top
        and t.cx < first_column
        and (found := marks_of(normalize(t.text).strip("()")))
    ]
    if not marks:
        return []
    columns: list[list[tuple[str, Token]]] = []
    for mark in sorted(marks, key=lambda m: m[1].bbox[0]):
        if columns and abs(mark[1].bbox[0] - columns[-1][0][1].bbox[0]) <= MARK_ALIGN_PT:
            columns[-1].append(mark)
        else:
            columns.append([mark])
    column = sorted(max(columns, key=len), key=lambda m: m[1].cy)
    pitch = median(b[1].cy - a[1].cy for a, b in zip(column, column[1:], strict=False)) or 1.0
    table, last = [], top
    for mark in column:
        if mark[1].cy - last > 2 * pitch + mark[1].height:
            break
        table.append(mark)
        last = mark[1].cy
    return table


def terminal_points(page: Page) -> list[Candidate]:
    found: list[Candidate] = []
    for header in rows(page.tokens):
        columns = _coordinate_columns(header)
        if columns is None:
            continue
        xs = sorted(columns.values())
        reach = COORD_REACH * (xs[-1] - xs[0]) / (len(xs) - 1)
        values = [t for t in page.tokens if not t.vertical and COORD.match(t.text)]
        for mark, token in _table_marks(page, header, xs[0] - reach):
            for value in values:
                if abs(value.cy - token.cy) > ROW_REACH * token.height:
                    continue
                axis, centre = min(columns.items(), key=lambda c: abs(c[1] - value.cx))
                number = to_float(value.text.rstrip("*"))
                if abs(centre - value.cx) > reach or number is None:
                    continue
                bonus = PRELIMINARY_BONUS if value.text.endswith("*") else 0.0
                source = _source(page, [value])
                source.component, source.region_kind = "nozzle", "nozzle_schedule"
                path = f"nozzles.{mark}.{axis.lower()}"
                found.append(Candidate(path, number, "mm", source, "table", bonus))
    return found


@dataclass(frozen=True)
class _Views:
    """Where the base stands in the views of one sheet, in page points. The front and plan views
    share the base's left and right ends (views project square to each other); the front and
    end views share the shaft line."""

    scale: float  # mm per point
    left: float
    right: float
    length: Token  # the base's length dimension: its left end is the callouts' datum
    plan: tuple[float, float, float] | None  # top, bottom and shaft line (y) of the plan view
    shaft: float | None  # y of the shaft line in the front and end views
    end: tuple[float, float, float] | None  # left, right and shaft line (x) of the end view

    @property
    def span(self) -> float:
        return self.right - self.left


class _Trued(NamedTuple):
    dim: Dimension
    ends: tuple[float, float]


def _true_ends(lines: Lines, dim: Dimension) -> tuple[float, float] | None:
    """The dimension's ends at its extension lines: arrowheads drawn apart from the line stop it
    short of them."""
    reach = EXTENSION_REACH * dim.token.text_height
    longest = EXTENSION_MIN * dim.token.text_height
    level, (lo, hi) = _offset(dim), dim.ends
    horizontal = dim.segment.horizontal
    before = lines.square_across(level, horizontal, (lo - reach, lo + EXTENSION_SLACK_PT), longest)
    after = lines.square_across(level, horizontal, (hi - EXTENSION_SLACK_PT, hi + reach), longest)
    if not before or not after:
        return None
    return max(before), min(after)


def _size_of(value: float, size: float) -> bool:
    return abs(value - size) <= FRAME_TOL * size


def _split_point(trued: dict[int, _Trued], pairs: list[tuple]) -> float | None:
    """Where a pair of dimensions splitting the base meet: the shaft line."""
    for first, second in pairs:
        if id(first) in trued and id(second) in trued:
            return (trued[id(first)].ends[1] + trued[id(second)].ends[0]) / 2
    return None


def _shaft_line(trued: dict[int, _Trued], views: _Views) -> float | None:
    """The level where most vertical dimensions of the front and end views end: heights are
    dimensioned from the shaft line, up and down. Levels with dimensions on both sides win a tie
    (the ground and the bottom of the base only have dimensions above them)."""
    levels: list[tuple[float, int]] = []  # level, +1 the dimension goes down from it, -1 up
    plan, margin = views.plan, VIEW_MARGIN * views.span
    for dim, (top, bottom) in trued.values():
        x = dim.segment.x0
        if not dim.segment.vertical or not views.left - views.span <= x <= views.right + views.span:
            continue
        for level, way in ((top, 1), (bottom, -1)):
            if plan is None or not plan[0] - margin <= level <= plan[1] + margin:
                levels.append((level, way))
    best, score = None, (0, 0)
    for level, _ in levels:
        ways = [w for at, w in levels if abs(at - level) <= LEVEL_PT]
        here = (len(ways), len(set(ways)))
        if here > score:
            best, score = level, here
    return best if score[0] >= SHAFT_LINE_MIN else None


def _views(page: Page, lines: Lines, dims: list[Dimension], sizes: dict) -> _Views | None:
    length, width = sizes.get("package.length"), sizes.get("package.width")
    if length is None or width is None:
        return None
    trued = {
        id(d): _Trued(d, ends) for d in dims if (ends := _true_ends(lines, d)) and ends[1] > ends[0]
    }
    if len(trued) < MIN_SCALED:
        return None
    scale = median(d.value_mm / (hi - lo) for d, (lo, hi) in trued.values())
    lengths = [
        (d, e) for d, e in trued.values() if d.segment.horizontal and _size_of(d.value_mm, length)
    ]
    if not lengths:
        return None
    length_dim, (left, right) = lengths[0]
    span = right - left
    widths = [
        (d, e)
        for d, e in trued.values()
        if d.segment.vertical
        and _size_of(d.value_mm, width)
        and left - span <= d.segment.x0 <= right + span
    ]
    plan = None
    if widths:
        top, bottom = widths[0][1]
        dims_trued = [t.dim for t in trued.values()]
        shaft = _split_point(trued, _splits(dims_trued, width, horizontal=False))
        plan = (top, bottom, shaft if shaft is not None else (top + bottom) / 2)
    views = _Views(scale, left, right, length_dim.token, plan, None, None)
    views = replace(views, shaft=_shaft_line(trued, views))
    margin = VIEW_MARGIN * span
    end_pairs = [
        (first, second)
        for first, second in _splits([t.dim for t in trued.values()], width, horizontal=True)
        if trued[id(first)].ends[0] >= right + margin or trued[id(second)].ends[1] <= left - margin
    ]
    if end_pairs and views.shaft is not None:
        first, second = end_pairs[0]
        shaft_x = _split_point(trued, [end_pairs[0]])
        views = replace(views, end=(trued[id(first)].ends[0], trued[id(second)].ends[1], shaft_x))
    return views


def _readings(views: _Views, tip: tuple[float, float]) -> dict[str, float]:
    """A callout's tip in the package frame: X from the left end of the base, Y from the shaft
    line (+Y up the plan view), Z from the shaft line; `y?` is an end view's Y before its side
    is known (first and third angle projection draw it mirrored)."""
    x, y = tip
    margin = VIEW_MARGIN * views.span
    beside = views.left - margin <= x <= views.right + margin
    level = views.shaft is not None and abs(y - views.shaft) <= views.span / 2
    if views.plan and beside and views.plan[0] - margin <= y <= views.plan[1] + margin:
        return {"x": (x - views.left) * views.scale, "y": (views.plan[2] - y) * views.scale}
    if level and beside:
        return {"x": (x - views.left) * views.scale, "z": (views.shaft - y) * views.scale}
    if level and views.end:
        left, right, shaft_x = views.end
        side = VIEW_MARGIN * (right - left)
        if left - side <= x <= right + side:
            return {"y?": (x - shaft_x) * views.scale, "z": (views.shaft - y) * views.scale}
    return {}


def _end_view_side(readings: dict[str, list[dict[str, float]]]) -> float | None:
    """+1 when the end view draws +Y to the right, -1 to the left: told by the connections the
    plan view also shows well off the shaft line."""
    votes = []
    for found in readings.values():
        plan = [r["y"] for r in found if "y" in r and abs(r["y"]) >= SIDE_MIN_MM]
        end = [r["y?"] for r in found if "y?" in r and abs(r["y?"]) >= SIDE_MIN_MM]
        votes += [math.copysign(1, a * b) for a in plan for b in end]
    if not votes or abs(sum(votes)) < len(votes):
        return None
    return votes[0]


def _centre(page: Page, views: _Views, callout: Callout) -> tuple[float, float] | None:
    """The flange a callout's arrow touches when the view faces it: the circle through the tip,
    flange sized, gives the connection's axis."""
    largest = FLANGE_MAX_MM / views.scale
    smallest = callout.token.text_height
    for circle in page.circles:
        if not smallest <= circle.r <= largest:
            continue
        off = abs(math.hypot(callout.tip[0] - circle.cx, callout.tip[1] - circle.cy) - circle.r)
        if off <= ON_CIRCLE_PT:
            return circle.cx, circle.cy
    return None


def _callout_positions(
    page: Page, dims: list[Dimension], sizes: dict, down: bool
) -> list[Candidate]:
    """Connections placed by where their callouts point in the views, measured at the sheet's
    scale. An arrow on a flange the view faces gives its axis; one on the outline of a part seen
    from the side is off by up to its radius, so the axes read on a flange's circle win, and the
    rest are averaged over the views. A connection drawn in one view only lies on the shaft line
    across that view, an assumption flagged as such; not a height when the process flanges point
    down into the foundation, below the machine."""
    lines = Lines(page)
    views = _views(page, lines, dims, sizes)
    if views is None:
        return []
    readings: dict[str, list[tuple[dict[str, float], bool]]] = defaultdict(list)
    callouts: dict[str, list[Callout]] = defaultdict(list)
    for callout in find_callouts(page, lines):
        centre = _centre(page, views, callout)
        reading = _readings(views, centre or callout.tip)
        if reading:
            readings[callout.mark].append((reading, centre is not None))
            callouts[callout.mark].append(callout)
    side = _end_view_side({mark: [r for r, _ in found] for mark, found in readings.items()})
    found = []
    for mark, found_in in readings.items():
        source = _source(page, [c.token for c in callouts[mark]], "vector")
        source.region_kind = "callout"
        source.endpoints = [(float(c.tip[0]), float(c.tip[1])) for c in callouts[mark]]
        values: dict[str, list[tuple[float, bool]]] = defaultdict(list)
        for reading, centred in found_in:
            for axis, value in reading.items():
                if axis == "y?" and side is not None:
                    values["y"].append((side * value, centred))
                elif axis != "y?":
                    values[axis].append((value, centred))
        for axis, axis_values in values.items():
            best = [v for v, centred in axis_values if centred] or [v for v, _ in axis_values]
            path = f"nozzles.{mark}.{axis}"
            value = round(sum(best) / len(best))
            found.append(Candidate(path, value, "mm", source, "plan_offset", CALLOUT_BONUS))
        missing = [axis for axis in ("x", "y", "z") if axis not in values]
        if missing in (["x"], ["y"]) or (missing == ["z"] and not down):
            note = Source(document="(default)", raw_text=ONE_VIEW_NOTE, method="default")
            found.append(Candidate(f"nozzles.{mark}.{missing[0]}", 0.0, "mm", note, "default"))
    if found:
        # Callouts measure X from the left end of the base: that is their datum.
        datum = _source(page, [views.length], "vector")
        datum.raw_text, datum.region_kind = f"{DATUM_NOTE} ({views.length.text})", "callout"
        found.append(Candidate("package.datum_x", 0.0, "mm", datum, "dimension"))
    return found


def package_candidates(page: Page) -> list[Candidate]:
    if not page.has_text:
        return []
    labelled = sorted(_labelled_base(page), key=lambda r: -r[0])
    found: list[Candidate] = []
    for path, (value, source) in zip(("package.length", "package.width"), labelled, strict=False):
        found.append(Candidate(path, value, "mm", source, "label"))
    dims = _to_scale(find_dimensions(page, all_axes=True, loose=True))
    scaled = [d for d in dims if d.value_mm >= MIN_PACKAGE_MM]
    if not labelled:
        found += _unlabelled_envelope(page, scaled)
    sizes = {c.path: c.value for c in found}
    if "package.width" in sizes:
        found += _shaft_offset(page, scaled, sizes["package.width"])
    if "package.length" in sizes:
        found += _datum_x(page, scaled, sizes["package.length"])
    outlet = _process_outlet(page)
    found += _callout_positions(page, dims, sizes, down=bool(outlet))
    return found + outlet + _foundation(page)


def _from_callout(cand: Candidate) -> bool:
    return cand.source.region_kind == "callout" or (
        cand.origin == "default" and cand.source.raw_text == ONE_VIEW_NOTE
    )


def read_package(pages: list[Page]) -> list[Candidate]:
    found = [c for page in pages for c in package_candidates(page)]
    if any(c.origin == "label" and c.path == "package.length" for c in found):
        # A labelled base on one sheet: other sheets' longest lines are layouts and foundations.
        found = [c for c in found if c.origin == "label" or c.path not in ENVELOPE]
    points = [c for page in pages for c in terminal_points(page)]
    if points:
        # A terminal point table gives the positions exactly: the callouts only point at them.
        return [c for c in found if not _from_callout(c)] + points
    # The reference plane only means something to a table of coordinates measured from it.
    return [c for c in found if c.path != "package.datum_x" or _from_callout(c)]
