"""Model reader over located words: the model answers with word ids, never with values.

Each page goes to the model as text, one line per row of words, every word tagged with its id
and x position. The model says which words hold each field and each nozzle schedule cell. The
value is then parsed from those words by the same parsers the rules use, so the model cannot
invent a number and every reading carries the exact region it came from. Pages without a text
layer are left to the image reader (`local_vlm`).

Guide and open points: docs/HYBRID_READER.md.
"""

from __future__ import annotations

import hashlib
import json
import urllib.error

from ga2model.config import CACHE_DIR, VLM_SEED
from ga2model.extract.candidates import Candidate
from ga2model.extract.layout import parse_field, rows, text_of
from ga2model.extract.readers.local_vlm import (
    FIELD_HINTS,
    HTTP_BAD_REQUEST,
    MAX_NOZZLES,
    NOZZLE_KEYS,
    SPEC_BY_PATH,
    _answer_text,
    _post,
)
from ga2model.extract.tables import CELL_PARSERS
from ga2model.extract.units import normalize
from ga2model.extract.vocab import marks_of
from ga2model.ingest import Page, Token, union_bbox
from ga2model.memory.wiki import Wiki, notes_block
from ga2model.schema import Source

PROMPT_VERSION = "words-v1"
# Ids for a full nozzle schedule plus the reasoning some models write before answering.
MAX_ANSWER_TOKENS = 16000
EMPTY_ANSWER: dict = {"fields": [], "nozzles": []}
ID_LIST = {"type": "array", "items": {"type": "integer"}}
SHARED_CELLS = ("size", "rating", "facing", "service")

PROMPT = """You read one page of a pressure vessel document: a General Arrangement drawing or
a mechanical data sheet. The page is given as located words, one line per row of text:

    y=<row position> | <id>@<x position>:<word> <id>@<x position>:<word> ...

Words with the same x position on different rows are in the same column. A last block lists
the words drawn vertically.

Answer with word ids only, never with text or numbers of your own.
- For each field below that is printed on this page, give the ids of the words that hold its
  value and its unit, in reading order. Do not include the label words.
- For each row of the nozzle schedule, give the ids of the words in each cell.
- Leave out any field or cell that is not printed on this page. Never guess.

Fields (use these ids as `path`):
{fields}

Nozzle schedule cells: mark (N1, N2, M1...), {cells}.
{notes}
Page:
{page}"""


def page_text(page: Page) -> str:
    """The page as the model sees it: rows of `id@x:word`, then the vertical words."""
    lines = [
        f"y={round(row[0].cy)} | " + " ".join(f"{t.id}@{round(t.bbox[0])}:{t.text}" for t in row)
        for row in rows(page.tokens)
    ]
    vertical = [t for t in page.tokens if t.vertical]
    if vertical:
        lines.append("vertical words (id@x,y:word):")
        lines += [f"{t.id}@{round(t.cx)},{round(t.cy)}:{t.text}" for t in vertical]
    return "\n".join(lines)


def _schema() -> dict:
    cells = {key: ID_LIST for key in ("mark", *NOZZLE_KEYS)}
    return {
        "type": "object",
        "properties": {
            "fields": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "enum": list(FIELD_HINTS)},
                        "ids": ID_LIST,
                    },
                    "required": ["path", "ids"],
                },
            },
            "nozzles": {
                "type": "array",
                "maxItems": MAX_NOZZLES,
                "items": {"type": "object", "properties": cells, "required": ["mark"]},
            },
        },
        "required": ["fields", "nozzles"],
    }


def _prompt(page: Page) -> str:
    """The fixed instructions, plus only the engineer-validated wiki notes whose triggers are
    printed on this page (capped in ga2model/memory/wiki.py), so the prompt does not grow with
    the wiki and a page with no relevant note keeps its cached answer."""
    fields = "\n".join(f"- {path}: {hint}" for path, hint in FIELD_HINTS.items())
    plain = " ".join(text_of(row) for row in rows(page.tokens))  # triggers match plain text
    notes = notes_block(Wiki().notes_for(plain))
    return PROMPT.format(
        fields=fields, cells=", ".join(NOZZLE_KEYS), notes=notes, page=page_text(page)
    )


