"""Engineer chat in the viewer: talk to the agent, see a preview, confirm or discard.

Confirmation is never decided by the model: only the tick button or the literal words in
CONFIRM_WORDS (typed or spoken) call `confirm`. Everything before that is a preview in
`outputs/<TAG>/<rev>/_preview/<session>/`.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ga2model.config import DATA_DIR, OUTPUTS_DIR
from ga2model.extract.units import normalize
from ga2model.ifc.mesh import tessellate
from ga2model.ingest import discover
from ga2model.memory import agent, postmortem
from ga2model.memory.session import (
    NOTE_SAVED,
    Session,
    Sessions,
    build_preview,
    confirm,
    discard,
    preview_dir,
)
from ga2model.pipeline import EQUIPMENT_FILE, IFC_FILE, publish, republish_from
from ga2model.snapshot import MissingBase, published_revisions, require_bases

router = APIRouter()
CONFIRM_WORDS = {"CONFIRMADO", "CONFIRMAR", "CONFIRMO", "CONFIRMED", "CONFIRM"}


class Message(BaseModel):
    text: str
    session: str | None = None
    author: str = ""


def _rev_dir(tag: str, rev: str):
    out = (OUTPUTS_DIR / tag / rev).resolve()
    if OUTPUTS_DIR.resolve() not in out.parents or not (out / EQUIPMENT_FILE).exists():
        raise HTTPException(404, f"no outputs for {tag} {rev}")
    return out


def _state(session: Session, reply: str = "") -> dict:
    return {
        "session": session.id,
        "status": session.status,
        "reply": reply,
        "pending": [p.model_dump(exclude_none=True) for p in session.pending],
        "result": session.result,
    }


def _load(sessions: Sessions, session_id: str, tag: str, rev: str) -> Session:
    try:
        session = sessions.load(session_id)
    except FileNotFoundError as err:
        raise HTTPException(404, f"no session {session_id}") from err
    if (session.tag, session.revision) != (tag, rev):
        raise HTTPException(400, "the session belongs to another equipment revision")
    return session


@router.post("/api/{tag}/{rev}/chat")
def chat(tag: str, rev: str, message: Message) -> dict:
    out, sessions = _rev_dir(tag, rev), Sessions()
    if message.session:
        session = _load(sessions, message.session, tag, rev)
    else:
        session = Session(tag=tag, revision=rev, author=message.author)
    if normalize(message.text).strip(" .!") in CONFIRM_WORDS:
        return confirm_session(tag, rev, session.id) if message.session else _state(session)
    answer = agent.reply(session, out, message.text, publish)
    sessions.save(session)
    return _state(session, answer)


@router.post("/api/{tag}/{rev}/chat/{session_id}/confirm")
def confirm_session(tag: str, rev: str, session_id: str) -> dict:
    out, sessions = _rev_dir(tag, rev), Sessions()
    session = _load(sessions, session_id, tag, rev)
    if session.status != "open" or not session.pending:
        raise HTTPException(400, "nothing to confirm in this session")
    revs = published_revisions(out.parent)
    try:  # nothing is stored when the outputs cannot be rebuilt from their snapshots
        require_bases(out.parent, revs[revs.index(rev) :])
    except MissingBase as err:
        raise HTTPException(409, str(err)) from err
    docs = discover(DATA_DIR).get(tag)
    confirm(
        session,
        out,
        agent.page_texts(tag, rev),
        lambda rev_dir: republish_from(rev_dir.parent, rev_dir.name, docs),
    )
    sessions.save(session)
    postmortem.trigger(OUTPUTS_DIR)  # a rules agent learns from the confirmed changes
    reply = "Cambios confirmados y guardados."
    if any(NOTE_SAVED in line for line in session.result):
        reply += (
            " La nota queda guardada, pero no cambia los valores actuales: solo la usa una"
            " extracción nueva con --reader rules+words."
        )
    return _state(session, reply)


@router.post("/api/{tag}/{rev}/chat/{session_id}/discard")
def discard_session(tag: str, rev: str, session_id: str) -> dict:
    out, sessions = _rev_dir(tag, rev), Sessions()
    session = _load(sessions, session_id, tag, rev)
    discard(session, out)
    sessions.save(session)
    return _state(session, "Vista previa descartada; no se ha cambiado nada.")


@router.get("/api/{tag}/{rev}/chat/{session_id}/meshes")
def preview_meshes(tag: str, rev: str, session_id: str) -> list[dict]:
    out = _rev_dir(tag, rev)
    session = _load(Sessions(), session_id, tag, rev)
    ifc = preview_dir(out, session) / IFC_FILE
    if not ifc.exists():
        try:
            build_preview(session, out, publish)
        except MissingBase as err:
            raise HTTPException(409, str(err)) from err
    return [m.__dict__ for m in tessellate(ifc)] if ifc.exists() else []
