"""Group located tokens into rows and phrases, and read `LABEL: value` pairs from them."""

from __future__ import annotations

import re
from collections.abc import Callable
from statistics import median

from ga2model.extract.candidates import Candidate
from ga2model.extract.units import (
    normalize,
    numbers,
    parse_length,
    parse_mass,
    parse_pressure,
    parse_temperature,
)
from ga2model.extract.vocab import (
    EQUIPMENT_TYPES,
    FIELDS,
    HEAD_KINDS,
    LEARNED_LABELS,
    SUPPORT_KINDS,
    FieldSpec,
    keyword_match,
    material_grade,
)
from ga2model.ingest import Page, Token, union_bbox
from ga2model.schema import Source

ROW_TOL = 0.5  # fraction of the median token height
PHRASE_GAP = 1.2  # gap larger than this many token heights starts a new phrase
VALUE_LOOKAHEAD = 6
VALUE_SEPARATORS = {":", "=", "-", "–"}
FOOTNOTE = re.compile(r"^\(?\d{1,2}\)$")  # `2)` after a label points to a note, it is not the value
# A unit written between a label and its value: `(kg)`, `mm`, `barg`, and `(kg):` when the sheet
# repeats the separator after the unit (`Empty weight: (kg): 245800`).
UNIT_TEXT = re.compile(r"[\s°A-Z0-9²³/().%_:-]+")
UNIT_WORD = re.compile(r"[A-Z°]")  # the value already carries its unit
REVISION_MARK = re.compile(r"\d{1,2}")  # a revision triangle's number between value and unit
# A value cell is a number and its unit: one with more words is a sentence (`A PRESION EXTERIOR
# FORCES AND MOMENTS...` after `TEMPERATURA DE DISENO`), not this label's value.
MAX_VALUE_WORDS = 2
WORD = re.compile(r"\b[A-ZÑ]{3,}\b")
UNIT_WORDS = {"DEG", "BAR", "BARG", "PSI", "PSIG", "MPA", "KPA", "TON", "TONS", "TONNES", "LBS"}
# A unit written after the value in its own cell (`3.5 | kg/cm2(g)`): only known units, since a
# bilingual table's next cell is the label again in Spanish.
TRAILING_UNIT = re.compile(
    r"KG\s*/\s*CM\s*[2²?]\s*(?:\(\s*(?:G|BARG?)\s*\)|G)?|BAR\s*\(?\s*G?\s*\)?|PSI\s*\(?\s*G?\s*\)?|"
    r"[MK]PA\s*\(?\s*G?\s*\)?|°\s*[CF]|DEG\s*[CF]"
)
# A material described in words (`Killed Carbon Steel`) loses to one written as a grade.
DESCRIPTION_PENALTY = -0.2


def rows(tokens: list[Token]) -> list[list[Token]]:
    """Horizontal tokens grouped by baseline, each row sorted left to right."""
    flat = sorted((t for t in tokens if not t.vertical), key=lambda t: (t.cy, t.bbox[0]))
    if not flat:
        return []
    tol = ROW_TOL * median(t.height for t in flat)
    grouped: list[list[Token]] = [[flat[0]]]
    for token in flat[1:]:
        row = grouped[-1]
        if abs(token.cy - median(t.cy for t in row)) <= tol:
            row.append(token)
        else:
            grouped.append([token])
    return [sorted(row, key=lambda t: t.bbox[0]) for row in grouped]


def phrases(row: list[Token]) -> list[list[Token]]:
    if not row:
        return []
    out: list[list[Token]] = [[row[0]]]
    for prev, token in zip(row, row[1:], strict=False):
        if prev.vertical:
            gap = (
                prev.bbox[1] - token.bbox[3]
                if prev.direction[1] < 0
                else token.bbox[1] - prev.bbox[3]
            )
        else:
            gap = token.bbox[0] - prev.bbox[2]
        if gap > PHRASE_GAP * max(prev.text_height, token.text_height):
            out.append([token])
        else:
            out[-1].append(token)
    return out


def oriented_rows(tokens: list[Token]) -> list[list[Token]]:
    """Read rotated expressions in their own direction, before interpreting their meaning."""
    result = rows(tokens)
    for sign in (-1, 1):
        vertical = [t for t in tokens if t.vertical and (t.direction[1] < 0) == (sign < 0)]
        if not vertical:
            continue
        tolerance = ROW_TOL * median(t.text_height for t in vertical)
        groups: list[list[Token]] = []
        for token in sorted(vertical, key=lambda t: (t.cx, sign * t.cy)):
            if groups and abs(token.cx - median(t.cx for t in groups[-1])) <= tolerance:
                groups[-1].append(token)
            else:
                groups.append([token])
        result.extend(sorted(group, key=lambda t: sign * t.cy) for group in groups)
    return result


def text_of(tokens: list[Token]) -> str:
    return " ".join(t.text for t in tokens)


def label_length(words: list[str], label: str) -> int:
    """Number of words the label covers at the start of `words`, or 0."""
    label_words = label.split()
    if len(words) < len(label_words):
        return 0
    for word, expected in zip(words, label_words, strict=False):
        if word.rstrip(":") != expected.rstrip(":"):
            return 0
    return len(label_words)


def _canonical(table: dict[str, tuple[str, ...]]) -> Callable[[str], str | None]:
    return lambda text: keyword_match(normalize(text), table)


