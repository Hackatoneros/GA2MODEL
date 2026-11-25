"""Nozzle positions drawn on a GA: ordinate dimension chains and `+NNNN TO T.L.` callouts.

- Ordinate chain: a line of rotated numbers along the vessel (`1788 2438 3035 ...`), each one
  under the mark of the nozzle it locates. The numbers grow linearly with the page position;
  fitting that line checks every reading (a misread number falls off the line).
- Callout: `+30700 TO T.L.` or `EL.+ 2879` written next to the nozzle mark.

Values are kept as written. When the drawing says what they are measured from, the source
records it (`datum`): `+NNNN TO T.L.` is from the bottom tangent line, and so is `EL.+ NNNN` on a
sheet that puts the T.L. at `EL ±0.00`. reconcile converts those to the schema's base datum.
"""

from __future__ import annotations

import re
from statistics import median

from ga2model.extract.candidates import Candidate
from ga2model.extract.layout import phrases, rows, text_of
from ga2model.extract.units import normalize, to_float
from ga2model.extract.vocab import TANGENT_MARKS, marks_of
from ga2model.ingest import Page, Token
from ga2model.schema import Source

MIN_CHAIN = 4  # numbers in an ordinate chain
CHAIN_ROW_PT = 6.0  # chain numbers share this baseline tolerance
ALIGN_PT = 6.0  # a mark this close in x to a chain number names it
MARK_REACH_PT = 90.0  # and at most this far from it in y
FIT_TOL_REL = 0.03  # a chain reading within 3% (or FIT_TOL_ABS) of the fitted line is on it
FIT_TOL_ABS_MM = 30.0
ON_LINE_BONUS = 0.08
OFF_LINE_PENALTY = -0.3
CALLOUT_REACH = 4.0  # a callout names the nearest mark within this many text heights
# Nozzle bubbles stack the mark over the size (a hexagon with `M2` above `24"`): the mark's
# centre sits about 0.6 text heights above the callout's line, so half a height is too tight.
BUBBLE_ROW_TOL = 0.75
# Other drawings put the bubbles on top of the callout (`L3 L7 L5` above `EL.+ 1100`): marks in
# this band above the callout's line, over its width, all share that elevation.
ABOVE_BAND = (0.75, 1.5)  # text heights above the callout

PLAIN_NUMBER = re.compile(r"\d[\d.,]*")
# `EL.±0.00`, `EL 0.00`, `+0,00`, `0.00` written next to a T.L. mark: elevations are from it.
ZERO_LEVEL = re.compile(r"^(?:EL\.?)?\s*[±+]?\s*0[.,]00$")
ZERO_NEAR_HEIGHTS = 3.0
TL_WORDS = ("B.T.L.", "BTL", *TANGENT_MARKS)
# `EL.+ 2879` / `EL.- 410`, or `+30700 TO T.L.` / `-1400 A LA T.L.`
CALLOUT = re.compile(
    r"(?:EL\.?\s*([+-])\s*(\d[\d.,]*))"
    r"|(?:([+-])\s*(\d[\d.,]*)\s*(?:MM\s*)?(?:TO|A LA|FROM)\s*(?:THE\s*)?T\.?\s?L)"
)


def _source(page: Page, token: Token, raw: str) -> Source:
    return Source(
        document=page.document, page=page.number, bbox=token.bbox, raw_text=raw, method="vector"
    )


def _mark_tokens(page: Page) -> list[tuple[str, Token]]:
    out = []
    for token in page.tokens:
        if token.vertical:
            continue
        marks = marks_of(normalize(token.text))
        if len(marks) == 1:
            out.append((marks[0], token))
    return out


def _chains(page: Page) -> list[list[tuple[float, Token]]]:
    """Rows of rotated numbers that grow with x: candidate ordinate chains."""
    numbers = [
        (value, t)
        for t in page.tokens
        if t.vertical and PLAIN_NUMBER.fullmatch(t.text) and (value := to_float(t.text)) is not None
    ]
    numbers.sort(key=lambda vt: (vt[1].cy, vt[1].cx))
    groups: list[list[tuple[float, Token]]] = []
    for item in numbers:
        if groups and abs(item[1].cy - median(t.cy for _, t in groups[-1])) <= CHAIN_ROW_PT:
            groups[-1].append(item)
        else:
            groups.append([item])
    chains = []
    for group in groups:
        group.sort(key=lambda vt: vt[1].cx)
        values = [v for v, _ in group]
        if len(group) >= MIN_CHAIN and all(b > a for a, b in zip(values, values[1:], strict=False)):
            chains.append(group)
    return chains


