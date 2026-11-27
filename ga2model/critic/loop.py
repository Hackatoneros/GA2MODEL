"""Critic + reviewer agents on the deterministic model (rules only): a critic proposes fixes
(set, clear, confirm) with the document text they rest on; a reviewer agent accepts or rejects
each one; rejected fixes go back to the critic with the reason, for at most CRITIC_ROUNDS. The
work is split in two parts run in parallel (vessel data, nozzles), each its own pair.

The rules' model stays the baseline: an untouched value keeps its sources and confidence; a fixed
one keeps what it was and both agents' reasons in its checks, plus an info finding. Fixes the
reviewer never accepted become findings for the engineer. Then the app's own steps after a
correction run (re-derived dependants, elevations moved with the support height).
"""

from __future__ import annotations

import base64
import re
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field

from ga2model.config import (
    CRITIC_MODEL,
    CRITIC_ROUNDS,
    CRITIC_TURNS,
    REVIEW_THRESHOLD,
    REVIEWER_MODEL,
)
from ga2model.critic.agent import Result, Tool, run_agent
from ga2model.critic.model_view import render_model
from ga2model.critic.prompts import CRITIC, REVIEWER
from ga2model.critic.sheets import GRID, Sheet
from ga2model.critic.tools import GRID_BOX, document_tools
from ga2model.extract.reconcile import refresh_derived
from ga2model.geometry import build_parts
from ga2model.review import review_queue
from ga2model.schema import Equipment, Finding, Source, Value, get_value
from ga2model.schema.models import Course, Head, Nozzle
from ga2model.schema.paths import iter_values, set_value

VERDICTS = ("accept", "reject")
# Sizes the 3D is built from: zero or negative cannot be drawn in the model's frame.
POSITIVE = re.compile(
    r"^(support\.(height|spacing)|shell\.(inner_diameter|tangent_length|thickness)"
    r"|heads\.\w+\.(thickness|depth)|nozzles\.[^.]+\.projection"
    r"|shell\.courses\.\d+\.(length|inner_diameter|top_inner_diameter|thickness)"
    r"|package\.(length|width|height|base_height|shaft_height|machine_length|driver_length"
    r"|dbse))$"
)


def _not_positive(path: str, value: object) -> bool:
    if not POSITIVE.match(path):
        return False
    try:
        return float(str(value).replace(",", ".")) <= 0
    except ValueError:
        return False


AGENTS_ORIGIN = "critic / reviewer agents"
MAX_SUGGESTED_LINES = 5


def natural_key(text: str) -> list:
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text)]


def _page_image(sheet: Sheet) -> dict:
    data = base64.b64encode(sheet.render(1)).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}}


FOCUS = {
    "main": (
        "YOUR PART: everything but the nozzles: equipment type and tag, main dimensions and shell "
        "courses (sections of several diameters, cones), heads, support, design data, materials, "
        "weights; for a machine package, the package fields but package.datum_x and "
        "package.shaft_offset. Another critic handles the nozzles at the same time: do not "
        "propose nozzle fields."
    ),
    "nozzles": (
        "YOUR PART: the nozzles only: every row of every nozzle schedule as a nozzle of the model "
        "(add the missing ones, clear spurious ones), their schedule data (service, size, rating, "
        "facing, flange type, schedule, projection) and their positions (location, elevation, "
        "orientation, offset, outlet; x, y, z for a machine package, with package.datum_x and "
        "package.shaft_offset, the points their x and y are measured from). Another critic "
        "handles everything else at the same time: do not propose other fields."
    ),
}

CLASH_ENDINGS = ("check its position", "check both positions")  # the geometry's own flags
# Connection X is measured from it: the critic that reads the one sets the other.
DATUM_PATH = "package.datum_x"
# The points connection x and y are measured from: the critic that reads them owns them.
FRAME_PATHS = {DATUM_PATH, "package.shaft_offset"}
CONNECTION_X = re.compile(r"^nozzles\.[^.]+\.x$")
CONNECTION_Z = re.compile(r"^nozzles\.[^.]+\.z$")
# A package connection's z beyond the package by more than this was given from another point.
Z_SLACK_MM = 100.0


def _in_focus(focus: str, path: str) -> bool:
    nozzle_part = path.startswith("nozzles.") or path in FRAME_PATHS
    return nozzle_part == (focus == "nozzles")


POSITION_AXES = ("x", "y", "z")


def position_gaps(eq: Equipment, proposed: set[str], marks: set[str] | None = None) -> list[str]:
    """Package connections the 3D cannot draw yet, with the coordinates they lack: it draws
    one only when x, y and z are all set (in the model or
    among `proposed` paths). `marks` limits it to those connections."""
    if not eq.mechanical:
        return []
    by_mark = {n.mark: n for n in eq.nozzles if n.state.value != "deleted"}
    gaps = []
    for mark in sorted(by_mark if marks is None else marks, key=natural_key):
        nozzle = by_mark.get(mark)
        missing = [
            axis
            for axis in POSITION_AXES
            if f"nozzles.{mark}.{axis}" not in proposed
            and not (nozzle and getattr(nozzle, axis).known)
        ]
        if missing:
            gaps.append(f"{mark} ({', '.join(missing)})")
    return gaps


