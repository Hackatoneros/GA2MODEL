"""Main dimensions written as text on a GA: inside diameter, TL-TL length, shell thickness.

Real drawings write them as callouts or dimension labels, not as `LABEL: value` pairs:
`ID Ø1900 x 8mm`, `D.I. / I.D. Ø 4150`, `ØINT. 800mm`, `ø20000 inside tank`,
`14100 T.L. TO T.L.`, `5700(T.L. To T.L.)`, `4700 X 14100 (I.D. X TL-TL)`, and a lying column's
`DISTANCE FROM T.T.L. TO B.T.L.` with its number on the dimension line just above the label.
Readings below a plausible shell size (`I.D. ø50,8` is a pipe) are dropped, and so is an I.D.
written next to an O.D. (`20 THK x O.D. 5112 x I.D. 4752` describes a ring or a plate).
"""

from __future__ import annotations

import re

from ga2model.extract.candidates import Candidate
from ga2model.extract.context import DrawingContext
from ga2model.extract.layout import phrases, text_of
from ga2model.extract.units import normalize, to_float
from ga2model.ingest import Page, Token

MIN_SHELL_ID_MM = 300.0
MIN_TANGENT_MM = 500.0
MAX_SHELL_THICKNESS_MM = 200.0
MAX_SHELL_ID_MM = 100000.0
NEAR_LABEL_HEIGHTS = 3.0  # a dimension number this many text heights above/below its label

NUM = r"(\d[\d.,]*)"
_ID_WORD = r"(?:I\.?\s?D\.?|D\.?\s?I\.?|INT\.?|INS\.?|INSIDE|INTERIOR)"
_TL = r"T\.?\s?L\.?"
TL_LABEL = re.compile(
    rf"{_TL}\s*(?:TO|A|-)\s*{_TL}|T\.?\s?T\.?\s?L\.?\s*(?:TO|A)\s*B\.?\s?T\.?\s?L\.?"
    r"|BETWEEN TANGENTS|ENTRE TANGENTES|TANGENT LENGTH|LONGITUD ENTRE TANGENTES"
)
ID_PATTERNS = (
    re.compile(rf"\bINT\.?\s*TK\.?\s*[ØO#]?\s*{NUM}"),
    # `4700 X 14100 (I.D. X TL-TL)`: both values; the diameter is group 1.
    re.compile(rf"{NUM}\s*X\s*{NUM}\s*\(\s*I\.?\s?D\.?\s*X\s*{_TL}\s*-\s*{_TL}\s*\)"),
    # `ID Ø1900 x 8mm`, `D.I. / I.D. Ø 4150`, `INT.ø 4150`, `ID. 4700`
    re.compile(rf"\b{_ID_WORD}\s*(?:/\s*{_ID_WORD}\s*)?[:=]?\s*[ØO]?\s*{NUM}"),
    # `ØINT. 800mm`
    re.compile(rf"Ø\s*INT\.?\s*{NUM}"),
    # `ø20000 inside tank`
    re.compile(rf"Ø\s*{NUM}\s*(?:MM\s*)?(?:TANK\s+)?(?:INSIDE|INTERIOR)"),
    re.compile(rf"Ø\s*{NUM}\s*{_ID_WORD}"),
)
COMBINED_TL = re.compile(rf"{NUM}\s*X\s*{NUM}\s*\(\s*I\.?\s?D\.?\s*X\s*{_TL}\s*-\s*{_TL}\s*\)")
THICKNESS_AFTER_ID = re.compile(rf"\b{_ID_WORD}\s*Ø?\s*{NUM}\s*X\s*(\d+(?:[.,]\d+)?)\s*MM")
THICKNESS_LABEL = re.compile(rf"(?:THK\.?|THICKNESS|ESP\.?)\s*(?:M\.?\s*D\.?\s*C\.?\s*)?{NUM}")
PLATE_DIMENSIONS = re.compile(r"\b(\d{3,6})\s*X\s*(\d{1,3}(?:[.,]\d+)?)\b")
TL_BEFORE = re.compile(rf"{NUM}\s*\(?\s*(?:{TL_LABEL.pattern})")
TL_AFTER = re.compile(rf"(?:{TL_LABEL.pattern})\s*\)?\s*[:=]?\s*(?:\(?\d{{1,2}}\)\s*)?{NUM}")
PLAIN_NUMBER = re.compile(r"\d[\d.,]*")
# An outside diameter in the same text means the I.D. describes a ring, plate or nozzle part,
# not the shell: `O.D. 5112 x I.D. 4752`, or the Spanish `ØEXT.892; ØINT.825` / `D.E.`.
OUTSIDE_DIAMETER = re.compile(r"\bO\.?\s?D\.?(?![A-Z])|\bD\.\s?E\.|(?:Ø\s?|\b)EXT(?:\.|ERIOR\b)")
# A label that names another part is that part's diameter (`Ø 2246 BASE RING I.D.`, rotated
# words of two such labels read together as `I.D. 2846 RING`), never the shell's.
OTHER_PART = re.compile(r"\b(?:RING|BASE|SKIRT|B\.?\s?C\.?\s?D\.?|ANILLO|FALDON|FALDÓN)\b")


