"""Interpreter: what the engineer says in the viewer chat -> cards (memory/contract.py).

One call to the Databricks Haiku endpoint per message, answering a strict JSON schema. The model
only *proposes* cards; code decides which survive and what they do:

- every card must quote the engineer literally (`quote` is a piece of one of their messages);
- a directive's key must be a field of this equipment, a `set` / `default` value must be in the
  quote, a `carry_from_revision` revision must exist;
- a knowledge card's triggers must be printed in this equipment's documents, its statement short
  and free of equipment values (memory/wiki.py guards);
- the preview and the list of changes are built by code, never described by the model;
- nothing is applied here: only the engineer's confirmation does (memory/session.py).

The context the model gets is built by code too: current values, valid paths, revisions and the
drawing lines that contain the engineer's words. No tools, no loop: one request, one answer.
"""

from __future__ import annotations

import json
import re
import urllib.error
from functools import cache
from pathlib import Path

from ga2model.config import DATA_DIR, VLM_MODEL
from ga2model.extract.layout import rows, text_of
from ga2model.extract.readers.local_vlm import _answer_text, _post
from ga2model.extract.units import normalize
from ga2model.ingest import discover, load_pages
from ga2model.memory.contract import (
    DIRECTIVE_OPS,
    KNOWLEDGE_CLASSES,
    Card,
    Interpretation,
    answer_schema,
)
from ga2model.memory.episodes import Directive, Scope
from ga2model.memory.session import ChatTurn, Proposal, Session, build_preview, preview_dir
from ga2model.memory.wiki import Evidence, Rejected, WikiEntry, check_form, check_grounded
from ga2model.schema import Equipment, Nozzle, get_value, iter_values
from ga2model.snapshot import MissingBase

EQUIPMENT_FILE = "equipment.json"
NOZZLE_FIELDS = sorted(set(Nozzle.model_fields) - {"mark"})
MAX_DRAWING_LINES = 25
MAX_LINE_CHARS = 160
MAX_HISTORY_TURNS = 8
MAX_PREVIEW_LINES = 10
MAX_ANSWER_TOKENS = 2048
MIN_WORD_CHARS = 3
SEPARATORS = re.compile(r"[\s.,']")
TO_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0}
ANSWER_FORMAT = (
    "\n\n(Answer with only one JSON object, no other text, like:"
    ' {"reply": "...", "question": "", "cards": [{"kind": "directive", "type": "add",'
    ' "key": "support.height", "quote": "...", "scope": "this_equipment", "value": "5",'
    ' "unit": "mm", "from_revision": "", "triggers": [], "statement": ""}]})'
)

SYSTEM = """You turn what an engineer says about the draft 3D model of one piece of equipment
(vessel, column, tank) into cards. The model was reconstructed from its General Arrangement
drawing (GA) and data sheet. The engineer writes or speaks in Spanish or English.

A card is one of:
- kind "directive": a change for this equipment. type:
  - "set": the engineer states the value of a field (value + unit as they said it);
  - "add": the engineer states an amount to add to the current value ("súmale 5", "500 mm
    más"); value is that amount, negative to subtract ("quítale 5" -> -5). Never compute the
    result yourself;
  - "default": a value to use only where nothing was read;
  - "carry_from_revision": copy what another revision read (from_revision, e.g. "rev1").
  key: a path from VALID PATHS (`*` allowed for nozzles, e.g. nozzles.*.projection).
  scope: "this_revision", "this_equipment" or "equipment_type".
- kind "knowledge": how drawings are written, useful to read OTHER drawings. type: one of
  label_alias, header_alias, value_format, datum_convention, layout_hint, equipment_convention.
  key: the schema path or schedule column it is about. triggers: words exactly as printed in
  DRAWING LINES. statement: one short general sentence without this equipment's numbers.

Hard rules:
- quote: copy, word for word, the part of the engineer's message the card comes from. If you
  cannot quote it, do not create the card.
- Never invent a value, a path or a printed word. Values come only from the engineer's words;
  triggers only from DRAWING LINES.
- Do not generalise one correction into knowledge unless the engineer says it is general
  ("siempre", "en estos planos", "always", "in these drawings").
- If the request is ambiguous, write one short `question` and no cards.
- reply: one or two sentences in the engineer's language saying what you understood. Never say
  that anything is applied or saved: the engineer confirms the preview.
- Unused card fields are empty strings or empty lists."""


