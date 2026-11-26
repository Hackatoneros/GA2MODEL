"""How much of each equipment was read from its documents rather than defaulted.

Needs no answer key, so it covers every TAG, including drawings nobody has hand-labelled: the
generalisation check that complements `eval.check` (accuracy on the labelled ones).

    uv run python -m eval.coverage                 # every TAG with outputs
    uv run python -m eval.coverage --save-baseline # compare later runs to this one
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ga2model.config import OUTPUTS_DIR
from ga2model.pipeline import EQUIPMENT_FILE, load_equipment
from ga2model.schema import Equipment, Value

NOZZLE_FIELDS = ("size_dn", "rating", "facing", "elevation", "orientation", "projection")
MAIN_FIELDS = ("shell.inner_diameter", "shell.tangent_length", "support.height")
PACKAGE_FIELDS = ("package.length", "package.width", "package.height")  # machine packages
SKIP_DIRS = {"cache", "eval", "check", "coverage"}
REPORT_DIR = OUTPUTS_DIR / "coverage"
BASELINE_FILE = "baseline.json"


def read(value: Value | None) -> bool:
    """A value taken from a document (not a default, not a placeholder)."""
    if value is None or value.value is None or not value.sources:
        return False
    return value.sources[0].method not in ("default",)


def _main_value(eq: Equipment, path: str) -> Value:
    group, field = path.split(".")
    return getattr(getattr(eq, group), field)


def measure(eq: Equipment) -> dict:
    nozzles = eq.nozzles
    fields = {f: (sum(read(getattr(n, f)) for n in nozzles), len(nozzles)) for f in NOZZLE_FIELDS}
    main = {p: read(_main_value(eq, p)) for p in (PACKAGE_FIELDS if eq.mechanical else MAIN_FIELDS)}
    known = sum(r for r, _ in fields.values()) + sum(main.values())
    total = sum(t for _, t in fields.values()) + len(main)
    return {
        "type": eq.equipment_type.value,
        "type_read": read(eq.equipment_type),
        "nozzles": len(nozzles),
        "fields": fields,
        "main": main,
        "coverage": round(known / total, 3) if total else 0.0,
    }


def collect(out_root: Path) -> dict[str, dict]:
    results = {}
    for tag_dir in sorted(p for p in out_root.iterdir() if p.is_dir()):
        if tag_dir.name in SKIP_DIRS:
            continue
        for rev_dir in sorted(p for p in tag_dir.iterdir() if (p / EQUIPMENT_FILE).exists()):
            results[f"{tag_dir.name} {rev_dir.name}"] = measure(load_equipment(rev_dir))
    return results


def to_markdown(results: dict[str, dict], before: dict[str, dict] | None) -> str:
    columns = ["Equipment", "Type", "Nozzles", *NOZZLE_FIELDS, "Main dims", "Coverage"]
    head = "| " + " | ".join(columns) + " |"
    lines = ["# Coverage: read from the documents, not defaulted", "", head]
    lines.append("|" + "---|" * (len(NOZZLE_FIELDS) + 5))
    for key, r in results.items():
        cells = [f"{k}/{n}" if n else "-" for k, n in r["fields"].values()]
        main = f"{sum(r['main'].values())}/{len(r['main'])}"
        change = ""
        if before and key in before:
            diff = r["coverage"] - before[key]["coverage"]
            change = f" ({diff:+.0%})" if abs(diff) >= 0.005 else ""
        typ = f"{r['type']}" + ("" if r["type_read"] else " (default)")
        lines.append(
            f"| {key} | {typ} | {r['nozzles']} | " + " | ".join(cells)
            + f" | {main} | {r['coverage']:.0%}{change} |"
        )  # fmt: skip
    mean = sum(r["coverage"] for r in results.values()) / max(1, len(results))
    lines += ["", f"Mean coverage: {mean:.1%}"]
    if before:
        old = sum(r["coverage"] for r in before.values()) / max(1, len(before))
        lines.append(f"Baseline mean: {old:.1%}")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=OUTPUTS_DIR)
    parser.add_argument("--save-baseline", action="store_true")
    args = parser.parse_args()
    results = collect(args.out)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    baseline = REPORT_DIR / BASELINE_FILE
    before = json.loads(baseline.read_text()) if baseline.exists() else None
    if args.save_baseline:
        baseline.write_text(json.dumps(results, indent=2))
    report = to_markdown(results, None if args.save_baseline else before)
    (REPORT_DIR / "coverage.md").write_text(report)
    print(report)


if __name__ == "__main__":
    main()
