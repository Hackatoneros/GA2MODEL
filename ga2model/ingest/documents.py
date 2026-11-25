"""Find the documents of each equipment TAG by the TR naming convention.

`GAD_<TAG>_rev1|rev2`, `HDM_<TAG>`, `VESOR_<TAG>`, `ESTRUCTURA_<TAG>`, `<TAG>.ifc`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

DOC_NAME = re.compile(r"^(GAD|HDM|VESOR|ESTRUCTURA)_(.+?)(?:_(rev\s*\d+))?$", re.IGNORECASE)
DOC_SUFFIXES = {".pdf", ".xlsx", ".xlsm", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}


@dataclass
class TagDocuments:
    tag: str
    ga: dict[str, Path] = field(default_factory=dict)  # revision -> GA file
    hdm: Path | None = None
    vesor: Path | None = None
    structure: Path | None = None
    reference_ifc: Path | None = None

    @property
    def revisions(self) -> list[str]:
        return sorted(self.ga, key=lambda r: int(re.sub(r"\D", "", r) or 0))


def _revision(raw: str | None) -> str:
    return re.sub(r"\s+", "", raw or "rev1").lower()


def discover(data_dir: Path) -> dict[str, TagDocuments]:
    tags: dict[str, TagDocuments] = {}
    ifc_files: list[Path] = []
    for path in sorted(data_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() == ".ifc":
            ifc_files.append(path)
            continue
        if path.suffix.lower() not in DOC_SUFFIXES:
            continue
        match = DOC_NAME.match(path.stem)
        if not match:
            continue
        kind, tag, rev = match.group(1).upper(), match.group(2), match.group(3)
        docs = tags.setdefault(tag, TagDocuments(tag=tag))
        if kind == "GAD":
            docs.ga[_revision(rev)] = path
        elif kind == "HDM":
            docs.hdm = path
        elif kind == "VESOR":
            docs.vesor = path
        else:
            docs.structure = path
    for path in ifc_files:
        if path.stem in tags:
            tags[path.stem].reference_ifc = path
    return tags
