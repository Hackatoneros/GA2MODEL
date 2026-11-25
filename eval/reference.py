"""Summarise the geometry of an IFC (ours or a TR reference) for comparison.

Elements are tessellated with the IfcOpenShell kernel; the shell and the nozzles are found by
name / ObjectType. Check these rules against the 4 TR reference IFCs once they are available.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ga2model.ifc.mesh import Mesh, tessellate

NOZZLE_NAME = re.compile(r"^[A-Z]{1,3}-?\d{1,3}[A-Z]?$")
SHELL_HINTS = ("SHELL", "CARCASA", "ENVOLVENTE", "VIROLA")


@dataclass
class GeometrySummary:
    height: float
    width: float
    shell_diameter: float | None
    shell_length: float | None
    nozzles: dict[str, tuple[float, float, float]] = field(default_factory=dict)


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


def summarize(path: Path) -> GeometrySummary:
    meshes = tessellate(path)
    lows = [m.bbox[0] for m in meshes]
    highs = [m.bbox[1] for m in meshes]
    height = max(h[2] for h in highs) - min(lo[2] for lo in lows)
    width = max(max(h[i] for h in highs) - min(lo[i] for lo in lows) for i in (0, 1))
    shell = next((m for m in meshes if _is_shell(m)), None)
    diameter = length = None
    if shell is not None:
        diameter, length = _cylinder_size(shell)
    nozzles = {m.name.upper().replace("-", ""): m.centre for m in meshes if _is_nozzle(m)}
    return GeometrySummary(height, width, diameter, length, nozzles)
