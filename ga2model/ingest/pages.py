"""Load PDF or image pages as located text tokens, vector segments and renderable images."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from ga2model.config import RENDER_DPI
from ga2model.schema import BBox

AXIS_TOL = 0.5  # pt: a segment is horizontal/vertical when its other extent is below this


@dataclass(frozen=True)
class Token:
    id: int
    text: str
    bbox: BBox
    vertical: bool = False

    @property
    def cx(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2

    @property
    def cy(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2

    @property
    def height(self) -> float:
        return self.bbox[3] - self.bbox[1]


@dataclass(frozen=True)
class Segment:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def vertical(self) -> bool:
        return abs(self.x1 - self.x0) < AXIS_TOL and abs(self.y1 - self.y0) > AXIS_TOL

    @property
    def horizontal(self) -> bool:
        return abs(self.y1 - self.y0) < AXIS_TOL and abs(self.x1 - self.x0) > AXIS_TOL

    @property
    def length(self) -> float:
        return ((self.x1 - self.x0) ** 2 + (self.y1 - self.y0) ** 2) ** 0.5


@dataclass
class Page:
    document: str
    path: Path
    number: int  # 1-based
    width: float
    height: float
    tokens: list[Token] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)

    @property
    def has_text(self) -> bool:
        return bool(self.tokens)


def union_bbox(boxes: list[BBox]) -> BBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _vertical_line_boxes(page: pymupdf.Page) -> list[pymupdf.Rect]:
    boxes = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            if abs(line["dir"][1]) > AXIS_TOL:
                boxes.append(pymupdf.Rect(line["bbox"]))
    return boxes


def _tokens(page: pymupdf.Page) -> list[Token]:
    vertical_boxes = _vertical_line_boxes(page)
    tokens = []
    for i, (x0, y0, x1, y1, text, *_rest) in enumerate(page.get_text("words", sort=True)):
        centre = pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)
        vertical = any(box.contains(centre) for box in vertical_boxes)
        tokens.append(Token(id=i, text=text, bbox=(x0, y0, x1, y1), vertical=vertical))
    return tokens


def _segments(page: pymupdf.Page) -> list[Segment]:
    segments = []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                p, q = item[1], item[2]
                segments.append(Segment(p.x, p.y, q.x, q.y))
            elif item[0] == "re":
                r = item[1]
                segments += [
                    Segment(r.x0, r.y0, r.x1, r.y0),
                    Segment(r.x0, r.y1, r.x1, r.y1),
                    Segment(r.x0, r.y0, r.x0, r.y1),
                    Segment(r.x1, r.y0, r.x1, r.y1),
                ]
    return segments


def load_pages(path: Path) -> list[Page]:
    """PDF pages with tokens + segments; images become one page without tokens."""
    pages = []
    with pymupdf.open(path) as doc:
        is_pdf = doc.is_pdf
        for page in doc:
            pages.append(
                Page(
                    document=path.name,
                    path=path,
                    number=page.number + 1,
                    width=page.rect.width,
                    height=page.rect.height,
                    tokens=_tokens(page) if is_pdf else [],
                    segments=_segments(page) if is_pdf else [],
                )
            )
    return pages


def render_png(path: Path, number: int, clip: BBox | None = None, dpi: int = RENDER_DPI) -> bytes:
    with pymupdf.open(path) as doc:
        page = doc[number - 1]
        rect = pymupdf.Rect(clip) & page.rect if clip else None
        return page.get_pixmap(dpi=dpi, clip=rect).tobytes("png")


def render_evidence(path: Path, number: int, bbox: BBox, pad: float = 40, dpi: int = 200) -> bytes:
    """Crop around `bbox` with the region outlined: what the reviewer sees as evidence."""
    with pymupdf.open(path) as doc:
        page = doc[number - 1]
        target = pymupdf.Rect(bbox)
        shape = page.new_shape()
        shape.draw_rect(target + (-2, -2, 2, 2))
        shape.finish(color=(0.9, 0.1, 0.1), width=1.2)
        shape.commit()
        clip = (target + (-pad, -pad, pad, pad)) & page.rect
        return page.get_pixmap(dpi=dpi, clip=clip).tobytes("png")
