"""See one equipment by eye: the GA with every value boxed where it was read, next to our model.

    uv run python -m eval.show --tag BF-C-0003                 # rules only, rev1
    uv run python -m eval.show --tag 80V01 --rev rev2
    uv run python -m eval.show --tag BW-C-0001 --reader rules        # rules only (default: auto)
    uv run python -m eval.show --tag BF-C-0003 --zooms 6           # 6 random zooms of the GA
    uv run python -m eval.show --random                            # random TAG, random zooms
    uv run python -m eval.show --tag BF-C-0003 --zooms 6 --seed 42 # the same zooms again

Writes `outputs/show/<TAG>_<rev>/index.html` (open it in a browser):
- the GA pages with each extracted value boxed on the spot it came from, coloured by confidence
  (green >= 0.8, orange >= 0.5, red below) and labelled with the field and value;
- our IFC drawn as a front view (elevation) and a top view (plan), to compare shapes with the GA:
  proportions, nozzle positions, support type;
- a table of every value with its confidence and the exact text it was read from;
- random zooms: the same piece of the GA untouched and annotated side by side, with the numbers
  the extraction did NOT use boxed in grey (dashed), to spot what it missed. The seed is printed:
  rerun with --seed to look at the same pieces after a change.
The 3D model itself is `model.ifc` in the same folder: open it in any IFC viewer.
"""

from __future__ import annotations

import argparse
import html
import random
import re
import sys
from pathlib import Path

import pymupdf

from ga2model.config import DATA_DIR, OUTPUTS_DIR, REVIEW_THRESHOLD
from ga2model.ifc.mesh import tessellate
from ga2model.ingest import Token, discover, load_pages
from ga2model.pipeline import IFC_FILE, extract_revision, publish, resolve_reader
from ga2model.schema import Equipment, Value, iter_values

OUT_DIR = OUTPUTS_DIR / "show"
PAGE_WIDTH_PX = 2400  # rendered width of each GA page
VIEW_PX = 900  # height of the model views
MID_CONFIDENCE = 0.5
GREEN, ORANGE, RED, BLUE = (0.1, 0.6, 0.1), (0.95, 0.55, 0.0), (0.85, 0.1, 0.1), (0.1, 0.3, 0.9)
GREY = (0.5, 0.5, 0.5)
ZOOM_PT = (640.0, 440.0)  # size of a random zoom on the page, in PDF points
THUMB_PX = 360  # width of the "where on the sheet" thumbnail
ZOOM_PX = 900  # rendered width of a zoom
DEFAULT_ZOOMS = 6
HAS_DIGIT = re.compile(r"\d")
Found = dict[int, list[tuple[str, Value, pymupdf.Rect]]]  # page number -> (field, value, box)
CLASS_COLOURS = {"IfcPipeFitting": BLUE}
OTHER_COLOUR = (0.6, 0.6, 0.65)  # shell, heads, support


def _colour(confidence: float) -> tuple[float, float, float]:
    if confidence >= REVIEW_THRESHOLD:
        return GREEN
    return ORANGE if confidence >= MID_CONFIDENCE else RED


def _annotate(eq: Equipment, ga: Path, pages) -> tuple[pymupdf.Document, Found, dict]:
    """The GA with every value it gave boxed and labelled, and every number it did not use boxed
    in grey; also returns where each value and each unused number is."""
    doc = pymupdf.open(ga)
    found: Found = {}
    for path, value in iter_values(eq):
        source = value.sources[0] if value.known and value.sources else None
        if source is None or source.document != ga.name or not source.bbox or not source.page:
            continue
        page = doc[source.page - 1]
        rect = pymupdf.Rect(source.bbox) + (-2, -2, 2, 2)
        found.setdefault(source.page, []).append((path, value, rect))
        nozzle = path.startswith("nozzles.")
        colour = BLUE if nozzle else _colour(value.confidence)
        page.draw_rect(rect, color=colour, width=1.5)
        if nozzle and not path.endswith(".size_dn"):
            continue
        label = path.split(".")[1] if nozzle else f"{path} = {value.value} ({value.confidence:.2f})"
        size = max(5.0, page.rect.width / 260)
        page.insert_text(rect.bl + (0, size + 1), label, fontsize=size, color=colour)
    unused: dict[int, list[Token]] = {}
    for ingested in pages:
        boxes = [rect for _, _, rect in found.get(ingested.number, [])]
        for token in ingested.tokens:
            centre = pymupdf.Point(token.cx, token.cy)
            if HAS_DIGIT.search(token.text) and not any(centre in box for box in boxes):
                unused.setdefault(ingested.number, []).append(token)
                rect = pymupdf.Rect(token.bbox) + (-1, -1, 1, 1)
                doc[ingested.number - 1].draw_rect(rect, color=GREY, width=0.6, dashes="[2] 0")
    return doc, found, unused


