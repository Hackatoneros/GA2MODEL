"""Machine package (pump or compressor with its driver on a base) as a simplified model.

Frame (schema conventions): X along the shaft from the left end of the base, Y across it centred
on the base, Z up from the bottom of the base.

The train stands on the shaft line (`package.shaft_height`, `shaft_offset`): the driver, a
coupling and the driven machine (a pump's casing with its bearing housing; a compressor's barrel
behind a gearbox). Their lengths and diameters are typical shares of the base and of the shaft
height, not read, and the parts say so for review. When a terminal point table places the
process connections, the machine is centred under them.

A pump's motor is a drum with a fan cowl, a large motor a box frame; a compressor is a barrel
with a bearing housing at each end; couplings sit in a guard.

Connections stand where the drawing puts them: at the table's X/Y/Z from the datum when it has
one, facing out of the package from that point, their neck run from the casing when they stand
over it, else from a pipe rising off the base (the route is not read); without a table, by
service on the template (a pump's suction on the free end and discharge on top, seal and bearing
connections at the shaft, auxiliaries along the edge of the base), flagged for review.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from ga2model.geometry.model import (
    Box,
    Cylinder,
    Part,
    Solid,
    Vec3,
    flanged_nozzle,
    nozzle_hardware,
    nozzle_paths,
)
from ga2model.schema import Equipment, Nozzle

# Shares of the base length along the shaft, from the driver end (typical, not read).
TRAIN = {
    "pump": {"margin": 0.04, "driver": 0.42, "coupling": 0.1, "gear": 0.0, "machine": 0.3},
    "compressor": {"margin": 0.03, "driver": 0.3, "coupling": 0.05, "gear": 0.1, "machine": 0.25},
}
TRAIN_ORDER = ("driver", "coupling", "gear", "coupling2", "machine")
FREE_END_SHARE = 0.2  # of the base past the machine when the driver stands off it
MIN_DRIVER_SHARE = 0.5  # a machine placed so near the driver end leaves too little: lay it anew
# A pump from its free end: the casing, the bearing housing cantilevered off it, then the bare
# shaft inside the coupling guard (BOMBA-GA1: ~470 / ~330 / ~310 of a ~1110 pump).
CASING_SHARE = 0.42  # of a pump's length
SHAFT_STUB_SHARE = 0.28  # of a pump's length: shaft end bare inside the coupling guard
BEARING_RADIUS = 0.55  # of the casing radius (BOMBA-GA1: ~215 round a ~390 casing)
CASING_FOOT_WIDTH = 0.45  # of the casing radius: the pedestal each side of a centreline casing
# of the shaft height over the base: a pump's volute and its motor reach about this far round
# the shaft (BOMBA-GA1: casing ~360 and motor ~440 over a 600 rise; 0.9 swallowed the flanges)
MACHINE_RADIUS = 0.65
MAX_RADIUS_WIDTH = 0.42  # of the base width
COUPLING_RADIUS = 0.2  # of the driver radius
GEAR_WIDTH = 0.5  # of the base width
FOOT_WIDTH = 1.2  # of a radius: the feet and pedestals under a machine
FOOT_TOP = 0.5  # of a radius below the shaft: feet stop under the body, not beside it
BODY_LENGTH = 0.85  # of a pump motor: the rest is its fan cowl
COWL_RADIUS = 0.85  # of the motor radius
BOX_MOTOR_WIDTH = 2.2  # of the radius: a large motor's frame is a box, not a drum
SHAFT_RADIUS = 0.15  # of the radius: shaft ends between machines
BARREL_SHARE = 0.7  # of a compressor's length: the barrel; bearing housings at both ends
PEDESTAL_SHARE = 0.15  # of the barrel: each end pedestal when the process flanges point down
FLANGE_CLEARANCE_MM = 50.0  # a downward process flange shown this far over the base
END_BEARING_RADIUS = 0.45  # of the barrel radius
GUARD_SIDE = 2.4  # coupling guard side, in coupling radii (a pump's guard: its bearing housing)
MAX_RUN_MM = 600.0  # a level neck runs back this far (a valve and a spool) to its body, else stands
RUN_STEP_MM = 10.0
EMBED_MM = 30.0  # a neck runs this far into the casing it leaves
RISER_MIN_MM = 50.0  # a connection this far over the base stands on a pipe from it
COOLER_LENGTH = 0.8  # of the driver: the housing over a large motor when the height says so
TERMINAL_BOX = 0.35  # of the driver radius
MIN_HOUSING = 0.5  # of the driver radius: less height over it is a flange or a box, not a housing
STANDOUT_MM = 300.0  # flange face beyond the surface a connection leaves
EDGE_MM = 300.0  # a terminal point this close to the base outline faces out of the base
SMALL_DN = 50.0  # connections this size or smaller (instrument, seal, drain) are nipples
SMALL_STANDOUT_MM = 150.0  # and stand this far off the surface they leave
VENT_CLEAR = 0.3  # of the half casing: vents stop this far short of the discharge in its middle
DEFAULT_DATUM_SHARE = 0.5  # datum X when the drawing gives coordinates but not their datum
READ_SLACK = 0.05  # of the base length: a read train may reach this far past its ends
TRAIN_PATHS = {  # what each part of a read train stands on
    "Driver": ("package.dbse", "package.driver_length"),
    "Coupling": ("package.dbse",),
    "Pump": ("package.machine_axis", "package.machine_length"),
    "Compressor": ("package.machine_axis", "package.machine_length"),
}
READ_NOTE = "lengths along the shaft read from the drawing; diameters typical, not read"

TEMPLATE_NOTE = "proportions typical of the machine, not read from the drawing"
UNPLACED = "position not read from the drawing: placed by service on the template"
PLACED = "faces out of the package from where the terminal point table puts it"
RISER = "pipe from the base up to the terminal point: route not read"
INTO_CASING = "level pipe from the casing it drains, up into its bottom: route not read"
CLEARED = "face read inside the body: shown standing off its surface, the read value kept"
PANEL_NOTE = "seal plan panel round the connections placed on it: size typical, not read"
DATUM_GUESS = "connection X datum not read: measured from the middle of the base, a guess"
IN_PLAN = "faces down into the foundation where the drawing places it in plan: height not given"
OVERHANG = "driver past the end of the base where the read machine leaves it: block level with it"
FOUNDATION = "driver off the base frame: block from the foundation length, level with the base"

POSITION_FIELDS = ("x", "y", "z")

PROCESS = re.compile(r"SUCTION|DISCHARGE|PROCESS|STAGE")
NOT_PROCESS = re.compile(r"SEAL|VENT|DRAIN|LUBE|OIL|AIR|PLAN|FILTER|SCRUBBER|SEPARATION")
INLET = re.compile(r"SUCTION|INLET")
PANEL_PLAN = re.compile(r"PLAN\W*(5[23]|7[2-6])\b")  # seal plans with a panel or pot on the base
PANEL_MARGIN_MM = 150.0
PANEL_REACH_MM = 600.0  # connections of one plan this close together share a panel
GROUPS = (
    ("base", re.compile(r"BASE ?PLATE|BASE FRAME|SKID")),
    ("seal", re.compile(r"SEAL|PLAN|QUENCH|ORIFICE|FLUSH")),
    ("bearing", re.compile(r"BEARING|OIL|LUBE|LUBRICATION|VIBRATION|INSTRUMENT|GAUGE")),
    ("drain", re.compile(r"DRAIN")),
    ("vent", re.compile(r"VENT")),
)

UP: Vec3 = (0.0, 0.0, 1.0)
DOWN: Vec3 = (0.0, 0.0, -1.0)


def _plus(a: Vec3, b: Vec3, k: float = 1.0) -> Vec3:
    return (a[0] + k * b[0], a[1] + k * b[1], a[2] + k * b[2])


@dataclass
class Layout:
    """The package's main sizes, with what each one stands on (read, derived or typical)."""

    length: float
    width: float
    height: float
    base: float
    shaft_z: float
    shaft_y: float
    driver_at_start: bool
    height_read: bool  # the overall height is the drawing's, not a typical one
    shares: dict[str, float]
    machine_centre: float | None  # X, when the process connections place the machine
    radius_cap: float | None  # the casing stays inside the process flanges the table places
    driver_off: float  # foundation beyond the base at the driver end: the driver stands on it
    machine_length: float  # the driven machine along the shaft
    datum_read: bool  # the drawing's datum is read: what it places is not a guess

    @property
    def sign(self) -> float:
        """+1 when the train runs along +X from the driver, -1 when it runs back."""
        return 1.0 if self.driver_at_start else -1.0

    def x(self, from_driver_end: float) -> float:
        return from_driver_end if self.driver_at_start else self.length - from_driver_end

    def along(self) -> Vec3:
        return (self.sign, 0.0, 0.0)

    @property
    def radius(self) -> float:
        rise = self.shaft_z - self.base
        radius = min(MACHINE_RADIUS * rise, MAX_RADIUS_WIDTH * self.width)
        if self.radius_cap is not None:
            radius = min(radius, self.radius_cap)
        return max(1.0, radius)

    def shaft(self, x: float) -> Vec3:
        return (x, self.shaft_y, self.shaft_z)


