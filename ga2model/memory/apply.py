"""Apply the technicians' active directives to an equipment, deterministically, on every run.

Each value written keeps where it came from: a `human` source quoting the instruction and a
`memory: episode <id>` check, so the JSON, the IFC property sets and the viewer show why it is
there. Directives run before the per-value review decisions, so an engineer's correction of one
value still wins over a general instruction.
"""

from __future__ import annotations

from pathlib import Path

from ga2model.memory.episodes import Directive, Episode, MemoryStore
from ga2model.schema import Equipment, Source, Value, get_value, iter_values, set_value
from ga2model.snapshot import MissingBase, load_base

STATED_CONFIDENCE = 0.99  # the technician stated this value for this equipment
FILLED_CONFIDENCE = 0.85  # a general instruction filled a gap: still reviewable


def _unread(value: Value | None) -> bool:
    """Nothing was read there: missing, or only a default."""
    if value is None or not value.known:
        return True
    return bool(value.sources) and value.sources[0].method == "default"


def _paths(eq: Equipment, directive: Directive) -> list[str]:
    if "*" not in directive.path:
        return [directive.path]
    return [path for path, _ in iter_values(eq) if directive.selects(path)]


def _value(episode: Episode, value, unit: str | None, note: str, confidence: float) -> Value:
    source = Source(document="(memory)", method="human", raw_text=episode.instruction[:300])
    return Value(
        value=value,
        unit=unit,
        confidence=confidence,
        sources=[source],
        checks=[f"memory: episode {episode.id} ({note})"],
        review="approved" if confidence >= STATED_CONFIDENCE else "draft",
    )


def _other_revision(out_dir: Path, revision: str | None) -> Equipment | None:
    """What the other revision read: its base snapshot, never its published model, which may hold
    another directive's value (retired since, or carried from this revision in turn)."""
    if not revision:
        return None
    try:
        return load_base(out_dir.parent / revision)
    except MissingBase:
        return None


def _apply(eq: Equipment, episode: Episode, out_dir: Path) -> list[str]:
    directive = episode.directive
    if directive.op == "carry_from_revision":
        other = _other_revision(out_dir, directive.from_revision)
        if other is None:
            return []
        changed = []
        for path, there in iter_values(other):
            if not directive.selects(path) or _unread(there) or not _unread(get_value(eq, path)):
                continue
            note = f"carried from {directive.from_revision}"
            set_value(eq, path, _value(episode, there.value, there.unit, note, FILLED_CONFIDENCE))
            changed.append(path)
        return changed
    changed = []
    for path in _paths(eq, directive):
        if directive.op == "default" and not _unread(get_value(eq, path)):
            continue
        confidence = STATED_CONFIDENCE if directive.op == "set" else FILLED_CONFIDENCE
        value = _value(episode, directive.value, directive.unit, directive.op, confidence)
        set_value(eq, path, value)
        changed.append(path)
    return changed


def apply_memory(
    eq: Equipment, out_dir: Path, store: MemoryStore | None = None
) -> tuple[Equipment, list[str]]:
    """Apply every active directive whose scope matches; return the paths it changed."""
    store = store or MemoryStore()
    tag = str(eq.tag.value or "")
    equipment_type = str(eq.equipment_type.value or "")
    changed: list[str] = []
    for episode in store.active_directives():
        if episode.scope.matches(tag, eq.revision, equipment_type):
            changed += _apply(eq, episode, out_dir)
    return eq, changed
