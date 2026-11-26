"""Human checkpoint: low-confidence values are queued; an engineer approves or corrects them.

Decisions live in `review.json` next to the outputs, so they survive re-running the pipeline.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from ga2model.config import REVIEW_THRESHOLD
from ga2model.schema import Equipment, Source, Value, get_value, iter_values, set_value

REVIEW_FILE = "review.json"
# Values the geometry cannot do without: when missing they are queued for the engineer to fill.
REQUIRED = {"shell.inner_diameter": "mm", "shell.tangent_length": "mm"}


def review_queue(eq: Equipment) -> list[str]:
    missing = [p for p in REQUIRED if not (v := get_value(eq, p)) or not v.known]
    missing += [
        f"nozzles.{n.mark}.{field}"
        for n in eq.nozzles
        if n.state.value != "deleted" and n.kind.value != "surface_sensor"
        for field in ("size_dn", "elevation", "orientation", "state")
        if not getattr(n, field).known
    ]
    weak = [
        path
        for path, value in iter_values(eq)
        if value.known and value.review == "draft" and value.confidence < REVIEW_THRESHOLD
    ]
    geometry = [
        f.path
        for f in eq.findings
        if f.message.startswith("geometry: ")
        and (value := get_value(eq, f.path)) is not None
        and value.review == "draft"
    ]
    return list(dict.fromkeys([*missing, *weak, *geometry]))


def reviewed_status(eq: Equipment) -> Literal["DRAFT", "APPROVED"]:
    if review_queue(eq) or any(v.known and v.review == "draft" for _, v in iter_values(eq)):
        return "DRAFT"
    return "APPROVED"


def load_review(out_dir: Path) -> dict[str, dict]:
    path = out_dir / REVIEW_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def record_decision(out_dir: Path, path: str, action: str, value: str | float | None) -> None:
    decisions = load_review(out_dir)
    decisions[path] = {"action": action, "value": value, "at": datetime.now(UTC).isoformat()}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / REVIEW_FILE).write_text(json.dumps(decisions, indent=2), encoding="utf-8")


def apply_review(eq: Equipment, decisions: dict[str, dict]) -> Equipment:
    for path, decision in decisions.items():
        current = get_value(eq, path) or Value()
        if decision["action"] == "approve":
            current.review = "approved"
            set_value(eq, path, current)
            continue
        new = decision["value"]
        if current.review == "corrected" and current.value == new:
            continue
        source = Source(document="(engineer)", raw_text=str(new), method="human")
        corrected = Value(
            **{
                **current.model_dump(),
                "value": new,
                "unit": current.unit or REQUIRED.get(path),
                "confidence": 1.0,
                "review": "corrected",
                "sources": [source, *(s for s in current.sources if s.method != "human")],
                "checks": ["human correction"],
            }
        )
        set_value(eq, path, corrected)
    eq.status = reviewed_status(eq)
    return eq
