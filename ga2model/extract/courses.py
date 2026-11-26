"""Shell and skirt courses: the rings of plates the shell is built from, bottom first.

Two ways documents state them:
- a sketch labels each course along the vessel with `length x thickness` (`2950X18 thk`,
  `4550x26`), one label per course stacked in the order the courses are; labels next to the
  word `SKIRT` are skirt courses, each with the grade written beside it (`SA-283-C`);
- a tank data sheet lists them by number (`1. 2500W x 14 Thk mm`, course 1 at the bottom) and
  gives their material by range (`Shell, Course _3__ to __4_ EN S275 J0 / 10`);
- a side view dimensions each course in a column of rotated lengths, one after the other, with
  the plate thickness written inside each course (`2460` | `14,5` pointing at the shell);
- a GA's bill of materials lists every rolled ring with its plate size, shell and skirt alike
  (`ESP. 18 x 3223 x 13094` thickness x length x developed width, `26 THK x CRIC. 14847 x 3000
  LG.`). Which rings are shell and which skirt follows from the tangent length: see `bom_courses`.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from ga2model.extract.candidates import Candidate
from ga2model.extract.layout import rows, text_of
from ga2model.extract.units import normalize, to_float
from ga2model.extract.vocab import material_grade
from ga2model.ingest import Page, Token, union_bbox
from ga2model.schema import Source

SKETCH_LABEL = re.compile(r"^(\d{3,5})\s*X\s*(\d{1,3}(?:[.,]\d)?)$")
LISTED_COURSE = re.compile(
    r"(?<![\d.])(\d{1,2})\.\s*(\d{3,5})\s*W\s*X\s*(\d{1,3}(?:[.,]\d+)?)\s*THK"
)
COURSE_MATERIAL = re.compile(
    r"SHELL,?\s*COURSE\s*_*\s*(\d{1,2})\s*_*\s*TO\s*_*\s*(\d{1,2})\s*_*\s*(.+?)\s*/\s*\d"
)
# Bill of materials rows of rolled rings (thickness, length, developed width), two layouts.
BOM_RING = re.compile(
    r"\b(?P<lang>ESP|THK)\.?\s*(?P<thk>\d{1,3}(?:[.,]\d+)?)\s*X\s*(?P<len>\d{3,5})\s*X\s*"
    r"(?P<width>\d{4,6})\b"
)
BOM_RING_CIRC = re.compile(
    r"(?P<thk>\d{1,3}(?:[.,]\d+)?)\s*THK\.?\s*X\s*C(?:RI|IR)C\.?\s*(?P<width>\d{4,6})\s*X\s*"
    r"(?P<len>\d{3,5})\s*LG"
)
# A course length dimensioned over its plate thickness (`5460` over `THK./ESP.= 14 + 3 CLAD.`,
# the `+` sometimes drawn as lines).
CHAIN_THICKNESS = re.compile(
    r"(?:THK|ESP)\S*\s*=\s*(?P<thk>\d{1,3}(?:[.,]\d+)?)\s*\+?\s*(?P<clad>\d{1,2}(?:[.,]\d+)?)?"
    r"\s*CLAD"
)
CHAIN_ABOVE = 2.0  # text heights between a course length and the thickness under it
MIN_COURSE_MM = 300.0
SAME_RING_ROWS = 2.5  # text heights: a bilingual row (ESP. then THK.) is one ring
RING_DIAMETER_TOL = 0.05  # rings of one vessel: inside diameters within this share
STRAIGHT_FLANGE_SHARE = 0.02  # shell rings may stop short of TL-TL by the heads' straight flanges
SKIRT_SHORT_SHARE = 0.1  # skirt rings may stop short of the support height (joined to the head)
MIN_COURSES = 2  # one label alone is not a stack of courses
MIN_LENGTH_TO_THICKNESS = 20
COLUMN_TOL = 1.5  # text heights: labels of one stack are aligned this close across it
# Side view course column: thickness labels this many text heights right of the lengths, plate
# thicknesses in this range.
SIDE_THICKNESS_REACH = 10.0
PLAIN_LENGTH = re.compile(r"\d{3,5}")
# A rotated thickness callout of a vessel drawn lying (`13` over `10+3 CLAD.`) says what it is.
THICKNESS_WORDS = re.compile(r"CLAD|THK|ESP|\d+\s*\+\s*\d+")
CALLOUT_REACH = 3.0  # text heights from a thickness to the words that name it
LYING_LENGTH_REACH = 10.0  # text heights above a lying course's thickness to its length
SIDE_THICKNESS = re.compile(r"\d{1,2}(?:[.,]\d)?")
PLATE_MM = (3.0, 60.0)
MIN_SIDE_COURSES = 3
SKIRT_REACH = 4.0  # text heights from a label to the `SKIRT` word and to its grade


def _source(page: Page, tokens: list[Token], component: str) -> Source:
    return Source(
        document=page.document,
        page=page.number,
        bbox=union_bbox([t.bbox for t in tokens]),
        raw_text=text_of(tokens),
        method="ocr" if any(t.method == "ocr" for t in tokens) else "pdf_text",
        component=component,
    )


def _distance(a: Token, b: Token) -> float:
    return math.hypot(a.cx - b.cx, a.cy - b.cy)


def _stacks(labels: list[Token]) -> list[list[Token]]:
    """Labels written along the stack they form, first course first: vertical text stacked
    up the page (the bottom course lowest), horizontal text stacked left to right."""
    stacks: list[list[Token]] = []
    for label in labels:
        across = label.cx if label.vertical else label.cy
        home = next(
            (
                s
                for s in stacks
                if s[0].vertical == label.vertical
                and abs((s[0].cx if label.vertical else s[0].cy) - across)
                < COLUMN_TOL * label.text_height
            ),
            None,
        )
        if home is None:
            stacks.append([label])
        else:
            home.append(label)
    return [
        sorted(s, key=lambda t: -t.cy if t.vertical else t.cx)
        for s in stacks
        if len(s) >= MIN_COURSES
    ]


def _plate(token: Token) -> bool:
    """`length x thickness` of a plate ring: openings and pads (`200X200`, `150X50`) are not
    many times longer than they are thick."""
    match = SKETCH_LABEL.match(normalize(token.text))
    if not match:
        return False
    length, thickness = (to_float(g) for g in match.groups())
    return bool(length and thickness) and length >= MIN_LENGTH_TO_THICKNESS * thickness


def _sketch_courses(page: Page) -> list[Candidate]:
    labels = [t for t in page.tokens if _plate(t)]
    skirt_words = [t for t in page.tokens if "SKIRT" in normalize(t.text)]
    grades = [(t, grade) for t in page.tokens if (grade := material_grade(normalize(t.text)))]
    found = []
    for stack in _stacks(labels):
        reach = SKIRT_REACH * max(t.text_height for t in stack)
        near_skirt = sum(any(_distance(t, w) <= reach for w in skirt_words) for t in stack)
        group = "support" if near_skirt * 2 > len(stack) else "shell"
        component = "skirt" if group == "support" else "shell"
        for number, label in enumerate(stack, start=1):
            length, thickness = SKETCH_LABEL.match(normalize(label.text)).groups()
            source = _source(page, [label], component)
            base = f"{group}.courses.{number}"
            found += [
                Candidate(f"{base}.length", to_float(length), "mm", source, "label"),
                Candidate(f"{base}.thickness", to_float(thickness), "mm", source, "label"),
            ]
            near = [(t, g) for t, g in grades if _distance(t, label) <= reach]
            if group == "support" and near:
                token, grade = min(near, key=lambda item: _distance(item[0], label))
                grade_source = _source(page, [token], component)
                found.append(Candidate(f"{base}.material", grade, None, grade_source, "label"))
    return found


def _spans(row: list[Token], pattern: re.Pattern) -> list[tuple[re.Match, list[Token]]]:
    """Matches of `pattern` in the row's text, each with the tokens it covers."""
    text = text_of(row).upper()
    starts, at = [], 0
    for token in row:
        starts.append(at)
        at += len(token.text) + 1
    out = []
    for match in pattern.finditer(text):
        covered = [
            t
            for t, start in zip(row, starts, strict=True)
            if start < match.end() and start + len(t.text) > match.start()
        ]
        out.append((match, covered))
    return out