def _package_z(eq: Equipment, item: dict) -> tuple[float | None, str]:
    """A package connection's z, from the datum point on the shaft centreline. A height read
    from the bottom of the base (datum base) is converted here with the model's shaft height;
    a z that puts the flange outside the package was such a height given as is: refused."""
    shaft, height = eq.package.shaft_height.number, eq.package.height.number
    if item.get("datum") == "base":
        printed = item.get("original_value", item.get("value"))
        if shaft is None or not isinstance(printed, int | float):
            return None, "package.shaft_height unknown: give z from the shaft centreline"
        z = round(float(printed) - shaft, 1)
        return z, f"{printed:g} from the base - shaft height {shaft:g} = z {z:g}"
    try:
        z = float(item["value"])
    except (TypeError, ValueError):
        return None, "z must be a number of mm"
    if shaft is None or height is None:
        return z, ""
    if -shaft - Z_SLACK_MM <= z <= height - shaft + Z_SLACK_MM:
        return z, ""
    return None, (
        f"z {z:g} puts the flange {shaft + z:g} over the bottom of the base, outside the package "
        f"(0 to {height:g}): z is from the shaft centreline; a height read from the bottom of "
        "the base goes as original_value with datum base"
    )


def _datum_missing(eq: Equipment, proposals: list[Proposal], fixes: list[dict]) -> bool:
    """A package connection's X would be placed from a guessed datum: none in the model, none
    proposed (still standing) before, none in this call."""
    if not eq.mechanical or eq.package.datum_x.known:
        return False
    earlier = any(p.path == DATUM_PATH and p.action != "clear" and p.verdict != "reject"
                  for p in proposals)  # fmt: skip
    now = any(f.get("path") == DATUM_PATH and f.get("action") == "set" for f in fixes)
    return not (earlier or now)


ACTIONS = ("set", "clear", "confirm")
# What a value rests on: read (printed text, a table cell, a dimension naming the object, or
# arithmetic from them), measured (scaled off the drawing), inferred (how such equipment is
# built). Estimates are capped under the review threshold: the engineer always checks them.
BASES = ("read", "measured", "inferred")
ESTIMATE_CAP = {"measured": 0.6, "inferred": 0.4}


VERDICTS = ("accept", "reject")


NUMERIC_UNITS = {"mm", "kg", "barg", "degC", "deg", "DN"}


DATUMS = {"base", "bottom_tl"}


MAX_FINDINGS_LISTED = 40


RAW_CHARS = 45
RAW_ESTIMATE_CHARS = 160  # an estimate's reason, shown as its source text


WHOLE_NOZZLE = re.compile(r"^nozzles\.[^.]+$")


def _value_fields(model: type) -> set[str]:
    sample = (
        model(mark="X") if model is Nozzle else model(position="top") if model is Head else model()
    )
    return {name for name in model.model_fields if isinstance(getattr(sample, name), Value)}


NOZZLE_FIELDS = _value_fields(Nozzle)
HEAD_FIELDS = _value_fields(Head)
COURSE_FIELDS = _value_fields(Course)


MAX_COURSES = 40


COURSE_PATH = re.compile(r"^(shell|support)\.courses\.(\d+)\.(\w+)$")


@dataclass
class Proposal:
    id: str
    round: int
    path: str
    action: str
    reason: str
    confidence: float
    value: float | str | None = None
    unit: str | None = None
    document: str | None = None
    page: int | None = None
    line_ids: list[str] = field(default_factory=list)
    bbox: tuple[float, float, float, float] | None = None
    raw_text: str = ""
    original_value: float | str | None = None
    original_unit: str | None = None
    datum: str | None = None
    basis: str = "read"
    baseline: str = ""  # the value it replaces, as text
    verdict: str | None = None
    review_confidence: float = 0.0
    review_reason: str = ""


def _valid_path(eq: Equipment, path: str) -> bool:
    if get_value(eq, path) is not None:
        return True
    if course := COURSE_PATH.match(path):  # set_value adds the courses up to n
        return 1 <= int(course.group(2)) <= MAX_COURSES and course.group(3) in COURSE_FIELDS
    parts = path.split(".")
    if len(parts) != 3:
        return False
    if parts[0] == "nozzles":
        return parts[2] in NOZZLE_FIELDS
    return parts[0] == "heads" and parts[1] in ("top", "bottom") and parts[2] in HEAD_FIELDS


def _show(value: Value | None) -> str:
    if value is None or not value.known:
        return "empty"
    unit = f" {value.unit}" if value.unit else ""
    return f"{value.value}{unit} ({value.confidence:.2f})"


def listing(eq: Equipment) -> str:
    """Every filled value, one line: path = value unit | confidence | where it was read."""
    rows = []
    for path, value in iter_values(eq):
        if not value.known:
            continue
        src = value.sources[0] if value.sources else None
        raw = " ".join((src.raw_text if src else "").split())[:RAW_CHARS]
        where = f"{src.document} p{src.page} {raw!r}" if src else "no source"
        unit = f" {value.unit}" if value.unit else ""
        rows.append(f"{path} = {value.value}{unit} | {value.confidence:.2f} | {where}")
    return "\n".join(rows)


