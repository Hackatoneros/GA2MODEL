"""Decode PDF text whose font has no character map, so extraction returns glyph ids.

Excel tables pasted into a CAD drawing often embed Calibri subsets with Identity-H encoding and no
ToUnicode map. Text extraction then returns each glyph's id as if it were a character: `ϭϬϴϱϮ`
for `10852`, `^ŚĞůů` for `Shell`. The page looks fine and the text is exact once each glyph id is
mapped back to its character. The map comes from, in order:

1. the embedded font's own cmap, when the subset kept one;
2. the glyph order of the same font (`glyph_tables/<font>.json`, built from an installed copy by
   `scripts/build_glyph_tables.py`).

Maps cover ASCII, Latin-1 and the technical symbols of drawings only: font versions differ in
their rarer glyphs, and a wrong letter would be silent. A glyph id missing from the map is
dropped: in the TR drawings the only one is a blank spacer that some exports add after
punctuation drawn with no advance (`16,` + spacer + `6`). Words are then split by the gaps
between glyphs, per line and across spans (a size like `1-1/2"` spans two), with positions from
the PDF itself, so they stay exact.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pymupdf

from ga2model.schema import BBox

TABLE_DIR = Path(__file__).parent / "glyph_tables"
SUBSET_PREFIX = re.compile(r"^[A-Z]{6}\+")
# A font whose spans have more unreadable characters than this extracts as glyph ids.
GARBLED_SHARE = 0.3
REGION_PAD_PT = 0.5
WORD_GAP = 0.3  # a gap wider than this many font sizes between two glyphs separates words

# Characters a glyph map is built for, in priority order (the first character found for a glyph id
# wins): ASCII, Latin-1, then punctuation and technical symbols seen on drawings.
CANDIDATES: tuple[int, ...] = (
    *range(32, 127),
    *range(160, 256),
    *range(0x2010, 0x2028),
    0x2030, 0x2032, 0x2033, 0x20AC, 0x2116, 0x2122, 0x2190, 0x2191, 0x2192, 0x2193,
    0x2205, 0x2212, 0x2248, 0x2260, 0x2264, 0x2265, 0x2300, 0x03A9, 0x03BC,
)  # fmt: skip


@dataclass(frozen=True)
class Word:
    text: str
    bbox: BBox
    direction: tuple[float, float]


@dataclass
class Decoded:
    words: list[Word]
    regions: list[BBox]  # the decoded spans: extracted words inside them are replaced


def font_key(name: str) -> str:
    """`BMOEFN+Calibri,Bold` -> `calibri-bold`, `Arial-BoldMT` -> `arial-bold`."""
    name = SUBSET_PREFIX.sub("", name).lower().replace(",", "-")
    return re.sub(r"mt(?=$|-)", "", name)


def glyph_map(font: pymupdf.Font) -> dict[int, str]:
    """Glyph id -> character from a font's own cmap (empty when the cmap was stripped)."""
    inverse: dict[int, str] = {}
    for codepoint in CANDIDATES:
        gid = font.has_glyph(codepoint)
        if gid and gid not in inverse:
            inverse[gid] = chr(codepoint)
    return inverse


@cache
def _table(key: str) -> dict[int, str]:
    path = TABLE_DIR / f"{key}.json"
    if not path.exists():
        return {}
    return {int(gid): char for gid, char in json.loads(path.read_text())["map"].items()}


def _embedded(doc: pymupdf.Document, xref: int) -> dict[int, str]:
    _, _, _, buffer = doc.extract_font(xref)
    return glyph_map(pymupdf.Font(fontbuffer=buffer)) if buffer else {}


def _candidate_maps(doc: pymupdf.Document, page: pymupdf.Page) -> dict[str, dict[int, str]]:
    """Span font name -> glyph id map, for Identity-H fonts without a ToUnicode map."""
    maps = {}
    for xref, _ext, _type, basefont, _name, encoding, *_ in page.get_fonts():
        if encoding != "Identity-H" or doc.xref_get_key(xref, "ToUnicode")[0] != "null":
            continue
        mapping = _embedded(doc, xref) or _table(font_key(basefont))
        if mapping:
            maps[SUBSET_PREFIX.sub("", basefont)] = mapping
    return maps


def _unreadable(text: str) -> int:
    return sum(not (32 <= ord(c) < 127 or 160 <= ord(c) < 256) for c in text)


def _garbled_fonts(spans: list[dict]) -> set[str]:
    """Fonts whose extracted text is mostly unreadable, i.e. glyph ids rather than characters."""
    totals: dict[str, list[int]] = {}
    for span in spans:
        text = "".join(c["c"] for c in span["chars"])
        bad, total = totals.setdefault(span["font"], [0, 0])
        totals[span["font"]] = [bad + _unreadable(text), total + len(text)]
    return {font for font, (bad, total) in totals.items() if total and bad / total > GARBLED_SHARE}


def _line_words(spans: list[dict], maps: dict[str, dict[int, str]], direction) -> list[Word]:
    """Words of one line, joined across its spans: a size like `1-1/2"` can span two of them."""
    words: list[Word] = []
    text: list[str] = []
    boxes: list[BBox] = []

    def flush() -> None:
        if text:
            words.append(Word("".join(text), _union(boxes), direction))
        text.clear()
        boxes.clear()

    for span in spans:
        mapping, size = maps[span["font"]], span["size"]
        for char in span["chars"]:
            box = tuple(char["bbox"])
            decoded = mapping.get(ord(char["c"]))
            if decoded is None:
                continue
            if decoded.isspace():
                flush()
                continue
            if boxes and box[0] - boxes[-1][2] > WORD_GAP * size:
                flush()
            text.append(decoded)
            boxes.append(box)
    flush()
    return words


def _union(boxes: list[BBox]) -> BBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def decode_glyph_ids(doc: pymupdf.Document, page: pymupdf.Page) -> Decoded:
    maps = _candidate_maps(doc, page)
    if not maps:
        return Decoded([], [])
    lines = [
        (tuple(line["dir"]), [s for s in line["spans"] if s["font"] in maps and s["chars"]])
        for block in page.get_text("rawdict")["blocks"]
        for line in block.get("lines", [])
    ]
    garbled = _garbled_fonts([span for _, spans in lines for span in spans])
    words: list[Word] = []
    regions: list[BBox] = []
    pad = REGION_PAD_PT
    for direction, spans in lines:
        spans = [s for s in spans if s["font"] in garbled]
        if not spans:
            continue
        regions += [
            (s["bbox"][0] - pad, s["bbox"][1] - pad, s["bbox"][2] + pad, s["bbox"][3] + pad)
            for s in spans
        ]
        words += _line_words(spans, maps, direction)
    return Decoded(words, regions)
