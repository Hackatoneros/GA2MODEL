"""Does our 3D model look like the drawing? Report of the pipeline's drawing check, run on the
outputs already published (no extraction, values unchanged).

    uv run python -m eval.drawing_check                     # every TAG / revision in outputs/
    uv run python -m eval.drawing_check --tag BF-V-0016 --rev rev1

The check itself is step 5 of the pipeline (`ga2model/extract/readers/drawing_check.py`): here
it only reads, to see the disagreements per equipment and how often it agrees.
Report: `outputs/drawing_check/<TAG>_<rev>.json` and `outputs/drawing_check/report.md`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ga2model.config import DATA_DIR, OUTPUTS_DIR
from ga2model.extract.readers import local_vlm
from ga2model.extract.readers.drawing_check import check_drawing
from ga2model.ifc.views import model_views_png
from ga2model.ingest import discover, load_pages
from ga2model.pipeline import EQUIPMENT_FILE, IFC_FILE, load_equipment

OUT_DIR = OUTPUTS_DIR / "drawing_check"


def _report(results: list[dict]) -> str:
    lines = ["# Drawing check: our 3D model vs the GA, read by the vision model", ""]
    lines += [
        "| TAG | rev | nozzles | seen | agree | disagreements | tiles not read |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        agree = "-" if r["agreement"] is None else f"{r['agreement']:.0%}"
        lines.append(
            f"| {r['tag']} | {r['revision']} | {r['nozzles']} | {len(r['checked'])} | {agree} "
            f"| {len(r['mismatches'])} | {len(r['skipped'])} of {r['tiles']} |"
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
            eq = load_equipment(out_dir)
            views = model_views_png(out_dir / IFC_FILE) if (out_dir / IFC_FILE).exists() else None
            check = check_drawing(eq, load_pages(ga), views, model)
            result = {"tag": docs.tag, "revision": rev, "nozzles": len(eq.nozzles)}
            result |= check.report()
            (OUT_DIR / f"{docs.tag}_{rev}.json").write_text(json.dumps(result, indent=2))
            agree = "-" if check.agreement is None else f"{check.agreement:.0%}"
            print(f"{docs.tag} {rev}: {len(check.mismatches)} disagreements, agreement {agree}")
            results.append(result)
    (OUT_DIR / "report.md").write_text(_report(results), encoding="utf-8")
    print(f"report: {OUT_DIR / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