def _page_pngs(doc: pymupdf.Document, out: Path) -> list[str]:
    names = []
    for page in doc:
        name = f"ga_p{page.number + 1}.png"
        dpi = round(72 * PAGE_WIDTH_PX / page.rect.width)
        page.get_pixmap(dpi=dpi).save(out / name)
        names.append(name)
    return names


def _zoom_centres(pages, found: Found, unused: dict, n: int, rng: random.Random) -> list:
    """Half around values that were read (are they right?), half around numbers that were not
    (was something important missed?), so every zoom has something to judge."""
    by_number = {p.number: p for p in pages}
    read = [(by_number[n_], rect.x0 + rect.width / 2, rect.y0 + rect.height / 2, "read")
            for n_, items in found.items() if n_ in by_number for _, _, rect in items]  # fmt: skip
    missed = [(by_number[n_], t.cx, t.cy, "not used")
              for n_, tokens in unused.items() if n_ in by_number for t in tokens]  # fmt: skip
    half = n // 2
    picks = rng.sample(read, min(half, len(read)))
    picks += rng.sample(missed, min(n - len(picks), len(missed)))
    return picks


def _zooms(ga: Path, doc: pymupdf.Document, pages, found: Found, unused: dict, n: int,
           rng: random.Random, out: Path) -> list[dict]:  # fmt: skip
    """Random pieces of the GA: untouched and annotated, where on the sheet, and what is inside."""
    clean = pymupdf.open(ga)
    zooms = []
    for i, (page, cx, cy, why) in enumerate(_zoom_centres(pages, found, unused, n, rng)):
        w, h = ZOOM_PT
        clip = pymupdf.Rect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
        clip &= clean[page.number - 1].rect
        dpi = round(72 * ZOOM_PX / clip.width)
        names = [f"zoom{i + 1}_drawing.png", f"zoom{i + 1}_read.png", f"zoom{i + 1}_where.png"]
        clean[page.number - 1].get_pixmap(dpi=dpi, clip=clip).save(out / names[0])
        doc[page.number - 1].get_pixmap(dpi=dpi, clip=clip).save(out / names[1])
        sheet = pymupdf.open(ga)  # a fresh copy: the red frame must not stay on the page
        sheet[page.number - 1].draw_rect(clip, color=RED, width=max(4.0, clip.width / 40))
        thumb_dpi = round(72 * THUMB_PX / sheet[page.number - 1].rect.width)
        sheet[page.number - 1].get_pixmap(dpi=thumb_dpi).save(out / names[2])
        read = [
            (path, value)
            for path, value, rect in found.get(page.number, [])
            if rect.intersects(clip)
        ]
        missed = [t.text for t in unused.get(page.number, []) if pymupdf.Point(t.cx, t.cy) in clip]
        zooms.append(
            {"page": page.number, "images": names, "read": read, "missed": missed,
             "clip": clip, "why": why}
        )  # fmt: skip
    return zooms


HOW_TO_CHECK = """<div class='guide'><b>How to check each zoom</b><ol>
<li><b>Where is it?</b> The small sheet on the left shows it framed in red. What is that part of
the drawing: the main view, a section, a detail, the nozzle schedule, the design data table, a
title or notes block?</li>
<li><b>Is there equipment data in it?</b> The things the model needs: shell inside diameter,
tangent-to-tangent length, head type, support (skirt, legs, saddles) and its height, nozzle mark
with its size, elevation and orientation, design pressure / temperature / material, weights.</li>
<li><b>Coloured box = it was read.</b> Check the value next to it against the drawing: right
number, right field? (green = confident, orange / red = it will go to review).</li>
<li><b>Grey dashed = not used.</b> Fine if it is not equipment data (part numbers, loads,
detail dimensions, stiffening rings, table cells of other things). A <b>miss</b> if it is.</li>
<li>Note each problem as: <i>zoom N - field - what the drawing says - what we read</i>.</li>
</ol></div>"""


