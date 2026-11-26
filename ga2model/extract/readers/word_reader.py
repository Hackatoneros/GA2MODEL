"""Model reader over located words: the model answers with word ids, never with values.

Each page goes to the model as text, one line per row of words, every word tagged with its id
and x position. The model says which words hold each field and each nozzle schedule cell. The
value is then parsed from those words by the same parsers the rules use, so the model cannot
invent a number and every reading carries the exact region it came from. Pages without a text
layer are left to the image reader (`local_vlm`).

It reads what depends on wording and layout: design data, weights and the connection of each
nozzle (size, rating, facing). Where a nozzle sits (elevation, orientation, projection) is
geometry with a datum and stays with the rules; the service is free text that only differs in
wording between documents.

Guide and open points: docs/HYBRID_READER.md.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
from concurrent.futures import ThreadPoolExecutor

from ga2model.config import CACHE_DIR, VLM_SEED
from ga2model.extract.candidates import Candidate
from ga2model.extract.layout import parse_field, rows, text_of
from ga2model.extract.readers.local_vlm import (
    FIELD_HINTS,
    HTTP_BAD_REQUEST,
    MAX_NOZZLES,
    SPEC_BY_PATH,
    _answer_text,
    _post,
)
from ga2model.extract.reconcile import _agree
from ga2model.extract.tables import CELL_PARSERS
from ga2model.extract.units import normalize
from ga2model.extract.vocab import marks_of
from ga2model.ingest import Page, Token, union_bbox
from ga2model.memory.wiki import Wiki, WikiEntry, notes_block
from ga2model.schema import Equipment, Source, Value, get_value

PROMPT_VERSION = "words-v2"
# Ids for a full nozzle schedule plus the reasoning some models write before answering.
MAX_ANSWER_TOKENS = 16000
EMPTY_ANSWER: dict = {"fields": [], "nozzles": []}
ID_LIST = {"type": "array", "items": {"type": "integer"}}
NOZZLE_CELLS = ("size", "rating", "facing")
# A bare number in a schedule row is as likely the quantity as the size: the size shows its unit.
SIZE_UNIT = re.compile(r"\"|''|\bDN\b|\bNPS\b|\bIN(?:CH)?\b", re.IGNORECASE)
MAX_REQUESTS = 2  # pages asked at once: the serving endpoint refuses more (429)
NOT_A_READING = ("default", "derived")
INVENTORY_FIELDS = ("state", "kind", "size_dn", "service")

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


def _schema(note_ids: list[str]) -> dict:
    """The answer format. With notes on the page, each reading may cite the ids of the notes it
    relied on (only those shown); without, the schema stays as it was so cached answers hold."""
    cells = {key: ID_LIST for key in ("mark", *NOZZLE_CELLS)}
    field = {"path": {"type": "string", "enum": list(FIELD_HINTS)}, "ids": ID_LIST}
    if note_ids:
        cited = {"type": "array", "items": {"type": "string", "enum": note_ids}}
        field["notes"] = cells["notes"] = cited
    return {
        "type": "object",
        "properties": {
            "fields": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": field,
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


def _plain(page: Page) -> str:
    return " ".join(text_of(row) for row in rows(page.tokens))  # triggers match plain text


def _notes(page: Page) -> list[WikiEntry]:
    return Wiki().notes_for(_plain(page))


def _prompt(page: Page, notes: list[WikiEntry]) -> str:
    """The fixed instructions, plus only the engineer-validated wiki notes whose triggers are
    printed on this page (capped in ga2model/memory/wiki.py), so the prompt does not grow with
    the wiki and a page with no relevant note keeps its cached answer."""
    fields = "\n".join(f"- {path}: {hint}" for path, hint in FIELD_HINTS.items())
    return PROMPT.format(
        fields=fields, cells=", ".join(NOZZLE_CELLS), notes=notes_block(notes), page=page_text(page)
    )


def _answer(payload: dict, prompt: str, schema: dict, model: str) -> dict:
    try:
        return _post(payload)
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
        return _post(plain)


def _ask(page: Page, model: str, notes: list[WikiEntry]) -> dict:
    """One request per page, cached by its exact content: re-runs never call the model again."""
    prompt, schema = _prompt(page, notes), _schema([n.id for n in notes])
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
        choice = _answer(payload, prompt, schema, model)
    except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
        # A page the server would not answer is a page only the rules read: never a failed run.
        print(f"  word reader: no answer for {page.document} p{page.number} ({err})")
        return EMPTY_ANSWER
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


def _source(page: Page, words: list[Token], notes: list[str]) -> Source:
    return Source(
        document=page.document,
        page=page.number,
        bbox=union_bbox([t.bbox for t in words]),
        raw_text=text_of(words),
        method="model",
        notes=notes,
    )


def _cited(item: dict, shown: set[str]) -> list[str]:
    """The notes a reading cites, only those it was shown: an id it made up is dropped."""
    cited = item.get("notes")
    return [n for n in dict.fromkeys(cited) if n in shown] if isinstance(cited, list) else []


def read_answer(page: Page, answer: dict, shown: set[str] = frozenset()) -> list[Candidate]:
    """Candidates from the model's ids. A reading whose words do not parse as its field is
    dropped: the model pointed at the wrong words."""
    tokens = {t.id: t for t in page.tokens}
    found = []
    for item in answer.get("fields", []):
        spec = SPEC_BY_PATH.get(item.get("path", ""))
        words = _words(tokens, item.get("ids"))
        parsed = parse_field(spec, text_of(words)) if spec and words else None
        if parsed:
            source = _source(page, words, _cited(item, shown))
            found.append(Candidate(spec.path, *parsed, source, "model_grounded"))
    for row in answer.get("nozzles", []):
        # One row can name several nozzles (`L1-8`, `N4A/B`): they share the connection.
        marks = marks_of(normalize(text_of(_words(tokens, row.get("mark")))))
        notes = _cited(row, shown)
        for key in NOZZLE_CELLS:
            words = _words(tokens, row.get(key))
            text = text_of(words)
            if not words or (key == "size" and not SIZE_UNIT.search(text)):
                continue
            parser, unit, field = CELL_PARSERS[key]
            value = parser(text)
            if value is None:
                continue
            for mark in marks:
                path = f"nozzles.{mark}.{field}"
                source = _source(page, words, notes)
                found.append(Candidate(path, value, unit, source, "model_grounded"))
    return found


def _read_by_rules(eq: Equipment, path: str) -> Value | None:
    """The value the rules read for `path` from a document, if any (defaults and derived
    values are not readings)."""
    value = get_value(eq, path)
    if value is None or not value.known:
        return None
    return value if any(s.method not in NOT_A_READING for s in value.sources) else None


def _fills_or_confirms(candidate: Candidate, eq: Equipment, marks: set[str]) -> bool:
    """The model fills what the rules left empty and confirms what they read. It never
    overrules them and never changes which nozzles exist: the published value stays the
    deterministic one."""
    if candidate.path.startswith("nozzles.") and candidate.path.split(".")[1] not in marks:
        return False
    read = _read_by_rules(eq, candidate.path)
    return read is None or _agree(read.value, candidate.value)


def read_pages(pages: list[Page], eq: Equipment, model: str) -> list[Candidate]:
    """What the model finds on the pages that have a text layer, kept where it fills or
    confirms the rules' reading `eq`. Pages are independent requests, asked together."""
    readable = [page for page in pages if page.has_text]
    notes = [_notes(page) for page in readable]
    with ThreadPoolExecutor(max_workers=MAX_REQUESTS) as pool:
        answers = list(pool.map(lambda page, shown: _ask(page, model, shown), readable, notes))
    # `reconcile.assemble` takes the nozzles named by these fields as the inventory and drops
    # the rest: a model reading must not be what names a nozzle, or the others would vanish.
    marks = {
        nozzle.mark
        for nozzle in eq.nozzles
        if any(_read_by_rules(eq, f"nozzles.{nozzle.mark}.{f}") for f in INVENTORY_FIELDS)
    }
    found, wiki = [], Wiki()
    for page, shown, answer in zip(readable, notes, answers, strict=True):
        ids = {n.id for n in shown}
        read = [c for c in read_answer(page, answer, ids) if _fills_or_confirms(c, eq, marks)]
        where = {"document": page.document, "page": page.number}
        wiki.record_usage("shown", sorted(ids), **where)
        for candidate in read:
            wiki.record_usage("used", candidate.source.notes, path=candidate.path, **where)
        found += read
    return found
