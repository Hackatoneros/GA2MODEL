"""Find the documents of each equipment TAG by the TR naming convention.

Vessels: `GAD_<TAG>_rev1|rev2`, `HDM_<TAG>[_revN]`, `VESOR_<TAG>`, `ESTRUCTURA_<TAG>`, `<TAG>.ifc`.
Mechanical GAs (pumps, compressors) use their own naming: `<TYPE>-GA<n>-Rev<k>`, e.g.
`BOMBA-GA1-Rev0.pdf`, whose TAG is `BOMBA-GA1` and revision `rev0`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

DOC_NAME = re.compile(r"^(GAD|HDM|VESOR|ESTRUCTURA)_(.+?)(?:_(rev\s*\d+))?$", re.IGNORECASE)
MECHANICAL_GA_NAME = re.compile(r"^(.+?-GA\d+)-(rev\s*\d+)$", re.IGNORECASE)
DOC_SUFFIXES = {".pdf", ".xlsx", ".xlsm", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}


def _revision(raw: str | None) -> str:
    return re.sub(r"\s+", "", raw or "rev1").lower()


def _revision_number(revision: str) -> int:
    return int(re.sub(r"\D", "", revision) or 0)


@dataclass
class TagDocuments:
    tag: str
    ga: dict[str, Path] = field(default_factory=dict)  # revision -> GA file
    # HDM for every revision: the unversioned one, else the latest per-revision one.
    hdm: Path | None = None
    hdm_revisions: dict[str, Path] = field(default_factory=dict)  # revision -> HDM_<TAG>_revN
    vesor: Path | None = None
    structure: Path | None = None
    reference_ifc: Path | None = None

    @property
    def revisions(self) -> list[str]:
        return sorted(self.ga, key=_revision_number)

    def hdm_for(self, revision: str) -> Path | None:
        """The data sheet issued with this revision, falling back to the shared one."""
        return self.hdm_revisions.get(revision, self.hdm)


def _match(stem: str) -> tuple[str, str, str | None] | None:
    """(kind, TAG, raw revision) from a file name, or None when it is not a dataset file."""
    if match := DOC_NAME.match(stem):
        return match.group(1).upper(), match.group(2), match.group(3)
    if match := MECHANICAL_GA_NAME.match(stem):
        return "GAD", match.group(1), match.group(2)
    return None


def discover(data_dir: Path) -> dict[str, TagDocuments]:
    tags: dict[str, TagDocuments] = {}
    ifc_files: list[Path] = []
    for path in sorted(data_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() == ".ifc":
            ifc_files.append(path)
            continue
        if path.suffix.lower() not in DOC_SUFFIXES or not (found := _match(path.stem)):
            continue
        kind, tag, rev = found
        docs = tags.setdefault(tag, TagDocuments(tag=tag))
        if kind == "GAD":
            docs.ga[_revision(rev)] = path
        elif kind == "HDM" and rev:
            docs.hdm_revisions[_revision(rev)] = path
        elif kind == "HDM":
            docs.hdm = path
        elif kind == "VESOR":
            docs.vesor = path
        else:
            docs.structure = path
    for docs in tags.values():
        if docs.hdm is None and docs.hdm_revisions:
            docs.hdm = docs.hdm_revisions[max(docs.hdm_revisions, key=_revision_number)]
    for path in ifc_files:
        if path.stem in tags:
            tags[path.stem].reference_ifc = path
    return tags
