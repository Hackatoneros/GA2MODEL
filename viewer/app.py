"""Viewer + human checkpoint.

    uv run uvicorn viewer.app:app --port 8000

Serves the pipeline outputs: equipment JSON, the IFC tessellated by IfcOpenShell (so what you see
is the IFC itself), evidence crops of the source drawings, the review queue and the deltas.
Approving or correcting a value regenerates the JSON, the IFC and the deltas.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

import pymupdf
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ga2model.config import DATA_DIR, OUTPUTS_DIR
from ga2model.extract.reconcile import refresh_derived
from ga2model.geometry import build_parts
from ga2model.ifc.mesh import tessellate
from ga2model.ingest import discover, render_evidence
from ga2model.memory import postmortem
from ga2model.pipeline import EQUIPMENT_FILE, IFC_FILE, load_equipment, publish, write_delta
from ga2model.review import (
    add_record,
    changed_after_signoff,
    last_signoff,
    load_record,
    load_review,
    record_decision,
    review_queue,
    undo_decision,
)
from ga2model.schema import Delta, Value, get_value, iter_values, set_value
from ga2model.versioning import commit
from viewer.chat_api import router as chat_router
from viewer.home_api import router as home_router
from viewer.insight_api import router as insight_router
from viewer.versioning_api import router as versioning_router

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="GA2MODEL viewer")
app.include_router(chat_router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(versioning_router)
app.include_router(insight_router)
app.include_router(home_router)


@app.get("/api/postmortem")
def postmortem_report() -> dict:
    """What the post-mortem learnt from the engineers' decisions so far."""
    path = OUTPUTS_DIR / postmortem.REPORT_DIR / "report.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


ACTIONS = ("approve", "correct", "flag", "unflag", "note", "undo")


class Decision(BaseModel):
    path: str
    action: str  # one of ACTIONS
    value: str | None = None
    by: str | None = None  # who decides, as typed in the viewer
    note: str | None = None  # free text kept with the decision ("check with the vendor")


def _rev_dir(tag: str, rev: str) -> Path:
    out = (OUTPUTS_DIR / tag / rev).resolve()
    if OUTPUTS_DIR.resolve() not in out.parents or not (out / EQUIPMENT_FILE).exists():
        raise HTTPException(404, f"no outputs for {tag} {rev}")
    return out


def _revisions(tag_dir: Path) -> list[str]:
    return sorted(p.name for p in tag_dir.iterdir() if (p / EQUIPMENT_FILE).exists())


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/score")
def score_page() -> FileResponse:
    return FileResponse(STATIC / "score.html")


@app.get("/api/tags")
def tags() -> list[dict]:
    if not OUTPUTS_DIR.exists():
        return []
    out = []
    for d in sorted(OUTPUTS_DIR.iterdir()):
        if not d.is_dir() or not (revisions := _revisions(d)):
            continue
        latest = d / revisions[-1] / EQUIPMENT_FILE
        out.append(
            {"tag": d.name, "revisions": revisions, **_summary(latest, latest.stat().st_mtime)}
        )
    return out


@lru_cache(maxsize=64)
def _summary(path: Path, mtime: float) -> dict:
    """What the picker shows of an equipment, from its latest revision: kind, status, queue."""
    eq = load_equipment(path.parent)
    return {"type": eq.equipment_type.value, "status": eq.status, "pending": len(review_queue(eq))}


@app.get("/api/{tag}/{rev}/equipment")
def equipment(tag: str, rev: str) -> dict:
    out = _rev_dir(tag, rev)
    eq = load_equipment(out)
    decisions = load_review(out)
    signoff = last_signoff(out.parent, rev)
    return {
        "equipment": eq.model_dump(),
        "queue": review_queue(eq),
        "decisions": decisions,
        # Who closed the review and when; `reopened` when it was changed after that.
        "signed": signoff if eq.status == "APPROVED" else None,
        "reopened": signoff if changed_after_signoff(out, decisions) else None,
        "record": [e for e in load_record(out.parent) if e["rev"] == rev],
    }


@lru_cache(maxsize=16)
def _meshes(ifc_path: str, mtime: float) -> list[dict]:
    return [m.__dict__ for m in tessellate(Path(ifc_path))]


@app.get("/api/{tag}/{rev}/meshes")
def meshes(tag: str, rev: str) -> list[dict]:
    out = _rev_dir(tag, rev)
    ifc_path = out / IFC_FILE
    if not ifc_path.exists():
        return []  # main dimensions still missing: nothing to draw until they are reviewed
    paths_by_part = {p.name: p.paths for p in build_parts(load_equipment(out))}
    return [
        {**mesh, "paths": paths_by_part.get(mesh["name"], [])}
        for mesh in _meshes(str(ifc_path), ifc_path.stat().st_mtime)
    ]


@app.get("/api/{tag}/{rev}/model.ifc")
def model_ifc(tag: str, rev: str) -> FileResponse:
    return FileResponse(_rev_dir(tag, rev) / IFC_FILE, filename=f"{tag}_{rev}.ifc")