def _fit(chain: list[tuple[float, Token]]) -> tuple[float, float]:
    """Least-squares value = slope * x + intercept."""
    xs, ys = [t.cx for _, t in chain], [v for v, _ in chain]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs) or 1.0
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False)) / sxx
    return slope, my - slope * mx


def _chain_candidates(page: Page, marks: list[tuple[str, Token]]) -> list[Candidate]:
    """Each chain number names its closest aligned mark; each mark keeps its best number
    (on the fitted line first, then the closest), so clips and supports drawn near the chain
    do not collect every number around them."""
    best: dict[str, tuple[tuple, Candidate]] = {}
    for chain in _chains(page):
        slope, intercept = _fit(chain)
        for value, number in chain:
            near = [
                (abs(m.cy - number.cy), mark, m)
                for mark, m in marks
                if abs(m.cx - number.cx) <= ALIGN_PT and abs(m.cy - number.cy) <= MARK_REACH_PT
            ]
            if not near:
                continue
            dy, mark, m = min(near, key=lambda n: n[0])
            predicted = slope * number.cx + intercept
            on_line = abs(predicted - value) <= max(FIT_TOL_ABS_MM, FIT_TOL_REL * abs(value))
            bonus = ON_LINE_BONUS if on_line else OFF_LINE_PENALTY
            source = _source(page, number, f"{number.text} (ordinate from the drawing reference)")
            cand = Candidate(f"nozzles.{mark}.elevation", value, "mm", source, "dimension", bonus)
            rank = (not on_line, abs(m.cx - number.cx), dy)
            if mark not in best or rank < best[mark][0]:
                best[mark] = (rank, cand)
    return [cand for _, cand in best.values()]


def _callout_value(text: str) -> tuple[float, bool] | None:
    """(value, written `TO T.L.`) of a callout, or None."""
    match = CALLOUT.search(text)
    if not match:
        return None
    to_tl = not match.group(2)
    sign, number = (match.group(1), match.group(2)) if match.group(2) else match.group(3, 4)
    value = to_float(number)
    if value is None:
        return None
    return (-value if sign == "-" else value), to_tl


def _tl_at_zero(page: Page) -> bool:
    """The sheet puts the bottom tangent line at level 0: `L.T./T.L.` next to `EL.±0.00`."""
    zeros = [t for t in page.tokens if ZERO_LEVEL.match(normalize(t.text))]
    marks = [t for t in page.tokens if normalize(t.text) in TL_WORDS]
    return any(
        abs(z.cx - m.cx) <= ZERO_NEAR_HEIGHTS * 4 * z.height
        and abs(z.cy - m.cy) <= ZERO_NEAR_HEIGHTS * z.height
        for z in zeros
        for m in marks
    )


def _callout_marks(phrase: list[Token], marks: list[tuple[str, Token]]) -> list[str]:
    """The marks a callout names: one inside the callout itself; else the nearest one on the
    same text line (or in the bubble beside it) within CALLOUT_REACH heights of either end;
    else every mark in the bubbles stacked just above the callout."""
    inside = [mark for mark, m in marks if m in phrase]
    if inside:
        return inside[:1]
    height = max(t.height for t in phrase)
    x0, x1, cy = phrase[0].bbox[0], phrase[-1].bbox[2], phrase[0].cy
    beside = [
        (min(abs(m.bbox[2] - x0), abs(m.bbox[0] - x1)), mark)
        for mark, m in marks
        if abs(m.cy - cy) <= BUBBLE_ROW_TOL * height
    ]
    beside = [b for b in beside if b[0] <= CALLOUT_REACH * height]
    if beside:
        return [min(beside)[1]]
    low, high = ABOVE_BAND
    above = [
        (m.cx, mark)
        for mark, m in marks
        if low * height <= cy - m.cy <= high * height and x0 - height <= m.cx <= x1 + height
    ]
    return [mark for _, mark in sorted(above)]


def _callout_candidates(page: Page, marks: list[tuple[str, Token]]) -> list[Candidate]:
    found = []
    el_from_tl = _tl_at_zero(page)
    for row in rows(page.tokens):
        for phrase in phrases(row):
            raw = text_of(phrase)
            read = _callout_value(normalize(raw))
            if read is None:
                continue
            value, to_tl = read
            anchor = phrase[0]
            source = Source(
                document=page.document,
                page=page.number,
                bbox=anchor.bbox,
                raw_text=raw,
                method="pdf_text",
                datum="bottom_tl" if to_tl or el_from_tl else None,
            )
            for mark in _callout_marks(phrase, marks):
                found.append(Candidate(f"nozzles.{mark}.elevation", value, "mm", source, "label"))
    return found


def nozzle_positions(page: Page) -> list[Candidate]:
    marks = _mark_tokens(page)
    if not marks:
        return []
    return _chain_candidates(page, marks) + _callout_candidates(page, marks)