def _listed_courses(page: Page) -> list[Candidate]:
    found = []
    for row in rows(page.tokens):
        for match, tokens in _spans(row, LISTED_COURSE):
            number, length, thickness = match.groups()
            source = _source(page, tokens, "shell")
            base = f"shell.courses.{int(number)}"
            found += [
                Candidate(f"{base}.length", to_float(length), "mm", source, "table"),
                Candidate(f"{base}.thickness", to_float(thickness), "mm", source, "table"),
            ]
        for match, tokens in _spans(row, COURSE_MATERIAL):
            first, last, raw = int(match.group(1)), int(match.group(2)), match.group(3)
            material = material_grade(normalize(raw)) or " ".join(raw.split())
            source = _source(page, tokens, "shell")
            found += [
                Candidate(f"shell.courses.{n}.material", material, None, source, "table")
                for n in range(first, last + 1)
            ]
    return found


def course_candidates(page: Page) -> list[Candidate]:
    return _sketch_courses(page) + _listed_courses(page)


@dataclass(frozen=True)
class Ring:
    """One rolled ring of a bill of materials, in the order the list gives it."""

    thickness: float
    length: float
    inner_diameter: float
    material: str | None
    source: Source


def bom_rings(page: Page) -> list[Ring]:
    """Rings listed in a bill of materials, top row first. A bilingual list writes each ring
    twice (`ESP. 18 x 3223 x 13094` over `THK. 18 x 3223 x 13094`): the English line right
    under its Spanish twin is the same ring."""
    found: list[tuple[Ring, str, float, float]] = []
    for row in rows(page.tokens):
        text = normalize(text_of(row))
        for pattern in (BOM_RING, BOM_RING_CIRC):
            for match, tokens in _spans(row, pattern):
                thickness, length = to_float(match["thk"]), to_float(match["len"])
                width = to_float(match["width"])
                if not (thickness and length and width):
                    continue
                inner = width / math.pi - thickness
                if inner <= 0:
                    continue
                lang = match.groupdict().get("lang") or ""
                rest = text[match.end() :] if lang else text[: match.start()]
                grade = material_grade(rest)
                ring = Ring(thickness, length, inner, grade, _source(page, tokens, "shell"))
                height = max(t.text_height for t in tokens)
                twin = found and found[-1]
                if (
                    twin
                    and lang == "THK"
                    and twin[1] == "ESP"
                    and (twin[0].thickness, twin[0].length) == (thickness, length)
                    and abs(tokens[0].cx - twin[2]) < SAME_RING_ROWS * height
                    and 0 < tokens[0].cy - twin[3] < SAME_RING_ROWS * height
                ):
                    continue
                found.append((ring, lang, tokens[0].cx, tokens[0].cy))
    return [ring for ring, *_ in found]


