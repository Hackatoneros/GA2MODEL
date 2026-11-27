"""Parametric equipment: turn an `Equipment` into solids placed in mm.

Vertical vessels (skirt or legs) and horizontal vessels (saddles) share one builder: a `Frame`
maps the nozzle `elevation` axis and the nozzle angle onto the vessel axis (Z or X, see the
schema conventions).

Each part lists the schema paths it is built from: the link from a 3D element back to the
values, and from there to the drawing region they were read from.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from ga2model.geometry import standards
from ga2model.schema import Course, Equipment, Head, Nozzle, Value, find_head

Vec3 = tuple[float, float, float]
UP: Vec3 = (0.0, 0.0, 1.0)
EAST: Vec3 = (1.0, 0.0, 0.0)

DEFAULT_DN = 100
DEFAULT_FLANGE_TYPE = "WN"
# Types whose neck is one forged piece with the flange (no separate hub over the pipe).
FORGED_NECKS = {"LWN", "IRN"}
FORGED_WALL_RATIO = 0.2  # of the pipe OD, when a forged neck's wall is not given
MIN_NECK_OUTSIDE = 50.0  # minimum visible neck beyond the shell when projection is too short
HEAD_NOZZLE_STANDOUT = 200.0  # flange face above the head when the elevation is unknown
SAME_DIRECTION_DEG = 1.0  # a head nozzle in a side outlet's direction can stand on its run
LONG_RADIUS_ELBOW = 1.5  # elbow centreline radius / nominal size (B16.9 long radius)
MM_PER_INCH = 25.4
# A flat cover bolted to a body flange: thicknesses as shares of the flange diameter (typical).
BODY_FLANGE_RATIO = 0.13
COVER_RATIO = 0.075
# Legs: angle profiles welded on the shell, on square base plates (typical sizes, not read).
LEG_COUNT = 4
DEFAULT_LEG_ANGLE_DEG = 45.0  # plan angle of the first leg when the support does not say
LEG_OVERLAP = 300.0  # legs run this far up the shell
LEG_PROFILE = 100.0  # angle flange width
LEG_THICKNESS = 10.0  # angle flange thickness
BASE_PLATE = 200.0  # square side
BASE_PLATE_THICKNESS = 20.0
SKIRT_THICKNESS_RATIO = 1.0  # skirt plate = shell thickness
COURSE_FIT = 0.01  # courses are drawn only when they add up to their part within this share
STRAIGHT_FLANGES = 0.02  # shell courses may stop this share short of TL-TL (head straight flanges)
SKIRT_SHORT = 0.1  # skirt courses may stop this share short of the support height
SADDLE_WIDTH = 250.0  # along the vessel axis
SADDLE_SPAN_RATIO = 0.7  # across the vessel, of the shell outer diameter
SADDLE_ARC_SEGMENTS = 16
HEAD_SEGMENTS = 16  # points along a head's outline
FOUNDATION_DEPTH_MM = 200.0
FOUNDATION_MARGIN_MM = 200.0
HEAD_LOCATIONS = ("top_head", "bottom_head")
UNPLACED_FIELDS = ("location", "orientation", "projection", "offset", "elevation")
UNPLACED_NOTE = "position not read from the drawing: no geometry until an engineer places it"


@dataclass(frozen=True)
class Cylinder:
    start: Vec3
    axis: Vec3
    length: float
    radius: float
    inner_radius: float | None = None


@dataclass(frozen=True)
class HeadSolid:
    """Revolved head profile: `base` is the centre of the tangent line, `axis` points outwards.
    `radius` and `depth` are outside sizes; a `wall` makes it a dished plate (hollow) instead
    of a solid body, so volumes, weights and clashes see a head as it is built."""

    base: Vec3
    axis: Vec3
    radius: float
    depth: float
    kind: str
    wall: float = 0.0


@dataclass(frozen=True)
class Box:
    """`size` along (x_axis, the plan direction square to it, Z), centred on `centre`."""

    centre: Vec3
    size: Vec3
    x_axis: Vec3 = EAST


@dataclass(frozen=True)
class Bend:
    """Pipe elbow: starts at `start` flowing along `axis` and turns a quarter towards `turn`
    around a centreline radius of `bend_radius`."""

    start: Vec3
    axis: Vec3
    turn: Vec3
    bend_radius: float
    radius: float
    inner_radius: float | None = None


@dataclass(frozen=True)
class Prism:
    """A profile in the section across a horizontal vessel (`points` as (Y, Z)), extruded
    along +X from `start_x` for `length`: a saddle whose top follows the shell."""

    points: tuple[tuple[float, float], ...]
    start_x: float
    length: float


@dataclass(frozen=True)
class Revolved:
    """A profile (radial, along the axis) revolved round `axis` from `base`: a cone course."""

    base: Vec3
    axis: Vec3
    points: tuple[tuple[float, float], ...]


Solid = Cylinder | HeadSolid | Box | Bend | Prism | Revolved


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
    # A shell of several diameters: (start, end, inner radius at start, at end) along the axis.
    sections: tuple[tuple[float, float, float, float], ...] = ()

    @property
    def outer_radius(self) -> float:
        return self.inner_radius + self.thickness

    def inner_at(self, position: float) -> float:
        """Inside radius of the shell at `position` along the axis (ends held past the TLs)."""
        if not self.sections:
            return self.inner_radius
        for start, end, r0, r1 in self.sections:
            if position <= end or (start, end, r0, r1) == self.sections[-1]:
                share = min(1.0, max(0.0, (position - start) / (end - start)))
                return r0 + (r1 - r0) * share
        return self.sections[-1][3]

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
    frame = Frame(
        inner_radius=_num(eq.shell.inner_diameter.number, "shell.inner_diameter") / 2,
        thickness=_num(eq.shell.thickness.number, "shell.thickness"),
        tangent_length=_num(eq.shell.tangent_length.number, "shell.tangent_length"),
        support_height=_num(eq.support.height.number, "support.height"),
        horizontal=eq.horizontal,
    )
    return replace(frame, sections=_sections(frame, eq.shell.courses))


def _sections(frame: Frame, courses: list[Course]) -> tuple:
    """The courses' own diameters along the axis, when every course states one and they fill
    the tangent length; else none (one diameter)."""
    if not courses or any(
        c.length.number is None or c.inner_diameter.number is None for c in courses
    ):
        return ()
    total = sum(c.length.number for c in courses)
    if abs(total - frame.tangent_length) > STRAIGHT_FLANGES * frame.tangent_length:
        return ()
    stretch = frame.tangent_length / total
    sections, position = [], frame.start_tl
    for course in courses:
        bottom = course.inner_diameter.number / 2
        top = (course.top_inner_diameter.number or course.inner_diameter.number) / 2
        end = position + course.length.number * stretch
        sections.append((position, end, bottom, top))
        position = end
    return tuple(sections)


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


def _fitting_courses(
    courses: list[Course], total: float, short: float = COURSE_FIT
) -> list[tuple[float, float]]:
    """(length, thickness) of each course, bottom first, when every one is known and they add
    up to `total`, or stop short of it by at most `short` of it; else none, and the part is
    drawn as one ring."""
    rings = [(c.length.number, c.thickness.number) for c in courses]
    if not rings or any(length is None or thk is None for length, thk in rings):
        return []
    summed = sum(length for length, _ in rings)
    if summed > total + COURSE_FIT * total or summed < total - short * total:
        return []
    return rings


def _shell_rings(frame: Frame, eq: Equipment) -> list[tuple[float, float]]:
    """Shell courses from TL to TL. Rolled courses stop short of the tangent lines by the
    heads' straight flanges: the first and the last course take half the difference each."""
    rings = _fitting_courses(eq.shell.courses, frame.tangent_length, STRAIGHT_FLANGES)
    if not rings:
        return []
    rest = (frame.tangent_length - sum(length for length, _ in rings)) / 2
    rings[0] = (rings[0][0] + rest, rings[0][1])
    rings[-1] = (rings[-1][0] + rest, rings[-1][1])
    return rings


