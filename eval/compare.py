"""Put two evaluation runs side by side: did the change make the JSON better or worse?

    uv run python -m eval.compare [A] [B]       # default: baseline latest

A run is named by its folder in `outputs/eval/runs/`, any unique part of it, `latest` or
`baseline`. Prints (and saves into B's folder) the health metrics per split with the direction
of each change, the truth fields that flipped, and every core value that changed per TAG and
revision, so a change without truth can still be checked by eye against the PDF.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from eval.health import HIGHER_IS_BETTER, core_values
from eval.run import BASELINE_FILE, RUNS_DIR
from ga2model.pipeline import EQUIPMENT_FILE, load_equipment

EPSILON = 1e-9


def resolve_run(ref: str) -> Path:
    runs = sorted(p for p in RUNS_DIR.iterdir() if (p / "report.json").exists())
    if not runs:
        raise SystemExit(
            f"no runs in {RUNS_DIR}: start with `eval.run --label baseline --baseline`"
        )
    if ref == "latest":
        return runs[-1]
    if ref == "baseline":
        if not BASELINE_FILE.exists():
            raise SystemExit("no baseline yet: run `eval.run --label <name> --baseline`")
        ref = BASELINE_FILE.read_text(encoding="utf-8").strip()
    matches = [p for p in runs if ref in p.name]
    if len(matches) != 1:
        raise SystemExit(f"{ref!r} matches {len(matches)} runs: {[p.name for p in matches]}")
    return matches[0]


def _load(run: Path) -> dict:
    return json.loads((run / "report.json").read_text(encoding="utf-8"))


def _direction(metric: str, old, new) -> str:
    if old is None or new is None or abs(float(new) - float(old)) < EPSILON:
        return "="
    better = HIGHER_IS_BETTER.get(metric)
    if metric == "truth_accuracy":
        better = True
    elif metric == "truth_spurious":
        better = False
    if better is None:
        return "~"
    return "better" if (float(new) > float(old)) == better else "WORSE"


def _metric_order(metric: str) -> tuple[int, str]:
    order = ["truth_accuracy", "truth_spurious", "truth_fields", *HIGHER_IS_BETTER]
    return (order.index(metric) if metric in order else len(order), metric)


def compare_summary(a: dict, b: dict) -> list[str]:
    lines = []
    for split in sorted(set(a["summary"]) | set(b["summary"])):
        sa, sb = a["summary"].get(split, {}), b["summary"].get(split, {})
        lines += [f"### {split}", "", "| metric | A | B | |", "|---|---|---|---|"]
        for metric in sorted(set(sa) | set(sb), key=_metric_order):
            old, new = sa.get(metric), sb.get(metric)
            lines.append(f"| {metric} | {old} | {new} | {_direction(metric, old, new)} |")
        lines.append("")
    return lines


def compare_tags(a: dict, b: dict) -> list[str]:
    lines = []
    for tag in sorted(set(a["health"]) | set(b["health"])):
        ha, hb = a["health"].get(tag, {}), b["health"].get(tag, {})
        if "error" in hb and "error" not in ha:
            lines.append(f"- **{tag}**: WORSE, now fails: {hb['error']}")
        for rev in sorted(set(ha.get("revisions", {})) | set(hb.get("revisions", {}))):
            ma, mb = ha.get("revisions", {}).get(rev, {}), hb.get("revisions", {}).get(rev, {})
            moves = [
                f"{m} {ma.get(m)}->{mb.get(m)} ({d})"
                for m in HIGHER_IS_BETTER
                if (d := _direction(m, ma.get(m), mb.get(m))) not in ("=",)
            ]
            if moves:
                lines.append(f"- **{tag} {rev}**: " + "; ".join(moves))
    return lines or ["- no change in health metrics"]


def _truth_rows(report: dict) -> dict[tuple[str, str, str], dict]:
    return {
        (res["tag"], rev, row["path"]): row
        for res in report["truth"]
        for rev, entry in res["revisions"].items()
        for row in entry.get("rows", [])
    }


def compare_truth(a: dict, b: dict) -> list[str]:
    rows_a, rows_b = _truth_rows(a), _truth_rows(b)
    lines = []
    for key in sorted(set(rows_a) & set(rows_b)):
        old, new = rows_a[key], rows_b[key]
        if old["correct"] == new["correct"]:
            continue
        kind = "FIXED" if new["correct"] else "REGRESSED"
        tag, rev, path = key
        lines.append(
            f"- {kind} {tag} {rev} `{path}`: {old['found']} -> {new['found']} "
            f"(truth {new['expected']})"
        )
    if not rows_a or not rows_b:
        return ["- no truth in one of the runs"]
    return lines or ["- no truth field changed"]


def _fmt(value) -> str:
    return "-" if value is None else str(value)


def compare_values(run_a: Path, run_b: Path) -> list[str]:
    """Every core value that differs between the two runs' outputs."""
    lines = []
    out_a, out_b = run_a / "outputs", run_b / "outputs"
    for eq_file in sorted(out_b.glob(f"*/*/{EQUIPMENT_FILE}")):
        rel = eq_file.parent.relative_to(out_b)
        if not (out_a / rel / EQUIPMENT_FILE).exists():
            lines.append(f"- {rel}: only in B")
            continue
        va = core_values(load_equipment(out_a / rel))
        vb = core_values(load_equipment(eq_file.parent))
        for path in sorted(set(va) | set(vb)):
            old, new = va.get(path), vb.get(path)
            old_v, new_v = (v.value if v else None for v in (old, new))
            if old_v != new_v:
                lines.append(f"- {rel} `{path}`: {_fmt(old_v)} -> {_fmt(new_v)}")
    return lines or ["- no core value changed"]


def input_warnings(a: dict, b: dict) -> list[str]:
    ia, ib = a["meta"]["inputs"], b["meta"]["inputs"]
    out = []
    for tag in sorted(set(ia) & set(ib)):
        changed = [f for f in set(ia[tag]) | set(ib[tag]) if ia[tag].get(f) != ib[tag].get(f)]
        if changed:
            out.append(f"- {tag}: inputs differ ({', '.join(sorted(changed))})")
    only = sorted(set(ia) ^ set(ib))
    if only:
        out.append(f"- TAGs in only one run: {', '.join(only)}")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="compare two evaluation runs")
    parser.add_argument("a", nargs="?", default="baseline")
    parser.add_argument("b", nargs="?", default="latest")
    args = parser.parse_args(argv)
    run_a, run_b = resolve_run(args.a), resolve_run(args.b)
    a, b = _load(run_a), _load(run_b)
    lines = [f"# {run_a.name} (A) vs {run_b.name} (B)", ""]
    if warnings := input_warnings(a, b):
        lines += ["## Not like for like", *warnings, ""]
    lines += ["## Summary per split", "", *compare_summary(a, b)]
    lines += ["## Per TAG", *compare_tags(a, b), ""]
    lines += ["## Truth fields that flipped", *compare_truth(a, b), ""]
    lines += [
        "## Core values that changed (check these against the PDF)",
        *compare_values(run_a, run_b),
    ]
    text = "\n".join(lines) + "\n"
    (run_b / f"compare_vs_{run_a.name}.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
