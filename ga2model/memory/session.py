"""Engineer review sessions: propose -> preview -> confirm.

A session belongs to one equipment revision open in the viewer. The chat agent only ever adds
*pending* proposals to it; nothing reaches the real outputs, the memory or the wiki until the
engineer confirms the preview:

- `directive`: a deterministic change (memory/episodes.py), previewed by rebuilding the JSON and
  the IFC into `outputs/<TAG>/<rev>/_preview/<session>/` with the proposals applied;
- `wiki`: knowledge about how drawings are written, for the generalising reader (memory/wiki.py).

On confirm: directives become active episodes, wiki entries go through the admission guards, the
decision (the engineer's words, the cards, what became of each) is committed in diffy on top of
the revision, and the real revision is republished (its next commit has the decision as parent).
On discard the preview folder is deleted and nothing else changes.
"""

from __future__ import annotations

import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from ga2model.config import MEMORY_DIR
from ga2model.memory.contract import Card
from ga2model.memory.episodes import Directive, Episode, MemoryStore, Scope
from ga2model.memory.rules import confirmed_value
from ga2model.memory.rules import propose as propose_rule
from ga2model.memory.wiki import Evidence, Rejected, Wiki, WikiEntry
from ga2model.schema import Equipment, iter_values
from ga2model.snapshot import load_base, published_revisions
from ga2model.versioning import commit_decision

SESSIONS = "sessions"
# What a confirmed note does, said to the engineer: it never changes the values already published.
NOTE_SAVED = (
    "saved; the current values do not change: notes are read only by a new extraction with "
    "--reader rules+words"
)
NOTE_INACTIVE = "kept for a person to review; not used by any reader"
PREVIEW = "_preview"
EQUIPMENT_FILE = "equipment.json"


class Proposal(BaseModel):
    kind: Literal["directive", "wiki"]
    explanation: str
    directive: Directive | None = None
    scope: Scope = Field(default_factory=Scope)
    wiki: WikiEntry | None = None
    card: Card | None = None  # what the interpreter proposed, with the engineer's quote


class ChatTurn(BaseModel):
    role: Literal["engineer", "agent"]
    text: str


class Session(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    tag: str
    revision: str
    author: str = ""
    turns: list[ChatTurn] = Field(default_factory=list)
    pending: list[Proposal] = Field(default_factory=list)
    status: Literal["open", "confirmed", "discarded"] = "open"
    result: list[str] = Field(default_factory=list)

    def instruction(self) -> str:
        """What the engineer said, the record kept with every confirmed change."""
        return " / ".join(t.text for t in self.turns if t.role == "engineer")[-1000:]


class Sessions:
    def __init__(self, folder: Path = MEMORY_DIR) -> None:
        self.folder = folder / SESSIONS

    def load(self, session_id: str) -> Session:
        return Session.model_validate_json((self.folder / f"{session_id}.json").read_text())

    def save(self, session: Session) -> Session:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / f"{session.id}.json").write_text(session.model_dump_json(indent=1))
        return session


def preview_dir(rev_dir: Path, session: Session) -> Path:
    return rev_dir / PREVIEW / session.id


def _episode(session: Session, proposal: Proposal, status: str) -> Episode:
    return Episode(
        author=session.author,
        instruction=session.instruction() or proposal.explanation,
        scope=proposal.scope,
        target=proposal.directive.path if proposal.directive else None,
        kind="correction" if proposal.scope.tag else "preference",
        status=status,
        directive=proposal.directive,
        rationale=proposal.explanation,
    )


def _values(eq: Equipment) -> dict[str, object]:
    return {path: value.value for path, value in iter_values(eq)}