def _course_paths(group: str, count: int) -> list[str]:
    return [
        f"{group}.courses.{n}.{name}"
        for n in range(1, count + 1)
        for name in ("length", "thickness", "material")
    ]


def _sectioned_shell(frame: Frame, eq: Equipment, paths: list[str]) -> Part:
    """A shell of several diameters: each course its own ring, a cone between two of them."""
    solids: list[Solid] = []
    for course, (start, end, r0, r1) in zip(eq.shell.courses, frame.sections, strict=True):
        wall = course.thickness.number or frame.thickness
        if r0 == r1:
            solids.append(Cylinder(frame.point(start), frame.axis, end - start, r0 + wall, r0))
        else:
            length = end - start
            points = ((r0, 0.0), (r0 + wall, 0.0), (r1 + wall, length), (r1, length))
            solids.append(Revolved(frame.point(start), frame.axis, points))
    paths += [
        f"shell.courses.{n}.{name}"
        for n in range(1, len(frame.sections) + 1)
        for name in ("length", "inner_diameter", "top_inner_diameter", "thickness")
    ]
    return Part("Shell", "shell", solids, paths)


def _shell(frame: Frame, eq: Equipment) -> Part:
    """One ring per course, all with the shell inside diameter: a thicker course grows
    outwards. Without courses, one ring of the shell thickness."""
    paths = ["shell.inner_diameter", "shell.thickness", "shell.tangent_length", "support.height"]
    if frame.sections:
        return _sectioned_shell(frame, eq, paths)
    rings = _shell_rings(frame, eq)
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


