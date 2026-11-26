"""Nozzle positions drawn on a GA: ordinate dimension chains and `+NNNN TO T.L.` callouts.

- Ordinate chain: a line of rotated numbers along the vessel (`1788 2438 3035 ...`), each one
  under the mark of the nozzle it locates. The numbers grow linearly with the page position;
  fitting that line checks every reading (a misread number falls off the line).
- Callout: `+30700 TO T.L.` or `EL.+ 2879` written next to the nozzle mark.

Values are kept as written, relative to the drawing's reference (usually a tangent line); the
source text says which. Reconcile converts this reference to the schema origin before selecting
a reading.
"""

from __future__ import annotations

import re
from statistics import median

from ga2model.extract.candidates import Candidate
from ga2model.extract.context import DrawingContext
from ga2model.extract.dims import find_dimensions
from ga2model.extract.layout import phrases, text_of
from ga2model.extract.main_dims import MIN_TANGENT_MM, TL_LABEL
from ga2model.extract.units import normalize, to_float
from ga2model.extract.vocab import TANGENT_MARKS, marks_of
from ga2model.ingest import Page, Token, union_bbox
from ga2model.schema import Source

MIN_CHAIN = 4  # numbers in an ordinate chain
CHAIN_ROW_PT = 6.0  # chain numbers share this baseline tolerance
ALIGN_PT = 6.0  # a mark this close in x to a chain number names it
MARK_REACH_PT = 90.0  # and at most this far from it in y
# Bubbles stacked in one column over a chain number (`K1` above `N4` on +3500) share it: each
# sits at most this many text heights above the previous one.
STACK_HEIGHTS = 3.0
FIT_TOL_REL = 0.03  # a chain reading within 3% (or FIT_TOL_ABS) of the fitted line is on it
FIT_TOL_ABS_MM = 30.0
ON_LINE_BONUS = 0.08
OFF_LINE_PENALTY = -0.3
CALLOUT_REACH = 4.0  # a callout names the nearest mark within this many text heights
CALLOUT_VERTICAL_REACH = 6.0

# Nozzle bubbles stack the mark over the size (a hexagon with `M2` above `24"`): the mark's
# centre sits about 0.6 text heights above the callout's line, so half a height is too tight.
BUBBLE_ROW_TOL = 0.75
# Other drawings put the bubbles on top of the callout (`L3 L7 L5` above `EL.+ 1100`): marks in
# this band above the callout's line, over its width, all share that elevation.
ABOVE_BAND = (0.75, 1.5)  # text heights above the callout

# Front view of a horizontal vessel: the heads and their nozzles stick out of the TL-TL dimension
# by at most this share of it; the view rises above that dimension by at most this share of it.
HEAD_VIEW_REACH = 0.25
FRONT_VIEW_HEIGHT = 0.6
TL_LABEL_REACH_HEIGHTS = 12.0  # the `TL. to TL.` words beside the TL-TL number
PLAIN_NUMBER = re.compile(r"[+-]?\d[\d.,]*")
# `EL.±0.00`, `EL 0.00`, `+0,00`, `0.00` written next to a T.L. mark: elevations are from it.
ZERO_LEVEL = re.compile(r"^(?:EL\.?)?\s*[±+]?\s*0[.,]00$")
ZERO_NEAR_HEIGHTS = 3.0
TL_WORDS = ("B.T.L.", "BTL", *TANGENT_MARKS)
# `EL.+ 2879` / `EL.- 410`, or `+30700 TO T.L.` / `-1400 A LA T.L.`

# `EL.+ 2879` / `EL.- 410`, or `+30700 TO T.L.` / `-1400 A LA T.L.`
CALLOUT = re.compile(
    r"(?:EL\.?\s*([+-])\s*(\d[\d.,]*))"
    r"|(?:([+-])\s*(\d[\d.,]*)\s*(?:MM\s*)?(?:TO|A LA|FROM)\s*(?:THE\s*)?T\.?\s?L)"
)
EXPLICIT_ANGLE = re.compile(r"([+-]?\d+(?:[.,]\d+)?)°")


