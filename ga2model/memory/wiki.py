"""Knowledge base: what engineers taught the readers about how drawings are written.

Stored as files, managed by code (no model call ever touches it):

    <memory>/knowledge/<class>/<key>/<id>.md   one card: JSON header between `---` lines, then
                                               a readable statement and its evidence
    <memory>/knowledge/log.jsonl               append-only history of changes; its length is
                                               the knowledge *version* stamped in every output
    <memory>/knowledge/usage.jsonl             which notes a reader was shown / said it used

Reading is O(page): the triggers of every validated entry are indexed once per version, and a
page is matched by looking up its 1-6 word groups, however large the base grows. A reader gets
at most MAX_NOTES notes, MAX_NOTE_CHARS in all.

Admission guards (an entry that fails one is never `validated`):
1. it comes from a preview the engineer confirmed (memory/session.py);
2. well formed: known class, short statement, no equipment-specific numbers, a quote;
3. grounded: every trigger is printed in the document the engineer was looking at;
4. not a duplicate (same class + key + statement: evidence merged) nor a contradiction (same
   class + key, other statement: kept as `conflict` for a person);
5. the evaluation gate, optional (`python -m eval.wiki_gate <id>`).
Entries that keep hurting are retired by `python -m ga2model.memory stats --retire`.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from ga2model.config import MEMORY_DIR
from ga2model.extract.units import normalize
from ga2model.memory.contract import KnowledgeClass

KNOWLEDGE = "knowledge"
LOG_FILE = "log.jsonl"
USAGE_FILE = "usage.jsonl"
HEADER = "---"
MAX_STATEMENT_CHARS = 220
MAX_NOTES = 8
MAX_NOTE_CHARS = 1500
MAX_TRIGGER_WORDS = 6
MIN_TRIGGER_CHARS = 2
# A statement about how drawings are written must not carry one equipment's values: those are
# directives. Short numbers (2:1, DN, ratings) are fine.
EQUIPMENT_NUMBER = re.compile(r"\d{4,}")
SLUG = re.compile(r"[^A-Za-z0-9_.*-]+")

Status = Literal["candidate", "validated", "conflict", "retired"]


class Evidence(BaseModel):
    episode: str  # the session (decision) that confirmed it
    tag: str
    revision: str
    document: str
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None


class WikiEntry(BaseModel):
    id: str = Field(default_factory=lambda: "k-" + uuid.uuid4().hex[:6])
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    type: KnowledgeClass
    key: str
    triggers: list[str]
    statement: str
    quote: str = ""  # the engineer's words it came from
    equipment_type: str | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    status: Status = "validated"
    gate: str = ""

    def identity(self) -> tuple[str, str, str]:
        return self.type, normalize(self.key), self.equipment_type or ""


class Rejected(ValueError):
    """The entry broke an admission guard; the message says which."""


def check_form(entry: WikiEntry) -> None:
    """Guard 2: a short, general, well-formed fact."""
    if not entry.statement or len(entry.statement) > MAX_STATEMENT_CHARS:
        raise Rejected(f"the statement must have 1 to {MAX_STATEMENT_CHARS} characters")
    if EQUIPMENT_NUMBER.search(entry.statement):
        raise Rejected("the statement carries an equipment value: make it a directive")
    if not entry.triggers or any(len(t.strip()) < MIN_TRIGGER_CHARS for t in entry.triggers):
        raise Rejected("every entry needs triggers of at least two characters")
    if any(len(normalize(t).split()) > MAX_TRIGGER_WORDS for t in entry.triggers):
        raise Rejected(f"triggers have at most {MAX_TRIGGER_WORDS} words")


def check_grounded(entry: WikiEntry, page_texts: list[str]) -> None:
    """Guard 3: every trigger is printed in the document the engineer looked at."""
    text = normalize(" ".join(page_texts))
    missing = [t for t in entry.triggers if normalize(t) not in text]
    if missing:
        raise Rejected(f"not printed in the drawing: {missing}")


# Punctuation stuck to a printed word (`PRESSURE:`, `(DN)`): the trigger matches the word alone.
WORD_PUNCTUATION = ".,:;()[]\"'"


def _words(text: str) -> list[str]:
    """Normalised words without the punctuation around them: pages and triggers alike."""
    return [w for word in normalize(text).split() if (w := word.strip(WORD_PUNCTUATION))]


def _groups(text: str) -> set[str]:
    """Every run of 1-MAX_TRIGGER_WORDS consecutive normalised words of a text."""
    words = _words(text)
    return {
        " ".join(words[i : i + n])
        for n in range(1, MAX_TRIGGER_WORDS + 1)
        for i in range(len(words) - n + 1)
    }


def render(entry: WikiEntry) -> str:
    """One line for a reader's prompt, with the id the reader cites when it uses the note."""
    return f"- [{entry.id} | {entry.type} {entry.key}] {entry.statement}"


def notes_block(entries: list[WikiEntry]) -> str:
    if not entries:
        return ""
    lines = "\n".join(render(e) for e in entries)
    return (
        "\nNotes confirmed by engineers. A note says how to read, never what value to put. Use"
        " a note only where the page shows what it describes, and list the ids of the notes you"
        f" relied on in `notes`:\n{lines}\n"
    )