def _bolted_cover(head: Head) -> tuple[float, float, float] | None:
    """(flange radius, body flange thickness, cover thickness) of a flat cover bolted to a
    body flange, or None for a welded head."""
    diameter = head.flange_diameter.number
    if head.kind.value != "flat" or diameter is None:
        return None
    return diameter / 2, BODY_FLANGE_RATIO * diameter, COVER_RATIO * diameter


def _head_depth(frame: Frame, head: Head) -> float:
    """How far the head stands out of its tangent line, wall included."""
    cover = _bolted_cover(head)
    if cover:
        return cover[2]
    thickness = head.thickness.number if head.thickness.known else frame.thickness
    return (head.depth.number or 0.0) + thickness


def meridian(kind: str, r: float, d: float) -> list[tuple[float, float]]:
    """Points of a head's outline from the tangent line (r, 0) to its crown (0, d)."""
    if kind == "conical":
        return [(r, 0.0), (0.0, d)]
    if kind == "dome":  # spherical cap through the rim and the crown (storage tank roofs)
        sphere = (r**2 + d**2) / (2 * d)
        start = math.asin(min(1.0, r / sphere))
        angles = [start * (1 - i / HEAD_SEGMENTS) for i in range(HEAD_SEGMENTS + 1)]
        return [(sphere * math.sin(a), d - sphere + sphere * math.cos(a)) for a in angles]
    angles = [math.pi / 2 * i / HEAD_SEGMENTS for i in range(HEAD_SEGMENTS + 1)]
    return [(r * math.cos(a), d * math.sin(a)) for a in angles]


def head_profile(solid: HeadSolid) -> list[tuple[float, float]]:
    """Closed outline (radial, axial) a head is revolved from: a dished plate `wall` thick, or
    a solid body for flat plates and heads without a wall."""
    r, d = solid.radius, solid.depth
    if solid.kind == "flat" or d <= 0:
        top = max(d, 1.0)
        return [(0.0, 0.0), (r, 0.0), (r, top), (0.0, top)]
    outer = meridian(solid.kind, r, d)
    if solid.wall <= 0 or solid.wall >= min(r, d):
        return [(0.0, 0.0), *outer]
    inner = meridian(solid.kind, r - solid.wall, d - solid.wall)
    return [*outer, *reversed(inner)]


def _head(frame: Frame, head: Head) -> Part:
    tl, axis = _head_end(frame, head.position == "top")
    pos = head.position
    paths = [f"heads.{pos}.kind", f"heads.{pos}.depth", "shell.inner_diameter"]
    cover = _bolted_cover(head)
    if cover:  # the tangent line is the flange face: body flange below it, cover above
        radius, flange, lid = cover
        ring = Cylinder(
            _add(frame.point(tl), axis, -flange), axis, flange, radius, frame.inner_at(tl)
        )
        solids: list[Solid] = [ring, Cylinder(frame.point(tl), axis, lid, radius)]
        note = "body flange and cover thicknesses typical, not read"
        return Part(f"Head {pos}", "head", solids, [*paths, f"heads.{pos}.flange_diameter"], [note])
    thickness = head.thickness.number if head.thickness.known else frame.thickness
    solid = HeadSolid(
        frame.point(tl),
        axis,
        frame.inner_at(tl) + thickness,
        _head_depth(frame, head),
        str(head.kind.value),
        thickness,
    )
    if head.thickness.known:
        paths.append(f"heads.{pos}.thickness")
    return Part(f"Head {pos}", "head", [solid], paths)


