"""Callouts that point at a connection: a mark in a circle or a box, with a leader drawn from it
to the part.

The leader ends at an arrowhead, whose apex is the point; or it runs square into a line drawn to
the part, which carries the arrowhead at its far end (compressor GAs hang the mark on the
extension line of the dimension that places the connection). Table cells hold marks too: their
ruling runs on past the cell, so it is not read as a box, and a mark with more than one line
leaving it is not a callout.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np

from ga2model.extract.units import normalize
from ga2model.extract.vocab import marks_of
from ga2model.ingest import Page, Token
from ga2model.ingest.pages import Circle

Point = tuple[float, float]
Box = tuple[float, float, float, float]

NUMBER_MARK = re.compile(r"^\d{3}$")  # compressor GAs number their flanges: `781`
CIRCLE_RADIUS = (0.7, 4.0)  # text heights: a callout circle around its mark
CENTRE_SHARE = 0.6  # of the radius: how far off the circle's centre the mark may sit
BOX_REACH = 2.0  # text heights: a box edge this far from the mark at most
BOX_EDGE_MAX = 8.0  # text heights: longer lines are a table's ruling, not a box
ON_EDGE_PT = 1.5
CLEAR_PT = 3.0  # a leader's far end stands this far outside the circle or box
ARROW_SIDE = (0.3, 2.0)  # text heights: length of an arrowhead's sides
ARROW_BACK = (0.15, 1.0)  # text heights: length of its back edge
ARROW_ANGLE = math.radians(25)  # its sides run within this of the line
SQUARE = math.radians(70)  # a back edge stands at least this far off the line
MEET_PT = 0.6
INTO_LINE_PT = 1.0  # a leader ends this close to the line it runs into
SQUARE_TOL_PT = 0.5  # a line this close to plumb or level is square to the other direction
MIN_CARRIER = 3.0  # text heights: shorter lines are details, not a line drawn to the part
CARRIER_ANGLE = math.radians(60)  # the leader meets that line at least this far off square


@dataclass(frozen=True)
class Callout:
    mark: str
    token: Token
    tip: Point


class Lines:
    """The page's segments as arrays, for point queries over tens of thousands of lines."""

    def __init__(self, page: Page) -> None:
        coords = [(s.x0, s.y0, s.x1, s.y1) for s in page.segments]
        self.xy = np.array(coords, dtype=float).reshape(-1, 4)
        self.length = np.hypot(self.xy[:, 2] - self.xy[:, 0], self.xy[:, 3] - self.xy[:, 1])

    def ends_near(self, point: Point, reach: float) -> list[tuple[Point, Point, float]]:
        """(near end, far end, length) of every segment with an end within `reach`."""
        found = []
        for near, far in ((slice(0, 2), slice(2, 4)), (slice(2, 4), slice(0, 2))):
            ends = self.xy[:, near]
            dist = np.hypot(ends[:, 0] - point[0], ends[:, 1] - point[1])
            for i in np.nonzero(dist <= reach)[0]:
                a, b = self.xy[i, near], self.xy[i, far]
                found.append(((a[0], a[1]), (b[0], b[1]), self.length[i]))
        return found

    def through(self, point: Point, min_length: float) -> list[tuple[Point, Point]]:
        """Segments at least `min_length` long passing within INTO_LINE_PT of the point."""
        x0, y0, x1, y1 = self.xy.T
        long = self.length >= min_length
        dx, dy = x1 - x0, y1 - y0
        with np.errstate(invalid="ignore", divide="ignore"):
            t = np.clip(((point[0] - x0) * dx + (point[1] - y0) * dy) / self.length**2, 0, 1)
        dist = np.hypot(x0 + t * dx - point[0], y0 + t * dy - point[1])
        hits = np.nonzero(long & (dist <= INTO_LINE_PT))[0]
        return [((x0[i], y0[i]), (x1[i], y1[i])) for i in hits]

    def square_across(
        self, level: float, horizontal: bool, span: tuple[float, float], min_length: float
    ) -> list[float]:
        """Where lines square to a level (horizontal) or plumb (vertical) line cross it within
        `span` along it, at least `min_length` long: x of the verticals crossing y = level, or y
        of the horizontals crossing x = level."""
        x0, y0, x1, y1 = self.xy.T
        if horizontal:
            at, lo, hi, other = x0, np.minimum(y0, y1), np.maximum(y0, y1), np.abs(x1 - x0)
        else:
            at, lo, hi, other = y0, np.minimum(x0, x1), np.maximum(x0, x1), np.abs(y1 - y0)
        hits = (
            (other < SQUARE_TOL_PT)
            & (self.length >= min_length)
            & (lo - INTO_LINE_PT <= level)
            & (level <= hi + INTO_LINE_PT)
            & (at >= span[0])
            & (at <= span[1])
        )
        return [float(v) for v in at[hits]]


def _unit(a: Point, b: Point) -> Point:
    n = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
    return (b[0] - a[0]) / n, (b[1] - a[1]) / n


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _is_mark(text: str) -> str | None:
    norm = normalize(text)
    marks = marks_of(norm)
    if len(marks) == 1:
        return marks[0]
    return norm if NUMBER_MARK.match(norm) else None


def _circle(page: Page, token: Token) -> Circle | None:
    h = token.text_height
    around = [
        c
        for c in page.circles
        if CIRCLE_RADIUS[0] * h < c.r < CIRCLE_RADIUS[1] * h
        and math.hypot(c.cx - token.cx, c.cy - token.cy) < CENTRE_SHARE * c.r
    ]
    return min(around, key=lambda c: c.r, default=None)


