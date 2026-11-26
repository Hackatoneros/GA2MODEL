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
from ga2model.extract.layout import phrases, text_of
from ga2model.extract.units import normalize, to_float
from ga2model.extract.vocab import TANGENT_MARKS, marks_of
from ga2model.ingest import Page, Token, union_bbox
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
CALLOUT_VERTICAL_REACH = 6.0

# Nozzle bubbles stack the mark over the size (a hexagon with `M2` above `24"`): the mark's
# centre sits about 0.6 text heights above the callout's line, so half a height is too tight.
BUBBLE_ROW_TOL = 0.75
# Other drawings put the bubbles on top of the callout (`L3 L7 L5` above `EL.+ 1100`): marks in
# this band above the callout's line, over its width, all share that elevation.
ABOVE_BAND = (0.75, 1.5)  # text heights above the callout
STACK_GAP = 2.0  # bubbles of one row this close (text heights) belong to the same stack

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
SIGNED_LEVEL = re.compile(r"[+-]\s*\d[\d.,]*")
REFERENCE_LINE = re.compile(r"(?:TO|A LA|FROM)\s*(?:THE\s*)?T\.?\s?L")
NEXT_LINE = 1.6  # text heights from a line to the one under it
BARE_LEVEL = re.compile(r"EL\.?\s*(\d{3,6}(?:[.,]\d+)?)")
# `TANGENT LINE` written up each tangent line of a vessel drawn lying (one word per token).
TANGENT_LINE_WORDS = ("TANGENT", "TANGENT LINE")
MIN_TL_SPAN_PT = 100.0
BEYOND_TL_SHARE = 0.3  # a head nozzle's bubble stands within this share of TL-TL past its line
BEYOND_TL_MIN = 2.0  # and at least this many text heights past it
LEVEL_JOIN = 2.5  # text heights: `EL.` and its number this close are one callout
# Words that name the top or bottom tangent line itself: a level written with them is its own.
END_TANGENT_WORDS = ("T.T.L.", "B.T.L.", "L.T.S.", "L.T.I.", "TTL", "BTL")
TANGENT_LABEL_REACH = 0.5  # text heights between such a word and the level beside it
ROTATED_COLUMN = 2.0  # text heights: a bubble past a rotated callout's end, in its column
ROTATED_SIDE = 8.0  # or a bubble stack beside the callout's column, this far at most
# Load symbols of a nozzle loads table header (`Mc/`, `Vl/`, `Mt`): lower case second letter.
LOAD_SYMBOL = re.compile(r"[MVF][a-z]{1,2}/?,?")
LOADS_ROW = 8.0  # text heights along the header row
MIN_LOAD_SYMBOLS = 2
MIN_SIGN_FIT = 4  # callouts needed to tell the sign of an unsigned level from its position
SIGN_SCATTER = 3.0  # and the level must exceed this many times the bubbles' scatter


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


def _in_loads_header(token: Token, page: Page) -> bool:
    """`Vc/ Vl/ Mc/ M1 Ml/ M2 Mt`: moments and forces of a nozzle loads table, not bubbles."""
    reach = LOADS_ROW * token.text_height
    symbols = [
        t
        for t in page.tokens
        if t is not token
        and abs(t.cy - token.cy) <= token.text_height / 2
        and abs(t.cx - token.cx) <= reach
        and LOAD_SYMBOL.fullmatch(t.text)
    ]
    return len(symbols) >= MIN_LOAD_SYMBOLS


def nozzle_marks(page: Page, allowed_marks: set[str] | None = None) -> list[tuple[str, Token]]:
    out = []
    context = DrawingContext(page)
    for token in page.tokens:
        if token.vertical:
            continue
        if token.method == "ocr" and any(c.islower() for c in token.text):
            continue  # marks are capitals: `a3` is OCR noise from linework, not bubble A3
        if _in_loads_header(token, page):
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


