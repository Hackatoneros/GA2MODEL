"""Nozzle orientation from the VESOR plan view, read geometrically.

The vessel is the largest circle on the page. Each nozzle is a radial stub leaving that circle;
its plan angle comes from the stub direction, and the nearest nozzle mark names it. The zero
direction and the sense of rotation are taken from the `0°` / `90°` (or `N`) labels when the
drawing has them; otherwise 0° is up (North) and angles grow clockwise (plant convention).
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
        inner, outer = _bearing(circle, ix, iy), _bearing(circle, ox, oy)
        if abs((outer - inner + 180) % 360 - 180) <= RADIAL_TOL_DEG:
            stubs.append((outer, ox, oy))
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


def read_page(page: Page) -> list[Candidate]:
    if not page.circles:
        return []
    circle = max(page.circles, key=lambda c: c.r)
    zero, sense = _frame(circle, page.tokens)
    stubs = _stubs(circle, page.segments)
    found = []
    for token in page.tokens:
        mark = clean_mark(normalize(token.text))
        if not NOZZLE_MARK.match(mark) or not stubs:
            continue
        bearing, ox, oy = min(stubs, key=lambda s: math.hypot(token.cx - s[1], token.cy - s[2]))
        if math.hypot(token.cx - ox, token.cy - oy) > MARK_SEARCH * circle.r:
            continue
        angle = round(((bearing - zero) * sense) % 360, 1)
        source = Source(
            document=page.document,
            page=page.number,
            bbox=token.bbox,
            raw_text=f"{token.text} at {angle}°",
            method="vector",
        )
        found.append(Candidate(f"nozzles.{mark}.orientation", angle, "deg", source, "plan_angle"))
    return found


def read_vesor(pages: list[Page]) -> list[Candidate]:
    return [c for page in pages for c in read_page(page)]
