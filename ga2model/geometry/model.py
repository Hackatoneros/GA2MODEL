"""Parametric equipment: turn an `Equipment` into solids placed in mm.

Vertical vessels (skirt or legs) and horizontal vessels (saddles) share one builder: a `Frame`
maps the nozzle `elevation` axis and the nozzle angle onto the vessel axis (Z or X, see the
schema conventions).

Each part lists the schema paths it is built from: the link from a 3D element back to the
values, and from there to the drawing region they were read from.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ga2model.schema import Course, Equipment, Head, Nozzle

Vec3 = tuple[float, float, float]
UP: Vec3 = (0.0, 0.0, 1.0)
EAST: Vec3 = (1.0, 0.0, 0.0)

# Simplified catalogue data (ASME B36.10 pipe OD, B16.5 class 150 flange OD), mm by DN.
PIPE_OD = {
    15: 21.3, 20: 26.7, 25: 33.4, 32: 42.2, 40: 48.3, 50: 60.3, 65: 73.0, 80: 88.9, 90: 101.6,
    100: 114.3, 125: 141.3, 150: 168.3, 200: 219.1, 250: 273.1, 300: 323.9, 350: 355.6,
    400: 406.4, 450: 457.0, 500: 508.0, 600: 610.0, 700: 711.0, 750: 762.0, 800: 813.0,
    900: 914.0, 1000: 1016.0, 1200: 1219.0,
}  # fmt: skip
FLANGE_OD = {
    15: 89, 20: 98, 25: 108, 32: 117, 40: 127, 50: 152, 65: 178, 80: 190, 90: 216, 100: 229,
    125: 254, 150: 279, 200: 343, 250: 406, 300: 483, 350: 533, 400: 597, 450: 635, 500: 698,
    600: 813,
}  # fmt: skip
DEFAULT_DN = 100
NECK_WALL_RATIO = 0.08
FLANGE_THICKNESS_RATIO = 0.1
MIN_FLANGE_THICKNESS = 20.0
MIN_NECK_OUTSIDE = 50.0  # minimum visible neck beyond the shell when projection is too short
HEAD_NOZZLE_STANDOUT = 200.0  # flange face above the head when the elevation is unknown
LEG_SIZE = 200.0
LEG_COUNT = 4
LEG_OVERLAP = 300.0  # legs run this far up the shell
SKIRT_THICKNESS_RATIO = 1.0  # skirt plate = shell thickness
COURSE_FIT = 0.01  # courses are drawn only when they add up to their part within this share
SADDLE_WIDTH = 250.0  # along the vessel axis
SADDLE_SPAN_RATIO = 0.7  # across the vessel, of the shell outer diameter
FOUNDATION_DEPTH_MM = 200.0
FOUNDATION_MARGIN_MM = 200.0


@dataclass(frozen=True)
class Cylinder:
    start: Vec3
    axis: Vec3
    length: float
    radius: float
    inner_radius: float | None = None


@dataclass(frozen=True)
class HeadSolid:
    """Revolved head profile: `base` is the centre of the tangent line, `axis` points outwards."""

    base: Vec3
    axis: Vec3
    radius: float
    depth: float
    kind: str


@dataclass(frozen=True)
class Box:
    centre: Vec3
    size: Vec3


Solid = Cylinder | HeadSolid | Box


@dataclass
class Part:
    name: str
    role: str  # shell | head | nozzle | support
    solids: list[Solid]
    paths: list[str]
    notes: list[str] = field(default_factory=list)


@dataclass
class Frame:
    """Main dimensions every part needs, resolved once, and the vessel axis they hang from.

    Positions along the axis are in the nozzle `elevation` coordinate: absolute Z for a vertical
    vessel, X from the first tangent line for a horizontal one."""

    inner_radius: float
    thickness: float
    tangent_length: float
    support_height: float
    horizontal: bool

    @property
    def outer_radius(self) -> float:
        return self.inner_radius + self.thickness

    @property
    def axis(self) -> Vec3:
        return EAST if self.horizontal else UP

    @property
    def start_tl(self) -> float:
        return 0.0 if self.horizontal else self.support_height

    @property
    def end_tl(self) -> float:
        return self.start_tl + self.tangent_length

    def point(self, position: float) -> Vec3:
        """The point on the vessel axis at `position` (elevation coordinate)."""
        if self.horizontal:
            return (position, 0.0, self.support_height)
        return (0.0, 0.0, position)

    def radial(self, angle_deg: float) -> Vec3:
        """Unit direction away from the axis for a nozzle angle."""
        if self.horizontal:
            return section_direction(angle_deg)
        return plan_direction(angle_deg)


def _num(value: float | None, name: str) -> float:
    if value is None:
        raise ValueError(f"geometry needs {name}; it was not extracted and has no default")
    return float(value)


def _frame(eq: Equipment) -> Frame:
    return Frame(
        inner_radius=_num(eq.shell.inner_diameter.number, "shell.inner_diameter") / 2,
        thickness=_num(eq.shell.thickness.number, "shell.thickness"),
        tangent_length=_num(eq.shell.tangent_length.number, "shell.tangent_length"),
        support_height=_num(eq.support.height.number, "support.height"),
        horizontal=eq.horizontal,
    )


def _add(a: Vec3, b: Vec3, k: float = 1.0) -> Vec3:
    return (a[0] + k * b[0], a[1] + k * b[1], a[2] + k * b[2])


def plan_direction(angle_deg: float) -> Vec3:
    """Plant convention: 0 deg = North = +Y, clockwise seen from above."""
    rad = math.radians(angle_deg)
    return (math.sin(rad), math.cos(rad), 0.0)


def section_direction(angle_deg: float) -> Vec3:
    """Horizontal vessels: 0 deg = up (+Z), clockwise looking along +X (90 deg = -Y)."""
    rad = math.radians(angle_deg)
    return (0.0, -math.sin(rad), math.cos(rad))


def _scaled(v: Vec3, k: float) -> Vec3:
    return (k * v[0], k * v[1], k * v[2])


def _head_end(frame: Frame, top: bool) -> tuple[float, Vec3]:
    """(tangent line position, outward axis) of the top / bottom head."""
    if top:
        return frame.end_tl, frame.axis
    return frame.start_tl, _scaled(frame.axis, -1.0)


def _fitting_courses(courses: list[Course], total: float) -> list[tuple[float, float]]:
    """(length, thickness) of each course, bottom first, when every one is known and they
    add up to `total`; else none, and the part is drawn as one ring."""
    rings = [(c.length.number, c.thickness.number) for c in courses]
    if not rings or any(length is None or thk is None for length, thk in rings):
        return []
    if abs(sum(length for length, _ in rings) - total) > COURSE_FIT * total:
        return []
    return rings


def _course_paths(group: str, count: int) -> list[str]:
    return [
        f"{group}.courses.{n}.{name}"
        for n in range(1, count + 1)
        for name in ("length", "thickness", "material")
    ]


def _shell(frame: Frame, eq: Equipment) -> Part:
    """One ring per course, all with the shell inside diameter: a thicker course grows
    outwards. Without courses, one ring of the shell thickness."""
    paths = ["shell.inner_diameter", "shell.thickness", "shell.tangent_length", "support.height"]
    rings = _fitting_courses(eq.shell.courses, frame.tangent_length)
    if not rings:
        rings = [(frame.tangent_length, frame.thickness)]
    else:
        paths += _course_paths("shell", len(rings))
    solids, position = [], frame.start_tl
    for length, thickness in rings:
        solids.append(
            Cylinder(
                frame.point(position),
                frame.axis,
                length,
                frame.inner_radius + thickness,
                frame.inner_radius,
            )
        )
        position += length
    return Part("Shell", "shell", solids, paths)


def _head(frame: Frame, head: Head) -> Part:
    tl, axis = _head_end(frame, head.position == "top")
    thickness = head.thickness.number if head.thickness.known else frame.thickness
    depth = (head.depth.number or 0.0) + thickness
    solid = HeadSolid(
        frame.point(tl), axis, frame.inner_radius + thickness, depth, str(head.kind.value)
    )
    pos = head.position
    paths = [f"heads.{pos}.kind", f"heads.{pos}.depth", "shell.inner_diameter"]
    if head.thickness.known:
        paths.append(f"heads.{pos}.thickness")
    return Part(f"Head {pos}", "head", [solid], paths)


def _saddles(frame: Frame, eq: Equipment) -> Part:
    """Two blocks under the shell, centred on it, tall enough to touch the shell at their edges."""
    paths = ["support.kind", "support.height", "support.spacing"]
    spacing = _num(eq.support.spacing.number, "support.spacing")
    span = SADDLE_SPAN_RATIO * 2 * frame.outer_radius
    touch = math.sqrt(frame.outer_radius**2 - (span / 2) ** 2)
    height = frame.support_height - touch
    middle = frame.tangent_length / 2
    blocks = [
        Box((middle + side * spacing / 2, 0.0, height / 2), (SADDLE_WIDTH, span, height))
        for side in (-1, 1)
    ]
    return Part("Support saddles", "support", blocks, paths)


def _support(frame: Frame, eq: Equipment) -> Part:
    kind = str(eq.support.kind.value)
    paths = ["support.kind", "support.height"]
    if frame.horizontal:
        return _saddles(frame, eq)
    if kind == "foundation":
        width = 2 * frame.outer_radius + FOUNDATION_MARGIN_MM
        slab = Box((0.0, 0.0, -FOUNDATION_DEPTH_MM / 2), (width, width, FOUNDATION_DEPTH_MM))
        return Part(
            "Foundation", "support", [slab], paths, ["foundation shown as a simplified slab"]
        )
    if kind == "legs":
        radius = frame.outer_radius - LEG_SIZE / 2
        height = frame.support_height + LEG_OVERLAP
        legs = [
            Box(
                _add((0, 0, height / 2), plan_direction(45 + 90 * i), radius),
                (LEG_SIZE,) * 2 + (height,),
            )
            for i in range(LEG_COUNT)
        ]
        return Part("Support legs", "support", legs, paths)
    notes = [] if kind == "skirt" else [f"support '{kind}' modelled as a skirt"]
    rings = _fitting_courses(eq.support.courses, frame.support_height)
    if rings:
        paths += _course_paths("support", len(rings))
    else:
        rings = [(frame.support_height, frame.thickness * SKIRT_THICKNESS_RATIO)]
    solids, height = [], 0.0
    shell_rings = _fitting_courses(eq.shell.courses, frame.tangent_length)
    outer = frame.inner_radius + shell_rings[0][1] if shell_rings else frame.outer_radius
    for length, thickness in rings:  # flush with the bottom shell course, from the base up
        solids.append(Cylinder((0, 0, height), UP, length, outer, outer - thickness))
        height += length
    return Part("Support skirt", "support", solids, paths, notes)


def _flange_size(dn: float) -> tuple[float, float, float]:
    """(pipe radius, flange radius, flange thickness) for a nominal size."""
    key = min(PIPE_OD, key=lambda k: abs(k - dn))
    pipe_od = PIPE_OD[key]
    flange_od = FLANGE_OD.get(key, pipe_od * 1.6 + 50)
    return pipe_od / 2, flange_od / 2, max(MIN_FLANGE_THICKNESS, FLANGE_THICKNESS_RATIO * flange_od)


def _nozzle_solids(start: Vec3, axis: Vec3, neck: float, dn: float) -> list[Solid]:
    pipe_r, flange_r, flange_t = _flange_size(dn)
    neck_solid = Cylinder(start, axis, neck, pipe_r, pipe_r * (1 - NECK_WALL_RATIO))
    flange = Cylinder(
        _add(start, axis, neck), axis, flange_t, flange_r, pipe_r * (1 - NECK_WALL_RATIO)
    )
    return [neck_solid, flange]


def _shell_nozzle(frame: Frame, nozzle: Nozzle, dn: float) -> tuple[list[Solid], list[str]]:
    direction = frame.radial(nozzle.orientation.number or 0.0)
    elevation = _num(nozzle.elevation.number, f"nozzles.{nozzle.mark}.elevation")
    _, _, flange_t = _flange_size(dn)
    projection = nozzle.projection.number or 0.0
    notes = []
    if projection < frame.outer_radius + flange_t + MIN_NECK_OUTSIDE:
        projection = frame.outer_radius + flange_t + MIN_NECK_OUTSIDE
        notes.append("projection shorter than the shell radius: drawn at the minimum")
    start = _add(frame.point(elevation), direction, frame.inner_radius)
    neck = projection - flange_t - frame.inner_radius
    return _nozzle_solids(start, direction, neck, dn), notes


def _head_nozzle(frame: Frame, eq: Equipment, nozzle: Nozzle, dn: float) -> list[Solid]:
    top = nozzle.location.value == "top_head"
    head = next(h for h in eq.heads if h.position == ("top" if top else "bottom"))
    thickness = head.thickness.number if head.thickness.known else frame.thickness
    depth = (head.depth.number or 0.0) + thickness
    tl, axis = _head_end(frame, top)
    face = nozzle.elevation.number
    if face is None:
        outward = 1.0 if top else -1.0
        face = tl + (depth + HEAD_NOZZLE_STANDOUT) * outward
    offset = nozzle.offset.number or 0.0
    direction = frame.radial(nozzle.orientation.number or 0.0)
    centre = _add(frame.point(tl), direction, offset)
    pipe_r, _, flange_t = _flange_size(dn)
    projection = nozzle.projection.number
    through_skirt = (
        not top
        and not frame.horizontal
        and projection is not None
        and projection > frame.outer_radius
        and face < tl - depth
    )
    if through_skirt:
        # Below its head and reaching past the shell: the pipe drops from the head and turns
        # out through the skirt, its flange facing out at the standout.
        drop = Cylinder(centre, axis, tl - face, pipe_r, pipe_r * (1 - NECK_WALL_RATIO))
        return [drop, *_nozzle_solids(frame.point(face), direction, projection - flange_t, dn)]
    neck = abs(face - tl) - flange_t
    return _nozzle_solids(centre, axis, neck, dn)


def _nozzle(frame: Frame, eq: Equipment, nozzle: Nozzle) -> Part:
    dn = nozzle.size_dn.number or DEFAULT_DN
    base = f"nozzles.{nozzle.mark}"
    paths = [f"{base}.{f}" for f in ("size_dn", "location", "elevation", "orientation")]
    notes = [] if nozzle.size_dn.number else [f"size unknown: drawn as DN{DEFAULT_DN}"]
    if nozzle.location.value in ("top_head", "bottom_head"):
        solids = _head_nozzle(frame, eq, nozzle, dn)
        paths.append(f"{base}.offset")
    else:
        solids, extra = _shell_nozzle(frame, nozzle, dn)
        notes += extra
        paths.append(f"{base}.projection")
    return Part(nozzle.mark, "nozzle", solids, paths, notes)


def build_parts(eq: Equipment) -> list[Part]:
    frame = _frame(eq)
    parts = [_shell(frame, eq)]
    parts += [_head(frame, head) for head in eq.heads]
    parts.append(_support(frame, eq))
    parts += [
        _nozzle(frame, eq, n)
        for n in eq.nozzles
        if n.state.value != "deleted"
        and n.kind.value != "surface_sensor"
        and (n.elevation.known or n.location.value != "shell")
    ]
    return parts