def _source(page: Page, token: Token, raw: str) -> Source:
    return Source(
        document=page.document,
        page=page.number,
        bbox=token.bbox,
        raw_text=raw,
        method="ocr" if token.method == "ocr" else "vector",
        component="nozzle",
        region_kind="drawing",
        reference="tangent",
    )


def nozzle_marks(page: Page, allowed_marks: set[str] | None = None) -> list[tuple[str, Token]]:
    out = []
    context = DrawingContext(page)
    for token in page.tokens:
        if token.vertical:
            continue
        marks = marks_of(normalize(token.text))
        region = context.region([token])
        if region and region.kind in {"nozzle_schedule", "loads", "materials", "accessories"}:
            continue
        if len(marks) == 1 and (allowed_marks is None or marks[0] in allowed_marks):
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


def _stack(near: list[tuple[float, str, Token]], number: Token) -> list[tuple[float, str, Token]]:
    """The closest aligned mark and the marks stacked right behind it on the same side."""
    near = sorted(near, key=lambda n: n[0])
    side = near[0][2].cy > number.cy
    stack = [near[0]]
    for item in near[1:]:
        last = stack[-1]
        if (item[2].cy > number.cy) != side:
            continue
        if item[0] - last[0] > STACK_HEIGHTS * last[2].text_height:
            break
        stack.append(item)
    return stack


def _chain_candidates(page: Page, marks: list[tuple[str, Token]]) -> list[Candidate]:
    """Each chain number names its closest aligned mark (and the marks stacked behind it); each
    mark keeps its best number (on the fitted line first, then the closest), so clips and
    supports drawn near the chain do not collect every number around them."""
    best: dict[str, tuple[tuple, Candidate]] = {}
    for chain in _chains(page):
        slope, intercept = _fit(chain)
        for value, number in chain:
            near = [
                (abs(m.cy - number.cy), mark, m)
                for mark, m in marks
                if abs(m.cx - number.cx) <= max(ALIGN_PT, 1.5 * m.text_height)
                and abs(m.cy - number.cy) <= MARK_REACH_PT
            ]
            if not near:
                continue
            predicted = slope * number.cx + intercept
            on_line = abs(predicted - value) <= max(FIT_TOL_ABS_MM, FIT_TOL_REL * abs(value))
            bonus = ON_LINE_BONUS if on_line else OFF_LINE_PENALTY
            source = _source(page, number, f"{number.text} (ordinate from the drawing reference)")
            for dy, mark, m in _stack(near, number):
                path = f"nozzles.{mark}.elevation"
                cand = Candidate(path, value, "mm", source, "dimension", bonus)
                rank = (not on_line, abs(m.cx - number.cx), dy)
                if mark not in best or rank < best[mark][0]:
                    best[mark] = (rank, cand)
    return [cand for _, cand in best.values()]


def _callout_value(text: str) -> float | None:
    match = CALLOUT.search(text)
    if not match:
        return None
    sign, number = (match.group(1), match.group(2)) if match.group(2) else match.group(3, 4)
    value = to_float(number)
    if value is None:
        return None
    return -value if sign == "-" else value


def _mark_groups(marks: list[tuple[str, Token]]) -> list[list[tuple[str, Token]]]:
    groups = [[mark] for mark in marks]
    changed = True
    while changed:
        changed = False
        for i, group in enumerate(groups):
            for j in range(i + 1, len(groups)):
                if any(
                    abs(a.cx - b.cx) <= 4 * max(a.text_height, b.text_height)
                    and abs(a.cy - b.cy) <= 3.5 * max(a.text_height, b.text_height)
                    for _, a in group
                    for _, b in groups[j]
                ):
                    group.extend(groups.pop(j))
                    changed = True
                    break
            if changed:
                break
    return groups


