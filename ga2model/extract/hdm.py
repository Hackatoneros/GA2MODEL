"""Read the mechanical data sheet (HDM). Excel: label cell -> value cell (+ unit cell)."""

from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from ga2model.extract.candidates import Candidate
from ga2model.extract.ga import read_pages
from ga2model.extract.layout import label_length, parse_field
from ga2model.extract.tables import CELL_PARSERS
from ga2model.extract.units import normalize
from ga2model.extract.vocab import (
    FIELDS,
    MIN_HEADER_COLUMNS,
    NOZZLE_MARK,
    clean_mark,
    column_for,
)
from ga2model.ingest import load_pages
from ga2model.schema import Source

VALUE_LOOKAHEAD = 6  # cells to the right of a label searched for its value
UNIT_MAX_LEN = 10

Row = list[tuple[int, str]]  # (column index, cell text) of non-empty cells


def _sheet_rows(path: Path) -> dict[str, list[tuple[int, Row]]]:
    workbook = load_workbook(path, data_only=True, read_only=True)
    sheets = {}
    for sheet in workbook.worksheets:
        rows = []
        for r, cells in enumerate(sheet.iter_rows(values_only=True), start=1):
            row = [(c, str(v).strip()) for c, v in enumerate(cells, start=1) if v not in (None, "")]
            if row:
                rows.append((r, row))
        sheets[sheet.title] = rows
    workbook.close()
    return sheets


def _source(path: Path, sheet: str, row: int, col: int, raw: str) -> Source:
    cell = f"{sheet}!{get_column_letter(col)}{row}"
    return Source(document=path.name, cell=cell, raw_text=raw, method="excel")


def _label_unit(words: list[str], label: str) -> str | None:
    """The unit written in the label cell (`Design pressure (barg)`), '' if none, None if the
    cell is not exactly this label."""
    covered = label_length(words, label)
    rest = words[covered:]
    if not covered or not all(w.startswith("(") or w.endswith(")") for w in rest):
        return None
    return " ".join(rest).strip("()")


def _label_candidates(path: Path, sheet: str, r: int, row: Row) -> list[Candidate]:
    found = []
    for i, (_col, text) in enumerate(row):
        words = normalize(text).split()
        for spec in FIELDS:
            label_units = [u for lb in spec.labels if (u := _label_unit(words, lb)) is not None]
            if not label_units:
                continue
            following = row[i + 1 : i + 1 + VALUE_LOOKAHEAD]
            if not following:
                continue
            value_col, value_text = following[0]
            unit = following[1][1] if len(following) > 1 else ""
            unit = unit if 0 < len(unit) <= UNIT_MAX_LEN else label_units[0]
            raw = f"{value_text} {unit}".strip()
            parsed = parse_field(spec, raw)
            if parsed is None:
                continue
            source = _source(path, sheet, r, value_col, raw)
            found.append(Candidate(spec.path, parsed[0], parsed[1], source, "excel"))
    return found


def _nozzle_header(row: Row) -> dict[int, str] | None:
    columns = {col: name for col, text in row if (name := column_for(normalize(text)))}
    names = set(columns.values())
    return columns if len(names) >= MIN_HEADER_COLUMNS and "mark" in names else None


def _nozzle_candidates(path: Path, sheet: str, rows: list[tuple[int, Row]]) -> list[Candidate]:
    found: list[Candidate] = []
    header: dict[int, str] | None = None
    for r, row in rows:
        if header is None:
            header = _nozzle_header(row)
            continue
        cells = {header[c]: (c, t) for c, t in row if c in header}
        mark = normalize(cells.get("mark", (0, ""))[1])
        if not NOZZLE_MARK.match(mark):
            header = None
            continue
        for column, (col, text) in cells.items():
            if column not in CELL_PARSERS:
                continue
            parser, unit, field = CELL_PARSERS[column]
            value = parser(text)
            if value is None:
                continue
            source = _source(path, sheet, r, col, text)
            path_key = f"nozzles.{clean_mark(mark)}.{field}"
            found.append(Candidate(path_key, value, unit, source, "excel"))
    return found


def read_hdm(path: Path) -> list[Candidate]:
    if path.suffix.lower() not in {".xlsx", ".xlsm"}:
        return read_pages(load_pages(path))
    found: list[Candidate] = []
    for sheet, rows in _sheet_rows(path).items():
        for r, row in rows:
            found += _label_candidates(path, sheet, r, row)
        found += _nozzle_candidates(path, sheet, rows)
    return found