def _number(eq: Equipment, field: str) -> float:
    value = getattr(eq.package, field).number
    if value is None:
        raise ValueError(f"package needs package.{field}; it has no default")
    return float(value)


def _process(nozzle: Nozzle) -> bool:
    service = str(nozzle.service.value or "").upper()
    return bool(PROCESS.search(service)) and not NOT_PROCESS.search(service)


def _placed(nozzle: Nozzle) -> bool:
    return all(getattr(nozzle, axis).number is not None for axis in ("x", "y", "z"))


def _in_plan(eq: Equipment, nozzle: Nozzle) -> bool:
    """A process flange facing down into the foundation: the drawing places it in plan (its X,
    maybe its Y) but gives it no height."""
    down = eq.package.process_outlet.value == "down"
    return down and _process(nozzle) and nozzle.x.number is not None and nozzle.z.number is None


def _located(eq: Equipment, connections: list[Nozzle]) -> list[Nozzle]:
    """The process connections the drawing places along the shaft: they place the machine."""
    return [n for n in connections if _process(n) and (_placed(n) or _in_plan(eq, n))]


def _layout(eq: Equipment, connections: list[Nozzle]) -> Layout:
    length, width = _number(eq, "length"), _number(eq, "width")
    base, height = _number(eq, "base_height"), _number(eq, "height")
    shaft_z = _number(eq, "shaft_height")
    shaft_y = eq.package.shaft_offset.number or 0.0
    kind = str(eq.equipment_type.value)
    datum = _datum_x(eq)
    process = _located(eq, connections)
    xs = [float(n.x.number or 0.0) for n in process]
    centre = datum + sum(xs) / len(xs) if xs else None
    placed = [n for n in process if _placed(n)]
    # A flange on the shaft line (an end suction) bounds nothing round the shaft: leave it out.
    reaches = [math.hypot(n.y.number, n.z.number) for n in placed]
    reach = min((r for r in reaches if r > STANDOUT_MM), default=0.0)
    cap = reach - STANDOUT_MM if reach > STANDOUT_MM else None
    driver_end = eq.package.driver_end.value
    if driver_end in ("start", "end"):
        at_start = driver_end == "start"
    else:  # the driver stands on the longer side of a placed machine, else at the left end
        at_start = centre is None or centre >= length / 2
    sources = eq.package.height.sources
    height_read = bool(sources) and sources[0].method != "default"
    shares = TRAIN.get(kind, TRAIN["pump"])
    machine = shares["machine"] * length
    if centre is not None and kind == "pump":
        centre = _pump_centre(datum, process, machine, at_start)
    elif len(xs) > 1:  # the barrel covers every process flange the drawing places on it
        centre = datum + (min(xs) + max(xs)) / 2
        machine = max(machine, (max(xs) - min(xs) + 2 * STANDOUT_MM) / BARREL_SHARE)
    foundation = eq.package.foundation_length.number or 0.0
    extra = foundation - length
    off = extra if centre is None and extra >= shares["driver"] * length else 0.0
    datum_read = eq.package.datum_x.number is not None
    return Layout(
        length, width, height, base, shaft_z, shaft_y, at_start, height_read, shares, centre, cap,
        off, machine, datum_read,
    )  # fmt: skip


