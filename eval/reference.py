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
    counts: Counter[str] = Counter()
    for prop_set in model.by_type("IfcPropertySet"):
        for prop in getattr(prop_set, "HasProperties", []) or []:
            if getattr(prop, "Name", None) != PART_TYPE_KEY:
                continue
            value = getattr(prop, "NominalValue", None)
            if value is not None:
                counts[str(getattr(value, "wrappedValue", value))] += 1
    return dict(counts)


def _from_meshes(meshes: list[Mesh]) -> GeometrySummary:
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
    nozzles = {m.name.upper().replace("-", ""): m.centre for m in meshes if _is_nozzle(m)}
    return GeometrySummary(height, width, diameter, length, nozzles, origin=origin)


def _cache_path(path: Path) -> Path:
    stat = path.stat()
    key = f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}"
    return CACHE_DIR / f"reference_{hashlib.sha1(key.encode()).hexdigest()[:16]}.json"


def summarize(path: Path) -> GeometrySummary:
    cache = _cache_path(path)
    if cache.exists():
        data = json.loads(cache.read_text())
        data["nozzles"] = {k: tuple(v) for k, v in data["nozzles"].items()}
        if data.get("origin") is not None:
            data["origin"] = tuple(data["origin"])
        return GeometrySummary(**data)
    model = ifcopenshell.open(str(path))
    summary = _from_meshes(tessellate(path))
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