def _candidate(
    context: DrawingContext,
    path: str,
    value: float,
    tokens: list[Token],
    raw: str,
    component: str | None = None,
) -> Candidate:
    source = context.source(tokens, component=component, raw_text=raw)
    return Candidate(path, value, "mm", source, "label")


def _diameter(text: str) -> float | None:
    if OUTSIDE_DIAMETER.search(text) or OTHER_PART.search(text):
        return None
    for pattern in ID_PATTERNS:
        for match in pattern.finditer(text):
            value = to_float(match.group(1))
            if value is not None and value >= MIN_SHELL_ID_MM:
                return value
    return None


def _thickness(text: str) -> float | None:
    match = THICKNESS_AFTER_ID.search(text)
    if match:
        value = to_float(match.group(2))
    else:
        match = THICKNESS_LABEL.search(text)
        value = to_float(match.group(1)) if match else None
    return value if value is not None and 0 < value <= MAX_SHELL_THICKNESS_MM else None


def _tangent_in_text(text: str) -> float | None:
    combined = COMBINED_TL.search(text)
    if combined:
        return to_float(combined.group(2))
    for pattern in (TL_BEFORE, TL_AFTER):
        match = pattern.search(text)
        if match:
            return to_float(match.group(1))
    return None


def _number_near(page: Page, label: list[Token]) -> Token | None:
    """The dimension number written on the line just above (or below) a TL-TL label."""
    x0, x1 = label[0].bbox[0], label[-1].bbox[2]
    height = max(t.height for t in label)
    cy = label[0].cy
    near = [
        t
        for t in page.tokens
        if not t.vertical
        and PLAIN_NUMBER.fullmatch(t.text)
        and x0 <= t.cx <= x1
        and 0 < abs(t.cy - cy) <= NEAR_LABEL_HEIGHTS * height
    ]
    # Above first: a dimension's number sits on its line, the label under it.
    return min(near, key=lambda t: (t.cy > cy, abs(t.cy - cy)), default=None)


def _tangent(page: Page, phrase: list[Token], text: str) -> tuple[float, list[Token]] | None:
    value = _tangent_in_text(text)
    if value is not None:
        return value, phrase
    if not TL_LABEL.search(text):
        return None
    number = _number_near(page, phrase)
    if number is None:
        return None
    value = to_float(number.text)
    return (value, [number]) if value is not None else None


def main_dimensions(page: Page) -> list[Candidate]:
    found: list[Candidate] = []
    context = DrawingContext(page)
    for row in context.rows:
        for phrase in phrases(row):
            raw = text_of(phrase)
            text = normalize(raw)
            owner = context.component(phrase)
            diameter = _diameter(text)
            if diameter is None and phrase[0].vertical:
                match = re.fullmatch(rf"(?:{_ID_WORD}\s*)?[ØO]\s*{NUM}", text)
                if match:
                    diameter = to_float(match.group(1))
            if diameter is not None and not MIN_SHELL_ID_MM <= diameter <= MAX_SHELL_ID_MM:
                diameter = None
            if owner not in {None, "shell", "head"}:
                diameter = None
            if diameter is not None:
                found.append(
                    _candidate(
                        context, "shell.inner_diameter", diameter, phrase, raw, owner or "shell"
                    )
                )
                thickness = _thickness(text)
                if thickness is not None:
                    paths = (
                        ["heads.top.thickness", "heads.bottom.thickness"]
                        if owner == "head"
                        else ["shell.thickness"]
                    )
                    for path in paths:
                        found.append(_candidate(context, path, thickness, phrase, raw, owner))
            tangent = _tangent(page, phrase, text)
            if tangent is not None and tangent[0] >= MIN_TANGENT_MM:
                tokens = tangent[1]
                found.append(
                    _candidate(
                        context,
                        "shell.tangent_length",
                        tangent[0],
                        tokens,
                        text_of(tokens),
                        "shell",
                    )
                )
                source = context.source(tokens, component="shell", raw_text=text)
                found.append(
                    Candidate("shell.length_kind", "tangent_to_tangent", None, source, "label")
                )
            if diameter is None and owner == "shell" and (thickness := _thickness(text)):
                found.append(
                    _candidate(context, "shell.thickness", thickness, phrase, raw, "shell")
                )
            plate = PLATE_DIMENSIONS.search(text)
            if plate and owner in {None, "shell"}:
                length, thickness = to_float(plate.group(1)), to_float(plate.group(2))
                nearby_tl = [
                    run
                    for run in context.runs
                    if TL_LABEL.search(normalize(text_of(run)))
                    and 0 < run[0].cy - phrase[0].cy < 6 * phrase[0].text_height
                ]
                if nearby_tl and length and thickness and thickness <= MAX_SHELL_THICKNESS_MM:
                    found.append(
                        _candidate(context, "shell.thickness", thickness, phrase, raw, "shell")
                    )
    return found
