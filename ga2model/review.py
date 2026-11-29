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
REVIEW_LOG_FILE = "review_log.jsonl"  # every decision in order, with the value as it stood before
# Values the geometry cannot do without: when missing they are queued for the engineer to fill.
REQUIRED = {"shell.inner_diameter": "mm", "shell.tangent_length": "mm"}
# A pump or compressor package is built from its base and shaft line instead (no defaults).
PACKAGE_FIELDS = ("length", "width", "height", "base_height", "shaft_height")
PACKAGE_REQUIRED = {f"package.{field}": "mm" for field in PACKAGE_FIELDS}
# Where a nozzle stands: on a vessel its elevation and angle, on a package X/Y/Z from its datum.
POSITION_FIELDS = ("elevation", "orientation")
PACKAGE_POSITION_FIELDS = ("x", "y", "z")
# Checks that send a value back to the engineer whatever its confidence: one they marked as
# wrong without knowing the right value, and one approved in an earlier revision that changed.
FLAG_CHECK = "flagged by engineer"
RECHECK_CHECK = "changed since reviewed in"
KEPT_CHECK = "reviewed in"  # "reviewed in rev1": a decision carried over to an unchanged value
ENGINEER_CHECKS = (FLAG_CHECK, RECHECK_CHECK)


def needs_engineer(value: Value) -> bool:
    return value.review == "draft" and any(c.startswith(ENGINEER_CHECKS) for c in value.checks)


