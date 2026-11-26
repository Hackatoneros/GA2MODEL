"""Read vector text drawn with a font that carries no character map.

Some CAD and office exports embed fonts without a ToUnicode table: the PDF then gives glyph
numbers where characters should be (`>tE Z& #300` drawn, `LWN RF #300` meant), although every
glyph sits at its exact place. The glyph -> character table is not in the file, but the page
shows it: OCR words are laid over the glyphs they cover and each glyph takes the character
most OCR words agree on. Words whose glyphs are all known are then read from the vector text,
exact in position and free of OCR misreadings; the rest stay with OCR.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass

import pymupdf

from ga2model.schema import BBox

UNMAPPED_FONT_KINDS = {"Type0", "Type3"}  # fonts that can come without a character map
SPACE_GLYPH = "\x03"  # TrueType convention: glyph 3 is the space
MIN_VOTES = 3
MIN_SHARE = 0.8  # of a glyph's votes for one character: OCR confuses 0/O, 1/l/I, 5/S
WORD_GAP = 0.3  # of the font size: a wider gap between glyphs starts a new word
AXIS_TOL = 0.5


@dataclass(frozen=True)
class Glyph:
    family: str
    code: str
    bbox: BBox
    size: float

    @property
    def cx(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2

    @property
    def cy(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2


@dataclass(frozen=True)
class DecodedWord:
    text: str
    bbox: BBox
    direction: tuple[float, float]


def _family(font: str) -> str:
    """`ABCDEF+Calibri,Bold` -> `Calibri`: the weights of one family share their glyph order."""
    return font.split("+")[-1].split(",")[0]


def _unmapped_families(page: pymupdf.Page) -> set[str]:
    doc = page.parent
    return {
        # A nameless font is known in the text spans by its kind and object number.
        _family(name) if name else f"{kind} ({xref} 0 R)"
        for xref, _ext, kind, name, *_ in page.get_fonts(full=True)
        if kind in UNMAPPED_FONT_KINDS and doc.xref_get_key(xref, "ToUnicode")[0] == "null"
    }


def _lines(page: pymupdf.Page, families: set[str]) -> list[tuple[tuple[float, float], list]]:
    """Per text line: its direction and its runs of glyphs in unmapped fonts (a run ends where
    a mapped font takes over)."""
    lines = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            runs: list[list[Glyph]] = [[]]
            for span in line["spans"]:
                family = _family(span["font"])
                if family not in families:
                    runs.append([])
                    continue
                runs[-1] += [
                    Glyph(family, char["c"], tuple(char["bbox"]), span["size"])
                    for char in span["chars"]
                ]
            lines.append((tuple(line["dir"]), [run for run in runs if run]))
    return lines


def _covered(inked: list[Glyph], centres: list[float], word) -> list[Glyph]:
    x0, y0, x1, y1 = word.bbox
    return [
        g for g in inked[bisect_left(centres, x0) : bisect_right(centres, x1)] if y0 <= g.cy <= y1
    ]


def _vote(glyphs: list[Glyph], ocr_words: list, blanks: set[tuple[str, str]]) -> dict:
    """Per (family, glyph), how often each character was read over it: only by horizontal OCR
    words that cover exactly as many inked glyphs of one family as they have characters."""
    inked = sorted((g for g in glyphs if (g.family, g.code) not in blanks), key=lambda g: g.cx)
    centres = [g.cx for g in inked]
    votes: dict[tuple[str, str], Counter] = defaultdict(Counter)
    for word in ocr_words:
        if abs(word.direction[1]) > AXIS_TOL:
            continue
        under = _covered(inked, centres, word)
        if len(under) != len(word.text) or len({g.family for g in under}) != 1:
            continue
        for glyph, char in zip(under, word.text, strict=True):
            votes[glyph.family, glyph.code][char] += 1
    return votes


def _blanks(glyphs: list[Glyph], ocr_words: list, votes: dict, table: dict) -> set:
    """Glyphs that draw nothing (spaces of any width): OCR words never count them, so a word
    only matches its glyphs once the glyphs of that one unread number are left out. A glyph
    read as a character more often than it was skipped is ink, not a blank."""
    inked = sorted(glyphs, key=lambda g: g.cx)
    centres = [g.cx for g in inked]
    skipped: Counter = Counter()
    for word in ocr_words:
        if abs(word.direction[1]) > AXIS_TOL:
            continue
        under = _covered(inked, centres, word)
        unread = {(g.family, g.code) for g in under} - set(table)
        if len(unread) == 1 and len(under) - len(word.text) == sum(
            (g.family, g.code) in unread for g in under
        ):
            skipped[unread.pop()] += 1
    return {
        key
        for key, count in skipped.items()
        if count >= MIN_VOTES and count > sum(votes.get(key, {}).values())
    }


def _table(votes: dict) -> dict[tuple[str, str], str]:
    table = {}
    for key, counted in votes.items():
        char, top = counted.most_common(1)[0]
        total = sum(counted.values())
        if total >= MIN_VOTES and top / total >= MIN_SHARE:
            table[key] = char
    return table


def _learn(glyphs: list[Glyph], ocr_words: list) -> tuple[dict[tuple[str, str], str], set]:
    """(family, glyph) -> character, and the blank glyphs. Two rounds: the blanks found with
    the first table let the words around them line up in the second."""
    blanks = {(family, SPACE_GLYPH) for family in {g.family for g in glyphs}}
    votes = _vote(glyphs, ocr_words, blanks)
    blanks |= _blanks([g for g in glyphs if g.code != SPACE_GLYPH], ocr_words, votes, _table(votes))
    return _table(_vote(glyphs, ocr_words, blanks)), blanks


def _words(run: list[Glyph], blanks: set, horizontal: bool) -> list[list[Glyph]]:
    """A space glyph or a gap wider than `WORD_GAP` ends a word; narrower blanks vanish."""
    words: list[list[Glyph]] = [[]]
    for glyph in run:
        if glyph.code == SPACE_GLYPH:
            words.append([])
            continue
        if (glyph.family, glyph.code) in blanks:
            continue
        last = words[-1][-1] if words[-1] else None
        if last and horizontal and glyph.bbox[0] - last.bbox[2] > WORD_GAP * glyph.size:
            words.append([])
        words[-1].append(glyph)
    return [word for word in words if word]


def unmapped_text_boxes(page: pymupdf.Page) -> list[BBox]:
    """Where the page draws text in fonts without a character map: OCR must read there, since
    the vector text is glyph numbers that can look like plain punctuation (`! "#$ %!`)."""
    families = _unmapped_families(page)
    if not families:
        return []
    return [_union([g.bbox for g in run]) for _dir, runs in _lines(page, families) for run in runs]


def read_unmapped(page: pymupdf.Page, ocr_words: list) -> tuple[list[DecodedWord], list[BBox]]:
    """The words of unmapped fonts that decode fully, and the boxes of every run of such text:
    there the raw vector words are glyph numbers, not text. OCR reads every such run
    (`unmapped_text_boxes`), so a family that could not be learned is left to OCR."""
    families = _unmapped_families(page)
    if not families or not ocr_words:
        return [], []
    lines = _lines(page, families)
    table, blanks = _learn([g for _dir, runs in lines for run in runs for g in run], ocr_words)
    learned = {family for family, _code in table}
    decoded, replaced = [], []
    for direction, runs in lines:
        for run in runs:
            replaced.append(_union([g.bbox for g in run]))
            if run[0].family not in learned:
                continue
            for word in _words(run, blanks, horizontal=abs(direction[1]) <= AXIS_TOL):
                chars = [table.get((g.family, g.code)) for g in word]
                if all(chars):
                    box = _union([g.bbox for g in word])
                    decoded.append(DecodedWord("".join(chars), box, direction))
    return decoded, replaced


def _union(boxes: list[BBox]) -> BBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )
