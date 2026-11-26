"""The 3D model as the agents see it: a front view over a plan view of the parts, to scale and
in the model's frame, so they can hold it against the drawing's own views and see what is
misplaced, missing or still standing on a typical template."""

from __future__ import annotations

import math

import pymupdf

from ga2model.geometry import build_parts
from ga2model.geometry.model import Bend, Box, Cylinder, HeadSolid, Part, Prism, Revolved, Solid
from ga2model.schema import Equipment

VIEW_PX = 900.0  # the longer side of the drawing area
MARGIN = 60.0
GAP = 50.0  # between the front view and the plan view
LABEL_PT = 9.0
DPI = 110
BODY = (0.62, 0.63, 0.68)
READ = (0.1, 0.35, 0.9)  # a connection where the documents place it
TEMPLATE = (1.0, 0.5, 0.0)  # a connection the 3D placed by service: position not read
OUTLINE = (0.15, 0.15, 0.2)
SCALE_BAR_MM = 1000.0
MIN_WIDTH = 900.0  # room for the titles and the legend beside a tall vessel
TEMPLATE_WORDS = ("template", "not read from the drawing")

Bounds = tuple[tuple[float, float, float], tuple[float, float, float]]


def _bounds(solid: Solid) -> Bounds:
    """The axis-aligned box round a solid."""
    if isinstance(solid, Box):
        ux, uy, _ = solid.x_axis
        sx, sy, sz = solid.size
        half = (abs(ux) * sx + abs(uy) * sy) / 2, (abs(uy) * sx + abs(ux) * sy) / 2, sz / 2
        return _around(solid.centre, half)
    if isinstance(solid, Prism):
        ys, zs = [p[0] for p in solid.points], [p[1] for p in solid.points]
        return (solid.start_x, min(ys), min(zs)), (solid.start_x + solid.length, max(ys), max(zs))
    if isinstance(solid, Bend):
        r = solid.bend_radius
        end = tuple(solid.start[i] + (solid.axis[i] + solid.turn[i]) * r for i in range(3))
        return _spread([solid.start, end], solid.radius)
    if isinstance(solid, Cylinder):
        start, axis, length, radius = solid.start, solid.axis, solid.length, solid.radius
    elif isinstance(solid, HeadSolid):
        start, axis, length, radius = solid.base, solid.axis, solid.depth, solid.radius
    else:  # Revolved: a cone course round its axis
        assert isinstance(solid, Revolved)
        start, axis = solid.base, solid.axis
        radius = max(p[0] for p in solid.points)
        length = max(p[1] for p in solid.points)
    end = tuple(start[i] + axis[i] * length for i in range(3))
    reach = [radius * math.sqrt(max(1 - axis[i] ** 2, 0.0)) for i in range(3)]
    lo = tuple(min(start[i], end[i]) - reach[i] for i in range(3))
    hi = tuple(max(start[i], end[i]) + reach[i] for i in range(3))
    return lo, hi


def _around(centre: tuple, half: tuple) -> Bounds:
    lo = tuple(centre[i] - half[i] for i in range(3))
    return lo, tuple(centre[i] + half[i] for i in range(3))


def _spread(points: list[tuple], radius: float) -> Bounds:
    lo = tuple(min(p[i] for p in points) - radius for i in range(3))
    return lo, tuple(max(p[i] for p in points) + radius for i in range(3))


def _colour(part: Part) -> tuple[float, float, float]:
    if part.role != "nozzle":
        return BODY
    on_template = any(w in note for note in part.notes for w in TEMPLATE_WORDS)
    return TEMPLATE if on_template else READ


def render_model(eq: Equipment) -> bytes:
    """PNG: front view (X right, Z up) over plan view (X right, +Y up), same scale."""
    parts = build_parts(eq)
    boxes = [(part, _bounds(s)) for part in parts for s in part.solids]
    lo = [min(b[0][i] for _, b in boxes) for i in range(3)]
    hi = [max(b[1][i] for _, b in boxes) for i in range(3)]
    dx, dy, dz = (max(hi[i] - lo[i], 1.0) for i in range(3))
    scale = VIEW_PX / max(dx, dy + dz)
    doc = pymupdf.open()
    width = max(2 * MARGIN + dx * scale, MIN_WIDTH)
    page = doc.new_page(width=width, height=3 * MARGIN + GAP + (dy + dz) * scale)
    front_bottom = MARGIN + dz * scale
    plan_bottom = front_bottom + GAP + dy * scale

    def front(x: float, z: float) -> pymupdf.Point:
        return pymupdf.Point(MARGIN + (x - lo[0]) * scale, front_bottom - (z - lo[2]) * scale)

    def plan(x: float, y: float) -> pymupdf.Point:
        return pymupdf.Point(MARGIN + (x - lo[0]) * scale, plan_bottom - (y - lo[1]) * scale)

    # bodies first, connections over them
    for part, (a, b) in sorted(boxes, key=lambda pb: pb[0].role == "nozzle"):
        colour = _colour(part)
        for corner_a, corner_b in ((front(a[0], a[2]), front(b[0], b[2])),
                                   (plan(a[0], a[1]), plan(b[0], b[1]))):  # fmt: skip
            page.draw_rect(pymupdf.Rect(corner_a, corner_b).normalize(), color=OUTLINE,
                           fill=colour, width=0.4, fill_opacity=0.85)  # fmt: skip
    for part in parts:
        if part.role != "nozzle" or not part.solids:
            continue
        a, b = _bounds(part.solids[-1])  # the flange: the face is where the mark goes
        mid = [(a[i] + b[i]) / 2 for i in range(3)]
        for at in (front(mid[0], mid[2]), plan(mid[0], mid[1])):
            page.insert_text(at + (3, -3), part.name, fontsize=LABEL_PT, color=_colour(part))
    page.insert_text((MARGIN, MARGIN - 25), f"FRONT VIEW (X right, Z up)  {dx:.0f} x {dz:.0f} mm",
                     fontsize=12)  # fmt: skip
    page.insert_text((MARGIN, front_bottom + GAP - 10), "PLAN VIEW (X right, +Y up)", fontsize=12)
    bar = (MARGIN, plan_bottom + 30)
    page.draw_line(bar, (bar[0] + SCALE_BAR_MM * scale, bar[1]), color=OUTLINE, width=2)
    page.insert_text((bar[0], bar[1] + 14), f"{SCALE_BAR_MM:.0f} mm.  Grey: bodies (shapes "
                     "typical unless read). Blue: connections where the documents place them. "
                     "Orange: on a typical template, position not read.", fontsize=9)  # fmt: skip
    return page.get_pixmap(dpi=DPI).tobytes("png")
