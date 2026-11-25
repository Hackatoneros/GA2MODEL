"""Git-style versioning for the pipeline outputs, stdlib only.

A *commit* is one revision of one equipment as the pipeline produced it: the artefacts
(equipment.json, model.ifc, ...) hashed, the source documents, the draft/approved
status and a link to the previous commit. Commits are append-only (log.jsonl per TAG);
the artefact files themselves are stored once per revision and never overwritten, so a
commit hashes them rather than copying them.

    uv run python -m ga2model.versioning log SYNTH-V101
    uv run python -m ga2model.versioning status SYNTH-V101 rev2
    uv run python -m ga2model.versioning diff SYNTH-V101 rev1 rev2
    uv run python -m ga2model.versioning blame SYNTH-V101 rev2 shell.tangent_length
    uv run python -m ga2model.versioning tag SYNTH-V101 rev2 approved
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from ga2model.schema import Equipment

LOG_FILE = "log.jsonl"
TAGS_FILE = "tags.json"
EQUIPMENT_FILE = "equipment.json"


def file_hashes(rev_dir: Path) -> dict[str, str]:
    """sha256 of every artefact in the revision folder: the commit's content."""
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(rev_dir.iterdir())
        if p.is_file()
    }


def _commit_id(tag: str, rev: str, files: dict[str, str]) -> str:
    """The commit identity follows the equipment data, not the derived files.

    model.ifc is regenerated on every run (its OwnerHistory timestamp changes), while the
    same extraction produces the same equipment.json: identical data must map to the
    same commit, so only EQUIPMENT_FILE decides the identity."""
    return hashlib.sha256(
        f"{tag}/{rev}:{files.get(EQUIPMENT_FILE, '')}".encode()
    ).hexdigest()[:12]


def read_log(tag_dir: Path) -> list[dict]:
    log_file = tag_dir / LOG_FILE
    if not log_file.exists():
        return []
    return [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines() if line]


def commit(tag_dir: Path, rev: str) -> dict | None:
    """Index one revision run as a commit; identical content re-commits the same entry."""
    rev_dir = tag_dir / rev
    files = file_hashes(rev_dir) if rev_dir.is_dir() else {}
    if EQUIPMENT_FILE not in files:
        return None
    entry_id = _commit_id(tag_dir.name, rev, files)
    log = read_log(tag_dir)
    for entry in log:
        if entry["commit"] == entry_id:
            return entry
    eq = Equipment.model_validate_json((rev_dir / EQUIPMENT_FILE).read_text(encoding="utf-8"))
    entry = {
        "commit": entry_id,
        "tag": tag_dir.name,
        "revision": rev,
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "status": eq.status,
        "parent": log[-1]["commit"] if log else None,
        "documents": [{"kind": d.kind, "name": d.name, "pages": d.pages} for d in eq.documents],
        "files": files,
    }
    tag_dir.mkdir(parents=True, exist_ok=True)
    with open(tag_dir / LOG_FILE, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def last_commit(tag_dir: Path, rev: str) -> dict | None:
    return next(
        (e for e in reversed(read_log(tag_dir)) if e["revision"] == rev),
        None,
    )


def read_tags(tag_dir: Path) -> dict[str, str]:
    tags_file = tag_dir / TAGS_FILE
    return json.loads(tags_file.read_text(encoding="utf-8")) if tags_file.exists() else {}


def tag(tag_dir: Path, name: str, commit_id: str) -> dict[str, str]:
    """Point a tag (e.g. 'approved') at a commit. Tags never mutate the commits."""
    tags = read_tags(tag_dir)
    tags[name] = commit_id
    with open(tag_dir / TAGS_FILE, "w", encoding="utf-8") as handle:
        json.dump(tags, handle, indent=2)
    return tags
