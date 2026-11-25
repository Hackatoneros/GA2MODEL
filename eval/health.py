"""Checks that need no truth: they run on every TR equipment, so every change can be compared.

They say whether the output got more complete and more self-consistent, not whether it is
right: a wrong reading can raise coverage. Truth (`eval.score`) is what catches that.
"""

from __future__ import annotations

from ga2model.config import REVIEW_THRESHOLD
from ga2model.schema import Delta, Equipment, Value
from ga2model.schema.paths import iter_values

CORE_GROUPS = (
    "tag",
    "equipment_type",
    "shell.",
    "support.kind",
    "support.height",
    "design.",
    "weights.",
)
HEAD_FIELDS = ("kind",)
NOZZLE_FIELDS = (
    "size_dn",
    "rating",
    "facing",
    "service",
    "elevation",
    "orientation",
    "projection",
)
NOZZLE_COMPLETE = ("size_dn", "rating", "elevation")
# The direction in which each metric is better, used by eval.compare.
HIGHER_IS_BETTER = {
    "core_coverage": True,
    "core_defaults": False,
    "multi_source": True,
    "mean_confidence": True,
    "below_review": False,
    "conflicts": False,
    "failed_checks": False,
    "nozzles": None,
    "nozzles_complete": True,
    "ifc_built": True,
    "ifc_issues": False,
}


def is_core(path: str) -> bool:
    parts = path.split(".")
    if parts[0] == "heads":
        return parts[-1] in HEAD_FIELDS
    if parts[0] == "nozzles":
        return parts[-1] in NOZZLE_FIELDS
    return path.startswith(CORE_GROUPS)


def core_values(eq: Equipment) -> dict[str, Value]:
    values = {p: v for p, v in iter_values(eq) if is_core(p)}
    for position in ("top", "bottom"):
        values.setdefault(f"heads.{position}.kind", Value())
    return values


def _read(value: Value) -> bool:
    """Known and read from a document, not filled by a default."""
    return value.known and bool(value.sources) and value.sources[0].method != "default"


def _documents(value: Value) -> int:
    return len({s.document for s in value.sources if not s.document.startswith("(")})


def health(eq: Equipment, ifc_issues: list[str] | None) -> dict:
    """`ifc_issues` is None when no IFC could be built."""
    core = core_values(eq)
    read = [v for v in core.values() if _read(v)]
    checks = [c for _, v in iter_values(eq) for c in v.checks]
    complete = [n for n in eq.nozzles if all(_read(getattr(n, field)) for field in NOZZLE_COMPLETE)]
    return {
        "core_fields": len(core),
        "core_coverage": round(len(read) / len(core), 3) if core else 0.0,
        "core_defaults": sum(v.known and not _read(v) for v in core.values()),
        "multi_source": round(sum(_documents(v) > 1 for v in read) / len(read), 3) if read else 0,
        "mean_confidence": round(sum(v.confidence for v in read) / len(read), 3) if read else 0,
        "below_review": sum(v.confidence < REVIEW_THRESHOLD for v in read),
        "conflicts": sum(f.severity == "conflict" for f in eq.findings),
        "failed_checks": sum(c.startswith("fail:") for c in checks),
        "nozzles": len(eq.nozzles),
        "nozzles_complete": round(len(complete) / len(eq.nozzles), 3) if eq.nozzles else 0.0,
        "ifc_built": ifc_issues is not None,
        "ifc_issues": len(ifc_issues or []),
    }


def delta_health(delta: Delta) -> dict:
    """Size of the rev1 -> rev2 change: a swing in nozzle count usually means a misread."""
    kinds = [c.kind for c in delta.changes]
    nozzle_changes = {c.path.split(".")[1] for c in delta.changes if c.path.startswith("nozzles.")}
    return {
        "changes": len(kinds),
        "added": kinds.count("added"),
        "removed": kinds.count("removed"),
        "modified": kinds.count("modified"),
        "nozzles_touched": len(nozzle_changes),
    }
