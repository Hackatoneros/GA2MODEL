"""Does our 3D model look like the drawing? The vision model compares them, nozzle by nozzle.

    uv run python -m eval.drawing_check                     # every TAG / revision in outputs/
    uv run python -m eval.drawing_check --tag BF-V-0016 --rev rev1

Nothing else checks the shape: the rules read numbers and the geometry builds a template from
them, so a nozzle at the wrong height, on the wrong side, on the shell instead of on top of
another nozzle, or an elbow drawn straight, all pass. Here each tile of the GA goes to the
vision model with front and top views of our IFC and the list of our nozzles (location,
elevation as the drawing writes it, orientation, size), and it lists where the drawing shows
something else. It never changes a value: it reports, for the engineer and for us.

Report: `outputs/drawing_check/<TAG>_<rev>.json` and `outputs/drawing_check/report.md`.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from eval.show import _model_views
from ga2model.config import DATA_DIR, OUTPUTS_DIR
from ga2model.extract.readers import local_vlm
from ga2model.extract.units import normalize
from ga2model.extract.vocab import NOZZLE_MARK, clean_mark
from ga2model.ingest import discover, load_pages
from ga2model.pipeline import EQUIPMENT_FILE, IFC_FILE, load_equipment
from ga2model.schema import Equipment

OUT_DIR = OUTPUTS_DIR / "drawing_check"
PARALLEL = 2  # the model server answers 429 above two requests at a time
FIELDS = ("location", "elevation", "orientation", "size", "shape", "missing", "extra")

PROMPT = """You check a 3D model against the engineering drawing it was built from.
Image 1: a tile of the General Arrangement drawing (elevation and/or plan views).
Image 2: front view (looking at 0 deg = up on the plan) and top view of OUR 3D model.
Our nozzles, as data (elevation as the drawing writes it, from the bottom tangent line
unless stated; orientation in plan, 0 deg = the drawing's 0 deg, clockwise):
{nozzles}
Shell: inside diameter {diameter} mm, tangent to tangent {length} mm, support: {support}.

For every nozzle mark you can SEE in image 1, compare what the drawing shows with our data:
- location: shell / top head / bottom head / mounted on another nozzle;
- elevation: the EL written for it, or its height in the elevation view;
- orientation: its angle in the plan view, or the side it is drawn on;
- size; shape: straight, or an elbow / bend / goes out sideways.
Report only real disagreements you can point at in the drawing. Also report nozzles drawn
with a mark but absent from our list (field "missing") and ours that the drawing contradicts
having at all ("extra"). List in "checked" every mark you could see and compare."""

SCHEMA = {
    "type": "object",
    "properties": {
        "checked": {"type": "array", "items": {"type": "string"}},
        "mismatches": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "mark": {"type": "string"},
                    "field": {"type": "string", "enum": list(FIELDS)},
                    "drawing": {"type": "string"},
                    "ours": {"type": "string"},
                },
                "required": ["mark", "field", "drawing", "ours"],
            },
        },
    },
    "required": ["checked", "mismatches"],
}


def _number(value) -> str:
    return "-" if value is None else f"{value:g}" if isinstance(value, int | float) else str(value)


def _nozzle_lines(eq: Equipment) -> str:
    base = 0.0 if eq.horizontal else (eq.support.height.number or 0.0)
    lines = []
    for n in eq.nozzles:
        if n.state.value == "deleted":
            continue
        elevation = n.elevation.number
        drawn = None if elevation is None or eq.horizontal else elevation - base
        default = (
            " (guess)" if n.elevation.sources and n.elevation.sources[0].method == "default" else ""
        )
        lines.append(
            f"- {n.mark}: {_number(n.location.value)}, EL {_number(drawn)}{default}, "
            f"{_number(n.orientation.value)} deg, DN {_number(n.size_dn.value)}, straight"
        )
    return "\n".join(lines)


def _prompt(eq: Equipment) -> str:
    return PROMPT.format(
        nozzles=_nozzle_lines(eq),
        diameter=_number(eq.shell.inner_diameter.value),
        length=_number(eq.shell.tangent_length.value),
        support=f"{_number(eq.support.kind.value)} {_number(eq.support.height.value)} mm",
    )


def check(tag: str, rev: str, ga: Path, out_dir: Path, model: str) -> dict:
    eq = load_equipment(out_dir)
    with tempfile.TemporaryDirectory() as tmp:
        views = _model_views(out_dir / IFC_FILE, Path(tmp))
        ours = (Path(tmp) / views).read_bytes() if views else b""
    prompt = _prompt(eq)
    jobs = [
        (page, tile) for page in load_pages(ga) if page.has_text for tile in local_vlm.tiles(page)
    ]

    def ask(job):
        page, tile = job
        images = [local_vlm.tile_image(page, tile), *([ours] if ours else [])]
        return local_vlm.ask_images(images, prompt, SCHEMA, model)

    with ThreadPoolExecutor(PARALLEL) as pool:
        answers = list(pool.map(ask, jobs))
    ours_marks = {n.mark for n in eq.nozzles}
    checked = {m.upper() for a in answers for m in a.get("checked", [])}
    mismatches: dict[tuple[str, str], dict] = {}
    for answer in answers:
        for item in answer.get("mismatches", []):
            mark = clean_mark(normalize(item["mark"]))
            if not NOZZLE_MARK.match(mark):  # trunnions, lugs, detail numbers: not nozzles
                continue
            item["mark"] = mark
            key = (mark, item["field"])
            mismatches.setdefault(key, item)
    seen = checked & ours_marks
    wrong = {mark for mark, _ in mismatches if mark in ours_marks}
    return {
        "tag": tag,
        "revision": rev,
        "nozzles": len(ours_marks),
        "checked": sorted(seen),
        "agreement": round(1 - len(wrong & seen) / len(seen), 3) if seen else None,
        "mismatches": sorted(mismatches.values(), key=lambda m: (m["mark"], m["field"])),
    }


def _report(results: list[dict]) -> str:
    lines = ["# Drawing check: our 3D model vs the GA, read by the vision model", ""]
    lines += ["| TAG | rev | nozzles | seen | agree | mismatches |", "|---|---|---|---|---|---|"]
    for r in results:
        agree = "-" if r["agreement"] is None else f"{r['agreement']:.0%}"
        lines.append(
            f"| {r['tag']} | {r['revision']} | {r['nozzles']} | {len(r['checked'])} | {agree} "
            f"| {len(r['mismatches'])} |"
        )
    for r in results:
        if not r["mismatches"]:
            continue
        lines += ["", f"## {r['tag']} {r['revision']}", ""]
        lines += [
            f"- **{m['mark']}** {m['field']}: drawing `{m['drawing']}`, ours `{m['ours']}`"
            for m in r["mismatches"]
        ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="compare our 3D model with the drawing")
    parser.add_argument("--tag")
    parser.add_argument("--rev")
    parser.add_argument("--data", type=Path, default=DATA_DIR)
    parser.add_argument("--out", type=Path, default=OUTPUTS_DIR)
    args = parser.parse_args(argv)
    model = local_vlm.served_model()
    if model is None:
        print("no vision model reachable: `databricks auth login -p hack`")
        return 1
    tags = discover(args.data)
    selected = [tags[args.tag]] if args.tag else list(tags.values())
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    results = []
    for docs in selected:
        for rev in [args.rev] if args.rev else docs.revisions:
            out_dir = args.out / docs.tag / rev
            ga = docs.ga.get(rev)
            if ga is None or not (out_dir / EQUIPMENT_FILE).exists():
                continue
            result = check(docs.tag, rev, ga, out_dir, model)
            (OUT_DIR / f"{docs.tag}_{rev}.json").write_text(json.dumps(result, indent=2))
            agree = "-" if result["agreement"] is None else f"{result['agreement']:.0%}"
            print(f"{docs.tag} {rev}: {len(result['mismatches'])} mismatches, agreement {agree}")
            results.append(result)
    (OUT_DIR / "report.md").write_text(_report(results), encoding="utf-8")
    print(f"report: {OUT_DIR / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