def _pump_centre(datum: float, process: list[Nozzle], length: float, at_start: bool) -> float:
    """X of the middle of a pump that puts its casing under the discharge: an end suction
    stands off the casing, so the middle of all the process flanges would not."""
    outlets = [n for n in process if not INLET.search(str(n.service.value).upper())] or process
    casing = datum + sum(n.x.number for n in outlets) / len(outlets)
    shift = length * (1 - CASING_SHARE) / 2  # the casing is at the free end of the pump
    return casing - shift if at_start else casing + shift


def _datum_x(eq: Equipment) -> float:
    datum = eq.package.datum_x.number
    return datum if datum is not None else DEFAULT_DATUM_SHARE * _number(eq, "length")


def _train_spans(lay: Layout) -> dict[str, tuple[float, float]]:
    """(start, end) of each machine of the train, measured from the driver end of the base:
    laid from the driver end, or back from a machine the process connections place."""
    total, shares = lay.length, lay.shares
    sizes = {name: shares[name.rstrip("2")] * total for name in TRAIN_ORDER}
    sizes["machine"] = lay.machine_length
    if not shares["gear"]:
        sizes["gear"] = sizes["coupling2"] = 0.0
    margin = shares["margin"] * total
    spans: dict[str, tuple[float, float]] = {}
    if lay.machine_centre is not None:
        centre = lay.machine_centre if lay.driver_at_start else total - lay.machine_centre
        end = centre - sizes["machine"] / 2
        spans["machine"] = (end, end + sizes["machine"])
        for name in reversed(TRAIN_ORDER[1:-1]):
            spans[name] = (end - sizes[name], end)
            end -= sizes[name]
        driver = (max(margin, end - sizes["driver"]), end)
        if driver[1] - driver[0] >= MIN_DRIVER_SHARE * sizes["driver"]:
            spans["driver"] = driver
            return spans
        if lay.datum_read:  # the drawing places the machine: the driver stands off the base
            spans["driver"] = (end - sizes["driver"], end)
            return spans
    at = margin
    if lay.driver_off:  # driver and coupling on their own foundation, before the base
        spans["driver"] = (margin - lay.driver_off, -sizes["coupling"])
        spans["coupling"] = (-sizes["coupling"], margin)
        # The machines left on the base share its length out to the free end.
        on_base = sum(sizes[n] for n in TRAIN_ORDER[2:])
        room = total * (1 - 2 * shares["margin"] - FREE_END_SHARE)
        for name in TRAIN_ORDER[2:]:
            sizes[name] *= room / on_base
    for name in TRAIN_ORDER:
        if name in spans:
            continue
        spans[name] = (at, at + sizes[name])
        at += sizes[name]
    return spans


def _read_spans(eq: Equipment, lay: Layout) -> dict[str, tuple[float, float]] | None:
    """The train laid out from the dimensions a pump GA gives along the shaft, when all four are
    read: the casing centred on the machine's centreline, its bearing housing back to its shaft
    end, the coupling over the distance between shaft ends, then the driver. A machine with a
    gearbox, or a reading that would put the train off the base, keeps the typical shares."""
    package = eq.package
    read = [package.machine_axis, package.machine_length, package.dbse, package.driver_length]
    if lay.shares["gear"] or any(v.number is None for v in read):
        return None
    axis, reach, gap, driver = (float(v.number) for v in read)
    shaft_end = lay.length - axis - reach  # from the driver end, as the spans are measured
    length = reach / (1 - CASING_SHARE / 2)  # the casing is centred on the machine's axis
    spans = {
        "driver": (shaft_end - gap - driver, shaft_end - gap),
        "coupling": (shaft_end - gap, shaft_end),
        "gear": (shaft_end, shaft_end),
        "coupling2": (shaft_end, shaft_end),
        "machine": (shaft_end, shaft_end + length),
    }
    low, high = -lay.driver_off - READ_SLACK * lay.length, (1 + READ_SLACK) * lay.length
    if min(a for a, _ in spans.values()) < low or max(b for _, b in spans.values()) > high:
        return None
    return spans