def _saddle_profile(frame: Frame) -> tuple[tuple[float, float], ...]:
    """Section of a saddle: flat on the base, its top following the shell's underside between
    the horns (a saddle cradles the shell, it never cuts into it)."""
    r = frame.outer_radius
    half = SADDLE_SPAN_RATIO * r
    ys = [half - 2 * half * i / SADDLE_ARC_SEGMENTS for i in range(SADDLE_ARC_SEGMENTS + 1)]
    top = tuple((y, frame.support_height - math.sqrt(r**2 - y**2)) for y in ys)
    return ((-half, 0.0), (half, 0.0), *top)


def _saddles(frame: Frame, eq: Equipment) -> Part:
    """Two saddles under the shell, centred on it, `support.spacing` apart."""
    paths = ["support.kind", "support.height", "support.spacing"]
    spacing = _num(eq.support.spacing.number, "support.spacing")
    if frame.support_height <= frame.outer_radius:
        note = "the axis is lower than the shell radius: no room for saddles, check both"
        return Part("Support saddles", "support", [], paths, [note])
    middle = frame.tangent_length / 2
    profile = _saddle_profile(frame)
    saddles: list[Solid] = [
        Prism(profile, middle + side * spacing / 2 - SADDLE_WIDTH / 2, SADDLE_WIDTH)
        for side in (-1, 1)
    ]
    return Part("Support saddles", "support", saddles, paths)


def _legs(frame: Frame, first: float) -> list[Solid]:
    """Each leg an angle with its heel outwards and its two flanges opening inwards, 45 deg
    either side of the radial, their toes welded on the shell; under it a square base plate
    centred on the shell wall with its sides along the flanges (the drawings' leg section)."""
    height = frame.support_height + LEG_OVERLAP
    # Heel radius that puts both toes on the shell's outer surface.
    root = math.sqrt(4 * frame.outer_radius**2 - 2 * LEG_PROFILE**2)
    heel_radius = (math.sqrt(2) * LEG_PROFILE + root) / 2
    solids: list[Solid] = []
    for i in range(LEG_COUNT):
        angle = first + 360 / LEG_COUNT * i
        heel = _scaled(plan_direction(angle), heel_radius)
        flanges = [plan_direction(angle + 135), plan_direction(angle - 135)]
        for along, inside in (flanges, flanges[::-1]):
            centre = _add(_add(heel, along, LEG_PROFILE / 2), inside, LEG_THICKNESS / 2)
            size = (LEG_PROFILE, LEG_THICKNESS, height)
            solids.append(Box((centre[0], centre[1], height / 2), size, along))
        plate = _scaled(plan_direction(angle), frame.outer_radius)
        size = (BASE_PLATE, BASE_PLATE, BASE_PLATE_THICKNESS)
        solids.append(Box((plate[0], plate[1], BASE_PLATE_THICKNESS / 2), size, flanges[0]))
    return solids


def _support(frame: Frame, eq: Equipment) -> Part:
    kind = str(eq.support.kind.value)
    paths = ["support.kind", "support.height"]
    if frame.horizontal:
        return _saddles(frame, eq)
    if kind == "foundation":
        # A flat bottom plate lies under the shell (Z = 0 is the shell's base): the slab is
        # under the plate, not through it.
        bottom = find_head(eq, "bottom")
        under = _head_depth(frame, bottom) if bottom and bottom.kind.value == "flat" else 0.0
        width = 2 * frame.outer_radius + FOUNDATION_MARGIN_MM
        centre = (0.0, 0.0, -under - FOUNDATION_DEPTH_MM / 2)
        slab = Box(centre, (width, width, FOUNDATION_DEPTH_MM))
        return Part(
            "Foundation", "support", [slab], paths, ["foundation shown as a simplified slab"]
        )
    if kind == "legs":
        note = "legs drawn as typical 100x100x10 angles on 200x200 base plates"
        first = eq.support.orientation.number
        legs = _legs(frame, DEFAULT_LEG_ANGLE_DEG if first is None else first)
        return Part("Support legs", "support", legs, [*paths, "support.orientation"], [note])
    notes = [] if kind == "skirt" else [f"support '{kind}' modelled as a skirt"]
    # A skirt meets its head below the tangent line: its courses may stop short of it.
    rings = _fitting_courses(eq.support.courses, frame.support_height, SKIRT_SHORT)
    if rings:
        paths += _course_paths("support", len(rings))
    else:
        rings = [(frame.support_height, frame.thickness * SKIRT_THICKNESS_RATIO)]
    solids, height = [], 0.0
    inner = frame.inner_at(frame.start_tl)
    for length, thickness in rings:  # the shell's inside diameter, from the base up
        solids.append(Cylinder((0, 0, height), UP, length, inner + thickness, inner))
        height += length
    return Part("Support skirt", "support", solids, paths, notes)


