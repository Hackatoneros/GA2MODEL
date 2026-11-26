"""Parse the flange columns of a nozzle schedule: type, schedule or wall, standard, cover.

`8" WN RF #300 Sch 80` or `2" LWNRF B16.5 #300 16,76` describe a nozzle completely once these
columns are read; the dimensions then come from the standards (`geometry/standards.py`).
Every parser returns None when the text is not a value of its kind, so the table reader can try
the column's next interpretation (a `TYPE` cell holding `RF` is a facing).
"""

from __future__ import annotations

import re

from ga2model.extract.units import normalize, parse_length

# Flange / connection type codes, matched on the text without dots and spaces (`W.N.R.F.`).
FLANGE_TYPES: tuple[tuple[str, str], ...] = (
    ("LWN", r"LWN|LONGWELD(?:ING)?NECK"),
    ("IRN", r"IRN|INTEGRAL(?:LY)?REINFORCED"),  # forged nozzle: a heavy neck, like a long weld neck
    ("WN", r"WN|WELD(?:ING)?NECK"),
    ("SO", r"SO|SLIPON"),
    ("SW", r"SW|SOCKETWELD"),
    ("LJ", r"LJ|LAPJOINT"),
    ("BL", r"BL|BLIND"),
    ("THREADED", r"THREADED|THD|NPT|SCREWED|ROSCAD[OA]"),
    ("FLANGED", r"FLANGED|BRIDAD[OA]"),
)
FACINGS = r"(?:RF|FF|RTJ)?"
SCHEDULE_NUMBERS = {5, 10, 20, 30, 40, 60, 80, 100, 120, 140, 160}
MIN_WALL_MM, MAX_WALL_MM = 1.0, 150.0
# `Thk. 26` / `Esp. 26` under a `SCH. / THK.` header: a wall thickness without decimals or unit.
WALL_WORD = re.compile(r"\b(?:THK|THICK(?:NESS)?|ESP(?:ESOR)?|WALL)\b")
# `Serie B` is how Spanish schedules write B16.47 Series B.
STANDARDS: tuple[tuple[str, str], ...] = (
    ("ASME B16.47B", r"B16\.?47.*\bB\b|SERIES?\s*B\b|API\s*605"),
    ("ASME B16.47A", r"B16\.?47|SERIES?\s*A\b|MSS\s*SP-?44"),
    ("ASME B16.5", r"B16\.?5\b"),
    ("EN 1092-1", r"EN\s*-?\s*1092"),
    ("DIN", r"\bDIN\b"),
)
# A standard written inside a type cell (`WN RF Serie B`, `WNRF B16.5`) qualifies the type.
STANDARD_WORDS = re.compile(
    r"\b(?:ASME|ANSI)\b|B16\.?\d+[AB]?|SERIES?\s*[AB]\b|API\s*605|MSS\s*SP-?44|EN\s*-?\s*1092(?:-1)?"
)
COVERS = r"BLIND|CIEGA|CIEGO"


def _compact(text: str) -> str:
    return re.sub(r"[\s.]", "", STANDARD_WORDS.sub(" ", normalize(text)))


def parse_flange_type(text: str) -> str | None:
    compact = _compact(text)
    for code, pattern in FLANGE_TYPES:
        if re.fullmatch(rf"(?:{pattern}){FACINGS}", compact):
            return code
    return None


def facing_in_type(text: str) -> str | None:
    """The facing of a combined type cell: `WN RF`, `WNRF`, `L.W.N.R.F.`, `WN RF Serie B` -> RF."""
    compact = _compact(text)
    for _code, pattern in FLANGE_TYPES:
        if match := re.fullmatch(rf"(?:{pattern})(RF|FF|RTJ)", compact):
            return match.group(1)
    return None


def parse_schedule(text: str) -> str | None:
    """`Sch 80` -> SCH80, `STD` / `XS` / `XXS`; `40S` (stainless) -> SCH40. A plain integer that is
    a schedule number reads as one; a decimal is a wall thickness, not a schedule."""
    compact = _compact(text)
    if weight := re.fullmatch(r"(?:SCH(?:ED(?:ULE)?)?)?(STD|XS|XXS)", compact):
        return weight.group(1)
    match = re.fullmatch(r"(?:SCH(?:ED(?:ULE)?)?)?(\d{1,3})S?", compact)
    if match and int(match.group(1)) in SCHEDULE_NUMBERS:
        return f"SCH{int(match.group(1))}"
    return None


def parse_wall(text: str) -> float | None:
    """A wall thickness written as a number (`16,6`, `15.9 mm`, `Thk. 26`)."""
    norm = normalize(text)
    if not (re.search(r"\d[.,]\d|MM", norm) or WALL_WORD.search(norm)):
        return None
    value = parse_length(text)
    return value if value is not None and MIN_WALL_MM <= value <= MAX_WALL_MM else None


def parse_flange_standard(text: str) -> str | None:
    norm = normalize(text)
    return next((name for name, pattern in STANDARDS if re.search(pattern, norm)), None)


def parse_cover(text: str) -> str | None:
    """A remark that the nozzle is closed by a blind flange (`W/ Blind Flange & Davit`)."""
    return "blind_flange" if re.search(COVERS, normalize(text)) else None