class Wiki:
    def __init__(self, folder: Path = MEMORY_DIR) -> None:
        self.root = folder / KNOWLEDGE

    # ---------- storage ----------
    def _file(self, entry: WikiEntry) -> Path:
        return self.root / entry.type / SLUG.sub("_", entry.key) / f"{entry.id}.md"

    def _log(self, event: str, entry: WikiEntry, **extra) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        record = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "event": event}
        record |= {"id": entry.id, "type": entry.type, "key": entry.key, "status": entry.status}
        with (self.root / LOG_FILE).open("a", encoding="utf-8") as f:
            f.write(json.dumps(record | extra, ensure_ascii=False) + "\n")

    def save(self, entry: WikiEntry, event: str = "change") -> WikiEntry:
        path = self._file(entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        evidence = "\n".join(
            f"- {e.tag} {e.revision} · {e.document} p{e.page} (decision {e.episode})"
            for e in entry.evidence
        )
        body = (
            f"{HEADER}\n{entry.model_dump_json(indent=1)}\n{HEADER}\n"
            f"# {entry.type} · {entry.key}\n\n{entry.statement}\n\n"
            f"Triggers: {', '.join(entry.triggers)}\n\n"
            f"Engineer: “{entry.quote}”\n\n## Evidence\n{evidence}\n"
        )
        path.write_text(body, encoding="utf-8")
        self._log(event, entry)
        return entry

    def entries(self) -> dict[str, WikiEntry]:
        return _load(self.root, self.version())

    def version(self) -> int:
        """Number of changes so far: the knowledge version stamped in outputs."""
        path = self.root / LOG_FILE
        if not path.exists():
            return 0
        with path.open(encoding="utf-8") as f:
            return sum(1 for _ in f)

    # ---------- admission ----------
    def admit(self, entry: WikiEntry, page_texts: list[str]) -> WikiEntry:
        """Guards 2-4. Returns the stored entry: new, merged, or `conflict`."""
        check_form(entry)
        check_grounded(entry, page_texts)
        for old in self.entries().values():
            if old.status == "retired" or old.identity() != entry.identity():
                continue
            if normalize(old.statement) == normalize(entry.statement):
                old.evidence += [e for e in entry.evidence if e not in old.evidence]
                old.triggers = sorted({*old.triggers, *entry.triggers})
                return self.save(old, "merge")
            entry.status = "conflict"
            entry.gate = f"contradicts {old.id}: {old.statement}"
            return self.save(entry, "conflict")
        return self.save(entry, "add")

    def set_status(self, entry_id: str, status: Status, why: str = "") -> WikiEntry:
        entry = self.entries()[entry_id]
        entry.status = status
        entry.gate = why or entry.gate
        return self.save(entry, status)

    # ---------- reading ----------
    def notes_for(self, page_text: str, equipment_type: str | None = None) -> list[WikiEntry]:
        """Validated entries whose triggers are printed on this page, most specific first,
        within MAX_NOTES and MAX_NOTE_CHARS: what a reader of the page is shown."""
        index = _index(self.root, self.version())
        hits: dict[str, int] = {}
        for group in _groups(page_text) & index.keys():
            for entry_id in index[group]:
                hits[entry_id] = hits.get(entry_id, 0) + 1
        entries = self.entries()
        ranked = sorted(hits, key=lambda i: (-hits[i], -len(entries[i].evidence), i))
        notes, size = [], 0
        for entry_id in ranked:
            entry = entries[entry_id]
            if entry.equipment_type and equipment_type and entry.equipment_type != equipment_type:
                continue
            line = render(entry)
            if len(notes) >= MAX_NOTES or size + len(line) > MAX_NOTE_CHARS:
                break
            notes.append(entry)
            size += len(line)
        return notes

    def record_usage(self, event: str, ids: list[str], **context) -> None:
        """`shown` / `used` notes for a page or field: what the counters are computed from."""
        if not ids:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        record = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "event": event}
        with (self.root / USAGE_FILE).open("a", encoding="utf-8") as f:
            f.write(json.dumps(record | {"ids": ids} | context, ensure_ascii=False) + "\n")


@cache
def _load(root: Path, version: int) -> dict[str, WikiEntry]:
    """All entries of one knowledge version (cached: the version changes with every write)."""
    found = {}
    for path in sorted(root.glob("*/*/*.md")):
        text = path.read_text(encoding="utf-8")
        header = text.split(f"\n{HEADER}\n", 1)[0].removeprefix(f"{HEADER}\n")
        entry = WikiEntry.model_validate_json(header)
        found[entry.id] = entry
    return found


@cache
def _index(root: Path, version: int) -> dict[str, list[str]]:
    """Normalised trigger -> ids of the validated entries it belongs to."""
    index: dict[str, list[str]] = {}
    for entry in _load(root, version).values():
        if entry.status == "validated":
            for trigger in entry.triggers:
                index.setdefault(" ".join(_words(trigger)), []).append(entry.id)
    return index
