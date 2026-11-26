"""Recognise nozzle identifiers enclosed by a hexagonal drawing callout."""

from __future__ import annotations

import math
from collections import defaultdict

from ga2model.extract.candidates import Candidate
from ga2model.extract.units import normalize
from ga2model.extract.vocab import marks_of
from ga2model.ingest import Page, Segment, union_bbox
from ga2model.schema import Source

EDGE_CELL_PT = 32.0
HEX_EDGE_SLOPE = (1.25, 2.25)


def nozzle_bubbles(page: Page) -> list[Candidate]:
    edges: dict[tuple[int, int], list[Segment]] = defaultdict(list)
    for line in page.segments:
        dx, dy = line.x1 - line.x0, line.y1 - line.y0
        if not dx or not HEX_EDGE_SLOPE[0] <= abs(dy / dx) <= HEX_EDGE_SLOPE[1]:
            continue
        key = (
            math.floor((line.x0 + line.x1) / 2 / EDGE_CELL_PT),
            math.floor((line.y0 + line.y1) / 2 / EDGE_CELL_PT),
        )
        edges[key].append(line)
    found = []
    for token in page.tokens:
        # A mark OCR read off a bubble may be misread (`N4E` for `N4B`): it places a nozzle the
        # schedule lists, it never adds one.
        if token.vertical or token.method == "ocr":
            continue
        marks = marks_of(normalize(token.text))
        if len(marks) != 1:
            continue
        height = token.text_height
        left, right = set(), set()
        enclosing = []
        for x in range(
            math.floor((token.cx - 3 * height) / EDGE_CELL_PT),
            math.floor((token.cx + 3 * height) / EDGE_CELL_PT) + 1,
        ):
            for y in range(
                math.floor((token.cy - 2 * height) / EDGE_CELL_PT),
                math.floor((token.cy + 2 * height) / EDGE_CELL_PT) + 1,
            ):
                for line in edges.get((x, y), []):
                    cx, cy = (line.x0 + line.x1) / 2, (line.y0 + line.y1) / 2
                    if (
                        not 0.4 * height < abs(cx - token.cx) < 3 * height
                        or abs(cy - token.cy) > 2 * height
                    ):
                        continue
                    if not 0.5 * height <= line.length <= 2 * height:
                        continue
                    sign = (line.y1 - line.y0) / (line.x1 - line.x0) > 0
                    (left if cx < token.cx else right).add(sign)
                    enclosing.append(line)
        if len(left) != 2 or len(right) != 2:
            continue
        boxes = [
            token.bbox,
            *(
                (min(s.x0, s.x1), min(s.y0, s.y1), max(s.x0, s.x1), max(s.y0, s.y1))
                for s in enclosing
            ),
        ]
        source = Source(
            document=page.document,
            page=page.number,
            bbox=union_bbox(boxes),
            raw_text=f"{token.text}: closed hexagonal nozzle callout",
            method="vector",
            component="nozzle",
            region_kind="drawing",
        )
        found.append(Candidate(f"nozzles.{marks[0]}.kind", "nozzle", None, source, "derived"))
    return found