def chain_rings(page: Page) -> list[Ring]:
    """Courses dimensioned along the vessel, each length over its plate thickness, in the
    order they are drawn (left to right)."""
    found = []
    for row in rows(page.tokens):
        for match, tokens in _spans(row, CHAIN_THICKNESS):
            thickness = to_float(match["thk"])
            clad = to_float(match["clad"]) if match["clad"] else 0.0
            plate = next((t for t in tokens if normalize(t.text) == match["thk"]), None)
            if not thickness or plate is None:
                continue
            height = plate.text_height
            above = [
                (plate.cy - t.cy, value, t)
                for t in page.tokens
                if not t.vertical
                and 0 < plate.cy - t.cy <= CHAIN_ABOVE * height
                and abs(t.cx - plate.cx) <= height
                and (value := to_float(t.text)) is not None
                and value >= MIN_COURSE_MM
            ]
            if not above:
                continue
            _, length, token = min(above, key=lambda a: a[0])
            source = _source(page, [token, *tokens], "shell")
            found.append((plate.cx, Ring(thickness + (clad or 0.0), length, 0.0, None, source)))
    return [ring for _, ring in sorted(found, key=lambda f: f[0])]


def _side_column(page: Page) -> list[list[tuple[float, Token]]]:
    """Columns of rotated course lengths (same x), top first."""
    numbers = sorted(
        (
            (value, t)
            for t in page.tokens
            if t.vertical
            and PLAIN_LENGTH.fullmatch(normalize(t.text))
            and (value := to_float(t.text)) is not None
            and value >= MIN_COURSE_MM
        ),
        key=lambda vt: vt[1].cx,
    )
    columns: list[list[tuple[float, Token]]] = []
    for item in numbers:
        if columns and item[1].cx - columns[-1][-1][1].cx <= COLUMN_TOL * item[1].text_height:
            columns[-1].append(item)
        else:
            columns.append([item])
    return [sorted(c, key=lambda vt: vt[1].cy) for c in columns if len(c) >= MIN_SIDE_COURSES]


