"""The body flange a flat top cover is bolted to: its outside diameter.

Small vessels close the top with a cover bolted to a body flange. The GA details the pair with
its bolting written as one note (`44 X Ø25.5 ; B.D.C= 934`) and the flange diameter dimensioned
next to it (`Ø1000`, whose `Ø` is often drawn, not written). That diameter is the plain number
just beside the note, a little larger than the bolt circle.
"""

from __future__ import annotations

import math
import re

from ga2model.extract.candidates import Candidate
from ga2model.extract.context import DrawingContext
from ga2model.extract.layout import text_of
from ga2model.extract.units import normalize, to_float
from ga2model.ingest import Page, union_bbox

COVER_WORDS = re.compile(r"FLANGE COVER|TOP COVER|BODY FLANGE|TAPA SUPERIOR|BRIDA DE CUERPO")
# `44 X Ø25.5 ; B.D.C= 934`: holes, their diameter and the bolt circle.
BOLTING = re.compile(r"\d+\s*X\s*Ø\s*[\d.,]+.*?B\.?\s*[CD]\.?\s*[CD]\.?\s*=?\s*Ø?\s*([\d.,]+)")
NEAR_HEIGHTS = 3.0  # the diameter stands within this many text heights of the note
FLANGE_OVER_BOLTS = (1.0, 1.25)  # flange OD over bolt circle diameter
COVER_BONUS = -0.1  # read beside the note, not on its own dimension line


def cover_candidates(page: Page) -> list[Candidate]:
    context = DrawingContext(page)
    if not any(COVER_WORDS.search(normalize(text_of(run))) for run in context.runs):
        return []
    found = []
    for run in context.runs:
        match = BOLTING.search(normalize(text_of(run)))
        bolt_circle = to_float(match.group(1)) if match else None
        if not bolt_circle:
            continue
        box = union_bbox([t.bbox for t in run])
        reach = NEAR_HEIGHTS * max(t.text_height for t in run)
        beside = []
        for token in page.tokens:
            value = to_float(token.text)
            low, high = (bolt_circle * k for k in FLANGE_OVER_BOLTS)
            if value is None or not low < value <= high:
                continue
            gap = math.hypot(
                max(0.0, box[0] - token.bbox[2], token.bbox[0] - box[2]),
                max(0.0, box[1] - token.bbox[3], token.bbox[1] - box[3]),
            )
            if gap <= reach:
                beside.append((gap, value, token))
        if not beside:
            continue
        _, value, token = min(beside, key=lambda b: b[0])
        source = context.source(
            [token, *run],
            component="flange",
            raw_text=f"Ø{value:g} beside the cover bolting '{text_of(run)}'",
        )
        found.append(
            Candidate("heads.top.flange_diameter", value, "mm", source, "dimension", COVER_BONUS)
        )
    return found
