"""Nozzle orientation from the VESOR view, read geometrically.

The vessel is the circle the `0°` / `90°` / `180°` / `270°` labels surround (the largest circle
when there are none): the plan view of a vertical vessel, the end view of a horizontal one. Each
nozzle is a radial stub leaving that circle and its angle is the stub direction. A mark right at
a stub's outer end names it. Marks stacked in bubbles away from the view (common on horizontal
vessels) name the stub nearest to them in angle, with a lower score so they go to review. A mark
with no stub near its direction gets no angle. The zero direction and the sense of rotation come
from the `0°` / `90°` (or `N`) labels; otherwise 0° is up and angles grow clockwise.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable

from ga2model.extract.candidates import Candidate
from ga2model.extract.dims import Dimension, find_dimensions
from ga2model.extract.units import normalize
from ga2model.extract.vocab import NOZZLE_MARK, clean_mark
from ga2model.geometry.standards import pipe
from ga2model.ingest import Circle, Page, Segment, Token, union_bbox
from ga2model.schema import Source

RIM_TOL = 0.08  # stub start within this fraction of the radius from the circle
RADIAL_TOL_DEG = 8.0
MARK_SEARCH = 0.6  # a mark belongs to a stub whose outer end is within this many radii
LABEL_RING = (0.8, 2.5)  # where 0° / 90° / N labels sit, in radii from the centre
ZERO_LABELS = ("0°", "N")
QUARTER_LABELS = ("90°", "E")
ANGLE_LABELS = ("0°", "90°", "180°", "270°")
MIN_VIEW_RADIUS = 0.25  # the vessel circle is at least this fraction of the label distance
MARK_RING = (1.0, 6.0)  # bubbles naming nozzles of the view sit this far out, in radii
BUBBLE_SNAP_DEG = 25.0  # a bubble names the stub nearest in angle within this tolerance
BUBBLE_PENALTY = -0.25  # named by direction only, not by a leader to the stub
SAME_DIRECTION_DEG = 1.0  # stub lines this close in direction draw the same nozzle
DIRECTION_SPREAD_DEG = 8.0  # how fast a direction loses weight as it turns away from a bubble
GA_ANGLE_ROUNDING_DEG = 0.25
WRITTEN_SNAP_DEG = 6.0  # a written angle this close to the measured one names it
WRITTEN_PLACE_DEG = 12.0  # and it must stand in that direction from the centre
WRITTEN_RING = (0.8, 2.5)  # within these radii of the view centre
WRITTEN_ANGLE_BONUS = 0.05
WRITTEN_ANGLE = re.compile(r"(\d{1,3}(?:[.,]\d+)?)°")
BESIDE_HEIGHTS = 6.0  # a bubble stack sits this many text heights from its angle at most
BESIDE_DEG = 15.0  # and in the same direction from the view centre
BESIDE_LINE = 0.5  # share of the smaller height two words of one line overlap by
BESIDE_LINE_DEG = 25.0  # a row of bubbles beside its angle spreads wider round the view
BESIDE_COLUMN = 2.5  # or in its column, over or under the stack
BESIDE_ANGLE_BONUS = 0.0
PAIR_LABEL_DEG = 20.0  # two axis labels alone stand this close to where their angles put them
LINE_STANDING_DEG = 40.0  # an angle on a bubble's line names it when the bubble stands there
QUARTER_TOL = 3  # degrees off a quarter turn a turned frame may show
FRAME_CHECK_MARKS = 2  # marks whose written angles must agree on a view's turned zero
WRITTEN_BESIDE = "written beside its bubble"
# Plan views whose vessel circle is not a drawn curve: labels give the centre, drawing the radius.
MIN_CROSS_PT = 40.0  # 0° and 180° labels at least this far apart
CROSS_TOL = 0.15  # 90° / 270° label distance from the centre, as a share of the 0-180 span
RING_SEARCH = (0.2, 0.95)  # the vessel ring lies within these shares of the label distance
RING_BAND_SHARE = 0.3  # the ring's outer edge: where the drawing density falls below this share
MIN_RING_POINTS = 40  # segment ends needed to call a ring the vessel outline
# Head nozzles: inside the vessel circle, a mark's leader points at the nozzle's flange circle.
LEADER_REACH = 2.0  # a leader starts within this many text heights of its mark
LEADER_JOIN_PT = 1.0  # a line going on from a leader's end starts this close to it
TIP_TOL = (1.5, 0.15)  # leader tip off the flange rim: at most max(pt, share of the radius)
HEAD_NOZZLE_RING = 0.9  # a head nozzle's flange lies within this share of the vessel radius
MIN_FLANGE_PT = 2.0  # smaller circles are bolt holes or dots
ON_AXIS_SHARE = 0.05  # a nozzle this close to the centre sits on the axis: it has no angle
# Side outlets (a gooseneck over the top head): in plan, a pipe drawn from the axis out past
# the vessel to a flange, with the dimension from the centre to that flange's face.
OUTLET_CENTRE = 0.1  # the pipe and its dimension start this close to the centre, in radii
OUTLET_PARALLEL_DEG = 2.0  # lines along (or square to) the direction within this angle
OUTLET_EDGE_PT = 0.5  # pipe edge pieces this close across the direction are one edge
OUTLET_JOIN_PT = 2.0  # and one line when their ends are this close along it
OUTLET_RUN = 0.5  # the pipe edges are drawn at least this share of the way to the face
OUTLET_FACE = (1.5, 0.02)  # the dimension ends on the face within max(pt, share of its length)
OUTLET_FACE_SPAN = 0.8  # the face line covers at least this share of the pipe width
OUTLET_OD_MATCH = 0.15  # measured pipe OD within this share of a mark's nominal OD names it
CENTRE_LINE = re.compile(r"^(?:℄|‰|C\.?L\.?)$")  # ‰: how one drawing font maps the ℄ glyph
AXIS_CALLOUT_DEG = 5.0  # a `1700 TO ℄` callout runs along its nozzle's direction within this
AXIS_CALLOUT_REACH = 6.0  # and stands within this many text heights of the nozzle's bubble
AXIS_CALLOUT_CLEAR = 12.0  # with no other bubble along that direction within this many
CALLOUT_WORD_REACH = 2.5  # text heights from one word of the callout to the next
CALLOUT_ACROSS = 1.5  # text heights the words of one callout line stand off it (a ℄ glyph box)


def _bearing(circle: Circle, x: float, y: float) -> float:
    """Clockwise angle from page-up, degrees (page y grows downwards)."""
    return math.degrees(math.atan2(x - circle.cx, circle.cy - y)) % 360


def _distance(circle: Circle, x: float, y: float) -> float:
    return math.hypot(x - circle.cx, y - circle.cy)


def _stubs(circle: Circle, segments: list[Segment]) -> list[tuple[float, float, float]]:
    """(bearing, outer x, outer y) of segments that leave the circle radially."""
    stubs = []
    for seg in segments:
        ends = sorted([(seg.x0, seg.y0), (seg.x1, seg.y1)], key=lambda p: _distance(circle, *p))
        (ix, iy), (ox, oy) = ends
        if abs(_distance(circle, ix, iy) - circle.r) > RIM_TOL * circle.r:
            continue
        if _distance(circle, ox, oy) <= circle.r * (1 + RIM_TOL):
            continue
        outer = _bearing(circle, ox, oy)
        direction = math.degrees(math.atan2(ox - ix, iy - oy)) % 360
        # Pipe edges are offset from the axis; their direction gives the nozzle angle.
        if abs((outer - direction + 180) % 360 - 180) <= RADIAL_TOL_DEG:
            stubs.append((direction, ox, oy))
    return stubs


def _axis_label(token: Token) -> str:
    """A token's text as an axis label: OCR of labels drawn as lines reads `0°` as `o°` and
    glues the neighbouring stroke (`90°(`)."""
    text = normalize(token.text)
    if token.method == "ocr":
        text = re.sub(r"^O(?=°$)", "0", text.strip("()[],.;:'\""))
    return text


def _label_bearing(circle: Circle, tokens: list[Token], labels: tuple[str, ...]) -> float | None:
    """Bearing of the view's own label: the nearest one, as a sheet often has several views
    whose labels reach into each other's ring."""
    found = [
        (dist, token)
        for token in tokens
        if _axis_label(token) in labels
        and LABEL_RING[0]
        <= (dist := _distance(circle, token.cx, token.cy) / circle.r)
        <= LABEL_RING[1]
    ]
    if not found:
        return None
    token = min(found, key=lambda f: f[0])[1]
    return _bearing(circle, token.cx, token.cy)


