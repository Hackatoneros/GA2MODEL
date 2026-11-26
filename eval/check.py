"""Check ingest + extraction on the real TR drawings yourself, after every change.

    uv run python -m eval.check                      # rules only: deterministic, free, ~20 s
    uv run python -m eval.check --save-baseline      # make this run the reference to compare to
    uv run python -m eval.check --reader auto        # the default pipeline setup (rules + model)

For every TAG with a hand-read answer key (`eval/answers/<TAG>/truth_<rev>.json`) it runs the
pipeline, scores each field (correct / wrong / missing) and saves the crop of the drawing the
value came from, so the number can be checked against the drawing by eye. It also records basic
ingest figures per drawing (words, segments, circles) and, against the saved baseline, lists
every field that got fixed, broke or changed value. Report: `outputs/check/check.md`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from eval.score import score_attributes
from eval.sets import ANSWERS_DIR
from ga2model.config import DATA_DIR, OUTPUTS_DIR
from ga2model.ingest import TagDocuments, discover, load_pages, render_evidence
from ga2model.pipeline import (
    extract_revision,
    load_equipment,
    publish,
    resolve_reader,
    verify_against_drawing,
)
from ga2model.schema import Equipment, get_value

TRUTH_DIR = ANSWERS_DIR
OUT_DIR = OUTPUTS_DIR / "check"
RESULTS_FILE = "results.json"
BASELINE_FILE = "baseline.json"
REPORT_FILE = "check.md"
MAX_EVIDENCE_PT = 400.0  # bigger source boxes are whole model tiles: no useful crop


def _status(row: dict) -> str:
    if row["missing"]:
        return "missing"
    return "ok" if row["correct"] else "WRONG"


def _documents(docs: TagDocuments) -> dict[str, Path]:
    files = [*docs.ga.values(), *docs.hdm_revisions.values(), docs.hdm, docs.vesor]
    return {p.name: p for p in files if p}


def _evidence(eq: Equipment, path: str, files: dict[str, Path], out: Path, key: str) -> str | None:
    """Save the crop the value was read from; return its path relative to the report."""
    value = get_value(eq, path)
    source = value.sources[0] if value and value.sources else None
    if source is None or source.bbox is None or source.page is None:
        return None
    if max(source.bbox[2] - source.bbox[0], source.bbox[3] - source.bbox[1]) > MAX_EVIDENCE_PT:
        return None
    pdf = files.get(source.document)
    if pdf is None:
        return None
    name = f"{key}_{path}.png"
    (out / "evidence").mkdir(parents=True, exist_ok=True)
    (out / "evidence" / name).write_bytes(render_evidence(pdf, source.page, source.bbox))
    return f"evidence/{name}"


def _ingest_figures(docs: TagDocuments, revision: str) -> dict:
    pages = load_pages(docs.ga[revision])
    return {
        "pages": len(pages),
        "words": sum(len(p.tokens) for p in pages),
        "segments": sum(len(p.segments) for p in pages),
        "circles": sum(len(p.circles) for p in pages),
    }


def run(data: Path, truth_dir: Path, reader: str, out: Path, verify: bool = False) -> dict:
    tags = discover(data)
    results: dict = {"reader": reader, "tags": {}}
    for truth_file in sorted(truth_dir.glob("*/truth_*.json")):
        tag, revision = truth_file.parent.name, truth_file.stem.removeprefix("truth_")
        docs = tags.get(tag)
        if docs is None or revision not in docs.ga:
            print(f"{tag} {revision}: no GA in {data}, skipped")
            continue
        readings: list = []
        eq = extract_revision(docs, revision, reader, readings)
        ifc_issues = publish(eq, out / tag / revision)
        if verify:  # step 5, the drawing check: measured against the answers like the rest
            checked = verify_against_drawing(
                docs, revision, eq, readings, out / tag / revision, None
            )
            ifc_issues = ifc_issues if checked is None else checked
            eq = load_equipment(out / tag / revision)
        files = _documents(docs)
        rows = []
        for row in score_attributes(eq, json.loads(truth_file.read_text())):
            value = get_value(eq, row["path"])
            source = value.sources[0] if value and value.sources else None
            rows.append(
                {
                    "path": row["path"],
                    "expected": row["expected"],
                    "found": row["found"],
                    "confidence": round(row["confidence"], 2),
                    "status": _status(row),
                    "from": source.raw_text if source else None,
                    "method": row["method"],
                    "evidence": _evidence(eq, row["path"], files, out, f"{tag}_{revision}"),
                }
            )
        results["tags"][f"{tag} {revision}"] = {
            "ifc": not ifc_issues or not ifc_issues[0].startswith("no IFC"),
            "ingest": _ingest_figures(docs, revision),
            "fields": rows,
        }
        ok = sum(r["status"] == "ok" for r in rows)
        print(f"{tag} {revision}: {ok}/{len(rows)} correct")
    return results


def _changes(now: dict, before: dict) -> list[str]:
    lines = []
    for key, entry in now["tags"].items():
        old = before["tags"].get(key)
        if old is None:
            lines.append(f"- {key}: new in this run")
            continue
        old_fields = {f["path"]: f for f in old["fields"]}
        for field in entry["fields"]:
            prev = old_fields.get(field["path"])
            if prev is None:
                continue
            if prev["status"] != field["status"]:
                mark = "FIXED" if field["status"] == "ok" else "BROKEN"
                lines.append(
                    f"- **{mark}** {key} `{field['path']}`: {prev['status']} ({prev['found']}) "
                    f"-> {field['status']} ({field['found']})"
                )
            elif prev["found"] != field["found"]:
                lines.append(
                    f"- changed {key} `{field['path']}`: {prev['found']} -> {field['found']}"
                )
        for name, value in entry["ingest"].items():
            old_value = old["ingest"].get(name)
            if old_value is not None and value < old_value:
                lines.append(f"- ingest {key}: {name} {old_value} -> {value} (fewer)")
    return lines or ["- no changes"]


def _cell(value) -> str:
    return "" if value is None else str(value).replace("|", "/")


def to_markdown(results: dict, before: dict | None) -> str:
    fields = [f for entry in results["tags"].values() for f in entry["fields"]]
    ok = sum(f["status"] == "ok" for f in fields)
    wrong = sum(f["status"] == "WRONG" for f in fields)
    lines = [
        "# Ingest + extraction check",
        "",
        f"Reader: `{results['reader']}`. **{ok}/{len(fields)} fields correct**, {wrong} wrong, "
        f"{len(fields) - ok - wrong} missing. Answer key: `eval/answers/` (hand-read).",
        "",
        "## Changes since the baseline",
        "",
        *(_changes(results, before) if before else ["- no baseline yet: run with --save-baseline"]),
        "",
        "## Per equipment",
    ]
    for key, entry in results["tags"].items():
        ing = entry["ingest"]
        lines += [
            "",
            f"### {key}: IFC {'yes' if entry['ifc'] else 'no'}",
            f"Ingest: {ing['pages']} page(s), {ing['words']} words, {ing['segments']} segments, "
            f"{ing['circles']} circles.",
            "",
            "| Field | Expected | Found | Conf. | Status | Read from | Evidence |",
            "|---|---|---|---|---|---|---|",
        ]
        for f in entry["fields"]:
            evidence = f"![]({f['evidence']})" if f["evidence"] else ""
            lines.append(
                f"| `{f['path']}` | {_cell(f['expected'])} | {_cell(f['found'])} | "
                f"{f['confidence']} | {f['status']} | {_cell(f['from'])} | {evidence} |"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check ingest + extraction on the TR drawings")
    parser.add_argument("--data", type=Path, default=DATA_DIR / "tr")
    parser.add_argument("--truth", type=Path, default=TRUTH_DIR)
    # Rules only by default: fast, free and deterministic, so a change in the report is a change
    # in the code. `auto` measures what the pipeline produces by default (rules + model).
    parser.add_argument("--reader", choices=("auto", "rules", "rules+local"), default="rules")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--verify", action="store_true", help="add the drawing check (model)")
    parser.add_argument("--save-baseline", action="store_true", help="compare future runs to this")
    args = parser.parse_args(argv)
    if not args.truth.exists():
        print(f"No answer key in {args.truth}: see AGENTS.md > Data")
        return 1
    results = run(args.data, args.truth, resolve_reader(args.reader), args.out, args.verify)
    baseline = args.out / BASELINE_FILE
    before = json.loads(baseline.read_text()) if baseline.exists() else None
    (args.out / RESULTS_FILE).write_text(json.dumps(results, indent=1))
    (args.out / REPORT_FILE).write_text(to_markdown(results, before), encoding="utf-8")
    if args.save_baseline:
        baseline.write_text(json.dumps(results, indent=1))
    print(f"report: {args.out / REPORT_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