def lying_rings(page: Page) -> list[Ring]:
    """Courses of a vessel drawn lying, left to right: each rotated thickness callout (`13` by
    `10+3 CLAD.`) under the course length dimensioned above it (the nearest horizontal length,
    which has no closer callout). bom_courses keeps them only if they add up to TL-TL."""
    vertical = [t for t in page.tokens if t.vertical]
    plates = [
        t
        for t in vertical
        if SIDE_THICKNESS.fullmatch(normalize(t.text))
        and PLATE_MM[0] <= (to_float(t.text) or 0.0) <= PLATE_MM[1]
        and any(
            THICKNESS_WORDS.search(normalize(w.text))
            and _distance(w, t) <= CALLOUT_REACH * t.text_height
            for w in vertical
            if w is not t
        )
    ]
    lengths = [
        t
        for t in page.tokens
        if not t.vertical
        and PLAIN_LENGTH.fullmatch(normalize(t.text))
        and (to_float(t.text) or 0.0) >= MIN_COURSE_MM
    ]

    def above(plate: Token) -> list[Token]:
        reach = LYING_LENGTH_REACH * plate.text_height
        return [
            t for t in lengths if 0 < plate.cy - t.cy <= reach and abs(t.cx - plate.cx) <= reach
        ]

    found = []
    for plate in plates:
        length = min(above(plate), key=lambda t: _distance(t, plate), default=None)
        if length is None:
            continue
        rival = min((p for p in plates if length in above(p)), key=lambda p: _distance(length, p))
        if rival is not plate:
            continue
        source = _source(page, [length, plate], "shell")
        found.append(
            (plate.cx, Ring(to_float(plate.text), to_float(length.text), 0.0, None, source))
        )
    rings = [ring for _, ring in sorted(found, key=lambda f: f[0])]
    return rings if len(rings) >= MIN_COURSES else []


def _pair_side(
    column: list[tuple[float, Token]], beside: list[Token]
) -> list[tuple[float, Token, Token]]:
    """Each length with the label nearest in height, when that length is the label's nearest."""
    paired = []
    for value, token in column:
        plate = min(beside, key=lambda t: abs(t.cy - token.cy), default=None)
        if plate is None:
            continue
        if min(column, key=lambda vt: abs(vt[1].cy - plate.cy))[1] is token:
            paired.append((value, token, plate))
    return paired