def _driver_foundation(lay: Layout, off: float) -> Part:
    """The block a driver off the base frame stands on, level with the top of the base: as long
    as the foundation the drawing gives, else as far as the driver reaches past the base."""
    box = Box((lay.x(-off / 2), 0.0, lay.base / 2), (off, lay.width, lay.base))
    read = "package.foundation_length" if lay.driver_off else "package.datum_x"
    note = FOUNDATION if lay.driver_off else OVERHANG
    return Part("Driver foundation", "support", [box], [read, "package.base_height"], [note])


def _feet(lay: Layout, x_mid: float, length: float, radius: float) -> Box:
    """Feet or pedestal from the top of the base up under the body of a machine."""
    rise = max(1.0, lay.shaft_z - FOOT_TOP * radius - lay.base)
    width = min(FOOT_WIDTH * radius, lay.width)
    return Box((x_mid, lay.shaft_y, lay.base + rise / 2), (length, width, rise))


def _casing_feet(lay: Layout, x_mid: float, length: float, radius: float) -> list[Box]:
    """A centreline-mounted pump casing stands on a pedestal each side, from the base up to its
    shaft line, open underneath (BOMBA-GA1: the two blocks either side of the casing in plan)."""
    rise = max(1.0, lay.shaft_z - lay.base)
    width = CASING_FOOT_WIDTH * radius
    across = radius + width / 2 - EMBED_MM  # touching the casing's side at the shaft line
    return [
        Box((x_mid, lay.shaft_y + side * across, lay.base + rise / 2), (length, width, rise))
        for side in (-1.0, 1.0)
    ]


def _driver(lay: Layout, span: tuple[float, float], drum: bool) -> Part:
    """A pump motor is a drum with a fan cowl; a large motor a box frame with its cooler on
    top when the read height leaves room for one."""
    length = span[1] - span[0]
    radius = lay.radius
    x_mid = lay.x((span[0] + span[1]) / 2)
    top = lay.shaft_z + radius
    if drum:
        body = BODY_LENGTH * length
        solids: list[Solid] = [
            Cylinder(lay.shaft(lay.x(span[1] - body)), lay.along(), body, radius),
            Cylinder(lay.shaft(lay.x(span[0])), lay.along(), length - body, COWL_RADIUS * radius),
        ]
        box = TERMINAL_BOX * radius  # cable entry on the side the front view shows (-Y)
        solids.append(Box((x_mid, lay.shaft_y - radius, lay.shaft_z), (2 * box, 2 * box, 2 * box)))
    else:
        width = min(BOX_MOTOR_WIDTH * radius, lay.width)
        frame = top - lay.base
        solids = [Box((x_mid, lay.shaft_y, lay.base + frame / 2), (length, width, frame))]
        housing = lay.height - top
        if lay.height_read and housing >= MIN_HOUSING * radius:
            size = (COOLER_LENGTH * length, width, housing)
            solids.append(Box((x_mid, lay.shaft_y, top + housing / 2), size))
    solids.append(_feet(lay, x_mid, length * 0.8, radius))
    paths = ["package.height", "package.shaft_height", "package.shaft_offset", "package.driver_end"]
    if lay.driver_off:
        paths.append("package.foundation_length")
    return Part("Driver", "driver", solids, paths, [TEMPLATE_NOTE])


def _coupling(
    lay: Layout, span: tuple[float, float], name: str, reach: float = 0.0, side: float = 0.0
) -> Part:
    """The shaft ends and the guard over the coupling between them. A pump's guard runs on
    over its bare shaft (`reach`) up to the bearing housing, as big round as the housing."""
    length = span[1] - span[0]
    shaft = Cylinder(lay.shaft(lay.x(span[0])), lay.along(), length, SHAFT_RADIUS * lay.radius)
    if reach:
        mid, guard_length = (span[0] + span[1] + reach) / 2, length + reach
    else:
        mid, guard_length = (span[0] + span[1]) / 2, 0.6 * length
    side = side or GUARD_SIDE * COUPLING_RADIUS * lay.radius
    guard = Box(lay.shaft(lay.x(mid)), (guard_length, side, side))
    return Part(name, "coupling", [shaft, guard], ["package.shaft_height"], [TEMPLATE_NOTE])


def _gearbox(lay: Layout, span: tuple[float, float]) -> Part:
    rise = lay.shaft_z - lay.base
    height = rise + 0.6 * lay.radius
    size = (span[1] - span[0], GEAR_WIDTH * lay.width, height)
    box = Box((lay.x((span[0] + span[1]) / 2), lay.shaft_y, lay.base + height / 2), size)
    return Part("Gearbox", "gearbox", [box], ["package.shaft_height"], [TEMPLATE_NOTE])


