"""Hand-label truth for a TR equipment through an Excel sheet pre-filled with our output.

    uv run python -m eval.label export <TAG> [--rev rev1] [--force]
    uv run python -m eval.label import <TAG> [--rev rev1]

Export writes `truth/label_<rev>.xlsx` next to the TAG's documents: one row per core field with
our value, its source page and raw text. Check every row against the PDF and set `status`:
  ok      our value is right
  fix     the right value is in `true_value` (also for rows you add, e.g. a missed nozzle)
  absent  the field is not in the documents (outputting a value there counts as spurious)
  unsure  leave it out of the score
Rows without status are not counted. For rev2, `true_value` is pre-filled with the rev1 truth,
so labelling it is checking what changed. Import writes `truth/truth_<rev>.json`.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from eval.sets import TR_DIR, truth_dir
from ga2model.config import OUTPUTS_DIR
from ga2model.ingest import TagDocuments, discover
from ga2model.pipeline import EQUIPMENT_FILE, load_equipment
from ga2model.schema import Equipment, Value
from ga2model.schema.paths import iter_values

STATUSES = ("ok", "fix", "absent", "unsure")
CORE_GROUPS = ("tag", "equipment_type", "shell.", "support.kind", "support.height", "design.")
CORE_GROUPS += ("weights.",)
HEAD_FIELDS = ("kind",)
NOZZLE_FIELDS = ("size_dn", "rating", "facing", "service", "elevation", "orientation")
NUMERIC_UNITS = {"mm", "deg", "kg", "barg", "degC", "DN"}
COLUMNS = (
    "path",
    "unit",
    "our_value",
    "confidence",
    "method",
    "document",
    "page",
    "raw_text",
    "rev1_truth",
    "true_value",
    "status",
    "note",
)
STATUS_COL = COLUMNS.index("status") + 1
HEADER_FILL = PatternFill("solid", fgColor="DDDDDD")
LABEL_FILL = PatternFill("solid", fgColor="FFF2CC")
META_KEYS = ("labelled_by", "checked_by", "nozzles_complete", "date")


def is_core(path: str) -> bool:
    parts = path.split(".")
    if parts[0] == "heads":
        return parts[-1] in HEAD_FIELDS
    if parts[0] == "nozzles":
        return parts[-1] in NOZZLE_FIELDS
    return path.startswith(CORE_GROUPS)


def core_values(eq: Equipment) -> dict[str, Value]:
    values = {p: v for p, v in iter_values(eq) if is_core(p)}
    for position in ("top", "bottom"):
        values.setdefault(f"heads.{position}.kind", Value())
    return values


def label_path(docs: TagDocuments, rev: str, kind: str) -> Path:
    suffix = "xlsx" if kind == "label" else "json"
    return truth_dir(docs.ga[rev]) / f"{kind}_{rev}.{suffix}"


def load_truth(docs: TagDocuments, rev: str) -> dict | None:
    path = label_path(docs, rev, "truth")
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _sort_key(path: str) -> tuple:
    parts = path.split(".")
    if parts[0] != "nozzles":
        return (0, path)
    return (1, len(parts[1]), parts[1], NOZZLE_FIELDS.index(parts[2]))


def _row(path: str, value: Value | None, rev1_truth: dict | None) -> list:
    source = value.sources[0] if value and value.sources else None
    known = value is not None and value.known
    previous = (rev1_truth or {}).get(path, "")
    return [
        path,
        value.unit if value else None,
        value.value if known else None,
        value.confidence if known else None,
        source.method if source else None,
        source.document if source else None,
        source.page if source else None,
        source.raw_text if source else None,
        "(absent)" if previous is None else previous,
        None if previous in ("", None) else previous,
        None,
        None,
    ]


def export(docs: TagDocuments, rev: str, out_root: Path, force: bool) -> Path:
    out_dir = out_root / docs.tag / rev
    if not (out_dir / EQUIPMENT_FILE).exists():
        raise SystemExit(f"no output in {out_dir}: run the pipeline on {docs.tag} first")
    target = label_path(docs, rev, "label")
    if target.exists() and not force:
        raise SystemExit(f"{target} exists (it may hold your labels): use --force to overwrite")
    values = core_values(load_equipment(out_dir))
    rev1_truth = None
    if rev != docs.revisions[0]:
        rev1_truth = load_truth(docs, docs.revisions[docs.revisions.index(rev) - 1])
        for path in rev1_truth or {}:
            if not path.startswith("_"):
                values.setdefault(path, None)

    wb = Workbook()
    ws = wb.active
    ws.title = "fields"
    ws.append(list(COLUMNS))
    for cell in ws[1]:
        cell.font, cell.fill = Font(bold=True), HEADER_FILL
    for path in sorted(values, key=_sort_key):
        ws.append(_row(path, values[path], rev1_truth))
    for row in ws.iter_rows(min_row=2, min_col=STATUS_COL - 1, max_col=STATUS_COL):
        for cell in row:
            cell.fill = LABEL_FILL
    rule = DataValidation(type="list", formula1=f'"{",".join(STATUSES)}"', allow_blank=True)
    ws.add_data_validation(rule)
    rule.add(f"K2:K{ws.max_row + 200}")
    ws.freeze_panes = "B2"
    for col, width in zip("ABCDEFGHIJKL", (26, 6, 24, 9, 9, 24, 5, 30, 18, 18, 8, 30), strict=True):
        ws.column_dimensions[col].width = width

    info = wb.create_sheet("info")
    info.append(["tag", docs.tag])
    info.append(["revision", rev])
    for key in META_KEYS:
        info.append([key, date.today().isoformat() if key == "date" else None])
    info.append([])
    for line in (__doc__ or "").strip().splitlines()[6:]:
        info.append([line])
    info.column_dimensions["A"].width = 20
    target.parent.mkdir(parents=True, exist_ok=True)
    wb.save(target)
    return target


def _coerce(path: str, unit: str | None, raw):
    if raw is None or raw == "":
        return None
    if unit in NUMERIC_UNITS or path.endswith(("elevation", "orientation", "size_dn")):
        try:
            return float(str(raw).replace(",", "."))
        except ValueError as err:
            raise SystemExit(f"{path}: {raw!r} is not a number") from err
    return str(raw).strip()


def import_sheet(docs: TagDocuments, rev: str) -> tuple[Path, dict[str, int]]:
    source = label_path(docs, rev, "label")
    if not source.exists():
        raise SystemExit(f"no label sheet {source}: run `eval.label export {docs.tag}` first")
    wb = load_workbook(source, data_only=True)
    truth: dict = {}
    counts = dict.fromkeys((*STATUSES, "unlabelled"), 0)
    for row in wb["fields"].iter_rows(min_row=2, values_only=True):
        record = dict(zip(COLUMNS, row, strict=False))
        path, status = record["path"], (record["status"] or "").strip().lower()
        if not path:
            continue
        if status not in STATUSES:
            counts["unlabelled"] += 1
            continue
        counts[status] += 1
        if status == "ok":
            if record["our_value"] is None:
                raise SystemExit(f"{path}: status ok but we have no value (use fix or absent)")
            truth[path] = _coerce(path, record["unit"], record["our_value"])
        elif status == "fix":
            if record["true_value"] in (None, ""):
                raise SystemExit(f"{path}: status fix needs true_value")
            truth[path] = _coerce(path, record["unit"], record["true_value"])
        elif status == "absent":
            truth[path] = None
    meta = {row[0]: row[1] for row in wb["info"].iter_rows(values_only=True) if row and row[0]}
    truth["_meta"] = {key: meta.get(key) for key in META_KEYS} | {"counts": counts}
    target = label_path(docs, rev, "truth")
    target.write_text(json.dumps(truth, indent=2, ensure_ascii=False), encoding="utf-8")
    return target, counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="label TR truth through Excel")
    parser.add_argument("action", choices=("export", "import"))
    parser.add_argument("tag")
    parser.add_argument("--rev", default="all")
    parser.add_argument("--data", type=Path, default=TR_DIR)
    parser.add_argument("--out", type=Path, default=OUTPUTS_DIR / "tr")
    parser.add_argument("--force", action="store_true", help="overwrite an existing sheet")
    args = parser.parse_args(argv)
    docs = discover(args.data).get(args.tag)
    if docs is None:
        print(f"TAG {args.tag!r} not found in {args.data}")
        return 1
    revisions = docs.revisions if args.rev == "all" else [args.rev]
    for rev in revisions:
        if args.action == "export":
            print(f"{docs.tag} {rev}: {export(docs, rev, args.out, args.force)}")
        else:
            target, counts = import_sheet(docs, rev)
            print(f"{docs.tag} {rev}: {target} {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
