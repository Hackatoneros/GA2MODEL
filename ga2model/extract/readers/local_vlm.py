"""Optional reader: a local vision-language model fills what the rules missed.

Talks the OpenAI-compatible chat API that local runtimes serve (llama.cpp `llama-server`,
Ollama, LM Studio) and Databricks model serving does, so the runtime can be swapped without code
changes. Servers that reject temperature, seed or JSON-schema output (newer Claude models) get the
schema in the prompt instead: then the disk cache alone keeps re-runs identical. Only asked for gaps
(missing or low-confidence fields, or an empty nozzle schedule). Every value it returns is
grounded back to a located token; ungrounded values keep a low score and go to human review.
Temperature 0 + fixed seed + a disk cache keep runs repeatable.
"""

from __future__ import annotations

import base64
import hashlib
import json
import urllib.error
import urllib.request

from ga2model.config import (
    CACHE_DIR,
    REVIEW_THRESHOLD,
    VLM_KEY,
    VLM_MAX_SIDE_PX,
    VLM_MODEL,
    VLM_SEED,
    VLM_TILE_OVERLAP,
    VLM_TILES,
    VLM_URL,
)
from ga2model.extract.candidates import Candidate
from ga2model.extract.layout import parse_field, phrases, rows, text_of
from ga2model.extract.tables import CELL_PARSERS
from ga2model.extract.units import normalize, numbers
from ga2model.extract.vocab import FIELDS, NOZZLE_MARK, clean_mark
from ga2model.ingest import Page, Token, render_png, union_bbox
from ga2model.schema import BBox, Equipment, Source, get_value

PROMPT_VERSION = "v1"
HTTP_BAD_REQUEST = 400
TIMEOUT_S = 900
MAX_ANSWER_TOKENS = 4096  # reasoning models spend part of it before answering
MAX_NOZZLES = 40
MAX_TILE_DPI = 200
EMPTY_ANSWER: dict = {"fields": [], "nozzles": []}
NUMBER_MATCH_TOL = 0.5
SPEC_BY_PATH = {spec.path: spec for spec in reversed(FIELDS)}
FIELD_HINTS = {
    "shell.inner_diameter": "inside diameter of the shell (ID, Ø)",
    "shell.tangent_length": "length between tangent lines (TL-TL, T/T)",
    "shell.thickness": "shell plate thickness",
    "support.height": "skirt or leg height, from the base to the bottom tangent line",
    "support.kind": "support type: skirt, legs, saddles or lugs",
    "heads.top.kind": "head type (e.g. elliptical 2:1, hemispherical, torispherical)",
    "heads.bottom.kind": "head type (e.g. elliptical 2:1, hemispherical, torispherical)",
    "design.pressure": "design pressure with its unit",
    "design.temperature": "design temperature with its unit",
    "design.material": "shell material",
    "design.code": "design code",
    "design.corrosion_allowance": "corrosion allowance",
    "weights.empty": "empty / erection weight with unit",
    "weights.operating": "operating weight with unit",
    "weights.test": "hydrotest weight with unit",
}
NOZZLE_KEYS = ("size", "rating", "facing", "service", "elevation", "orientation", "projection")


def _headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if VLM_KEY:
        headers["Authorization"] = f"Bearer {VLM_KEY}"
    return headers


def served_model() -> str | None:
    """The model to call: VLM_MODEL if the server has it, else the one it serves; None if down.
    Servers without a model list (Databricks serving endpoints) are taken at VLM_MODEL's word."""
    request = urllib.request.Request(f"{VLM_URL}/models", headers=_headers())
    try:
        with urllib.request.urlopen(request, timeout=10) as resp:
            models = [m["id"] for m in json.load(resp).get("data", [])]
    except urllib.error.HTTPError:
        return VLM_MODEL or None
    except (urllib.error.URLError, OSError, ValueError):
        return None
    if VLM_MODEL:
        return VLM_MODEL if VLM_MODEL in models else None
    return models[0] if models else None


def gaps(eq: Equipment) -> list[str]:
    out = []
    for path in FIELD_HINTS:
        value = get_value(eq, path)
        weak = value is None or not value.known or value.confidence < REVIEW_THRESHOLD
        if weak:
            out.append(path)
    return out


def _schema(paths: list[str]) -> dict:
    nozzle_props = {key: {"type": "string"} for key in ("mark", *NOZZLE_KEYS)}
    return {
        "type": "object",
        "properties": {
            "fields": {
                "type": "array",
                "maxItems": max(1, len(paths)),
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "enum": paths or ["none"]},
                        "text": {"type": "string"},
                    },
                    "required": ["path", "text"],
                },
            },
            "nozzles": {
                "type": "array",
                "maxItems": MAX_NOZZLES,
                "items": {"type": "object", "properties": nozzle_props, "required": ["mark"]},
            },
        },
        "required": ["fields", "nozzles"],
    }


def _prompt(paths: list[str], want_nozzles: bool) -> str:
    lines = [
        "You read General Arrangement drawings of pressure vessels.",
        "Copy values exactly as printed on the drawing, with their units. Never guess: if a",
        "value is not printed, leave it out.",
    ]
    if paths:
        lines.append("Fields to find (use these ids as `path`):")
        lines += [f"- {p}: {FIELD_HINTS[p]}" for p in paths]
    if want_nozzles:
        lines.append(
            "List every row of the nozzle schedule: mark (N1, N2...), size, rating, facing, "
            "service, elevation, orientation (angle), projection, each copied exactly."
        )
    else:
        lines.append("Return an empty `nozzles` list.")
    return "\n".join(lines)