def nozzle_hardware(nozzle: Nozzle) -> tuple[standards.Flange, standards.Pipe, str, list[str]]:
    """Flange and neck of a nozzle from its schedule row and the standards."""
    dn = nozzle.size_dn.number or DEFAULT_DN
    notes = [] if nozzle.size_dn.number else [f"size unknown: drawn as DN{DEFAULT_DN}"]
    kind = str(nozzle.flange_type.value or DEFAULT_FLANGE_TYPE)
    if not nozzle.flange_type.known:
        notes.append(f"flange type unknown: drawn as {DEFAULT_FLANGE_TYPE}")
    flange = standards.flange(
        dn,
        str(nozzle.rating.value) if nozzle.rating.known else None,
        str(nozzle.standard.value) if nozzle.standard.known else None,
    )
    wall = nozzle.wall_thickness.number
    pipe = standards.pipe(dn, str(nozzle.schedule.value) if nozzle.schedule.known else None, wall)
    if kind in FORGED_NECKS and wall is None:
        pipe = standards.Pipe(pipe.outside_diameter, pipe.outside_diameter * FORGED_WALL_RATIO)
        notes.append("forged neck wall not given: drawn at 20% of the OD")
    return flange, pipe, kind, notes + list(flange.notes) + list(pipe.notes)


def _flange_stack(flange: standards.Flange, kind: str) -> float:
    """Length from the start of the flange (hub included) to its raised face."""
    hub = flange.hub_length if kind not in FORGED_NECKS else 0.0
    return hub + flange.thickness + flange.face_height


def min_nozzle_length(nozzle: Nozzle) -> float:
    """The shortest neck-and-flange that keeps the flange face where it is drawn."""
    flange, _, kind, _ = nozzle_hardware(nozzle)
    return _flange_stack(flange, kind) + MIN_NECK_OUTSIDE


def flanged_nozzle(
    nozzle: Nozzle, start: Vec3, axis: Vec3, length: float
) -> tuple[list[Solid], list[str]]:
    """Neck, hub, flange, raised face and blind cover from `start` to the flange face at
    `length` along `axis`, sized by the standards."""
    flange, pipe, kind, notes = nozzle_hardware(nozzle)
    bore = pipe.outside_diameter / 2 - pipe.wall
    stack = _flange_stack(flange, kind)
    neck = length - stack
    if neck < MIN_NECK_OUTSIDE:
        neck = MIN_NECK_OUTSIDE
        notes.append("flange face too close to the wall: neck drawn at the minimum")
    solids: list[Solid] = [Cylinder(start, axis, neck, pipe.outside_diameter / 2, bore)]
    at = _add(start, axis, neck)
    if kind not in FORGED_NECKS and flange.hub_length > 0:
        hub_radius = (flange.hub_diameter / 2 + pipe.outside_diameter / 2) / 2
        solids.append(Cylinder(at, axis, flange.hub_length, hub_radius, bore))
        at = _add(at, axis, flange.hub_length)
    solids.append(Cylinder(at, axis, flange.thickness, flange.outside_diameter / 2, bore))
    at = _add(at, axis, flange.thickness)
    solids.append(Cylinder(at, axis, flange.face_height, flange.face_diameter / 2, bore))
    if nozzle.cover.value == "blind_flange":
        at = _add(at, axis, flange.face_height)
        solids.append(Cylinder(at, axis, flange.thickness, flange.outside_diameter / 2))
    return solids, notes


