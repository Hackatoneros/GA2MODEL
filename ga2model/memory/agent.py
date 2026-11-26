"""Chat agent for the engineer in the viewer (Claude API, Tool Runner).

The engineer says, by text or voice, what is wrong in the 3D model or the data. The agent looks
at the extracted values and the drawing text, and turns the request into *proposals* on the
session: deterministic directives, drawing-wiki entries or rule tasks. It then rebuilds a preview
and tells the engineer what changed. It cannot apply anything: only the engineer's confirm does
(memory/session.py), and every wiki entry still goes through the admission guards.

Guard rails against invention, enforced by the tools rather than by the prompt alone:
- a directive's path must exist in the equipment (or be a valid nozzle field);
- a wiki entry is rejected unless its triggers are printed in this equipment's documents and its
  statement is short and carries no equipment value;
- values come from the engineer or from text the agent found with `find_text`.

Needs an Anthropic API key in the environment (ANTHROPIC_API_KEY or an `ant auth login`
profile). The system prompt is fixed: what engineers taught lives in the wiki, not here.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import anthropic
from anthropic import beta_tool

from ga2model.config import DATA_DIR, MEMORY_MODEL
from ga2model.extract.layout import rows, text_of
from ga2model.extract.units import normalize
from ga2model.ingest import discover, load_pages
from ga2model.memory.episodes import Directive, Scope
from ga2model.memory.session import ChatTurn, Proposal, Session, build_preview
from ga2model.memory.wiki import Evidence, Rejected, WikiEntry, check_form, check_grounded
from ga2model.schema import Equipment, Nozzle, get_value, iter_values

EQUIPMENT_FILE = "equipment.json"
MAX_ITERATIONS = 14
MAX_FOUND_LINES = 12
NOZZLE_FIELDS = set(Nozzle.model_fields) - {"mark"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM = """You help an engineer correct the draft 3D model of one piece of equipment (a pressure
vessel, column or tank) that was reconstructed from its General Arrangement drawing (GA) and data
sheet. The engineer sees the model and the extracted data in a viewer and tells you, in Spanish
or English, by text or voice, what is wrong.

Your job is to turn the request into proposals, rebuild a preview and explain it. You cannot
change the real model: the engineer confirms the preview with a tick, or discards it.

Choose the kind of proposal:
- directive: a change for this equipment, or for every equipment of a type, that a rule can apply
  the same way every time. Ops: `set` (a value the engineer stated), `default` (fill only where
  nothing was read), `carry_from_revision` (copy what another revision of this equipment read).
- wiki: general knowledge about how drawings are written (a label, a schedule header, a value
  format, a datum convention, where data sits on the sheet) that helps read *other* drawings.
  Only for facts printed in the drawing; triggers are the exact words as printed.
- rule: a reading bug that needs a code change; describe it precisely for a developer.

Rules:
- Use only values the engineer stated or text you found with find_text. Never invent a value.
- Check the current value with get_value before proposing a change to it.
- If the request is ambiguous, ask one short question instead of proposing.
- After proposing, call preview and tell the engineer, briefly and in their language, what will
  change. Then ask them to confirm or say what to adjust.
- Never say a change is applied or saved: it waits for the engineer's confirmation."""


@cache
def _pages(path: Path) -> tuple:
    return tuple(load_pages(path))


def _documents(tag: str, revision: str) -> list[Path]:
    docs = discover(DATA_DIR).get(tag)
    if docs is None:
        return []
    found = [p for p in (docs.ga.get(revision), docs.hdm, docs.vesor) if p]
    return found


def page_texts(tag: str, revision: str) -> list[str]:
    return [
        " ".join(t.text for t in page.tokens)
        for path in _documents(tag, revision)
        for page in _pages(path)
    ]


def _valid_path(eq: Equipment, path: str) -> bool:
    known = {p for p, _ in iter_values(eq)}
    if path in known:
        return True
    parts = path.split(".")
    if parts[0] == "nozzles" and len(parts) == 3:
        return parts[2] in NOZZLE_FIELDS
    return "*" in path and any(Directive(op="set", path=path).selects(p) for p in known)


