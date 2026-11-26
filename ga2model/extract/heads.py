"""Head plate thickness from the head callouts of a GA's elevation view.

A head is labelled where it is drawn, over a few lines: `2:1 ELLIP. HEAD` / `(12+3) MIN. THK.`,
`FONDO SEMI-ELIPTICO 2:1 INT.Ø 4150 ESP. MIN. 18 (M.D.C.)`, `2:1 ELLIPSOIDAL D'END 21 THK. MIN.
27 THK NOM.`, `Ellipsoidal head 2:1 - ID Ø1900 x 8mm MAF`. The plate is built to the nominal
thickness when one is given, else to the minimum plus the cladding. Which head a callout names
follows from where it stands: next to the `T.T.L.` or `B.T.L.` mark, else up the sheet (or to
the left, a column drawn lying) for the top head; a horizontal vessel starts (`heads.bottom`)
at its left end.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ga2model.extract.candidates import Candidate
from ga2model.extract.context import DrawingContext
from ga2model.extract.layout import text_of
from ga2model.extract.units import normalize, to_float
from ga2model.ingest import Page, Token
from ga2model.schema import Source

HEAD_WORDS = re.compile(r"\bHEAD\b|\bFONDO\b|D'END|DISH END")
NUMBER = r"(\d{1,3}(?:[.,]\d+)?)"
# The plate as built, most explicit first: nominal, then minimum plus cladding, then minimum.
THICKNESS = (
    re.compile(rf"{NUMBER}\s*(?:MM\s*)?THK\.?\s*NOM"),
    re.compile(rf"\(\s*{NUMBER}\s*\+\s*{NUMBER}\s*\)"),
    re.compile(rf"\(\s*{NUMBER}\s*\+\s*{NUMBER}\s*MIN"),
    re.compile(rf"{NUMBER}\s*\(?MIN\.?\)?\s*\+\s*{NUMBER}\s*(?:\(MIN\.?\)\s*)?CLAD"),
    re.compile(rf"(?:THK|ESP)\.?\s*(?:MIN\.?)?\s*{NUMBER}"),
    re.compile(rf"\(\s*{NUMBER}\s*THK\.?\s*MIN"),
    re.compile(rf"X\s*{NUMBER}\s*MM\s*MAF"),
)
FOLLOW_LINES = 4  # lines of a callout under its first line, in text heights
FOLLOW_ALIGN = 3.0  # and starting this close to it (text heights)
MAX_HEAD_MM = 200.0
PAIRED_MARKS = 8.0  # text heights: a top and a bottom mark this close are one dimension's text
END_MARKS = {"top": re.compile(r"^T\.?T\.?L\.?$"), "bottom": re.compile(r"^B\.?T\.?L\.?$")}


@dataclass(frozen=True)
class HeadCallout:
    thickness: float
    x: float
    y: float
    source: Source


def _thickness(text: str) -> float | None:
    for pattern in THICKNESS:
        if match := pattern.search(text):
            values = [to_float(g) for g in match.groups()]
            if any(v is None for v in values):
                continue
            total = sum(values)
            if 0 < total <= MAX_HEAD_MM:
                return total
    return None


def _follow(context: DrawingContext, run: list[Token]) -> list[Token]:
    """The callout's first line and the lines written under it."""
    height = max(t.text_height for t in run)
    left, top = run[0].bbox[0], run[0].cy
    lines = [
        r
        for r in context.runs
        if not r[0].vertical
        and 0 < r[0].cy - top <= FOLLOW_LINES * height
        and abs(r[0].bbox[0] - left) <= FOLLOW_ALIGN * height
    ]
    return [t for r in [run, *sorted(lines, key=lambda r: r[0].cy)] for t in r]


def head_callouts(page: Page) -> list[HeadCallout]:
    """Head callouts of the drawing area (not the bill of materials) that give a thickness."""
    context = DrawingContext(page)
    found = []
    for run in context.runs:
        if run[0].vertical or not HEAD_WORDS.search(normalize(text_of(run))):
            continue
        if context.region(run):  # a table row (the bill of materials), not a callout
            continue
        tokens = _follow(context, run)
        thickness = _thickness(normalize(text_of(tokens)))
        if thickness is None:
            continue
        source = context.source(tokens, component="head")
        found.append(HeadCallout(thickness, run[0].cx, run[0].cy, source))
    return found


def _end_marks(pages: list[Page]) -> dict[str, list[Token]]:
    """The `T.T.L.` and `B.T.L.` marks at the tangent lines, not the pair a dimension's text
    names together (`34600 T.T.L. TO B.T.L.`)."""
    found = {
        end: [t for p in pages for t in p.tokens if pattern.match(normalize(t.text))]
        for end, pattern in END_MARKS.items()
    }

    def alone(token: Token, others: list[Token]) -> bool:
        reach = PAIRED_MARKS * token.text_height
        return all(abs(o.cx - token.cx) + abs(o.cy - token.cy) > reach for o in others)

    return {
        "top": [t for t in found["top"] if alone(t, found["bottom"])],
        "bottom": [t for t in found["bottom"] if alone(t, found["top"])],
    }


def _position(callout: HeadCallout, others: list[HeadCallout], marks, horizontal: bool) -> str:
    def nearest(tokens: list[Token]) -> float:
        return min(((t.cx - callout.x) ** 2 + (t.cy - callout.y) ** 2) ** 0.5 for t in tokens)

    if marks["top"] and marks["bottom"]:
        return "top" if nearest(marks["top"]) < nearest(marks["bottom"]) else "bottom"
    other = max(others, key=lambda o: abs(o.x - callout.x) + abs(o.y - callout.y))
    if abs(other.y - callout.y) > abs(other.x - callout.x):
        return "top" if callout.y < other.y else "bottom"
    left = callout.x < other.x
    return ("bottom" if left else "top") if horizontal else ("top" if left else "bottom")


def head_thickness(pages: list[Page], horizontal: bool) -> list[Candidate]:
    """`heads.<position>.thickness` from the callouts: one callout names both heads, two or more
    name each by where they stand."""
    for page in pages:
        callouts = head_callouts(page) if page.has_text else []
        if not callouts:
            continue
        marks = _end_marks([page])
        found = []
        for callout in callouts:
            others = [c for c in callouts if c is not callout]
            positions = ["top", "bottom"] if not others else [
                _position(callout, others, marks, horizontal)
            ]  # fmt: skip
            found += [
                Candidate(f"heads.{p}.thickness", callout.thickness, "mm", callout.source, "label")
                for p in positions
            ]
        return found
    return []
