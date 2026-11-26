"""Nozzle marks drawn as vector strokes inside hexagonal bubbles, read by OCR.

Some GAs draw the text of their nozzle bubbles (`N1`, `N4B`) as outlines instead of text, so the
page has the hexagon and no word inside it: every nozzle of the sheet stays unnamed and its
callouts unplaced. A hexagon is four short slanted sides (about 60 degrees) around an empty
middle; its inside is rendered and read, and kept only when it reads as a mark. Pages whose
bubbles carry real text are untouched (a hexagon with a word inside is skipped).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from pathlib import Path

import pymupdf

from ga2model.config import CACHE_DIR
from ga2model.ingest.ocr import LANGUAGE, TESSDATA_DIR
from ga2model.schema import BBox

VERSION = "bubble-marks-v4"
SLOPE = (1.4, 2.1)  # |dy/dx| of a hexagon's slanted sides
SIDE_PT = (4.0, 20.0)
SIZE_PT = (10.0, 45.0)  # hexagon width
ASPECT = (0.9, 1.8)  # width / height
SNAP_PT = 1.0  # sides of one hexagon meet within this
# Shares of width / height cut off to drop the hexagon's own outline: a deep cut clips long
# marks (`N10` reads `N1`), a shallow one lets the outline in; the longest mark read wins.
INSETS = ((0.22, 0.12), (0.12, 0.12))
DPI = 600
MARK = re.compile(r"[A-Z]{1,3}\d{1,3}[A-Z]?")


def _vertices(segments) -> tuple[list[tuple], list[tuple]]:
    """Left and right points of hexagons: two slanted sides meeting at one point, both going
    right (a left vertex) or both left (a right vertex), one up and one down. (x, y, top,
    bottom) each."""
    ends: dict[tuple[float, float], list[tuple[float, float]]] = defaultdict(list)
    for seg in segments:
        dx, dy = abs(seg.x1 - seg.x0), abs(seg.y1 - seg.y0)
        if not dx or not SLOPE[0] <= dy / dx <= SLOPE[1]:
            continue
        if not SIDE_PT[0] <= math.hypot(dx, dy) <= SIDE_PT[1]:
            continue
        a, b = (seg.x0, seg.y0), (seg.x1, seg.y1)
        ends[_snap(a)].append(b)
        ends[_snap(b)].append(a)
    left, right = [], []
    for (x, y), others in ends.items():
        for i, p in enumerate(others):
            for q in others[i + 1 :]:
                if (p[1] - y) * (q[1] - y) >= 0:
                    continue  # one side must go up and the other down
                top, bottom = min(p[1], q[1]), max(p[1], q[1])
                if p[0] > x and q[0] > x:
                    left.append((x, y, top, bottom))
                elif p[0] < x and q[0] < x:
                    right.append((x, y, top, bottom))
    return left, right


def _snap(point: tuple[float, float]) -> tuple[float, float]:
    return (round(point[0] / SNAP_PT) * SNAP_PT, round(point[1] / SNAP_PT) * SNAP_PT)


def hexagons(segments) -> list[BBox]:
    """Boxes of hexagonal bubbles: a left vertex and the nearest right vertex at the same
    height with the same top and bottom, a bubble's width apart."""
    left, right = _vertices(segments)
    found = []
    for x, y, top, bottom in left:
        match = [
            r
            for r in right
            if SIZE_PT[0] <= r[0] - x <= SIZE_PT[1]
            and abs(r[1] - y) <= SNAP_PT
            and abs(r[2] - top) <= SNAP_PT
            and abs(r[3] - bottom) <= SNAP_PT
        ]
        if match:
            r = min(match, key=lambda r: r[0] - x)
            width, height = r[0] - x, bottom - top
            if height and ASPECT[0] <= width / height <= ASPECT[1]:
                found.append((x, top, r[0], bottom))
    return found


def _tessdata() -> str | None:
    try:
        path = (
            pymupdf.get_tessdata(str(TESSDATA_DIR))
            if TESSDATA_DIR.exists()
            else pymupdf.get_tessdata()
        )
    except RuntimeError:
        return None
    return path if (Path(path) / f"{LANGUAGE}.traineddata").is_file() else None


def _read(page: pymupdf.Page, box: BBox, inset: tuple[float, float], tessdata: str) -> str:
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    clip = pymupdf.Rect(x0 + inset[0] * w, y0 + inset[1] * h, x1 - inset[0] * w, y1 - inset[1] * h)
    pixmap = page.get_pixmap(dpi=DPI, clip=clip, alpha=False)
    pixmap.set_dpi(DPI, DPI)
    with pymupdf.open(stream=pixmap.pdfocr_tobytes(language=LANGUAGE, tessdata=tessdata)) as pdf:
        return "".join(w[4] for w in pdf[0].get_text("words"))


def bubble_marks(
    page: pymupdf.Page, path: Path, segments, token_boxes: list[BBox]
) -> list[tuple[str, BBox]]:
    """(mark, hexagon box) of the bubbles with no word inside whose drawn text reads as a mark."""
    empty = [
        box
        for box in hexagons(segments)
        if not any(
            box[0] <= (t[0] + t[2]) / 2 <= box[2] and box[1] <= (t[1] + t[3]) / 2 <= box[3]
            for t in token_boxes
        )
    ]
    if not empty:
        return []
    fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
    key = f"{VERSION}-{fingerprint}-{page.number}-{pymupdf.VersionBind}"
    cache = CACHE_DIR / "ocr" / f"{hashlib.sha256(key.encode()).hexdigest()}.json"
    if cache.exists():
        return [(m, tuple(b)) for m, b in json.loads(cache.read_text())]
    tessdata = _tessdata()
    if tessdata is None:
        return []
    found = []
    for box in empty:
        reads = [re.sub(r"[^A-Z0-9]", "", _read(page, box, i, tessdata).upper()) for i in INSETS]
        marks = [text for text in reads if MARK.fullmatch(text)]
        if marks:
            found.append((max(marks, key=len), box))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(found))
    return found