def build_preview(session: Session, rev_dir: Path, publish) -> list[str]:
    """Rebuild the revision from its base snapshot with the active and the pending directives
    into the preview folder; return the values that change against the published model. The
    snapshot and the real outputs are only read. `publish` is ga2model.pipeline.publish (passed in
    to avoid a cycle). MissingBase when the revision predates snapshots."""
    real = Equipment.model_validate_json((rev_dir / EQUIPMENT_FILE).read_text())
    base = load_base(rev_dir)
    revs = published_revisions(rev_dir.parent)
    index = revs.index(rev_dir.name)
    previous = (
        Equipment.model_validate_json(
            (rev_dir.parent / revs[index - 1] / EQUIPMENT_FILE).read_text()
        )
        if index
        else None
    )
    out = preview_dir(rev_dir, session)
    shutil.rmtree(out, ignore_errors=True)
    store = MemoryStore(out / "memory")
    for episode in MemoryStore().active_directives():
        store.save(episode)
    for proposal in session.pending:
        if proposal.kind == "directive":
            store.save(_episode(session, proposal, "active"))
    issues = publish(base, out, previous, memory=store, review_dir=rev_dir)
    preview = Equipment.model_validate_json((out / EQUIPMENT_FILE).read_text())
    before, after = _values(real), _values(preview)
    changed = [f"{p}: {before.get(p)!r} -> {v!r}" for p, v in after.items() if before.get(p) != v]
    return changed + [f"IFC: {i}" for i in issues]


def confirm(session: Session, rev_dir: Path, page_texts: list[str], republish) -> list[str]:
    """The engineer validated the preview: send every proposal where it belongs, then rebuild the
    outputs with `republish(rev_dir)` (ga2model.pipeline.republish_from: this revision and the
    later ones from their base snapshots, commits and deltas; it returns the IFC issues)."""
    store, wiki, result = MemoryStore(), Wiki(), []
    aliases: list[tuple[Proposal, WikiEntry]] = []  # validated labels: candidate rules below
    for proposal in session.pending:
        if proposal.kind == "directive":
            episode = store.save(_episode(session, proposal, "active"))
            result.append(
                f"directive {episode.id}: {proposal.directive.op} {proposal.directive.path}"
            )
        elif proposal.kind == "wiki" and proposal.wiki:
            entry = proposal.wiki.model_copy(deep=True)
            entry.evidence = [
                Evidence(
                    episode=session.id,
                    tag=session.tag,
                    revision=session.revision,
                    document=e.document,
                    page=e.page,
                    bbox=e.bbox,
                )
                for e in (
                    entry.evidence or [Evidence(episode="", tag="", revision="", document="")]
                )
            ]
            try:
                stored = wiki.admit(entry, page_texts)
                said = NOTE_SAVED if stored.status == "validated" else NOTE_INACTIVE
                if stored.status == "validated" and stored.type == "label_alias":
                    aliases.append((proposal, stored))
                line = f"wiki {stored.id}: {stored.status} ({stored.type} {stored.key})"
                result.append(f"{line}: {said}")
            except Rejected as err:
                result.append(f"wiki rejected: {err}")
    decision = commit_decision(
        rev_dir.parent,
        session.revision,
        {
            "session": session.id,
            "said": session.instruction(),
            "cards": [p.card.model_dump() for p in session.pending if p.card],
            "result": result,
            "knowledge_version": wiki.version(),
        },
    )
    for proposal, stored in aliases:
        source = {"from": "chat", "decision": decision["commit"], "episode": session.id,
                  "quote": proposal.card.quote if proposal.card else stored.quote}  # fmt: skip
        cards = [p.card for p in session.pending if p.card]
        expected = confirmed_value(stored.key, cards, rev_dir)
        evidence = [
            {"tag": e.tag, "revision": e.revision, "document": e.document}
            | ({"expected": expected} if expected and e.revision == session.revision else {})
            for e in stored.evidence
        ]
        for label in stored.triggers:
            result.append(propose_rule(stored.key, label, source, evidence)[1])
    issues = republish(rev_dir)
    shutil.rmtree(rev_dir / PREVIEW / session.id, ignore_errors=True)
    session.status, session.result = "confirmed", result + [f"IFC: {i}" for i in issues]
    return session.result


def discard(session: Session, rev_dir: Path) -> None:
    shutil.rmtree(rev_dir / PREVIEW / session.id, ignore_errors=True)
    session.status, session.pending = "discarded", []