def _box(page: Page, token: Token) -> Box | None:
    """The four lines closest around the mark, each no longer than a box's edge."""
    h = token.text_height
    x0, y0, x1, y1 = token.bbox
    reach, longest = BOX_REACH * h, BOX_EDGE_MAX * h
    top = bottom = left = right = None
    for s in page.segments:
        if s.length > longest:
            continue
        if s.horizontal and min(s.x0, s.x1) <= x0 and max(s.x0, s.x1) >= x1:
            if y0 - reach <= s.y0 <= y0 and (top is None or s.y0 > top):
                top = s.y0
            if y1 <= s.y0 <= y1 + reach and (bottom is None or s.y0 < bottom):
                bottom = s.y0
        elif s.vertical and min(s.y0, s.y1) <= y0 and max(s.y0, s.y1) >= y1:
            if x0 - reach <= s.x0 <= x0 and (left is None or s.x0 > left):
                left = s.x0
            if x1 <= s.x0 <= x1 + reach and (right is None or s.x0 < right):
                right = s.x0
    if top is None or bottom is None or left is None or right is None:
        return None
    return left, top, right, bottom


def _on_outline(p: Point, circle: Circle | None, box: Box | None) -> bool:
    if circle is not None:
        return abs(math.hypot(p[0] - circle.cx, p[1] - circle.cy) - circle.r) <= ON_EDGE_PT
    left, top, right, bottom = box
    inside = left - ON_EDGE_PT <= p[0] <= right + ON_EDGE_PT
    inside = inside and top - ON_EDGE_PT <= p[1] <= bottom + ON_EDGE_PT
    edge = min(abs(p[0] - left), abs(p[0] - right), abs(p[1] - top), abs(p[1] - bottom))
    return inside and edge <= ON_EDGE_PT


def _clear_of(p: Point, circle: Circle | None, box: Box | None) -> bool:
    if circle is not None:
        return math.hypot(p[0] - circle.cx, p[1] - circle.cy) > circle.r + CLEAR_PT
    left, top, right, bottom = box
    inside = left - CLEAR_PT <= p[0] <= right + CLEAR_PT
    return not (inside and top - CLEAR_PT <= p[1] <= bottom + CLEAR_PT)


def _back_edge(lines: Lines, end: Point, along: Point, h: float) -> bool:
    for a, b, length in lines.ends_near(end, ARROW_BACK[1] * h):
        if not ARROW_BACK[0] * h <= length <= ARROW_BACK[1] * h:
            continue
        middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        square = abs(_dot(_unit(a, b), along)) <= math.cos(SQUARE)
        if square and math.hypot(middle[0] - end[0], middle[1] - end[1]) <= MEET_PT:
            return True
    return False


def _apex_ahead(lines: Lines, end: Point, along: Point, h: float) -> Point | None:
    """A line stopping at an arrowhead's back edge: the two sides meet ahead, at the apex."""
    if not _back_edge(lines, end, along, h):
        return None
    tips = [
        b
        for a, b, length in lines.ends_near(end, 0.5 * h)
        if ARROW_SIDE[0] * h <= length <= ARROW_SIDE[1] * h
        and _dot(_unit(a, b), along) >= math.cos(ARROW_ANGLE)
    ]
    for i, a in enumerate(tips):
        if any(math.hypot(a[0] - b[0], a[1] - b[1]) <= MEET_PT for b in tips[i + 1 :]):
            return a
    return None


def _apex_at(lines: Lines, end: Point, along: Point, h: float) -> bool:
    """A line drawn to an arrowhead's apex: two sides leave its end backwards."""
    sides = [
        b
        for a, b, length in lines.ends_near(end, 0.35 * h)
        if ARROW_SIDE[0] * h <= length <= ARROW_SIDE[1] * h
        and -_dot(_unit(a, b), along) >= math.cos(ARROW_ANGLE)
    ]
    return len(sides) >= 2


def _tip(lines: Lines, start: Point, end: Point, h: float) -> Point | None:
    along = _unit(start, end)
    apex = _apex_ahead(lines, end, along, h)
    if apex is not None:
        return apex
    tips: dict[tuple[int, int], Point] = {}
    for a, b in lines.through(end, MIN_CARRIER * h):
        if abs(_dot(_unit(a, b), along)) > math.cos(CARRIER_ANGLE):
            continue
        for far in (a, b):
            if math.hypot(far[0] - end[0], far[1] - end[1]) <= h:
                continue
            way = _unit(end, far)
            side = (round(way[0]), round(way[1]))
            apex = _apex_ahead(lines, far, way, h)
            if apex is not None:
                tips[side] = apex
            elif _apex_at(lines, far, way, h):
                tips[side] = far
    return next(iter(tips.values())) if len(tips) == 1 else None


def find_callouts(page: Page, lines: Lines) -> list[Callout]:
    found = []
    for token in page.tokens:
        mark = None if token.vertical else _is_mark(token.text)
        if mark is None:
            continue
        circle = _circle(page, token)
        box = None if circle is not None else _box(page, token)
        if circle is None and box is None:
            continue
        centre = (circle.cx, circle.cy) if circle is not None else (token.cx, token.cy)
        reach = (circle.r if circle is not None else BOX_EDGE_MAX * token.text_height) * 2
        leaders = [
            (a, b)
            for a, b, _ in lines.ends_near(centre, reach)
            if _on_outline(a, circle, box) and _clear_of(b, circle, box)
        ]
        if len(leaders) != 1:
            continue
        tip = _tip(lines, *leaders[0], token.text_height)
        if tip is not None:
            found.append(Callout(mark, token, tip))
    return found
