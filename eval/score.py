"""Score pipeline outputs: attributes vs truth, confidence calibration, geometry vs the reference
IFC, and the rev delta vs the true changes. This is the team's regression check.

Truth files: `data/<TAG>/truth/truth_<rev>.json` as {path: value} (hand-labelled for TR data,
generated for the synthetic sample). They stay in `data/`, out of git.

    uv run python -m eval.score
"""

from __future__ import annotations

import json
import math
import statistics
from pathlib import Path

from eval.reference import summarize
from ga2model.config import AGREE_ABS_MM, AGREE_REL, DATA_DIR, OUTPUTS_DIR
from ga2model.extract.units import normalize
from ga2model.ingest import discover
from ga2model.pipeline import EQUIPMENT_FILE, IFC_FILE, load_equipment
from ga2model.schema import Delta, Equipment, get_value

CALIBRATION_BINS = 5
REPORT_DIR = OUTPUTS_DIR / "eval"


def _matches(found, expected) -> bool:
    if isinstance(expected, int | float) and isinstance(found, int | float):
        return abs(found - expected) <= max(AGREE_ABS_MM, AGREE_REL * abs(expected))
    return normalize(str(found)) == normalize(str(expected))


def score_attributes(eq: Equipment, truth: dict) -> list[dict]:
    rows = []
    for path, expected in truth.items():
        value = get_value(eq, path)
        found = value.value if value is not None and value.known else None
        is_default = bool(value and value.sources and value.sources[0].method == "default")
        rows.append(
            {
                "path": path,
                "expected": expected,
                "found": found,
                "confidence": value.confidence if value is not None else 0.0,
                "correct": found is not None and _matches(found, expected),
                "missing": found is None or is_default,
                "method": value.sources[0].method if value and value.sources else None,
            }
        )
    return rows


def by_method(rows: list[dict]) -> dict[str, dict]:
    """Accuracy vs mean confidence per extraction method: what BASE_SCORE should be tuned to."""
    out = {}
    for method in sorted({r["method"] for r in rows if not r["missing"]}):
        members = [r for r in rows if r["method"] == method and not r["missing"]]
        out[method] = {
            "n": len(members),
            "accuracy": round(sum(r["correct"] for r in members) / len(members), 3),
            "mean_confidence": round(sum(r["confidence"] for r in members) / len(members), 3),
        }
    return out


def calibration(rows: list[dict]) -> dict:
    """Reliability bins, Brier score and expected calibration error over extracted fields."""
    scored = [r for r in rows if not r["missing"]]
    if not scored:
        return {"bins": [], "brier": None, "ece": None}
    bins = []
    for b in range(CALIBRATION_BINS):
        lo, hi = b / CALIBRATION_BINS, (b + 1) / CALIBRATION_BINS
        members = [
            r
            for r in scored
            if lo <= r["confidence"] < hi or (b == CALIBRATION_BINS - 1 and r["confidence"] == 1.0)
        ]
        if members:
            mean_conf = sum(r["confidence"] for r in members) / len(members)
            accuracy = sum(r["correct"] for r in members) / len(members)
            bins.append(
                {
                    "range": f"{lo:.1f}-{hi:.1f}",
                    "n": len(members),
                    "confidence": mean_conf,
                    "accuracy": accuracy,
                }
            )
    brier = sum((r["confidence"] - r["correct"]) ** 2 for r in scored) / len(scored)
    ece = sum(b["n"] * abs(b["confidence"] - b["accuracy"]) for b in bins) / len(scored)
    return {"bins": bins, "brier": round(brier, 4), "ece": round(ece, 4)}


def score_geometry(ours: Path, reference: Path) -> dict:
    mine, ref = summarize(ours), summarize(reference)

    def rel(a, b):
        if a is None or not b:
            return None
        return round(abs(a - b) / b * 100, 2)

    nozzle_errors = {}
    for name, centre in ref.nozzles.items():
        if name in mine.nozzles:
            nozzle_errors[name] = round(math.dist(centre, mine.nozzles[name]), 1)
    result = {
        "height_error_pct": rel(mine.height, ref.height),
        "width_error_pct": rel(mine.width, ref.width),
        "shell_diameter_error_pct": rel(mine.shell_diameter, ref.shell_diameter),
        "shell_length_error_pct": rel(mine.shell_length, ref.shell_length),
        "nozzles_matched": f"{len(nozzle_errors)}/{len(ref.nozzles)}",
        "nozzle_position_error_mm": nozzle_errors,
    }
    if not ref.nozzles and ref.nozzle_parts:
        result.update(_nozzle_part_errors(mine, ref))
    return result


def _nozzle_part_errors(mine, ref) -> dict:
    """Reference without nozzle names (fabrication detail): compare elevations only.

    Each nozzle's height above the model's lowest point is order-stable, so pairing the
    sorted elevations approximates the nozzle correspondence; azimuth cannot be compared
    until the reference 0-deg direction is recovered (#16)."""

    def heights(summary):
        base = summary.origin[2] if summary.origin else 0.0
        centres = list(summary.nozzles.values()) + list(summary.nozzle_parts)
        return sorted(c[2] - base for c in centres)

    mine_z, ref_z = heights(mine), heights(ref)
    pairs = [(abs(a - b), a, b) for a, b in zip(mine_z, ref_z, strict=False)]
    errors = sorted(e for e, _, _ in pairs)
    return {
        "ref_nozzle_parts": len(ref.nozzle_parts),
        "nozzle_elevation_error_mm": {
            "ours": len(mine_z),
            "ref": len(ref_z),
            "median": round(statistics.median(errors), 1) if errors else None,
            "max": round(max(errors), 1) if errors else None,
        },
    }


