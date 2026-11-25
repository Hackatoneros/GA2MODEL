"""One evaluation run: fresh pipeline outputs for the TR vessels, scored and stored for good.

    uv run python -m eval.run --label <name> [--tags BF-C-0003 80V01] [--baseline]

Writes `outputs/eval/runs/<date>_<sha>_<label>/` with the outputs (equipment.json, model.ifc,
trace.jsonl per TAG and rev), `report.json`, `report.md` and `meta.json` (git sha, dirty flag,
config snapshot, hashes of the input documents and of the truth). Nothing is ever overwritten,
so `eval.compare` can always put two runs side by side. `--baseline` marks the run as the
reference later runs are compared to.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

from eval.health import delta_health, health
from eval.score import evaluate_tag
from eval.sets import EVAL_SETS, TR_DIR, split_of, truth_dir
from ga2model import config
from ga2model.ifc import validate_ifc
from ga2model.ingest import TagDocuments, discover
from ga2model.pipeline import EQUIPMENT_FILE, IFC_FILE, load_equipment, run_tag
from ga2model.schema import Delta

RUNS_DIR = config.OUTPUTS_DIR / "eval" / "runs"
BASELINE_FILE = RUNS_DIR / "BASELINE"
VESSELS_DIR = TR_DIR / "vessels"


def _git(*args: str) -> str:
    out = subprocess.run(["git", *args], capture_output=True, text=True, cwd=config.REPO_ROOT)
    return out.stdout.strip()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _config_snapshot() -> dict:
    return {
        name: getattr(config, name)
        for name in dir(config)
        if name.isupper() and isinstance(getattr(config, name), int | float | str | dict | list)
    }


def _inputs(docs: TagDocuments) -> dict[str, str]:
    files = [*docs.ga.values(), *docs.hdm_revisions.values(), docs.hdm, docs.vesor]
    files += [docs.structure, docs.reference_ifc]
    files += sorted(truth_dir(next(iter(docs.ga.values()))).glob("truth_*.json"))
    return {p.name: _sha256(p) for p in files if p is not None and p.exists()}


def _tag_health(docs: TagDocuments, out_root: Path) -> dict:
    tag_dir = out_root / docs.tag
    result: dict = {"split": split_of(docs.tag), "revisions": {}}
    for rev in docs.revisions:
        out_dir = tag_dir / rev
        if not (out_dir / EQUIPMENT_FILE).exists():
            continue
        ifc = out_dir / IFC_FILE
        issues = validate_ifc(ifc) if ifc.exists() else None
        result["revisions"][rev] = health(load_equipment(out_dir), issues)
    for delta_file in sorted(tag_dir.glob("delta_*.json")):
        delta = Delta.model_validate_json(delta_file.read_text(encoding="utf-8"))
        result[delta_file.stem] = delta_health(delta)
    return result


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 3) if values else None


def summarize(health_by_tag: dict, truth: list[dict]) -> dict:
    """Per split: mean of every health metric over TAG x rev, and truth accuracy over all rows."""
    out = {}
    for split in (*EVAL_SETS, "other"):
        entries = [
            h
            for t in health_by_tag.values()
            if t["split"] == split
            for h in t["revisions"].values()
        ]
        rows = [
            r
            for res in truth
            if split_of(res["tag"]) == split
            for entry in res["revisions"].values()
            for r in entry.get("rows", [])
        ]
        if not entries and not rows:
            continue
        metrics = {k: _mean([float(e[k]) for e in entries]) for k in entries[0]} if entries else {}
        if rows:
            metrics["truth_fields"] = len(rows)
            metrics["truth_accuracy"] = _mean([float(r["correct"]) for r in rows])
            metrics["truth_spurious"] = sum(r["spurious"] for r in rows)
        out[split] = metrics
    return out


def to_markdown(report: dict) -> str:
    meta = report["meta"]
    lines = [f"# Run {meta['run_id']}", "", f"git {meta['git_sha']} dirty={meta['dirty']}", ""]
    for split, metrics in report["summary"].items():
        lines.append(f"## {split}")
        lines += [f"- {k}: {v}" for k, v in metrics.items()]
        lines.append("")
    lines.append("## per TAG")
    for tag, h in report["health"].items():
        if "error" in h:
            lines.append(f"- **{tag}**: ERROR {h['error']}")
            continue
        for rev, m in h["revisions"].items():
            lines.append(
                f"- **{tag} {rev}** ({h['split']}): coverage {m['core_coverage']:.0%}, "
                f"defaults {m['core_defaults']}, multi-source {m['multi_source']:.0%}, "
                f"conflicts {m['conflicts']}, failed checks {m['failed_checks']}, "
                f"nozzles {m['nozzles']} ({m['nozzles_complete']:.0%} complete), "
                f"IFC {'ok' if m['ifc_built'] else 'none'}"
            )
    for res in report["truth"]:
        for rev, e in res["revisions"].items():
            if "rows" not in e:  # geometry vs the reference IFC only, no truth
                geometry = json.dumps(e["geometry"])
                lines.append(f"- reference IFC **{res['tag']} {rev}**: `{geometry}`")
                continue
            lines.append(
                f"- truth **{res['tag']} {rev}** ({e['labelled_by']}): accuracy {e['accuracy']:.0%}"
                f" over {e['fields']}, coverage {e['coverage']:.0%}, spurious {e['spurious']}"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="evaluation run on the TR vessels")
    parser.add_argument("--label", required=True, help="short name of what changed")
    parser.add_argument("--tags", nargs="*", help="default: every TR vessel")
    parser.add_argument("--reader", default="rules")
    parser.add_argument("--baseline", action="store_true", help="make this run the baseline")
    args = parser.parse_args(argv)

    all_docs = discover(VESSELS_DIR)
    tags = args.tags or sorted(all_docs)
    sha = _git("rev-parse", "--short", "HEAD")
    dirty = bool(_git("status", "--porcelain", "--untracked-files=no"))
    label = re.sub(r"[^A-Za-z0-9_-]+", "-", args.label)
    run_id = f"{datetime.now():%Y%m%d-%H%M%S}_{sha}{'-dirty' if dirty else ''}_{label}"
    run_dir = RUNS_DIR / run_id
    out_root = run_dir / "outputs"
    start = time.perf_counter()

    health_by_tag, truth, inputs = {}, [], {}
    for tag in tags:
        docs = all_docs.get(tag)
        if docs is None:
            print(f"TAG {tag!r} not in {VESSELS_DIR}")
            return 1
        inputs[tag] = _inputs(docs)
        try:
            run_tag(docs, docs.revisions, args.reader, out_root)
            health_by_tag[tag] = _tag_health(docs, out_root)
            scored = evaluate_tag(tag, docs, out_root)
            if scored["revisions"]:
                truth.append(scored)
        except Exception as err:  # one broken TAG must not hide the others' numbers
            health_by_tag[tag] = {"split": split_of(tag), "revisions": {}, "error": repr(err)}
            traceback.print_exc()

    meta = {
        "run_id": run_id,
        "label": args.label,
        "git_sha": sha,
        "dirty": dirty,
        "started": datetime.now().isoformat(timespec="seconds"),
        "seconds": round(time.perf_counter() - start, 1),
        "reader": args.reader,
        "tags": tags,
        "config": _config_snapshot(),
        "inputs": inputs,
    }
    report = {
        "meta": meta,
        "summary": summarize(health_by_tag, truth),
        "health": health_by_tag,
        "truth": truth,
    }
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    (run_dir / "report.json").write_text(
        json.dumps(report, indent=2, default=str, ensure_ascii=False), encoding="utf-8"
    )
    markdown = to_markdown(report)
    (run_dir / "report.md").write_text(markdown, encoding="utf-8")
    if args.baseline:
        BASELINE_FILE.write_text(run_id, encoding="utf-8")
    print(markdown)
    print(f"run: {run_dir}" + (" (baseline)" if args.baseline else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