def clash_lines(eq: Equipment) -> list[str]:
    """What the 3D built from the model shows wrong (hidden, run into a body, overlapping):
    each is a reading to check; the geometry never moves values to hide it."""
    try:
        parts = build_parts(eq)
    except ValueError:  # a model missing a main size builds no 3D yet
        return []
    return [f"{p.name}: {note}" for p in parts if p.role == "nozzle" for note in p.notes
            if note.endswith(CLASH_ENDINGS)]  # fmt: skip


def frame_note(eq: Equipment) -> str:
    """Where the tangent lines sit in the model, so agents can tell a converted elevation from a
    copied drawing number."""
    if eq.mechanical:
        return (
            "Model frame (machine package): X along the shaft from the left end of the base in "
            "the front view, Y across from the base centre (+Y = top of the plan view), Z up from "
            "the bottom of the base; connection x, y, z from the datum point."
        )
    height, length = eq.support.height.number, eq.shell.tangent_length.number
    if height is None or length is None or eq.horizontal:
        return "Model frame: elevations from the base (bottom of the support)."
    return (
        "Model frame, from the model's current values (not evidence: these can be wrong too): "
        f"base Z = 0; bottom tangent line Z = {height:g} (support.height); top tangent line "
        f"Z = {height + length:g} (+ shell.tangent_length). Shell nozzles lie between the two."
    )


def _initial_task(eq: Equipment, sheets: list[Sheet], focus: str) -> list[dict]:
    findings = [
        f"{f.severity} {f.path}: {' '.join(f.message.split())[:200]}"
        for f in eq.findings
        if f.severity != "info"
    ][:MAX_FINDINGS_LISTED]
    gaps = position_gaps(eq, set()) if focus == "nozzles" else []
    clash = clash_lines(eq) if focus == "nozzles" else []
    text = (
        f"{FOCUS[focus]}\n\n"
        f"Equipment {eq.tag.value}, {eq.revision}. Documents: "
        + "; ".join(d.describe() for d in sheets)
        + f"\n{frame_note(eq)}"
        + f"\n\nEngineer's queue: {', '.join(review_queue(eq)) or 'empty'}"
        + (
            f"\n\nNot drawn in the 3D (coordinates lacking: read, measure or infer them): "
            f"{'; '.join(gaps)}"
            if gaps
            else ""
        )
        + (
            f"\n\n3D check (re-read these; the 3D never moves a value): {'; '.join(clash)}"
            if clash
            else ""
        )  # fmt: skip
        + "\n\nFindings:\n"
        + ("\n".join(findings) or "none")
        + "\n\nThe model (path = value unit | confidence | source document, page, raw text):\n"
        + listing(eq)
        + "\n\nThe first page of the GA is below."
    )
    ga = next(d for d in sheets if d.kind == "GA")
    return [{"type": "text", "text": text}, _page_image(ga)]


