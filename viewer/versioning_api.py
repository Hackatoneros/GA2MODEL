"""Version history for the viewer: the diffy commits, tags and a git-style line diff.

diffy stores hashes, not blobs: a commit's content is the revision folder on disk, so a diff
is always between two revisions that still exist there (rev1 vs rev2, or a delta's pair). A
re-run of the same revision overwrote its file, so its older content cannot be shown again.
"""

from __future__ import annotations

import difflib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ga2model.config import OUTPUTS_DIR
from ga2model.review import load_record, load_review, load_review_log
from ga2model.versioning import store

router = APIRouter(prefix="/api")
DIFF_FILE = "equipment.json"  # the only artefact worth a line diff: the rest is binary or derived
CONTEXT_LINES = 3
SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
TAG_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")  # tags are words, like git's


class TagRequest(BaseModel):
    name: str
    commit: str


def tag_dir(tag: str) -> Path:
    if not SAFE_NAME.match(tag):
        raise HTTPException(400, "bad tag")
    folder = (OUTPUTS_DIR / tag).resolve()
    if OUTPUTS_DIR.resolve() not in folder.parents or not folder.is_dir():
        raise HTTPException(404, f"no outputs for {tag}")
    return folder


def revision_file(folder: Path, rev: str, name: str) -> Path:
    if not SAFE_NAME.match(rev):
        raise HTTPException(400, "bad revision")
    path = (folder / rev / name).resolve()
    if folder not in path.parents or not path.is_file():
        raise HTTPException(404, f"{rev} has no {name}")
    return path


def _state(tag_dir: Path, rev: str) -> dict:
    entry = store.last_commit(tag_dir, rev)
    folder = tag_dir / rev
    current = store.file_hashes(folder) if folder.is_dir() else {}
    changed = (
        sorted(name for name, digest in entry["files"].items() if current.get(name) != digest)
        if entry
        else []
    )
    return {
        "commit": entry["commit"] if entry else None,
        "status": entry["status"] if entry else None,
        "clean": bool(entry) and not changed,
        "changed": changed,
    }


@router.get("/{tag}/versioning")
def history(tag: str) -> dict:
    """Commits newest first, the tags pointing at them and whether each revision is dirty."""
    folder = tag_dir(tag)
    log = store.read_log(folder)
    revisions = sorted({e["revision"] for e in log if e.get("revision")})
    return {
        "tag": tag,
        "commits": [{**entry, "artefacts": _artefacts(folder, entry)} for entry in reversed(log)],
        "tags": store.read_tags(folder),
        "revisions": {rev: _state(folder, rev) for rev in revisions},
    }


# Diary of a tag: decisions of the same kind taken close together by the same person are one
# event (a Validate or a sign-off writes many at once); the commits the viewer makes right
# after a decision belong to it; pipeline runs within RUN_GAP are one "the program read...".
GROUP_GAP = timedelta(seconds=3)
CONFIRM_GAP = timedelta(minutes=10)  # confirmations one after another read as one sitting
REBUILD_GAP = timedelta(seconds=90)
RUN_GAP = timedelta(minutes=2)


def _decisions(rev: Path) -> list[dict]:
    """Every decision taken in a revision: the log, plus what review.json holds from before the
    log existed (those only keep the last decision of each value)."""
    log = load_review_log(rev)
    first = log[0]["at"] if log else None
    older = [
        {**decision, "path": path}
        for path, decision in load_review(rev).items()
        if first is None or decision["at"] < first
    ]
    return [*older, *log]


def _decision_events(folder: Path) -> list[dict]:
    decisions = [
        {**decision, "rev": rev.name, "when": datetime.fromisoformat(decision["at"])}
        for rev in sorted(folder.iterdir())
        if rev.is_dir()
        for decision in _decisions(rev)
    ]
    events: list[dict] = []
    for d in sorted(decisions, key=lambda d: d["when"]):
        last = events[-1] if events else None
        signing = bool(d.get("signing"))
        same = last and (last["action"], last["by"], last["rev"], last["signing"]) == (
            d["action"],
            d.get("by"),
            d["rev"],
            signing,
        )
        gap = CONFIRM_GAP if d["action"] == "approve" else GROUP_GAP
        if same and d["when"] - last["end"] <= gap:
            last["end"] = d["when"]
        else:
            last = {
                "kind": "decision",
                "action": d["action"],
                "by": d.get("by"),
                "rev": d["rev"],
                "signing": signing,
                "start": d["when"],
                "end": d["when"],
                "values": [],
            }
            events.append(last)
        was = d.get("before") or {}
        last["values"].append(
            {
                "path": d["path"],
                "value": d.get("value"),
                "note": d.get("note"),
                "was": was.get("value"),
                "undid": d.get("undid"),
            }
        )
    return events


