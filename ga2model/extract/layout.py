"""Group located tokens into rows and phrases, and read `LABEL: value` pairs from them."""

from __future__ import annotations

import re
from collections.abc import Callable
from statistics import median

from ga2model.extract.candidates import Candidate
from ga2model.extract.units import (
    normalize,
    parse_length,
    parse_mass,
    parse_pressure,
    parse_temperature,
)
from ga2model.extract.vocab import (
    EQUIPMENT_TYPES,
    FIELDS,
    HEAD_KINDS,
    SUPPORT_KINDS,
    FieldSpec,
    keyword_match,
)
from ga2model.ingest import Page, Token, union_bbox
from ga2model.schema import Source

ROW_TOL = 0.5  # fraction of the median token height
PHRASE_GAP = 1.2  # gap larger than this many token heights starts a new phrase
VALUE_SEPARATORS = {":", "=", "-", "–"}
FOOTNOTE = re.compile(r"^\(?\d{1,2}\)$")  # `2)` after a label points to a note, it is not the value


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
    out: list[list[Token]] = [[row[0]]]
    for prev, token in zip(row, row[1:], strict=False):
        if token.bbox[0] - prev.bbox[2] > PHRASE_GAP * max(prev.height, token.height):
            out.append([token])
        else:
            out[-1].append(token)
    return out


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
    value = PARSERS[spec.kind](text)
    return None if value is None else (value, UNITS.get(spec.kind))


def _meaningful(tokens: list[Token]) -> list[Token]:
    return [t for t in tokens if t.text not in VALUE_SEPARATORS and not FOOTNOTE.match(t.text)]


def _value_tokens(phrase: list[Token], covered: int, row_phrases, index) -> list[Token]:
    """The rest of the label's phrase, else the next phrase on the row that holds more than
    separators and footnote marks."""
    for tokens in [phrase[covered:], *row_phrases[index + 1 : index + 3]]:
        if meaningful := _meaningful(tokens):
            return meaningful
    return []


def labelled_values(page: Page, method: str = "pdf_text") -> list[Candidate]:
    """`LABEL: value` (same phrase) or `LABEL | value` (next phrase on the row) readings."""
    found: list[Candidate] = []
    for row in rows(page.tokens):
        row_phrases = phrases(row)
        for index, phrase in enumerate(row_phrases):
            words = [normalize(t.text) for t in phrase]
            for spec in FIELDS:
                covered = next((n for lb in spec.labels if (n := label_length(words, lb))), 0)
                if not covered:
                    continue
                value_tokens = _value_tokens(phrase, covered, row_phrases, index)
                if not value_tokens:
                    continue
                raw = text_of(value_tokens)
                parsed = parse_field(spec, raw)
                if parsed is None:
                    continue
                source = Source(
                    document=page.document,
                    page=page.number,
                    bbox=union_bbox([t.bbox for t in value_tokens]),
                    raw_text=raw,
                    method=method,
                )
                found.append(Candidate(spec.path, parsed[0], parsed[1], source, "label"))
    return found
