"""Nozzle schedule by header anchoring: find the header row, then read rows column by column.

Works with or without ruling lines: columns are the x-ranges between header word centres.
"""

from __future__ import annotations

from dataclasses import dataclass

from ga2model.extract.candidates import Candidate
from ga2model.extract.layout import rows, text_of
from ga2model.extract.units import (
    normalize,
    parse_angle,
    parse_facing,
    parse_length,
    parse_nominal_size,
    parse_rating,
)
from ga2model.extract.vocab import MIN_HEADER_COLUMNS, NOZZLE_MARK, clean_mark, column_for
from ga2model.ingest import Page, Token, union_bbox
from ga2model.schema import Source

ROW_GAP_LIMIT = 3.0  # stop when the next row is further than this many row heights


@dataclass
class Column:
    name: str
    x0: float
    x1: float
    centre: float


def _header_columns(row: list[Token]) -> list[Column] | None:
    named = [(column_for(normalize(t.text)), t) for t in row]
    named = [(name, t) for name, t in named if name]
    names = {name for name, _ in named}
    if len(names) < MIN_HEADER_COLUMNS or "mark" not in names:
        return None
    merged: list[tuple[str, list[Token]]] = []
    for name, token in named:
        if merged and merged[-1][0] == name:
            merged[-1][1].append(token)
        else:
            merged.append((name, [token]))
    centres = [(name, sum(t.cx for t in toks) / len(toks)) for name, toks in merged]
    # Outer columns extend one header spacing beyond their centre, so text of the drawing that
    # shares a baseline with a table row is not pulled into the table.
    spacing = (centres[-1][1] - centres[0][1]) / max(1, len(centres) - 1)
    columns = []
    for i, (name, centre) in enumerate(centres):
        left = (centres[i - 1][1] + centre) / 2 if i else centre - spacing
        right = (centre + centres[i + 1][1]) / 2 if i + 1 < len(centres) else centre + spacing
        columns.append(Column(name, left, right, centre))
    return columns


def _cells(row: list[Token], columns: list[Column]) -> dict[str, list[Token]]:
    cells: dict[str, list[Token]] = {}
    for token in row:
        column = next((c for c in columns if c.x0 <= token.cx < c.x1), None)
        if column:
            cells.setdefault(column.name, []).append(token)
    return cells


CELL_PARSERS = {
    "size": (parse_nominal_size, "DN", "size_dn"),
    "rating": (parse_rating, None, "rating"),
    "facing": (parse_facing, None, "facing"),
    "service": (lambda t: t.strip() or None, None, "service"),
    "elevation": (lambda t: parse_length(t, elevation=True), "mm", "elevation"),
    "orientation": (parse_angle, "deg", "orientation"),
    "projection": (parse_length, "mm", "projection"),
}


def _row_candidates(page: Page, mark: str, cells: dict[str, list[Token]]) -> list[Candidate]:
    found = []
    for column, tokens in cells.items():
        if column not in CELL_PARSERS:
            continue
        parser, unit, field = CELL_PARSERS[column]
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
        found.append(Candidate(f"nozzles.{mark}.{field}", value, unit, source, "table"))
    return found


def nozzle_table(page: Page) -> list[Candidate]:
    page_rows = rows(page.tokens)
    found: list[Candidate] = []
    for i, header in enumerate(page_rows):
        columns = _header_columns(header)
        if columns:
            found += _table_body(page, page_rows[i + 1 :], columns, header)
    return found


def _table_body(
    page: Page, body: list[list[Token]], columns: list[Column], header: list[Token]
) -> list[Candidate]:
    row_height = max(t.height for t in header)
    last_y = header[0].cy
    found: list[Candidate] = []
    for row in body:
        if row[0].cy - last_y > ROW_GAP_LIMIT * row_height * 2:
            break
        cells = _cells(row, columns)
        if not cells:
            continue  # drawing text sharing the page height with the table, not a table row
        mark_text = normalize(text_of(cells.get("mark", [])))
        if not NOZZLE_MARK.match(mark_text):
            if found:
                break
            continue  # units / sub-header row right under the header
        last_y = row[0].cy
        found += _row_candidates(page, clean_mark(mark_text), cells)
    return found
