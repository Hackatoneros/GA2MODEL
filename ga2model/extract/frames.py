"""Read the physical equipment frame before converting drawing coordinates."""

from __future__ import annotations

import re

from ga2model.extract.candidates import Candidate
from ga2model.extract.context import DrawingContext
from ga2model.extract.dims import Dimension, find_dimensions
from ga2model.extract.layout import phrases, text_of
from ga2model.extract.main_dims import MIN_TANGENT_MM, main_dimensions
from ga2model.extract.nozzle_positions import nozzle_positions
from ga2model.extract.units import normalize, numbers
from ga2model.extract.vocab import clean_mark, marks_of
from ga2model.ingest import Page, Token, union_bbox

MIN_TANK_HEIGHT = 5000.0
# `R30000`: a radius written bare (a radius in brackets is a reference dimension).
CROWN_RADIUS = re.compile(r"R\s?(\d{4,6})")
MIN_CROWN_RADIUS_MM = 5000.0
MARK_TOL_HEIGHTS = 2.0


def _dimension_candidate(
    context: DrawingContext, dimension: Dimension, path: str, component: str
) -> Candidate:
    source = context.source([dimension.token], component=component)
    source.method = "ocr" if dimension.token.method == "ocr" else "vector"
    line = dimension.segment
    source.endpoints = [(line.x0, line.y0), (line.x1, line.y1)]
    return Candidate(path, dimension.value_mm, "mm", source, "dimension")


def _kind(context: DrawingContext, run: list[Token], path: str, value: str) -> Candidate:
    source = context.source(run, component=context.component(run) or path.split(".")[0])
    return Candidate(path, value, None, source, "label")


def _vertical_support(context: DrawingContext, dimensions: list[Dimension]) -> list[Candidate]:
    tangents = [
        t
        for t in context.page.tokens
        if re.fullmatch(
            r"(?:B\.?|T\.?|L\.?)?T\.?L\.?(?:/L\.?T\.?I\.?)?|L\.T\./T\.L\.", normalize(t.text)
        )
    ]
    bottom = [t for t in tangents if re.search(r"B\.?T\.?L", normalize(t.text))]
    top = [t for t in tangents if re.search(r"T\.?T\.?L", normalize(t.text))]
    found = []
    for mark in bottom:
        for opposite in top:
            horizontal = abs(mark.cx - opposite.cx) > abs(mark.cy - opposite.cy)
            axis_mark = mark.cx if horizontal else mark.cy
            axis_top = opposite.cx if horizontal else opposite.cy
            tolerance = max(2.0, max(mark.text_height, opposite.text_height) * MARK_TOL_HEIGHTS)
            if abs(axis_mark - axis_top) < 5 * tolerance:
                continue
            matching = [d for d in dimensions if d.segment.horizontal == horizontal]
            body = [
                d
                for d in matching
                if d.value_mm >= MIN_TANGENT_MM
                if abs(d.ends[0] - min(axis_mark, axis_top)) <= tolerance
                and abs(d.ends[1] - max(axis_mark, axis_top)) <= tolerance
            ]
            if not body:
                continue
            body_scale = max(body, key=lambda d: d.segment.length)
            scale = body_scale.value_mm / body_scale.segment.length
            direction = 1 if axis_mark > axis_top else -1
            measured = []
            for dimension in matching:
                start, end = dimension.ends
                near, far = (start, end) if direction > 0 else (end, start)
                if (
                    abs(near - axis_mark) > tolerance
                    or direction * (far - axis_mark) < 3 * tolerance
                ):
                    continue
                if not 0.8 <= dimension.value_mm / dimension.segment.length / scale <= 1.2:
                    continue
                region = context.region([dimension.token])
                if region and region.kind != "drawing":
                    continue
                measured.append(dimension)
            if measured:
                dimension = max(measured, key=lambda d: d.segment.length)
                found.append(_dimension_candidate(context, dimension, "support.height", "support"))
    return found