def _propose_tool(
    eq: Equipment,
    sheets: list[Sheet],
    proposals: list[Proposal],
    round_: int,
    focus: str,
    lock: threading.Lock,
) -> Tool:
    by_name = {d.name: d for d in sheets}
    prefix = focus[0].upper()

    def propose(args: dict) -> Result:
        with lock:
            return _propose(args)

    def _propose(args: dict) -> Result:
        taken, problems, converted = [], [], []
        fixes = args.get("fixes", [])
        first = len(proposals)
        for item in fixes:
            path, action = item.get("path", ""), item.get("action", "")
            if not _in_focus(focus, path):
                problems.append(f"{path}: not your part (another critic handles it)")
                continue
            unanchored = CONNECTION_X.match(path) and _datum_missing(eq, proposals, fixes)
            if action == "set" and unanchored:
                problems.append(
                    f"{path}: {DATUM_PATH} is empty: set it in the same call (X from the left end "
                    "of the base of the point you measured from), else the 3D guesses it"
                )
                continue
            if action == "set" and eq.mechanical and CONNECTION_Z.match(path):
                z, note = _package_z(eq, item)
                if z is None:
                    problems.append(f"{path}: {note}")
                    continue
                if note:  # keep the printed height: the value follows the final shaft height
                    printed = item.get("original_value", item.get("value"))
                    item = {**item, "value": z, "original_value": printed, "original_unit": "mm"}
                    converted.append(f"{path}: {note}")
            whole = action == "clear" and WHOLE_NOZZLE.match(path)
            if action not in ACTIONS:
                problems.append(f"{path}: action must be one of {ACTIONS}")
                continue
            if not whole and not _valid_path(eq, path):
                problems.append(f"{path}: not a path of the model")
                continue
            if action == "set" and item.get("value") in (None, ""):
                problems.append(f"{path}: set needs a value")
                continue
            if action == "set" and _not_positive(path, item["value"]):
                problems.append(f"{path}: must be > 0: the 3D is built from it (the model's "
                                "base is the bottom of the support, Z = 0)")  # fmt: skip
                continue
            doc = by_name.get(item.get("document", ""))
            ids = [x for x in item.get("line_ids") or [] if doc and x in doc.lines]
            page = doc.lines[ids[0]].page if ids else int(item.get("page") or 1)
            bbox = None
            if ids:
                lines = [doc.lines[x] for x in ids]
                bbox = (
                    min(x.bbox[0] for x in lines),
                    min(x.bbox[1] for x in lines),
                    max(x.bbox[2] for x in lines),
                    max(x.bbox[3] for x in lines),
                )
            elif doc and item.get("region"):
                if not all(0 <= c <= GRID for c in item["region"]):
                    problems.append(f"{path}: region must be on the 0-{GRID} page grid")
                    continue
                if printed := _printed_elsewhere(doc, page, item):
                    problems.append(f"{path}: {printed}")
                    continue
                bbox = doc.ingest_points(page, item["region"])
            if action != "clear" and bbox is None:
                problems.append(f"{path}: no evidence (document + line_ids or region)")
                continue
            current = None if whole else get_value(eq, path)
            if action == "clear" and not whole and (current is None or not current.known):
                problems.append(f"{path}: already empty, nothing to clear")
                continue
            if action == "set" and current is not None and _same(current.value, item["value"]):
                action = "confirm"  # the model already has it: a confirmation, not a change
            basis = item.get("basis") or "read"
            if basis not in BASES:
                problems.append(f"{path}: basis must be one of {BASES}")
                continue
            firm = current is not None and current.known and current.confidence >= REVIEW_THRESHOLD
            if action == "set" and basis != "read" and firm:
                problems.append(
                    f"{path}: a {basis} estimate does not replace a value read at "
                    f"{current.confidence:.2f}: read the drawing, or leave it"
                )
                continue
            proposal = Proposal(
                id=f"{prefix}{len(proposals) + 1}",
                round=round_,
                path=path,
                action=action,
                reason=item.get("reason", ""),
                confidence=float(item.get("confidence", 0)),
                value=item.get("value"),
                unit=item.get("unit"),
                document=doc.name if doc else None,
                page=page if doc else None,
                line_ids=ids,
                bbox=bbox,
                raw_text=" | ".join(doc.lines[x].text for x in ids) if ids else "",
                original_value=item.get("original_value"),
                original_unit=item.get("original_unit"),
                datum=item.get("datum"),
                basis=basis,
                baseline="whole nozzle" if whole else _show(current),
            )
            proposals.append(proposal)
            taken.append(f"{proposal.id}={path}")
        text = f"taken {len(taken)}: {', '.join(taken)}" if taken else "taken none"
        if converted:
            text += "\nconverted:\n" + "\n".join(converted)
        if problems:
            text += "\nproblems:\n" + "\n".join(problems)
        touched = {
            path.split(".")[1]
            for path in (p.path for p in proposals[first:])
            if path.startswith("nozzles.") and path.split(".")[-1] in POSITION_AXES
        }
        standing = {p.path for p in proposals if p.action != "clear" and p.verdict != "reject"}
        gaps = position_gaps(eq, standing, touched) if touched else []
        if gaps:
            text += f"\nstill not drawn in the 3D, lacking: {'; '.join(gaps)}"
        return Result(text)

    fix = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "e.g. design.pressure, nozzles.N1.elevation"},
            "action": {"type": "string", "enum": list(ACTIONS)},
            "value": {"type": ["number", "string"]},
            "unit": {"type": "string"},
            "document": {"type": "string", "enum": sorted(by_name)},
            "page": {"type": "integer"},
            "line_ids": {"type": "array", "items": {"type": "string"}},
            "region": GRID_BOX,
            "original_value": {"type": ["number", "string"]},
            "original_unit": {"type": "string"},
            "datum": {
                "type": "string",
                "enum": ["bottom_tl", "base", "other"],
                "description": "where original_value is measured from; for a machine package "
                "connection z, base = height over the bottom of the base (converted for you)",
            },
            "basis": {
                "type": "string",
                "enum": list(BASES),
                "description": "read: printed text, a table cell or a dimension naming it (or "
                "arithmetic from them); measured: scaled off the drawing with measure; inferred: "
                "how such equipment is built. Estimates go to the engineer's review.",
            },
            "reason": {"type": "string"},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": ["path", "action", "reason", "confidence"],
    }
    return Tool(
        "propose",
        "Propose fixes to the model, each with evidence (a few per call).",
        {
            "type": "object",
            "properties": {"fixes": {"type": "array", "items": fix}},
            "required": ["fixes"],
        },
        propose,
    )


MODEL_VIEW_NOTE = (
    "The 3D built from the model with the proposals so far (rejected ones left out). Hold it "
    "against the drawing's views: a connection, body or size that differs, a connection the "
    "drawing shows that is not drawn (no position yet), or one the 3D check flags, needs a fix."
)


