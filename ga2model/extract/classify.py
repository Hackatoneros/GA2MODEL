"""Decide what kind of equipment the documents describe, before any field is read.

The class picks the reading and the model template: a pump or compressor package has no shell,
tangent lines or heads, so vessel rules, defaults and placeholders must not run on it. The
decision is made once, from evidence a reviewer can check:

- the machine named in the TAG or file name (`BOMBA-GA1`, `COMPRESOR-GA2`);
- machine words on the drawing (pump, compressor, motor, coupling, baseplate, skid, suction...);
- vessel evidence on the drawing (tangent-line marks, shell, heads, skirt, saddles).

Vessel drawings mention pumps too (`Pump Around Inlet`, `BF-P-0005A/B minimum flow return`), so a
drawing is mechanical only when the machine is named in the document name, or machine words are
many and vessel evidence is weak. Which vessel kind (column, tank, vertical, horizontal) is left
to the readings, which already weigh keywords, the TAG code and the support.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ga2model.extract.candidates import Candidate
from ga2model.extract.units import normalize
from ga2model.ingest import Page
from ga2model.schema import MECHANICAL_TYPES, Source

MACHINES: dict[str, tuple[str, ...]] = {
    "compressor": ("COMPRESSOR", "COMPRESSORS", "COMPRESOR", "COMPRESORES"),
    "pump": ("PUMP", "PUMPS", "BOMBA", "BOMBAS"),
}
MACHINE_PARTS = (
    "MOTOR", "COUPLING", "ACOPLAMIENTO", "BASEPLATE", "BASE PLATE", "BASE FRAME", "BANCADA",
    "SKID", "IMPELLER", "IMPULSOR", "GEARBOX", "GEAR", "SHAFT END", "DRIVER", "SUCTION",
    "SUCCION", "DISCHARGE", "DESCARGA", "MECHANICAL SEAL", "SEAL GAS", "LUBE OIL",
)  # fmt: skip
VESSEL_EVIDENCE = (
    "T.L.", "TANGENT", "SHELL", "VIROLA", "ENVOLVENTE", "HEAD", "HEADS", "FONDO", "FONDOS",
    "SKIRT", "FALDON", "SADDLE", "SADDLES", "SILLETA", "SILLETAS", "MANHOLE", "TRAY", "TRAYS",
)  # fmt: skip
MIN_MACHINE_PARTS = 3  # distinct machine words needed when the name does not say it
MAX_VESSEL_EVIDENCE = 2  # more distinct vessel words than this and the drawing is a vessel


@dataclass
class Classification:
    family: str  # "vessel" or "mechanical"
    kind: str | None  # pump / compressor for mechanical equipment; vessels are left to readings
    evidence: list[str] = field(default_factory=list)

    @property
    def mechanical(self) -> bool:
        return self.family == "mechanical"


def _found(text: str, words: tuple[str, ...]) -> list[str]:
    return [w for w in words if re.search(rf"(?<![A-Z0-9]){re.escape(w)}(?![A-Z0-9])", text)]


def _machine_in_name(name: str) -> str | None:
    text = normalize(re.sub(r"[_\-.]", " ", name))
    return next((kind for kind, words in MACHINES.items() if _found(text, words)), None)


def classify(tag: str, ga_path: Path, pages: list[Page]) -> Classification:
    named = _machine_in_name(tag) or _machine_in_name(ga_path.stem)
    text = normalize(" ".join(t.text for page in pages for t in page.tokens))
    machines = {kind: _found(text, words) for kind, words in MACHINES.items()}
    parts = _found(text, MACHINE_PARTS)
    vessel = _found(text, VESSEL_EVIDENCE)
    if named:
        return Classification("mechanical", named, [f"name: {ga_path.stem}", *parts])
    drawn = max(machines, key=lambda k: len(machines[k]))
    if machines[drawn] and len(parts) >= MIN_MACHINE_PARTS and len(vessel) <= MAX_VESSEL_EVIDENCE:
        return Classification("mechanical", drawn, [*machines[drawn], *parts])
    return Classification("vessel", None, vessel)


def classification_candidates(result: Classification, ga_path: Path) -> list[Candidate]:
    """The mechanical class as a strong reading; vessel kinds come from the other readers."""
    if not result.mechanical or result.kind not in MECHANICAL_TYPES:
        return []
    source = Source(
        document=ga_path.name, raw_text=", ".join(result.evidence[:8]), method="derived"
    )
    return [Candidate("equipment_type", result.kind, None, source, "classifier")]