def _machine(eq: Equipment, lay: Layout, span: tuple[float, float]) -> tuple[Part, dict]:
    """The driven machine and the points its connections stand on."""
    length, radius = span[1] - span[0], lay.radius
    paths = ["package.shaft_height", "package.shaft_offset"]
    if lay.machine_centre is not None:
        paths.append("package.datum_x")
    notes = [TEMPLATE_NOTE]
    if eq.equipment_type.value == "pump":
        # From the coupling end: the bare shaft, the bearing housing, the casing at the free end.
        casing, stub = CASING_SHARE * length, SHAFT_STUB_SHARE * length
        bearing = length - casing - stub
        bearing_r = BEARING_RADIUS * radius
        solids: list[Solid] = [
            Cylinder(lay.shaft(lay.x(span[0])), lay.along(), stub, SHAFT_RADIUS * radius),
            Cylinder(lay.shaft(lay.x(span[0] + stub)), lay.along(), bearing, bearing_r),
            Cylinder(lay.shaft(lay.x(span[0] + stub + bearing)), lay.along(), casing, radius),
            *_casing_feet(lay, lay.x(span[1] - casing / 2), casing, radius),
        ]
        anchors = {
            "casing": lay.x(span[1] - casing / 2),
            "free_end": lay.x(span[1]),
            "seal": lay.x(span[0] + stub + bearing),
            "bearing": lay.x(span[0] + stub + bearing / 2),
            "casing_length": casing,
            "bearing_length": bearing,
            "bearing_radius": bearing_r,
            "guard_reach": stub,  # the coupling guard covers the bare shaft up to the housing
        }
    else:
        barrel = BARREL_SHARE * length
        end = (length - barrel) / 2
        bearing = END_BEARING_RADIUS * radius
        solids = [
            Cylinder(lay.shaft(lay.x(span[0])), lay.along(), end, bearing),
            Cylinder(lay.shaft(lay.x(span[0] + end)), lay.along(), barrel, radius),
            Cylinder(lay.shaft(lay.x(span[1] - end)), lay.along(), end, bearing),
        ]
        if eq.package.process_outlet.value == "down":  # the flanges leave between two pedestals
            pedestal = PEDESTAL_SHARE * barrel
            for at in (span[0] + end + pedestal / 2, span[1] - end - pedestal / 2):
                solids.append(_feet(lay, lay.x(at), pedestal, radius))
        else:
            solids.append(_feet(lay, lay.x((span[0] + span[1]) / 2), barrel, radius))
        anchors = {
            "casing": lay.x((span[0] + span[1]) / 2),
            "free_end": lay.x(span[1]),
            "seal": lay.x(span[0]),
            "bearing": lay.x(span[0]),
            "casing_length": barrel,
            "bearing_length": end,
            "bearing_radius": bearing,
        }
    name = "Pump" if eq.equipment_type.value == "pump" else "Compressor"
    return Part(name, "machine", solids, paths, notes), anchors


def _connection(
    nozzle: Nozzle,
    face: Vec3,
    axis: Vec3,
    placement: tuple[str, ...],
    note: str,
    length: float = STANDOUT_MM,
) -> Part:
    start = _plus(face, axis, -length)
    solids, notes = flanged_nozzle(nozzle, start, axis, length)
    return Part(nozzle.mark, "nozzle", solids, nozzle_paths(nozzle, placement), [note, *notes])


def _outward(lay: Layout, point: Vec3, on_casing: bool) -> Vec3:
    """A terminal point at the edge of the base faces out of it; one over the casing faces
    away from the shaft, up or down; the rest stand up from the base."""
    x, y, z = point
    edges = [
        (y - (-lay.width / 2), (0.0, -1.0, 0.0)),
        (lay.width / 2 - y, (0.0, 1.0, 0.0)),
        (x, (-1.0, 0.0, 0.0)),
        (lay.length - x, (1.0, 0.0, 0.0)),
    ]
    gap, direction = min(edges, key=lambda e: e[0])
    if gap <= EDGE_MM:
        return direction
    if on_casing and z < lay.shaft_z:
        return DOWN
    return UP


def _inside(point: Vec3, solid: Solid) -> bool:
    if isinstance(solid, Cylinder):
        d = (point[0] - solid.start[0], point[1] - solid.start[1], point[2] - solid.start[2])
        t = sum(d[i] * solid.axis[i] for i in range(3))
        radial = sum(c * c for c in d) - t * t
        return 0.0 <= t <= solid.length and radial <= solid.radius**2
    if isinstance(solid, Box):
        ux, uy, _ = solid.x_axis
        dx, dy, dz = (point[i] - solid.centre[i] for i in range(3))
        along, across = dx * ux + dy * uy, dy * ux - dx * uy
        sx, sy, sz = solid.size
        return abs(along) <= sx / 2 and abs(across) <= sy / 2 and abs(dz) <= sz / 2
    return False


def _under(point: Vec3, solid: Solid) -> float | None:
    """The rise from a point up into a level cylinder (a casing) right over it, if there is one."""
    if not isinstance(solid, Cylinder) or solid.axis[2]:
        return None
    ends = (solid.start[0], solid.start[0] + solid.axis[0] * solid.length)
    across = point[1] - solid.start[1]
    if not min(ends) <= point[0] <= max(ends) or abs(across) >= solid.radius:
        return None
    bottom = solid.start[2] - math.sqrt(solid.radius**2 - across**2)
    return bottom - point[2] if bottom > point[2] else None


