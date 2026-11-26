"""Load PDF or image pages as located text tokens, vector segments and renderable images."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import numpy as np
import pymupdf

from ga2model.config import RENDER_DPI
from ga2model.ingest.bubble_marks import bubble_marks
from ga2model.ingest.glyphs import read_unmapped
from ga2model.ingest.ocr import WordBounds, keep_digital, preferred_words, recover
from ga2model.schema import BBox

AXIS_TOL = 0.5  # pt: a segment is horizontal/vertical when its other extent is below this

# Many CAD exports draw curves as chains of tiny straight pieces, each its own path.
POLY_PIECE_MAX_PT = 12.0  # only pieces shorter than this can be part of a drawn curve
JOIN_TOL_PT = 0.05  # piece ends closer than this are the same point
MAX_TURN_DEG = 30.0  # a sharper bend between two pieces ends the curve (a corner)
STRAIGHT_TURN_DEG = 1.0  # every bend below this: the chain is one straight line
MIN_CURVE_PIECES = 8
CURVE_FIT_TOL = 0.03  # max distance from the fitted circle, as a fraction of its radius
MIN_CURVE_RADIUS_PT = 3.0  # smaller round chains are lettering, not drawing
MIN_ARC_SPAN_DEG = 20.0
FULL_CIRCLE_DEG = 330.0  # chains covering this much of the circle are read as whole circles
# Arcs of one circle cut apart by the lines that meet it (a shell with its nozzles): same centre
# and radius within this, and together covering this much, are read as that circle.
SAME_CIRCLE_TOL_PT = 2.0
CUT_CIRCLE_DEG = 270.0


@dataclass(frozen=True)
class Token:
    id: int
    text: str
    bbox: BBox
    vertical: bool = False
    direction: tuple[float, float] = (1.0, 0.0)
    method: str = "pdf_text"

    @property
    def cx(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2

    @property
    def cy(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2

    @property
    def height(self) -> float:
        return self.bbox[3] - self.bbox[1]

    @property
    def text_height(self) -> float:
        return self.bbox[2] - self.bbox[0] if self.vertical else self.height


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

    @cached_property  # read millions of times by the extractors: compute it once
    def length(self) -> float:
        return math.hypot(self.x1 - self.x0, self.y1 - self.y0)


@dataclass(frozen=True)
class Circle:
    cx: float
    cy: float
    r: float


@dataclass
class Page:
    document: str
    path: Path
    number: int  # 1-based
    width: float
    height: float
    tokens: list[Token] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)
    circles: list[Circle] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    raster_regions: list[BBox] = field(default_factory=list)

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


def _tokens(page: pymupdf.Page) -> list[Token]:
    textpage = page.get_textpage(flags=pymupdf.TEXTFLAGS_WORDS)
    directions = {
        (block.get("number", i), j): tuple(line["dir"])
        for i, block in enumerate(textpage.extractDICT()["blocks"])
        for j, line in enumerate(block.get("lines", []))
    }
    tokens = []
    for i, (x0, y0, x1, y1, text, block, line, _word) in enumerate(textpage.extractWORDS()):
        direction = directions.get((block, line), (1.0, 0.0))
        tokens.append(
            Token(
                id=i,
                text=text,
                bbox=(x0, y0, x1, y1),
                vertical=abs(direction[1]) > AXIS_TOL,
                direction=direction,
            )
        )
    return tokens


CIRCLE_ASPECT_TOL = 0.03  # curve extents this close to square are read as a circle
MIN_CIRCLE_POINTS = 8  # 4 bezier quarters, 2 end points each


def _circles(drawings: list[dict]) -> list[Circle]:
    """Closed curves whose curve end points span a square: circles (lines in the same path,
    such as nozzle stubs, are ignored)."""
    circles = []
    for drawing in drawings:
        points = [pt for item in drawing["items"] if item[0] == "c" for pt in (item[1], item[4])]
        if len(points) < MIN_CIRCLE_POINTS:
            continue
        x0, x1 = min(p.x for p in points), max(p.x for p in points)
        y0, y1 = min(p.y for p in points), max(p.y for p in points)
        width, height = x1 - x0, y1 - y0
        if width > 0 and abs(height / width - 1) < CIRCLE_ASPECT_TOL:
            circles.append(Circle((x0 + x1) / 2, (y0 + y1) / 2, (width + height) / 4))
    return circles


def _segments(drawings: list[dict]) -> list[Segment]:
    segments = []
    for drawing in drawings:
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


def _piece_nodes(pieces: list[Segment]) -> tuple[np.ndarray, np.ndarray]:
    """(node id of both ends of each piece, node coordinates): ends that coincide share an id,
    so pieces stored as separate paths still connect."""
    ends = np.array([(s.x0, s.y0, s.x1, s.y1) for s in pieces], dtype=float).reshape(-1, 2)
    grid = np.round(ends / JOIN_TOL_PT).astype(np.int64)
    keys = grid[:, 0] * (1 << 32) + grid[:, 1]  # one number per point: 1-D unique is faster
    _, first, ids = np.unique(keys, return_index=True, return_inverse=True)
    return ids.reshape(-1, 2), ends[first]


def _chains(ends: np.ndarray) -> list[tuple[list[int], list[int]]]:
    """(node path, piece path) of every run of pieces joined end to end; a node shared by other
    than two pieces (a fork or a loose end) stops the run."""
    end_list = ends.tolist()  # plain lists: indexing numpy one item at a time is slow
    by_node: dict[int, list[int]] = defaultdict(list)
    for piece, (a, b) in enumerate(end_list):
        if a != b:
            by_node[a].append(piece)
            by_node[b].append(piece)
    used = [False] * len(ends)

    def walk(node: int, piece: int) -> tuple[list[int], list[int]]:
        nodes, pieces = [node], []
        while True:
            used[piece] = True
            pieces.append(piece)
            a, b = end_list[piece]
            node = b if a == node else a
            nodes.append(node)
            following = [p for p in by_node[node] if not used[p]]
            if len(by_node[node]) != 2 or not following:
                return nodes, pieces
            piece = following[0]

    starts = [n for n, ps in by_node.items() if len(ps) != 2]
    loops = [n for n, ps in by_node.items() if len(ps) == 2]  # what is left after the runs
    chains = []
    for node in [*starts, *loops]:
        for piece in by_node[node]:
            if not used[piece]:
                chains.append(walk(node, piece))
    return chains


def _turns(points: list[list[float]]) -> list[float]:
    """Signed bend in degrees between consecutive pieces of a polyline (plain Python: chains are
    short and numpy's per-call cost would dominate)."""
    heading = [
        math.degrees(math.atan2(q[1] - p[1], q[0] - p[0]))
        for p, q in zip(points, points[1:], strict=False)
    ]
    return [(b - a + 180.0) % 360.0 - 180.0 for a, b in zip(heading, heading[1:], strict=False)]


def _split_at_corners(turns: list[float], n_nodes: int) -> list[slice]:
    """Node ranges of a chain between sharp bends or changes of bending side."""
    cuts = [0]
    side = 0.0
    for i, turn in enumerate(turns, start=1):
        if abs(turn) > MAX_TURN_DEG or (abs(turn) > STRAIGHT_TURN_DEG and turn * side < 0):
            cuts.append(i)
            side = 0.0
        if abs(turn) > STRAIGHT_TURN_DEG:
            side = turn
    cuts.append(n_nodes - 1)
    return [slice(a, b + 1) for a, b in zip(cuts, cuts[1:], strict=False) if b > a]


def _fit_circle(points: np.ndarray) -> Circle | None:
    """Least-squares circle through the points, if they all lie close to it."""
    x, y = points[:, 0], points[:, 1]
    lhs = np.column_stack([x, y, np.ones_like(x)])
    (d, e, f), *_ = np.linalg.lstsq(lhs, -(x * x + y * y), rcond=None)
    cx, cy = -d / 2, -e / 2
    r_squared = cx * cx + cy * cy - f
    if r_squared <= 0:
        return None
    r = math.sqrt(r_squared)
    if r < MIN_CURVE_RADIUS_PT or np.max(np.abs(np.hypot(x - cx, y - cy) - r)) > CURVE_FIT_TOL * r:
        return None
    return Circle(float(cx), float(cy), r)


def _span_deg(circle: Circle, points: np.ndarray) -> float:
    angles = np.unwrap(np.arctan2(points[:, 1] - circle.cy, points[:, 0] - circle.cx))
    return float(np.degrees(abs(angles[-1] - angles[0])))


def _join_cut_circles(arcs: list[tuple[Circle, float]]) -> list[Circle]:
    """Circles whose arcs (circle fit, span in degrees) together cover most of the way round."""
    groups: dict[tuple[int, int, int], list[tuple[Circle, float]]] = defaultdict(list)
    for arc in arcs:
        circle = arc[0]
        key = tuple(round(v / SAME_CIRCLE_TOL_PT) for v in (circle.cx, circle.cy, circle.r))
        groups[key].append(arc)
    joined = []
    for group in groups.values():
        if sum(span for _, span in group) >= CUT_CIRCLE_DEG:
            n = len(group)
            joined.append(
                Circle(
                    sum(c.cx for c, _ in group) / n,
                    sum(c.cy for c, _ in group) / n,
                    sum(c.r for c, _ in group) / n,
                )
            )
    return joined


def _rebuild_polylines(segments: list[Segment]) -> tuple[list[Segment], list[Circle]]:
    """Turn chains of tiny pieces back into what they draw: one segment for a straight run,
    a circle for a closed round run or for arcs that together go most of the way round. Other
    arcs are dropped: no reader uses them and they are most of the noise. Anything else is kept
    as it was."""
    kept, short = [], []
    for s in segments:
        (short if s.length < POLY_PIECE_MAX_PT else kept).append(s)
    if not short:
        return segments, []
    ends, node_points = _piece_nodes(short)
    # Most short pieces are lone dashes of dashed or centre lines: keep them without walking.
    degree = np.bincount(ends.ravel(), minlength=len(node_points))
    lone = (degree[ends[:, 0]] == 1) & (degree[ends[:, 1]] == 1)
    kept += [short[i] for i in np.flatnonzero(lone)]
    ends = np.where(lone[:, None], -1, ends)  # -1: no node, so the walk never reaches them
    points = node_points.tolist()
    circles, arcs = [], []
    for nodes, pieces in _chains(ends):
        if len(pieces) == 1:
            kept.append(short[pieces[0]])
            continue
        chain_points = [points[n] for n in nodes]
        chain_turns = _turns(chain_points)
        for run in _split_at_corners(chain_turns, len(nodes)):
            run_nodes, run_pieces = nodes[run], pieces[run.start : run.stop - 1]
            run_points = chain_points[run]
            turns = chain_turns[run.start : run.stop - 2]  # bends inside this run only
            if len(run_pieces) > 1 and all(abs(t) < STRAIGHT_TURN_DEG for t in turns):
                (x0, y0), (x1, y1) = run_points[0], run_points[-1]
                kept.append(Segment(x0, y0, x1, y1))
                continue
            if len(run_pieces) < MIN_CURVE_PIECES:
                kept += [short[p] for p in run_pieces]
                continue
            run_array = np.asarray(run_points)
            circle = _fit_circle(run_array)
            span = _span_deg(circle, run_array) if circle else 0.0
            closed = run_nodes[0] == run_nodes[-1]
            if circle and (closed or span >= FULL_CIRCLE_DEG):
                circles.append(circle)
            elif circle and span >= MIN_ARC_SPAN_DEG:
                arcs.append((circle, span))
            else:
                kept += [short[p] for p in run_pieces]
    return kept, circles + _join_cut_circles(arcs)


def load_pages(path: Path) -> list[Page]:
    """PDF pages with tokens + segments; images become one page without tokens."""
    pages = []
    with pymupdf.open(path) as doc:
        is_pdf = doc.is_pdf
        for page in doc:
            drawings = page.get_drawings() if is_pdf else []
            segments, polyline_circles = _rebuild_polylines(_segments(drawings))
            tokens = _tokens(page) if is_pdf else []
            recovery = recover(page, path, page.get_text("words") if is_pdf else [], len(drawings))
            # Text in fonts without a character map: decoded from known glyph orders even when
            # OCR did not run, and from OCR votes where it did.
            decoded, replaced = read_unmapped(page, recovery.words) if is_pdf else ([], [])
            if replaced:
                bare = WordBounds(replaced)
                tokens = [t for t in tokens if not bare.overlaps(t.bbox)]
            if recovery.words:
                tokens = [
                    t
                    for t in tokens
                    if keep_digital(t.text, t.bbox, recovery.regions, recovery.garbled)
                ]
            if decoded:  # exact text: added after the garbled-region filter, never through it
                next_id = max((t.id for t in tokens), default=-1) + 1
                for word in decoded:
                    tokens.append(
                        Token(
                            id=next_id,
                            text=word.text,
                            bbox=word.bbox,
                            vertical=abs(word.direction[1]) > AXIS_TOL,
                            direction=word.direction,
                        )
                    )
                    next_id += 1
            if recovery.words:
                next_id = max((t.id for t in tokens), default=-1) + 1
                bounds = WordBounds([t.bbox for t in tokens])
                for word in preferred_words(recovery.words):
                    if not any(c.isalnum() for c in word.text):
                        continue
                    if "|" in word.text and sum(c.isalnum() for c in word.text) < 3:
                        continue
                    if len(word.text) < 5 and (word.bbox[3] - word.bbox[1]) > 12 * (
                        word.bbox[2] - word.bbox[0]
                    ):
                        continue
                    if bounds.overlaps(word.bbox):
                        continue
                    tokens.append(
                        Token(
                            id=next_id,
                            text=word.text,
                            bbox=word.bbox,
                            vertical=abs(word.direction[1]) > AXIS_TOL,
                            direction=word.direction,
                            method="ocr",
                        )
                    )
                    bounds.add(word.bbox)
                    next_id += 1
            if is_pdf:
                next_id = max((t.id for t in tokens), default=-1) + 1
                for mark, box in bubble_marks(page, path, segments, [t.bbox for t in tokens]):
                    tokens.append(Token(id=next_id, text=mark, bbox=box, method="ocr"))
                    next_id += 1
            pages.append(
                Page(
                    document=path.name,
                    path=path,
                    number=page.number + 1,
                    width=page.rect.width,
                    height=page.rect.height,
                    tokens=tokens,
                    segments=segments,
                    circles=_circles(drawings) + polyline_circles,
                    warnings=[recovery.warning] if recovery.warning else [],
                    raster_regions=[
                        tuple(rect)
                        for image in page.get_images()
                        for rect in page.get_image_rects(image[0])
                    ],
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
    with pymupdf.open(path) as source:
        # Images (scans, photos) cannot be drawn on: work on an in-memory PDF copy instead.
        doc = source if source.is_pdf else pymupdf.open("pdf", source.convert_to_pdf())
        page = doc[number - 1]
        target = pymupdf.Rect(bbox)
        shape = page.new_shape()
        shape.draw_rect(target + (-2, -2, 2, 2))
        shape.finish(color=(0.9, 0.1, 0.1), width=1.2)
        shape.commit()
        clip = (target + (-pad, -pad, pad, pad)) & page.rect
        return page.get_pixmap(dpi=dpi, clip=clip).tobytes("png")