def _chain_candidates(page: Page, marks: list[tuple[str, Token]]) -> list[Candidate]:
    """Each chain number names its closest aligned mark; each mark keeps its best number
    (on the fitted line first, then the closest), so clips and supports drawn near the chain
    do not collect every number around them."""
    best: dict[str, tuple[tuple, Candidate]] = {}
    stack_of = {id(m): stack for stack in _stacks_of(marks) for _, m in stack}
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
            dy, mark, m = min(near, key=lambda n: n[0])
            predicted = slope * number.cx + intercept
            on_line = abs(predicted - value) <= max(FIT_TOL_ABS_MM, FIT_TOL_REL * abs(value))
            bonus = ON_LINE_BONUS if on_line else OFF_LINE_PENALTY
            source = _source(page, number, f"{number.text} (ordinate from the drawing reference)")
            rank = (not on_line, abs(m.cx - number.cx), dy)
            # Bubbles stacked over one ordinate (`K1` over `N4`) are nozzles at that position.
            for named, _ in stack_of.get(id(m), [(mark, m)]):
                cand = Candidate(
                    f"nozzles.{named}.elevation", value, "mm", source, "dimension", bonus
                )
                if named not in best or rank < best[named][0]:
                    best[named] = (rank, cand)
    return [cand for _, cand in best.values()]


def _callout_value(text: str) -> float | None:
    match = CALLOUT.search(text)
    if not match:
        # `EL. + 29340` with its `+` drawn as two lines: the level alone, positive.
        bare = BARE_LEVEL.fullmatch(text)
        return to_float(bare.group(1)) if bare else None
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
    row = [(m.cx, mark) for mark, m in marks if low * height <= cy - m.cy <= high * height]
    above = [(x, mark) for x, mark in row if x0 - height <= x <= x1 + height]
    # A row of bubbles can run past a short callout (`L2 L4 L6 L8` over `EL.+ 300`): the
    # bubbles next to one over it are part of the same stack.
    grown = bool(above)
    while grown:
        grown = False
        for item in row:
            if item not in above and any(abs(item[0] - x) <= STACK_GAP * height for x, _ in above):
                above.append(item)
                grown = True
    return [mark for _, mark in sorted(above)]


# A callout read on the page: (phrase, value, marks it names, score bonus).
Callout = tuple[list[Token], float, list[tuple[str, Token]], float]


def _stacks_of(marks: list[tuple[str, Token]]) -> list[list[tuple[str, Token]]]:
    """Bubbles stacked in one column (`A5` over `A4`), each stack top first."""
    stacks: list[list[tuple[str, Token]]] = []
    for mark, token in sorted(marks, key=lambda m: (round(m[1].cx), m[1].cy)):
        home = next(
            (
                s
                for s in stacks
                if abs(s[-1][1].cx - token.cx) <= BUBBLE_ROW_TOL * token.text_height
                and 0 < token.cy - s[-1][1].cy <= STACK_GAP * 1.5 * token.text_height
            ),
            None,
        )
        if home is None:
            stacks.append([(mark, token)])
        else:
            home.append((mark, token))
    return stacks


def _rotated_callout_marks(
    callouts: list[list[Token]], marks: list[tuple[str, Token]]
) -> dict[int, list[tuple[str, Token]]]:
    """Marks of rotated callouts (`EL. + 29340` written up the sheet), one bubble stack per
    callout and one callout per stack: the stack past one end of the text in its column, else
    the stack standing beside the column. Side by side columns over a row of bubbles
    (`EL. + 650` `EL. + 320` over `M4` `U1`) each take the nearest bubble still free."""
    pairs = []
    for i, phrase in enumerate(callouts):
        height = max(t.text_height for t in phrase)
        y0, y1 = min(t.bbox[1] for t in phrase), max(t.bbox[3] for t in phrase)
        cx = sum(t.cx for t in phrase) / len(phrase)
        for j, stack in enumerate(_stacks_of(marks)):
            tokens = [t for _, t in stack]
            sx = sum(t.cx for t in tokens) / len(tokens)
            top, bottom = min(t.bbox[1] for t in tokens), max(t.bbox[3] for t in tokens)
            dx = abs(sx - cx)
            along = max(0.0, top - y1, y0 - bottom)
            beyond = (bottom < y0 or top > y1) and along <= CALLOUT_REACH * height
            if beyond and dx <= ROTATED_COLUMN * height:
                pairs.append((dx / height, i, j, stack))
            elif along == 0 and dx <= ROTATED_SIDE * height:
                pairs.append((ROTATED_SIDE + dx / height, i, j, stack))
    found: dict[int, list[tuple[str, Token]]] = {}
    used: set[int] = set()
    for _, i, j, stack in sorted(pairs, key=lambda p: p[0]):
        if id(callouts[i]) in found or j in used:
            continue
        found[id(callouts[i])] = stack
        used.add(j)
    return found


