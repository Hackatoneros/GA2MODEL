"""Parse quantities as written on drawings and data sheets into canonical units.

Canonical units: mm, kg, barg, degC, deg, DN. Every parser returns None when the text does not
hold a value of that kind, so callers can try the next candidate instead of guessing.
"""

from __future__ import annotations

import re
import unicodedata
from fractions import Fraction

NUMBER = r"[-+]?\d+(?:[.,]\d+)*"
_THOUSANDS = re.compile(r"^[-+]?\d{1,3}(?:[.,]\d{3})+$")
_FT_IN = re.compile(r"(\d+)\s*'\s*-?\s*(\d+)?(?:\s+(\d+/\d+))?\s*(?:\"|'')?")
_INCH_FRACTION = re.compile(r"^(\d+)?(?:\s*-?\s*(\d+/\d+))?\s*(?:\"|''|IN\b|INCH)")

NPS_TO_DN = {
    0.125: 6, 0.25: 8, 0.375: 10, 0.5: 15, 0.75: 20, 1: 25, 1.25: 32, 1.5: 40, 2: 50,
    2.5: 65, 3: 80, 3.5: 90, 4: 100,
    5: 125, 6: 150, 8: 200, 10: 250, 12: 300, 14: 350, 16: 400, 18: 450, 20: 500, 22: 550,
    24: 600, 26: 650, 28: 700, 30: 750, 32: 800, 34: 850, 36: 900, 40: 1000, 42: 1050,
    48: 1200, 56: 1400, 60: 1500,
}  # fmt: skip
STANDARD_DN = set(NPS_TO_DN.values())
MAX_NPS = 60


def normalize(text: str) -> str:
    """Upper case, no accents, single spaces: the form all keyword matching uses."""
    # Before NFKD, which would turn the ordinal sign of `90º` / `Nº` into a letter O.
    text = text.replace("º", "°").replace("’", "'").replace("”", '"').replace("″", '"')
    text = text.replace("''", '"')  # two apostrophes are an inch mark, not feet
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    # A fraction broken over two words or lines (`1-1/ 2"`) is one size.
    text = re.sub(r"(?<=\d/)\s+(?=\d)", "", text)
    return " ".join(text.upper().split())


def to_float(token: str) -> float | None:
    """Read one number, accepting `12.500`/`12,500` thousands groups and `2,5` decimal commas."""
    token = token.strip()
    if not re.fullmatch(NUMBER, token):
        return None
    if _THOUSANDS.match(token):
        return float(re.sub(r"[.,]", "", token))
    try:
        return float(token.replace(",", "."))
    except ValueError:  # `3.10.2` style clause numbers are not quantities
        return None


def first_number(text: str) -> tuple[float, str] | None:
    for match in _number_tokens(text):
        value = to_float(match.group(0))
        if value is not None:
            return value, match.group(0)
    return None


def _number_tokens(text: str):
    for match in re.finditer(NUMBER, text):
        # Exponents in cm2 and digits in identifiers are not measurements.
        before = text[match.start() - 1] if match.start() else ""
        if before and (before.isalpha() or before == "_") and before not in "Øø":
            continue
        yield match


def numbers(text: str) -> list[float]:
    return [v for m in _number_tokens(text) if (v := to_float(m.group(0))) is not None]


def _inches(text: str) -> float | None:
    ft_in = _FT_IN.search(text)
    if ft_in:
        feet = int(ft_in.group(1))
        inches = int(ft_in.group(2) or 0)
        frac = float(Fraction(ft_in.group(3))) if ft_in.group(3) else 0.0
        return feet * 12 + inches + frac
    digit = re.search(r"\d", text)
    frac_in = _INCH_FRACTION.search(text[digit.start() :]) if digit else None
    if frac_in and (frac_in.group(1) or frac_in.group(2)):
        whole = int(frac_in.group(1) or 0)
        frac = float(Fraction(frac_in.group(2))) if frac_in.group(2) else 0.0
        return whole + frac
    return None


def parse_length(text: str, *, elevation: bool = False) -> float | None:
    """Length in mm. `elevation=True` reads `EL +12.500` style values as metres."""
    norm = normalize(text)
    if "'" in norm or '"' in norm or re.search(r"\bIN(CH)?\b", norm):
        inches = _inches(norm)
        return None if inches is None else round(inches * 25.4, 1)
    found = first_number(norm)
    if found is None:
        return None
    value, raw = found
    if re.search(rf"{re.escape(raw)}\s*MM\b", norm):
        return value
    if re.search(rf"{re.escape(raw)}\s*M\b", norm):
        return value * 1000
    if elevation and re.fullmatch(r"\d{1,3}[.,]\d{1,3}", raw.lstrip("+-")):
        # `EL. +12.500` / `EL 3.5` are metres on elevation callouts.
        return round(float(raw.replace(",", ".")) * 1000, 1)
    return value


