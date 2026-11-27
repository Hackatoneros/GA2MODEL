"""What a viewer would show wrong in a model: a nozzle whose flange face is hidden inside a body,
one that leaves its body and runs into another, two nozzles overlapping. Geometry never moves a
read position to hide these: each one is flagged on the nozzles involved, for the engineer and
the agents to check the readings behind it.

Bodies count as filled by their outer surface (a hollow shell or head still hides what is
inside it), except supports: a skirt is open inside, so an outlet may run through it.
"""

from __future__ import annotations

import math

from ga2model.geometry.model import (
    Bend,
    Box,
    Cylinder,
    HeadSolid,
    Part,
    Prism,
    Revolved,
    Solid,
    Vec3,
    meridian,
)

SAMPLES = 12  # points along each cylinder of a nozzle
FACE_OUT_MM = 2.0  # the face is tested just outside itself, off its own surface
BEND_POINTS = 8
CLEARANCE_MM = 1.0  # overlaps thinner than this are touching, not clashing
OPEN_ROLES = ("support",)  # bodies open inside: a pipe may run through a skirt


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _along(point: Vec3, axis: Vec3, k: float) -> Vec3:
    return (point[0] + k * axis[0], point[1] + k * axis[1], point[2] + k * axis[2])


def _in_polygon(x: float, y: float, polygon: list[tuple[float, float]]) -> bool:
    inside = False
    for i, (x1, y1) in enumerate(polygon):
        x2, y2 = polygon[(i + 1) % len(polygon)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _polar(point: Vec3, base: Vec3, axis: Vec3) -> tuple[float, float]:
    """(distance from the axis, position along it) of a point."""
    d = _sub(point, base)
    t = _dot(d, axis)
    return math.sqrt(max(_dot(d, d) - t * t, 0.0)), t


def _outer_reach(points: tuple[tuple[float, float], ...], t: float) -> float:
    """The largest radius a revolved profile reaches at position `t` along its axis."""
    reach = 0.0
    for i, (r1, a1) in enumerate(points):
        r2, a2 = points[(i + 1) % len(points)]
        if a1 != a2 and min(a1, a2) <= t <= max(a1, a2):
            reach = max(reach, r1 + (r2 - r1) * (t - a1) / (a2 - a1))
    return reach


def inside(point: Vec3, solid: Solid, hollow: bool = False) -> bool:
    """Within the solid's outer surface; `hollow` keeps only a cylinder's wall (a skirt)."""
    if isinstance(solid, Cylinder):
        radial, t = _polar(point, solid.start, solid.axis)
        inner = solid.inner_radius if hollow and solid.inner_radius else 0.0
        return 0.0 < t < solid.length and inner < radial < solid.radius
    if isinstance(solid, Box):
        ux, uy, _ = solid.x_axis
        dx, dy, dz = _sub(point, solid.centre)
        sx, sy, sz = solid.size
        along, across = dx * ux + dy * uy, dy * ux - dx * uy
        return abs(along) < sx / 2 and abs(across) < sy / 2 and abs(dz) < sz / 2
    if isinstance(solid, HeadSolid):
        radial, t = _polar(point, solid.base, solid.axis)
        if solid.kind == "flat" or solid.depth <= 0:
            return 0.0 < t < max(solid.depth, 1.0) and radial < solid.radius
        outline = [(0.0, 0.0), *meridian(solid.kind, solid.radius, solid.depth)]
        return _in_polygon(radial, t, outline)
    if isinstance(solid, Revolved):
        radial, t = _polar(point, solid.base, solid.axis)
        ends = [a for _, a in solid.points]
        return min(ends) < t < max(ends) and radial < _outer_reach(solid.points, t)
    if isinstance(solid, Prism):
        within = solid.start_x < point[0] < solid.start_x + solid.length
        return within and _in_polygon(point[1], point[2], list(solid.points))
    if isinstance(solid, Bend):
        return any(math.dist(point, c) < solid.radius for c in _bend_points(solid))
    return False


def _bend_points(bend: Bend) -> list[Vec3]:
    out = []
    for k in range(BEND_POINTS + 1):
        angle = math.pi / 2 * k / BEND_POINTS
        at = _along(bend.start, bend.axis, bend.bend_radius * math.sin(angle))
        out.append(_along(at, bend.turn, bend.bend_radius * (1 - math.cos(angle))))
    return out


def _path(part: Part) -> list[tuple[Vec3, float]]:
    """Points along a nozzle from its root to its face, with the pipe or flange radius there."""
    out: list[tuple[Vec3, float]] = []
    for solid in part.solids:
        if isinstance(solid, Cylinder):
            out += [(_along(solid.start, solid.axis, solid.length * k / SAMPLES), solid.radius)
                    for k in range(SAMPLES + 1)]  # fmt: skip
        elif isinstance(solid, Bend):
            out += [(c, solid.radius) for c in _bend_points(solid)]
        elif isinstance(solid, Box):
            out.append((solid.centre, min(solid.size) / 2))
    return out


def _face(part: Part) -> Vec3 | None:
    last = part.solids[-1]
    if isinstance(last, Cylinder):
        return _along(last.start, last.axis, last.length + FACE_OUT_MM)
    return None


def clashes(parts: list[Part]) -> dict[str, list[str]]:
    """Per nozzle: what is wrong with it in the model (hidden face, run into a body, overlap)."""
    bodies = [(p.name, s, p.role in OPEN_ROLES) for p in parts if p.role != "nozzle"
              for s in p.solids]  # fmt: skip
    nozzles = [p for p in parts if p.role == "nozzle" and p.solids]

    def body_at(point: Vec3, through: bool = False) -> str | None:
        """The body a point is in; `through` skips supports: a pipe passes a skirt's opening."""
        return next((name for name, s, open_ in bodies
                     if not (through and open_) and inside(point, s, open_)), None)  # fmt: skip

    found: dict[str, list[str]] = {}
    outside: dict[str, list[tuple[Vec3, float]]] = {}
    for part in nozzles:
        face = _face(part)
        hidden = body_at(face) if face is not None else None
        if hidden:
            found.setdefault(part.name, []).append(
                f"flange face inside the {hidden.lower()}: hidden, check its position"
            )
        path = _path(part)
        where = [body_at(point, through=True) for point, _ in path]
        first_in = next((i for i, w in enumerate(where) if w), None)
        out_again = next((i for i in range(first_in or 0, len(where)) if not where[i]), None)
        if first_in is not None and out_again is not None:
            back_in = next((w for w in where[out_again:] if w), None)
            if back_in and not hidden:
                found.setdefault(part.name, []).append(
                    f"runs into the {back_in.lower()} after leaving its body: check its position"
                )
        outside[part.name] = [pr for pr, w in zip(path, where, strict=True) if not w]
    paths = {p.name: _path(p) for p in nozzles}

    def branch(a: str, b: str) -> bool:
        """`a` stands on `b`'s pipe away from its root (a vent on a gooseneck run): meant to
        touch it. Two nozzles rooted at the same spot are a clash, not a branch."""
        (root, r), *_ = paths[a]
        (other, ro), *_ = paths[b]
        on_pipe = any(math.dist(root, q) < r + rq for q, rq in paths[b])
        return on_pipe and math.dist(root, other) > r + ro

    names = sorted(outside)
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            if branch(a, b) or branch(b, a):
                continue
            if any(math.dist(pa, pb) < ra + rb - CLEARANCE_MM
                   for pa, ra in outside[a] for pb, rb in outside[b]):  # fmt: skip
                found.setdefault(a, []).append(f"overlaps {b}: check both positions")
                found.setdefault(b, []).append(f"overlaps {a}: check both positions")
    return found
