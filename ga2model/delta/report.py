"""Readable change report for a revision pair: markdown for the agent, PDF for the engineer.

The delta IFC shows the changed geometry and delta_*.md is one summary table, but neither is
self-contained. This report builds one document the engineer can open alone: totals, documents
compared, the diffy commits of both revisions, one section per change with old -> new, the delta,
where each value was read (document, page or cell, raw text) and its confidence, the notes and
the page-text safety net. It renders the same `Delta` the other delta artefacts come from: it
never re-diffs anything and adds nothing they do not have.

The content is built once as a list of blocks, then rendered twice (markdown for the agent,
HTML -> PDF via pymupdf Story for the human), so both formats always show the same thing
(#87). No timestamp: identical data must produce byte-identical files, so diffy stays clean.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from pathlib import Path

import pymupdf

from ga2model.delta.compare import _evidence, _fmt
from ga2model.review import load_record, load_review
from ga2model.schema import Change, Delta, Equipment

REPORT_STEM = "report_{old}_{new}"
PAGE_MARGIN_PT = 42  # A4, ~15 mm

# Block kinds: h1/h2/h3 headings, p paragraphs, li list items and (headers, rows) tables.
Block = tuple[str, object]


def _kind_text(delta: Delta) -> str:
    counts = Counter(c.kind for c in delta.changes)
    parts = [f"{count} {kind}" for kind, count in sorted(counts.items())]
    text = f"{len(delta.changes)} change(s)" + (f" ({', '.join(parts)})" if parts else "")
    if delta.text_changes:
        text += f" · {len(delta.text_changes)} drawing-text change(s)"
    return text


def _value_lines(change: Change) -> list[str]:
    """One line per side: value, unit, confidence and where it was read."""
    lines = []
    sides = [("old", change.old), ("new", change.new)]
    if change.kind == "added":
        sides = [sides[1]]
    if change.kind == "removed":
        sides = [sides[0]]
    for side, value in sides:
        if value is None:
            lines.append(f"{side}: not read")
            continue
        lines.append(f"{side}: {_fmt(value)} (confidence {value.confidence:.2f})")
        if evidence := _evidence(value):
            lines.append(f"{side}, read from: {evidence}")
    if change.delta is not None:
        sign = "+" if change.delta >= 0 else ""
        unit = f" {change.unit}" if change.unit else ""
        lines.append(f"delta: {sign}{change.delta:g}{unit}")
    if change.disciplines:
        lines.append(f"disciplines: {', '.join(change.disciplines)}")
    return lines


def _doc_lines(old: Equipment, new: Equipment) -> list[str]:
    lines = []
    for revision, eq in ((old.revision, old), (new.revision, new)):
        docs = ", ".join(
            f"{d.kind} {d.name}" + (f" ({d.pages} p)" if d.pages else "") for d in eq.documents
        )
        lines.append(f"{revision}: {docs or 'no documents recorded'}")
    return lines


def _deltas(delta: Delta) -> str:
    return f"delta_{delta.from_revision}_{delta.to_revision}"


def _blocks(
    delta: Delta,
    old: Equipment,
    new: Equipment,
    commit_ids: tuple[str | None, str | None],
) -> list[Block]:
    blocks: list[Block] = [
        ("h1", f"Change report {delta.tag}: {delta.from_revision} -> {delta.to_revision}"),
        ("p", _kind_text(delta)),
    ]
    if delta.changes:
        disciplines = Counter(d for c in delta.changes for d in c.disciplines)
        blocks += [
            ("h2", "By discipline"),
            ("table", ("discipline", "changes")),
        ] + [
            ("table-row", (discipline, str(count)))
            for discipline, count in sorted(disciplines.items(), key=lambda kv: -kv[1])
        ]
    blocks += [("h2", "Compared documents")] + [("li", line) for line in _doc_lines(old, new)]
    old_id, new_id = commit_ids
    if old_id or new_id:
        blocks += [
            ("h2", "diffy history"),
            ("li", f"{delta.from_revision} commit {old_id or 'not committed yet'}"),
            ("li", f"{delta.to_revision} commit {new_id or 'not committed yet'}"),
            ("p", "The delta commit of this pair lists these two as parents."),
        ]
    if delta.notes:
        blocks += [("h2", "Notes")] + [("li", note) for note in delta.notes]
    if delta.changes:
        blocks += [("h2", "Changes")]
        for change in delta.changes:
            blocks.append(("h3", f"{change.path} ({change.kind})"))
            blocks += [("li", line) for line in _value_lines(change)]
    if delta.text_changes:
        blocks += [("h2", "Other drawing changes (page-text diff)")]
        for c in delta.text_changes:
            text = f"{c.similar} -> {c.text}" if c.kind == "modified" else c.text
            blocks.append(("li", f"{c.kind} on page {c.page}: {text}"))
    blocks += [
        ("h2", "Artefacts"),
        ("li", f"{_deltas(delta)}.json - the machine-readable delta (source of this report)"),
        ("li", f"{_deltas(delta)}.md - summary table of the changes"),
        ("li", f"{_deltas(delta)}.ifc - geometry of the changed parts (when they could be built)"),
        (
            "li",
            f"{REPORT_STEM.format(old=delta.from_revision, new=delta.to_revision)}"
            ".md / .pdf - this report (for the agent / for the engineer)",
        ),
    ]
    return blocks


def to_markdown(blocks: list[Block]) -> str:
    """Markdown for the agent: headings, paragraphs, bullets and real tables."""
    lines: list[str] = []
    list_open = False
    for kind, payload in blocks:
        if kind != "li" and list_open:
            lines.append("")  # close a bullet list with a blank line
            list_open = False
        if kind in ("h1", "h2", "h3"):
            lines.append("")
            lines.append("#" * int(kind[1]) + f" {payload}")
        elif kind == "p":
            lines.append(str(payload))
        elif kind == "li":
            lines.append("- " + str(payload))
            list_open = True
        elif kind == "table":
            lines += ["", f"| {' | '.join(payload)} |", "|---|"]
        elif kind == "table-row":
            lines.append(f"| {' | '.join(payload)} |")
    text = "\n".join(lines[1:]) + "\n"
    return re.sub(r"\n{3,}", "\n\n", text)


def _code_to_html(text: str) -> str:
    """`raw text` markers (as the markdown renderer prints them) become <code>."""
    return re.sub(r"`([^`]*)`", r"<code>\1</code>", html.escape(str(text)))


def to_html(blocks: list[Block]) -> str:
    """HTML for pymupdf Story on platforms without table support: rows become lines."""
    parts: list[str] = []
    open_list = False
    for kind, payload in blocks:
        if kind != "li" and open_list:
            parts.append("</ul>")
            open_list = False
        if kind in ("h1", "h2", "h3"):
            tag = "h1" if kind == "h1" else "h2" if kind == "h2" else "h3"
            parts.append(f"<{tag}>{html.escape(str(payload))}</{tag}>")
        elif kind == "p":
            parts.append(f"<p>{_code_to_html(payload)}</p>")
        elif kind == "li":
            if not open_list:
                parts.append("<ul>")
                open_list = True
            parts.append(f"<li>{_code_to_html(payload)}</li>")
        elif kind == "table":
            parts.append(f"<p><b>{html.escape(str(payload))}</b></p>")
        elif kind == "table-row":
            cells = " ; ".join(html.escape(str(cell)) for cell in payload)
            parts.append(f"<p>· {cells}</p>")
    if open_list:
        parts.append("</ul>")
    return "".join(parts)


def _write_pdf(pdf_html: str, path: Path) -> int:
    story = pymupdf.Story(html=pdf_html)
    writer = pymupdf.DocumentWriter(str(path))
    page = pymupdf.paper_rect("a4")
    where = page + (PAGE_MARGIN_PT, PAGE_MARGIN_PT, -PAGE_MARGIN_PT, -PAGE_MARGIN_PT)
    pages = 0
    more = 1
    while more:
        device = writer.begin_page(page)
        more, _ = story.place(where)
        story.draw(device)
        writer.end_page()
        pages += 1
    writer.close()
    return pages


def _review_blocks(new: Equipment, rev_dir: Path) -> list[Block]:
    """The engineer's review of the new revision: status, who decided, marks and notes."""
    decisions = load_review(rev_dir)
    if not decisions:
        return []
    people = sorted({d["by"] for d in decisions.values() if d.get("by")})
    counts = Counter(d["action"] for d in decisions.values())
    lines = [
        f"status: {new.status}" + (f", reviewed by {', '.join(people)}" if people else ""),
        f"{counts['approve']} value(s) approved, {counts['correct']} corrected, "
        f"{counts['flag']} marked as wrong",
    ]
    for path, decision in decisions.items():
        flagged = decision["action"] == "flag"
        if not flagged and not decision.get("note"):
            continue
        who = f" ({decision['by']})" if decision.get("by") else ""
        note = f": {decision['note']}" if decision.get("note") else ""
        lines.append(f"`{path}` {'marked as wrong' if flagged else 'note'}{who}{note}")
    for entry in load_record(rev_dir.parent):
        if entry["rev"] != rev_dir.name:
            continue
        what = "signed off" if entry["kind"] == "signoff" else "progress saved"
        comment = f": {entry['comment']}" if entry.get("comment") else ""
        lines.append(
            f"{what} by {entry['by']} on {entry['at'][:16].replace('T', ' ')} UTC{comment}"
        )
    return [("h2", f"Review of {new.revision}")] + [("li", line) for line in lines]


def write_report(
    delta: Delta,
    old: Equipment,
    new: Equipment,
    commit_ids: tuple[str | None, str | None],
    tag_dir: Path,
) -> tuple[Path, Path]:
    """Write report_<from>_<to>.md and .pdf in the TAG folder; return their paths."""
    blocks = _blocks(delta, old, new, commit_ids)
    blocks += _review_blocks(new, tag_dir / delta.to_revision)
    tag_dir.mkdir(parents=True, exist_ok=True)
    stem = tag_dir / REPORT_STEM.format(old=delta.from_revision, new=delta.to_revision)
    md_path = stem.with_suffix(".md")
    md_path.write_text(to_markdown(blocks), encoding="utf-8")
    pdf_path = stem.with_suffix(".pdf")
    _write_pdf(to_html(blocks), pdf_path)
    return md_path, pdf_path