def _callout_marks(
    phrase: list[Token], groups: list[list[tuple[str, Token]]]
) -> tuple[list[tuple[str, Token]], float, float]:
    """(group, score bonus, distance in text heights) of the nearest group of bubbles."""
    height = max(t.text_height for t in phrase)
    phrase_box = union_bbox([t.bbox for t in phrase])
    x0, y0, x1, y1 = phrase_box
    near = []
    for group in groups:
        if any(t in phrase for _, t in group):
            return group, 0.0, 0.0
        box = union_bbox([t.bbox for _, t in group])
        horizontal = max(0, box[0] - x1, x0 - box[2])
        vertical = max(0, box[1] - y1, y0 - box[3])
        if horizontal <= CALLOUT_REACH * height and vertical <= CALLOUT_VERTICAL_REACH * height:
            near.append(((vertical + horizontal * 0.5) / height, group))
    if not near:
        return [], 0.0, 0.0
    distance, group = min(near, key=lambda item: item[0])
    return group, -0.2 if distance > 3 else 0.0, distance


def _tangent_zero(context: DrawingContext) -> bool:
    tangents = [
        t for t in context.page.tokens if re.search(r"T\.?L\.?|L\.?T\.?", normalize(t.text))
    ]
    for run in context.runs:
        text = normalize(text_of(run))
        if not re.search(r"EL\.?\s*[±+]?\s*0(?:[.,]0+)?\b", text):
            continue
        box = union_bbox([t.bbox for t in run])
        height = max(t.text_height for t in run)
        if any(
            max(0, t.bbox[0] - box[2], box[0] - t.bbox[2]) < 4 * height
            and max(0, t.bbox[1] - box[3], box[1] - t.bbox[3]) < 4 * height
            for t in tangents
        ):
            return True
    return False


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


def _adjacent_callout_marks(phrase: list[Token], marks: list[tuple[str, Token]]) -> list[str]:
    """The marks a callout names: one inside the callout itself; else the nearest one on the
    same text line (or in the bubble beside it) within CALLOUT_REACH heights of either end;
    else every mark in the bubbles stacked just above the callout."""
    inside = [mark for mark, m in marks if m in phrase]
    if inside:
        return inside[:1]
    height = max(t.text_height for t in phrase)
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


# A callout read on the page: (phrase, value, marks it names, score bonus).
Callout = tuple[list[Token], float, list[tuple[str, Token]], float]


def _read_callouts(
    context: DrawingContext, marks: list[tuple[str, Token]]
) -> tuple[list[Callout], list[tuple[Callout, float]]]:
    """Callouts that name their marks (written in the callout, beside it or just below its
    bubbles), and backup callouts given to the nearest group of bubbles, with that distance."""
    groups = _mark_groups(marks)
    primary = [
        (value, _adjacent_callout_marks(run, marks))
        for run in context.runs
        if (value := _callout_value(normalize(text_of(run)))) is not None
    ]
    named, backup = [], []
    for row in context.rows:
        for phrase in phrases(row):
            value = _callout_value(normalize(text_of(phrase)))
            if value is None:
                continue
            adjacent = _adjacent_callout_marks(phrase, marks)
            eligible = [g for g in groups if any(mark in adjacent for mark, _ in g)]
            group, bonus, _ = _callout_marks(phrase, eligible)
            levels = {v for v, ids in primary if any(mark in ids for mark, _ in group)}
            if len(levels) > 1:
                group = [(mark, token) for mark, token in group if mark in adjacent]
            if len(group) > 1:
                bonus -= 0.15
            if group:
                named.append((phrase, value, group, bonus))
                continue
            group, bonus, distance = _callout_marks(phrase, groups)
            if group:
                backup.append(((phrase, value, group, bonus), distance))
    return named, backup


def _fill_unlabelled(named: list[Callout], backup: list[tuple[Callout, float]]) -> list[Callout]:
    """Backup callouts only fill marks no callout names, each with its closest backup callout:
    a mark's own label is right, and the extra labels near it belong to other parts (a
    stiffening ring, the nameplate, a section cut) that would only stand as rivals to it."""
    labelled = {mark for _, _, group, _ in named for mark, _ in group}
    closest: dict[str, tuple[float, int]] = {}
    for i, ((_, _, group, _), distance) in enumerate(backup):
        for mark, _ in group:
            if mark not in labelled and distance < closest.get(mark, (float("inf"), -1))[0]:
                closest[mark] = (distance, i)
    filled = []
    for i, ((phrase, value, group, bonus), _) in enumerate(backup):
        kept = [(mark, token) for mark, token in group if closest.get(mark, (0, -1))[1] == i]
        if kept:
            filled.append((phrase, value, kept, bonus))
    return filled


