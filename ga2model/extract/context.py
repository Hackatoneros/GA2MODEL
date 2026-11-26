"""Keep the piece and table a reading belongs to until candidates are reconciled."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ga2model.extract.layout import oriented_rows, phrases, text_of
from ga2model.extract.units import normalize
from ga2model.ingest import Page, Segment, Token, union_bbox
from ga2model.schema import BBox, Source

TABLE_TITLES = {
    "nozzle_schedule": (
        r"NOZZLES?\s+(?:AND\s+MANHOLES?\s+)?(?:LIST|DATA|SCHEDULE|MECHANICAL\s+INFORMATION)"
        r"|LISTA DE TUBULADURAS|STOMPENLIJST|EQUIPMENT FOR TANK"
    ),
    "loads": r"FORCES?.*MOMENTS?|NOZZLE LOADS|FOUNDATION LOADS|CARGAS EN|LOADS IN",
    "materials": r"MATERIALS?\s+LIST|BILL OF MATERIAL|LISTA DE MATERIALES",
    "accessories": r"ACCESSORIES|TOEBEHOREN|OTHER EQUIPMENT",
    "design_data": r"DESIGN DATA|DATOS DE DISENO",
}
COMPONENTS = (
    ("gasket", r"GASKET|JUNTA|SPIROMETAL"),
    ("anchoring", r"ANCHOR|ANCLAJE|B\.?\s*C\.?\s*D\.?|BOLT CIRCLE"),
    ("foundation", r"FOUNDATION|FUNDACION|CIMENTACION"),
    ("top_head", r"TOP FLANGE COVER|TOP COVER|TAPA SUPERIOR"),
    ("flange", r"BODY FLANGE|FLANGE COVER|BRIDA"),
    ("ring", r"BASE RING|SUPPORT RING|STIFFENING RING|ANILLO"),
    ("auxiliary", r"LIFTING LUG|TAILING LUG|GROUNDING LUG|EARTHING|TRUNNION|NAMEPLATE"),
    ("head", r"HEAD|D'END|FONDO|DOME ROOF"),
    ("saddles", r"SADDLE|SILLETA|CUNA"),
    ("legs", r"\bLEGS?\b|\bPATAS?\b"),
    ("skirt", r"SKIRT|FALDON"),
    ("nozzle", r"NOZZLE|PIPE|TUBERIA"),
    ("shell", r"\bSHELL\b|\bVIROLA\b|\bCUERPO\b|INSIDE TANK|TANK INSIDE"),
)
CONTEXT_ROWS = 2.5
CONTEXT_REACH = 40.0
RULING_ROW_PT = 0.3  # horizontal pieces this close in y are one ruling
RULING_JOIN_PT = 1.0  # and one line when their ends are this close along it


def component_in(text: str) -> str | None:
    text = normalize(text)
    return next((name for name, pattern in COMPONENTS if re.search(pattern, text)), None)


def _rulings(segments: list[Segment], y: float, reach: float) -> list[tuple[float, float]]:
    """(left, right) of the horizontal lines within `reach` of `y`, each joined from its
    pieces: tables often draw every cell's edge as its own segment, and a title then lies under
    no single segment but the sheet border."""
    pieces = sorted(
        (s.y0, min(s.x0, s.x1), max(s.x0, s.x1))
        for s in segments
        if s.horizontal and abs(s.y0 - y) < reach
    )
    rows: list[list[tuple[float, float, float]]] = []
    for piece in pieces:
        if rows and piece[0] - rows[-1][-1][0] <= RULING_ROW_PT:
            rows[-1].append(piece)
        else:
            rows.append([piece])
    lines: list[list[float]] = []
    for row in rows:
        joined: list[list[float]] = []
        for _, left, right in sorted(row, key=lambda p: p[1]):
            if joined and left <= joined[-1][1] + RULING_JOIN_PT:
                joined[-1][1] = max(joined[-1][1], right)
            else:
                joined.append([left, right])
        lines += joined
    return [(left, right) for left, right in lines]


@dataclass(frozen=True)
class Region:
    kind: str
    bbox: BBox

    def contains(self, token: Token) -> bool:
        return self.bbox[0] <= token.cx <= self.bbox[2] and self.bbox[1] <= token.cy <= self.bbox[3]


class DrawingContext:
    def __init__(self, page: Page):
        self.page = page
        self.rows = oriented_rows(page.tokens)
        self.runs = [run for row in self.rows for run in phrases(row)]
        self.components = [
            (run, owner) for run in self.runs if (owner := component_in(text_of(run)))
        ]
        self.regions = self._regions()

    def _regions(self) -> list[Region]:
        titles = []
        for run in self.runs:
            if run[0].vertical:
                continue
            text = normalize(text_of(run))
            kind = next(
                (k for k, pattern in TABLE_TITLES.items() if re.search(pattern, text)), None
            )
            if kind:
                titles.append((kind, run))
        regions = []
        for kind, run in titles:
            box = union_bbox([t.bbox for t in run])
            height = max(t.text_height for t in run)
            image = next(
                (
                    r
                    for r in self.page.raster_regions
                    if r[0] <= run[0].cx <= r[2] and r[1] <= run[0].cy <= r[3]
                ),
                None,
            )
            lines = [
                (left, right)
                for left, right in _rulings(self.page.segments, run[0].cy, 3 * height)
                if left <= box[0] and right >= box[2]
            ]
            if image:
                left, right = image[0], image[2]
            elif lines:
                left, right = min(lines, key=lambda line: line[1] - line[0])
            else:
                left, right = box[0] - height, box[2] + height
            next_titles = [
                r[0].bbox[1]
                for _, r in titles
                if r[0].cy > run[0].cy + 2 * height and left <= r[0].cx <= right
            ]
            bottom = min(next_titles, default=image[3] if image else self.page.height)
            region = Region(kind, (left, box[1], right, bottom))
            if region not in regions:
                regions.append(region)
        return regions

    def region(self, tokens: list[Token]) -> Region | None:
        regions = [r for r in self.regions if r.contains(tokens[0])]
        return min(
            regions, key=lambda r: (r.bbox[2] - r.bbox[0]) * (r.bbox[3] - r.bbox[1]), default=None
        )

    def component(self, tokens: list[Token]) -> str | None:
        direct = component_in(text_of(tokens))
        if direct:
            return direct
        first = tokens[0]
        height = max(t.text_height for t in tokens)
        box = union_bbox([t.bbox for t in tokens])
        candidates = []
        for run, owner in self.components:
            if run[0].vertical != first.vertical:
                continue
            other = union_bbox([t.bbox for t in run])
            if first.vertical:
                across = abs(run[0].cx - first.cx)
                along = max(0, box[1] - other[3], other[1] - box[3])
            else:
                across = abs(run[0].cy - first.cy)
                along = max(0, box[0] - other[2], other[0] - box[2])
            if across <= CONTEXT_ROWS * height and along <= CONTEXT_REACH * height:
                candidates.append(((across / height, along / height), owner))
        return min(candidates, default=(None, None), key=lambda x: x[0])[1]

    def source(
        self,
        tokens: list[Token],
        *,
        component: str | None = None,
        reference: str | None = None,
        raw_text: str | None = None,
    ) -> Source:
        region = self.region(tokens)
        return Source(
            document=self.page.document,
            page=self.page.number,
            bbox=union_bbox([t.bbox for t in tokens]),
            raw_text=raw_text or text_of(tokens),
            method="ocr" if any(t.method == "ocr" for t in tokens) else "pdf_text",
            component=component or self.component(tokens),
            region_kind=region.kind if region else "drawing",
            reference=reference,
            view_bbox=region.bbox if region else None,
        )