def _first_label_bearing(
    circle: Circle, tokens: list[Token], labels: tuple[str, ...]
) -> float | None:
    """Bearing of the first kind of label in `labels` the view has."""
    for label in labels:
        if (bearing := _label_bearing(circle, tokens, (label,))) is not None:
            return bearing
    return None


def _frame(circle: Circle, tokens: list[Token]) -> tuple[float, int]:
    """(bearing of 0°, +1 clockwise / -1 counter-clockwise) from the drawing's own labels.

    Labels sit beside the axis, not on it, so the zero is snapped to the nearest quarter turn.
    Degree labels win over compass letters: a lone `N` or `E` is often a word of a note."""
    label = _first_label_bearing(circle, tokens, ZERO_LABELS)
    zero = (round(label / 90) * 90) % 360 if label is not None else 0.0
    quarter = _first_label_bearing(circle, tokens, QUARTER_LABELS)
    if quarter is None:
        return zero, 1
    return zero, 1 if (quarter - zero) % 360 < 180 else -1


def _view_circle(page: Page) -> Circle:
    """The circle the angle labels surround; the largest circle when the page has no labels."""
    labels = [t for t in page.tokens if _axis_label(t) in ANGLE_LABELS]
    if len(labels) < 2:
        return max(page.circles, key=lambda c: c.r)
    cx = sum(t.cx for t in labels) / len(labels)
    cy = sum(t.cy for t in labels) / len(labels)
    reach = sum(math.hypot(t.cx - cx, t.cy - cy) for t in labels) / len(labels)
    big = [c for c in page.circles if c.r >= MIN_VIEW_RADIUS * reach] or page.circles
    return min(big, key=lambda c: math.hypot(c.cx - cx, c.cy - cy))