def _model_tool(eq: Equipment, proposals: list[Proposal], lock: threading.Lock) -> Tool:
    """view_model: the 3D as it would be with this pair's proposals, to compare with the GA."""

    def view(_: dict) -> Result:
        with lock:
            draft = eq.model_copy(deep=True)
            for p in proposals:
                if p.verdict != "reject":
                    apply(draft, p)
        image = render_model(refresh_derived(draft))
        gaps = position_gaps(draft, set())
        text = MODEL_VIEW_NOTE + (f"\nNot drawn, lacking: {'; '.join(gaps)}" if gaps else "")
        clash = clash_lines(draft)
        text += f"\n3D check: {'; '.join(clash)}" if clash else ""
        return Result(text, [image])

    return Tool(
        "view_model",
        "Front and plan views of the 3D built from the model and the proposals so far, to "
        "compare with the drawing's views.",
        {"type": "object", "properties": {}},
        view,
    )


def _review_tool(pending: list[Proposal]) -> Tool:
    by_id = {p.id: p for p in pending}

    def review(args: dict) -> Result:
        for item in args.get("items", []):
            proposal = by_id.get(item.get("id", ""))
            if proposal and item.get("verdict") in VERDICTS:
                proposal.verdict = item["verdict"]
                proposal.review_confidence = float(item.get("confidence", 0))
                proposal.review_reason = item.get("reason", "")
        left = [p.id for p in pending if p.verdict is None]
        return Result(f"still to review: {', '.join(left)}" if left else "all reviewed")

    item = {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "verdict": {"type": "string", "enum": list(VERDICTS)},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reason": {"type": "string"},
        },
        "required": ["id", "verdict", "confidence", "reason"],
    }
    return Tool(
        "review",
        "Your verdicts on the proposals (several per call).",
        {
            "type": "object",
            "properties": {"items": {"type": "array", "items": item}},
            "required": ["items"],
        },
        review,
    )


NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")


def _printed_elsewhere(sheet: Sheet, page: int, item: dict) -> str:
    """A region with no text around a value that is printed on the page: the reviewer rejects
    such evidence, so the critic hears it now, with the lines to cite instead."""
    if sheet.lines_in(page, item["region"]):
        return ""
    value = str(item.get("original_value") or item.get("value") or "").strip()
    if not value or len(value) < 2:
        return ""
    hits = sheet.search(re.escape(value), page)[:MAX_SUGGESTED_LINES]
    if not hits:
        return ""
    lines = "; ".join(f"{h.id} {h.text[:40]!r}" for h in hits)
    return f"the region holds no text, but the value is printed on this page: cite {lines}"


def _same(a: object, b: object) -> bool:
    try:
        return abs(float(str(a).replace(",", ".")) - float(str(b).replace(",", "."))) < 1e-6
    except ValueError:
        return str(a).strip().lower() == str(b).strip().lower()


def _evidence_hint(p: Proposal) -> str:
    """A mechanical warning for the reviewer: a set whose cited text holds neither the value
    nor the printed original is either arithmetic (the reason must show it) or wrong evidence."""
    if p.action != "set" or not p.raw_text:
        return ""
    printed = {float(n.replace(",", ".")) for n in NUMBER.findall(p.raw_text)}
    wanted = [v for v in (p.value, p.original_value) if v is not None]
    numbers = []
    for v in wanted:
        try:
            numbers.append(float(str(v).replace(",", ".")))
        except ValueError:
            return ""  # a text value: the reviewer reads it
    if any(n in printed for n in numbers):
        return ""
    return (
        " [NOTE: the cited text does not contain this number: check the arithmetic or the evidence]"
    )


def _proposal_line(p: Proposal, sheets: dict[str, Sheet]) -> str:
    target = {"set": f"set {p.value} {p.unit or ''}".strip(), "clear": "clear",
              "confirm": "confirm"}[p.action]  # fmt: skip
    evidence = "none"
    if p.document and p.bbox:
        sheet = sheets[p.document]
        box = sheet.to_grid(p.page or 1, sheet.view_of(p.page or 1, p.bbox))
        evidence = f"{p.document} p{p.page} {box} {p.raw_text!r}"
    return (
        f"{p.id} {p.path}: {target} ({p.basis}) | baseline {p.baseline} | evidence: {evidence} | "
        f"critic ({p.confidence:.2f}): {p.reason}{_evidence_hint(p)}"
    )


def _feedback(pending: list[Proposal]) -> str:
    accepted = [f"{p.id} {p.path}" for p in pending if p.verdict == "accept"]
    rejected = [
        f"{p.id} {p.path}: {p.review_reason or 'not reviewed'}"
        for p in pending
        if p.verdict != "accept"
    ]
    return (
        f"The reviewer accepted (now applied): {', '.join(accepted) or 'none'}.\n"
        "Rejected, with the reviewer's reason:\n" + "\n".join(rejected) + "\n\n"
        "For each rejected proposal: when the reviewer says the value is right but the evidence "
        "is not, propose it again citing the lines it points to; when it says the drawing gives "
        "another value (or the source was a data sheet the drawing contradicts), read the drawing "
        "for that field and propose the drawing's value. Drop it only when the documents do not "
        "give it. Propose anything else you still find, then finish."
    )