def side_rings(page: Page) -> list[Ring]:
    """Courses dimensioned down a side view, top first: a column of rotated lengths, each
    paired with the plate thickness written beside it (the label nearest in height, right of
    the column, nearest to that length in turn). bom_courses keeps them only if they add up to
    TL-TL."""
    plates = [
        t
        for t in page.tokens
        if not t.vertical
        and SIDE_THICKNESS.fullmatch(normalize(t.text))
        and PLATE_MM[0] <= (to_float(t.text) or 0.0) <= PLATE_MM[1]
    ]
    best: list[Ring] = []
    for column in _side_column(page):
        reach = SIDE_THICKNESS_REACH * column[0][1].text_height
        beside = [t for t in plates if 0 < t.cx - column[0][1].cx <= reach]
        paired = _pair_side(column, beside)
        if not paired:
            continue
        # The thickness labels of one column stand aligned: a stray number (a revision
        # triangle's) closer to one length is not its thickness.
        xs = sorted(plate.cx for _, _, plate in paired)
        middle, tol = xs[len(xs) // 2], COLUMN_TOL * column[0][1].text_height
        paired = _pair_side(column, [t for t in beside if abs(t.cx - middle) <= tol])
        rings = [
            Ring(to_float(plate.text), value, 0.0, None, _source(page, [token, plate], "shell"))
            for value, token, plate in paired
        ]
        if len(rings) > len(best):
            best = rings
    return best if len(best) >= MIN_SIDE_COURSES else []


def _fits(rings: list[Ring], total: float, short: float) -> bool:
    length = sum(r.length for r in rings)
    return total - short * total <= length <= total + 1.0


def _course_readings(group: str, rings: list[Ring]) -> list[Candidate]:
    """Courses of `group`, `rings` given bottom first."""
    component = "skirt" if group == "support" else "shell"
    found = []
    for number, ring in enumerate(rings, start=1):
        base = f"{group}.courses.{number}"
        source = ring.source.model_copy(update={"component": component})
        found += [
            Candidate(f"{base}.length", ring.length, "mm", source, "table"),
            Candidate(f"{base}.thickness", ring.thickness, "mm", source, "table"),
        ]
        if ring.material:
            found.append(Candidate(f"{base}.material", ring.material, None, source, "table"))
    return found


def bom_courses(
    rings: list[Ring], tangent_length: float | None, support_height: float | None, top_first: bool
) -> list[Candidate]:
    """Shell and skirt courses from the rings of a bill of materials.

    The shell is the run of rings that adds up to TL-TL (short of it by at most the heads'
    straight flanges), at the start or at the end of the list; the rings on its other side,
    when they fit under the shell, are the skirt. A list starting with the shell runs from the
    top down (the skirt is below); one ending with it runs from the bottom up. With no skirt
    rings to tell, `top_first` says which way the list runs (vertical vessels list from the
    top; a horizontal one from its first tangent line, which is the schema's bottom)."""
    if not rings or not tangent_length:
        return []
    widths = sorted(r.inner_diameter for r in rings)
    middle = widths[len(widths) // 2]
    rings = [r for r in rings if abs(r.inner_diameter - middle) <= RING_DIAMETER_TOL * middle]
    for k in range(len(rings), 0, -1):
        head, tail = rings[:k], rings[k:]
        if _fits(head, tangent_length, STRAIGHT_FLANGE_SHARE):
            shell, skirt, down = head, tail, bool(tail) or top_first
            break
        tail, head = rings[-k:], rings[:-k]
        if _fits(tail, tangent_length, STRAIGHT_FLANGE_SHARE):
            shell, skirt, down = tail, head, not head and top_first
            break
    else:
        return []
    if down:  # listed from the top: the schema counts courses from the bottom
        shell, skirt = shell[::-1], skirt[::-1]
    found = _course_readings("shell", shell)
    if skirt and support_height and _fits(skirt, support_height, SKIRT_SHORT_SHARE):
        found += _course_readings("support", skirt)
    return found