def _run_back(
    point: Vec3, axis: Vec3, bodies: list[Solid], over: list[Solid]
) -> tuple[float, float] | None:
    """How far a level neck runs back from its face before it meets a body (casing, pedestal,
    base), and how far it then rises into a casing it passed under: a casing drain drawn from
    the bottom of the casing to its valve at the base end, not a pipe off the base."""
    for step in range(1, int(MAX_RUN_MM / RUN_STEP_MM) + 1):
        back = step * RUN_STEP_MM
        at = _plus(point, axis, -back)
        if any(_inside(at, s) for s in bodies):
            return back, 0.0
        rise = next((r for s in over if (r := _under(at, s)) is not None), None)
        if rise is not None:
            return back, rise
    return None


def _beyond_base(lay: Layout, point: Vec3, axis: Vec3) -> float:
    """How far a flange facing out of the base stands beyond its outline: its neck reaches back
    to it (a drain past a valve), so it never hangs off the edge."""
    x, y, _ = point
    beyond = {
        (-1.0, 0.0, 0.0): -x,
        (1.0, 0.0, 0.0): x - lay.length,
        (0.0, -1.0, 0.0): -lay.width / 2 - y,
        (0.0, 1.0, 0.0): y - lay.width / 2,
    }
    return max(beyond.get(axis, 0.0), 0.0)


def _body_radius(body: list[Solid], x: float) -> float:
    """The radius of the machine round the shaft at X: its casing, or the thinner bearing
    housing beside it; 0 off the machine."""
    radii = [
        s.radius
        for s in body
        if isinstance(s, Cylinder)
        and min(s.start[0], s.start[0] + s.axis[0] * s.length)
        <= x
        <= max(s.start[0], s.start[0] + s.axis[0] * s.length)
    ]
    return max(radii, default=0.0)


def _placed_part(
    eq: Equipment, lay: Layout, nozzle: Nozzle, body: list[Solid], bodies: list[Solid]
) -> Part:
    """A connection at its table position: its neck runs from the machine body when it stands
    over it, else from a pipe rising off the base."""
    datum = _datum_x(eq)
    point = (
        datum + float(nozzle.x.number or 0.0),
        lay.shaft_y + float(nozzle.y.number or 0.0),
        lay.shaft_z + float(nozzle.z.number or 0.0),
    )
    across = point[1] - lay.shaft_y
    radius = _body_radius(body, point[0])
    _, pipe, _, _ = nozzle_hardware(nozzle)
    # A neck beside the body down to the shaft line still meets it: a tangential discharge.
    on_casing = radius > 0 and abs(across) < radius + pipe.outside_diameter / 2 + EMBED_MM
    axis = _outward(lay, point, on_casing)
    placement = ("x", "y", "z")
    if on_casing and axis[2]:
        surface = math.sqrt(max(radius**2 - across**2, 0.0))
        rise = abs(point[2] - lay.shaft_z)
        if rise < surface:  # read inside the body (a gland port on a wider casing): shown on it
            point = (point[0], point[1], lay.shaft_z + axis[2] * (surface + _standout(nozzle)))
            part = _connection(nozzle, point, axis, placement, PLACED, _standout(nozzle) + EMBED_MM)
            part.notes.append(CLEARED)
            return part
        length = max(rise - surface + EMBED_MM, EMBED_MM)
        return _connection(nozzle, point, axis, placement, PLACED, length)
    run = None if axis[2] else _run_back(point, axis, bodies, body)
    if run is not None:
        back, rise = run
        if not rise:
            return _connection(nozzle, point, axis, placement, PLACED, back + EMBED_MM)
        part = _connection(nozzle, point, axis, placement, PLACED, back)
        _, pipe, _, _ = nozzle_hardware(nozzle)
        corner = _plus(point, axis, -back)  # the level run turns up into the casing over it
        part.solids.insert(0, Cylinder(corner, UP, rise + EMBED_MM, pipe.outside_diameter / 2))
        part.notes.append(INTO_CASING)
        return part
    length = max(STANDOUT_MM, _beyond_base(lay, point, axis) + EMBED_MM)
    part = _connection(nozzle, point, axis, placement, PLACED, length)
    start = _plus(point, axis, -length)
    rise = start[2] - lay.base
    from_casing = math.hypot(start[1] - lay.shaft_y, start[2] - lay.shaft_z) < _body_radius(
        body, start[0]
    )  # an end suction's neck leaves the casing: no pipe from the base
    if rise >= RISER_MIN_MM and not from_casing:
        foot = (start[0], start[1], lay.base)
        riser = Cylinder(foot, UP, rise, pipe.outside_diameter / 2)
        part.solids.insert(0, riser)  # the flange stays last: the port sits on its face
        part.notes.append(RISER)
    return part


def _plan_part(eq: Equipment, lay: Layout, nozzle: Nozzle) -> Part:
    """A process flange facing down where the drawing places it in plan, shown just over the
    base: its neck runs down from the casing above it."""
    across = float(nozzle.y.number or 0.0)
    face = (_datum_x(eq) + float(nozzle.x.number or 0.0), lay.shaft_y + across,
            lay.base + FLANGE_CLEARANCE_MM)  # fmt: skip
    surface = math.sqrt(max(lay.radius**2 - across**2, 0.0))
    length = max(lay.shaft_z - surface - face[2] + EMBED_MM, EMBED_MM)
    read = ("x", "y") if nozzle.y.number is not None else ("x",)
    part = _connection(nozzle, face, DOWN, read, IN_PLAN, length)
    # the unread coordinates last: the review finding points at them
    part.paths.extend(f"nozzles.{nozzle.mark}.{f}" for f in POSITION_FIELDS if f not in read)
    return part