@app.get("/api/{tag}/deltas")
def deltas(tag: str) -> list[dict]:
    tag_dir = OUTPUTS_DIR / tag
    files = sorted(tag_dir.glob("delta_*.json")) if tag_dir.exists() else []
    return [Delta.model_validate_json(f.read_text(encoding="utf-8")).model_dump() for f in files]


def _document(tag: str, doc: str) -> Path:
    """A source document of `tag`, by file name: only those, never an arbitrary path."""
    docs = discover(DATA_DIR).get(tag)
    if docs is None:
        raise HTTPException(404, f"unknown tag {tag}")
    known = {
        p.name: p
        for p in [
            *docs.ga.values(),
            *docs.hdm_revisions.values(),
            docs.hdm,
            docs.vesor,
            docs.structure,
        ]
        if p
    }
    if doc not in known:
        raise HTTPException(404, f"{doc} is not a document of {tag}")
    return known[doc]


@app.get("/api/evidence")
def evidence(tag: str, doc: str, page: int, bbox: str) -> Response:
    path = _document(tag, doc)
    box = tuple(float(v) for v in bbox.split(","))
    if len(box) != 4:
        raise HTTPException(400, "bbox must be x0,y0,x1,y1")
    return Response(render_evidence(path, page, box), media_type="image/png")


DRAWING_DPI = 100  # app.js draws the boxes at DRAWING_DPI / 72 pixels per PDF point


@lru_cache(maxsize=16)
def _page_png(path: Path, mtime: float, number: int) -> bytes:
    with pymupdf.open(path) as source:
        # Images (scans, photos): render through a PDF copy, as render_evidence does.
        doc = source if source.is_pdf else pymupdf.open("pdf", source.convert_to_pdf())
        if not 1 <= number <= len(doc):
            raise HTTPException(404, f"{path.name} has no page {number}")
        return doc[number - 1].get_pixmap(dpi=DRAWING_DPI).tobytes("png")


@app.get("/api/drawing")
def drawing(tag: str, doc: str, page: int) -> Response:
    """A whole page of a source drawing: the viewer marks on it where each value was read."""
    path = _document(tag, doc)
    return Response(
        _page_png(path, path.stat().st_mtime, page),
        media_type="image/png",
        headers={"Cache-Control": "max-age=3600"},
    )


# What a field takes is decided by the field, not by what it holds now: an empty elevation is
# still a number. Keyed by the last part of the path; mirrored in viewer/static/app.js.
NUMBER_FIELDS = frozenset(
    {
        *("size_dn", "elevation", "orientation", "projection", "offset", "wall_thickness"),
        *("inner_diameter", "thickness", "tangent_length", "depth", "height", "spacing"),
        *("length", "width", "base_height", "pressure", "temperature", "corrosion_allowance"),
        *("empty", "operating", "test", "full"),
        *("machine_axis", "machine_length", "dbse", "driver_length"),
    }
)
SIGNED_FIELDS = frozenset({"elevation", "temperature", "pressure"})  # may be below zero
ANGLE_FIELDS = frozenset({"orientation"})
FULL_TURN_DEG = 360.0
NUMBER_TEXT = re.compile(r"[+-]?\d+(?:[.,]\d+)?")  # 1250, 12.5 or 12,5: no units, no nan/inf


def _coerce(path: str, current, text: str | None):
    """A number field only takes a number, within what the field can be; the rest stay text."""
    field = path.rsplit(".", 1)[-1]
    holds_number = current is not None and isinstance(current.value, int | float)
    if text is None or not (field in NUMBER_FIELDS or holds_number):
        return text
    text = text.strip()
    if not NUMBER_TEXT.fullmatch(text):
        raise HTTPException(400, f"{text!r} is not a number: type only the number, like 12.5")
    number = float(text.replace(",", "."))
    if field in ANGLE_FIELDS and not 0 <= number <= FULL_TURN_DEG:
        raise HTTPException(400, f"{text} is not an angle: it goes from 0 to 360")
    if field in NUMBER_FIELDS - SIGNED_FIELDS - ANGLE_FIELDS and number < 0:
        raise HTTPException(400, f"{text} is below zero: this value cannot be negative")
    return number


def _docs(tag: str):
    docs = discover(DATA_DIR).get(tag)
    if docs is None:
        raise HTTPException(404, f"no source documents for {tag}")
    return docs


def _regenerate(tag: str, rev: str, out: Path, eq, docs) -> dict:
    """Publish this revision with its decisions, the later ones against it, and every delta."""
    revs = _revisions(out.parent)
    index = revs.index(rev)
    previous = load_equipment(out.parent / revs[index - 1]) if index else None
    publish(eq, out, previous)
    commit(out.parent, rev)
    previous = load_equipment(out)
    for following in revs[index + 1 :]:
        directory = out.parent / following
        publish(load_equipment(directory), directory, previous)
        commit(out.parent, following)
        previous = load_equipment(directory)
    for old_rev, new_rev in zip(revs, revs[1:], strict=False):
        write_delta(out.parent, old_rev, new_rev, docs)
    return equipment(tag, rev)