def _two_line_callouts(found: list[list[Token]]) -> list[list[Token]]:
    """`+8340` written over `TO T.L.`: a level and its reference on two lines are one callout."""
    references = [
        p for p in found if not p[0].vertical and REFERENCE_LINE.match(normalize(text_of(p)))
    ]
    used: set[int] = set()
    out = []
    for phrase in found:
        if id(phrase) in used:
            continue
        if not phrase[0].vertical and SIGNED_LEVEL.fullmatch(normalize(text_of(phrase))):
            height = max(t.text_height for t in phrase)
            below = [
                r
                for r in references
                if id(r) not in used
                and 0 < r[0].cy - phrase[0].cy <= NEXT_LINE * height
                and abs(r[0].bbox[0] - phrase[0].bbox[0]) <= height
            ]
            if below:
                used.add(id(below[0]))
                out.append([*phrase, *below[0]])
                continue
        out.append(phrase)
    return [p for p in out if id(p) not in used]


def _labels_tangent(phrase: list[Token], ends: list[Token]) -> bool:
    """`T.T.L. EL. +29650`: the level of a tangent line, not of a nozzle (the `T.T.L.` may be
    a column of its own beside the level)."""
    box = union_bbox([t.bbox for t in phrase])
    height = max(t.text_height for t in phrase)
    return any(
        max(0.0, t.bbox[0] - box[2], box[0] - t.bbox[2]) <= TANGENT_LABEL_REACH * height
        and max(0.0, t.bbox[1] - box[3], box[1] - t.bbox[3]) <= TANGENT_LABEL_REACH * height
        for t in ends
    )


def _level_phrases(found: list[list[Token]]) -> list[list[Token]]:
    """Phrases ending in `EL.` joined to the number after it: a `+` drawn as lines leaves a gap
    that splits `EL. + 29340` in two (and OCR may glue a stray mark of the linework before
    the `EL.`, which then stays a phrase of its own)."""
    out: list[list[Token]] = []
    for phrase in found:
        last = out[-1] if out else None
        if (
            last is not None
            and re.fullmatch(r"EL\.?", normalize(last[-1].text))
            and PLAIN_NUMBER.fullmatch(phrase[0].text)
            and _gap(last[-1], phrase[0]) <= LEVEL_JOIN * phrase[0].text_height
        ):
            out[-1:] = [last[:-1]] if len(last) > 1 else []
            out.append([last[-1], *phrase])
        else:
            out.append(phrase)
    return out


def _gap(a: Token, b: Token) -> float:
    """Space between two tokens along their text line."""
    if a.vertical:
        return max(0.0, a.bbox[1] - b.bbox[3], b.bbox[1] - a.bbox[3])
    return max(0.0, b.bbox[0] - a.bbox[2])


def _read_callouts(
    context: DrawingContext, marks: list[tuple[str, Token]]
) -> tuple[list[Callout], list[tuple[Callout, float]]]:
    """Callouts that name their marks (written in the callout, beside it or just below its
    bubbles), and backup callouts given to the nearest group of bubbles, with that distance."""
    groups = _mark_groups(marks)
    ends = [t for t in context.page.tokens if normalize(t.text) in END_TANGENT_WORDS]
    every = [run for row in context.rows for run in _level_phrases(phrases(row))]
    runs = [
        run
        for run in _two_line_callouts(every)
        if _callout_value(normalize(text_of(run))) is not None and not _labels_tangent(run, ends)
    ]
    rotated = _rotated_callout_marks([r for r in runs if r[0].vertical], marks)

    def adjacent_to(run: list[Token]) -> list[str]:
        if run[0].vertical:
            return [mark for mark, _ in rotated.get(id(run), [])]
        return _adjacent_callout_marks(run, marks)

    primary = [(_callout_value(normalize(text_of(run))), adjacent_to(run)) for run in runs]
    named, backup = [], []
    for phrase in runs:
        value = _callout_value(normalize(text_of(phrase)))
        if id(phrase) in rotated:  # its own bubble stack, matched one to one
            stack = rotated[id(phrase)]
            named.append((phrase, value, stack, -0.15 if len(stack) > 1 else 0.0))
            continue
        adjacent = adjacent_to(phrase)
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


