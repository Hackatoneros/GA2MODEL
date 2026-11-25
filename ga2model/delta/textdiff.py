"""Safety net behind the field delta: page-text diff between two GA revisions.

Compare() only reports what the schema captured. This diff compares the text of both
drawings page by page and reports lines that appear, disappear or are reworded, so a
change no field caught (an extra table row, a new note, a renamed mark) still reaches
the engineer with evidence: page number and the text itself.
"""

from __future__ import annotations

import difflib

from ga2model.ingest import Page
from ga2model.schema import TextChange

LINE_Y_TOLERANCE = 3.0  # tokens whose y centre differs less start the same text line
MIN_LINE_CHARS = 4  # shorter fragments are drawing noise: never report them
MIN_SIMILARITY = 0.6  # a removed/added pair this close is one reworded line
MIN_LEGIBLE = 0.7  # lines with a lower share of common characters are mojibake
MAX_CHANGES = 200  # a full redraw would report thousands: keep the delta readable
LATIN = set("áéíóúñüÁÉÍÓÚÑÜ°º×Øø£")


def _legible(text: str) -> bool:
    """Mojibake regions (custom-encoded fonts in some TR pages) extract as garbage."""
    if len(text) < MIN_LINE_CHARS:
        return False
    common = sum(ch.isascii() or ch in LATIN for ch in text)
    return common / len(text) >= MIN_LEGIBLE


def page_lines(page: Page) -> list[str]:
    """Horizontal text lines rebuilt from the page tokens in reading order."""
    rows: list[tuple[float, list[str]]] = []
    for token in page.tokens:
        if token.vertical:
            continue
        y = (token.bbox[1] + token.bbox[3]) / 2
        if rows and abs(rows[-1][0] - y) <= LINE_Y_TOLERANCE:
            rows[-1][1].append(token.text)
        else:
            rows.append((y, [token.text]))
    lines = []
    for _, words in rows:
        text = " ".join(words).strip()
        if _legible(text):
            lines.append(text)
    return lines


def _reworded(old: str, new: str) -> float:
    return difflib.SequenceMatcher(None, old, new, autojunk=False).ratio()


def _diff_page(old_page: Page | None, new_page: Page | None, changes: list[TextChange]) -> None:
    old_lines = page_lines(old_page) if old_page else []
    new_lines = page_lines(new_page) if new_page else []
    page_no = (new_page or old_page).number if (new_page or old_page) else 0
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        removed, added = old_lines[i1:i2], new_lines[j1:j2]
        while removed and added:
            similarity, old, new = max((_reworded(o, a), o, a) for o in removed for a in added)
            if similarity < MIN_SIMILARITY:
                break
            changes.append(
                TextChange(
                    kind="modified", page=page_no, text=new, similar=old, similarity=similarity
                )
            )
            removed.remove(old)
            added.remove(new)
        changes.extend(TextChange(kind="removed", page=page_no, text=line) for line in removed)
        changes.extend(TextChange(kind="added", page=page_no, text=line) for line in added)


def page_text_diff(
    old_pages: list[Page], new_pages: list[Page]
) -> tuple[list[TextChange], list[str]]:
    """Diff of the GA text between two revisions.

    Returns the changes and notes explaining why the diff cannot run (image-only or
    outline-drawn pages have no comparable text)."""
    for pages, revision in ((old_pages, "old"), (new_pages, "new")):
        if pages and not any(p.has_text for p in pages):
            return [], [f"page text diff unavailable: the {revision} GA pages have no text layer"]
    changes: list[TextChange] = []
    count = max(len(old_pages), len(new_pages))
    for idx in range(count):
        _diff_page(
            old_pages[idx] if idx < len(old_pages) else None,
            new_pages[idx] if idx < len(new_pages) else None,
            changes,
        )
    return changes[:MAX_CHANGES], []