PARSERS: dict[str, Callable[[str], float | str | None]] = {
    "length": parse_length,
    "elevation": lambda t: parse_length(t, elevation=True),
    "mass": parse_mass,
    "pressure": parse_pressure,
    "temperature": parse_temperature,
    "text": lambda t: t.strip(" :") or None,
    "head_kind": _canonical(HEAD_KINDS),
    "support_kind": _canonical(SUPPORT_KINDS),
    "equipment_type": _canonical(EQUIPMENT_TYPES),
}
UNITS = {
    "length": "mm",
    "elevation": "mm",
    "mass": "kg",
    "pressure": "barg",
    "temperature": "degC",
}


def parse_field(spec: FieldSpec, text: str) -> tuple[float | str, str | None] | None:
    norm = normalize(text)
    if spec.path == "design.material" and not re.search(
        r"\b(?:SA\s*-?\s*\d|ASTM|AISI|UNS|SS\s*\d|S\d{3}|CS\b|STAINLESS|CARBON STEEL)", norm
    ):
        return None
    # An equipment tag carries a number (`BF-C-0003`, `62T02`): `EQUIPO: a presion.` is prose.
    if spec.path == "tag" and not re.search(r"\d", norm):
        return None
    if spec.path == "design.code" and not re.search(
        r"\b(?:ASME|API|(?:DIN\s*)?EN\s*\d|BS\s*\d|PD\s*\d)", norm
    ):
        return None
    value = PARSERS[spec.kind](text)
    return None if value is None else (value, UNITS.get(spec.kind))


def _meaningful(tokens: list[Token]) -> list[Token]:
    return [t for t in tokens if t.text not in VALUE_SEPARATORS and not FOOTNOTE.match(t.text)]


def _value_tokens(
    spec: FieldSpec, phrase: list[Token], covered: int, row_phrases, index: int
) -> list[Token]:
    units: list[Token] = []
    following = row_phrases[index + 1 : index + 1 + VALUE_LOOKAHEAD]
    for offset, tokens in enumerate([phrase[covered:], *following]):
        meaningful = _meaningful(tokens)
        if not meaningful:
            continue
        words = [normalize(t.text) for t in meaningful]
        if any(label_length(words, lb) for field in FIELDS for lb in field.labels):
            break
        raw = text_of(meaningful)
        words = [w for w in WORD.findall(normalize(raw)) if w not in UNIT_WORDS]
        if spec.kind in UNITS and len(words) > MAX_VALUE_WORDS:
            break
        if spec.kind in UNITS and not numbers(normalize(raw)):
            if UNIT_TEXT.fullmatch(normalize(raw)):
                units.extend(meaningful)
                continue
            break
        candidate = [*meaningful, *units]
        if parse_field(spec, text_of(candidate)) is None:
            break
        after = row_phrases[index + offset + 1 : index + offset + 3]
        return candidate + _trailing_unit(spec, candidate, after)
    return []


def _trailing_unit(spec: FieldSpec, value: list[Token], after: list[list[Token]]) -> list[Token]:
    """The unit cell right after a bare number (`3.5 | kg/cm2(g)`, or `8,26 | 1 | kg/cm2(g)`
    with a revision mark between them), for fields with units."""
    if spec.kind not in UNITS or UNIT_WORD.search(normalize(text_of(value))):
        return []
    for cell in map(_meaningful, after):
        # The unit may share its cell with the Spanish label: `kg/cm2(bar) PRESION ...`.
        for end in range(len(cell), 0, -1):
            if TRAILING_UNIT.fullmatch(normalize(text_of(cell[:end]))):
                return cell[:end]
        if not REVISION_MARK.fullmatch(normalize(text_of(cell))):
            return []
    return []


def _weight_series(page: Page, row: list[Token]) -> list[Candidate]:
    text = normalize(text_of(row))
    if not re.search(r"WEIGHT\s+EMPTY\s*/\s*OPERATION\s*/\s*FULL", text):
        return []
    values = numbers(text.split("FULL", 1)[1])
    if len(values) != 3:
        return []
    source = Source(
        document=page.document,
        page=page.number,
        bbox=union_bbox([t.bbox for t in row]),
        raw_text=text_of(row),
        method=row[0].method,
        region_kind="design_data",
    )
    return [
        Candidate(f"weights.{kind}", value, "kg", source, "label")
        for kind, value in zip(("empty", "operating", "full"), values, strict=True)
    ]


def labelled_values(page: Page, method: str = "pdf_text") -> list[Candidate]:
    """`LABEL: value` (same phrase) or `LABEL | value` (next phrase on the row) readings."""
    found: list[Candidate] = []
    for row in rows(page.tokens):
        found += _weight_series(page, row)
        row_phrases = phrases(row)
        for index, phrase in enumerate(row_phrases):
            words = [normalize(t.text) for t in phrase]
            for spec in FIELDS:
                matched = next(
                    ((lb, n) for lb in spec.labels if (n := label_length(words, lb))), None
                )
                if matched is None:
                    continue
                label, covered = matched
                value_tokens = _value_tokens(spec, phrase, covered, row_phrases, index)
                if not value_tokens:
                    continue
                raw = text_of(value_tokens)
                parsed = parse_field(spec, raw)
                if parsed is None:
                    continue
                source = Source(
                    document=page.document,
                    page=page.number,
                    bbox=union_bbox([t.bbox for t in [*phrase[:covered], *value_tokens]]),
                    raw_text=f"{text_of(phrase[:covered])}: {raw}",
                    method="ocr" if any(t.method == "ocr" for t in value_tokens) else method,
                    rule=LEARNED_LABELS.get((spec.path, label)),
                )
                value, bonus = parsed[0], 0.0
                if spec.path == "design.material":
                    grade = material_grade(raw)
                    value, bonus = (grade, 0.0) if grade else (value, DESCRIPTION_PENALTY)
                found.append(Candidate(spec.path, value, parsed[1], source, "label", bonus))
    return found
