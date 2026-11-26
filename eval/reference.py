"""Summarise the geometry of an IFC (ours or a TR reference) for comparison.

Elements are tessellated with the IfcOpenShell kernel and the summary is cached under
``outputs/cache``: the TR reference files are large (steel structure models and a
fabrication-detail vessel) and take minutes to tessellate. The shell and the nozzles
are found by name / ObjectType. The TR references carry the part type (VIROLA, ANILLO,
CARTELA, ...) in an unnamed property set under the key ``ProjectName``; those counts
land in ``part_types``.

    uv run python -m eval.reference [paths...]   # no args: every reference IFC in the data folder
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import ifcopenshell

from ga2model.config import CACHE_DIR, DATA_DIR
from ga2model.ifc.mesh import Mesh, tessellate
from ga2model.ingest import discover

NOZZLE_NAME = re.compile(r"^[A-Z]{1,3}-?\d{1,3}[A-Z]?$")
SHELL_HINTS = ("SHELL", "CARCASA", "ENVOLVENTE", "VIROLA")
PART_TYPE_KEY = "ProjectName"  # unnamed pset key holding the TR part label
SHELL_PART = "VIROLA"  # shell courses in the fabrication-detail reference
NOZZLE_FLANGE_MARK = "BRIDA"  # flange labels; nozzle necks are "BRIDA LWN RF"
NOZZLE_NECK_MARKS = ("LWN", "WN")  # long / weld neck: a nozzle flange, not an internal pipe
BLIND_FLANGE_MARK = "CIEGA"  # blind flanges are not nozzles
DN_IN_LABEL = re.compile(r'(\d+)"')  # flange labels carry the size in inches
# TR part codes in the fabrication-detail reference: V01.. = shell courses, F01A/F02B = heads
# (FONDO), ANILLO BASE = skirt base ring. Platform / ladder / piping parts fall outside.
VESSEL_COURSE_CODE = re.compile(r"^(V\d{2}|CONO|ANILLO BASE)$")
VESSEL_HEAD_CODE = re.compile(r"^F\d{2}")
SHELL_COURSE_CODE = re.compile(r"^V\d{2}$")  # courses between the tangent lines set the diameter
VESSEL_MARKS = ("VIROLA", "CONO", "ANILLO BASE")
CACHE_VERSION = "8"  # summary fields changed -> old cache entries are stale
AXIS_NOZZLE_MM = 400.0  # a nozzle this close to the vessel axis has no direction in plan


@dataclass
class GeometrySummary:
    height: float
    width: float
    shell_diameter: float | None
    shell_length: float | None
    nozzles: dict[str, tuple[float, float, float]] = field(default_factory=dict)
    schema: str = ""
    origin: tuple[float, float, float] | None = None
    element_counts: dict[str, int] = field(default_factory=dict)
    part_types: dict[str, int] = field(default_factory=dict)
    nozzle_parts: list[tuple[float, float, float]] = field(default_factory=list)
    # Vessel envelope only: the reference also carries platforms, ladders and piping, so its
    # overall height/width are not the equipment being scored. None when the file has no vessel.
    vessel_height: float | None = None
    vessel_diameter: float | None = None
    vessel_length: float | None = None
    vessel_centre: tuple[float, float] | None = None
    flanges: list[dict] = field(default_factory=list)  # nozzle flanges: centre + DN


def _is_shell(mesh: Mesh) -> bool:
    text = f"{mesh.name} {mesh.object_type}".upper()
    return any(hint in text for hint in SHELL_HINTS)


def _is_nozzle(mesh: Mesh) -> bool:
    return mesh.object_type.upper() == "NOZZLE" or bool(NOZZLE_NAME.match(mesh.name.upper()))


def _cylinder_size(mesh: Mesh) -> tuple[float, float]:
    """(diameter, length) of a cylinder lying along any axis: two box extents are the diameter."""
    lo, hi = mesh.bbox
    extents = sorted(hi[i] - lo[i] for i in range(3))
    diameter = extents[1]
    length = max(extents, key=lambda e: abs(e - diameter))
    return diameter, length


def _element_counts(model) -> dict[str, int]:
    return dict(Counter(e.is_a() for e in model.by_type("IfcProduct")))


def _part_types(model) -> dict[str, int]:
    """Count the TR part labels kept in the ``ProjectName`` property."""
    return dict(Counter(_part_labels(model).values()))


def _part_labels(model) -> dict[str, str]:
    """Map element GUID -> TR part label from the ``ProjectName`` property."""
    labels: dict[str, str] = {}
    for rel in model.by_type("IfcRelDefinesByProperties"):
        pset = rel.RelatingPropertyDefinition
        if not pset.is_a("IfcPropertySet"):
            continue
        label = next(
            (
                getattr(p, "NominalValue", None)
                for p in getattr(pset, "HasProperties", []) or []
                if getattr(p, "Name", None) == PART_TYPE_KEY
            ),
            None,
        )
        if label is None:
            continue
        text = str(getattr(label, "wrappedValue", label))
        for element in getattr(rel, "RelatedObjects", []) or []:
            labels[element.GlobalId] = text
    return labels


def _part_extents(
    meshes: list[Mesh],
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    lo = tuple(min(m.bbox[0][i] for m in meshes) for i in range(3))
    hi = tuple(max(m.bbox[1][i] for m in meshes) for i in range(3))
    return lo, hi


def _is_nozzle_part(label: str) -> bool:
    """Nozzle flange in the reference: a weld-neck flange, not a blind one."""
    return (
        NOZZLE_FLANGE_MARK in label
        and any(mark in label for mark in NOZZLE_NECK_MARKS)
        and BLIND_FLANGE_MARK not in label
    )


def _is_vessel_part(label: str) -> bool:
    """Shell course, head or skirt base ring: the equipment, not the steel around it."""
    return bool(VESSEL_COURSE_CODE.match(label) or VESSEL_HEAD_CODE.match(label)) or any(
        label.startswith(mark) for mark in VESSEL_MARKS
    )


def _flange(label: str, mesh: Mesh) -> dict:
    dn = DN_IN_LABEL.search(label)
    return {"centre": list(mesh.centre), "dn": float(dn.group(1)) if dn else None}


def _vessel(
    meshes: list[Mesh], part_labels: dict[str, str]
) -> tuple[float | None, float | None, float | None, tuple[float, float] | None]:
    """(height, diameter, tangent-to-tangent length, axis centre) of the vessel alone."""
    vessel = [m for m in meshes if _is_vessel_part(part_labels.get(m.guid, ""))]
    if not vessel:
        return None, None, None, None
    lo, hi = _part_extents(vessel)
    centre = tuple((lo[i] + hi[i]) / 2 for i in (0, 1))
    heads = [m for m in vessel if VESSEL_HEAD_CODE.match(part_labels.get(m.guid, ""))]
    mid_z = (lo[2] + hi[2]) / 2
    top = [m for m in heads if m.centre[2] > mid_z]
    bottom = [m for m in heads if m.centre[2] <= mid_z]
    length = None
    if top and bottom:  # the tangent line is where a head meets the courses
        length = min(m.bbox[0][2] for m in top) - max(m.bbox[1][2] for m in bottom)
    courses = [
        m for m in vessel if SHELL_COURSE_CODE.match(part_labels.get(m.guid, ""))
    ]  # V01.. are the courses; the file also labels stiffener bands VIROLA
    if top and bottom:  # the skirt courses are outside the shell: keep the tangent lines only
        low, high = max(m.bbox[1][2] for m in bottom), min(m.bbox[0][2] for m in top)
        inside = [m for m in courses if m.bbox[0][2] >= low - 1 and m.bbox[1][2] <= high + 1]
        courses = inside or courses
    section = courses or vessel  # a cone or a head is not the shell diameter
    diameter = max(max(m.bbox[1][i] - m.bbox[0][i] for i in (0, 1)) for m in section)
    return hi[2] - lo[2], diameter, length, centre


def _face_point(mesh: Mesh, axis: tuple[float, float], mid_z: float) -> tuple[float, float, float]:
    """The nozzle port: on the element's own axis, at the flange face, not mid-neck.

    A radial nozzle reaches furthest from the vessel axis; a head nozzle has no direction in
    plan, so it reaches up or down away from the shell. The face is that outermost plane; the
    angle and the radius stay those of the nozzle axis (a flange rim vertex would skew them)."""
    dx, dy = mesh.centre[0] - axis[0], mesh.centre[1] - axis[1]
    verts = mesh.verts
    if math.hypot(dx, dy) < AXIS_NOZZLE_MM:
        top = mesh.centre[2] >= mid_z
        face_z = max(verts[2::3]) if top else min(verts[2::3])
        return (mesh.centre[0], mesh.centre[1], face_z)
    reach = math.hypot(dx, dy)
    direction = (dx / reach, dy / reach, 0.0)
    face_r = max(
        verts[i] * direction[0] + verts[i + 1] * direction[1] for i in range(0, len(verts), 3)
    )
    return (
        axis[0] + direction[0] * face_r,
        axis[1] + direction[1] * face_r,
        mesh.centre[2],
    )


def _from_meshes(meshes: list[Mesh], part_labels: dict[str, str] | None = None) -> GeometrySummary:
    meshes = [m for m in meshes if m.verts]  # empty-geometry elements would crash bbox()
    if not meshes:
        return GeometrySummary(height=0.0, width=0.0, shell_diameter=None, shell_length=None)
    lows = [m.bbox[0] for m in meshes]
    highs = [m.bbox[1] for m in meshes]
    origin = tuple(min(lo[i] for lo in lows) for i in range(3))
    height = max(h[2] for h in highs) - origin[2]
    width = max(max(h[i] for h in highs) - min(lo[i] for lo in lows) for i in (0, 1))
    shell = next((m for m in meshes if _is_shell(m)), None)
    diameter = length = None
    if shell is not None:
        diameter, length = _cylinder_size(shell)
    summary = GeometrySummary(height, width, diameter, length, origin=origin)
    axis = (shell.centre[0], shell.centre[1]) if shell else (0.0, 0.0)
    mid_z = origin[2] + height / 2
    summary.nozzles = {
        m.name.upper().replace("-", ""): _face_point(m, axis, mid_z)
        for m in meshes
        if _is_nozzle(m)
    }
    if part_labels:
        vessel_height, vessel_diameter, vessel_length, vessel_centre = _vessel(meshes, part_labels)
        summary.vessel_height = vessel_height
        summary.vessel_diameter = vessel_diameter
        summary.vessel_length = vessel_length
        summary.vessel_centre = vessel_centre
        if vessel_diameter is not None:  # the courses, not one face band of them
            summary.shell_diameter = vessel_diameter
            summary.shell_length = vessel_length
        summary.nozzle_parts = [
            m.centre for m in meshes if _is_nozzle_part(part_labels.get(m.guid, ""))
        ]
        summary.flanges = [
            _flange(part_labels.get(m.guid, ""), m)
            for m in meshes
            if _is_nozzle_part(part_labels.get(m.guid, ""))
        ]
    return summary


def _cache_path(path: Path) -> Path:
    stat = path.stat()
    key = f"{CACHE_VERSION}:{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}"
    return CACHE_DIR / f"reference_{hashlib.sha1(key.encode()).hexdigest()[:16]}.json"


def summarize(path: Path) -> GeometrySummary:
    cache = _cache_path(path)
    if cache.exists():
        data = json.loads(cache.read_text())
        data["nozzles"] = {k: tuple(v) for k, v in data["nozzles"].items()}
        if data.get("origin") is not None:
            data["origin"] = tuple(data["origin"])
        data["nozzle_parts"] = [tuple(v) for v in data.get("nozzle_parts", [])]
        if data.get("vessel_centre") is not None:
            data["vessel_centre"] = tuple(data["vessel_centre"])
        return GeometrySummary(**data)
    model = ifcopenshell.open(str(path))
    summary = _from_meshes(tessellate(path), _part_labels(model))
    summary.schema = model.schema
    summary.element_counts = _element_counts(model)
    summary.part_types = _part_types(model)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(asdict(summary)))
    return summary


def main() -> None:
    paths = [Path(a) for a in sys.argv[1:]]
    if not paths:
        paths = [d.reference_ifc for d in discover(DATA_DIR).values() if d.reference_ifc]
    for path in paths:
        summary = summarize(path)
        print(f"\n=== {path.name} ===")
        print(json.dumps(asdict(summary), indent=2))


if __name__ == "__main__":
    main()
