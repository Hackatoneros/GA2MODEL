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
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from functools import cache

from ga2model.config import (
    CACHE_DIR,
    REVIEW_THRESHOLD,
    VLM_DATABRICKS_PROFILE,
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
from ga2model.extract.units import normalize, numbers, parse_length
from ga2model.extract.vocab import FIELDS, NOZZLE_MARK, clean_mark
from ga2model.ingest import Page, Token, render_png, union_bbox
from ga2model.schema import BBox, Equipment, Source, Value, get_value

PROMPT_VERSION = "v1"
HTTP_BAD_REQUEST = 400
# Event wifi and busy endpoints drop requests: retry those, never a request the server refused.
RETRIES = 4
RETRY_STATUS = {429, 500, 502, 503, 504}
TIMEOUT_S = 900
MAX_ANSWER_TOKENS = 4096  # reasoning models spend part of it before answering
MAX_NOZZLES = 40
MAX_TILE_DPI = 200
EMPTY_ANSWER: dict = {"fields": [], "nozzles": []}
NUMBER_MATCH_TOL = 0.5
# A number on a drawing only means something next to the word that names it. A matching number
# with none of its field's markers around it (or right after an elevation mark) can be any other
# number on the sheet: such readings stay ungrounded and go to review.
CONTEXT_HEIGHTS = 4.0  # markers this many text heights around the value count
ROW_TOL_HEIGHTS = 0.6  # tokens on the same text line (a schedule row) count at any distance
FIELD_MARKERS = {
    "shell.inner_diameter": ("I.D", "ID", "D.I", "DI", "Ø", "DIAM", "INT", "INSIDE", "INTERIOR"),
    "shell.tangent_length": ("T.L", "TL", "T/T", "TANGENT", "T.T.L", "B.T.L"),
    "shell.thickness": ("THK", "THICK", "ESP", "ESPESOR"),
    "support.height": ("SKIRT", "FALDON", "LEG", "LEGS", "PATA", "PATAS", "BASE", "B.L"),
}
ELEVATION_MARKS = ("EL", "ELEV", "COTA", "+")
SPEC_BY_PATH = {spec.path: spec for spec in reversed(FIELDS)}
FIELD_HINTS = {
    "equipment_type": "equipment type: vertical vessel, horizontal vessel, column or tank",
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
# Machine packages (pump or compressor + driver on a baseplate): the layout the template needs.
# Dimensions on these sheets carry no label next to the number, so a number found in the tile
# the model read grounds the reading.
PACKAGE_HINTS = {
    "package.length": "length of the baseplate / base frame along the shaft, in mm",
    "package.width": "width of the baseplate / base frame itself across the shaft (not over "
    "lifting lugs, anchor bolts or the foundation), in mm",
    "package.height": "overall height of the package: from the bottom of the baseplate to its "
    "highest point (a nozzle flange or the top of the motor), in mm",
    "package.base_height": "height of the baseplate / base frame itself, in mm",
    "package.shaft_height": "height of the shaft centreline above the BOTTOM of the baseplate, "
    "as dimensioned on the elevation view, in mm (when the drawing only gives it from the top "
    "of the baseplate, add the baseplate height)",
    "package.driver_end": "where the driver (motor, turbine) stands in the front view: left or "
    "right of the driven machine",
    "package.machine_axis": "distance along the shaft from the FREE end of the baseplate (the "
    "end away from the driver) to the centreline of the pump / compressor casing, the axis its "
    "suction and discharge stand on, in mm (add up the dimension chain when it is split, e.g. "
    "150 + 450)",
    "package.machine_length": "distance from that casing centreline to the shaft end of the "
    "pump / compressor at the coupling, in mm",
    "package.dbse": "distance between shaft ends (DBSE): the coupling spacer between the driven "
    "machine and the driver, in mm",
    "package.driver_length": "length of the driver (motor) along the shaft, in mm",
}
NOZZLE_KEYS = (
    "size", "rating", "facing", "service", "elevation", "orientation", "projection", "radius"
)  # fmt: skip
TO_TANGENT = re.compile(r"(?:TO|FROM|A LA)\s*(?:THE\s*)?T\.?\s?L")
# Where a nozzle stands, as the model is asked to word it (a tank's roof is its top head). Only
# a head is taken, for a nozzle without a written elevation: an elevation places it better.
LOCATIONS = {"shell": None, "top head": "top_head", "bottom head": "bottom_head"}
PLACE_FIELDS = ("location", "elevation", "orientation", "offset")


def _open(request: urllib.request.Request, timeout: float) -> dict:
    """urlopen + JSON with retries (1, 2, 4 s) on dropped connections and busy servers."""
    for attempt in range(RETRIES):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as err:
            if err.code not in RETRY_STATUS or attempt == RETRIES - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == RETRIES - 1:
                raise
        time.sleep(2**attempt)
    raise AssertionError("unreachable")


HTTP_UNAUTHORIZED = (401, 403)
CLI_TIMEOUT_S = 30


def _is_databricks() -> bool:
    return "databricks" in VLM_URL


@cache
def _key() -> str:
    """GA2MODEL_VLM_KEY, else a short-lived Databricks token from the CLI (`databricks auth
    token`), else nothing: then the model is reported unavailable and the rules run alone."""
    if VLM_KEY or not _is_databricks() or not shutil.which("databricks"):
        return VLM_KEY
    try:
        out = subprocess.run(
            ["databricks", "auth", "token", "-p", VLM_DATABRICKS_PROFILE],
            capture_output=True, text=True, timeout=CLI_TIMEOUT_S, check=True,
        )  # fmt: skip
        return json.loads(out.stdout).get("access_token", "")
    except (subprocess.SubprocessError, OSError, ValueError):
        return ""


def _headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if key := _key():
        headers["Authorization"] = f"Bearer {key}"
    return headers


def served_model() -> str | None:
    """The model to call: VLM_MODEL if the server has it, else the one it serves; None if down
    or not authorised. Servers without a model list (Databricks serving endpoints) are taken at
    VLM_MODEL's word once the token is accepted."""
    if _is_databricks() and not _key():
        return None
    request = urllib.request.Request(f"{VLM_URL}/models", headers=_headers())
    try:
        models = [m["id"] for m in _open(request, timeout=10).get("data", [])]
    except urllib.error.HTTPError as err:
        if err.code in HTTP_UNAUTHORIZED:
            return None
        return VLM_MODEL or None
    except (urllib.error.URLError, OSError, ValueError):
        return None
    if VLM_MODEL:
        return VLM_MODEL if VLM_MODEL in models else None
    return models[0] if models else None


# Always asked, even when the rules found them: the model is a second, independent reading of
# what the geometry stands on, so a confident rule mistake shows up as a conflict for review.
KEY_FIELDS = (
    "equipment_type",
    "shell.inner_diameter",
    "shell.tangent_length",
    "shell.thickness",
    "support.kind",
    "support.height",
    "heads.top.kind",
    "heads.bottom.kind",
)


def gaps(eq: Equipment) -> list[str]:
    out = []
    for path in PACKAGE_HINTS if eq.mechanical else FIELD_HINTS:
        value = get_value(eq, path)
        weak = value is None or not value.known or value.confidence < REVIEW_THRESHOLD
        if weak:
            out.append(path)
    return out


def _schema(paths: list[str]) -> dict:
    nozzle_props = {key: {"type": "string"} for key in ("mark", *NOZZLE_KEYS)}
    nozzle_props["location"] = {"type": "string", "enum": list(LOCATIONS)}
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


def _read(value: Value) -> bool:
    return bool(value.sources) and value.sources[0].method != "default"


def open_positions(eq: Equipment) -> dict[str, set[str]]:
    """The nozzles the rules gave no elevation, each with the position fields they left unread:
    the model is asked where the drawing puts them."""
    return {
        n.mark: {f for f in PLACE_FIELDS if not _read(getattr(n, f))}
        for n in eq.nozzles
        if n.state.value != "deleted"
        and n.kind.value != "surface_sensor"
        and not _read(n.elevation)
    }


def _prompt(
    paths: list[str], want_nozzles: bool, mechanical: bool = False, unplaced: tuple[str, ...] = ()
) -> str:
    subject = (
        "machine packages (a pump or compressor with its driver on a baseplate)"
        if mechanical
        else "pressure vessels"
    )
    hints = {**FIELD_HINTS, **PACKAGE_HINTS}
    lines = [
        f"You read General Arrangement drawings of {subject}.",
        "Copy values exactly as printed on the drawing, with their units. Never guess: if a",
        "value is not printed, leave it out.",
    ]
    if paths:
        lines.append("Fields to find (use these ids as `path`):")
        lines += [f"- {p}: {hints[p]}" for p in paths]
    if want_nozzles and mechanical:
        lines.append(
            "List every row of the connection schedule (nozzle / terminal point table): mark "
            "(N1, Ns, Nd, TP900...), size, rating, facing, service, each copied exactly."
        )
    elif want_nozzles:
        lines.append(
            "List every row of the nozzle schedule: mark (N1, N2...), size, rating, facing, "
            "service, elevation, orientation (angle), projection, each copied exactly."
        )
        if unplaced:
            lines.append(
                "Above all find where the drawing places these nozzles: "
                + ", ".join(unplaced)
                + ". For each give: the elevation exactly as written next to its mark or in its "
                "table row (`EL. +1300`, `+8340 TO T.L.`, `Elv.+475`); its orientation angle from "
                "the plan view or the table (`287°`); its location, `shell`, `top head` (a roof "
                "is the top head) or `bottom head`, from the view or table section it is drawn "
                "in (none for a nozzle inside the vessel, on an internal floating roof); and, on "
                "a head or roof, its radius from the vessel axis (`R7550`). Leave out what is "
                "not written."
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
    return _open(request, timeout=TIMEOUT_S)["choices"][0]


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


def tile_image(page: Page, tile: BBox) -> bytes:
    """The PNG the model sees for one tile (also what a fine-tuning dataset must be built from)."""
    longest = max(tile[2] - tile[0], tile[3] - tile[1])
    dpi = int(min(MAX_TILE_DPI, 72 * VLM_MAX_SIDE_PX / longest))
    return render_png(page.path, page.number, clip=tile, dpi=dpi)


def _ask(page: Page, tile: BBox, prompt: str, schema: dict, model: str) -> dict:
    image = tile_image(page, tile)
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


def _markers(path: str) -> tuple[str, ...]:
    """Words that must be near a number read for `path`: the nozzle mark, the field's own
    markers, or its vocabulary labels."""
    if path.startswith("nozzles."):
        return (path.split(".")[1],)
    spec = SPEC_BY_PATH.get(path)
    return FIELD_MARKERS.get(path, ()) + (spec.labels if spec else ())


def _says(text: str, marker: str) -> bool:
    if not marker[0].isalnum():  # a symbol (Ø, +): anywhere
        return marker in text
    return re.search(rf"(?<![A-Z0-9]){re.escape(marker)}(?![A-Z0-9])", text) is not None


def _in(token: Token, box: BBox) -> bool:
    return box[0] <= token.cx <= box[2] and box[1] <= token.cy <= box[3]


def _context_ok(page: Page, span: list[Token], path: str) -> bool:
    """The span has one of its field's markers around it and is not an elevation reading."""
    first, height = span[0], max(t.height for t in span)
    reach = CONTEXT_HEIGHTS * height
    near = [
        t
        for t in page.tokens
        if abs(t.cy - first.cy) < ROW_TOL_HEIGHTS * height
        or (abs(t.cx - first.cx) <= reach and abs(t.cy - first.cy) <= reach)
    ]
    before = [
        t
        for t in near
        if abs(t.cy - first.cy) < ROW_TOL_HEIGHTS * height
        and 0 <= first.bbox[0] - t.bbox[2] < 2 * height
    ]
    own = normalize(text_of(span))
    elevation = any(_says(normalize(t.text), m) for t in [*before, *span] for m in ELEVATION_MARKS)
    if elevation and not path.startswith("nozzles."):  # a nozzle elevation is meant to be one
        return False
    context = " ".join(normalize(t.text) for t in near) + " " + own
    return any(_says(context, normalize(m)) for m in _markers(path))


def _spans(page: Page, text: str, value: float | str) -> list[list[Token]]:
    """Every place the reading could come from: the exact phrase, then tokens with the number."""
    wanted, found = normalize(text), []
    for row in rows(page.tokens):
        for phrase in phrases(row):
            for start in range(len(phrase)):
                for end in range(start + 1, len(phrase) + 1):
                    if normalize(text_of(phrase[start:end])) == wanted:
                        found.append(phrase[start:end])
    if isinstance(value, int | float):
        for token in page.tokens:
            if any(abs(n - value) < NUMBER_MATCH_TOL for n in numbers(normalize(token.text))):
                found.append([token])
    return found


def _ground(
    page: Page, tile: BBox, text: str, value: float | str, path: str
) -> tuple[Source, bool]:
    """Locate the model's reading among the page tokens, inside the tile the model saw. Numbers
    also need their field's marker around them; text values (materials, codes) are specific
    enough on their own. Ungrounded readings keep the tile as a coarse region and a low score."""
    numeric = isinstance(value, int | float)
    for span in _spans(page, text, value):
        labelled = not numeric or path in PACKAGE_HINTS or _context_ok(page, span, path)
        if all(_in(t, tile) for t in span) and labelled:
            return _located(page, span), True
    source = Source(
        document=page.document, page=page.number, bbox=tile, raw_text=text, method="model"
    )
    return source, False


def _candidate(path: str, value, unit, page: Page, tile: BBox, text: str) -> Candidate:
    source, grounded = _ground(page, tile, text, value, path)
    origin = "model_grounded" if grounded else "model_ungrounded"
    return Candidate(path, value, unit, source, origin)


def _read_answer(page: Page, tile: BBox, answer: dict) -> list[Candidate]:
    found = []
    for item in answer.get("fields", []):
        path = item.get("path", "")
        spec = SPEC_BY_PATH.get(path)
        if path in PACKAGE_HINTS:
            parsed = _package_field(path, item["text"])
        else:
            parsed = parse_field(spec, item["text"]) if spec else None
        if parsed:
            found.append(_candidate(path, *parsed, page, tile, item["text"]))
    for row in answer.get("nozzles", []):
        mark = clean_mark(normalize(row.get("mark", "")))
        if not NOZZLE_MARK.match(mark):
            continue
        where = LOCATIONS.get(str(row.get("location", "")).strip().lower())
        if where and CELL_PARSERS["elevation"][0](row.get("elevation") or "") is None:
            path = f"nozzles.{mark}.location"
            found.append(_candidate(path, where, None, page, tile, row["location"]))
        for key in NOZZLE_KEYS:
            text = row.get(key) or ""
            parser, unit, field = CELL_PARSERS[key]
            value = parser(text) if text else None
            if value is None:
                continue
            cand = _candidate(f"nozzles.{mark}.{field}", value, unit, page, tile, text)
            if key == "elevation" and TO_TANGENT.search(normalize(text)):
                # `+8340 TO T.L.`: measured from the bottom tangent line, not the base
                cand.source.reference, cand.source.datum = "tangent", "bottom_tl"
            found.append(cand)
    return found


def _package_field(path: str, text: str) -> tuple[float | str, str | None] | None:
    if path == "package.driver_end":
        side = normalize(text)
        end = "start" if "LEFT" in side else "end" if "RIGHT" in side else None
        return None if end is None else (end, None)
    value = parse_length(text)
    return None if value is None else (value, "mm")


def read_gaps(pages: list[Page], eq: Equipment, model: str) -> list[Candidate]:
    """The model reads the key fields plus whatever the rules left missing or weak. A machine
    package's layout is always asked: its dimensions carry no labels the rules can trust."""
    if eq.mechanical:
        paths = list(PACKAGE_HINTS)
    else:
        paths = [*KEY_FIELDS, *(p for p in gaps(eq) if p not in KEY_FIELDS)]
    unplaced = {} if eq.mechanical else open_positions(eq)
    want_nozzles = not eq.nozzles or bool(unplaced)
    if not paths and not want_nozzles:
        return []
    prompt = _prompt(paths, want_nozzles, eq.mechanical, tuple(unplaced))
    schema = _schema(paths)
    found: list[Candidate] = []
    for page in pages:
        for tile in tiles(page):
            found += _read_answer(page, tile, _ask(page, tile, prompt, schema, model))
    if eq.mechanical:
        return _package_majority(found)
    if eq.nozzles:  # the schedule was read: only where the unplaced nozzles stand is wanted
        found = [c for c in found if _wanted(c.path, unplaced)]
    frames = _elevation_frames(eq)
    for cand in found:
        frame = frames.get((cand.source.document, cand.source.page))
        if cand.path.endswith(".elevation") and cand.source.datum is None and frame:
            cand.source.reference, cand.source.datum = frame
    return found


def _elevation_frames(eq: Equipment) -> dict[tuple[str, int | None], tuple[str, str]]:
    """Per page, where the rules found its elevations measured from, when not the base: the
    model copies a callout (`EL. 29200`) as written, in the same frame as its neighbours."""
    seen: dict[tuple[str, int | None], Counter] = defaultdict(Counter)
    for nozzle in eq.nozzles:
        source = nozzle.elevation.sources[0] if nozzle.elevation.sources else None
        if source is None or source.method in {"default", "derived", "model"}:
            continue
        seen[(source.document, source.page)][(source.reference, source.datum)] += 1
    frames = {}
    for page, counts in seen.items():
        (reference, datum), _ = counts.most_common(1)[0]
        if datum is not None:
            frames[page] = (reference, datum)
    return frames


def _wanted(path: str, unplaced: dict[str, set[str]]) -> bool:
    if not path.startswith("nozzles."):
        return True
    _, mark, field = path.split(".", 2)
    return field in unplaced.get(mark, ())


def _answer_key(value: float | str) -> float | str:
    return round(value) if isinstance(value, int | float) else normalize(value)


def _package_majority(found: list[Candidate]) -> list[Candidate]:
    """A package field keeps the answer most tiles give: the tile that only sees a side view
    or a detail is outvoted (one document counts once in reconcile, so a vote has to happen
    here). On a tie the overall height keeps the highest answer, the package's top."""
    by_path: dict[str, list[Candidate]] = defaultdict(list)
    out = []
    for cand in found:
        if cand.path in PACKAGE_HINTS:
            by_path[cand.path].append(cand)
        else:
            out.append(cand)
    for path, cands in by_path.items():
        votes = Counter(_answer_key(c.value) for c in cands)
        most = max(votes.values())
        winners = {key for key, count in votes.items() if count == most}
        if path == "package.height" and len(winners) > 1:
            winners = {max(winners)}
        out += [c for c in cands if _answer_key(c.value) in winners]
    return out