def _near(at: Vec3, cluster: list[Vec3]) -> bool:
    return any(math.hypot(at[0] - q[0], at[1] - q[1]) <= PANEL_REACH_MM for q in cluster)


def _seal_panels(eq: Equipment, lay: Layout, connections: list[Nozzle]) -> list[Part]:
    """API 682 plans with a panel or pot (52, 53, 72, 74, 75, 76) stand on the base: a panel
    round the connections the drawing places for each, so they stand on something."""
    datum = _datum_x(eq)
    groups: dict[str, list[list[Vec3]]] = {}
    for n in connections:
        plan = PANEL_PLAN.search(str(n.service.value or "").upper())
        if not plan or not _placed(n):
            continue
        at = (datum + float(n.x.number or 0.0), lay.shaft_y + float(n.y.number or 0.0),
              lay.shaft_z + float(n.z.number or 0.0))  # fmt: skip
        if at[0] < EDGE_MM or at[0] > lay.length - EDGE_MM:
            continue  # a terminal point at the end of the skid (the plan's inlet), not on the panel
        clusters = groups.setdefault(plan.group(1), [])
        near = next((c for c in clusters if _near(at, c)), None)
        if near is None:
            clusters.append([at])
        else:
            near.append(at)
    panels = []
    for plan, points in ((p, c) for p, cs in sorted(groups.items()) for c in cs):
        x0 = min(p[0] for p in points) - PANEL_MARGIN_MM
        x1 = max(p[0] for p in points) + PANEL_MARGIN_MM
        half = lay.width / 2 - EMBED_MM  # inside the base outline: its flanges face out of it
        y0 = max(min(p[1] for p in points) - PANEL_MARGIN_MM, -half)
        y1 = min(max(p[1] for p in points) + PANEL_MARGIN_MM, half)
        top = max(p[2] for p in points) + PANEL_MARGIN_MM
        box = Box(((x0 + x1) / 2, (y0 + y1) / 2, (lay.base + top) / 2),
                  (x1 - x0, y1 - y0, top - lay.base))  # fmt: skip
        panels.append(Part(f"Plan {plan} panel", "support", [box], ["package.width"], [PANEL_NOTE]))
    return panels


def _group(nozzle: Nozzle) -> str:
    if _process(nozzle):
        return "inlet" if INLET.search(str(nozzle.service.value).upper()) else "outlet"
    service = str(nozzle.service.value or "").upper()
    return next((name for name, pattern in GROUPS if pattern.search(service)), "auxiliary")


def _spread(start: float, end: float, count: int) -> list[float]:
    return [start + (end - start) * (i + 1) / (count + 1) for i in range(count)]


def _standout(nozzle: Nozzle) -> float:
    """How far a templated connection's flange stands off the surface it leaves: a small
    instrument or seal connection is a short nipple, not a long pipe."""
    small = (nozzle.size_dn.number or 0.0) <= SMALL_DN
    return SMALL_STANDOUT_MM if small else STANDOUT_MM


def _on_side(
    nozzle: Nozzle, x: float, lay: Layout, radius: float, dz: float, side: float
) -> tuple[Vec3, Vec3, float]:
    """A connection leaving the side of a body round the shaft (radius), `dz` over or under
    the shaft line: its neck starts inside the surface at that height, so it never floats."""
    surface = math.sqrt(max(radius**2 - dz**2, 0.0))
    standout = _standout(nozzle)
    face = (x, lay.shaft_y + side * (surface + standout), lay.shaft_z + dz)
    return face, (0.0, side, 0.0), standout + EMBED_MM


def _on_top(nozzle: Nozzle, x: float, lay: Layout, radius: float) -> tuple[Vec3, Vec3, float]:
    standout = _standout(nozzle)
    return (x, lay.shaft_y, lay.shaft_z + radius + standout), UP, standout + EMBED_MM