def _shell_nozzle(frame: Frame, nozzle: Nozzle) -> tuple[list[Solid], list[str]]:
    direction = frame.radial(nozzle.orientation.number or 0.0)
    elevation = _num(nozzle.elevation.number, f"nozzles.{nozzle.mark}.elevation")
    projection = nozzle.projection.number or 0.0
    notes = []
    inner = frame.inner_at(elevation)
    if projection < inner + frame.thickness + MIN_NECK_OUTSIDE:
        projection = inner + frame.thickness + MIN_NECK_OUTSIDE
        notes.append("projection shorter than the shell radius: drawn at the minimum")
    start = _add(frame.point(elevation), direction, inner)
    solids, more = flanged_nozzle(nozzle, start, direction, projection - inner)
    return solids, notes + more


def _side_outlet(
    frame: Frame, nozzle: Nozzle, centre: Vec3, axis: Vec3, head_end: float
) -> tuple[list[Solid], list[str]] | None:
    """A head nozzle that turns out level (`outlet` side: a gooseneck over the top head, `B2`
    out through the skirt): along the axis from the head to the level run at its elevation, a
    long radius elbow (a square turn when none fits between the head and the run), then level
    to its flange at the projection. None when the readings do not place one."""
    run, projection = nozzle.elevation.number, nozzle.projection.number
    if frame.horizontal or run is None or projection is None:
        return None
    flange, pipe, _, notes = nozzle_hardware(nozzle)
    outer = pipe.outside_diameter / 2
    inner = outer - pipe.wall
    room = (run - head_end) * axis[2] - outer  # between the head and the level run
    if room <= 0:
        return None
    nps = standards.nps_of(nozzle.size_dn.number or DEFAULT_DN)
    bend = min(LONG_RADIUS_ELBOW * nps * MM_PER_INCH, room)
    if bend <= outer:
        bend = 0.0
    direction = frame.radial(nozzle.orientation.number or 0.0)
    level_length = projection - (nozzle.offset.number or 0.0)
    stack = _flange_stack(flange, DEFAULT_FLANGE_TYPE)
    if level_length - bend <= stack:  # the elbow would take the whole run: a square turn
        bend = 0.0
    reach = level_length - bend
    if reach <= stack:
        return None
    turn_at = (centre[0], centre[1], run - axis[2] * bend)
    solids: list[Solid] = [Cylinder(centre, axis, abs(turn_at[2] - centre[2]), outer, inner)]
    if bend:
        solids.append(Bend(turn_at, axis, direction, bend, outer, inner))
    level = _add((centre[0], centre[1], run), direction, bend)
    flanged, more = flanged_nozzle(nozzle, level, direction, reach)
    way = "up" if axis[2] > 0 else "down"
    turn = f"a {bend:.0f} mm radius elbow" if bend else "a square turn (no room for an elbow)"
    note = f"turns out level: {way} from the head, {turn}, then level to its flange"
    return [*solids, *flanged], [note, *notes, *more]


def _head_nozzle(frame: Frame, eq: Equipment, nozzle: Nozzle) -> tuple[list[Solid], list[str]]:
    top = nozzle.location.value == "top_head"
    head = next(h for h in eq.heads if h.position == ("top" if top else "bottom"))
    depth = _head_depth(frame, head)
    tl, axis = _head_end(frame, top)
    offset = nozzle.offset.number or 0.0
    centre = _add(frame.point(tl), frame.radial(nozzle.orientation.number or 0.0), offset)
    if nozzle.outlet.value == "side":
        side = _side_outlet(frame, nozzle, centre, axis, tl + depth * axis[2])
        if side:
            return side
    face = nozzle.elevation.number
    if face is None:
        outward = 1.0 if top else -1.0
        face = tl + (depth + HEAD_NOZZLE_STANDOUT) * outward
    run = _run_below(eq, nozzle, face)
    if run is not None:  # it stands on a side outlet's level run, not on the head
        return flanged_nozzle(nozzle, (centre[0], centre[1], run), axis, abs(face - run))
    return flanged_nozzle(nozzle, centre, axis, abs(face - tl))


