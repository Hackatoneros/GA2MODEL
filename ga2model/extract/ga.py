"""Rule-based reading of a GA drawing (and of PDF data sheets, which share the token path)."""

from __future__ import annotations

from pathlib import Path

from ga2model.extract.candidates import Candidate
from ga2model.extract.dims import dimension_candidates
from ga2model.extract.layout import labelled_values
from ga2model.extract.main_dims import main_dimensions
from ga2model.extract.nozzle_positions import nozzle_positions
from ga2model.extract.tables import nozzle_table
from ga2model.extract.units import normalize
from ga2model.extract.vocab import EQUIPMENT_TYPES, HEAD_KINDS, SUPPORT_KINDS, keyword_match
from ga2model.ingest import Page
from ga2model.schema import Source

KEYWORD_FIELDS = (
    ("equipment_type", EQUIPMENT_TYPES),
    ("support.kind", SUPPORT_KINDS),
    ("heads.top.kind", HEAD_KINDS),
    ("heads.bottom.kind", HEAD_KINDS),
)


def tag_from_filename(path: Path, tag: str) -> Candidate:
    source = Source(document=path.name, raw_text=path.name, method="derived")
    return Candidate("tag", tag, None, source, "filename")


def _keyword_candidates(page: Page) -> list[Candidate]:
    """Weak evidence: a keyword anywhere on the page (e.g. `SKIRT` drawn as a callout)."""
    found = []
    for path, table in KEYWORD_FIELDS:
        for token in page.tokens:
            key = keyword_match(normalize(token.text), table)
            if key is None:
                continue
            source = Source(
                document=page.document,
                page=page.number,
                bbox=token.bbox,
                raw_text=token.text,
                method="pdf_text",
            )
            found.append(Candidate(path, key, None, source, "keyword"))
            break
    return found


def read_page(page: Page) -> list[Candidate]:
    if not page.has_text:
        return []
    return (
        labelled_values(page)
        + main_dimensions(page)
        + nozzle_table(page)
        + nozzle_positions(page)
        + dimension_candidates(page)
        + _keyword_candidates(page)
    )


def read_pages(pages: list[Page]) -> list[Candidate]:
    return [c for page in pages for c in read_page(page)]