def _angle_gap(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


def _stub_for(circle: Circle, stubs, token: Token) -> tuple[float, float] | None:
    """(stub bearing, score bonus) of the stub a mark names, or None."""
    bearing, ox, oy = min(stubs, key=lambda s: math.hypot(token.cx - s[1], token.cy - s[2]))
    if math.hypot(token.cx - ox, token.cy - oy) <= MARK_SEARCH * circle.r:
        return bearing, 0.0
    dist = _distance(circle, token.cx, token.cy) / circle.r
    if not MARK_RING[0] <= dist <= MARK_RING[1]:
        return None
    bearing = _supported_bearing(stubs, _bearing(circle, token.cx, token.cy))
    return None if bearing is None else (bearing, BUBBLE_PENALTY)


def _supported_bearing(stubs, direction: float) -> float | None:
    """The stub direction a bubble most likely names: the best drawn one near its direction.

    A nozzle is drawn with several radial lines (both pipe edges, the flange), a stray line
    (a davit arm, a leader) with one or two, so directions are weighed by how many lines
    support them, discounted by how far they turn away from the bubble."""
    offsets = sorted(
        (b - direction + 180) % 360 - 180
        for b, _, _ in stubs
        if _angle_gap(b, direction) <= BUBBLE_SNAP_DEG
    )
    if not offsets:
        return None
    groups = [[offsets[0]]]
    for offset in offsets[1:]:
        if offset - groups[-1][-1] <= SAME_DIRECTION_DEG:
            groups[-1].append(offset)
        else:
            groups.append([offset])

    def support(group: list[float]) -> float:
        mean = sum(group) / len(group)
        return len(group) * math.exp(-((mean / DIRECTION_SPREAD_DEG) ** 2))

    best = max(groups, key=support)
    return (direction + min(best, key=abs)) % 360


def read_page(page: Page) -> list[Candidate]:
    if not page.circles:
        return []
    circle = _view_circle(page)
    stubs = _stubs(circle, page.segments)
    if not stubs:
        return []
    zero, sense = _frame(circle, page.tokens)
    found = []
    for token in page.tokens:
        mark = clean_mark(normalize(token.text))
        if not NOZZLE_MARK.match(mark):
            continue
        hit = _stub_for(circle, stubs, token)
        if hit is None:
            continue
        bearing, bonus = hit
        angle = round(((bearing - zero) * sense) % 360, 1) % 360  # 359.97 rounds to 0, not 360
        how = "at its stub" if bonus == 0 else "nearest stub in its direction"
        source = Source(
            document=page.document,
            page=page.number,
            bbox=token.bbox,
            raw_text=f"{token.text} at {angle}° ({how})",
            method="vector",
        )
        found.append(
            Candidate(f"nozzles.{mark}.orientation", angle, "deg", source, "plan_angle", bonus)
        )
    return found


def read_vesor(pages: list[Page]) -> list[Candidate]:
    return [c for page in pages for c in read_page(page)]


def _written_angle(
    page: Page, circle: Circle, stubs, bearing: float, measured: float, zero: float, sense: int
) -> float | None:
    """An angle the drawing writes beside a stub (`45°`): it states what the stub shows, so it wins
    over the measured direction when both agree within a few degrees. The view's own axis labels
    (`0°`, `90°`...) are not nozzle angles, a written angle belongs only to the stub it stands
    along, and fractional values (`11,25°`, `5,625°`) are angular dimensions between two stubs,
    not orientations, which drawings write in whole degrees."""
    best = None
    for token in page.tokens:
        text = normalize(token.text)
        match = re.fullmatch(r"(\d{1,3})°", text)
        if not match or text in ANGLE_LABELS:
            continue
        distance = _distance(circle, token.cx, token.cy) / circle.r
        if not WRITTEN_RING[0] <= distance <= WRITTEN_RING[1]:
            continue
        direction = _bearing(circle, token.cx, token.cy)
        nearest = min(stubs, key=lambda stub: _angle_gap(stub[0], direction))[0]
        if _angle_gap(nearest, bearing) > SAME_DIRECTION_DEG:
            continue
        value = float(match.group(1)) % 360
        where = ((direction - zero) * sense) % 360
        gap = _angle_gap(value, measured)
        if gap > WRITTEN_SNAP_DEG or _angle_gap(where, measured) > WRITTEN_PLACE_DEG:
            continue
        if best is None or gap < best[0]:
            best = (gap, value)
    return best[1] if best else None


def _label_crosses(page: Page) -> list[tuple[float, float, float]]:
    """(centre x, centre y, label distance) of views whose axis labels form a cross: `0°` facing
    `180°`, and a `90°` or `270°` label square to that axis at the same distance. Labels of
    different views on one sheet do not line up that way."""
    labels: dict[str, list[Token]] = {}
    for token in page.tokens:
        text = _axis_label(token)
        if text in ANGLE_LABELS:
            labels.setdefault(text, []).append(token)

    def near(key: str, x: float, y: float, tol: float) -> bool:
        return any(math.hypot(t.cx - x, t.cy - y) < tol for t in labels.get(key, []))

    crosses = []
    for zero in labels.get("0°", []):
        for half in labels.get("180°", []):
            span = math.hypot(half.cx - zero.cx, half.cy - zero.cy)
            if span < MIN_CROSS_PT:
                continue
            cx, cy = (zero.cx + half.cx) / 2, (zero.cy + half.cy) / 2
            nx, ny = -(half.cy - zero.cy) / span, (half.cx - zero.cx) / span  # square to 0-180
            a = (cx + nx * span / 2, cy + ny * span / 2)
            b = (cx - nx * span / 2, cy - ny * span / 2)
            tol = CROSS_TOL * span
            if any(near(key, *side, tol) for key in ("90°", "270°") for side in (a, b)):
                crosses.append((cx, cy, span / 2))
    return crosses


def _ring_radius(page: Page, cx: float, cy: float, reach: float) -> float | None:
    """Outer radius of the densest ring of drawing around a view centre: the vessel outline,
    however it is drawn (one curve, arcs cut by nozzles, or thousands of short pieces)."""
    counts: dict[int, int] = {}
    for seg in page.segments:
        for x, y in ((seg.x0, seg.y0), (seg.x1, seg.y1)):
            r = math.hypot(x - cx, y - cy)
            if RING_SEARCH[0] * reach <= r <= RING_SEARCH[1] * reach:
                counts[round(r)] = counts.get(round(r), 0) + 1
    if not counts:
        return None
    peak = max(counts, key=lambda r: sum(counts.get(r + d, 0) for d in (-1, 0, 1)))
    floor = RING_BAND_SHARE * counts[peak]
    outer = peak
    while counts.get(outer + 1, 0) >= floor:
        outer += 1
    return float(outer) if counts[peak] >= MIN_RING_POINTS else None


def _labelled_circles(page: Page) -> list[Circle]:
    circles = []
    for cx, cy, reach in _label_crosses(page):
        radius = _ring_radius(page, cx, cy, reach)
        if radius:
            circles.append(Circle(cx, cy, radius))
    return circles


def _far_ends(page: Page, x: float, y: float, reach: float) -> list[tuple[float, float]]:
    """Far ends of the segments that start within `reach` of a point and leave that reach."""
    ends = []
    for seg in page.segments:
        a, b = (seg.x0, seg.y0), (seg.x1, seg.y1)
        for start, end in ((a, b), (b, a)):
            if math.hypot(start[0] - x, start[1] - y) <= reach < math.hypot(end[0] - x, end[1] - y):
                ends.append(end)
    return ends


def _leader_tips(page: Page, token: Token) -> list[list[tuple[float, float]]]:
    """Ends of the lines leaving a mark: first the lines that start at it, then the lines that
    go on from those (a leader drawn from a corner of the mark's bubble, or with a bend)."""
    direct = _far_ends(page, token.cx, token.cy, LEADER_REACH * token.height)
    onward = [end for x, y in direct for end in _far_ends(page, x, y, LEADER_JOIN_PT)]
    return [direct, onward]


def _pointed_flange(page: Page, view: Circle, token: Token) -> Circle | None:
    """The flange circle inside the plan view that a mark's leader ends on, if any."""
    flanges = [
        c
        for c in page.circles
        if c.r >= MIN_FLANGE_PT and _distance(view, c.cx, c.cy) + c.r <= HEAD_NOZZLE_RING * view.r
    ]
    for tips in _leader_tips(page, token):
        best, gap = None, math.inf
        for x, y in tips:
            for flange in flanges:
                off = abs(math.hypot(x - flange.cx, y - flange.cy) - flange.r)
                if off <= max(TIP_TOL[0], TIP_TOL[1] * flange.r) and off < gap:
                    best, gap = flange, off
        if best is not None:
            return best
    return None


def _head_nozzle_candidates(
    page: Page, view: Circle, frame: tuple[float, int], mark: str, token: Token
) -> list[Candidate]:
    """Where a head nozzle stands in plan: its offset from the axis, as a share of the vessel
    radius (reconcile turns it into mm with the shell radius), and its angle."""
    flange = _pointed_flange(page, view, token)
    if flange is None:
        return []
    share = _distance(view, flange.cx, flange.cy) / view.r
    source = Source(
        document=page.document,
        page=page.number,
        bbox=token.bbox,
        raw_text=f"{mark}: flange at {share:.3f} of the vessel radius in plan",
        method="vector",
        component="nozzle",
        region_kind="drawing",
        reference="plan_radius",
        view_bbox=(view.cx - view.r, view.cy - view.r, view.cx + view.r, view.cy + view.r),
    )
    found = [Candidate(f"nozzles.{mark}.offset", round(share, 4), None, source, "plan_offset")]
    if share < ON_AXIS_SHARE:
        return found
    zero, sense = frame
    measured = round(((_bearing(view, flange.cx, flange.cy) - zero) * sense) % 360, 1) % 360
    angle = round(measured) % 360 if _angle_gap(measured, round(measured)) <= 0.5 else measured
    angle_source = source.model_copy(
        update={
            "raw_text": f"{mark}: {angle:g}° to its flange from the plan centre",
            "reference": "plan_zero",
            "original_value": measured,
            "original_unit": "deg",
        }
    )
    found.append(Candidate(f"nozzles.{mark}.orientation", angle, "deg", angle_source, "plan_angle"))
    return found


def _beside_written_angle(
    page: Page, circle: Circle, mark: Token
) -> tuple[float, Token, bool] | None:
    """(angle, its label) of the angle written beside a mark's bubble, in the same direction
    from the view centre: on the bubble's own text line (`260° M1 270°`, `180° A2 B4`), else
    over or under its stack of bubbles (`A1 L6` over `0°`). An angle on another line beside
    the bubble belongs to the next mark (`350° M6` under `M3`) or a lug (`162° TRUNNION`)."""
    reach = BESIDE_HEIGHTS * mark.height
    mark_bearing = _bearing(circle, mark.cx, mark.cy)
    line, column = [], []
    for token in page.tokens:
        match = WRITTEN_ANGLE.fullmatch(_axis_label(token))
        if not match:
            continue
        gap = math.hypot(mark.cx - token.cx, mark.cy - token.cy)
        if gap > reach:
            continue
        ring = _distance(circle, token.cx, token.cy) / circle.r
        turn = _angle_gap(_bearing(circle, token.cx, token.cy), mark_bearing)
        found = (gap, float(match.group(1).replace(",", ".")) % 360, token)
        # On the bubble's own line the angle is the bubble's wherever the row stands; in its
        # column only within the view's label ring.
        if _same_line(token, mark) and turn <= BESIDE_LINE_DEG:
            if not _nearer_across(page, mark, token):
                line.append(found)
        elif (
            abs(token.cx - mark.cx) <= BESIDE_COLUMN * mark.height
            and turn <= BESIDE_DEG
            and WRITTEN_RING[0] <= ring <= WRITTEN_RING[1]
        ):
            column.append(found)
    candidates = line or column
    # `260° M1 270°`: a bubble beside its axis label is named by the angle that is not an axis.
    off_axis = [f for f in candidates if f[1] % 90]
    best = min(off_axis or candidates, default=None, key=lambda f: f[0])
    return (best[1], best[2], bool(line)) if best else None


def _same_line(a: Token, b: Token) -> bool:
    """Two words of one text line: their heights overlap over most of the smaller one."""
    overlap = min(a.bbox[3], b.bbox[3]) - max(a.bbox[1], b.bbox[1])
    return overlap >= BESIDE_LINE * min(a.height, b.height)


def _nearer_across(page: Page, mark: Token, label: Token) -> bool:
    """`P1 200° A1`: an angle between two bubbles of a line belongs to the nearer one (the one
    it follows when both are as near); A1 is named by its own label elsewhere."""
    side = 1 if label.cx > mark.cx else -1
    gap = abs(label.cx - mark.cx)
    for other in page.tokens:
        if other is mark or not NOZZLE_MARK.match(clean_mark(normalize(other.text))):
            continue
        if not _same_line(other, label):  # a bubble of the label's row
            continue
        if (other.cx - label.cx) * side > 0 and abs(other.cx - label.cx) <= gap:
            return True
    return False


def _overrules(
    written: float, measured: float, circle: Circle, mark: Token, zero: float, sense: int
) -> bool:
    """The angle written beside a bubble wins over the stub found for it when they disagree and
    the written one is nearer where the bubble stands: that stub is another part (a lug, a
    trunnion) or the nozzle of the next direction. Angular dimensions between two nozzles
    (`13°` from the axis, `22,5°`) do not qualify: they are fractions or stand off the bubble."""
    if not written.is_integer() or _angle_gap(written, measured) <= WRITTEN_SNAP_DEG:
        return False
    standing = ((_bearing(circle, mark.cx, mark.cy) - zero) * sense) % 360
    return _angle_gap(written, standing) < _angle_gap(measured, standing)


def _beside_candidate(
    page: Page, circle: Circle, mark: str, token: Token, angle: float, label: Token
) -> Candidate:
    source = Source(
        document=page.document,
        page=page.number,
        bbox=union_bbox([token.bbox, label.bbox]),
        raw_text=f"{mark}: {angle:g}° {WRITTEN_BESIDE}",
        method="vector",
        component="nozzle",
        region_kind="drawing",
        reference="plan_zero",
        view_bbox=(
            circle.cx - 2 * circle.r,
            circle.cy - 2 * circle.r,
            circle.cx + 2 * circle.r,
            circle.cy + 2 * circle.r,
        ),
    )
    return Candidate(
        f"nozzles.{mark}.orientation", angle, "deg", source, "plan_angle", BESIDE_ANGLE_BONUS
    )


def _view_box(circle: Circle) -> tuple[float, float, float, float]:
    return (
        circle.cx - 2 * circle.r,
        circle.cy - 2 * circle.r,
        circle.cx + 2 * circle.r,
        circle.cy + 2 * circle.r,
    )


Local = Callable[[float, float], tuple[float, float]]


def _ray(circle: Circle, bearing: float) -> Local:
    """Page point -> (along, across) the direction `bearing` from the view centre."""
    rad = math.radians(bearing)
    ux, uy, vx, vy = math.sin(rad), -math.cos(rad), math.cos(rad), math.sin(rad)

    def local(x: float, y: float) -> tuple[float, float]:
        dx, dy = x - circle.cx, y - circle.cy
        return dx * ux + dy * uy, dx * vx + dy * vy

    return local


def _square(main: float, side: float) -> bool:
    """A line whose extent is `main` one way and `side` the other runs that first way."""
    return abs(main) > OUTLET_EDGE_PT and abs(side) <= abs(main) * math.tan(
        math.radians(OUTLET_PARALLEL_DEG)
    )


def _drawn_from(spans: list[tuple[float, float]], start: float, end: float) -> bool:
    """The pieces of one edge, joined, run unbroken from `start` (or before) to `end`."""
    spans = sorted(spans)
    if spans[0][0] > start:
        return False
    reach = spans[0][1]
    for low, high in spans[1:]:
        if low > reach + OUTLET_JOIN_PT:
            break
        reach = max(reach, high)
    return reach >= end


def _pipe_across(
    segments: list[Segment], local: Local, start: float, face: float, radius: float
) -> tuple[float, float] | None:
    """(width, middle across) of the narrowest pipe drawn along the direction from the centre
    at `start`: two edges either side of it, both drawn from the centre most of the way to the
    face. A nozzle on the shell starts at the shell, and one standing on the head is a circle."""
    near = OUTLET_CENTRE * radius
    pieces = []
    for seg in segments:
        (a0, c0), (a1, c1) = local(seg.x0, seg.y0), local(seg.x1, seg.y1)
        low, high = sorted((a0, a1))
        if _square(a1 - a0, c1 - c0) and low >= start - near and high <= face + near:
            pieces.append(((c0 + c1) / 2, low, high))
    pieces.sort()
    edges: list[list[tuple[float, float, float]]] = []
    for piece in pieces:
        if edges and piece[0] - edges[-1][-1][0] <= OUTLET_EDGE_PT:
            edges[-1].append(piece)
        else:
            edges.append([piece])
    run_to = start + OUTLET_RUN * (face - start)
    drawn = [
        sum(p[0] for p in edge) / len(edge)
        for edge in edges
        if _drawn_from([(low, high) for _, low, high in edge], start + near, run_to)
    ]
    pipes = [
        (left - right, (left + right) / 2)
        for left in drawn
        for right in drawn
        if right < left and abs(left + right) / 2 <= near and right < 0 < left
    ]
    return min(pipes) if pipes else None


def _face_at(
    segments: list[Segment], local: Local, face: float, length: float, width: float, middle: float
) -> bool:
    """A flange face drawn square to the direction where the dimension ends, across the pipe."""
    tol = max(OUTLET_FACE[0], OUTLET_FACE[1] * length)
    half = OUTLET_FACE_SPAN * width / 2
    for seg in segments:
        (a0, c0), (a1, c1) = local(seg.x0, seg.y0), local(seg.x1, seg.y1)
        if not _square(c1 - c0, a1 - a0) or abs((a0 + a1) / 2 - face) > tol:
            continue
        if min(c0, c1) <= middle - half and max(c0, c1) >= middle + half:
            return True
    return False


def _side_outlet(
    page: Page, circle: Circle, bearing: float, dims: list[Dimension]
) -> tuple[Dimension, float] | None:
    """(dimension, pipe OD in mm) of a side outlet drawn in the direction `bearing`: a pipe from
    the vessel axis out past the vessel to a flange, measured by a dimension from the centre to
    that flange's face. The dimension also gives the view's scale, which sizes the pipe."""
    local = _ray(circle, bearing)
    for dim in dims:
        seg = dim.segment
        (a0, c0), (a1, c1) = local(seg.x0, seg.y0), local(seg.x1, seg.y1)
        start, face = sorted((a0, a1))
        if not _square(a1 - a0, c1 - c0) or abs(start) > OUTLET_CENTRE * circle.r:
            continue
        if face - start <= circle.r or dim.value_mm <= 0:
            continue
        pipe = _pipe_across(page.segments, local, start, face, circle.r)
        if pipe is None:
            continue
        width, middle = pipe
        if _face_at(page.segments, local, face, face - start, width, middle):
            return dim, width * dim.value_mm / (face - start)
    return None


def _od_mismatch(measured: float, dn: float) -> float:
    nominal = pipe(dn).outside_diameter
    return abs(measured - nominal) / nominal


def _side_outlet_candidates(
    page: Page, named: list[tuple[Circle, str, float]], sizes: dict[str, float]
) -> list[Candidate]:
    """A side outlet found in a direction belongs to the mark of that direction whose pipe size
    matches the pipe drawn: the marks of one angle are stacked together (`V1 L1 B1 L4` at
    180°), and only the gooseneck is drawn from the axis."""
    by_direction: dict[tuple[Circle, int], list[str]] = {}
    for circle, mark, bearing in named:
        if mark in sizes:
            by_direction.setdefault((circle, round(bearing) % 360), []).append(mark)
    if not by_direction:
        return []
    dims = find_dimensions(page, all_axes=True)
    found = []
    for (circle, bearing), marks in by_direction.items():
        outlet = _side_outlet(page, circle, bearing, dims)
        if outlet is None:
            continue
        dim, measured = outlet
        mark = min(marks, key=lambda m: _od_mismatch(measured, sizes[m]))
        if _od_mismatch(measured, sizes[mark]) > OUTLET_OD_MATCH:
            continue
        source = Source(
            document=page.document,
            page=page.number,
            bbox=dim.token.bbox,
            raw_text=(
                f"{mark}: pipe drawn in plan from the axis to a flange {dim.token.text} out "
                f"(OD {measured:.0f} mm at the dimension's scale): it turns out level"
            ),
            method="vector",
            component="nozzle",
            region_kind="drawing",
            reference="axis",
            view_bbox=_view_box(circle),
        )
        found += [
            Candidate(f"nozzles.{mark}.outlet", "side", None, source, "dimension"),
            Candidate(f"nozzles.{mark}.projection", dim.value_mm, "mm", source, "dimension"),
        ]
    return found


def _labelled_view(page: Page, circle: Circle) -> bool:
    """A plan view: three of its axis labels around the circle, or two standing where their
    angles put them relative to each other (`270°` facing `90°` across the circle)."""
    found: dict[str, float] = {}
    for token in page.tokens:
        text = _axis_label(token)
        reach = _distance(circle, token.cx, token.cy) / circle.r
        if text in ANGLE_LABELS and text not in found and LABEL_RING[0] <= reach <= LABEL_RING[1]:
            found[text] = _bearing(circle, token.cx, token.cy)
    if len(found) >= 3:
        return True
    if len(found) < 2:
        return False
    (a, bearing_a), (b, bearing_b) = found.items()
    turn = (int(a[:-1]) - int(b[:-1])) % 360
    drawn = (bearing_a - bearing_b) % 360
    return min(_angle_gap(drawn, turn), _angle_gap(drawn, -turn)) <= PAIR_LABEL_DEG


def _nearest_view(views, token: Token):
    def reach(circle: Circle) -> float:
        return _distance(circle, token.cx, token.cy) / circle.r

    nearby = [(c, st) for c, st in views if st and MARK_RING[0] <= reach(c) <= MARK_RING[1]]
    return min(nearby, key=lambda v: reach(v[0]), default=None)


def _checked_frames(page: Page, views, marks: list[tuple[str, Token]]) -> dict:
    """Each view's (zero, sense), checked against the angles written beside its bubbles. A
    stray label (a `0°` left beside the 270° axis) turns the whole view: when the bubbles
    with a written angle all disagree with their stubs by one same angle, the stubs are right
    and the zero is off by that angle."""
    frames = {circle: _frame(circle, page.tokens) for circle, _ in views}
    offsets: dict = {}
    for _mark, token in marks:
        view = _nearest_view(views, token)
        if view is None:
            continue
        circle, stubs = view
        hit, beside = _stub_for(circle, stubs, token), _beside_written_angle(page, circle, token)
        if hit is None or beside is None or hit[1] != 0:  # only marks at their own stub end
            continue
        zero, sense = frames[circle]
        measured = ((hit[0] - zero) * sense) % 360
        shift = round((beside[0] - measured) % 360)
        # A wrong zero is a wrong axis label, a quarter turn off: other offsets are stubs of
        # something else (a trunnion beside the bubble), not the frame.
        if shift % 90 <= QUARTER_TOL or shift % 90 >= 90 - QUARTER_TOL:
            offsets.setdefault(circle, []).append(round(shift / 90) * 90 % 360)
    for circle, found in offsets.items():
        shift = max(set(found), key=found.count)
        agree = found.count(shift)
        if shift and agree >= FRAME_CHECK_MARKS and agree * 2 > len(found):
            zero, sense = frames[circle]
            frames[circle] = ((zero - shift * sense) % 360, sense)
    return frames


def read_plan_views(
    page: Page, allowed_marks: set[str] | None = None, sizes: dict[str, float] | None = None
) -> list[Candidate]:
    """Read each labelled plan/section on a GA independently. `sizes` (mark -> DN, from the
    nozzle schedule) tells which mark a side outlet drawn in the plan belongs to."""
    from ga2model.extract.nozzle_positions import nozzle_marks

    circles = []
    for circle in sorted(page.circles, key=lambda c: -c.r):
        if any(
            math.hypot(circle.cx - old.cx, circle.cy - old.cy) < RIM_TOL * old.r for old in circles
        ):
            continue
        if _labelled_view(page, circle):
            circles.append(circle)
    for circle in _labelled_circles(page):
        if not any(math.hypot(circle.cx - c.cx, circle.cy - c.cy) < c.r for c in circles):
            circles.append(circle)
    views = [(circle, _stubs(circle, page.segments)) for circle in circles]
    marks = nozzle_marks(page, allowed_marks)
    frames = _checked_frames(page, views, marks)
    found = []
    named: list[tuple[Circle, str, float]] = []  # (view, mark, page bearing of its direction)
    bubbles: list[tuple[Circle, str, Token, float]] = []  # and the bubble naming it
    for mark, token in marks:
        inside = [i for i, c in enumerate(circles) if _distance(c, token.cx, token.cy) < c.r]
        if inside:
            i = min(inside, key=lambda i: circles[i].r)
            view = circles[i]
            frame = _frame(view, page.tokens)
            found += _head_nozzle_candidates(page, view, frame, mark, token)
            continue
        nearby = [
            (circle, stubs)
            for circle, stubs in views
            if stubs
            and MARK_RING[0] <= _distance(circle, token.cx, token.cy) / circle.r <= MARK_RING[1]
        ]
        if not nearby:
            continue
        circle, stubs = min(nearby, key=lambda v: _distance(v[0], token.cx, token.cy) / v[0].r)
        hit = _stub_for(circle, stubs, token)
        zero, sense = frames[circle]
        beside = _beside_written_angle(page, circle, token)
        measured = None if hit is None else round(((hit[0] - zero) * sense) % 360, 1) % 360
        standing = ((_bearing(circle, token.cx, token.cy) - zero) * sense) % 360
        if beside is not None and (
            measured is None
            # written on the bubble's own line and where the bubble stands: it names this
            # mark (a small angle beside it is an angular dimension between two nozzles)
            or (beside[2] and _angle_gap(beside[0], standing) <= LINE_STANDING_DEG)
            or _overrules(beside[0], measured, circle, token, zero, sense)
        ):
            found.append(_beside_candidate(page, circle, mark, token, *beside[:2]))
            named.append((circle, mark, (zero + beside[0] * sense) % 360))
            bubbles.append((circle, mark, token, named[-1][2]))
            continue
        if hit is None:
            continue
        if beside is not None and _angle_gap(beside[0], measured) <= WRITTEN_SNAP_DEG:
            found.append(_beside_candidate(page, circle, mark, token, *beside[:2]))  # confirms
        bearing, bonus = hit
        named.append((circle, mark, bearing))
        bubbles.append((circle, mark, token, bearing))
        angle = round(((bearing - zero) * sense) % 360, 1) % 360
        raw_angle = angle
        written = _written_angle(page, circle, stubs, bearing, angle, zero, sense)
        if written is not None:
            angle, bonus = written, bonus + WRITTEN_ANGLE_BONUS
        elif _angle_gap(angle, round(angle)) <= GA_ANGLE_ROUNDING_DEG:
            angle = round(angle) % 360
            if angle != raw_angle:
                bonus -= 0.1
        source = Source(
            document=page.document,
            page=page.number,
            bbox=token.bbox,
            raw_text=f"{mark}: {angle:g}° from radial stub and labelled view axes",
            method="vector",
            component="nozzle",
            region_kind="drawing",
            reference="plan_zero",
            original_value=raw_angle,
            original_unit="deg",
            view_bbox=(
                circle.cx - 2 * circle.r,
                circle.cy - 2 * circle.r,
                circle.cx + 2 * circle.r,
                circle.cy + 2 * circle.r,
            ),
        )
        found.append(
            Candidate(f"nozzles.{mark}.orientation", angle, "deg", source, "plan_angle", bonus)
        )
    axis_callouts = _axis_callout_candidates(page, bubbles)
    return _named_at_stub(found) + _side_outlet_candidates(page, named, sizes or {}) + axis_callouts


def _axis_callouts(page: Page, height: float) -> list[tuple[Token, float]]:
    """(number, mm) of the `1700 TO ℄` callouts: a standout measured from the vessel axis,
    written along the nozzle (the dimension line often only marks the flange face)."""
    found = []
    for token in page.tokens:
        if not re.fullmatch(r"\d{2,5}", token.text):
            continue
        to = _next_word(page, token, height, _extent(token))
        if to is None or normalize(to.text) != "TO":
            continue
        symbol = _next_word(page, to, height, _extent(to))
        if symbol is not None and CENTRE_LINE.match(normalize(symbol.text)):
            found.append((token, float(token.text)))
    return found


def _extent(token: Token) -> float:
    """About how long a word is along the direction it is written in."""
    ux, uy = token.direction
    return abs((token.bbox[2] - token.bbox[0]) * ux) + abs((token.bbox[3] - token.bbox[1]) * uy)


def _next_word(page: Page, token: Token, height: float, length: float) -> Token | None:
    """The word written after `token` (`length` long) on its line, the way the text runs."""
    ux, uy = token.direction
    ahead = []
    for other in page.tokens:
        dx, dy = other.cx - token.cx, other.cy - token.cy
        along, across = dx * ux + dy * uy, abs(dy * ux - dx * uy)
        if 0 < along <= length + CALLOUT_WORD_REACH * height and across <= CALLOUT_ACROSS * height:
            ahead.append((along, other))
    return min(ahead, key=lambda a: a[0])[1] if ahead else None


def _axis_callout_candidates(
    page: Page, bubbles: list[tuple[Circle, str, Token, float]]
) -> list[Candidate]:
    """A `1700 TO ℄` callout written along a nozzle's direction beside its bubble gives that
    nozzle's standout from the axis: the nearest bubble whose direction the text runs along."""
    if not bubbles:
        return []
    height = min(token.height for _, _, token, _ in bubbles)
    best: dict[str, tuple[float, Token, float, Circle, Token]] = {}
    for number, value in _axis_callouts(page, height):
        ux, uy = number.direction
        near = []
        for circle, mark, token, bearing in bubbles:
            rad = math.radians(bearing)
            cross = abs(ux * -math.cos(rad) - uy * math.sin(rad))
            gap = math.hypot(number.cx - token.cx, number.cy - token.cy)
            if cross <= math.sin(math.radians(AXIS_CALLOUT_DEG)) and gap <= (
                AXIS_CALLOUT_CLEAR * token.height
            ):
                near.append((gap, mark, circle, token))
        if not near:
            continue
        gap, mark, circle, token = min(near, key=lambda n: n[0])
        # Bubbles stacked along one direction (`A5` over `B3`, each with its callout): which
        # callout is whose cannot be told from where they stand.
        if gap > AXIS_CALLOUT_REACH * token.height or {n[1] for n in near} != {mark}:
            continue
        if mark not in best or gap < best[mark][0]:
            best[mark] = (gap, number, value, circle, token)
    found = []
    for mark, (_, number, value, circle, token) in best.items():
        source = Source(
            document=page.document,
            page=page.number,
            bbox=union_bbox([number.bbox, token.bbox]),
            raw_text=f"{mark}: {number.text} TO ℄ written along its direction",
            method="vector",
            component="nozzle",
            region_kind="drawing",
            reference="axis",
            view_bbox=_view_box(circle),
        )
        found.append(Candidate(f"nozzles.{mark}.projection", value, "mm", source, "dimension"))
    return found


def _named_at_stub(found: list[Candidate]) -> list[Candidate]:
    """A mark named by direction only (a bubble away from the view: the elevation view's) gives
    way to the same mark at its own stub end; and any reading gives way to the angle written
    beside the mark's bubble, which states it (the elevation view's bubble of the same mark can
    sit at the end of another view's stub)."""
    angles = [c for c in found if c.path.endswith(".orientation")]
    sure = {c.path for c in angles if c.bonus > BUBBLE_PENALTY}
    written = {c.path: c.value for c in angles if c.source.raw_text.endswith(WRITTEN_BESIDE)}

    def kept(c: Candidate) -> bool:
        if c not in angles:
            return True
        if c.path in written:
            return _angle_gap(c.value, written[c.path]) <= WRITTEN_SNAP_DEG
        return not (c.path in sure and c.bonus <= BUBBLE_PENALTY)

    return [c for c in found if kept(c)]
