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

import re
from statistics import median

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


def package_candidates(page: Page) -> list[Candidate]:
    if not page.has_text:
        return []
    labelled = sorted(_labelled_base(page), key=lambda r: -r[0])
    found: list[Candidate] = []
    for path, (value, source) in zip(("package.length", "package.width"), labelled, strict=False):
        found.append(Candidate(path, value, "mm", source, "label"))
    scaled = [
        d
        for d in _to_scale(find_dimensions(page, all_axes=True, loose=True))
        if d.value_mm >= MIN_PACKAGE_MM
    ]
    if not labelled:
        found += _unlabelled_envelope(page, scaled)
    sizes = {c.path: c.value for c in found}
    if "package.width" in sizes:
        found += _shaft_offset(page, scaled, sizes["package.width"])
    if "package.length" in sizes:
        found += _datum_x(page, scaled, sizes["package.length"])
    return found + _process_outlet(page) + _foundation(page)


def read_package(pages: list[Page]) -> list[Candidate]:
    found = [c for page in pages for c in package_candidates(page)]
    if any(c.origin == "label" and c.path == "package.length" for c in found):
        # A labelled base on one sheet: other sheets' longest lines are layouts and foundations.
        found = [c for c in found if c.origin == "label" or c.path not in ENVELOPE]
    points = [c for page in pages for c in terminal_points(page)]
    if not points:
        # The reference plane only means something to a table of coordinates measured from it.
        found = [c for c in found if c.path != "package.datum_x"]
    return found + points