def _callout_candidates(page: Page, marks: list[tuple[str, Token]]) -> list[Candidate]:
    context = DrawingContext(page)
    tangent_zero = _tangent_zero(context) or _tl_at_zero(page)
    named, backup = _read_callouts(context, marks)
    found = []
    for phrase, value, group, bonus in named + _fill_unlabelled(named, backup):
        raw = text_of(phrase)
        reference = (
            "tangent" if tangent_zero or re.search(r"TO|FROM|A LA", normalize(raw)) else None
        )
        evidence = [*phrase, *(token for _, token in group)]
        source = context.source(
            evidence,
            component="nozzle",
            reference=reference,
            raw_text=f"{' / '.join(mark for mark, _ in group)}: {raw}",
        )
        source.datum = "bottom_tl" if reference == "tangent" else None
        for mark, _ in group:
            found.append(
                Candidate(f"nozzles.{mark}.elevation", value, "mm", source, "label", bonus)
            )
    return found


def nozzle_positions(page: Page, allowed_marks: set[str] | None = None) -> list[Candidate]:
    marks = nozzle_marks(page, allowed_marks)
    if not marks:
        return []
    return (
        _chain_candidates(page, marks)
        + _callout_candidates(page, marks)
        + _orientation_candidates(page, marks)
        + _head_side_candidates(page, marks)
    )


def _horizontal_tangents(page: Page) -> tuple[float, float, float] | None:
    """x of the two tangent lines and y of the TL-TL dimension when it is drawn horizontally:
    the front view of a horizontal vessel."""
    best = None
    for dim in find_dimensions(page, all_axes=True):
        if dim.segment.vertical or dim.value_mm < MIN_TANGENT_MM:
            continue
        reach = TL_LABEL_REACH_HEIGHTS * dim.token.height
        beside = [
            t
            for t in page.tokens
            if not t.vertical
            and abs(t.cy - dim.token.cy) <= dim.token.height
            and abs(t.cx - dim.token.cx) <= reach
        ]
        beside.sort(key=lambda t: t.bbox[0])
        if not TL_LABEL.search(normalize(text_of(beside))):
            continue
        x0, x1 = dim.ends
        if best is None or x1 - x0 > best[1] - best[0]:
            best = (x0, x1, dim.token.cy)
    return best


def _head_side_candidates(page: Page, marks: list[tuple[str, Token]]) -> list[Candidate]:
    """A nozzle labelled beyond a tangent line in a horizontal front view is on that head:
    left of the first tangent line `bottom_head` (X = 0), right of the second `top_head`."""
    tangents = _horizontal_tangents(page)
    if tangents is None:
        return []
    left, right, dimension_y = tangents
    span = right - left
    found = []
    for mark, token in marks:
        if not dimension_y - FRONT_VIEW_HEIGHT * span <= token.cy <= dimension_y:
            continue
        if left - HEAD_VIEW_REACH * span <= token.cx < left:
            where = "bottom_head"
        elif right < token.cx <= right + HEAD_VIEW_REACH * span:
            where = "top_head"
        else:
            continue
        source = _source(page, token, f"{mark} drawn beyond the {where.split('_')[0]} T.L.")
        found.append(Candidate(f"nozzles.{mark}.location", where, None, source, "dimension"))
    return found


def _orientation_candidates(page: Page, marks: list[tuple[str, Token]]) -> list[Candidate]:
    context = DrawingContext(page)
    found = []
    for run in context.runs:
        ids = {mark for mark, token in marks if token in run}
        if not ids:
            continue
        angles = [
            to_float(match.group(1))
            for token in run
            if (match := EXPLICIT_ANGLE.fullmatch(normalize(token.text)))
        ]
        if len(angles) != 1 or angles[0] is None:
            continue
        source = context.source(run, component="nozzle", reference="plan_zero")
        for mark in ids:
            found.append(
                Candidate(f"nozzles.{mark}.orientation", angles[0] % 360, "deg", source, "label")
            )
    return found
