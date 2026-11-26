"""Compare two revisions of an `Equipment`: field changes, evidence and discipline impact."""

from __future__ import annotations

from collections import Counter

from ga2model.config import DELTA_TOL
from ga2model.extract.units import normalize
from ga2model.schema import Change, Delta, Equipment, Value, iter_values

# Derived values: their change is already reported at the value they come from.
SKIP_SUFFIXES = (".depth",)
INFERRED = {"default", "derived"}  # source methods of values the pipeline filled in itself

DISCIPLINES = (
    ("weights.", ("civil", "structural")),
    ("support.", ("civil", "structural")),
    ("nozzles.", ("piping", "mechanical")),
    ("shell.", ("mechanical", "piping", "structural")),
    ("heads.", ("mechanical", "piping")),
    ("design.", ("mechanical", "process")),
)


def _disciplines(path: str) -> list[str]:
    return next((list(d) for prefix, d in DISCIPLINES if path.startswith(prefix)), ["mechanical"])


def _same(old: Value, new: Value) -> bool:
    if old.number is not None and new.number is not None:
        return abs(old.number - new.number) <= DELTA_TOL.get(old.unit or "", 0.0)
    return normalize(str(old.value)) == normalize(str(new.value))


def _comparable(value: Value) -> bool:
    """Defaults are not readings: a default on either side says nothing about a change."""
    return value.known and not (value.sources and value.sources[0].method == "default")


def _stated(value: Value) -> bool:
    """Read from a document, not filled in or computed by the pipeline."""
    return value.known and bool(value.sources) and value.sources[0].method not in INFERRED


def _fmt(value: Value) -> str:
    number = value.number
    shown = f"{number:g}" if number is not None else str(value.value)
    return f"{shown} {value.unit}" if value.unit else shown


def _summary(path: str, old: Value | None, new: Value | None, delta: float | None) -> str:
    if old is None:
        return f"{path} added: {_fmt(new)}"
    if new is None:
        return f"{path} removed (was {_fmt(old)})"
    if delta is not None:
        sign = "+" if delta >= 0 else ""
        return f"{path} {sign}{delta:g} {new.unit or ''} ({_fmt(old)} -> {_fmt(new)})".replace(
            "  ", " "
        )
    return f"{path}: {_fmt(old)} -> {_fmt(new)}"


def _change(path: str, old: Value | None, new: Value | None) -> Change:
    delta = None
    kind = "added" if old is None else "removed" if new is None else "modified"
    if old is not None and new is not None and old.number is not None and new.number is not None:
        delta = round(new.number - old.number, 3)
    unit = (new or old).unit
    return Change(
        path=path,
        kind=kind,
        old=old,
        new=new,
        delta=delta,
        unit=unit,
        disciplines=_disciplines(path),
        summary=_summary(path, old, new, delta),
    )


def _first_stated(path: str, old: Value, new: Value, revision: str) -> Change:
    """A value the earlier revision left open (or we could not read) and this one states."""
    return Change(
        path=path,
        kind="modified",
        old=old,
        new=new,
        unit=new.unit,
        disciplines=_disciplines(path),
        summary=f"{path} first stated in {revision}: {_fmt(new)}",
    )


def _nozzle_marks(eq: Equipment) -> set[str]:
    return {n.mark for n in eq.nozzles}


def _nozzle_of(path: str) -> str | None:
    return path.split(".")[1] if path.startswith("nozzles.") else None


def _cascade_note(changes: list[Change]) -> list[str]:
    """Explain a common elevation shift caused by a support height change (e.g. taller skirt)."""
    support = next((c for c in changes if c.path == "support.height" and c.delta), None)
    if support is None:
        return []
    elevations = [c for c in changes if c.path.endswith(".elevation") and c.delta]
    shared = Counter(c.delta for c in elevations).get(support.delta, 0)
    if shared < 2:
        return []
    notes = [
        f"{shared} nozzle elevations shift by {support.delta:+g} mm together with the support "
        f"height: consistent with the support change, not independent nozzle moves"
    ]
    for c in elevations:
        if c.delta != support.delta:
            own = c.delta - support.delta
            notes.append(f"{_nozzle_of(c.path)} moves {own:+g} mm in Z beyond that common shift")
    return notes


def compare(old: Equipment, new: Equipment) -> Delta:
    old_values, new_values = dict(iter_values(old)), dict(iter_values(new))
    changes: list[Change] = []
    for mark in sorted(_nozzle_marks(new) - _nozzle_marks(old)):
        changes.append(_change(f"nozzles.{mark}", None, new_values.get(f"nozzles.{mark}.size_dn")))
    for mark in sorted(_nozzle_marks(old) - _nozzle_marks(new)):
        changes.append(_change(f"nozzles.{mark}", old_values.get(f"nozzles.{mark}.size_dn"), None))
    gone = _nozzle_marks(old) ^ _nozzle_marks(new)
    first_stated = 0
    for path, new_value in new_values.items():
        if path.endswith(SKIP_SUFFIXES) or _nozzle_of(path) in gone:
            continue
        old_value = old_values.get(path)
        if old_value is None or not _comparable(new_value):
            continue
        if not _comparable(old_value):
            if _stated(new_value):
                changes.append(_first_stated(path, old_value, new_value, new.revision))
                first_stated += 1
            continue
        if not _same(old_value, new_value):
            changes.append(_change(path, old_value, new_value))
    notes = [] if new.horizontal else _cascade_note(changes)  # horizontal: X, not Z
    if first_stated:
        notes.append(
            f"{first_stated} value(s) first stated in {new.revision}: not read in "
            f"{old.revision}, either left open there or missed by the reading; check before "
            f"treating them as design changes"
        )
    return Delta(
        tag=str(new.tag.value),
        from_revision=old.revision,
        to_revision=new.revision,
        changes=changes,
        notes=notes,
    )


def _evidence(value: Value | None) -> str:
    if value is None or not value.sources:
        return "-"
    s = value.sources[0]
    where = s.cell or (f"p{s.page}" if s.page else "")
    return f"{s.document} {where} `{s.raw_text}`".strip()


def to_markdown(delta: Delta) -> str:
    lines = [
        f"# Delta {delta.tag}: {delta.from_revision} -> {delta.to_revision}",
        "",
        f"{len(delta.changes)} change(s).",
        "",
    ]
    lines += [f"> {note}" for note in delta.notes]
    if delta.notes:
        lines.append("")
    lines += ["| Change | Disciplines | Evidence before | Evidence after |", "|---|---|---|---|"]
    for c in delta.changes:
        disciplines = ", ".join(c.disciplines)
        lines.append(f"| {c.summary} | {disciplines} | {_evidence(c.old)} | {_evidence(c.new)} |")
    if delta.text_changes:
        lines += [
            "",
            "## Other drawing changes (page-text diff)",
            "",
            "| Kind | Page | Text |",
            "|---|---|---|",
        ]
        for c in delta.text_changes:
            text = c.text if c.kind != "modified" else f"{c.similar} -> {c.text}"
            lines.append(f"| {c.kind} | {c.page} | {text} |")
    return "\n".join(lines) + "\n"