@app.post("/api/{tag}/{rev}/review")
def review(tag: str, rev: str, decision: Decision) -> dict:
    out = _rev_dir(tag, rev)
    eq = load_equipment(out)
    if decision.action not in ACTIONS:
        raise HTTPException(400, f"action must be one of {', '.join(ACTIONS)}")
    docs = _docs(tag)
    if decision.action == "undo":
        return _regenerate(tag, rev, out, _undo(out, eq, decision), docs)
    decides = decision.action in ("approve", "correct")
    current = get_value(eq, decision.path)
    value = _coerce(decision.path, current, decision.value) if decides else None
    record_decision(
        out,
        decision.path,
        decision.action,
        value,
        decision.by,
        decision.note,
        before=_dump(current),
    )
    if decides:
        postmortem.trigger(OUTPUTS_DIR)  # learns from the decision in the background
    return _regenerate(tag, rev, out, eq, docs)


def _dump(value: Value | None) -> dict | None:
    return value.model_dump() if value is not None else None


def _undo(out: Path, eq, decision: Decision):
    """Take the last decision on a value back and put the value as it stood before it."""
    undone = undo_decision(out, decision.path, decision.by)
    if undone is None:
        raise HTTPException(400, "nothing to undo here: this decision is older than the record")
    if undone["before"] is not None:
        set_value(eq, decision.path, Value.model_validate(undone["before"]))
    # A correction may have moved values calculated from it: work them out again.
    return refresh_derived(eq) if undone["action"] == "correct" else eq


def _guessed(value) -> bool:
    """Missing, or a default the pipeline assumed: nothing was read, so it must be filled in."""
    if value is None or not value.known:
        return True
    return bool(value.sources) and value.sources[0].method == "default"


class Validation(BaseModel):
    paths: list[str]
    by: str | None = None


@app.post("/api/{tag}/{rev}/review/validate")
def validate(tag: str, rev: str, validation: Validation) -> dict:
    """Approve every value of one object at once, regenerating once. Only values that were read:
    a missing value has nothing to approve and still has to be filled in."""
    out = _rev_dir(tag, rev)
    eq = load_equipment(out)
    if not validation.paths:
        raise HTTPException(400, "no values to validate")
    unread = [p for p in validation.paths if _guessed(get_value(eq, p))]
    if unread:
        raise HTTPException(400, f"nothing read to approve for {', '.join(unread)}: fill it in")
    docs = _docs(tag)
    for path in validation.paths:
        before = _dump(get_value(eq, path))
        record_decision(out, path, "approve", None, validation.by, before=before)
    return _regenerate(tag, rev, out, eq, docs)


class Signature(BaseModel):
    by: str
    comment: str | None = None


def _counts(eq, decisions: dict[str, dict]) -> dict:
    """Where the review stands, for the record: decisions by kind and what is left."""
    kinds = [d["action"] for d in decisions.values() if not d.get("signing")]
    return {
        "approved": kinds.count("approve"),
        "corrected": kinds.count("correct"),
        "flagged": kinds.count("flag"),
        "left": len(review_queue(eq)),
    }


@app.post("/api/{tag}/{rev}/review/checkpoint")
def checkpoint(tag: str, rev: str, signature: Signature) -> dict:
    """Save the progress so far as a point of the record, with who and a comment. Every decision
    is already saved when it is taken: this only marks where the reviewer stopped."""
    out = _rev_dir(tag, rev)
    by = signature.by.strip()
    if not by:
        raise HTTPException(400, "type your name to save your progress")
    eq = load_equipment(out)
    counts = _counts(eq, load_review(out))
    add_record(out.parent, "progress", rev, by, comment=signature.comment or None, **counts)
    return equipment(tag, rev)


@app.post("/api/{tag}/{rev}/review/sign")
def sign(tag: str, rev: str, signature: Signature) -> dict:
    """Close the review: with nothing left in the queue and nothing marked as wrong, approve the
    values read with high confidence (never queued) in the name of who signs."""
    out = _rev_dir(tag, rev)
    eq = load_equipment(out)
    by = signature.by.strip()
    if not by:
        raise HTTPException(400, "type your name to sign")
    if queue := review_queue(eq):
        raise HTTPException(400, f"{len(queue)} value(s) still to review")
    marked = [path for path, d in load_review(out).items() if d["action"] == "flag"]
    if marked:
        raise HTTPException(400, f"marked as wrong: {', '.join(marked)}")
    docs = _docs(tag)
    rest = [path for path, value in iter_values(eq) if value.known and value.review == "draft"]
    for path in rest:
        before = _dump(get_value(eq, path))
        record_decision(out, path, "approve", None, by, signing=True, before=before)
    counts = _counts(eq, load_review(out))
    add_record(
        out.parent, "signoff", rev, by, comment=signature.comment or None, rest=len(rest), **counts
    )
    return _regenerate(tag, rev, out, eq, docs)