def _number(value: float | str | None, unit: str | None) -> float | str | None:
    if unit in NUMERIC_UNITS and isinstance(value, str):
        try:
            return float(value.replace(",", "."))
        except ValueError:
            return value
    return float(value) if isinstance(value, int) else value


def _evidence_source(p: Proposal) -> list[Source]:
    if not p.document:
        return []
    original = p.original_value if isinstance(p.original_value, int | float | str) else None
    raw = p.raw_text
    if p.basis != "read":  # the engineer sees at once that it is an estimate, and from what
        raw = f"{p.basis} ({raw})" if raw else f"{p.basis}: {p.reason}"[:RAW_ESTIMATE_CHARS]
    return [
        Source(
            document=p.document,
            page=p.page,
            bbox=p.bbox,
            raw_text=raw,
            method="model",
            component="nozzle" if p.path.startswith("nozzles.") else None,
            original_value=original,
            original_unit=p.original_unit,
            datum=p.datum if p.datum in DATUMS else None,
        )
    ]


UNIT_BY_FIELD = {
    **dict.fromkeys(
        (
            "elevation",
            "offset",
            "projection",
            "wall_thickness",
            "depth",
            "thickness",
            "inner_diameter",
            "top_inner_diameter",
            "tangent_length",
            "height",
            "spacing",
            "corrosion_allowance",
            "flange_diameter",
            "x",
            "y",
            "z",
            "length",
            "width",
            "base_height",
            "shaft_height",
            "shaft_offset",
            "datum_x",
            "foundation_length",
        ),
        "mm",
    ),
    "orientation": "deg",
    "size_dn": "DN",
    "pressure": "barg",
    "temperature": "degC",
}


def _unit(p: Proposal, old: Value | None) -> str | None:
    if p.unit:
        return p.unit
    if old is not None and old.unit:
        return old.unit
    if p.path.startswith("weights."):
        return "kg"
    return UNIT_BY_FIELD.get(p.path.split(".")[-1])


def apply(eq: Equipment, p: Proposal) -> None:
    """An accepted fix: the new value (or the confirmed one) with both agents' reasons."""
    confidence = round((p.confidence + p.review_confidence) / 2, 3)
    confidence = min(confidence, ESTIMATE_CAP.get(p.basis, confidence))
    checks = [
        f"critic (round {p.round}): was {p.baseline}: {p.reason}",
        f"reviewer: accepted ({p.review_confidence:.2f}) {p.review_reason}",
    ]
    if p.basis != "read":
        checks.append(f"{p.basis}, not printed: an estimate for the engineer to check")
    old = None if WHOLE_NOZZLE.match(p.path) else get_value(eq, p.path)
    if p.action == "confirm" and old is not None:
        old.confidence = max(old.confidence, confidence)
        old.checks += checks
        found = [s for s in _evidence_source(p) if s not in old.sources]
        guessed = bool(old.sources) and old.sources[0].method == "default"
        # A default was a placeholder, not a reading: the agents' evidence leads once confirmed.
        old.sources = [*found, *old.sources] if guessed else [*old.sources, *found]
        return
    if p.action == "clear" and WHOLE_NOZZLE.match(p.path):
        mark = p.path.split(".")[1]
        gone = next((n for n in eq.nozzles if n.mark == mark), None)
        eq.nozzles = [n for n in eq.nozzles if n.mark != mark]
        sources = gone.size_dn.sources if gone else []
    else:
        new = (
            Value(checks=checks)
            if p.action == "clear"
            else Value(
                value=_number(p.value, _unit(p, old)),
                unit=_unit(p, old),
                confidence=confidence,
                sources=_evidence_source(p),
                checks=checks,
            )
        )
        sources = old.sources if old is not None else []
        set_value(eq, p.path, new)
    now = "removed" if p.action == "clear" else f"{p.value} {p.unit or ''}".strip()
    eq.findings.append(
        Finding(
            path=p.path,
            severity="info",
            message=f"corrected by the critic loop: {p.baseline} -> {now}: {p.reason}",
            sources=sources,
        )
    )


DERIVED = {"derived", "default"}


def finalize(eq: Equipment, baseline: Equipment, proposals: list[Proposal]) -> Equipment:
    """What the app does after an engineer's correction: re-derive what depends on the fixed
    values (head depth from kind x diameter, nozzle location from elevation...) and run its
    checks again. A value the agents cleared as spurious stays cleared when the derivation would
    only bring the same value back; one re-derived from corrected inputs is kept."""
    cleared = {
        p.path: get_value(baseline, p.path)
        for p in proposals
        if p.verdict == "accept" and p.action == "clear" and not WHOLE_NOZZLE.match(p.path)
    }
    eq = refresh_derived(eq)
    for path, old in cleared.items():
        now = get_value(eq, path)
        rederived = now is not None and now.known and now.sources[0].method in DERIVED
        if rederived and old is not None and _same(now.value, old.value):
            set_value(eq, path, Value(checks=["cleared by the critic / reviewer agents"]))
    reanchor_elevations(eq)
    _settle_findings(eq, proposals)
    _disputes(eq, proposals)
    return eq