def _signed(callouts: list[Callout]) -> list[Callout]:
    """Give a level written without its sign (`EL. 1200`, the `-` drawn as a line) the sign that
    fits where its bubbles stand: along the vessel the levels grow with the page position, and
    the line through the other callouts tells a nozzle above the tangent line from one under
    it. Signs that cannot be told keep the level positive, as written."""
    bare = [i for i, c in enumerate(callouts) if not CALLOUT.search(normalize(text_of(c[0])))]
    if not bare or len(callouts) < MIN_SIGN_FIT:
        return callouts
    points = [
        (median(t.cx for _, t in group), median(t.cy for _, t in group), value)
        for _, value, group, _ in callouts
    ]
    fits = [_line([(p[axis], p[2]) for p in points]) for axis in (0, 1)]
    fits = [f for f in fits if f is not None]
    if not fits:
        return callouts
    axis, slope, intercept = max(
        ((axis, *f) for axis, f in enumerate(fits)), key=lambda f: abs(f[1])
    )

    def at(i: int) -> float:
        return points[i][axis] if len(fits) == 2 else points[i][0]

    # Bubbles stand beside their nozzles, not on them: a sign is told only for a level larger
    # than that scatter (a `215` beside the tangent line stays as written).
    scatter = median(abs(p[2] - (slope * at(i) + intercept)) for i, p in enumerate(points))
    out = list(callouts)
    for i in bare:
        phrase, value, group, bonus = callouts[i]
        predicted = slope * at(i) + intercept
        if value > SIGN_SCATTER * scatter and abs(-value - predicted) < abs(value - predicted):
            out[i] = (phrase, -value, group, bonus)
    return out


def _line(pairs: list[tuple[float, float]]) -> tuple[float, float] | None:
    """Least squares (slope, intercept) of value against page position, or None."""
    n = len(pairs)
    mean_x = sum(x for x, _ in pairs) / n
    mean_y = sum(y for _, y in pairs) / n
    spread = sum((x - mean_x) ** 2 for x, _ in pairs)
    if spread == 0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in pairs) / spread
    return slope, mean_y - slope * mean_x


def _callout_candidates(page: Page, marks: list[tuple[str, Token]]) -> list[Candidate]:
    context = DrawingContext(page)
    tangent_zero = _tangent_zero(context) or _tl_at_zero(page)
    named, backup = _read_callouts(context, marks)
    found = []
    for phrase, value, group, bonus in _signed(named + _fill_unlabelled(named, backup)):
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


def _beyond_tangent_lines(page: Page, marks: list[tuple[str, Token]]) -> list[Candidate]:
    """Head nozzles of a vessel drawn lying, with its tangent lines marked `TANGENT LINE`: a
    bubble past the left line names a nozzle on the left head (`heads.bottom`, where the
    elevation axis starts), one past the right line a nozzle on the right head. Only bubbles
    of the vessel's own view count: within a share of its length past each line."""
    lines = sorted(
        t.cx for t in page.tokens if t.vertical and normalize(t.text) in TANGENT_LINE_WORDS
    )
    if len(lines) < 2 or lines[-1] - lines[0] < MIN_TL_SPAN_PT:
        return []
    left, right = lines[0], lines[-1]
    reach = BEYOND_TL_SHARE * (right - left)
    found = []
    for mark, token in marks:
        if left - reach <= token.cx < left - BEYOND_TL_MIN * token.text_height:
            where = "bottom_head"
        elif right + BEYOND_TL_MIN * token.text_height < token.cx <= right + reach:
            where = "top_head"
        else:
            continue
        side = "left" if where == "bottom_head" else "right"
        source = _source(page, token, f"{mark}: drawn past the {side} tangent line")
        source.reference = None
        found.append(Candidate(f"nozzles.{mark}.location", where, None, source, "label"))
    return found


def nozzle_positions(page: Page, allowed_marks: set[str] | None = None) -> list[Candidate]:
    marks = nozzle_marks(page, allowed_marks)
    if not marks:
        return []
    return (
        _beyond_tangent_lines(page, marks)
        + _chain_candidates(page, marks)
        + _callout_candidates(page, marks)
        + _orientation_candidates(page, marks)
    )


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
