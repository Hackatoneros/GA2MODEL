"""Viewer + human checkpoint.

    uv run uvicorn viewer.app:app --port 8000

Serves the pipeline outputs: equipment JSON, the IFC tessellated by IfcOpenShell (so what you see
is the IFC itself), evidence crops of the source drawings, the review queue and the deltas.
Approving or correcting a value regenerates the JSON, the IFC and the deltas.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ga2model.config import DATA_DIR, OUTPUTS_DIR
from ga2model.geometry import build_parts
from ga2model.ifc.mesh import tessellate
from ga2model.ingest import discover, render_evidence
from ga2model.pipeline import EQUIPMENT_FILE, IFC_FILE, load_equipment, publish, write_delta
from ga2model.review import record_decision, review_queue
from ga2model.schema import Delta, get_value
from ga2model.versioning import commit
from viewer.chat_api import router as chat_router
from viewer.insight_api import router as insight_router
from viewer.versioning_api import router as versioning_router

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="GA2MODEL viewer")
app.include_router(chat_router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(versioning_router)
app.include_router(insight_router)


class Decision(BaseModel):
    path: str
    action: str  # approve | correct
    value: str | None = None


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
    return [
        {"tag": d.name, "revisions": _revisions(d)}
        for d in sorted(OUTPUTS_DIR.iterdir())
        if d.is_dir() and _revisions(d)
    ]


@app.get("/api/{tag}/{rev}/equipment")
def equipment(tag: str, rev: str) -> dict:
    eq = load_equipment(_rev_dir(tag, rev))
    return {"equipment": eq.model_dump(), "queue": review_queue(eq)}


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
    return [Delta.model_validate_json(f.read_text()).model_dump() for f in files]


@app.get("/api/evidence")
def evidence(tag: str, doc: str, page: int, bbox: str) -> Response:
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
    box = tuple(float(v) for v in bbox.split(","))
    if len(box) != 4:
        raise HTTPException(400, "bbox must be x0,y0,x1,y1")
    return Response(render_evidence(known[doc], page, box), media_type="image/png")


def _coerce(current, text: str | None):
    """Numbers stay numbers; a value that was missing becomes a number when it reads as one."""
    if text is None:
        return text
    missing = current is None or not current.known
    if missing or isinstance(current.value, int | float):
        try:
            return float(text)
        except ValueError as err:
            if not missing:
                raise HTTPException(400, f"{text!r} is not a number") from err
    return text


@app.post("/api/{tag}/{rev}/review")
def review(tag: str, rev: str, decision: Decision) -> dict:
    out = _rev_dir(tag, rev)
    eq = load_equipment(out)
    if decision.action not in ("approve", "correct"):
        raise HTTPException(400, "action must be approve or correct")
    docs = discover(DATA_DIR).get(tag)
    if docs is None:
        raise HTTPException(404, f"no source documents for {tag}")
    value = _coerce(get_value(eq, decision.path), decision.value)
    revs = _revisions(out.parent)
    record_decision(out, decision.path, decision.action, value)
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