def _run_below(eq: Equipment, nozzle: Nozzle, face: float) -> float | None:
    """Elevation of the gooseneck run a top head nozzle stands on (a vent on it): a side
    outlet of the top head in the same direction, the nozzle's plan position along its run
    and its face above it."""
    offset, angle = nozzle.offset.number or 0.0, nozzle.orientation.number or 0.0
    for other in eq.nozzles:
        run, reach = other.elevation.number, other.projection.number
        if other is nozzle or other.outlet.value != "side" or run is None or reach is None:
            continue
        if other.location.value != "top_head" or nozzle.location.value != "top_head":
            continue
        gap = abs(((other.orientation.number or 0.0) - angle + 180) % 360 - 180)
        if gap <= SAME_DIRECTION_DEG and 0 < offset < reach and face > run:
            return run
    return None


NOZZLE_SPEC_FIELDS = ("size_dn", "rating", "facing", "flange_type", "schedule", "wall_thickness",
                      "standard", "cover")  # fmt: skip


def nozzle_paths(nozzle: Nozzle, placement: tuple[str, ...]) -> list[str]:
    base = f"nozzles.{nozzle.mark}"
    return [f"{base}.{f}" for f in (*placement, *NOZZLE_SPEC_FIELDS)]


def _nozzle(frame: Frame, eq: Equipment, nozzle: Nozzle) -> Part:
    if nozzle.location.value in HEAD_LOCATIONS:
        solids, notes = _head_nozzle(frame, eq, nozzle)
        placement = ("location", "elevation", "orientation", "offset", "outlet")
        if nozzle.outlet.value == "side":
            placement += ("projection",)
    else:
        solids, notes = _shell_nozzle(frame, nozzle)
        placement = ("location", "elevation", "orientation", "projection")
    return Part(nozzle.mark, "nozzle", solids, nozzle_paths(nozzle, placement), notes)


def build_parts(eq: Equipment) -> list[Part]:
    if eq.mechanical:
        # Imported here: the package template builds on this module's parts and nozzles.
        from ga2model.geometry.mechanical import build_mechanical_parts

        parts = build_mechanical_parts(eq)
    else:
        frame = _frame(eq)
        parts = [_shell(frame, eq)]
        parts += [_head(frame, head) for head in eq.heads]
        parts.append(_support(frame, eq))
        parts += [
            _nozzle(frame, eq, n) if drawable(n) else _unplaced(n)
            for n in eq.nozzles
            if n.state.value != "deleted" and n.kind.value != "surface_sensor"
        ]
    _flag_clashes(eq, parts)
    return parts


def _flag_clashes(eq: Equipment, parts: list[Part]) -> None:
    """A nozzle hidden in a body, run into one or overlapping another says so, pointing at its
    position: the readings behind it are what to check (geometry never moves them)."""
    from ga2model.geometry.clash import clashes  # it builds on this module's solids

    position = "x" if eq.mechanical else "elevation"
    by_name = {p.name: p for p in parts if p.role == "nozzle"}
    for name, problems in clashes(parts).items():
        part = by_name[name]
        part.notes += problems
        part.paths.append(f"nozzles.{name}.{position}")


def _unplaced(nozzle: Nozzle) -> Part:
    """A nozzle whose position was not read: an element without geometry, its elevation path
    last so the review finding points at what is missing."""
    base = f"nozzles.{nozzle.mark}"
    paths = [f"{base}.{f}" for f in (*NOZZLE_SPEC_FIELDS, *UNPLACED_FIELDS)]
    return Part(nozzle.mark, "nozzle", [], paths, [UNPLACED_NOTE])


def placed(value: Value) -> bool:
    """A value the model may stand on: read from a document, or accepted by the engineer. A
    placeholder default (half the shell for an elevation not read) is not a position."""
    if not value.known:
        return False
    return value.review != "draft" or any(s.method != "default" for s in value.sources)


def drawable(nozzle: Nozzle) -> bool:
    """Drawn in the model: a shell nozzle needs its elevation read (or measured / inferred by
    the agents, for review), a head nozzle its head (its elevation may then default to a
    standout above the head). The others stay in the IFC as elements without geometry, listed
    for review, never drawn at an invented spot: placeholders drawn there pile on each other."""
    if placed(nozzle.elevation):
        return True
    return nozzle.location.value in HEAD_LOCATIONS and placed(nozzle.location)
