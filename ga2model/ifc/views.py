"""Front and top views of an IFC, drawn to scale: what the engineer (and the vision model that
checks our model against the drawing) sees of the 3D model on paper."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from ga2model.ifc.mesh import tessellate

VIEW_PX = 900  # height of the model views
BLUE = (0.1, 0.3, 0.9)
CLASS_COLOURS = {"IfcPipeFitting": BLUE}
OTHER_COLOUR = (0.6, 0.6, 0.65)  # shell, heads, support


def convex_hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Andrew's monotone chain: the outline of a part's projected points."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def cross(o, a, b) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def model_views_png(ifc: Path) -> bytes | None:
    """Front (x-z) and top (x-y) projections of our IFC side by side, drawn to scale, as a PNG."""
    meshes = tessellate(ifc)
    if not meshes:
        return None
    xs = [v for m in meshes for v in m.verts[0::3]]
    ys = [v for m in meshes for v in m.verts[1::3]]
    zs = [v for m in meshes for v in m.verts[2::3]]
    width, depth, height = max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)
    scale = VIEW_PX / max(height, width, depth)
    margin = 60.0
    canvas = pymupdf.open()
    page = canvas.new_page(
        width=max(2 * margin + scale * (width + depth) + margin, 2 * margin + 260),
        height=2 * margin + VIEW_PX,
    )

    x_min, y_min, z_min = min(xs), min(ys), min(zs)

    def draw(axis: int, x_offset: float, top: float) -> None:
        base = z_min if axis == 2 else y_min
        # Nozzles last, so the shell does not hide them.
        for mesh in sorted(meshes, key=lambda m: m.ifc_class == "IfcPipeFitting"):
            colour = CLASS_COLOURS.get(mesh.ifc_class, OTHER_COLOUR)
            v = mesh.verts
            # One filled outline per part (shell, head, nozzle...): same picture as drawing
            # every triangle, thousands of times faster.
            points = [
                (x_offset + (v[i] - x_min) * scale, top - (v[i + axis] - base) * scale)
                for i in range(0, len(v), 3)
            ]
            hull = [pymupdf.Point(p) for p in convex_hull(points)]
            if len(hull) >= 3:
                page.draw_polyline(hull + hull[:1], color=(0, 0, 0), fill=colour, width=0.5)
            if mesh.ifc_class == "IfcPipeFitting":
                cx = x_offset + (mesh.centre[0] - x_min) * scale
                cy = top - (mesh.centre[axis] - base) * scale
                page.insert_text((cx + 4, cy), mesh.name, fontsize=9, color=BLUE)

    front_top = margin + VIEW_PX * height / max(height, width, depth)
    draw(2, margin, front_top)
    draw(1, 2 * margin + scale * width, margin + scale * depth)
    page.insert_text((margin, 22), "FRONT VIEW", fontsize=14)
    page.insert_text((margin, 40), f"{width:.0f} x {height:.0f} mm", fontsize=11)
    page.insert_text((2 * margin + scale * width, 22), "TOP VIEW", fontsize=14)
    return page.get_pixmap(dpi=72).tobytes("png")