@cache
def _pages(path: Path) -> tuple:
    return tuple(load_pages(path))


def _documents(tag: str, revision: str) -> list[Path]:
    docs = discover(DATA_DIR).get(tag)
    if docs is None:
        return []
    return [p for p in (docs.ga.get(revision), docs.hdm, docs.vesor) if p]


def page_texts(tag: str, revision: str) -> list[str]:
    return [
        " ".join(t.text for t in page.tokens)
        for path in _documents(tag, revision)
        for page in _pages(path)
    ]


# ---------- context, built by code ----------
def _values(eq: Equipment) -> str:
    main = [
        f"{p} = {v.value} {v.unit or ''} (conf {v.confidence:.2f})"
        for p, v in iter_values(eq)
        if not p.startswith("nozzles.") and v.known
    ]
    nozzles = [
        f"{n.mark}: DN {n.size_dn.value}, {n.location.value}, elev {n.elevation.value}, "
        f"orient {n.orientation.value}, proj {n.projection.value}"
        for n in eq.nozzles
    ]
    return "\n".join(main + ["nozzles:"] + nozzles)


def _paths(eq: Equipment) -> str:
    plain = sorted(p for p, _ in iter_values(eq) if not p.startswith("nozzles."))
    marks = ", ".join(n.mark for n in eq.nozzles) or "none"
    return (
        ", ".join(plain)
        + f"\nnozzles.<MARK>.<field> with MARK in [{marks}] or *,"
        + f" field in [{', '.join(NOZZLE_FIELDS)}]"
    )


def _drawing_lines(session: Session, text: str) -> list[tuple[str, int, str]]:
    """(document, page, line) of the documents' lines that contain one of the engineer's words."""
    words = {w for w in normalize(text).split() if len(w) >= MIN_WORD_CHARS}
    found = []
    for path in _documents(session.tag, session.revision):
        for page in _pages(path):
            for row in rows(page.tokens):
                line = text_of(row)
                if words & set(normalize(line).split()):
                    found.append((path.name, page.number, line[:MAX_LINE_CHARS]))
                    if len(found) >= MAX_DRAWING_LINES:
                        return found
    return found


def _revisions(rev_dir: Path) -> list[str]:
    return sorted(p.name for p in rev_dir.parent.iterdir() if (p / EQUIPMENT_FILE).exists())


def _context(session: Session, rev_dir: Path, eq: Equipment, text: str) -> str:
    lines = "\n".join(f"{d} p{p}: {line}" for d, p, line in _drawing_lines(session, text))
    pending = "\n".join(f"- {p.explanation}" for p in session.pending) or "none"
    return (
        f"EQUIPMENT {session.tag} {session.revision} ({eq.equipment_type.value})\n"
        f"REVISIONS: {', '.join(_revisions(rev_dir))}\n\n"
        f"CURRENT VALUES:\n{_values(eq)}\n\nVALID PATHS:\n{_paths(eq)}\n\n"
        f"DRAWING LINES with the engineer's words:\n{lines or 'none'}\n\n"
        f"ALREADY PENDING (do not repeat):\n{pending}"
    )


# ---------- one request ----------
def _ask(system: str, messages: list[dict]) -> Interpretation:
    """The Databricks endpoint refuses structured output for these models, so the schema goes in
    the prompt, the format reminder at the end of the last message, and code validates."""
    schema = json.dumps(answer_schema())
    last = messages[-1] | {"content": messages[-1]["content"] + ANSWER_FORMAT}
    payload = {
        "model": VLM_MODEL,
        "messages": [
            {"role": "system", "content": f"{system}\n\nAnswer JSON schema:\n{schema}"},
            *messages[:-1],
            last,
        ],
        "max_tokens": MAX_ANSWER_TOKENS,
    }
    choice = _post(payload)
    text = _answer_text(choice)
    try:
        return Interpretation.model_validate_json(text)
    except ValueError:
        # The model answered in prose (it does so when it wants to ask): show it as a question,
        # with no cards, so nothing can change on an answer the code could not check.
        return Interpretation(reply="", question=text.strip() or "¿Puedes repetirlo?")


