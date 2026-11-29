"""Base snapshot of a revision: what the extraction produced (rules, reader, agents), before any
engineer memory or review decision is applied.

Every republish rebuilds the published `equipment.json` from it, so taking a directive or a
decision back really takes its effect away. Only a fresh extraction writes it (pipeline.run_tag);
review, chat, preview and undo only read it. Outputs made before it existed have none: they must
be extracted again, never rebuilt from an `equipment.json` that already holds memory or review
effects.
"""

from __future__ import annotations

import os
from pathlib import Path

from ga2model.schema import Equipment

BASE_FILE = "base.json"
EQUIPMENT_FILE = "equipment.json"


class MissingBase(RuntimeError):
    """A revision published before base snapshots existed: it has to be extracted again."""


def save_base(eq: Equipment, rev_dir: Path) -> None:
    """Write the snapshot atomically: a reader never sees half a file."""
    rev_dir.mkdir(parents=True, exist_ok=True)
    temporary = rev_dir / f".{BASE_FILE}.tmp"
    temporary.write_text(eq.model_dump_json(indent=2), encoding="utf-8")
    os.replace(temporary, rev_dir / BASE_FILE)


def load_base(rev_dir: Path) -> Equipment:
    path = rev_dir / BASE_FILE
    if not path.exists():
        raise MissingBase(
            f"{rev_dir.parent.name} {rev_dir.name}: no {BASE_FILE} (published before base "
            "snapshots existed), so it cannot be rebuilt without old memory or review effects. "
            f"Extract it again: uv run python -m ga2model.pipeline --tag {rev_dir.parent.name} "
            f"--out {rev_dir.parent.parent}"
        )
    return Equipment.model_validate_json(path.read_text(encoding="utf-8"))


def require_bases(tag_dir: Path, revisions: list[str]) -> None:
    """Fail before anything is written when one of the revisions has no snapshot."""
    for rev in revisions:
        if not (tag_dir / rev / BASE_FILE).exists():
            load_base(tag_dir / rev)


def published_revisions(tag_dir: Path) -> list[str]:
    """Revisions of a tag with a published model, in order."""
    if not tag_dir.is_dir():
        return []
    return sorted(p.name for p in tag_dir.iterdir() if (p / EQUIPMENT_FILE).exists())