def _zoom_html(zooms: list[dict]) -> str:
    parts = [HOW_TO_CHECK]
    for i, z in enumerate(zooms, start=1):
        read = "".join(
            f"<li><code>{html.escape(p)}</code> = {html.escape(str(v.value))} "
            f"({v.confidence:.2f})</li>"
            for p, v in z["read"]
        )
        missed = html.escape(", ".join(z["missed"])) or "none"
        why = "around a value that was read" if z["why"] == "read" else "around a number not used"
        parts.append(
            f"<h3>Zoom {i} <small>(page {z['page']}, {why})</small></h3><div class='pair'>"
            f"<figure class='where'><img src='{z['images'][2]}'>"
            f"<figcaption>Where on the sheet</figcaption></figure>"
            f"<figure><img src='{z['images'][0]}'><figcaption>Drawing</figcaption></figure>"
            f"<figure><img src='{z['images'][1]}'><figcaption>What was read</figcaption></figure>"
            f"</div><p><b>Read here:</b></p><ul>{read or '<li>nothing</li>'}</ul>"
            f"<p><b>Numbers here not used (grey):</b> {missed}</p>"
        )
    return "".join(parts)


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


def show(
    tag: str, revision: str, data: Path, reader: str, out_root: Path, zooms: int, seed: int
) -> Path:
    docs = discover(data).get(tag)
    if docs is None or revision not in docs.ga:
        raise SystemExit(f"{tag} {revision}: no GA found in {data}")
    out = out_root / f"{tag}_{revision}"
    out.mkdir(parents=True, exist_ok=True)
    eq = extract_revision(docs, revision, reader)
    issues = publish(eq, out)
    ingested = load_pages(docs.ga[revision])
    doc, found, unused = _annotate(eq, docs.ga[revision], ingested)
    pages = _page_pngs(doc, out)
    rng = random.Random(seed)
    zoom_list = _zooms(docs.ga[revision], doc, ingested, found, unused, zooms, rng, out)
    views = _model_views(out / IFC_FILE, out) if (out / IFC_FILE).exists() else None
    model = f"<img src='{views}'>" if views else f"<p class='review'>No IFC: {issues}</p>"
    body = f"""<!doctype html><meta charset="utf-8"><title>{tag} {revision}</title>
<style>body{{font-family:sans-serif;margin:16px}} img{{max-width:100%;border:1px solid #ccc}}
table{{border-collapse:collapse;font-size:13px}} td{{border:1px solid #ddd;padding:3px 6px}}
.ok td{{background:#eef8ee}} .review td{{background:#fff3e0}}
.pair{{display:flex;gap:8px}} .pair figure{{margin:0;flex:3}} .pair figure.where{{flex:1}}
.guide{{background:#f4f6fb;border:1px solid #ccd;padding:8px 12px;max-width:1100px}}</style>
<h1>{tag} {revision} <small>reader: {reader}</small></h1>
<p>Boxes on the drawing: <b style="color:green">green</b> confidence &ge; {REVIEW_THRESHOLD},
<b style="color:orange">orange</b> &ge; {MID_CONFIDENCE}, <b style="color:red">red</b> below,
<b style="color:blue">blue</b> nozzles, <b style="color:grey">grey dashed</b> numbers not used.
3D model: <code>{out / IFC_FILE}</code>.</p>
<h2>Random zooms <small>(seed {seed}: rerun with --seed {seed} to see the same pieces)</small></h2>
{_zoom_html(zoom_list)}
<h2>Our model (to scale)</h2>{model}
<h2>Values</h2><table><tr><td><b>Field</b></td><td><b>Value</b></td><td><b>Conf.</b></td>
<td><b>Read from</b></td><td><b>Method</b></td></tr>{_table(eq)}</table>
<h2>GA drawing</h2>{"".join(f"<img src='{p}'>" for p in pages)}
"""
    (out / "index.html").write_text(body, encoding="utf-8")
    return out / "index.html"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show one equipment's extraction by eye")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--tag")
    target.add_argument("--random", action="store_true", help="pick a random TAG")
    parser.add_argument("--rev", default="rev1")
    parser.add_argument("--data", type=Path, default=DATA_DIR / "tr")
    parser.add_argument("--reader", choices=("auto", "rules", "rules+local"), default="auto")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--zooms", type=int, default=DEFAULT_ZOOMS, help="random zooms of the GA")
    parser.add_argument("--seed", type=int, help="repeat the same TAG choice and zooms")
    args = parser.parse_args(argv)
    seed = args.seed if args.seed is not None else random.randrange(10_000)
    tag = args.tag
    if args.random:
        tags = sorted(t for t, d in discover(args.data).items() if args.rev in d.ga)
        tag = random.Random(seed).choice(tags)
    print(f"{tag} {args.rev}, seed {seed}")
    reader = resolve_reader(args.reader)
    print(show(tag, args.rev, args.data, reader, args.out, args.zooms, seed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
