"""The contract between the interpreter (what the engineer says) and the generaliser (what it
reads): the only thing the interpreter may produce, the only thing the knowledge base stores.

A *card* is one of two kinds:
- `directive`: a change for this equipment (or every equipment of a type) that code applies the
  same way every time: `set` a value the engineer stated, `add` an amount they stated to the
  current value (code computes the result once and stores it as a `set`), `default` where
  nothing was read, `carry_from_revision` what another revision of the equipment read;
- `knowledge`: how drawings are written, of a fixed class, tied to the words that are printed
  (`triggers`), for the generaliser to read other drawings.

Every card carries `quote`: the exact piece of the engineer's message it comes from. A card the
model cannot quote does not exist: that is what keeps it from over-interpreting.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

CardKind = Literal["directive", "knowledge"]
DirectiveOp = Literal["set", "add", "default", "carry_from_revision"]
KnowledgeClass = Literal[
    "label_alias",  # key: schema path; triggers: the label as printed ("P. DIS.")
    "header_alias",  # key: schedule column; triggers: the header as printed ("COTA EJE")
    "value_format",  # key: field or column; how its value is written
    "datum_convention",  # key: what is measured; from where ("TO T.L." = bottom TL)
    "layout_hint",  # key: field group; where on the sheet it is
    "equipment_convention",  # key: equipment type; a convention of that type
]
CardScope = Literal["this_revision", "this_equipment", "equipment_type"]
DIRECTIVE_OPS = ("set", "add", "default", "carry_from_revision")
KNOWLEDGE_CLASSES = (
    "label_alias",
    "header_alias",
    "value_format",
    "datum_convention",
    "layout_hint",
    "equipment_convention",
)
SCOPES = ("this_revision", "this_equipment", "equipment_type")


class Card(BaseModel):
    kind: CardKind
    # directive: one of DIRECTIVE_OPS; knowledge: one of KNOWLEDGE_CLASSES
    type: str
    key: str  # schema path (`*` allowed in directives) or schedule column
    quote: str  # exact words of the engineer's message this card comes from
    scope: CardScope = "this_equipment"
    value: str = ""  # directive set/add/default: the value (add: the amount) as said
    unit: str = ""
    from_revision: str = ""  # directive carry_from_revision
    triggers: list[str] = Field(default_factory=list)  # knowledge: words as printed
    statement: str = ""  # knowledge: one short general sentence


class Interpretation(BaseModel):
    reply: str
    question: str = ""  # one clarifying question, then no cards
    cards: list[Card] = Field(default_factory=list)


def answer_schema() -> dict:
    """Strict JSON schema the interpreter must answer with (every field present)."""
    card = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "kind": {"type": "string", "enum": ["directive", "knowledge"]},
            "type": {"type": "string", "enum": [*DIRECTIVE_OPS, *KNOWLEDGE_CLASSES]},
            "key": {"type": "string"},
            "quote": {"type": "string"},
            "scope": {"type": "string", "enum": list(SCOPES)},
            "value": {"type": "string"},
            "unit": {"type": "string"},
            "from_revision": {"type": "string"},
            "triggers": {"type": "array", "items": {"type": "string"}},
            "statement": {"type": "string"},
        },
        "required": [
            "kind",
            "type",
            "key",
            "quote",
            "scope",
            "value",
            "unit",
            "from_revision",
            "triggers",
            "statement",
        ],
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "reply": {"type": "string"},
            "question": {"type": "string"},
            "cards": {"type": "array", "items": card},
        },
        "required": ["reply", "question", "cards"],
    }
