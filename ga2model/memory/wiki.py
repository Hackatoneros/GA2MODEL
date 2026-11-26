"""Drawing wiki: what engineers taught the readers about how drawings are written, typed so it
scales without growing the prompt and without letting a model invent knowledge.

Every entry is one short fact of a fixed type, tied to literal **triggers**: words that must be
printed on a page for the entry to be shown to a reader of that page. A reader therefore gets
only the few entries relevant to the page in front of it (at most MAX_NOTES, MAX_NOTE_CHARS in
all), however large the wiki grows.

Admission guards (an entry that fails one never becomes `validated`):
1. it comes from a preview session the engineer confirmed;
2. it is well formed: a known type, a short statement, no equipment-specific numbers;
3. it is grounded: every trigger is printed in the document the engineer was looking at;
4. it is not a duplicate (same type + key: the evidence is merged) nor a contradiction (same
   type + key, different statement: the entry is kept as `conflict` for a person to settle);
5. it passes the evaluation gate (`python -m ga2model.memory gate`) before it is `validated`.
Retired entries stay in the file with their history; the readers never see them.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from ga2model.config import MEMORY_DIR
from ga2model.extract.units import normalize

WIKI_FILE = "wiki.jsonl"
MAX_STATEMENT_CHARS = 220
MAX_NOTES = 8  # entries shown to a reader for one page
MAX_NOTE_CHARS = 1500  # characters of notes for one page
MIN_TRIGGER_CHARS = 2
# A statement about how drawings are written must not carry one equipment's values: those are
# directives (memory/episodes.py), not knowledge. Short numbers (2:1, DN, ratings) are fine.
EQUIPMENT_NUMBER = re.compile(r"\d{4,}")

EntryType = Literal[
    "label_alias",  # key: schema path; triggers: the label as printed ("P. DIS.")
    "header_alias",  # key: schedule column; triggers: the header as printed ("COTA EJE")
    "value_format",  # key: schema path or column; how its value is written ("EL. +12.500" = m)
    "datum_convention",  # key: what is measured; from where ("TO T.L." = from the bottom TL)
    "layout_hint",  # key: field group; where on the sheet it is ("design data in the notes")
    "equipment_convention",  # key: equipment type; a convention of that type of equipment
]
Status = Literal["candidate", "validated", "conflict", "retired"]


class Evidence(BaseModel):
    episode: str
    tag: str
    revision: str
    document: str
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None


class WikiEntry(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    type: EntryType
    key: str
    triggers: list[str]
    statement: str
    equipment_type: str | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    status: Status = "candidate"
    gate: str = ""  # what the evaluation gate measured
    uses: int = 0

    def identity(self) -> tuple[str, str, str]:
        return self.type, normalize(self.key), self.equipment_type or ""


class Rejected(ValueError):
    """The entry broke an admission guard; the message says which."""


def check_form(entry: WikiEntry) -> None:
    """Guard 2: a short, general, well-formed fact."""
    if len(entry.statement) > MAX_STATEMENT_CHARS:
        raise Rejected(f"statement longer than {MAX_STATEMENT_CHARS} characters")
    if EQUIPMENT_NUMBER.search(entry.statement):
        raise Rejected("statement carries an equipment value: make it a directive instead")
    if not entry.triggers or any(len(t.strip()) < MIN_TRIGGER_CHARS for t in entry.triggers):
        raise Rejected("every entry needs triggers of at least two characters")
    if not entry.evidence:
        raise Rejected("an entry needs the evidence it was confirmed on")


def check_grounded(entry: WikiEntry, page_texts: list[str]) -> None:
    """Guard 3: every trigger is printed in the document the engineer looked at."""
    text = normalize(" ".join(page_texts))
    missing = [t for t in entry.triggers if normalize(t) not in text]
    if missing:
        raise Rejected(f"triggers not printed in the document: {missing}")


class Wiki:
    def __init__(self, folder: Path = MEMORY_DIR) -> None:
        self.folder = folder
        self.path = folder / WIKI_FILE

    def entries(self) -> dict[str, WikiEntry]:
        if not self.path.exists():
            return {}
        latest: dict[str, WikiEntry] = {}
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entry = WikiEntry.model_validate_json(line)
                latest[entry.id] = entry
        return latest

    def save(self, entry: WikiEntry) -> WikiEntry:
        self.folder.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(entry.model_dump_json() + "\n")
        return entry

    def admit(self, entry: WikiEntry, page_texts: list[str]) -> WikiEntry:
        """Guards 2-4. Returns the stored entry: new `candidate`, merged, or `conflict`."""
        check_form(entry)
        check_grounded(entry, page_texts)
        for old in self.entries().values():
            if old.status == "retired" or old.identity() != entry.identity():
                continue
            if normalize(old.statement) == normalize(entry.statement):
                old.evidence += [e for e in entry.evidence if e not in old.evidence]
                old.triggers = sorted({*old.triggers, *entry.triggers})
                return self.save(old)
            entry.status = "conflict"
            entry.gate = f"contradicts {old.id}: {old.statement}"
            return self.save(entry)
        return self.save(entry)

    def notes_for(self, page_text: str, equipment_type: str | None = None) -> list[WikiEntry]:
        """The validated entries whose triggers are printed on this page, most specific first,
        within MAX_NOTES and MAX_NOTE_CHARS: what a reader of the page is shown."""
        text = normalize(page_text)
        hits = []
        for entry in self.entries().values():
            if entry.status != "validated":
                continue
            if entry.equipment_type and equipment_type and entry.equipment_type != equipment_type:
                continue
            found = [t for t in entry.triggers if normalize(t) in text]
            if found:
                hits.append((-len(found), -len(entry.evidence), entry))
        notes, size = [], 0
        for _, _, entry in sorted(hits, key=lambda h: h[:2]):
            line = render(entry)
            if len(notes) >= MAX_NOTES or size + len(line) > MAX_NOTE_CHARS:
                break
            notes.append(entry)
            size += len(line)
        return notes


def render(entry: WikiEntry) -> str:
    """One line for a reader's prompt."""
    return f"- [{entry.type} {entry.key}] {entry.statement}"


def notes_block(entries: list[WikiEntry]) -> str:
    if not entries:
        return ""
    lines = "\n".join(render(e) for e in entries)
    return (
        "\nNotes confirmed by engineers on drawings like this one (use them only where the page"
        f" shows what they describe):\n{lines}\n"
    )