def _support_from_body(context: DrawingContext, dimensions: list[Dimension]) -> list[Candidate]:
    lengths = [c.value for c in main_dimensions(context.page) if c.path == "shell.tangent_length"]
    extensions = []
    for body in dimensions:
        if body.value_mm not in lengths:
            continue
        low, high = body.ends
        scale = body.value_mm / body.segment.length
        for dimension in dimensions:
            line = dimension.segment
            if line.vertical != body.segment.vertical:
                continue
            cross = (
                abs(line.x0 - body.segment.x0) if line.vertical else abs(line.y0 - body.segment.y0)
            )
            tolerance = max(2.0, dimension.token.text_height * 2)
            if cross > 5 * tolerance:
                continue
            start, end = dimension.ends
            adjacent = (abs(start - high) <= tolerance and end > high + tolerance) or (
                abs(end - low) <= tolerance and start < low - tolerance
            )
            if not adjacent or not 0.8 <= dimension.value_mm / line.length / scale <= 1.2:
                continue
            if (region := context.region([dimension.token])) and region.kind != "drawing":
                continue
            extensions.append(dimension)
    if not extensions:
        return []
    measured = max(extensions, key=lambda d: d.value_mm)
    candidate = _dimension_candidate(context, measured, "support.height", "support")
    candidate.bonus -= 0.2
    return [candidate]


def _saddles(context: DrawingContext, dimensions: list[Dimension]) -> list[Candidate]:
    page = context.page
    circles = [c for c in page.circles if c.r > 20]
    found = []
    labels = [
        run
        for run in context.runs
        if re.search(r"\bSADDLE\b", normalize(text_of(run)))
        if not (region := context.region(run)) or region.kind == "drawing"
    ]
    for i, left in enumerate(labels):
        for right in labels[i + 1 :]:
            height = max(t.text_height for t in [*left, *right])
            if abs(left[0].cy - right[0].cy) > 2 * height:
                continue
            low_x, high_x = sorted((left[0].cx, right[0].cx))
            spanning = [
                d
                for d in dimensions
                if d.segment.horizontal
                and (not (region := context.region([d.token])) or region.kind == "drawing")
                and d.segment.y0 > left[0].cy + height
                and d.segment.y0 < left[0].cy + 25 * height
                and min(d.segment.x0, d.segment.x1) < low_x
                and max(d.segment.x0, d.segment.x1) > high_x
            ]
            if spanning:
                dimension = max(spanning, key=lambda d: d.segment.length)
                candidate = _dimension_candidate(context, dimension, "support.spacing", "saddles")
                candidate.source.view_bbox = union_bbox(
                    [t.bbox for t in [*left, *right, dimension.token]]
                )
                found.append(candidate)
    if circles:
        circle = max(circles, key=lambda c: c.r)
        heights = []
        for dimension in dimensions:
            line = dimension.segment
            if not line.vertical or abs(line.x0 - circle.cx) > 3 * circle.r:
                continue
            low, high = sorted((line.y0, line.y1))
            tolerance = max(3, dimension.token.text_height * 2)
            if abs(low - circle.cy) < tolerance and high > circle.cy + circle.r:
                heights.append(dimension)
        if heights:
            measured = max(heights, key=lambda d: d.segment.length)
            found.append(_dimension_candidate(context, measured, "support.height", "saddles"))
    support_marks = set()
    for row in context.rows:
        for run in phrases(row):
            if "SADDLE" not in normalize(text_of(run)):
                continue
            left = min(t.bbox[0] for t in run)
            nearby = [
                t
                for t in row
                if 0 < left - t.bbox[2] < 15 * t.text_height and marks_of(normalize(t.text))
            ]
            if nearby:
                support_marks.update(marks_of(normalize(max(nearby, key=lambda t: t.cx).text)))
    positions = (
        nozzle_positions(page, {clean_mark(m) for m in support_marks}) if support_marks else []
    )
    positions = [c for c in positions if c.path.endswith(".elevation")]
    if len(positions) >= 2:
        first, last = min(positions, key=lambda c: c.value), max(positions, key=lambda c: c.value)
        source = first.source.model_copy(deep=True)
        source.component = "saddles"
        source.method = "derived"
        source.raw_text = f"saddle spacing: {last.source.raw_text} minus {first.source.raw_text}"
        found.append(
            Candidate("support.spacing", last.value - first.value, "mm", source, "derived")
        )
    return found


def _dome_roof(context: DrawingContext) -> list[Candidate]:
    """A storage tank's dome roof: its sphere radius, the largest radius the general view
    writes (`R30000` over the roof; `R10000` is the shell, `(R8600)` places a roof nozzle).
    Reconcile checks it is a roof's (about the tank's diameter) before it makes the roof a
    dome of that radius."""
    radii = [
        (value, token)
        for token in context.page.tokens
        if (match := CROWN_RADIUS.fullmatch(normalize(token.text)))
        and (value := numbers(match.group(1))[0]) >= MIN_CROWN_RADIUS_MM
    ]
    if not radii:
        return []
    value, token = max(radii, key=lambda r: r[0])
    source = context.source([token], component="top_head")
    return [Candidate("heads.top.crown_radius", value, "mm", source, "label")]