# ---------- validation, by code ----------
def _compact(text: str) -> str:
    return SEPARATORS.sub("", normalize(text))


def _number_text(value: float) -> str:
    return f"{value:g}"


def _value_in_quote(value: str, quote: str) -> bool:
    try:
        number = float(value.replace(",", "."))
    except ValueError:
        return normalize(value) in normalize(quote)
    numbers = re.findall(r"\d+(?:[.,]\d+)*", quote)
    candidates = {n.replace(".", "").replace(",", "") for n in numbers}
    candidates |= {n.replace(",", ".") for n in numbers}
    return any(_number_text(float(c)) == _number_text(number) for c in candidates)


def _valid_path(eq: Equipment, path: str) -> bool:
    known = {p for p, _ in iter_values(eq)}
    if path in known:
        return True
    parts = path.split(".")
    if parts[0] == "nozzles" and len(parts) == 3:
        return parts[2] in NOZZLE_FIELDS
    return "*" in path and any(Directive(op="set", path=path).selects(p) for p in known)


def _scope(session: Session, eq: Equipment, card: Card) -> Scope:
    if card.scope == "this_revision":
        return Scope(tag=session.tag, revision=session.revision)
    if card.scope == "equipment_type":
        return Scope(equipment_type=str(eq.equipment_type.value))
    return Scope(tag=session.tag)


def _number(text: str) -> float:
    try:
        return float(text.replace(",", "."))
    except ValueError as err:
        raise Rejected(f"{text!r} is not a number") from err


def _added(card: Card, eq: Equipment) -> tuple[float, str | None]:
    """`add`: the current value plus the stated amount, in the field's unit."""
    current = get_value(eq, card.key)
    if current is None or current.number is None:
        raise Rejected(f"{card.key} has no number to add to")
    amount = _number(card.value)
    unit = current.unit
    if card.unit and card.unit != unit:
        if card.unit not in TO_MM or unit not in TO_MM:
            raise Rejected(f"cannot add {card.unit} to a value in {unit}")
        amount = amount * TO_MM[card.unit] / TO_MM[unit]
    result = round(current.number + amount, 6)
    if unit in TO_MM and result <= 0:
        raise Rejected(f"{card.key} would be {result} {unit}: a length must stay positive")
    return result, unit


def _directive(card: Card, session: Session, eq: Equipment, rev_dir: Path) -> Proposal:
    if card.type not in DIRECTIVE_OPS:
        raise Rejected(f"unknown operation {card.type!r}")
    if not _valid_path(eq, card.key):
        raise Rejected(f"{card.key} is not a field of this equipment")
    op, unit = card.type, card.unit or None
    if card.type == "carry_from_revision":
        if card.from_revision not in _revisions(rev_dir):
            raise Rejected(f"there is no revision {card.from_revision!r}")
        value = None
    elif card.type == "add":
        if "*" in card.key or not _value_in_quote(card.value.lstrip("-+"), card.quote):
            raise Rejected(f"the amount {card.value!r} is not in your words")
        (value, unit), op = _added(card, eq), "set"
    else:
        if not card.value or not _value_in_quote(card.value, card.quote):
            raise Rejected(f"the value {card.value!r} is not in your words")
        try:
            value = float(card.value.replace(",", "."))
        except ValueError:
            value = card.value
    directive = Directive(
        op=op,
        path=card.key,
        value=value,
        unit=unit,
        from_revision=card.from_revision or None,
    )
    said = card.value or card.from_revision
    return Proposal(
        kind="directive",
        explanation=f"{card.type} {card.key} {said} {card.unit}".strip()
        + (f" -> {value} {unit or ''}" if card.type == "add" else ""),
        directive=directive,
        scope=_scope(session, eq, card),
        card=card,
    )


def _where(session: Session, trigger: str) -> tuple[str, int | None]:
    wanted = normalize(trigger)
    for path in _documents(session.tag, session.revision):
        for page in _pages(path):
            if wanted in normalize(" ".join(t.text for t in page.tokens)):
                return path.name, page.number
    return "", None


