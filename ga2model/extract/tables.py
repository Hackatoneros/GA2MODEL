"""Nozzle schedule: find the header band, build its columns, then read the rows under it.

Real GA tables have headers over two or three lines (`NOZZLE` / `SIZE` / `(mm)`), columns we do
not read (`QUANT.`, `SCH.`, `TYPE`), wrapped descriptions and marks that name a range (`L1-6`).
So every header word becomes part of a column (unknown ones too, so their values do not leak into
a neighbour), each value goes to the nearest column, and the mark of a row is its first token that
reads as a mark, whatever its column is called.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from ga2model.extract.candidates import Candidate
from ga2model.extract.context import TABLE_TITLES, DrawingContext
from ga2model.extract.flanges import (
    facing_in_type,
    parse_cover,
    parse_flange_standard,
    parse_flange_type,
    parse_schedule,
    parse_wall,
)
from ga2model.extract.layout import phrases, rows, text_of
from ga2model.extract.units import (
    normalize,
    numbers,
    parse_angle,
    parse_facing,
    parse_length,
    parse_nominal_size,
    parse_rating,
)
from ga2model.extract.vocab import MIN_HEADER_COLUMNS, column_for, marks_of
from ga2model.ingest import Page, Segment, Token, union_bbox
from ga2model.ingest.pages import AXIS_TOL
from ga2model.schema import Source

OTHER = "other"  # a header column we do not read
WORD_GAP = 0.45  # header words closer than this many heights belong to one header cell
HEADER_ROW_GAP = 1.8  # header lines are at most this many heights apart
MAX_HEADER_ROWS_BELOW = 4  # header lines between the anchor line and the first data row
TABLE_MARGIN = 2.0  # header spacings the table may extend beyond its outer named columns
ROW_GAP_LIMIT = 4.0  # stop when the next mark row is further than this many row heights
MIN_RULING_PT = 8.0  # shorter vertical lines are hatching or text, not column rulings
SAME_RULING_PT = 2.0  # double-drawn rulings closer than this are one
MATERIAL_SPEC = re.compile(r"SA-?\d{2,4}[A-Z]?")  # an ASME material grade, shaped like a mark
RULE_SEARCH_HEIGHTS = 2.5  # row rules of a mark cell lie within this many text heights of it
MIN_TABLE_COLUMNS = 4  # a row rule spans at least this many mark-column widths
SUB_HEADING_WORDS = 5
# OCR'd marks that lost their digit (`Ne`, `NO`, `Tm`) and the rows that are surely nozzles.
GARBLED = "?"
GARBLED_MARK = re.compile(r"[A-Z][A-Z0-9]")
NOZZLE_ROW = re.compile(r"\d+\s*#|\d\s*\"|\bDN\s*\d|\bANSI|B16\.5|\bRF\b|\bWN\b")
SECTION_HEADING = re.compile(r"SKIRT (?:VENTS?|OPENINGS?)|ACCESSORIES|NOTES?")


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


# A cell whose value does not fit its column's header is read by its shape: `RF` under `TYPE` is
# a facing, `16,6` under `SCHEDULE / THICKNESS` a wall thickness.
QUALIFYING_COLUMNS = {"standard", "remarks"}
SHAPE_FALLBACK = {"flange_type": "facing", "schedule": "wall_thickness", "standard": "flange_type"}
CELL_PARSERS = {
    "size": (parse_nominal_size, "DN", "size_dn"),
    "rating": (parse_rating, None, "rating"),
    "facing": (parse_facing, None, "facing"),
    "flange_type": (parse_flange_type, None, "flange_type"),
    "schedule": (parse_schedule, None, "schedule"),
    "wall_thickness": (parse_wall, "mm", "wall_thickness"),
    "standard": (parse_flange_standard, None, "standard"),
    "remarks": (parse_cover, None, "cover"),
    "service": (lambda t: t.strip() or None, None, "service"),
    "elevation": (lambda t: parse_length(t, elevation=True), "mm", "elevation"),
    "elevation_local": (parse_length, "mm", "elevation"),
    "orientation": (parse_angle, "deg", "orientation"),
    "projection": (parse_length, "mm", "projection"),
    "radius": (parse_length, "mm", "offset"),
}


def _known(row: list[Token]) -> list[tuple[str, Token]]:
    return [
        (name, t) for t in row if (name := column_for(normalize(t.text), ocr=t.method == "ocr"))
    ]


def _is_anchor(row: list[Token]) -> bool:
    """A header line: enough distinct column names, at least two of them readable values."""
    names = {name for name, _ in _known(row)}
    return len(names) >= MIN_HEADER_COLUMNS and len(names - {"mark"}) >= 2


def _table_span(anchor: list[Token]) -> tuple[float, float]:
    xs = sorted(t.cx for _, t in _known(anchor))
    spacing = (xs[-1] - xs[0]) / max(1, len(xs) - 1)
    return xs[0] - TABLE_MARGIN * spacing, xs[-1] + TABLE_MARGIN * spacing


def _ruled_span(
    page: Page, body: list[list[Token]], columns: list[Column], span: tuple[float, float]
) -> tuple[float, float]:
    """A ruled table ends at its own borders. Tables drawn side by side share header baselines,
    so the span guessed from the header words can reach into the neighbours (a materials list on
    the left, a loads table on the right) and push their words in front of the marks. The row
    rules through the first data row's mark cell give the table's real width."""
    for column in (c for c in columns if c.name == "mark"):
        mark = next(
            (
                t
                for row in body[:3]
                for t in row
                if column.x0 <= t.cx < column.x1 and _first_mark([t])
            ),
            None,
        )
        if mark is None:
            continue
        near = [
            s
            for s in page.segments
            if s.horizontal and abs(s.y0 - mark.cy) < RULE_SEARCH_HEIGHTS * mark.height
        ]
        # The narrowest rule that is still a table row: a neighbouring table drawn against this
        # one can continue some of its rules, and a lone cell border is not the table's width.
        least = MIN_TABLE_COLUMNS * (column.x1 - column.x0)
        runs = [_rule_run(near, s, mark.cx) for s in near if _covers(s, mark.cx)]
        runs = [r for r in runs if r[1] - r[0] >= least]
        if not runs:
            return span
        left, right = min(runs, key=lambda r: r[1] - r[0])
        return max(span[0], left - SAME_RULING_PT), min(span[1], right + SAME_RULING_PT)
    return span


def _covers(segment: Segment, x: float) -> bool:
    return min(segment.x0, segment.x1) <= x <= max(segment.x0, segment.x1)


def _rule_run(segments: list[Segment], start: Segment, x: float) -> tuple[float, float]:
    """Extent of the rule through `x`: collinear pieces touching end to end are one rule (some
    exports draw a table's row rules one cell at a time)."""
    same_line = sorted(
        (min(s.x0, s.x1), max(s.x0, s.x1)) for s in segments if abs(s.y0 - start.y0) < AXIS_TOL
    )
    left = right = x
    grown = True
    while grown:
        grown = False
        for x0, x1 in same_line:
            if (
                x0 <= right + SAME_RULING_PT
                and x1 >= left - SAME_RULING_PT
                and (x0 < left or x1 > right)
            ):
                left, right, grown = min(left, x0), max(right, x1), True
    return left, right


def _inside(row: list[Token], span: tuple[float, float]) -> list[Token]:
    return [t for t in row if span[0] <= t.cx <= span[1]]


def _mark_text(token: Token) -> str:
    text = normalize(token.text).strip("|[]()'")
    text = re.sub(r"\((?:DELETED|HOLD)\)$", "", text)
    if token.method == "ocr":
        text = re.sub(r"[\"&)*.]+$", "", text)  # a revision tick read as `M3”`, `N8&`
        text = re.sub(r"^TM(?=\d)", "T", text)  # `™1`: a T read as the trademark sign
        if re.fullmatch(r"[A-Z]{1,2}[IL]", text):
            text = text[:-1] + "1"
    return text


def _garbled_mark(row: list[Token]) -> tuple[list[str], Token] | None:
    """An OCR'd first cell that should be a mark but does not read as one (`Ne`, `NO`, `Tm`:
    revision ticks over the digit), in a row that is clearly a nozzle (it has a size or a
    rating). It stays a placeholder `?<letter>` that the page resolves against its bubbles
    (resolve_garbled_marks)."""
    token = row[0]
    text = _mark_text(token)
    if token.method != "ocr" or marks_of(text) or not GARBLED_MARK.fullmatch(text):
        return None
    if not NOZZLE_ROW.search(normalize(text_of(row))):
        return None
    return [f"{GARBLED}{text[0]}{round(token.cy)}"], token  # one placeholder per row


def resolve_garbled_marks(found: list[Candidate], drawn: set[str]) -> list[Candidate]:
    """Name each placeholder row after the drawn mark of its letter that the table lacks, in
    table order: the first such mark past the last one of that letter read above it. A row
    with no such mark is dropped, as before."""
    read = {c.path.split(".")[1] for c in found}
    missing = sorted(
        (m for m in drawn - read if re.fullmatch(r"[A-Z]\d+", m)), key=lambda m: int(m[1:])
    )
    names: dict[str, str | None] = {}
    last: dict[str, int] = {}
    for candidate in found:
        mark = candidate.path.split(".")[1]
        if not mark.startswith(GARBLED):
            if re.fullmatch(r"[A-Z]\d+", mark):
                last[mark[0]] = int(mark[1:])
            continue
        if mark in names:
            continue
        letter = mark[len(GARBLED)]
        name = next(
            (m for m in missing if m[0] == letter and int(m[1:]) > last.get(letter, 0)), None
        )
        if name:
            missing.remove(name)
            last[letter] = int(name[1:])
        names[mark] = name
    resolved = []
    for candidate in found:
        mark = candidate.path.split(".")[1]
        if not mark.startswith(GARBLED):
            resolved.append(candidate)
            continue
        name = names.get(mark)
        if name:
            candidate.path = candidate.path.replace(f".{mark}.", f".{name}.", 1)
            resolved.append(candidate)
    return resolved


def _first_mark(row: list[Token]) -> tuple[list[str], Token] | None:
    for i, token in enumerate(row):
        text = _mark_text(token)
        if MATERIAL_SPEC.fullmatch(text):
            continue  # `SA-516` of a materials list under the schedule is not a nozzle mark
        marks = marks_of(text)
        if not marks:
            continue
        # `M1-3; M5-6` in one cell: a list goes on past the `;` or `,` closing a token.
        for after in row[i + 1 :]:
            if not text.endswith((";", ",")) or not (more := marks_of(_mark_text(after))):
                break
            marks, text = marks + more, _mark_text(after)
        return marks, token
    return None


def _numbered_under(row: list[Token], mark_headers: list[Token]) -> bool:
    """A position number right under the mark header: the first data row of a numbered table."""
    for header in mark_headers:
        reach = max(header.bbox[2] - header.bbox[0], header.height)
        token = next((t for t in row if abs(t.cx - header.cx) <= reach), None)
        if token and re.fullmatch(r"\d{1,4}[A-Z]?", normalize(token.text)):
            return True
    return False


def _numeric_mark(row: list[Token], columns: list[Column]) -> tuple[list[str], Token] | None:
    """A position number (`781`) names a connection when it stands in the table's mark column:
    machine packages number their connections instead of lettering them."""
    for column in (c for c in columns if c.name == "mark"):
        token = next((t for t in row if column.x0 <= t.cx < column.x1), None)
        if token and re.fullmatch(r"\d{1,4}[A-Z]?", normalize(token.text)):
            return [normalize(token.text)], token
    return None


def _header_band(
    page_rows: list[list[Token]], at: int, span, top_bound: float | None = None
) -> tuple[list[Token], int]:
    """Header tokens around the anchor line, and the index of the first row after the header."""
    height = max(t.height for t in page_rows[at])
    band = list(_inside(page_rows[at], span))
    top_y = page_rows[at][0].cy
    for row in reversed(page_rows[:at]):
        if top_bound is not None and row[0].cy < top_bound:
            break
        if top_y - row[0].cy > HEADER_ROW_GAP * height:
            break
        if _schedule_caption(row):
            break
        band += _inside(row, span)
        top_y = row[0].cy
    end = at + 1
    mark_headers = [t for name, t in _known(page_rows[at]) if name == "mark"]
    while end < len(page_rows) and end - at <= MAX_HEADER_ROWS_BELOW:
        row = _inside(page_rows[end], span)
        if row and (_first_mark(row) or _numbered_under(row, mark_headers)):
            break
        if not _schedule_caption(row):
            band += row
        end += 1
    return band, end


def _schedule_caption(row: list[Token]) -> bool:
    text = normalize(text_of(row))
    return not _is_anchor(row) and bool(
        re.search(TABLE_TITLES["nozzle_schedule"], text)
        or re.fullmatch(r"TANK (?:SHELL|ROOF)\s*-?\s*NOZZLES", text)
    )


def _column_name(tokens: list[Token]) -> str:
    """The first value column a header cell names; `mark` only when it names nothing else."""
    ordered = sorted(tokens, key=lambda t: (t.cy, t.bbox[0]))
    names = [n for t in ordered if (n := column_for(normalize(t.text), ocr=t.method == "ocr"))]
    values = [n for n in names if n != "mark"]
    if "LOCAL" in normalize(text_of(ordered)):
        return "elevation_local"
    # `FLANGE RATING` is a rating column: words that only qualify (flange, remarks) give way to
    # a column that names a value.
    specific = [n for n in values if n not in QUALIFYING_COLUMNS]
    return (specific or values or names or [OTHER])[0]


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


def _from_mark_ruling(page: Page, anchor: list[Token], span: tuple[float, float]):
    """A ruled schedule starts at the ruling left of its mark column: the text of a table
    drawn beside it would otherwise sit in front of the mark that leads each row. Only where
    the mark header sits in a ruled cell, with a ruling before the next header too: prose that
    happens to name the columns has none."""
    known = _known(anchor)
    marks = [t for name, t in known if name == "mark"]
    if not marks:
        return span
    mark = min(marks, key=lambda t: t.bbox[0])
    after = min((t.bbox[0] for _, t in known if t.bbox[0] > mark.bbox[2]), default=span[1])
    rulings = _rulings(page, span, mark.cy)
    left = [x for x in rulings if x < mark.bbox[0]]
    if not left or not any(mark.bbox[2] < x < after for x in rulings):
        return span
    return max(left), span[1]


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
    name = column_for(normalize(token.text), ocr=token.method == "ocr")
    if name and name != "mark":
        anchors = [(column_for(normalize(t.text), ocr=t.method == "ocr"), t) for t in cell]
        if any(
            other_name not in {None, "mark", name}
            and abs(other.cx - token.cx) > 2 * max(other.height, token.height)
            for other_name, other in anchors
        ):
            return False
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
    groups = [[t] for t in rest] if ruled else [p for row in rows(rest) for p in phrases(row)]
    for phrase in groups:
        centre = (phrase[0].bbox[0] + phrase[-1].bbox[2]) / 2
        column = min(columns, key=lambda c: c.distance(centre))
        if column.name in CELL_PARSERS:
            cells.setdefault(column.name, []).extend(phrase)
    return cells


def _row_candidates(
    page: Page, mark: str, cells: dict[str, list[Token]], row: list[Token], columns: list[Column]
) -> list[Candidate]:
    found = []
    service = cells.get("service", [])
    for at in range(1, len(service)):
        if SECTION_HEADING.fullmatch(normalize(text_of(service[at:]))):
            row = [t for t in row if t not in service[at:]]
            cells["service"] = service[:at]
            break
    raw_row = normalize(text_of(row))
    state = "deleted" if "DELETED" in raw_row else "hold" if "HOLD" in raw_row else "active"
    # A skin thermocouple has no flange (`SKIN TEMPERATURE`, or over two lines `Skin`
    # `Transmitter` `Temperature`).
    skin = re.search(r"\bSKIN\b", raw_row) and re.search(r"\bTEMPERATURE\b", raw_row)
    kind = "surface_sensor" if skin else "nozzle"
    row_source = Source(
        document=page.document,
        page=page.number,
        bbox=union_bbox([t.bbox for t in row]),
        raw_text=text_of(row),
        method="ocr" if any(t.method == "ocr" for t in row) else "pdf_text",
        component="nozzle",
        region_kind="nozzle_schedule",
    )
    if re.search(
        r"NAME\s*PLATE|LIFTING|EARTHING|GROUNDING|STIFFENING|SADDLE"
        r"|SKIRT (?:SUPPORT|ACCESS|VENT|OPENING)|ANCHOR (?:CHAIRS?|BOLTS?)|DECK\s*PLATE\s*SUPPORT",
        raw_row,
    ):
        return [Candidate(f"nozzles.{mark}.kind", "auxiliary", None, row_source, "table")]
    found += [
        Candidate(f"nozzles.{mark}.state", state, None, row_source, "table"),
        Candidate(f"nozzles.{mark}.kind", kind, None, row_source, "table"),
    ]
    if state == "deleted":
        return found
    if cells.get("elevation_local"):
        cells.pop("elevation", None)
    for column, tokens in cells.items():
        parser, unit, field_name = CELL_PARSERS[column]
        header_tokens = [t for c in columns if c.name == column for t in c.tokens]
        header = normalize(text_of(header_tokens))
        if column == "elevation_local":
            anchor = next((t for t in header_tokens if "LOCAL" in normalize(t.text)), None)
            numeric = [t for t in tokens if numbers(normalize(t.text))]
            if anchor and numeric:
                tokens = [min(numeric, key=lambda t: abs(t.cx - anchor.cx))]
        raw = text_of(tokens)
        values = numbers(normalize(raw))
        value = (
            values[0] if field_name == "elevation" and "MM" in header and values else parser(raw)
        )
        if value is None and column in SHAPE_FALLBACK:
            parser, unit, field_name = CELL_PARSERS[SHAPE_FALLBACK[column]]
            value = parser(raw)
        if value is None:
            continue
        source = Source(
            document=page.document,
            page=page.number,
            bbox=union_bbox([t.bbox for t in tokens]),
            raw_text=raw,
            method="ocr" if any(t.method == "ocr" for t in tokens) else "pdf_text",
            component="nozzle",
            region_kind="nozzle_schedule",
        )
        if field_name == "elevation":
            source.reference = (
                "base"
                if column == "elevation_local"
                else ("tangent" if "T.L" in header or "TL" in header else None)
            )
        if field_name == "projection":
            source.reference = (
                "shell_face"
                if "SHELL" in header or "LENGTH" in header or "LONGITUD" in header
                else "axis"
                if re.search(r"CENTER|CENTRE|AXIS|EJE", header)
                else None
            )
        found.append(
            Candidate(
                f"nozzles.{mark}.{field_name}",
                value,
                unit,
                source,
                "table",
                -0.25 if state == "hold" else 0.0,
            )
        )
        # A combined cell (`WN RF`, `ANSI B16.5 RF`, `WN RF Serie B`) also gives the facing and
        # the standard when the row has no column of its own for them.
        if column in ("flange_type", "standard") and "facing" not in cells:
            facing = facing_in_type(raw) or parse_facing(raw)
            if facing:
                found.append(Candidate(f"nozzles.{mark}.facing", facing, None, source, "table"))
        if column == "flange_type" and "standard" not in cells:
            standard = parse_flange_standard(raw)
            if standard:
                found.append(Candidate(f"nozzles.{mark}.standard", standard, None, source, "table"))
    return found


def _sub_heading(row: list[Token]) -> bool:
    """A short line of words that splits a schedule into groups (`Shell`, `Internal Floating
    Roof (Note 30)`): the table goes on after it. Notes and the next table's rows carry
    numbers or many words; another table's title ends this one."""
    text = re.sub(r"\(NOTES?[^)]*\)", "", normalize(text_of(row))).strip()
    if any(re.search(pattern, text) for pattern in TABLE_TITLES.values()):
        return False
    return bool(re.fullmatch(r"[A-Z][A-Z /&-]*", text)) and len(text.split()) <= SUB_HEADING_WORDS


def _table_body(
    page: Page, body: list[list[Token]], columns: list[Column], span, ruled: bool
) -> list[Candidate]:
    row_height = max(t.height for c in columns for t in c.tokens)
    # Position numbers count as marks only in a numbered table: next to lettered marks a bare
    # number is a revision triangle or a note call-out.
    numbered = not any(_first_mark(_inside(r, span)[:2]) for r in body)
    last_y = None
    found: list[Candidate] = []
    pending: tuple[list[str], Token, list[Token]] | None = None

    def flush() -> None:
        if pending:
            marks, token, row = pending
            for mark in marks:
                found.extend(
                    _row_candidates(page, mark, _cells(row, columns, token, ruled), row, columns)
                )

    table_y = None  # the last line of the table: a sub-heading keeps it going
    for page_row in body:
        row = _inside(page_row, span)
        if not row:
            continue
        if table_y is not None and row[0].cy - table_y > ROW_GAP_LIMIT * row_height:
            break
        # The mark leads its row; later marks are descriptions.
        first = (
            _first_mark(row[:2])
            or (numbered and _numeric_mark(row[:2], columns))
            or _garbled_mark(row)
            or None
        )
        if first is None:
            if pending and last_y is not None and row[0].cy - last_y < HEADER_ROW_GAP * row_height:
                pending[2].extend(row)
            if table_y is not None and _sub_heading(row):
                table_y = row[0].cy
            continue  # wrapped description or a sub-header line
        flush()
        marks, token = first
        last_y = table_y = row[0].cy
        pending = (marks, token, list(row))
    flush()
    return found


def _cell_rows(page: Page, body: list[list[Token]], columns: list[Column]) -> list[list[Token]]:
    """A multiline cell belongs to its physical row, regardless of its text baseline."""
    mark = next((c for c in columns if c.name == "mark"), columns[0])
    middle = (mark.x0 + mark.x1) / 2
    top = min(t.bbox[1] for row in body for t in row)
    borders = sorted(
        {
            round(s.y0, 2)
            for s in page.segments
            if s.horizontal
            and min(s.x0, s.x1) <= middle <= max(s.x0, s.x1)
            and s.length >= (mark.x1 - mark.x0) * 0.8
            and s.y0 >= top - 20
        }
    )
    if len(borders) < 3:
        return body
    groups = []
    tokens = [t for row in body for t in row]
    for low, high in zip(borders, borders[1:], strict=False):
        group = [t for t in tokens if low < t.cy < high]
        if group:
            groups.append(sorted(group, key=lambda t: (t.bbox[0], t.cy)))
    return groups


def _merge_header_lines(page_rows: list[list[Token]]) -> list[list[Token]]:
    """The first run of close lines that together name the columns, joined into one line: a
    header whose names sit on several baselines has no line that is a header on its own."""
    for first in range(len(page_rows)):
        merged = list(page_rows[first])
        for last in range(first + 1, min(len(page_rows), first + 1 + MAX_HEADER_ROWS_BELOW)):
            line = page_rows[last]
            gap = line[0].cy - page_rows[last - 1][0].cy
            if gap > HEADER_ROW_GAP * max(t.height for t in line):
                break
            merged += line
            if _is_anchor(merged):
                joined = sorted(merged, key=lambda t: t.bbox[0])
                return [*page_rows[:first], joined, *page_rows[last + 1 :]]
    return page_rows


def _read_schedule(page: Page, explicit: bool) -> list[Candidate]:
    page_rows = rows(page.tokens)
    if explicit and not any(_is_anchor(row) for row in page_rows):
        page_rows = _merge_header_lines(page_rows)
    found: list[Candidate] = []
    i = 0
    while i < len(page_rows):
        if not _is_anchor(page_rows[i]):
            i += 1
            continue
        names = {name for name, _ in _known(page_rows[i])}
        if not explicit and not names & {"facing", "service", "elevation", "projection"}:
            i += 1
            continue
        anchor = page_rows[i]
        span = _from_mark_ruling(page, anchor, _table_span(anchor))
        left = min(t.bbox[0] for _, t in _known(anchor))
        right = max(t.bbox[2] for _, t in _known(anchor))
        top_bound = max(
            (
                s.y0
                for s in page.segments
                if s.horizontal
                and min(s.x0, s.x1) <= left
                and max(s.x0, s.x1) >= right
                and s.y0 < min(t.cy for t in anchor)
            ),
            default=None,
        )
        band, end = _header_band(page_rows, i, span, top_bound)
        if end >= len(page_rows):
            break
        columns, ruled = _columns(page, band, span, page_rows[end][0].cy)
        body = page_rows[end:]
        section = next(
            (
                at
                for at, row in enumerate(body)
                if SECTION_HEADING.fullmatch(normalize(text_of(_inside(row, span))))
            ),
            len(body),
        )
        body = body[:section]
        if not body:
            i = end
            continue
        if ruled:
            span = _ruled_span(page, body, columns, span)
            body = _cell_rows(page, body, columns)
        found += _table_body(page, body, columns, span, ruled)
        i = end
    return found


def nozzle_table(page: Page) -> list[Candidate]:
    context = DrawingContext(page)
    regions = [r for r in context.regions if r.kind == "nozzle_schedule"]
    if regions:
        return [
            candidate
            for region in regions
            for candidate in _read_schedule(
                replace(page, tokens=[t for t in page.tokens if region.contains(t)]), True
            )
        ]
    return _read_schedule(page, False)
