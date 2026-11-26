"""Episodic memory: what a technician told the system about a reconstruction.

An episode is one instruction in the technician's own words ("on columns the projection is to
the flange face, 250 mm when not written"), where it applies (scope) and what became of it:

- `correction` / `preference`: a deterministic `Directive` the pipeline applies on every run;
- `rule`: a code change to the rules, proposed as a patch for a person to review;
- `model`: something the vision reader should learn, as a `GeneratorDirective` for the synthetic
  drawing generator that feeds its fine-tuning dataset.

Episodes live in an append-only JSONL file: every change writes a new snapshot of the episode and
the latest one wins, so the history of each instruction is kept.
"""

from __future__ import annotations

import fnmatch
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from ga2model.config import MEMORY_DIR

EPISODES_FILE = "episodes.jsonl"
Kind = Literal["correction", "preference", "rule", "model"]
Status = Literal["new", "triaged", "active", "proposed", "rejected", "done"]
APPLIED_STATUSES = ("active",)


class Scope(BaseModel):
    """Where an episode applies. Empty fields match anything."""

    tag: str | None = None
    revision: str | None = None
    equipment_type: str | None = None

    def matches(self, tag: str, revision: str, equipment_type: str) -> bool:
        return (
            (self.tag is None or self.tag == tag)
            and (self.revision is None or self.revision == revision)
            and (self.equipment_type is None or self.equipment_type == equipment_type)
        )


class Directive(BaseModel):
    """A change the pipeline makes deterministically. `path` may use `*` (`nozzles.*.projection`).

    - set: write `value` (the technician stated it);
    - default: write `value` only where nothing was read (missing or a default);
    - carry_from_revision: copy what `from_revision` of the same equipment read, where this
      revision read nothing (orientation drawn only on one issue of the GA, for instance).
    """

    op: Literal["set", "default", "carry_from_revision"]
    path: str
    value: float | str | None = None
    unit: str | None = None
    from_revision: str | None = None

    def selects(self, path: str) -> bool:
        return fnmatch.fnmatchcase(path, self.path)


class GeneratorDirective(BaseModel):
    """A wording the synthetic generator must also draw, so the reader learns it.

    label: another label for a field (`key` = schema path, e.g. `design.pressure`);
    nozzle_header: another header for a schedule column (`key` = column, e.g. `elevation`);
    note: anything else, for whoever extends the generator."""

    kind: Literal["label", "nozzle_header", "note"]
    key: str
    language: Literal["en", "es"] = "en"
    text: str


class Episode(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    author: str = ""
    instruction: str
    scope: Scope = Field(default_factory=Scope)
    target: str | None = None  # the field or part the technician was looking at
    kind: Kind | None = None
    status: Status = "new"
    directive: Directive | None = None
    generator: GeneratorDirective | None = None
    code_task: str | None = None
    rationale: str = ""
    outcome: str = ""


class MemoryStore:
    def __init__(self, folder: Path = MEMORY_DIR) -> None:
        self.folder = folder
        self.path = folder / EPISODES_FILE

    def episodes(self) -> dict[str, Episode]:
        """Latest snapshot of every episode, oldest first."""
        if not self.path.exists():
            return {}
        latest: dict[str, Episode] = {}
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                episode = Episode.model_validate_json(line)
                latest[episode.id] = episode
        return latest

    def save(self, episode: Episode) -> Episode:
        self.folder.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(episode.model_dump_json() + "\n")
        return episode

    def get(self, episode_id: str) -> Episode:
        found = self.episodes().get(episode_id)
        if found is None:
            raise KeyError(f"no episode {episode_id!r} in {self.path}")
        return found

    def active_directives(self) -> list[Episode]:
        return [e for e in self.episodes().values() if e.status in APPLIED_STATUSES and e.directive]

    def generator_directives(self) -> list[GeneratorDirective]:
        return [
            e.generator
            for e in self.episodes().values()
            if e.status in APPLIED_STATUSES and e.generator
        ]


def dump(episode: Episode) -> str:
    return json.dumps(episode.model_dump(exclude_none=True), ensure_ascii=False, indent=1)