def _knowledge(card: Card, session: Session, eq: Equipment) -> Proposal:
    if card.type not in KNOWLEDGE_CLASSES:
        raise Rejected(f"unknown knowledge class {card.type!r}")
    document, page = _where(session, card.triggers[0]) if card.triggers else ("", None)
    entry = WikiEntry(
        type=card.type,
        key=card.key,
        triggers=card.triggers,
        statement=card.statement,
        quote=card.quote,
        equipment_type=str(eq.equipment_type.value) if card.scope == "equipment_type" else None,
        evidence=[
            Evidence(
                episode=session.id,
                tag=session.tag,
                revision=session.revision,
                document=document,
                page=page,
            )
        ],
    )
    check_form(entry)
    check_grounded(entry, page_texts(session.tag, session.revision))
    return Proposal(kind="wiki", explanation=f"{card.type} {card.key}: {card.statement}",
                    wiki=entry, card=card)  # fmt: skip


def _accept(card: Card, session: Session, eq: Equipment, rev_dir: Path) -> Proposal:
    said = _compact(session.instruction())
    if not card.quote or _compact(card.quote) not in said:
        raise Rejected("it does not quote what you said")
    if card.kind == "directive":
        return _directive(card, session, eq, rev_dir)
    return _knowledge(card, session, eq)


def _preview_text(session: Session, rev_dir: Path, publish) -> str:
    if not any(p.kind == "directive" for p in session.pending):
        return ""
    try:
        changed = build_preview(session, rev_dir, publish)
    except MissingBase as err:
        return f"\n\nSin vista previa: {err}"
    shown = changed[:MAX_PREVIEW_LINES]
    more = len(changed) - len(shown)
    lines = "\n".join(f"· {c}" for c in shown) + (f"\n· (+{more} más)" if more > 0 else "")
    return f"\n\nVista previa:\n{lines or '· ningún valor cambia'}"


def _working(session: Session, rev_dir: Path) -> Equipment:
    """The equipment the engineer is looking at: the preview while changes are pending (so a
    second "súmale" adds to the first), else the saved revision."""
    preview = preview_dir(rev_dir, session) / EQUIPMENT_FILE
    shown = preview if session.pending and preview.exists() else rev_dir / EQUIPMENT_FILE
    return Equipment.model_validate_json(shown.read_text())


def _replace(session: Session, proposal: Proposal) -> None:
    """A new directive on a field replaces the pending one on the same field: the preview
    already carries the old one, so its value is folded into the new one."""
    if proposal.directive:
        session.pending = [
            p
            for p in session.pending
            if not p.directive or p.directive.path != proposal.directive.path
        ]
    session.pending.append(proposal)


def reply(session: Session, rev_dir: Path, text: str, publish, client=None) -> str:
    """One engineer message in, the answer out; accepted cards land on the session as pending
    proposals. `client` is unused (kept for callers of the previous interpreter)."""
    session.turns.append(ChatTurn(role="engineer", text=text))
    eq = _working(session, rev_dir)
    history = [
        {"role": "user" if t.role == "engineer" else "assistant", "content": t.text}
        for t in session.turns[-MAX_HISTORY_TURNS:]
    ]
    system = SYSTEM + "\n\n" + _context(session, rev_dir, eq, text)
    try:
        interpretation = _ask(system, history)
    except (urllib.error.URLError, TimeoutError, ValueError) as err:
        answer = f"No he podido consultar el modelo ({type(err).__name__}); no se ha cambiado nada."
        session.turns.append(ChatTurn(role="agent", text=answer))
        return answer
    rejected = []
    if not interpretation.question:
        for card in interpretation.cards:
            try:
                _replace(session, _accept(card, session, eq, rev_dir))
            except (Rejected, ValueError) as err:
                rejected.append(f"· {card.type} {card.key}: {err}")
    answer = interpretation.question or interpretation.reply
    if rejected:
        answer += "\n\nNo lo he apuntado:\n" + "\n".join(rejected)
    if session.pending and not interpretation.question:
        answer += _preview_text(session, rev_dir, publish)
        answer += "\n\nConfirma con ✓ (o di «confirmado») o dime qué ajustar."
    session.turns.append(ChatTurn(role="agent", text=answer))
    return answer
