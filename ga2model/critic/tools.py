"""Tools the critic and reviewer agents use to look at the documents."""

from __future__ import annotations

from ga2model.critic.agent import Result, Tool
from ga2model.critic.sheets import Line, Sheet

MAX_LINES_LISTED = 250  # text lines returned with one zoom / read_text call
MAX_SEARCH_HITS = 60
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
        return Result(f"{sheet.name} p{page} region {box}. Text lines inside "
                      f"(id [x0,y0,x1,y1] text):\n{lines}", [sheet.render(page, box)])  # fmt: skip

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
    return [
        Tool("view_page", "Image of a whole page, to find where things are.",
             {"type": "object", "properties": page_only, "required": ["document", "page"]},
             view_page),
        Tool("zoom", "Sharp image of a region of a page, plus the text lines inside it with their "
             "ids. Use small boxes for small text.",
             {"type": "object", "properties": page_box, "required": ["document", "page", "box"]},
             zoom),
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