def parse_mass(text: str) -> float | None:
    norm = normalize(text)
    found = first_number(norm)
    if found is None:
        return None
    value, raw = found
    tail = norm[norm.find(raw) + len(raw) :].strip()
    if re.match(r"(T|TM|TON|TONNES?)\b", tail):
        return value * 1000
    if re.match(r"(LB|LBS)\b", tail):
        return round(value * 0.45359237, 1)
    return value


# `5 kg/cm2 @150°`: the number after the @ is the temperature the pressure applies at.
_AT_TEMPERATURE = re.compile(r"@\s*[-+]?\d[\d.,]*")
# `4.- EXCEPT OTHERWISE...`: the number of a general note caught beside a label, not a value.
_NOTE_NUMBER = re.compile(r"(?<![\d.,])\d{1,2}\.-")
# No pressure vessel is designed outside this range: a number beyond it is not a temperature
# (a drawing number or a code read beside the label).
DESIGN_TEMPERATURE_RANGE_C = (-273.0, 1000.0)
# Nor above this pressure: beyond it the number is a load, a weight or a drawing number.
MAX_DESIGN_PRESSURE_BARG = 700.0


def parse_pressure(text: str) -> float | None:
    """Design pressure in barg; for `3.5 / FV` style values the positive pressure is kept."""
    value = _pressure(text)
    return value if value is None or value <= MAX_DESIGN_PRESSURE_BARG else None


def _pressure(text: str) -> float | None:
    norm = _AT_TEMPERATURE.sub(" ", normalize(text))
    values = [v for v in numbers(norm) if v >= 0]
    if not values:
        return None
    value = max(values)
    if re.search(r"KG\s*/\s*CM\s*[2?]|KGF", norm):  # OCR reads the small 2 as `?`
        return round(value * 0.980665, 3)
    if re.search(r"\bPSI", norm):
        return round(value * 0.0689476, 3)
    if re.search(r"\bMPA\b", norm):
        return value * 10
    if re.search(r"\bKPA\b", norm):
        # Tank pressures are a few kPa: `1.471 kPa` is 1.471, not a thousands group.
        if dotted := re.search(r"(?<![\d.,])(\d{1,3}\.\d{3})(?![\d.,])\s*KPA", norm):
            value = float(dotted.group(1))
        return value / 100
    return value


def parse_temperature(text: str) -> float | None:
    """Design temperature in degC; with `-29 / 180` the maximum is the design value."""
    norm = _NOTE_NUMBER.sub(" ", normalize(text))
    values = numbers(norm)
    if not values:
        return None
    value = max(values)
    if re.search(r"°\s*F\b|\bDEG\s*F\b|\bF$", norm):
        value = round((value - 32) * 5 / 9, 1)
    low, high = DESIGN_TEMPERATURE_RANGE_C
    return value if low <= value <= high else None


def parse_angle(text: str) -> float | None:
    found = first_number(normalize(text))
    return None if found is None else found[0] % 360


def parse_nominal_size(text: str) -> float | None:
    """Nominal size as DN. Inch sizes (`6"`, `1 1/2"`) and small bare numbers are NPS."""
    norm = normalize(text)
    dn = re.search(r"DN\s*(\d+)", norm)
    if dn:
        return float(dn.group(1))
    metric = re.fullmatch(r"(\d+)\s*MM", norm)
    if metric:  # `25mm`: a metric nominal size is the DN itself
        return float(metric.group(1))
    inches = _inches(norm) if re.search(r"\"|''|\bIN(CH)?\b", norm) else None
    # `3/4` or `1 1/2` with no inch mark (how a model copies a size cell) is still NPS 3/4.
    bare = re.fullmatch(r"(?:(\d+)\s*-?\s*)?(\d+/\d+)", norm)
    if inches is None and bare:
        inches = int(bare.group(1) or 0) + float(Fraction(bare.group(2)))
    if inches is None:
        found = first_number(norm)
        if found is None:
            return None
        inches = found[0]
        if inches > MAX_NPS:
            return inches
        if inches not in NPS_TO_DN:
            return None  # a bare `45` is no pipe size (an OCR'd `4"`): never NPS 45
    return float(NPS_TO_DN.get(inches, round(inches * 25)))


def parse_rating(text: str) -> str | None:
    norm = normalize(text)
    pn = re.search(r"PN\s*(\d+)", norm)
    if pn:
        return f"PN{pn.group(1)}"
    cl = re.search(r"(?:CL(?:ASS)?\.?\s*)?(\d{3,4})\s*(?:#|LBS?\b)?", norm)
    if cl and int(cl.group(1)) in (150, 300, 400, 600, 900, 1500, 2500):
        return f"CL{cl.group(1)}"
    return None


FLANGE_TYPES = ("LWN", "WN", "SO", "BL", "SW", "LJ")  # written fused with the facing: `WNRF`


def parse_facing(text: str) -> str | None:
    norm = normalize(text).replace(".", "")  # `R.F.` -> `RF`
    types = "|".join(FLANGE_TYPES)
    for code in ("RTJ", "RF", "FF", "MFM", "TG"):
        if re.search(rf"\b(?:{types})?{code}\b", norm):
            return code
    return None
