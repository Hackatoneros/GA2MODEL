"""Envelope of a machine package (pump or compressor with its driver on a base) from its GA.

- Base dimensions are read where the drawing labels them (`8000 (BASE FRAME)`, `3100 (BASE
  FRAME)`): the larger is the length along the shaft, the smaller the width.
- Without labels, the longest horizontal dimension drawn to scale is the length, at a lower score
  so it goes to the review queue. "To scale" means the number agrees with the drawing scale fitted
  over all the dimensions of the page, so a detail or a table value does not pass for it.
- Heights are not guessed: GA sheets of packages also draw auxiliary units (lube oil coolers,
  panels) taller than the machine, so an unlabelled vertical dimension says little.
"""

from __future__ import annotations

from statistics import median

from ga2model.extract.candidates import Candidate
from ga2model.extract.dims import Dimension, find_dimensions
from ga2model.extract.layout import oriented_rows, phrases, text_of
from ga2model.extract.units import normalize, parse_length
from ga2model.extract.vocab import keyword_match
from ga2model.ingest import Page, union_bbox
from ga2model.schema import Source

BASE_LABELS = {"base": ("BASE FRAME", "BASEFRAME", "BASEPLATE", "BASE PLATE", "BANCADA", "SKID")}
MIN_PACKAGE_MM = 300.0  # smaller numbers are details, not the package
SCALE_TOL = 0.04  # a dimension within this relative distance of the fitted scale is drawn to it
MIN_SCALED = 3  # dimensions needed before a scale is trusted
UNLABELLED_BONUS = -0.3  # an unlabelled envelope dimension is a guess for the engineer to confirm


def _labelled_base(page: Page) -> list[tuple[float, Source]]:
    found = []
    for row in oriented_rows(page.tokens):
        for phrase in phrases(row):
            text = normalize(text_of(phrase))
            if not keyword_match(text, BASE_LABELS):
                continue
            for token in phrase:
                value = parse_length(token.text) if token.text[:1].isdigit() else None
                if value is not None and value >= MIN_PACKAGE_MM:
                    source = Source(
                        document=page.document,
                        page=page.number,
                        bbox=union_bbox([t.bbox for t in phrase]),
                        raw_text=text_of(phrase),
                        method="pdf_text",
                    )
                    found.append((value, source))
                    break
    return found


def _to_scale(dims: list[Dimension]) -> list[Dimension]:
    """Dimensions whose number agrees with the page's dominant drawing scale."""
    ratios = [
        d.value_mm / d.segment.length for d in dims if d.segment.length > 0 and d.value_mm > 0
    ]
    if len(ratios) < MIN_SCALED:
        return []
    best = max(ratios, key=lambda r: sum(abs(o / r - 1) <= SCALE_TOL for o in ratios))
    members = [r for r in ratios if abs(r / best - 1) <= SCALE_TOL]
    if len(members) < MIN_SCALED:
        return []
    scale = median(members)
    return [
        d
        for d in dims
        if d.segment.length
        and d.value_mm > 0
        and abs(d.value_mm / d.segment.length / scale - 1) <= SCALE_TOL
    ]


def _dimension_source(page: Page, dim: Dimension) -> Source:
    return Source(
        document=page.document,
        page=page.number,
        bbox=dim.token.bbox,
        raw_text=dim.token.text,
        method="vector",
    )


def package_candidates(page: Page) -> list[Candidate]:
    if not page.has_text:
        return []
    labelled = sorted(_labelled_base(page), key=lambda r: -r[0])
    found: list[Candidate] = []
    for path, (value, source) in zip(("package.length", "package.width"), labelled, strict=False):
        found.append(Candidate(path, value, "mm", source, "label"))
    scaled = [
        d for d in _to_scale(find_dimensions(page, all_axes=True)) if d.value_mm >= MIN_PACKAGE_MM
    ]
    horizontal = [d for d in scaled if d.segment.horizontal]
    if not labelled and horizontal:
        longest = max(horizontal, key=lambda d: d.value_mm)
        source = _dimension_source(page, longest)
        found.append(
            Candidate(
                "package.length", longest.value_mm, "mm", source, "dimension", UNLABELLED_BONUS
            )
        )
    return found


def read_package(pages: list[Page]) -> list[Candidate]:
    return [c for page in pages for c in package_candidates(page)]
