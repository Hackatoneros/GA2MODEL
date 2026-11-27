"""Tools the critic and reviewer agents use to look at the documents."""

from __future__ import annotations

import math

from ga2model.critic.agent import Result, Tool
from ga2model.critic.sheets import Line, Sheet

MAX_LINES_LISTED = 250  # text lines returned with one zoom / read_text call
MAX_SEARCH_HITS = 60
MIN_REFERENCE_PT = 20.0  # a shorter reference dimension scales too roughly
GRID_BOX = {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4}


def _listing(sheet: Sheet, lines: list[Line], limit: int) -> str:
    rows = [
        f"{line.id} {sheet.to_grid(line.page, line.view)} {line.text}" for line in lines[:limit]
    ]
    if len(lines) > limit:
        rows.append(f"... {len(lines) - limit} more lines: zoom on a smaller region")
    return "\n".join(rows) if rows else "(no text lines here: read the image)"


def document_tools(sheets: list[Sheet]) -> list[Tool]:
    """view_page, zoom, read_text and search_text over the given documents."""
    by_name = {sheet.name: sheet for sheet in sheets}
    doc_param = {"type": "string", "enum": sorted(by_name)}

    def get(args: dict) -> tuple[Sheet, int]:
        sheet = by_name[args["document"]]
        page = int(args.get("page") or 1)
        if not 1 <= page <= sheet.pages:
            raise ValueError(f"{sheet.name} has pages 1..{sheet.pages}")
        return sheet, page

    def view_page(args: dict) -> Result:
        sheet, page = get(args)
        count = len(sheet.page_lines(page))
        note = "Small text is not legible at this size: zoom to read it."
        return Result(f"{sheet.name} page {page} of {sheet.pages}, {count} text lines. {note}",
                      [sheet.render(page)])  # fmt: skip

    def zoom(args: dict) -> Result:
        sheet, page = get(args)
        box = args["box"]
        lines = _listing(sheet, sheet.lines_in(page, box), MAX_LINES_LISTED)
        image = sheet.render(page, box, ticks=bool(args.get("ticks")))
        return Result(f"{sheet.name} p{page} region {box}. Text lines inside "
                      f"(id [x0,y0,x1,y1] text):\n{lines}", [image])  # fmt: skip

    def measure(args: dict) -> Result:
        """A distance scaled off the drawing from a printed dimension of the same view."""
        sheet, page = get(args)

        def at(p: list[float]) -> tuple[float, float]:
            x, y, _, _ = sheet.view_points(page, [p[0], p[1], p[0], p[1]])
            return x, y

        (ax, ay), (bx, by) = at(args["ref_from"]), at(args["ref_to"])
        span = math.hypot(bx - ax, by - ay)
        if span < MIN_REFERENCE_PT:
            return Result("the reference points are too close: take a longer printed dimension")
        scale = float(args["ref_mm"]) / span
        (px, py), (qx, qy) = at(args["from"]), at(args["to"])
        right, up = (qx - px) * scale, (py - qy) * scale
        return Result(
            f"scale {scale:.2f} mm per page point ({args['ref_mm']} mm over {span:.1f} pt). "
            f"from -> to: {right:+.0f} mm to the right, {up:+.0f} mm up, "
            f"{math.hypot(right, up):.0f} mm straight. Scaled off the drawing: give it with "
            "basis measured (an estimate the engineer reviews)."
        )

    def read_text(args: dict) -> Result:
        sheet, page = get(args)
        box = args.get("box") or [0, 0, 1000, 1000]
        return Result(_listing(sheet, sheet.lines_in(page, box), MAX_LINES_LISTED))

    def search_text(args: dict) -> Result:
        sheet = by_name[args["document"]]
        hits = sheet.search(args["pattern"], args.get("page"))
        return Result(_listing(sheet, hits, MAX_SEARCH_HITS) if hits else "no match")

    page_box = {
        "document": doc_param,
        "page": {"type": "integer", "description": "1-based page number"},
        "box": {**GRID_BOX, "description": "[x0, y0, x1, y1] on the 0-1000 page grid"},
    }
    page_only = {k: page_box[k] for k in ("document", "page")}
    zoom_params = {**page_box, "ticks": {"type": "boolean", "description": "draw the page grid "
                   "over the image, labelled, to give points for measure"}}  # fmt: skip
    point = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
             "description": "[x, y] on the 0-1000 page grid"}  # fmt: skip
    measure_params = {
        **page_only,
        "ref_from": point, "ref_to": point,
        "ref_mm": {"type": "number", "description": "the printed value of that dimension, mm"},
        "from": point, "to": point,
    }  # fmt: skip
    return [
        Tool("view_page", "Image of a whole page, to find where things are.",
             {"type": "object", "properties": page_only, "required": ["document", "page"]},
             view_page),
        Tool("zoom", "Sharp image of a region of a page, plus the text lines inside it with their "
             "ids. Use small boxes for small text; ticks draws the grid to point at things.",
             {"type": "object", "properties": zoom_params, "required": ["document", "page", "box"]},
             zoom),
        Tool("measure", "Scale a distance off a drawing view: give the two ends of a printed "
             "dimension of the same view and its value (the reference), then the two points to "
             "measure between (grid points, from a zoom with ticks). For what no dimension gives.",
             {"type": "object", "properties": measure_params,
              "required": ["document", "page", "ref_from", "ref_to", "ref_mm", "from", "to"]},
             measure),
        Tool("read_text", "The text lines of a page or of a region (no image): ids, boxes, text.",
             {"type": "object", "properties": page_box, "required": ["document", "page"]},
             read_text),
        Tool("search_text", "Find text lines by a case-insensitive regular expression.",
             {"type": "object", "properties": {"document": doc_param,
                                               "pattern": {"type": "string"},
                                               "page": {"type": "integer"}},
              "required": ["document", "pattern"]},
             search_text),
    ]  # fmt: skip
