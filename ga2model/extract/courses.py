"""Shell and skirt courses: the rings of plates the shell is built from, bottom first.

Two ways documents state them:
- a sketch labels each course along the vessel with `length x thickness` (`2950X18 thk`,
  `4550x26`), one label per course stacked in the order the courses are; labels next to the
  word `SKIRT` are skirt courses, each with the grade written beside it (`SA-283-C`);
- a tank data sheet lists them by number (`1. 2500W x 14 Thk mm`, course 1 at the bottom) and
  gives their material by range (`Shell, Course _3__ to __4_ EN S275 J0 / 10`).
"""

from __future__ import annotations

import math
import re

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
MIN_COURSES = 2  # one label alone is not a stack of courses
MIN_LENGTH_TO_THICKNESS = 20
COLUMN_TOL = 1.5  # text heights: labels of one stack are aligned this close across it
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
