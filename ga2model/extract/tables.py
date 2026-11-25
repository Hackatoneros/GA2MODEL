"""Nozzle schedule: find the header band, build its columns, then read the rows under it.

Real GA tables have headers over two or three lines (`NOZZLE` / `SIZE` / `(mm)`), columns we do
not read (`QUANT.`, `SCH.`, `TYPE`), wrapped descriptions and marks that name a range (`L1-6`).
So every header word becomes part of a column (unknown ones too, so their values do not leak into
a neighbour), each value goes to the nearest column, and the mark of a row is its first token that
reads as a mark, whatever its column is called.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ga2model.extract.candidates import Candidate
from ga2model.extract.layout import phrases, rows, text_of
from ga2model.extract.units import (
    normalize,
    parse_angle,
    parse_facing,
    parse_length,
    parse_nominal_size,
    parse_rating,
)
from ga2model.extract.vocab import MIN_HEADER_COLUMNS, column_for, marks_of
from ga2model.ingest import Page, Token, union_bbox
from ga2model.schema import Source

OTHER = "other"  # a header column we do not read
WORD_GAP = 0.45  # header words closer than this many heights belong to one header cell
HEADER_ROW_GAP = 1.8  # header lines are at most this many heights apart
MAX_HEADER_ROWS_BELOW = 4  # header lines between the anchor line and the first data row
TABLE_MARGIN = 2.0  # header spacings the table may extend beyond its outer named columns
ROW_GAP_LIMIT = 4.0  # stop when the next mark row is further than this many row heights
MIN_RULING_PT = 8.0  # shorter vertical lines are hatching or text, not column rulings
SAME_RULING_PT = 2.0  # double-drawn rulings closer than this are one


@dataclass
class Column:
    name: str
    x0: float
    x1: float
    tokens: list[Token] = field(default_factory=list)

    def distance(self, x: float) -> float:
        if self.x0 <= x <= self.x1:
            return 0.0
        return min(abs(x - self.x0), abs(x - self.x1))


CELL_PARSERS = {
    "size": (parse_nominal_size, "DN", "size_dn"),
    "rating": (parse_rating, None, "rating"),
    "facing": (parse_facing, None, "facing"),
    "service": (lambda t: t.strip() or None, None, "service"),
    "elevation": (lambda t: parse_length(t, elevation=True), "mm", "elevation"),
    "orientation": (parse_angle, "deg", "orientation"),
    "projection": (parse_length, "mm", "projection"),
}


def _known(row: list[Token]) -> list[tuple[str, Token]]:
    return [(name, t) for t in row if (name := column_for(normalize(t.text)))]


def _is_anchor(row: list[Token]) -> bool:
    """A header line: enough distinct column names, at least two of them readable values."""
    names = {name for name, _ in _known(row)}
    return len(names) >= MIN_HEADER_COLUMNS and len(names - {"mark"}) >= 2


def _table_span(anchor: list[Token]) -> tuple[float, float]:
    xs = sorted(t.cx for _, t in _known(anchor))
    spacing = (xs[-1] - xs[0]) / max(1, len(xs) - 1)
    return xs[0] - TABLE_MARGIN * spacing, xs[-1] + TABLE_MARGIN * spacing


def _inside(row: list[Token], span: tuple[float, float]) -> list[Token]:
    return [t for t in row if span[0] <= t.cx <= span[1]]


def _first_mark(row: list[Token]) -> tuple[list[str], Token] | None:
    for token in row:
        marks = marks_of(normalize(token.text))
        if marks:
            return marks, token
    return None


def _header_band(page_rows: list[list[Token]], at: int, span) -> tuple[list[Token], int]:
    """Header tokens around the anchor line, and the index of the first row after the header."""
    height = max(t.height for t in page_rows[at])
    band = list(_inside(page_rows[at], span))
    top_y = page_rows[at][0].cy
    for row in reversed(page_rows[:at]):
        if top_y - row[0].cy > HEADER_ROW_GAP * height:
            break
        band += _inside(row, span)
        top_y = row[0].cy
    end = at + 1
    while end < len(page_rows) and end - at <= MAX_HEADER_ROWS_BELOW:
        row = _inside(page_rows[end], span)
        if row and _first_mark(row):
            break
        band += row
        end += 1
    return band, end


def _column_name(tokens: list[Token]) -> str:
    """The first value column a header cell names; `mark` only when it names nothing else."""
    ordered = sorted(tokens, key=lambda t: (t.cy, t.bbox[0]))
    names = [n for t in ordered if (n := column_for(normalize(t.text)))]
    values = [n for n in names if n != "mark"]
    return values[0] if values else (names[0] if names else OTHER)


def _rulings(page: Page, span: tuple[float, float], y: float) -> list[float]:
    """x of the vertical lines crossing the table at height `y`, left to right."""
    xs = sorted(
        s.x0
        for s in page.segments
        if s.vertical
        and s.length >= MIN_RULING_PT
        and span[0] <= s.x0 <= span[1]
        and min(s.y0, s.y1) <= y <= max(s.y0, s.y1)
    )
    out: list[float] = []
    for x in xs:
        if not out or x - out[-1] > SAME_RULING_PT:
            out.append(x)
    return out


def _ruled_columns(band: list[Token], rulings: list[float]) -> list[Column]:
    """One column per space between rulings, named by the header words inside it."""
    columns = []
    for x0, x1 in zip(rulings, rulings[1:], strict=False):
        inside = [t for t in band if x0 <= t.cx <= x1]
        if inside:
            columns.append(Column(_column_name(inside), x0, x1, inside))
    return columns


def _header_columns(band: list[Token]) -> list[Column]:
    """Header cells: words side by side on one line, or stacked with overlapping x-extents."""
    cells: list[list[Token]] = []
    for token in sorted(band, key=lambda t: t.bbox[0]):
        home = next((c for c in cells if _joins(c, token)), None)
        if home is None:
            cells.append([token])
        else:
            home.append(token)
    columns = []
    for cell in cells:
        x0, x1 = min(t.bbox[0] for t in cell), max(t.bbox[2] for t in cell)
        columns.append(Column(_column_name(cell), x0, x1, cell))
    return columns


def _columns(page: Page, band: list[Token], span, first_row_y: float) -> tuple[list[Column], bool]:
    """Columns from the table's rulings when it has them (exact cell borders), else from the
    header words alone. The flag says which."""
    ruled = _ruled_columns(band, _rulings(page, span, first_row_y))
    if len(ruled) >= MIN_HEADER_COLUMNS:
        return ruled, True
    return _header_columns(band), False


def _joins(cell: list[Token], token: Token) -> bool:
    for other in cell:
        same_line = abs(other.cy - token.cy) < 0.5 * other.height
        if same_line and token.bbox[0] - other.bbox[2] < WORD_GAP * other.height:
            return True
        if not same_line and other.bbox[0] < token.bbox[2] and token.bbox[0] < other.bbox[2]:
            return True
    return False


def _cells(
    row: list[Token], columns: list[Column], mark: Token, ruled: bool
) -> dict[str, list[Token]]:
    """Between rulings each word goes to the cell that holds it. Without rulings whole phrases
    go to the nearest header, so a left-aligned `Level Transmitter` stays one value even when
    its first word is closer to the column on its left."""
    cells: dict[str, list[Token]] = {}
    rest = [t for t in row if t is not mark]
    if not rest:
        return cells
    groups = [[t] for t in rest] if ruled else phrases(rest)
    for phrase in groups:
        centre = (phrase[0].bbox[0] + phrase[-1].bbox[2]) / 2
        column = min(columns, key=lambda c: c.distance(centre))
        if column.name in CELL_PARSERS:
            cells.setdefault(column.name, []).extend(phrase)
    return cells


def _row_candidates(page: Page, mark: str, cells: dict[str, list[Token]]) -> list[Candidate]:
    found = []
    for column, tokens in cells.items():
        parser, unit, field_name = CELL_PARSERS[column]
        raw = text_of(tokens)
        value = parser(raw)
        if value is None:
            continue
        source = Source(
            document=page.document,
            page=page.number,
            bbox=union_bbox([t.bbox for t in tokens]),
            raw_text=raw,
            method="pdf_text",
        )
        found.append(Candidate(f"nozzles.{mark}.{field_name}", value, unit, source, "table"))
    return found


def _table_body(
    page: Page, body: list[list[Token]], columns: list[Column], span, ruled: bool
) -> list[Candidate]:
    row_height = max(t.height for c in columns for t in c.tokens)
    last_y = None
    found: list[Candidate] = []
    for page_row in body:
        row = _inside(page_row, span)
        if not row:
            continue
        if last_y is not None and row[0].cy - last_y > ROW_GAP_LIMIT * row_height:
            break
        first = _first_mark(row[:2])  # the mark leads its row; later marks are descriptions
        if first is None:
            continue  # wrapped description or a sub-header line
        marks, token = first
        last_y = row[0].cy
        cells = _cells(row, columns, token, ruled)
        for mark in marks:
            found += _row_candidates(page, mark, cells)
    return found


def nozzle_table(page: Page) -> list[Candidate]:
    page_rows = rows(page.tokens)
    found: list[Candidate] = []
    i = 0
    while i < len(page_rows):
        if not _is_anchor(page_rows[i]):
            i += 1
            continue
        span = _table_span(page_rows[i])
        band, end = _header_band(page_rows, i, span)
        if end >= len(page_rows):
            break
        columns, ruled = _columns(page, band, span, page_rows[end][0].cy)
        found += _table_body(page, page_rows[end:], columns, span, ruled)
        i = end
    return found