def _settle_findings(eq: Equipment, proposals: list[Proposal]) -> None:
    """Conflicts and warnings the agents settled leave the open list; the value keeps them in
    its checks, so the history stays."""
    settled = {p.path for p in proposals if p.verdict == "accept"}
    open_findings = []
    for finding in eq.findings:
        done = finding.path in settled or any(
            WHOLE_NOZZLE.match(s) and finding.path.startswith(s + ".") for s in settled
        )
        if finding.severity == "info" or finding.message.startswith("geometry: ") or not done:
            open_findings.append(finding)
            continue
        value = get_value(eq, finding.path)
        if value is not None:
            value.checks.append(f"settled by the agents: {' '.join(finding.message.split())}")
    eq.findings = open_findings


def _disputes(eq: Equipment, proposals: list[Proposal]) -> None:
    """Fixes the reviewer never accepted stay out of the model, as findings for the engineer."""
    accepted = {p.path for p in proposals if p.verdict == "accept"}
    last: dict[str, Proposal] = {}
    for p in proposals:
        if p.verdict != "accept" and p.path not in accepted:
            last[p.path] = p
    for p in last.values():
        severity = "info" if p.review_confidence >= REVIEW_THRESHOLD else "warning"
        eq.findings.append(
            Finding(
                path=p.path,
                severity=severity,
                message=f"critic proposed {p.action} {p.value if p.value is not None else ''} "
                f"({p.reason}); reviewer rejected: {p.review_reason or 'not reviewed'}",
                sources=_evidence_source(p),
            )
        )


def _focus_loop(
    focus: str, eq: Equipment, sheets: list[Sheet], lock: threading.Lock
) -> tuple[list[Proposal], dict[str, int]]:
    """One critic <-> reviewer pair on its part of the model, for at most CRITIC_ROUNDS."""
    rev = eq.revision
    by_name = {d.name: d for d in sheets}
    proposals: list[Proposal] = []
    usage: dict[str, int] = defaultdict(int)
    critic = reviewer = None
    with lock:
        task: list[dict] | str = _initial_task(eq, sheets, focus)
        intro = "Documents: " + "; ".join(d.describe() for d in sheets) + f"\n{frame_note(eq)}\n\n"
    for round_ in range(1, CRITIC_ROUNDS + 1):
        start = len(proposals)
        critic = run_agent(
            f"critic-{focus}:{rev}",
            CRITIC_MODEL,
            CRITIC,
            task,
            [
                *document_tools(sheets),
                _model_tool(eq, proposals, lock),
                _propose_tool(eq, sheets, proposals, round_, focus, lock),
            ],
            CRITIC_TURNS[focus],
            history=critic.messages if critic else None,
        )
        _add(usage, critic.usage)
        pending = proposals[start:]
        if not pending:
            break
        review_task = (
            ("" if reviewer else intro)
            + f"Proposals (round {round_}):\n"
            + "\n".join(_proposal_line(p, by_name) for p in pending)
        )
        reviewer = run_agent(
            f"reviewer-{focus}:{rev}",
            REVIEWER_MODEL,
            REVIEWER,
            review_task,
            [*document_tools(sheets), _model_tool(eq, proposals, lock), _review_tool(pending)],
            CRITIC_TURNS["reviewer"],
            history=reviewer.messages if reviewer else None,
        )
        _add(usage, reviewer.usage)
        with lock:
            for p in pending:
                if p.verdict == "accept":
                    apply(eq, p)
        if all(p.verdict == "accept" for p in pending):
            break
        task = _feedback(pending)
    return proposals, usage


def _add(total: dict[str, int], usage: dict[str, int]) -> None:
    for key, count in usage.items():
        total[key] += count


def critique(
    baseline: Equipment, sheets: list[Sheet]
) -> tuple[Equipment, list[Proposal], dict[str, int]]:
    """The deterministic model checked and corrected by the critic <-> reviewer pairs (one per
    part, in parallel): the corrected model, every proposal with its verdict, the token usage."""
    eq = baseline.model_copy(deep=True)
    lock = threading.Lock()
    with ThreadPoolExecutor(len(FOCUS)) as pool:
        parts = list(pool.map(lambda focus: _focus_loop(focus, eq, sheets, lock), FOCUS))
    proposals = sorted(
        (p for part, _ in parts for p in part), key=lambda p: (p.round, natural_key(p.id))
    )
    usage: dict[str, int] = defaultdict(int)
    for _, part_usage in parts:
        _add(usage, part_usage)
    return finalize(eq, baseline, proposals), proposals, dict(usage)


def _agent_entry(p: dict) -> dict:
    """One proposal as the trace keeps it: what was asked, on what evidence, and both verdicts."""
    evidence = None
    if p["document"]:
        evidence = {"document": p["document"], "page": p["page"], "raw_text": p["raw_text"]}
    return {
        "round": p["round"],
        "action": p["action"],
        "value": p["value"],
        "unit": p["unit"],
        "evidence": evidence,
        "critic": {"reason": p["reason"], "confidence": p["confidence"]},
        "reviewer": {
            "verdict": p["verdict"] or "not reviewed",
            "reason": p["review_reason"],
            "confidence": p["review_confidence"],
        },
    }