def review_queue(eq: Equipment) -> list[str]:
    required = PACKAGE_REQUIRED if eq.mechanical else REQUIRED
    position = PACKAGE_POSITION_FIELDS if eq.mechanical else POSITION_FIELDS
    missing = [p for p in required if not (v := get_value(eq, p)) or not v.known]
    missing += [
        f"nozzles.{n.mark}.{field}"
        for n in eq.nozzles
        if n.state.value != "deleted" and n.kind.value != "surface_sensor"
        for field in ("size_dn", *position, "state")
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
    asked = [path for path, value in iter_values(eq) if needs_engineer(value)]
    return list(dict.fromkeys([*missing, *weak, *geometry, *asked]))


def reviewed_status(eq: Equipment, reopened: bool = False) -> Literal["DRAFT", "APPROVED"]:
    """APPROVED when no value is left as a draft. `reopened`: it was changed after its sign-off,
    so it is a draft again until someone signs the changed model."""
    if (
        reopened
        or review_queue(eq)
        or any(v.known and v.review == "draft" for _, v in iter_values(eq))
    ):
        return "DRAFT"
    return "APPROVED"


# The review record of a tag: the points where someone saved their progress with a comment and
# the sign-offs. Kept beside the revisions (one file per tag), so it never changes a revision.
RECORD_FILE = "review_record.json"
# A decision of these kinds after a sign-off means the signed model is no longer what was signed.
REOPENING = ("correct", "flag")


def load_record(tag_dir: Path) -> list[dict]:
    path = tag_dir / RECORD_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def add_record(
    tag_dir: Path, kind: Literal["progress", "signoff"], rev: str, by: str, **more
) -> dict:
    """Append a saved-progress point or a sign-off of one revision to the tag's record."""
    entry = {"kind": kind, "rev": rev, "by": by, "at": datetime.now(UTC).isoformat(), **more}
    record = [*load_record(tag_dir), entry]
    (tag_dir / RECORD_FILE).write_text(json.dumps(record, indent=2), encoding="utf-8")
    return entry


def last_signoff(tag_dir: Path, rev: str) -> dict | None:
    signoffs = [e for e in load_record(tag_dir) if e["kind"] == "signoff" and e["rev"] == rev]
    return signoffs[-1] if signoffs else None


def changed_after_signoff(rev_dir: Path, decisions: dict[str, dict]) -> bool:
    """Someone corrected a value or marked something as wrong after the revision was signed."""
    signoff = last_signoff(rev_dir.parent, rev_dir.name)
    return signoff is not None and any(
        d["action"] in REOPENING and d["at"] > signoff["at"] for d in decisions.values()
    )


def load_review(out_dir: Path) -> dict[str, dict]:
    path = out_dir / REVIEW_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def load_review_log(out_dir: Path) -> list[dict]:
    path = out_dir / REVIEW_LOG_FILE
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _log(out_dir: Path, entry: dict) -> None:
    with (out_dir / REVIEW_LOG_FILE).open("a", encoding="utf-8") as log:
        log.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _write_review(out_dir: Path, decisions: dict[str, dict]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / REVIEW_FILE).write_text(json.dumps(decisions, indent=2), encoding="utf-8")


def record_decision(
    out_dir: Path,
    path: str,
    action: str,
    value: str | float | None,
    by: str | None = None,
    note: str | None = None,
    signing: bool = False,
    before: dict | None = None,
) -> None:
    """Keep one decision per path in review.json, and every decision in the log. A note is kept
    beside the decision, never instead of it: `note` alone (action "note") leaves an earlier
    approval or correction as it was. `before` is the value as it stood (a `Value` dump): the log
    keeps it, and the decision that was in review.json, so the decision can be undone."""
    decisions = load_review(out_dir)
    previous = decisions.get(path, {})
    now = datetime.now(UTC).isoformat()
    if action == "note":
        entry = dict(previous) or {"action": "note", "value": None, "at": now}
        if by and entry["action"] == "note":
            entry["by"] = by
    else:
        entry = {"action": action, "value": value, "at": now}
        if "note" in previous:
            entry["note"] = previous["note"]
        if by:
            entry["by"] = by
    if signing:
        entry["signing"] = True  # approved by the sign-off, not one by one
    if action == "approve" and before is not None:
        # What was approved: replayed later, a different value (a directive retired since) is
        # not approved by this decision.
        entry["approved"] = {"value": before.get("value"), "unit": before.get("unit")}
    if note is not None:
        entry["note"] = note
    if not entry.get("note"):
        entry.pop("note", None)
    decisions[path] = entry
    _write_review(out_dir, decisions)
    logged = {"path": path, "action": action, "value": value, "at": now, "by": by, "note": note}
    _log(out_dir, {**logged, "signing": signing, "before": before, "replaced": previous or None})


def undo_decision(out_dir: Path, path: str, by: str | None = None) -> dict | None:
    """Take back the last decision on a path that is still standing. review.json returns to what
    it held before it; the log entry is returned so the caller can put its `before` value back.
    None when there is nothing in the log to undo (a decision older than the log)."""
    standing: list[dict] = []
    for entry in load_review_log(out_dir):
        if entry["path"] != path or entry["action"] == "note":
            continue
        if entry["action"] == "undo":
            if standing:
                standing.pop()
        else:
            standing.append(entry)
    if not standing:
        return None
    last = standing[-1]
    decisions = load_review(out_dir)
    if last["replaced"]:
        decisions[path] = last["replaced"]
    else:
        decisions.pop(path, None)
    _write_review(out_dir, decisions)
    now = datetime.now(UTC).isoformat()
    _log(out_dir, {"path": path, "action": "undo", "undid": last["action"], "at": now, "by": by})
    return last


def _flag(current: Value, decision: dict) -> Value:
    """Mark a value as wrong (or take the mark off): it goes back to draft and to the queue."""
    current.checks = [c for c in current.checks if not c.startswith(FLAG_CHECK)]
    if decision["action"] == "flag":
        note = decision.get("note")
        current.review = "draft"
        current.checks.append(f"{FLAG_CHECK}: {note}" if note else FLAG_CHECK)
    return current


def _reading(value: Value) -> str | None:
    """What the documents say for a value: the text of its first source that is not the engineer."""
    return next((s.raw_text for s in value.sources if s.method != "human"), None)


def inherit_review(eq: Equipment, previous: Equipment, decisions: dict[str, dict]) -> Equipment:
    """Carry the engineer's work from the previous revision. A value they approved or corrected
    there and that reads the same here keeps that decision; one that changed goes back to the
    queue saying so. Decisions taken in this revision (`decisions`) are left alone."""
    earlier = previous.revision or "the previous revision"
    for path, old in iter_values(previous):
        current = get_value(eq, path)
        if old.review == "draft" or path in decisions or current is None:
            continue
        if current.review != "draft" or not current.known:
            continue
        same_value = current.value == old.value and current.unit == old.unit
        same_reading = _reading(current) is not None and _reading(current) == _reading(old)
        if same_value:
            current.review = old.review
            current.checks = [*current.checks, f"{KEPT_CHECK} {earlier}"]
        elif old.review == "corrected" and same_reading:
            # The drawing says the same as when the engineer corrected it: the correction stands.
            human = [s for s in old.sources if s.method == "human"]
            current = current.model_copy(
                update={
                    "value": old.value,
                    "unit": old.unit,
                    "confidence": 1.0,
                    "review": "corrected",
                    "sources": [*human, *current.sources],
                    "checks": ["human correction", f"{KEPT_CHECK} {earlier}"],
                }
            )
        elif not any(c.startswith(RECHECK_CHECK) for c in current.checks):
            was = f"{old.value} {old.unit}" if old.unit else f"{old.value}"
            current.checks = [*current.checks, f"{RECHECK_CHECK} {earlier}: it was {was}"]
        set_value(eq, path, current)
    return eq


def _approved(path: str, decision: dict, log: list[dict]) -> dict | None:
    """The value an approval was given to: kept in the decision, or, for approvals saved before
    it was, in the log entry of that same decision. None when neither says (older than the log)."""
    if "approved" in decision:
        return decision["approved"]
    for entry in reversed(log):
        same = entry["path"] == path and entry["action"] == "approve"
        if same and entry["at"] == decision["at"] and entry.get("before") is not None:
            return {"value": entry["before"].get("value"), "unit": entry["before"].get("unit")}
    return None


def _stale(current: Value, approved: dict) -> Value:
    """An approval of another value: the value stays a draft and goes back to the engineer."""
    was = f"{approved['value']} {approved['unit']}" if approved["unit"] else f"{approved['value']}"
    current.review = "draft"
    check = f"{RECHECK_CHECK} this revision: approved as {was}"
    if check not in current.checks:
        current.checks = [*current.checks, check]
    return current


def apply_review(
    eq: Equipment, decisions: dict[str, dict], log: list[dict] | None = None
) -> Equipment:
    """Apply the engineer's decisions. An approval only approves the value it was given to
    (`approved`, or its log entry): replayed on another value it leaves that one a draft, queued,
    saying what was approved. An approval with no record of its value (older than the log)
    approves the current value, as before."""
    log = log or []
    for path, decision in decisions.items():
        if decision["action"] == "note":
            continue
        if decision["action"] in ("flag", "unflag"):
            # A mark on a whole object ("nozzles.B1") has no value: it lives in review.json only.
            if (flagged := get_value(eq, path)) is not None:
                set_value(eq, path, _flag(flagged, decision))
            continue
        current = get_value(eq, path) or Value()
        if decision["action"] == "approve":
            approved = _approved(path, decision, log)
            if approved is not None and (current.value, current.unit) != (
                approved["value"],
                approved["unit"],
            ):
                set_value(eq, path, _stale(current, approved))
                continue
            current.review = "approved"
            current.checks = [c for c in current.checks if not c.startswith(ENGINEER_CHECKS)]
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
                "unit": current.unit or (REQUIRED | PACKAGE_REQUIRED).get(path),
                "confidence": 1.0,
                "review": "corrected",
                "sources": [source, *(s for s in current.sources if s.method != "human")],
                "checks": ["human correction"],
            }
        )
        set_value(eq, path, corrected)
    eq.status = reviewed_status(eq)
    return eq
