"""diffy: git-style versioning for the pipeline outputs, stdlib only.

diffy is the project's version controller (see docs/DIFFY.md). A *commit* is one revision of
one equipment as the pipeline produced it: the artefacts
(equipment.json, model.ifc, ...) hashed, the source documents, the draft/approved
status and a link to the previous commit. A *delta commit* is one revision pair: the
delta_*.json / .md / .ifc artefacts hashed, with both revision commits as parents.
Commits are append-only (log.jsonl per TAG); the artefact files themselves are stored
once per revision and never overwritten, so a commit hashes them rather than copying them.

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

from ga2model.extract.learned import rules_version
from ga2model.memory.wiki import Wiki
from ga2model.schema import Equipment

LOG_FILE = "log.jsonl"
TAGS_FILE = "tags.json"
EQUIPMENT_FILE = "equipment.json"
DELTA_FILE = "delta_{old}_{new}.json"
REPORT_GLOB = "report_{old}_{new}.*"


def file_hashes(folder: Path, pattern: str = "*") -> dict[str, str]:
    """sha256 of every artefact in the folder matching the pattern: the commit content."""
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.glob(pattern))
        if p.is_file()
    }


def _hash(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()[:12]


def read_log(tag_dir: Path) -> list[dict]:
    log_file = tag_dir / LOG_FILE
    if not log_file.exists():
        return []
    return [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines() if line]


def _append(tag_dir: Path, entry: dict) -> dict:
    tag_dir.mkdir(parents=True, exist_ok=True)
    with open(tag_dir / LOG_FILE, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def _commit_id(tag: str, rev: str, files: dict[str, str]) -> str:
    """The commit identity follows the equipment data, not the derived files.

    model.ifc is regenerated on every run (its OwnerHistory timestamp changes), while the
    same extraction produces the same equipment.json: identical data must map to the
    same commit, so only EQUIPMENT_FILE decides the identity."""
    return _hash(f"{tag}/{rev}:{files.get(EQUIPMENT_FILE, '')}")


def commit(tag_dir: Path, rev: str) -> dict | None:
    """Index one revision run as a commit; identical content re-commits the same entry."""
    files = file_hashes(tag_dir / rev) if (tag_dir / rev).is_dir() else {}
    if EQUIPMENT_FILE not in files:
        return None
    entry_id = _commit_id(tag_dir.name, rev, files)
    for entry in read_log(tag_dir):
        if entry["commit"] == entry_id:
            return entry
    log = read_log(tag_dir)
    eq = Equipment.model_validate_json((tag_dir / rev / EQUIPMENT_FILE).read_text(encoding="utf-8"))
    return _append(
        tag_dir,
        {
            "commit": entry_id,
            "tag": tag_dir.name,
            "revision": rev,
            "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
            "status": eq.status,
            "parent": log[-1]["commit"] if log else None,
            "documents": [{"kind": d.kind, "name": d.name, "pages": d.pages} for d in eq.documents],
            "files": files,
            # What engineers had taught the readers when this was produced (memory/wiki.py).
            "knowledge_version": Wiki().version(),
            # The learned extraction rules the readers had (extract/learned.py): file version.
            "rules_version": rules_version(),
        },
    )


def commit_decision(tag_dir: Path, rev: str, decision: dict) -> dict:
    """Record what an engineer confirmed in the viewer chat (their words, the cards and what
    became of them) as a commit on top of the revision. The revision commit written right after
    it, with the decision applied, has it as parent: that is how `why` finds it."""
    last = last_commit(tag_dir, rev)
    content = json.dumps(decision, sort_keys=True)
    return _append(
        tag_dir,
        {
            "commit": _hash(f"{tag_dir.name}/{rev}/decision:{content}"),
            "kind": "decision",
            "tag": tag_dir.name,
            "revision": rev,
            "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
            "parent": last["commit"] if last else None,
            **decision,
        },
    )


def commit_delta(tag_dir: Path, old_rev: str, new_rev: str) -> dict | None:
    """Index a delta run as a commit with both revision commits as parents."""
    files = delta_file_hashes(tag_dir, old_rev, new_rev)
    delta_json = DELTA_FILE.format(old=old_rev, new=new_rev)
    if delta_json not in files:
        return None
    # Identity follows the delta data: the json is deterministic, while the ifc and md
    # are derived from it (and regenerated per run).
    entry_id = _hash(f"{tag_dir.name}/delta:{old_rev}->{new_rev}:{files.get(delta_json)}")
    for entry in read_log(tag_dir):
        if entry["commit"] == entry_id:
            return entry
    parents = [
        entry["commit"]
        for rev in (old_rev, new_rev)
        if (entry := last_commit(tag_dir, rev)) is not None
    ]
    return _append(
        tag_dir,
        {
            "commit": entry_id,
            "kind": "delta",
            "tag": tag_dir.name,
            "from": old_rev,
            "to": new_rev,
            "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
            "parents": parents,
            "files": files,
        },
    )


def delta_glob(old_rev: str, new_rev: str) -> str:
    return f"delta_{old_rev}_{new_rev}.*"


def delta_file_hashes(tag_dir: Path, old_rev: str, new_rev: str) -> dict[str, str]:
    """Every artefact of one revision pair: the delta json/md/ifc and the change report."""
    patterns = (delta_glob(old_rev, new_rev), REPORT_GLOB.format(old=old_rev, new=new_rev))
    hashes = (file_hashes(tag_dir, pattern) for pattern in patterns)
    return {name: digest for batch in hashes for name, digest in batch.items()}


def last_commit(tag_dir: Path, rev: str) -> dict | None:
    return next(
        (e for e in reversed(read_log(tag_dir)) if e.get("revision") == rev and "kind" not in e),
        None,
    )


def last_delta(tag_dir: Path, old_rev: str, new_rev: str) -> dict | None:
    return next(
        (
            e
            for e in reversed(read_log(tag_dir))
            if e.get("kind") == "delta" and e.get("from") == old_rev and e.get("to") == new_rev
        ),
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