def _agent_cluster(p: dict, kept: bool) -> dict:
    """A proposed value as a reading: the one used when accepted, a rejected one otherwise."""
    reviewer = p["review_reason"] or "not reviewed"
    readings = []
    if p["document"]:
        readings.append(
            {
                "document": p["document"],
                "page": p["page"],
                "origin": AGENTS_ORIGIN,
                "score": p["confidence"],
                "raw_text": p["raw_text"],
            }
        )
    return {
        "value": p["value"],
        "unit": p["unit"],
        "strength": p["review_confidence"] if kept else p["confidence"],
        "reason": "kept"
        if kept
        else f"proposed by the critic, rejected by the reviewer: {reviewer}",
        "readings": readings,
    }


def reanchor_elevations(eq: Equipment) -> None:
    """Heights the agents read from another datum follow the model's current reference: a
    vessel's elevations from the bottom tangent line its support height (a placeholder until an
    engineer enters the real one), a package's connection heights from the bottom of the base
    its shaft height."""
    if eq.mechanical:
        shaft = eq.package.shaft_height.number
        if shaft is not None:
            note = f"from the bottom of the base - shaft {shaft:g}"
            for nozzle in eq.nozzles:
                _reanchor(nozzle.z, "base", -shaft, note)
        return
    support = eq.support.height.number
    if eq.horizontal or support is None:
        return
    for nozzle in eq.nozzles:
        note = f"from the bottom tangent line + support {support:g}"
        _reanchor(nozzle.elevation, "bottom_tl", support, note)


def _reanchor(value: Value, datum: str, shift: float, note: str) -> None:
    """A value the agents read from `datum`: its printed number plus `shift`."""
    source = value.sources[0] if value.known and value.sources else None
    printed = source.original_value if source else None
    if (
        source is None
        or source.method != "model"
        or source.datum != datum
        or not isinstance(printed, int | float)
        or (source.original_unit or "mm") != "mm"
    ):
        return
    anchored = round(float(printed) + shift, 1)
    if anchored != value.number:
        value.value = anchored
        value.checks = [*value.checks, f"re-anchored: printed {printed:g} {note}"]


def trace_with_decisions(
    records: list[dict], eq: Equipment, proposals: list[Proposal]
) -> list[dict]:
    """The rules' per-field trace with the agents' decisions added: an `agents` list on every
    field they touched, their accepted value as the reading used (the rules' one marked replaced),
    rejected proposals as readings not used, with the reviewer's reason."""
    base = {r["path"]: r for r in records}
    current = dict(iter_values(eq))
    touched: dict[str, list[dict]] = defaultdict(list)
    for proposal in proposals:
        p = asdict(proposal)
        if WHOLE_NOZZLE.match(p["path"]):  # a removed nozzle: every field of it
            for known in [*base, *current]:
                if known.startswith(p["path"] + "."):
                    touched[known].append(p)
        else:
            touched[p["path"]].append(p)
    out = []
    for field_path in dict.fromkeys([*base, *current, *touched]):
        value = current.get(field_path)
        own = touched.get(field_path, [])
        known = value is not None and value.known
        if not known and field_path not in base and not own:
            continue
        record = dict(base.get(field_path) or {"path": field_path, "filled_by": None})
        clusters = [dict(c) for c in record.get("clusters", [])]
        accepted = [p for p in own if p["verdict"] == "accept" and p["action"] in ("set", "clear")]
        if accepted:
            last = accepted[-1]
            replaced = "replaced" if last["action"] == "set" else "cleared"
            for cluster in clusters:
                if cluster.get("reason") == "kept":
                    cluster["reason"] = f"{replaced} by the {AGENTS_ORIGIN}"
            if last["action"] == "set":
                clusters.append(_agent_cluster(last, kept=True))
        confirmed = [p for p in own if p["verdict"] == "accept" and p["action"] == "confirm"]
        if confirmed and not accepted and known:
            agreed = {**confirmed[-1], "value": value.value, "unit": value.unit}
            kept = next((c for c in clusters if c.get("reason") == "kept"), None)
            if kept is None:
                clusters.append(_agent_cluster(agreed, kept=True))
            else:
                kept["readings"] = [*kept["readings"], *_agent_cluster(agreed, True)["readings"]]
        clusters += [_agent_cluster(p, kept=False) for p in own
                     if p["verdict"] != "accept" and p["action"] == "set"]  # fmt: skip
        first = value.sources[0] if value is not None and value.sources else None
        record.update(
            value=value.value if value is not None else None,
            unit=value.unit if value is not None else record.get("unit"),
            confidence=value.confidence if value is not None else 0.0,
            checks=value.checks if value is not None else record.get("checks", []),
            method=first.method if first else record.get("method"),
            clusters=clusters,
            agents=[_agent_entry(p) for p in own],
        )
        out.append(record)
    return out
