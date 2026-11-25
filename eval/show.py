"""See one equipment by eye: the GA with every value boxed where it was read, next to our model.

    uv run python -m eval.show --tag BF-C-0003                 # rules only, rev1
    uv run python -m eval.show --tag 80V01 --rev rev2
    uv run python -m eval.show --tag BW-C-0001 --reader rules+local

Writes `outputs/show/<TAG>_<rev>/index.html` (open it in a browser):
- the GA pages with each extracted value boxed on the spot it came from, coloured by confidence
  (green >= 0.8, orange >= 0.5, red below) and labelled with the field and value;
- our IFC drawn as a front view (elevation) and a top view (plan), to compare shapes with the GA:
  proportions, nozzle positions, support type;
- a table of every value with its confidence and the exact text it was read from.
The 3D model itself is `model.ifc` in the same folder: open it in any IFC viewer.
"""

from __future__ import annotations

import argparse
import html
import sys
from pathlib import Path

import pymupdf

from ga2model.config import DATA_DIR, OUTPUTS_DIR, REVIEW_THRESHOLD
from ga2model.ifc.mesh import tessellate
from ga2model.ingest import discover
from ga2model.pipeline import IFC_FILE, extract_revision, publish
from ga2model.schema import Equipment, iter_values

OUT_DIR = OUTPUTS_DIR / "show"
PAGE_WIDTH_PX = 2400  # rendered width of each GA page
VIEW_PX = 900  # height of the model views
MID_CONFIDENCE = 0.5
GREEN, ORANGE, RED, BLUE = (0.1, 0.6, 0.1), (0.95, 0.55, 0.0), (0.85, 0.1, 0.1), (0.1, 0.3, 0.9)
LABELLED = ("tag", "equipment_type", "shell.", "support.", "heads.")  # nozzles: boxes only
CLASS_COLOURS = {"IfcPipeFitting": BLUE}
OTHER_COLOUR = (0.6, 0.6, 0.65)  # shell, heads, support


def _colour(confidence: float) -> tuple[float, float, float]:
    if confidence >= REVIEW_THRESHOLD:
        return GREEN
    return ORANGE if confidence >= MID_CONFIDENCE else RED


def _annotated_pages(eq: Equipment, ga: Path, out: Path) -> list[str]:
    """Box every value read from the GA on its page; return the PNG names."""
    doc = pymupdf.open(ga)
    for path, value in iter_values(eq):
        source = value.sources[0] if value.known and value.sources else None
        if source is None or source.document != ga.name or not source.bbox or not source.page:
            continue
        page = doc[source.page - 1]
        rect = pymupdf.Rect(source.bbox) + (-2, -2, 2, 2)
        nozzle = path.startswith("nozzles.")
        colour = BLUE if nozzle else _colour(value.confidence)
        page.draw_rect(rect, color=colour, width=1.5)
        if nozzle and not path.endswith(".size_dn"):
            continue
        label = path.split(".")[1] if nozzle else f"{path} = {value.value} ({value.confidence:.2f})"
        size = max(5.0, page.rect.width / 260)
        page.insert_text(rect.bl + (0, size + 1), label, fontsize=size, color=colour)
    names = []
    for page in doc:
        name = f"ga_p{page.number + 1}.png"
        dpi = round(72 * PAGE_WIDTH_PX / page.rect.width)
        page.get_pixmap(dpi=dpi).save(out / name)
        names.append(name)
    return names


def _convex_hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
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


def _model_views(ifc: Path, out: Path) -> str | None:
    """Front (x-z) and top (x-y) projections of our IFC side by side, drawn to scale."""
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
            hull = [pymupdf.Point(p) for p in _convex_hull(points)]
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
    name = "model_views.png"
    page.get_pixmap(dpi=72).save(out / name)
    return name


def _table(eq: Equipment) -> str:
    rows = []
    for path, value in iter_values(eq):
        if not value.known:
            continue
        source = value.sources[0] if value.sources else None
        css = "ok" if value.confidence >= REVIEW_THRESHOLD else "review"
        rows.append(
            f"<tr class='{css}'><td>{html.escape(path)}</td>"
            f"<td>{html.escape(str(value.value))} {html.escape(value.unit or '')}</td>"
            f"<td>{value.confidence:.2f}</td>"
            f"<td>{html.escape(source.raw_text or '' if source else '')}</td>"
            f"<td>{html.escape(source.method if source else '')}</td></tr>"
        )
    return "\n".join(rows)


def show(tag: str, revision: str, data: Path, reader: str, out_root: Path) -> Path:
    docs = discover(data).get(tag)
    if docs is None or revision not in docs.ga:
        raise SystemExit(f"{tag} {revision}: no GA found in {data}")
    out = out_root / f"{tag}_{revision}"
    out.mkdir(parents=True, exist_ok=True)
    eq = extract_revision(docs, revision, reader)
    issues = publish(eq, out)
    pages = _annotated_pages(eq, docs.ga[revision], out)
    views = _model_views(out / IFC_FILE, out) if (out / IFC_FILE).exists() else None
    model = f"<img src='{views}'>" if views else f"<p class='review'>No IFC: {issues}</p>"
    body = f"""<!doctype html><meta charset="utf-8"><title>{tag} {revision}</title>
<style>body{{font-family:sans-serif;margin:16px}} img{{max-width:100%;border:1px solid #ccc}}
table{{border-collapse:collapse;font-size:13px}} td{{border:1px solid #ddd;padding:3px 6px}}
.ok td{{background:#eef8ee}} .review td{{background:#fff3e0}}</style>
<h1>{tag} {revision} <small>reader: {reader}</small></h1>
<p>Boxes on the drawing: <b style="color:green">green</b> confidence &ge; {REVIEW_THRESHOLD},
<b style="color:orange">orange</b> &ge; {MID_CONFIDENCE}, <b style="color:red">red</b> below,
<b style="color:blue">blue</b> nozzles. 3D model: <code>{out / IFC_FILE}</code>.</p>
<h2>Our model (to scale)</h2>{model}
<h2>Values</h2><table><tr><td><b>Field</b></td><td><b>Value</b></td><td><b>Conf.</b></td>
<td><b>Read from</b></td><td><b>Method</b></td></tr>{_table(eq)}</table>
<h2>GA drawing</h2>{"".join(f"<img src='{p}'>" for p in pages)}
"""
    (out / "index.html").write_text(body, encoding="utf-8")
    return out / "index.html"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show one equipment's extraction by eye")
    parser.add_argument("--tag", required=True)
    parser.add_argument("--rev", default="rev1")
    parser.add_argument("--data", type=Path, default=DATA_DIR / "tr")
    parser.add_argument("--reader", choices=("rules", "rules+local"), default="rules")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    args = parser.parse_args(argv)
    print(show(args.tag, args.rev, args.data, args.reader, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