def _template_points(
    eq: Equipment, lay: Layout, anchors: dict, nozzles: list[Nozzle]
) -> dict[str, tuple[Vec3, Vec3, float]]:
    """Flange face, direction and length of each connection whose position was not read, by
    service, each on the surface of the part it belongs to (casing, bearing housing, base)."""
    r, y0, z0 = lay.radius, lay.shaft_y, lay.shaft_z
    pump = eq.equipment_type.value == "pump"
    down = eq.package.process_outlet.value == "down"
    groups: dict[str, list[Nozzle]] = {}
    for nozzle in nozzles:
        group = _group(nozzle)
        if not pump and group not in ("inlet", "outlet"):
            group = "auxiliary"  # a compressor's auxiliaries end at the edge of its skid
        groups.setdefault(group, []).append(nozzle)
    out: dict[str, tuple[Vec3, Vec3, float]] = {}
    half_casing = anchors["casing_length"] / 2
    centre = anchors["casing"]
    bearing_r = anchors["bearing_radius"]
    if pump:
        inlets = groups.get("inlet", [])
        for n, dz in zip(inlets, _spread(-r / 2, r / 2, len(inlets)), strict=True):
            standout = _standout(n)  # out of the free end of the casing, along the shaft
            face = (anchors["free_end"] + lay.sign * standout, y0, z0 + dz)
            out[n.mark] = (face, lay.along(), standout + EMBED_MM)
        outlets = groups.get("outlet", [])
        xs = _spread(centre - half_casing, centre + half_casing, len(outlets))
        for n, x in zip(outlets, xs, strict=True):  # on top of the casing
            out[n.mark] = _on_top(n, x, lay, r)
    else:
        process = groups.get("inlet", []) + groups.get("outlet", [])
        process.sort(key=lambda n: n.mark)
        xs = _spread(centre - half_casing, centre + half_casing, len(process))
        for n, x in zip(process, xs, strict=True):
            if down:  # on their way into the foundation, as the drawing notes: shown at the base
                face_z = lay.base + FLANGE_CLEARANCE_MM
                out[n.mark] = ((x, y0, face_z), DOWN, max(z0 - r - face_z, EMBED_MM))
            else:
                out[n.mark] = _on_top(n, x, lay, r)
    seal_at, bearing_length = anchors["seal"], anchors["bearing_length"]
    seals = groups.get("seal", [])
    # Along the bearing housing from the seal chamber, never inside the wider casing.
    toward = 1.0 if anchors["bearing"] >= seal_at else -1.0
    xs = _spread(seal_at, seal_at + toward * bearing_length, len(seals))
    for i, (n, x) in enumerate(zip(seals, xs, strict=True)):
        stagger = (-1) ** i * bearing_r / 2  # neighbours alternate up and down the side
        out[n.mark] = _on_side(n, x, lay, bearing_r, stagger, 1.0)
    bearings = groups.get("bearing", [])
    at = anchors["bearing"]
    xs = _spread(at - bearing_length / 2, at + bearing_length / 2, len(bearings))
    for n, x in zip(bearings, xs, strict=True):
        out[n.mark] = _on_top(n, x, lay, bearing_r)
    vents = groups.get("vent", [])  # on top of the casing, clear of the discharge in its middle
    xs = _spread(centre - half_casing, centre - VENT_CLEAR * half_casing, len(vents))
    for n, x in zip(vents, xs, strict=True):
        out[n.mark] = _on_top(n, x, lay, r)
    drains = groups.get("drain", [])  # low on the side of the casing
    xs = _spread(centre - half_casing, centre + half_casing, len(drains))
    for n, x in zip(drains, xs, strict=True):
        out[n.mark] = _on_side(n, x, lay, r, -r / 2, -1.0)
    edge = groups.get("base", []) + groups.get("auxiliary", [])
    for i, (n, x) in enumerate(zip(edge, _spread(0.0, lay.length, len(edge)), strict=True)):
        outwards = 1.0 if i % 2 else -1.0  # out of the side of the base frame, halfway up it
        standout = _standout(n)
        face = (x, outwards * (lay.width / 2 + standout), lay.base / 2)
        out[n.mark] = (face, (0.0, outwards, 0.0), standout + EMBED_MM)
    return out


def build_mechanical_parts(eq: Equipment) -> list[Part]:
    connections = [n for n in eq.nozzles if n.state.value != "deleted"]
    lay = _layout(eq, connections)
    base = Box((lay.length / 2, 0.0, lay.base / 2), (lay.length, lay.width, lay.base))
    base_paths = ["package.length", "package.width", "package.base_height"]
    parts = [Part("Base frame", "support", [base], base_paths)]
    positioned = {n.mark for n in connections if _placed(n) or _in_plan(eq, n)}
    if eq.package.datum_x.number is None and positioned:
        parts[0].paths.append("package.datum_x")  # the review finding points at what to read
        parts[0].notes.append(DATUM_GUESS)
    read = _read_spans(eq, lay)  # lengths the drawing gives beat a train placed from typical shares
    spans = read or _train_spans(lay)
    off = max(lay.driver_off, -spans["driver"][0])
    if off > 0:
        parts.append(_driver_foundation(lay, off))
    machine, anchors = _machine(eq, lay, spans["machine"])
    reach = anchors.get("guard_reach", 0.0)  # a pump's guard covers its bare shaft too
    side = 2 * anchors["bearing_radius"] if reach else 0.0
    geared = spans["gear"][1] > spans["gear"][0]
    train = [
        _driver(lay, spans["driver"], eq.equipment_type.value == "pump"),
        _coupling(lay, spans["coupling"], "Coupling", 0.0 if geared else reach, side),
    ]
    if geared:
        train.append(_gearbox(lay, spans["gear"]))
        train.append(_coupling(lay, spans["coupling2"], "Coupling 2", reach, side))
    train.append(machine)
    if read:
        for part in train:
            part.paths.extend(TRAIN_PATHS.get(part.name, ()))
            part.notes = [READ_NOTE if n == TEMPLATE_NOTE else n for n in part.notes]
    parts += train
    parts += _seal_panels(eq, lay, connections)
    unplaced = [n for n in connections if n.mark not in positioned]
    template = _template_points(eq, lay, anchors, unplaced)
    for nozzle in connections:
        if _placed(nozzle):
            bodies = [s for part in parts if part.role != "nozzle" for s in part.solids]
            parts.append(_placed_part(eq, lay, nozzle, machine.solids, bodies))
        elif _in_plan(eq, nozzle):
            parts.append(_plan_part(eq, lay, nozzle))
        else:
            face, axis, length = template[nozzle.mark]
            part = _connection(nozzle, face, axis, (), UNPLACED, length)
            # the position paths last: the review finding points at what is to be read
            part.paths.extend(f"nozzles.{nozzle.mark}.{f}" for f in POSITION_FIELDS)
            parts.append(part)
    return parts
