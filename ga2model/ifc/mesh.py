"""Tessellate an IFC file with the IfcOpenShell geometry kernel (viewer and eval share this)."""

from __future__ import annotations

import multiprocessing
from dataclasses import dataclass
from pathlib import Path

import ifcopenshell
import ifcopenshell.geom

KERNEL_TO_MM = 1000.0  # the geometry kernel returns metres whatever the file's length unit


@dataclass
class Mesh:
    guid: str
    name: str
    ifc_class: str
    object_type: str
    verts: list[float]  # flat x, y, z in mm, world coordinates
    faces: list[int]  # flat triangle indices

    @property
    def bbox(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        xs, ys, zs = self.verts[0::3], self.verts[1::3], self.verts[2::3]
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    @property
    def centre(self) -> tuple[float, float, float]:
        lo, hi = self.bbox
        return tuple((a + b) / 2 for a, b in zip(lo, hi, strict=True))


def tessellate(path: Path) -> list[Mesh]:
    model = ifcopenshell.open(str(path))
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    iterator = ifcopenshell.geom.iterator(settings, model, multiprocessing.cpu_count())
    meshes: list[Mesh] = []
    if not iterator.initialize():
        return meshes
    while True:
        shape = iterator.get()
        element = model.by_id(shape.id)
        meshes.append(
            Mesh(
                guid=element.GlobalId,
                name=element.Name or "",
                ifc_class=element.is_a(),
                object_type=getattr(element, "ObjectType", None) or "",
                verts=[round(v * KERNEL_TO_MM, 2) for v in shape.geometry.verts],
                faces=list(shape.geometry.faces),
            )
        )
        if not iterator.next():
            break
    return meshes