def tiles(page: Page) -> list[BBox]:
    """Overlapping grid over the page: drawing text is too small to read on one whole-page image."""
    step_x, step_y = page.width / VLM_TILES, page.height / VLM_TILES
    pad_x, pad_y = step_x * VLM_TILE_OVERLAP, step_y * VLM_TILE_OVERLAP
    return [
        (
            max(0.0, col * step_x - pad_x),
            max(0.0, row * step_y - pad_y),
            min(page.width, (col + 1) * step_x + pad_x),
            min(page.height, (row + 1) * step_y + pad_y),
        )
        for row in range(VLM_TILES)
        for col in range(VLM_TILES)
    ]


def _post(payload: dict) -> dict:
    request = urllib.request.Request(
        f"{VLM_URL}/chat/completions", data=json.dumps(payload).encode(), headers=_headers()
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as resp:
        return json.load(resp)["choices"][0]


def _plain(payload: dict, schema: dict) -> dict:
    """The same request without the options some servers reject, the schema moved to the text."""
    plain = {
        k: v for k, v in payload.items() if k not in ("temperature", "seed", "response_format")
    }
    content = payload["messages"][0]["content"]
    instruction = "Reply with only a JSON object matching this JSON schema:\n" + json.dumps(schema)
    text = {"type": "text", "text": content[1]["text"] + "\n" + instruction}
    plain["messages"] = [{"role": "user", "content": [content[0], text]}]
    return plain


def _answer_text(choice: dict) -> str:
    """The JSON the model wrote: content may be a list of parts (reasoning + text) or fenced."""
    content = choice["message"]["content"]
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if part.get("type") == "text")
    start, end = content.find("{"), content.rfind("}")
    return content[start : end + 1] if start >= 0 else content


def _ask(page: Page, tile: BBox, prompt: str, schema: dict, model: str) -> dict:
    longest = max(tile[2] - tile[0], tile[3] - tile[1])
    dpi = int(min(MAX_TILE_DPI, 72 * VLM_MAX_SIDE_PX / longest))
    image = render_png(page.path, page.number, clip=tile, dpi=dpi)
    request_id = PROMPT_VERSION + model + prompt + json.dumps(schema)
    key = hashlib.sha256(image + request_id.encode()).hexdigest()
    cache = CACHE_DIR / "vlm" / f"{key}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    image_url = "data:image/png;base64," + base64.b64encode(image).decode()
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": image_url}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
        "temperature": 0,
        "seed": VLM_SEED,
        "max_tokens": MAX_ANSWER_TOKENS,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "ga_reading", "schema": schema},
        },
    }
    try:
        choice = _post(payload)
    except urllib.error.HTTPError as err:
        if err.code != HTTP_BAD_REQUEST:
            raise
        choice = _post(_plain(payload, schema))
    try:
        answer = json.loads(_answer_text(choice))
    except json.JSONDecodeError:
        # Small models sometimes run past the token limit mid-JSON: no reading for this tile,
        # the rules' values stand, and nothing is cached so a better model can retry.
        reason = choice.get("finish_reason")
        print(f"  local model: unusable answer for {page.document} p{page.number} ({reason})")
        return EMPTY_ANSWER
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(answer, indent=2), encoding="utf-8")
    return answer


def _located(page: Page, chunk: list[Token]) -> Source:
    return Source(
        document=page.document,
        page=page.number,
        bbox=union_bbox([t.bbox for t in chunk]),
        raw_text=text_of(chunk),
        method="model",
    )


def _ground(page: Page, tile: BBox, text: str, value: float | str) -> tuple[Source, bool]:
    """Locate the model's text among the page tokens: exact phrase first, then a token holding
    the same number. Ungrounded readings keep the tile as a coarse region and a low score."""
    wanted = normalize(text)
    for row in rows(page.tokens):
        for phrase in phrases(row):
            for start in range(len(phrase)):
                for end in range(start + 1, len(phrase) + 1):
                    if normalize(text_of(phrase[start:end])) == wanted:
                        return _located(page, phrase[start:end]), True
    if isinstance(value, int | float):
        for token in page.tokens:
            if any(abs(n - value) < NUMBER_MATCH_TOL for n in numbers(normalize(token.text))):
                return _located(page, [token]), True
    source = Source(
        document=page.document, page=page.number, bbox=tile, raw_text=text, method="model"
    )
    return source, False


def _candidate(path: str, value, unit, page: Page, tile: BBox, text: str) -> Candidate:
    source, grounded = _ground(page, tile, text, value)
    origin = "model_grounded" if grounded else "model_ungrounded"
    return Candidate(path, value, unit, source, origin)


def _read_answer(page: Page, tile: BBox, answer: dict) -> list[Candidate]:
    found = []
    for item in answer.get("fields", []):
        spec = SPEC_BY_PATH.get(item.get("path", ""))
        parsed = parse_field(spec, item["text"]) if spec else None
        if parsed:
            found.append(_candidate(spec.path, *parsed, page, tile, item["text"]))
    for row in answer.get("nozzles", []):
        mark = clean_mark(normalize(row.get("mark", "")))
        if not NOZZLE_MARK.match(mark):
            continue
        for key in NOZZLE_KEYS:
            text = row.get(key) or ""
            parser, unit, field = CELL_PARSERS[key]
            value = parser(text) if text else None
            if value is not None:
                found.append(_candidate(f"nozzles.{mark}.{field}", value, unit, page, tile, text))
    return found


def read_gaps(pages: list[Page], eq: Equipment, model: str) -> list[Candidate]:
    paths = gaps(eq)
    want_nozzles = not eq.nozzles
    if not paths and not want_nozzles:
        return []
    prompt, schema = _prompt(paths, want_nozzles), _schema(paths)
    found: list[Candidate] = []
    for page in pages:
        for tile in tiles(page):
            found += _read_answer(page, tile, _ask(page, tile, prompt, schema, model))
    return found
