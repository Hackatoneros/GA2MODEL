"""Recover damaged PDF text locally; cache words in original page coordinates."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import unicodedata
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pymupdf

from ga2model.config import CACHE_DIR
from ga2model.ingest.glyphs import unmapped_text_boxes
from ga2model.schema import BBox

LANGUAGE = "eng"
TILE_PT = 600.0
TILE_OVERLAP_PT = 18.0
MIN_DPI = 300
MAX_DPI = 600
MIN_TEXT_CHARS = 500
OUTLINE_DRAWINGS = 1000
BAD_TEXT_RATIO = 0.06
OCR_VERSION = "v2"
ROTATED_TEXT_VERSION = "labels-v1"
UNMAPPED_TEXT_VERSION = "unmapped-v1"  # OCR also over text in fonts without a character map
MIN_RULING_PT = 20.0
WORD_CELL_PT = 32.0
MIN_IMAGE_AREA_PT2 = 10000.0
GRID_COVERAGE = 0.65
TESSDATA_DIR = Path(os.environ.get("GA2MODEL_TESSDATA", CACHE_DIR / "tessdata"))
MEASUREMENT = re.compile(r"^(?:[Øø]|[A-Z.]{0,5})?[-+]?\d[\d.,]*(?:MM|M|°|\")?$")
# Tangent-line labels (`T.L.`, `B.T.L.`, `T.T.L.`, `L.T.I.`, `B.T.L./L.T.I.`): they say what the
# elevations next to them (`EL.+0`) are measured from, so they survive with the measurements.
_TANGENT_PART = r"(?:[BT]\.?)?T\.?L\.?|L\.?T\.?(?:[IS]\.?)?"
TANGENT_WORD = re.compile(rf"^(?:{_TANGENT_PART})(?:/(?:{_TANGENT_PART}))?$")
DIMENSION_WORDS = {
    "Ø",
    "O",
    "ID",
    "I.D.",
    "I.D",
    "TL",
    "T.L.",
    "EL",
    "EL.",
    "THK",
    "BASE",
    "RING",
    "B.C.D.",
    "BCD",
    "ANCHOR",
    "BOLTS",
    "SKIRT",
    "INSIDE",
    "OUTSIDE",
    "TANK",
    "INT.",
    "TK",
    "B.T.L.",
    "T.T.L.",
}


@dataclass
class OCRWord:
    text: str
    bbox: BBox
    direction: tuple[float, float] = (1.0, 0.0)


@dataclass
class Recovery:
    words: list[OCRWord] = field(default_factory=list)
    regions: list[BBox] = field(default_factory=list)
    warning: str | None = None
    garbled: list[BBox] = field(default_factory=list)  # regions whose vector text is unreadable


def preferred_words(words: list[OCRWord]) -> list[OCRWord]:
    """Read vertical dimensions before overlapping noise from the unrotated OCR pass."""
    return sorted(
        words,
        key=lambda w: (
            not (
                abs(w.direction[1]) > 0.5
                and MEASUREMENT.fullmatch(w.text.upper())
                and w.bbox[3] - w.bbox[1] > 2 * (w.bbox[2] - w.bbox[0])
            )
        ),
    )


class WordBounds:
    def __init__(self, boxes: list[BBox]):
        self.cells: dict[tuple[int, int], list[BBox]] = defaultdict(list)
        for box in boxes:
            self.add(box)

    def _cells(self, box: BBox):
        for x in range(int(box[0] // WORD_CELL_PT), int(box[2] // WORD_CELL_PT) + 1):
            for y in range(int(box[1] // WORD_CELL_PT), int(box[3] // WORD_CELL_PT) + 1):
                yield x, y

    def add(self, box: BBox) -> None:
        for cell in self._cells(box):
            self.cells[cell].append(box)

    def overlaps(self, box: BBox) -> bool:
        area = (box[2] - box[0]) * (box[3] - box[1])
        for cell in self._cells(box):
            for other in self.cells.get(cell, []):
                overlap = max(0, min(box[2], other[2]) - max(box[0], other[0])) * max(
                    0, min(box[3], other[3]) - max(box[1], other[1])
                )
                other_area = (other[2] - other[0]) * (other[3] - other[1])
                if overlap > 0.5 * min(area, other_area):
                    return True
        return False


def _bad_characters(text: str) -> int:
    text = unicodedata.normalize("NFKD", text)
    return sum(
        not c.isascii()
        and not unicodedata.combining(c)
        and c not in "Øø°µ’”–−"
        or ord(c) < 32
        and not c.isspace()
        for c in text
    )


def _tiles(
    page: pymupdf.Page, words: list[tuple], sparse: bool, unmapped: list[BBox]
) -> list[BBox]:
    tiles = []
    for y in range(0, math.ceil(page.rect.height), int(TILE_PT)):
        for x in range(0, math.ceil(page.rect.width), int(TILE_PT)):
            box = pymupdf.Rect(
                max(0, x - TILE_OVERLAP_PT),
                max(0, y - TILE_OVERLAP_PT),
                min(page.rect.width, x + TILE_PT + TILE_OVERLAP_PT),
                min(page.rect.height, y + TILE_PT + TILE_OVERLAP_PT),
            )
            text = " ".join(
                w[4]
                for w in words
                if box.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))
            )
            if (
                sparse
                or _bad_characters(text) / max(1, len(text)) > BAD_TEXT_RATIO
                or any(box.intersects(pymupdf.Rect(b)) for b in unmapped)
            ):
                tiles.append(tuple(box))
    for image in page.get_images():
        for placed in page.get_image_rects(image[0]):
            # CAD exports leave images placed off the sheet: only the visible part can be read.
            rect = placed & page.rect
            if rect.is_empty or rect.get_area() < MIN_IMAGE_AREA_PT2:
                continue
            for y in range(int(rect.y0), math.ceil(rect.y1), int(TILE_PT)):
                for x in range(int(rect.x0), math.ceil(rect.x1), int(TILE_PT)):
                    box = pymupdf.Rect(
                        max(rect.x0, x - TILE_OVERLAP_PT),
                        max(rect.y0, y - TILE_OVERLAP_PT),
                        min(rect.x1, x + TILE_PT + TILE_OVERLAP_PT),
                        min(rect.y1, y + TILE_PT + TILE_OVERLAP_PT),
                    )
                    if not any(pymupdf.Rect(existing).contains(box) for existing in tiles):
                        tiles.append(tuple(box))
    return tiles


def _ocr_region(
    page: pymupdf.Page,
    box: BBox,
    dpi: int,
    angle: int,
    tessdata: str,
    rulings: list[tuple[float, float, float, float]],
) -> list[OCRWord]:
    scale = dpi / 72
    matrix = pymupdf.Matrix(scale, scale).prerotate(angle)
    pixmap = page.get_pixmap(matrix=matrix, clip=pymupdf.Rect(box), alpha=False)
    origin = (pixmap.x, pixmap.y)
    pixels = (
        np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width, 3).copy()
    )
    for x0, y0, x1, y1 in rulings:
        start = pymupdf.Point(x0, y0) * matrix
        end = pymupdf.Point(x1, y1) * matrix
        left, right = sorted((round(start.x - origin[0]), round(end.x - origin[0])))
        top, bottom = sorted((round(start.y - origin[1]), round(end.y - origin[1])))
        thickness = max(1, round(scale * 0.25))
        if right < 0 or left >= pixmap.width or bottom < 0 or top >= pixmap.height:
            continue
        pixels[
            max(0, top - thickness) : min(pixmap.height, bottom + thickness + 1),
            max(0, left - thickness) : min(pixmap.width, right + thickness + 1),
        ] = 255
    if page.get_images():
        dark = pixels.min(axis=2) < 180
        rows = np.flatnonzero(dark.mean(axis=1) >= GRID_COVERAGE)
        columns = np.flatnonzero(dark.mean(axis=0) >= GRID_COVERAGE)
        for offset in (-1, 0, 1):
            pixels[np.clip(rows + offset, 0, pixmap.height - 1)] = 255
            pixels[:, np.clip(columns + offset, 0, pixmap.width - 1)] = 255
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap.width, pixmap.height, pixels.tobytes(), False)
    pixmap.set_dpi(dpi, dpi)
    result = []
    with pymupdf.open(stream=pixmap.pdfocr_tobytes(language=LANGUAGE, tessdata=tessdata)) as pdf:
        for x0, y0, x1, y1, text, *_ in pdf[0].get_text("words"):
            if (
                angle
                and not MEASUREMENT.fullmatch(text.upper())
                and text.upper() not in DIMENSION_WORDS
            ):
                continue
            rect = (
                pymupdf.Rect(
                    x0 * scale + origin[0],
                    y0 * scale + origin[1],
                    x1 * scale + origin[0],
                    y1 * scale + origin[1],
                )
                * ~matrix
            )
            direction = (0.0, -1.0) if angle == 90 else (1.0, 0.0)
            result.append(OCRWord(text, tuple(rect), direction))
    return result


def _rulings(page: pymupdf.Page) -> list[tuple[float, float, float, float]]:
    result = []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                a, b = item[1], item[2]
                if max(abs(a.x - b.x), abs(a.y - b.y)) >= MIN_RULING_PT and (
                    abs(a.x - b.x) < 0.1 or abs(a.y - b.y) < 0.1
                ):
                    result.append((a.x, a.y, b.x, b.y))
            elif item[0] == "re":
                r = item[1]
                if r.width >= MIN_RULING_PT and r.height >= MIN_RULING_PT:
                    result.extend(
                        [
                            (r.x0, r.y0, r.x1, r.y0),
                            (r.x0, r.y1, r.x1, r.y1),
                            (r.x0, r.y0, r.x0, r.y1),
                            (r.x1, r.y0, r.x1, r.y1),
                        ]
                    )
    return result


def recover(page: pymupdf.Page, path: Path, words: list[tuple], drawing_count: int) -> Recovery:
    if not words and not drawing_count and not page.get_images():
        return Recovery()
    chars = sum(len(w[4]) for w in words)
    sparse = not words or chars < MIN_TEXT_CHARS and drawing_count > OUTLINE_DRAWINGS
    unmapped = unmapped_text_boxes(page)
    boxes = _tiles(page, words, sparse, unmapped)
    if not boxes:
        return Recovery()
    try:
        tessdata = (
            pymupdf.get_tessdata(str(TESSDATA_DIR))
            if TESSDATA_DIR.exists()
            else pymupdf.get_tessdata()
        )
    except RuntimeError:
        return Recovery(
            warning="unreadable text: run uv run python scripts/setup_ocr.py for local OCR"
        )
    model = Path(tessdata) / f"{LANGUAGE}.traineddata"
    if not model.is_file():
        return Recovery(warning="OCR language data missing: run uv run python scripts/setup_ocr.py")
    fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
    bad_text = _bad_characters(" ".join(w[4] for w in words)) / max(1, chars) > BAD_TEXT_RATIO
    rotated = sparse or bad_text
    version = OCR_VERSION + ("-raster-v1" if page.get_images() else "")
    if unmapped:
        version += f"-{UNMAPPED_TEXT_VERSION}"
    if rotated:
        version += f"-{ROTATED_TEXT_VERSION}"
    key = f"{version}-{fingerprint}-{page.number}-{pymupdf.VersionBind}"
    cache = CACHE_DIR / "ocr" / f"{hashlib.sha256(key.encode()).hexdigest()}.json"
    if cache.exists():
        data = json.loads(cache.read_text())
        regions = [tuple(b) for b in data["regions"]]
        return Recovery(
            [OCRWord(**w) for w in data["words"]], regions, garbled=_garbled(words, regions)
        )
    heights = sorted(min(w[2] - w[0], w[3] - w[1]) for w in words)
    font_height = heights[len(heights) // 2] if heights else 8
    dpi = min(MAX_DPI, max(MIN_DPI, int(72 * 16 / max(1, font_height))))
    recovered = []
    rulings = _rulings(page)
    for box in boxes:
        for angle in (0, 90) if rotated else (0,):
            recovered.extend(_ocr_region(page, box, dpi, angle, tessdata, rulings))
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=cache.parent, delete=False) as temporary:
        json.dump({"words": [asdict(w) for w in recovered], "regions": boxes}, temporary)
    Path(temporary.name).replace(cache)
    return Recovery(recovered, boxes, garbled=_garbled(words, boxes))


def _inside(box: BBox, regions: list[BBox]) -> bool:
    centre = pymupdf.Point((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    return any(pymupdf.Rect(r).contains(centre) for r in regions)


def _garbled(words: list[tuple], regions: list[BBox]) -> list[BBox]:
    """OCR regions whose own vector text decodes badly: there, a font with a broken encoding can
    also yield plain-ASCII nonsense, so only measurement-shaped vector text is trusted."""
    garbled = []
    for region in regions:
        text = " ".join(w[4] for w in words if _inside(tuple(w[:4]), [region]))
        if _bad_characters(text) / max(1, len(text)) > BAD_TEXT_RATIO:
            garbled.append(region)
    return garbled


def keep_digital(text: str, box: BBox, regions: list[BBox], garbled: list[BBox]) -> bool:
    """Whether a vector word survives next to the OCR words of a recovered region.

    Vector text that decodes cleanly is exact, so it is kept wherever its font reads well
    (a raster table with a text overlay, a sparse page). In a region of garbled text only
    readable measurements and the tangent-line labels that frame them are kept: they remain more
    precise than OCR, including rotated ones."""
    if not _inside(box, regions):
        return True
    if _bad_characters(text):
        return False
    if not _inside(box, garbled):
        return True
    word = text.upper()
    return bool(MEASUREMENT.fullmatch(word) or TANGENT_WORD.match(word)) or word in DIMENSION_WORDS
