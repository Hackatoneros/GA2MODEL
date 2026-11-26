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

from ga2model.extract.candidates import Candidate
from ga2model.extract.units import normalize
from ga2model.extract.vocab import NOZZLE_MARK, clean_mark
from ga2model.ingest import Circle, Page, Segment, Token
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


def _label_bearing(circle: Circle, tokens: list[Token], labels: tuple[str, ...]) -> float | None:
    for token in tokens:
        dist = _distance(circle, token.cx, token.cy) / circle.r
        if normalize(token.text) in labels and LABEL_RING[0] <= dist <= LABEL_RING[1]:
            return _bearing(circle, token.cx, token.cy)
    return None


def _frame(circle: Circle, tokens: list[Token]) -> tuple[float, int]:
    """(bearing of 0°, +1 clockwise / -1 counter-clockwise) from the drawing's own labels.

    Labels sit beside the axis, not on it, so the zero is snapped to the nearest quarter turn."""
    label = _label_bearing(circle, tokens, ZERO_LABELS)
    zero = (round(label / 90) * 90) % 360 if label is not None else 0.0
    quarter = _label_bearing(circle, tokens, QUARTER_LABELS)
    if quarter is None:
        return zero, 1
    return zero, 1 if (quarter - zero) % 360 < 180 else -1


def _view_circle(page: Page) -> Circle:
    """The circle the angle labels surround; the largest circle when the page has no labels."""
    labels = [t for t in page.tokens if normalize(t.text) in ANGLE_LABELS]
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


def read_plan_views(page: Page, allowed_marks: set[str] | None = None) -> list[Candidate]:
    """Read each labelled plan/section on a GA independently."""
    from ga2model.extract.nozzle_positions import nozzle_marks

    circles = []
    for circle in sorted(page.circles, key=lambda c: -c.r):
        if any(
            math.hypot(circle.cx - old.cx, circle.cy - old.cy) < RIM_TOL * old.r for old in circles
        ):
            continue
        labels = {
            normalize(t.text)
            for t in page.tokens
            if normalize(t.text) in ANGLE_LABELS
            and LABEL_RING[0] <= _distance(circle, t.cx, t.cy) / circle.r <= LABEL_RING[1]
        }
        if len(labels) >= 3:
            circles.append(circle)
    views = [(circle, _stubs(circle, page.segments)) for circle in circles]
    found = []
    for mark, token in nozzle_marks(page, allowed_marks):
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
        if hit is None:
            continue
        bearing, bonus = hit
        zero, sense = _frame(circle, page.tokens)
        angle = round(((bearing - zero) * sense) % 360, 1) % 360
        raw_angle = angle
        if _angle_gap(angle, round(angle)) <= GA_ANGLE_ROUNDING_DEG:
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
    return found
