"""Extraction rules learnt from engineers' feedback: versioned data, read by the vocabulary.

A rule is declarative (today: `label_alias`, another printed label for a field, as in
vocab.FIELDS) so it is deterministic, reviewable as a diff and easy to retire. It becomes active
only through `python -m ga2model.memory rules` (candidate -> evaluation gate -> a person's
approval), never by itself. The file is versioned by git; `rules_version()` (a hash of the file)
is stamped in every version commit and in the source of every value a rule read, so an output
says which rules produced it. Retiring a rule takes effect on the next extraction (re-run the
pipeline): a republish from the base snapshots replays decisions, not reading.
"""

from __future__ import annotations

import hashlib
import json
from functools import cache

from ga2model.config import RULES_FILE

KINDS = ("label_alias",)


@cache
def _load() -> tuple[list[dict], str]:
    if not RULES_FILE.exists():
        return [], "none"
    raw = RULES_FILE.read_bytes()
    return json.loads(raw).get("rules", []), hashlib.sha256(raw).hexdigest()[:12]


def reload() -> None:
    """Read the file again (after approving or retiring a rule in this process). The labels
    the vocabulary was built with change on the next start, as an extraction does."""
    _load.cache_clear()


def all_rules() -> list[dict]:
    """Every rule in the file, active and retired (kept for the record)."""
    return _load()[0]


def active_rules() -> list[dict]:
    return [r for r in all_rules() if r.get("status") == "active" and r.get("kind") in KINDS]


def rules_version() -> str:
    return _load()[1]


def rule_ref(rule: dict) -> str:
    """How a value names the rule that read it: `<id>@<file version>`."""
    return f"{rule['id']}@{rules_version()}"


def learned_labels() -> dict[str, list[tuple[str, str]]]:
    """Field path -> [(label as printed, rule ref)] of the active label aliases."""
    found: dict[str, list[tuple[str, str]]] = {}
    for rule in active_rules():
        if rule["kind"] == "label_alias":
            found.setdefault(rule["field"], []).append((rule["label"], rule_ref(rule)))
    return found