@router.get("/{tag}/activity")
def activity(tag: str) -> list[dict]:
    """What happened to this equipment, newest first, for people: who decided what and when,
    and when the program read the documents. Built from review.json and the commit log."""
    folder = tag_dir(tag)
    record = load_record(folder)
    signed = {e["rev"] for e in record if e["kind"] == "signoff"}
    decided = _decision_events(folder)
    commits = [
        {**entry, "when": datetime.fromisoformat(entry["timestamp"])}
        for entry in store.read_log(folder)
    ]
    runs: list[dict] = []
    # A commit made while or shortly after someone was deciding is the viewer rebuilding the
    # outputs, not the program reading the documents again.
    for entry in commits:
        entry["used"] = any(
            e["start"] - GROUP_GAP <= entry["when"] <= e["end"] + REBUILD_GAP for e in decided
        )
    # The approvals a sign-off wrote are told by its own line of the record.
    events = [e for e in decided if not (e["signing"] and e["rev"] in signed)]
    for entry in commits:
        if entry.get("used"):
            continue
        if not runs or entry["when"] - runs[-1]["end"] > RUN_GAP:
            runs.append({"kind": "run", "start": entry["when"], "revisions": [], "documents": []})
        run = runs[-1]
        run["end"] = entry["when"]
        if entry.get("kind") == "delta":
            run["compared"] = True
        elif entry.get("revision") and entry["revision"] not in run["revisions"]:
            run["revisions"].append(entry["revision"])
            run["documents"] += [d["name"] for d in entry.get("documents", [])]
    for run in runs:
        run["documents"] = sorted(set(run["documents"]))
    points = [
        {**e, "start": datetime.fromisoformat(e["at"]), "end": datetime.fromisoformat(e["at"])}
        for e in record
    ]
    ordered = sorted([*events, *runs, *points], key=lambda e: e["end"], reverse=True)
    return [{**e, "start": e["start"].isoformat(), "end": e["end"].isoformat()} for e in ordered]


def _artefacts(folder: Path, entry: dict) -> list[dict]:
    """The files a commit indexed, with their size and where to download them."""
    base = folder / entry["revision"] if entry.get("revision") else folder
    artefacts = []
    for name, digest in entry["files"].items():
        path = base / name
        exists = path.is_file()
        artefacts.append(
            {
                "name": name,
                "path": str(path.relative_to(folder)),
                "sha256": digest,
                "size": path.stat().st_size if exists else None,
                "exists": exists,
            }
        )
    return artefacts


@router.get("/{tag}/download")
def download(tag: str, path: str) -> FileResponse:
    """One artefact of the tag folder (`rev2/model.ifc`, `report_rev1_rev2.pdf`)."""
    folder = tag_dir(tag)
    candidate = (folder / path).resolve()
    if folder not in candidate.parents or not candidate.is_file():
        raise HTTPException(404, "no such artefact")
    return FileResponse(candidate, filename=candidate.name)


@router.post("/{tag}/versioning/tag")
def add_tag(tag: str, request: TagRequest) -> dict:
    """Point a tag (e.g. `approved`) at a commit; tags never rewrite the commits."""
    if not TAG_NAME.match(request.name):
        raise HTTPException(400, "tag names are lowercase words (a-z, 0-9, _, -)")
    folder = tag_dir(tag)
    entry = next((e for e in store.read_log(folder) if e["commit"] == request.commit), None)
    if entry is None:
        raise HTTPException(404, f"no commit {request.commit} for {tag}")
    # "approved" is a claim about the review: a version still in DRAFT cannot carry it.
    if request.name == "approved" and entry.get("status") == "DRAFT":
        raise HTTPException(400, "this version is still a DRAFT: finish its review first")
    return {
        "tag": tag,
        "name": request.name,
        "commit": request.commit,
        "tags": store.tag(folder, request.name, request.commit),
    }


def _is_value(node: dict) -> bool:
    return "value" in node and "unit" in node


def _walk(node, path: str, out: list[str]) -> None:
    """One line per extracted value: `nozzles.A1.elevation = 23090 mm`."""
    if isinstance(node, dict):
        if _is_value(node):
            value = "—" if node["value"] is None else node["value"]
            unit = node.get("unit") or ""
            out.append(f"{path} = {value} {unit}".rstrip())
            return
        for key, child in node.items():
            if isinstance(child, dict | list):
                _walk(child, f"{path}.{key}" if path else key, out)
        return
    if isinstance(node, list):
        for index, child in enumerate(node):
            if not isinstance(child, dict | list):
                continue
            name = child.get("mark") or child.get("position") if isinstance(child, dict) else None
            _walk(child, f"{path}.{name or index}", out)


def value_lines(path: Path) -> list[str]:
    lines: list[str] = []
    _walk(json.loads(path.read_text(encoding="utf-8")), "", lines)
    return sorted(lines)


def _diff(before: list[str], after: list[str], old: str, new: str, name: str, view: str) -> dict:
    raw = difflib.unified_diff(
        before,
        after,
        fromfile=f"{old}/{name}",
        tofile=f"{new}/{name}",
        n=CONTEXT_LINES,
        lineterm="",
    )
    lines = []
    for text in raw:
        if text.startswith(("--- ", "+++ ")):  # the file headers: the panel already names both
            continue
        lines.append({"kind": text[0], "text": text})
    return {
        "old": old,
        "new": new,
        "file": name,
        "view": view,
        "added": sum(1 for line in lines if line["kind"] == "+"),
        "removed": sum(1 for line in lines if line["kind"] == "-"),
        "lines": lines,
    }


@router.get("/{tag}/versioning/diff")
def line_diff(tag: str, old: str, new: str, file: str = DIFF_FILE, view: str = "values") -> dict:
    """Diff two revisions: one line per value by default, or the raw file line by line.

    The raw JSON repeats the document name and the region in every source, so a revision
    change rewrites almost every line; the value view is what the engineer reads."""
    if file != DIFF_FILE:
        raise HTTPException(400, f"only {DIFF_FILE} can be diffed line by line")
    if view not in {"values", "file"}:
        raise HTTPException(400, "view must be values or file")
    folder = tag_dir(tag)
    old_path = revision_file(folder, old, file)
    new_path = revision_file(folder, new, file)
    if view == "values":
        name = f"{file} (values)"
        return _diff(value_lines(old_path), value_lines(new_path), old, new, name, view)
    before = old_path.read_text(encoding="utf-8").splitlines()
    after = new_path.read_text(encoding="utf-8").splitlines()
    return _diff(before, after, old, new, file, view)
