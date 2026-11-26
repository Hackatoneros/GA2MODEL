"""Read-only views for the demo: the stored eval scoreboard and a value's provenance.

Both read files the pipeline already wrote (outputs/eval/report.json, <rev>/trace.jsonl);
nothing here recomputes or rewrites an output.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException

from ga2model.config import OUTPUTS_DIR, REPO_ROOT
from viewer.versioning_api import tag_dir

router = APIRouter(prefix="/api")
TRACE_FILE = "trace.jsonl"
SAFE_PATH = re.compile(r"^[A-Za-z0-9._-]+$")


def _report_path() -> Path | None:
    """The newest report an `eval.score` run left behind, wherever the outputs went."""
    candidates = [
        OUTPUTS_DIR / "eval" / "report.json",
        REPO_ROOT / "outputs" / "eval" / "report.json",
        *sorted(REPO_ROOT.glob("outputs/*/eval/report.json")),
    ]
    existing = [path for path in candidates if path.is_file()]
    return max(existing, key=lambda path: path.stat().st_mtime) if existing else None


@router.get("/score")
def score() -> dict:
    """The stored eval report: accuracy, calibration, geometry and delta scores per tag."""
    path = _report_path()
    if path is None:
        raise HTTPException(404, "no eval report: run `uv run python -m eval.score`")
    try:
        shown = str(path.relative_to(REPO_ROOT))
    except ValueError:
        shown = str(path)
    stat = path.stat()
    return {
        "source": shown,
        "updated": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(timespec="seconds"),
        "tags": json.loads(path.read_text(encoding="utf-8")),
    }


@router.get("/{tag}/{rev}/trace")
def trace(tag: str, rev: str, path: str) -> dict:
    """Every candidate read for one field, the one that won and what the others scored."""
    if not SAFE_PATH.match(rev):
        raise HTTPException(400, "bad revision")
    folder = tag_dir(tag)
    trace_file = folder / rev / TRACE_FILE
    if not trace_file.is_file():
        raise HTTPException(404, f"{rev} has no {TRACE_FILE}")
    record = None
    for line in trace_file.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        candidate = json.loads(line)
        if candidate.get("path") == path:
            record = candidate
            break
    if record is None:
        raise HTTPException(404, f"no trace for {path} in {rev}")
    return {"tag": tag, "rev": rev, **record}