def true_changes(old: dict, new: dict) -> set[str]:
    marks_old = {p.split(".")[1] for p in old if p.startswith("nozzles.")}
    marks_new = {p.split(".")[1] for p in new if p.startswith("nozzles.")}
    changes = {f"nozzles.{m}" for m in marks_old ^ marks_new}
    for path, value in new.items():
        mark = path.split(".")[1] if path.startswith("nozzles.") else None
        if mark in marks_old ^ marks_new or path not in old:
            continue
        if not _matches(value, old[path]):
            changes.add(path)
    return changes


def score_delta(delta: Delta, old: dict, new: dict) -> dict:
    expected = true_changes(old, new)
    found = {c.path for c in delta.changes}
    hits = expected & found
    return {
        "precision": round(len(hits) / len(found), 3) if found else None,
        "recall": round(len(hits) / len(expected), 3) if expected else None,
        "missed": sorted(expected - found),
        "spurious": sorted(found - expected),
    }


def evaluate_tag(tag: str, docs, out_root: Path) -> dict:
    truth_dir = next(iter(docs.ga.values())).parent / "truth"
    result: dict = {"tag": tag, "revisions": {}}
    truths = {}
    for rev in docs.revisions:
        truth_file, out_dir = truth_dir / f"truth_{rev}.json", out_root / tag / rev
        if not truth_file.exists() or not (out_dir / EQUIPMENT_FILE).exists():
            continue
        truths[rev] = json.loads(truth_file.read_text())
        rows = score_attributes(load_equipment(out_dir), truths[rev])
        entry = {
            "accuracy": round(sum(r["correct"] for r in rows) / len(rows), 3),
            "coverage": round(sum(not r["missing"] for r in rows) / len(rows), 3),
            "calibration": calibration(rows),
            "by_method": by_method(rows),
            "wrong": [r for r in rows if not r["correct"] and not r["missing"]],
            "missing": [r["path"] for r in rows if r["missing"]],
        }
        if docs.reference_ifc and rev == docs.revisions[-1]:
            entry["geometry"] = score_geometry(out_dir / IFC_FILE, docs.reference_ifc)
        result["revisions"][rev] = entry
    if docs.reference_ifc and docs.revisions:
        last_rev, last_dir = docs.revisions[-1], out_root / tag / docs.revisions[-1]
        if (last_dir / IFC_FILE).exists() and last_rev not in result["revisions"]:
            result["revisions"][last_rev] = {
                "geometry": score_geometry(last_dir / IFC_FILE, docs.reference_ifc)
            }
    revs = [r for r in docs.revisions if r in truths]
    for old_rev, new_rev in zip(revs, revs[1:], strict=False):
        delta_file = out_root / tag / f"delta_{old_rev}_{new_rev}.json"
        if delta_file.exists():
            delta = Delta.model_validate_json(delta_file.read_text())
            result[f"delta_{old_rev}_{new_rev}"] = score_delta(
                delta, truths[old_rev], truths[new_rev]
            )
    return result


def to_markdown(results: list[dict]) -> str:
    lines = ["# Evaluation report", ""]
    for res in results:
        lines += [f"## {res['tag']}", ""]
        for rev, entry in res["revisions"].items():
            cal = entry.get("calibration")
            if cal:
                lines.append(
                    f"- **{rev}**: accuracy {entry['accuracy']:.0%}, "
                    f"coverage {entry['coverage']:.0%}, "
                    f"Brier {cal['brier']}, ECE {cal['ece']}"
                )
                for b in cal["bins"]:
                    lines.append(
                        f"  - conf {b['range']}: n={b['n']}, mean conf {b['confidence']:.2f}, "
                        f"accuracy {b['accuracy']:.0%}"
                    )
                for method, m in entry["by_method"].items():
                    lines.append(
                        f"  - method {method}: n={m['n']}, accuracy {m['accuracy']:.0%}, "
                        f"mean conf {m['mean_confidence']:.2f}"
                    )
                for w in entry["wrong"]:
                    lines.append(
                        f"  - wrong `{w['path']}`: found {w['found']} expected {w['expected']} "
                        f"(conf {w['confidence']})"
                    )
                if entry["missing"]:
                    lines.append(f"  - missing: {', '.join(entry['missing'])}")
            else:
                lines.append(f"- **{rev}**:")
            if "geometry" in entry:
                lines.append(f"  - geometry vs reference: `{json.dumps(entry['geometry'])}`")
        for key, value in res.items():
            if key.startswith("delta_"):
                lines.append(
                    f"- **{key}**: precision {value['precision']}, recall {value['recall']}, "
                    f"missed {value['missed']}, spurious {value['spurious']}"
                )
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    results = [
        evaluate_tag(tag, docs, OUTPUTS_DIR)
        for tag, docs in sorted(discover(DATA_DIR).items())
        if (OUTPUTS_DIR / tag).exists()
    ]
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "report.json").write_text(json.dumps(results, indent=2, default=str))
    report = to_markdown(results)
    (REPORT_DIR / "report.md").write_text(report)
    print(report)


if __name__ == "__main__":
    main()