def _ask(page: Page, model: str) -> dict:
    """One request per page, cached by its exact content: re-runs never call the model again."""
    prompt, schema = _prompt(page), _schema()
    request_id = PROMPT_VERSION + model + prompt + json.dumps(schema)
    cache = CACHE_DIR / "words" / f"{hashlib.sha256(request_id.encode()).hexdigest()}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "seed": VLM_SEED,
        "max_tokens": MAX_ANSWER_TOKENS,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "word_reading", "schema": schema},
        },
    }
    try:
        choice = _post(payload)
    except urllib.error.HTTPError as err:
        if err.code != HTTP_BAD_REQUEST:
            raise
        # Servers that reject temperature, seed or schema output get the schema in the text.
        instruction = "\n\nReply with only a JSON object matching this JSON schema:\n"
        plain = {
            "model": model,
            "messages": [{"role": "user", "content": prompt + instruction + json.dumps(schema)}],
            "max_tokens": MAX_ANSWER_TOKENS,
        }
        choice = _post(plain)
    try:
        answer = json.loads(_answer_text(choice))
    except json.JSONDecodeError:
        # Nothing is cached, so the next run asks again.
        reason = choice.get("finish_reason")
        print(f"  word reader: unusable answer for {page.document} p{page.number} ({reason})")
        return EMPTY_ANSWER
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(answer, indent=2), encoding="utf-8")
    return answer


def _words(tokens: dict[int, Token], ids: object) -> list[Token]:
    """The page words behind the ids, in reading order; ids the page does not have are dropped."""
    if not isinstance(ids, list):
        return []
    found = [tokens[i] for i in dict.fromkeys(ids) if isinstance(i, int) and i in tokens]
    return sorted(found, key=lambda t: (round(t.cy), t.bbox[0]))


def _source(page: Page, words: list[Token]) -> Source:
    return Source(
        document=page.document,
        page=page.number,
        bbox=union_bbox([t.bbox for t in words]),
        raw_text=text_of(words),
        method="model",
    )


def read_answer(page: Page, answer: dict) -> list[Candidate]:
    """Candidates from the model's ids. A reading whose words do not parse as its field is
    dropped: the model pointed at the wrong words."""
    tokens = {t.id: t for t in page.tokens}
    found = []
    for item in answer.get("fields", []):
        spec = SPEC_BY_PATH.get(item.get("path", ""))
        words = _words(tokens, item.get("ids"))
        parsed = parse_field(spec, text_of(words)) if spec and words else None
        if parsed:
            found.append(Candidate(spec.path, *parsed, _source(page, words), "model_grounded"))
    for row in answer.get("nozzles", []):
        # One row can name several nozzles (`L1-8`, `N4A/B`): what it says of all of them is
        # the connection, never where each one sits.
        marks = marks_of(normalize(text_of(_words(tokens, row.get("mark")))))
        for key in NOZZLE_KEYS if len(marks) == 1 else SHARED_CELLS:
            words = _words(tokens, row.get(key))
            parser, unit, field = CELL_PARSERS[key]
            value = parser(text_of(words)) if words else None
            if value is None:
                continue
            for mark in marks:
                path = f"nozzles.{mark}.{field}"
                found.append(Candidate(path, value, unit, _source(page, words), "model_grounded"))
    return found


def read_pages(pages: list[Page], model: str) -> list[Candidate]:
    """Every field and nozzle cell the model finds on the pages that have a text layer."""
    found: list[Candidate] = []
    for page in pages:
        if page.has_text:
            found += read_answer(page, _ask(page, model))
    return found
