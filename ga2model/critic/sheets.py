"""The documents as the critic agents see them: pages as displayed, crops, and the ingest's text
(decoded fonts and OCR included) grouped in lines with ids the agents cite as evidence.

Agents work on a GRID x GRID box per page, as the page is displayed (rotation applied). Evidence
keeps the ingest's own coordinates (PDF points of the unrotated page), as every other source does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from ga2model.extract.layout import phrases, rows, text_of
from ga2model.ingest import TagDocuments, load_pages, render_png
from ga2model.schema import BBox

GRID = 1000
PAGE_PX = 1568  # long side of a whole page image (larger ones are downscaled by the model)
ZOOM_PX = 1568
ZOOM_MAX_DPI = 450
POINTS_PER_INCH = 72
PDF_SUFFIX = ".pdf"
# Grid ticks over a zoom, to point at things in grid units: at most MAX_TICKS lines per side.
TICK_STEPS = (1, 2, 5, 10, 20, 25, 50, 100)
MAX_TICKS = 12
TICK_LINE = (0.0, 0.65, 0.85)
TICK_LABEL = (0.85, 0.0, 0.3)
TICK_FONT_SHARE = 60  # label size: the zoom's side over this
TICK_WIDTH_SHARE = 1500


@dataclass(frozen=True)
class Line:
    id: str  # "p1.L0042": page 1, line 42 in reading order
    page: int
    bbox: BBox  # ingest coordinates: what a Source keeps
    view: BBox  # the same box on the page as displayed: what the agents see
    text: str


def _union(boxes: list[BBox]) -> BBox:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))  # fmt: skip


class Sheet:
    """One document of the equipment: its pages, lines and renders."""

    def __init__(self, kind: str, path: Path):
        self.kind, self.path, self.name = kind, path, path.name
        pages = load_pages(path)
        with pymupdf.open(path) as doc:
            self.sizes = [(p.rect.width, p.rect.height) for p in doc]
            self.turns = [p.rotation_matrix for p in doc]
            self.unturns = [p.derotation_matrix for p in doc]
        self.lines: dict[str, Line] = {}
        for page in pages:
            turn = self.turns[page.number - 1]
            groups = [phrase for row in rows(page.tokens) for phrase in phrases(row)]
            groups += [[t] for t in page.tokens if t.vertical]
            groups.sort(key=lambda g: (round(_union([t.bbox for t in g])[1]), g[0].bbox[0]))
            for n, tokens in enumerate(groups, start=1):
                box = _union([t.bbox for t in tokens])
                view = tuple(pymupdf.Rect(box) * turn)
                line = Line(f"p{page.number}.L{n:04d}", page.number, box, view, text_of(tokens))
                self.lines[line.id] = line

    @property
    def pages(self) -> int:
        return len(self.sizes)

    def describe(self) -> str:
        return f"{self.name} ({self.kind}, {self.pages} page(s), {len(self.lines)} text lines)"

    def page_lines(self, page: int) -> list[Line]:
        return [line for line in self.lines.values() if line.page == page]

    def view_points(self, page: int, box: list[float]) -> BBox:
        """A grid box as points of the page as displayed."""
        width, height = self.sizes[page - 1]
        x0, y0, x1, y1 = box
        sx, sy = width / GRID, height / GRID
        return (min(x0, x1) * sx, min(y0, y1) * sy, max(x0, x1) * sx, max(y0, y1) * sy)

    def ingest_points(self, page: int, box: list[float]) -> BBox:
        """A grid box in the ingest's coordinates, for a Source."""
        return tuple(pymupdf.Rect(self.view_points(page, box)) * self.unturns[page - 1])

    def view_of(self, page: int, bbox: BBox) -> BBox:
        """A box in the ingest's coordinates on the page as displayed."""
        return tuple(pymupdf.Rect(bbox) * self.turns[page - 1])

    def to_grid(self, page: int, view: BBox) -> list[int]:
        width, height = self.sizes[page - 1]
        sx, sy = GRID / width, GRID / height
        return [round(view[0] * sx), round(view[1] * sy), round(view[2] * sx), round(view[3] * sy)]

    def lines_in(self, page: int, box: list[float]) -> list[Line]:
        x0, y0, x1, y1 = self.view_points(page, box)
        return [
            line
            for line in self.page_lines(page)
            if x0 <= (line.view[0] + line.view[2]) / 2 <= x1
            and y0 <= (line.view[1] + line.view[3]) / 2 <= y1
        ]

    def search(self, pattern: str, page: int | None = None) -> list[Line]:
        regex = re.compile(pattern, re.IGNORECASE)
        return [
            line
            for line in self.lines.values()
            if (page is None or line.page == page) and regex.search(line.text)
        ]

    def render(self, page: int, box: list[float] | None = None, ticks: bool = False) -> bytes:
        """PNG of a whole page, or of a grid box drawn sharp; `ticks` draws the page grid over
        the box, labelled, so a point can be given in grid units (to measure it)."""
        width, height = self.sizes[page - 1]
        if box is None:
            return render_png(
                self.path, page, dpi=round(PAGE_PX / max(width, height) * POINTS_PER_INCH)
            )
        clip = self.view_points(page, box)
        side = max(clip[2] - clip[0], clip[3] - clip[1], 1.0)
        dpi = min(ZOOM_MAX_DPI, round(ZOOM_PX / side * POINTS_PER_INCH))
        if not ticks:
            return render_png(self.path, page, clip=clip, dpi=dpi)
        with pymupdf.open(self.path) as source:
            # Drawn on an in-memory copy (a scan cannot be drawn on): the file is untouched.
            doc = source if source.is_pdf else pymupdf.open("pdf", source.convert_to_pdf())
            self._draw_ticks(doc[page - 1], page, box, side)
            unturned = pymupdf.Rect(clip) * self.unturns[page - 1]
            return doc[page - 1].get_pixmap(dpi=dpi, clip=unturned).tobytes("png")

    def _draw_ticks(self, target: pymupdf.Page, page: int, box: list[float], side: float) -> None:
        x0, y0, x1, y1 = box
        step = next((s for s in TICK_STEPS if max(x1 - x0, y1 - y0) / s <= MAX_TICKS), 200)
        unturn = self.unturns[page - 1]
        shape = target.new_shape()
        size = side / TICK_FONT_SHARE

        def tick(segment: list[float], label: str, offset: tuple[float, float]) -> None:
            ax, ay, bx, by = self.view_points(page, segment)
            shape.draw_line(pymupdf.Point(ax, ay) * unturn, pymupdf.Point(bx, by) * unturn)
            at = pymupdf.Point(ax + offset[0], ay + offset[1]) * unturn
            shape.insert_text(at, label, fontsize=size, color=TICK_LABEL)

        for g in range(int(x0 // step + 1) * step, int(x1) + 1, step):
            tick([g, y0, g, y1], str(g), (size / 4, size))
        for g in range(int(y0 // step + 1) * step, int(y1) + 1, step):
            tick([x0, g, x1, g], str(g), (size / 4, -size / 4))
        shape.finish(color=TICK_LINE, width=side / TICK_WIDTH_SHARE)
        shape.commit()


def sheets_for(docs: TagDocuments, revision: str) -> list[Sheet]:
    """The documents the critic reads for one revision: its GA, then the data sheets."""
    sheets = [Sheet("GA", docs.ga[revision])]
    hdm = docs.hdm_for(revision)
    for kind, path in (("HDM", hdm), ("VESOR", docs.vesor), ("STRUCTURE", docs.structure)):
        if path is not None and path.suffix.lower() == PDF_SUFFIX:
            sheets.append(Sheet(kind, path))
    return sheets
