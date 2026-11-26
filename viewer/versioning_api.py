"""Version history for the viewer: the diffy commits, tags and a git-style line diff.

diffy stores hashes, not blobs: a commit's content is the revision folder on disk, so a diff
is always between two revisions that still exist there (rev1 vs rev2, or a delta's pair). A
re-run of the same revision overwrote its file, so its older content cannot be shown again.
"""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException

from ga2model.config import OUTPUTS_DIR
from ga2model.versioning import store

router = APIRouter(prefix="/api")
DIFF_FILE = "equipment.json"  # the only artefact worth a line diff: the rest is binary or derived
CONTEXT_LINES = 3
SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")


def _tag_dir(tag: str) -> Path:
    if not SAFE_NAME.match(tag):
        raise HTTPException(400, "bad tag")
    folder = (OUTPUTS_DIR / tag).resolve()
    if OUTPUTS_DIR.resolve() not in folder.parents or not folder.is_dir():
        raise HTTPException(404, f"no outputs for {tag}")
    return folder


def _revision_file(tag_dir: Path, rev: str, name: str) -> Path:
    if not SAFE_NAME.match(rev):
        raise HTTPException(400, "bad revision")
    path = (tag_dir / rev / name).resolve()
    if tag_dir not in path.parents or not path.is_file():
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
    tag_dir = _tag_dir(tag)
    log = store.read_log(tag_dir)
    revisions = sorted({e["revision"] for e in log if e.get("revision")})
    return {
        "tag": tag,
        "commits": list(reversed(log)),
        "tags": store.read_tags(tag_dir),
        "revisions": {rev: _state(tag_dir, rev) for rev in revisions},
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
    tag_dir = _tag_dir(tag)
    old_path = _revision_file(tag_dir, old, file)
    new_path = _revision_file(tag_dir, new, file)
    if view == "values":
        name = f"{file} (values)"
        return _diff(value_lines(old_path), value_lines(new_path), old, new, name, view)
    before = old_path.read_text(encoding="utf-8").splitlines()
    after = new_path.read_text(encoding="utf-8").splitlines()
    return _diff(before, after, old, new, file, view)