def _scope(session: Session, eq: Equipment, applies_to: str) -> Scope:
    if applies_to == "this_revision":
        return Scope(tag=session.tag, revision=session.revision)
    if applies_to == "equipment_type":
        return Scope(equipment_type=str(eq.equipment_type.value))
    return Scope(tag=session.tag)


def _tools(session: Session, rev_dir: Path, publish) -> list:
    eq = Equipment.model_validate_json((rev_dir / EQUIPMENT_FILE).read_text())

    @beta_tool
    def summary() -> str:
        """Main dimensions, support and the nozzles of the current model, with confidences."""
        main = [
            f"{p} = {v.value} {v.unit or ''} (conf {v.confidence:.2f})"
            for p, v in iter_values(eq)
            if not p.startswith("nozzles.") and v.known
        ]
        nozzles = [
            f"{n.mark}: DN {n.size_dn.value}, loc {n.location.value}, elev {n.elevation.value}, "
            f"orient {n.orientation.value} (conf {n.orientation.confidence:.2f}), "
            f"proj {n.projection.value}"
            for n in eq.nozzles
        ]
        return "\n".join(main + ["nozzles:"] + nozzles)

    @beta_tool
    def get_value_info(path: str) -> str:
        """The value at a schema path (e.g. shell.thickness, nozzles.A1.orientation), where it was
        read and how confident the extraction is.

        Args:
            path: dotted schema path.
        """
        value = get_value(eq, path)
        if value is None:
            return f"no value at {path}"
        sources = [f"{s.document} p{s.page} '{s.raw_text}' [{s.method}]" for s in value.sources]
        return f"{path} = {value.value} {value.unit or ''}; conf {value.confidence}; {sources}"

    @beta_tool
    def find_text(query: str) -> str:
        """Search this equipment's documents (GA of this revision, data sheet, nozzle
        orientation drawing) for lines of text containing `query`.

        Args:
            query: words to look for, as printed.
        """
        wanted, found = normalize(query), []
        for path in _documents(session.tag, session.revision):
            for page in _pages(path):
                for row in rows(page.tokens):
                    line = text_of(row)
                    if wanted in normalize(line):
                        found.append(f"{path.name} p{page.number} y={row[0].cy:.0f}: {line[:200]}")
        return "\n".join(found[:MAX_FOUND_LINES]) or f"'{query}' is not printed in the documents"

    @beta_tool
    def propose_directive(
        op: str,
        path: str,
        explanation: str,
        applies_to: str = "this_equipment",
        value: str = "",
        unit: str = "",
        from_revision: str = "",
    ) -> str:
        """Propose a deterministic change (pending until the engineer confirms).

        Args:
            op: set, default or carry_from_revision.
            path: schema path, `*` allowed (e.g. nozzles.*.orientation).
            explanation: why, in one sentence.
            applies_to: this_revision, this_equipment or equipment_type.
            value: the value for set/default, as the engineer stated it (number or text).
            unit: unit of the value (mm, deg, kg, barg, degC), empty for text.
            from_revision: for carry_from_revision, the revision to copy from (e.g. rev2).
        """
        if op not in ("set", "default", "carry_from_revision"):
            return "rejected: op must be set, default or carry_from_revision"
        if not _valid_path(eq, path):
            return f"rejected: {path} is not a field of this equipment"
        if op != "carry_from_revision" and value == "":
            return "rejected: set and default need the value the engineer stated"
        if op == "carry_from_revision" and not (rev_dir.parent / from_revision).is_dir():
            return f"rejected: there is no revision {from_revision!r} of this equipment"
        try:
            parsed: float | str = float(value)
        except ValueError:
            parsed = value
        directive = Directive(
            op=op,
            path=path,
            value=parsed if value != "" else None,
            unit=unit or None,
            from_revision=from_revision or None,
        )
        session.pending.append(
            Proposal(
                kind="directive",
                explanation=explanation,
                directive=directive,
                scope=_scope(session, eq, applies_to),
            )
        )
        return f"pending: {op} {path} ({applies_to})"

    @beta_tool
    def propose_wiki(
        entry_type: str,
        key: str,
        triggers: list[str],
        statement: str,
        document: str,
        page: int,
    ) -> str:
        """Propose general knowledge about how drawings are written, for reading other drawings.

        Args:
            entry_type: label_alias, header_alias, value_format, datum_convention, layout_hint
                or equipment_convention.
            key: schema path, schedule column or topic it is about (e.g. design.pressure).
            triggers: the exact words printed on the drawing that show it applies.
            statement: one short general sentence, without this equipment's values.
            document: file name where you found the triggers (from find_text).
            page: page number where you found them.
        """
        try:
            entry = WikiEntry(
                type=entry_type,
                key=key,
                triggers=triggers,
                statement=statement,
                equipment_type=None,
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
        except (ValueError, Rejected) as err:
            return f"rejected: {err}"
        session.pending.append(Proposal(kind="wiki", explanation=statement, wiki=entry))
        return f"pending wiki entry: {entry_type} {key}"

    @beta_tool
    def propose_rule(task: str, explanation: str) -> str:
        """Record a reading bug that needs a code change (for the patch agent and a developer).

        Args:
            task: precise description: which drawing pattern, which field, expected result.
            explanation: why a directive or a wiki entry does not solve it.
        """
        session.pending.append(Proposal(kind="rule", explanation=explanation, rule_task=task))
        return "pending rule task"

    @beta_tool
    def clear_proposals() -> str:
        """Drop every pending proposal of this session (to start over)."""
        session.pending.clear()
        return "no pending proposals"

    @beta_tool
    def preview() -> str:
        """Rebuild the model with the pending directives and list what would change."""
        changed = build_preview(session, rev_dir, publish)
        others = [p.kind for p in session.pending if p.kind != "directive"]
        lines = changed[:40] + ([f"(+{len(changed) - 40} more)"] if len(changed) > 40 else [])
        return "\n".join(lines or ["no value changes"]) + (
            f"\nalso pending, applied on confirm: {others}" if others else ""
        )

    return [
        summary,
        get_value_info,
        find_text,
        propose_directive,
        propose_wiki,
        propose_rule,
        clear_proposals,
        preview,
    ]


def reply(session: Session, rev_dir: Path, text: str, publish, client=None) -> str:
    """One engineer message in, the agent's answer out; proposals land on the session."""
    session.turns.append(ChatTurn(role="engineer", text=text))
    messages = [
        {"role": "user" if t.role == "engineer" else "assistant", "content": t.text}
        for t in session.turns
    ]
    try:
        client = client or anthropic.Anthropic()
        runner = client.beta.messages.tool_runner(
            model=MEMORY_MODEL,
            max_tokens=16000,
            system=SYSTEM,
            tools=_tools(session, rev_dir, publish),
            messages=messages,
            max_iterations=MAX_ITERATIONS,
            output_config={"effort": "medium"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        final = None
        for message in runner:
            final = message
    except anthropic.AuthenticationError:
        return "Las credenciales de la API de Anthropic no son válidas."
    except TypeError as err:  # the SDK raises this when no credential is configured at all
        if "authentication" not in str(err):
            raise
        return "No hay credenciales de la API de Anthropic configuradas (ANTHROPIC_API_KEY)."
    except anthropic.APIConnectionError:
        return "No se pudo conectar con la API de Anthropic."
    except anthropic.APIStatusError as err:
        return f"La API de Anthropic devolvió un error ({err.status_code})."
    if final is None or final.stop_reason == "refusal":
        answer = "No puedo ayudar con esta petición."
    else:
        answer = "\n".join(b.text for b in final.content if b.type == "text").strip()
    session.turns.append(ChatTurn(role="agent", text=answer or "(sin respuesta)"))
    return answer