def _tank_base(context: DrawingContext) -> tuple[list[Token], str] | None:
    zeros = [
        run
        for run in context.runs
        if re.search(r"(?:\bELV?\.?\s*|[±]|\+/-\s*)[+±]?\s*0[.,]0+\b", normalize(text_of(run)))
    ]
    floor = None
    for run in context.runs:
        text = normalize(text_of(run))
        if not re.search(r"\bBOTTOM\s+PLATE\b|\bFOUNDATION\b|\bFUNDACION\b|\bCIMENTACION\b", text):
            continue
        if re.search(r"\bSHALL\b|\bWILL\b|\bALL\b|TRANSPORT", text):
            continue
        if re.fullmatch(r"(?:TOP\s+)?FACE\s+BOTTOM\s+PLATE", text):
            floor = run
        box = union_bbox([t.bbox for t in run])
        for zero in zeros:
            other = union_bbox([t.bbox for t in zero])
            reach = 6 * max(t.text_height for t in [*run, *zero])
            if (
                max(0, other[0] - box[2], box[0] - other[2]) <= reach
                and max(0, other[1] - box[3], box[1] - other[3]) <= reach
            ):
                return [*run, *zero], "label"
    return (floor, "derived") if floor else None


def frame_candidates(page: Page) -> list[Candidate]:
    if not page.document.upper().startswith("GAD_"):
        return []
    context = DrawingContext(page)
    dimensions = find_dimensions(page, all_axes=True)
    found = []
    for run, owner in context.components:
        if owner == "top_head":
            found.append(_kind(context, run, "heads.top.kind", "flat"))
    supports = [
        (run, owner)
        for run, owner in context.components
        if not (region := context.region(run)) or region.kind not in {"design_data", "loads"}
        if not re.search(
            r"\bSHALL\b|\bWILL\b|\bALL\b|\bPROVIDED\b|TRANSPORT|SHIPPING|TEMPORARY",
            normalize(text_of(run)),
        )
    ]
    supports = [
        (run, owner)
        for run, owner in supports
        if sum(
            bool(re.search(pattern, normalize(text_of(run))))
            for pattern in (r"SADDLE|SILLETA", r"SKIRT|FALDON", r"\bLEGS?\b|PATAS")
        )
        <= 1
    ]
    saddles = [run for run, owner in supports if owner == "saddles"]
    tank = bool(re.search(r"[-_]T[-0-9]|\d+T\d+", page.document.upper()))
    for run, owner in supports:
        if owner in {"saddles", "legs", "skirt"}:
            found.append(_kind(context, run, "support.kind", owner))
    if saddles:
        found.append(_kind(context, saddles[0], "equipment_type", "horizontal_vessel"))
        found += _saddles(context, dimensions)
    elif not tank:
        found += _vertical_support(context, dimensions) or _support_from_body(context, dimensions)
    if tank:
        base = _tank_base(context)
        if base:
            tokens, origin = base
            source = context.source(tokens, component="foundation", reference="base")
            if origin == "derived":
                source.method = "derived"
                source.raw_text = f"flat-bottom tank base inferred from: {source.raw_text}"
            found += [
                Candidate("support.kind", "foundation", None, source, origin),
                Candidate("support.height", 0.0, "mm", source, origin),
                Candidate(
                    "heads.bottom.kind",
                    "flat",
                    None,
                    source.model_copy(update={"component": "bottom_head"}),
                    origin,
                ),
            ]
        found += _dome_roof(context)
        heights = [
            d
            for d in dimensions
            if d.value_mm >= MIN_TANK_HEIGHT
            and d.segment.vertical
            and context.region([d.token]) is None
        ]
        if heights:
            height = max(heights, key=lambda d: d.segment.length)
            found.append(_dimension_candidate(context, height, "shell.tangent_length", "shell"))
            source = context.source([height.token], component="shell")
            found.append(
                Candidate("shell.length_kind", "cylindrical_height", None, source, "label")
            )
    for run in context.runs:
        text = normalize(text_of(run))
        spacing = re.search(r"\bC/C\s*(\d[\d.,]*)", text)
        if saddles and spacing:
            source = context.source(run, component="saddles")
            found.append(
                Candidate("support.spacing", numbers(spacing.group(1))[0], "mm", source, "label")
            )
        if re.search(r"T\.?L\.?\s*TO\s*F\.?F\.?", text) and (values := numbers(text)):
            source = context.source(run, component="shell")
            found += [
                Candidate("shell.tangent_length", values[0], "mm", source, "label"),
                Candidate("shell.length_kind", "tangent_to_flange", None, source, "label"),
            ]
    return found
