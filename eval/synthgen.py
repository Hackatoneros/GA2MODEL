"""Varied synthetic GA drawings with exact truth: a test bench for the rules and the source of a
fine-tuning dataset for the vision reader (see eval/vlm_dataset.py).

Each drawing is a random equipment (vertical vessel, column, horizontal vessel or tank) drawn in a
random style: sheet size and fonts, where the design data sits (table, `LABEL: value` list or
notes), English or Spanish labels, number and unit formats, nozzle schedule columns, order and
rulings, noise (notes, bill of materials, revision table, stamps), and sometimes a scanned copy
(no text layer, low resolution, specks).
Some values are left off the sheet on purpose, so a reader learns to omit rather than invent.

For every printed value the truth keeps the normalised value, the text exactly as printed and
its box on the page (PDF points), so a tile of the page knows which answers it holds.

    uv run python -m eval.synthgen --n 200                       # data/synthgen/SG-00000 ...
    uv run python -m eval.synthgen --n 2000 --start 200 --out data/synthgen

Per drawing, in data/synthgen/<TAG>/:
    GAD_<TAG>_rev1.pdf, GAD_<TAG>_rev2.pdf      drawings (rev2 with known changes)
    truth/truth_rev<n>.json                       {path: value}, the format eval.score reads
    truth/printed_rev<n>.json                     printed text + box of every value, style, sheet
Datasets, images and weights never go to git (data/ is ignored).
"""

from __future__ import annotations

import argparse
import json
import math
import random
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pymupdf

from ga2model.config import DATA_DIR

OUT_DIR = DATA_DIR / "synthgen"
SHEETS = {"A3": (1191, 842), "A2": (1684, 1191), "A1": (2384, 1684)}
FONTS = ("helv", "cour", "tiro")
HELD_OUT_FAMILY = 4  # style family kept out of training: a check that the reader transfers
FAMILIES = 5
SCAN_SHARE = 0.15
MISSING_SHARE = 0.15  # chance that an optional value is left off the sheet
BLACK = (0, 0, 0)

KINDS = ("vertical_vessel", "column", "horizontal_vessel", "tank")
HEADS = ("ellipsoidal_2_1", "hemispherical", "torispherical")
NPS = (1, 1.5, 2, 3, 4, 6, 8, 10, 12, 14, 16, 18, 20, 24)
DN = {1: 25, 1.5: 40, 2: 50, 3: 80, 4: 100, 6: 150, 8: 200, 10: 250, 12: 300, 14: 350, 16: 400,
      18: 450, 20: 500, 24: 600}  # fmt: skip
RATINGS = (150, 300, 600, 900, 1500)
SERVICES = (
    ("INLET", "ENTRADA"), ("OUTLET", "SALIDA"), ("VENT", "VENTEO"), ("DRAIN", "DRENAJE"),
    ("MANHOLE", "BOCA DE HOMBRE"), ("LEVEL TRANSMITTER", "TRANSMISOR DE NIVEL"),
    ("PRESSURE GAUGE", "MANOMETRO"), ("SAFETY VALVE", "VALVULA DE SEGURIDAD"),
    ("TEMPERATURE", "TEMPERATURA"), ("SPARE", "RESERVA"), ("REFLUX", "REFLUJO"),
    ("VAPOUR OUTLET", "SALIDA VAPOR"),
)  # fmt: skip
MATERIALS = ("SA-516 Gr.70", "SA-516 Gr.60N", "SA-240 316L", "SA-285 Gr.C", "P265GH", "S355J2")
CODES = ("ASME VIII Div.1", "ASME SEC. VIII DIV.1 Ed.2023", "EN 13445", "API 650", "AD 2000")
# Every wording table is (English options, Spanish options): one sheet speaks one language.
HEAD_TEXT = {
    "ellipsoidal_2_1": (("ELLIPTICAL 2:1", "2:1 ELLIP. HEAD"), ("SEMIELIPTICO 2:1",)),
    "hemispherical": (("HEMISPHERICAL",), ("SEMIESFERICO",)),
    "torispherical": (("TORISPHERICAL", "KLOPPER"), ("TORIESFERICO", "KLOPPER")),
    "flat": (("FLAT",), ("PLANO",)),
    "conical": (("CONICAL ROOF",), ("TECHO CONICO",)),
}
SUPPORT_TEXT = {
    "skirt": (("SKIRT",), ("FALDON",)),
    "legs": (("LEGS",), ("PATAS",)),
    "saddles": (("SADDLES",), ("SILLETAS",)),
    "lugs": (("LUGS",), ("OREJETAS",)),
    "foundation": (("CONCRETE FOUNDATION",), ("CIMENTACION",)),
}
TYPE_TEXT = {
    "vertical_vessel": (("VERTICAL VESSEL",), ("RECIPIENTE VERTICAL",)),
    "column": (("COLUMN",), ("COLUMNA",)),
    "horizontal_vessel": (("HORIZONTAL VESSEL",), ("RECIPIENTE HORIZONTAL",)),
    "tank": (("STORAGE TANK",), ("TANQUE DE ALMACENAMIENTO",)),
}
LABELS = {  # path -> (English labels, Spanish labels)
    "shell.inner_diameter": (("INSIDE DIAMETER", "I.D."), ("DIAMETRO INTERIOR", "D.I.")),
    "shell.tangent_length": (("TANGENT LENGTH", "LENGTH T/T"), ("LONGITUD ENTRE TANGENTES",)),
    "shell.thickness": (("SHELL THICKNESS", "SHELL THK."), ("ESPESOR ENVOLVENTE",)),
    "support.kind": (("SUPPORT", "SUPPORT TYPE"), ("TIPO DE SOPORTE", "SOPORTE")),
    "support.height": (("SKIRT HEIGHT", "SUPPORT HEIGHT"), ("ALTURA FALDON", "ALTURA SOPORTE")),
    "heads.top.kind": (("HEADS", "HEAD TYPE"), ("TIPO DE FONDOS", "FONDOS")),
    "design.pressure": (("DESIGN PRESSURE", "DESIGN PRESS."), ("PRESION DE DISEÑO", "P. DISEÑO")),
    "design.temperature": (("DESIGN TEMPERATURE", "DESIGN TEMP."),
                           ("TEMPERATURA DE DISEÑO", "T. DISEÑO")),
    "design.material": (("SHELL MATERIAL", "MATERIAL"), ("MATERIAL ENVOLVENTE", "MATERIAL")),
    "design.code": (("DESIGN CODE", "CODE"), ("CODIGO DE DISEÑO", "CODIGO")),
    "design.corrosion_allowance": (("CORROSION ALLOWANCE", "C.A."),
                                   ("SOBRESPESOR DE CORROSION", "C.A.")),
    "weights.empty": (("EMPTY WEIGHT", "ERECTION WEIGHT"), ("PESO EN VACIO", "PESO VACIO")),
    "weights.operating": (("OPERATING WEIGHT",), ("PESO EN OPERACION", "PESO OPERACION")),
    "weights.test": (("TEST WEIGHT", "HYDROTEST WEIGHT"), ("PESO DE PRUEBA", "PESO PRUEBA")),
}  # fmt: skip
NOZZLE_HEADERS = {  # column -> (English headers, Spanish headers)
    "mark": (("MARK", "NOZZLE", "ITEM"), ("MARCA", "TOBERA")),
    "size": (("SIZE", "NPS"), ("TAMAÑO", "DIAM.")),
    "rating": (("RATING", "CLASS"), ("SERIE", "CLASE")),
    "facing": (("FACING", "FACE"), ("CARA",)),
    "service": (("SERVICE", "DESCRIPTION"), ("SERVICIO", "DESCRIPCION")),
    "elevation": (("ELEVATION", "ELEV."), ("ELEVACION", "COTA")),
    "orientation": (("ORIENTATION", "ORIENT."), ("ORIENTACION",)),
    "projection": (("PROJECTION", "STANDOUT"), ("PROYECCION",)),
    "quantity": (("QTY",), ("CANT.",)),
    "schedule": (("SCH.",), ("SCH.",)),
}
REQUIRED_COLUMNS = ("mark", "size", "rating")
NOISE_COLUMNS = ("quantity", "schedule")


# ------------------------------------------------------------------------------ the equipment


@dataclass
class NozzleSpec:
    mark: str
    nps: float
    rating: int
    facing: str
    service: int  # index into SERVICES
    location: str  # shell | top_head | bottom_head
    elevation: float  # schema coordinate: from the base (vertical) or the first TL (horizontal)
    orientation: float
    projection: float


@dataclass
class Spec:
    kind: str
    inner_diameter: float
    tangent_length: float
    thickness: float
    head_top: str
    head_bottom: str
    support: str
    support_height: float
    pressure_barg: float
    temperature_c: float
    material: str
    code: str
    corrosion: float
    weight_empty: float
    weight_operating: float
    weight_test: float
    nozzles: list[NozzleSpec] = field(default_factory=list)


def _round(value: float, step: float) -> float:
    return round(value / step) * step


def _marks(rng: random.Random, n: int) -> list[str]:
    style = rng.choice(("N", "letters", "padded"))
    if style == "N":
        return [f"N{i}" for i in range(1, n + 1)]
    if style == "padded":
        return [f"N{i:02d}" for i in range(1, n + 1)]
    prefixes = ("A", "B", "L", "M", "P", "T", "V", "K")
    count = {p: 0 for p in prefixes}
    out = []
    for _ in range(n):
        p = rng.choice(prefixes)
        count[p] += 1
        out.append(f"{p}{count[p]}")
    return out


def random_spec(rng: random.Random) -> Spec:
    kind = rng.choice(KINDS)
    ranges = {
        "vertical_vessel": ((600, 4000), (1500, 12000)),
        "column": ((800, 5000), (10000, 45000)),
        "horizontal_vessel": ((1000, 3600), (3000, 16000)),
        "tank": ((6000, 30000), (5000, 22000)),
    }
    (d0, d1), (l0, l1) = ranges[kind]
    diameter = _round(rng.uniform(d0, d1), 50)
    length = _round(rng.uniform(l0, l1), 100)
    support = {
        "vertical_vessel": rng.choice(("skirt", "legs", "lugs")),
        "column": "skirt",
        "horizontal_vessel": "saddles",
        "tank": "foundation",
    }[kind]
    height = {
        "skirt": rng.uniform(1500, 9000),
        "legs": rng.uniform(600, 2000),
        "lugs": rng.uniform(1000, 3000),
        "saddles": diameter / 2 + rng.uniform(400, 1200),
        "foundation": 0.0,
    }[support]
    tank = kind == "tank"
    head = rng.choice(HEADS)
    empty = _round(rng.uniform(2, 400) * 1000, 10)
    spec = Spec(
        kind=kind,
        inner_diameter=diameter,
        tangent_length=length,
        thickness=float(rng.choice((6, 8, 10, 12, 14, 16, 18, 20, 22, 26, 30, 36))),
        head_top="conical" if tank else head,
        head_bottom="flat" if tank else head,
        support=support,
        support_height=_round(height, 50),
        pressure_barg=round(rng.uniform(0.05 if tank else 1, 3 if tank else 60), 1),
        temperature_c=float(_round(rng.uniform(40, 450), 5)),
        material=rng.choice(MATERIALS),
        code="API 650" if tank else rng.choice(CODES[:-2] + CODES[-1:]),
        corrosion=rng.choice((1.5, 3.0, 3.2, 4.5, 6.0)),
        weight_empty=empty,
        weight_operating=_round(empty * rng.uniform(1.2, 3), 10),
        weight_test=_round(empty * rng.uniform(2, 5), 10),
    )
    spec.nozzles = _random_nozzles(rng, spec)
    return spec


def _random_nozzles(rng: random.Random, spec: Spec) -> list[NozzleSpec]:
    n = rng.randint(3, 40 if spec.kind == "column" else 20)
    horizontal = spec.kind == "horizontal_vessel"
    start = 0.0 if horizontal else spec.support_height
    radius = spec.inner_diameter / 2 + spec.thickness
    nozzles = []
    for mark in _marks(rng, n):
        location = rng.choices(("shell", "top_head", "bottom_head"), (8, 1, 1))[0]
        if spec.kind == "tank" and location == "bottom_head":
            location = "shell"
        if location == "shell":
            elevation = start + _round(rng.uniform(0.05, 0.95) * spec.tangent_length, 5)
        elif location == "top_head":
            elevation = start + spec.tangent_length + _round(radius * rng.uniform(0.3, 0.7), 5)
        else:
            elevation = start - _round(radius * rng.uniform(0.3, 0.7), 5)
        nozzles.append(
            NozzleSpec(
                mark=mark,
                nps=rng.choice(NPS),
                rating=rng.choice(RATINGS),
                facing=rng.choice(("RF", "RF", "RF", "FF", "RTJ")),
                service=rng.randrange(len(SERVICES)),
                location=location,
                elevation=elevation,
                orientation=float(rng.choice((0, 45, 90, 135, 180, 225, 270, 315))
                                  if rng.random() < 0.6 else _round(rng.uniform(0, 359), 5)),
                projection=_round(radius + rng.uniform(150, 600), 5),
            )
        )  # fmt: skip
    return nozzles


def revise(spec: Spec, rng: random.Random) -> Spec:
    """Rev2: the kinds of change a GA revision brings (a moved nozzle, a taller support, a heavier
    operating weight, a new rating, a new nozzle)."""
    new = deepcopy(spec)
    moved = rng.choice(new.nozzles)
    moved.elevation += rng.choice((-1, 1)) * _round(rng.uniform(100, 600), 50)
    if new.support in ("skirt", "legs") and rng.random() < 0.5:
        grow = _round(rng.uniform(50, 400), 50)
        new.support_height += grow
        for nozzle in new.nozzles:
            nozzle.elevation += grow
    new.weight_operating = _round(new.weight_operating * rng.uniform(1.01, 1.1), 10)
    rng.choice(new.nozzles).rating = rng.choice(RATINGS)
    if rng.random() < 0.6:
        extra = deepcopy(rng.choice(new.nozzles))
        extra.mark = f"{extra.mark.rstrip('0123456789')}{len(new.nozzles) + 1}"
        new.nozzles.append(extra)
    return new


def canonical_truth(spec: Spec, tag: str) -> dict:
    """{path: value} in the schema's units, as eval.score compares it."""
    truth = {
        "tag": tag,
        "equipment_type": spec.kind,
        "shell.inner_diameter": spec.inner_diameter,
        "shell.tangent_length": spec.tangent_length,
        "shell.thickness": spec.thickness,
        "heads.top.kind": spec.head_top,
        "heads.bottom.kind": spec.head_bottom,
        "support.kind": spec.support,
        "support.height": spec.support_height,
        "design.pressure": spec.pressure_barg,
        "design.temperature": spec.temperature_c,
        "design.material": spec.material,
        "design.code": spec.code,
        "design.corrosion_allowance": spec.corrosion,
        "weights.empty": spec.weight_empty,
        "weights.operating": spec.weight_operating,
        "weights.test": spec.weight_test,
    }
    for n in spec.nozzles:
        base = f"nozzles.{n.mark.replace('N0', 'N') if n.mark.startswith('N0') else n.mark}"
        truth |= {
            f"{base}.size_dn": float(DN[n.nps]),
            f"{base}.rating": f"CL{n.rating}",
            f"{base}.facing": n.facing,
            f"{base}.service": SERVICES[n.service][0],
            f"{base}.location": n.location,
            f"{base}.elevation": n.elevation,
        }
        if n.location == "shell":
            truth[f"{base}.orientation"] = n.orientation
            truth[f"{base}.projection"] = n.projection
    return truth


# ------------------------------------------------------------------------------ the style


@dataclass
class Style:
    family: int
    sheet: str
    font: str
    spanish: bool
    thousands: str  # "" | "." | "," | " "
    decimal: str  # "." | ","
    design_block: str  # table | list | notes
    nozzle_columns: list[str]
    ruled_table: bool
    split_table: bool
    pressure_unit: str  # barg | kg/cm2 | MPa | psig
    temperature_unit: str  # C | F
    weight_unit: str  # kg | t
    size_format: str  # inch | inch_dn | dn
    rating_format: str  # hash_after | hash_before | cl | lb
    elevation_format: str  # plain | el | to_tl
    noise: list[str]
    scan: bool


def random_style(rng: random.Random, family: int) -> Style:
    columns = list(REQUIRED_COLUMNS)
    for column in ("facing", "service", "elevation", "orientation", "projection", *NOISE_COLUMNS):
        if rng.random() < 0.7:
            columns.append(column)
    head, tail = columns[:1], columns[1:]
    rng.shuffle(tail)
    return Style(
        family=family,
        sheet=rng.choice(tuple(SHEETS)),
        font=FONTS[family % len(FONTS)],
        spanish=rng.random() < 0.5,
        thousands=rng.choice(("", ".", ",", " ")),
        decimal=rng.choice((".", ",")),
        design_block=rng.choice(("table", "list", "notes")),
        nozzle_columns=head + tail,
        ruled_table=family % 2 == 0 or rng.random() < 0.3,
        split_table=family == 3 or rng.random() < 0.2,
        pressure_unit=rng.choice(("barg", "barg", "kg/cm2", "MPa", "psig")),
        temperature_unit="F" if rng.random() < 0.15 else "C",
        weight_unit="t" if rng.random() < 0.2 else "kg",
        size_format=rng.choice(("inch", "inch", "inch_dn", "dn")),
        rating_format=rng.choice(("hash_after", "hash_before", "cl", "lb")),
        elevation_format=rng.choice(("plain", "el", "to_tl")),
        noise=[n for n in ("notes", "bom", "revisions", "stamp", "plan") if rng.random() < 0.6],
        scan=rng.random() < SCAN_SHARE,
    )


def _number(value: float, style: Style, decimals: int = 0) -> str:
    text = f"{value:,.{decimals}f}"
    whole, _, frac = text.partition(".")
    whole = whole.replace(",", style.thousands)
    return whole + (style.decimal + frac if frac else "")


def _pressure(barg: float, style: Style) -> str:
    unit = style.pressure_unit
    if unit == "kg/cm2":
        return f"{_number(barg / 0.980665, style, 1)} kg/cm² g"
    if unit == "MPa":
        return f"{_number(barg / 10, style, 2)} MPa g"
    if unit == "psig":
        return f"{_number(barg * 14.5038, style, 0)} psig"
    return f"{_number(barg, style, 1)} barg"


def _temperature(celsius: float, style: Style) -> str:
    if style.temperature_unit == "F":
        return f"{_number(celsius * 9 / 5 + 32, style)} °F"
    return f"{_number(celsius, style)} °C"


def _weight(kg: float, style: Style) -> str:
    if style.weight_unit == "t":
        return f"{_number(kg / 1000, style, 1)} t"
    return f"{_number(kg, style)} kg"


def _size(nps: float, style: Style) -> str:
    inch = f'{int(nps)}"' if nps == int(nps) else '1 1/2"'
    if style.size_format == "dn":
        return f"DN{DN[nps]}"
    if style.size_format == "inch_dn":
        return f"{inch} [DN {DN[nps]}]"
    return inch


def _rating(rating: int, style: Style) -> str:
    return {
        "hash_after": f"{rating}#",
        "hash_before": f"#{rating}",
        "cl": f"CL{rating}",
        "lb": f"{rating} lb",
    }[style.rating_format]


def _elevation(n: NozzleSpec, spec: Spec, style: Style) -> str:
    if spec.kind == "horizontal_vessel" or style.elevation_format == "plain":
        return _number(n.elevation, style)
    if style.elevation_format == "el":
        return f"EL.+{_number(n.elevation, style)}"
    relative = n.elevation - spec.support_height
    sign = "+" if relative >= 0 else "-"
    return f"{sign}{_number(abs(relative), style)} TO T.L."


# ------------------------------------------------------------------------------ drawing


class Sheet:
    """A PDF page plus the record of where every value was printed."""

    def __init__(self, style: Style, rng: random.Random) -> None:
        self.style, self.rng = style, rng
        self.doc = pymupdf.open()
        self.width, self.height = SHEETS[style.sheet]
        self.page = self.doc.new_page(width=self.width, height=self.height)
        self.k = self.width / SHEETS["A3"][0]  # scale layouts with the sheet
        self.fields: list[dict] = []
        self.nozzle_cells: dict[str, dict] = {}

    def text(self, x: float, y: float, text: str, size: float = 7.0, rotate: int = 0) -> list:
        """Write `text` with its baseline at (x, y); return its box in page points."""
        size *= self.k
        font = self.style.font
        self.page.insert_text((x, y), text, fontsize=size, fontname=font, rotate=rotate)
        width = pymupdf.get_text_length(text, fontname=font, fontsize=size)
        if rotate == 90:
            return [x - 0.85 * size, y - width, x + 0.25 * size, y]
        return [x, y - 0.85 * size, x + width, y + 0.25 * size]

    def value(self, path: str, value, x: float, y: float, text: str, **kw) -> list:
        box = self.text(x, y, text, **kw)
        self.fields.append({"path": path, "value": value, "text": text, "bbox": box})
        return box

    def lines(self, segments, width: float = 0.6) -> None:
        shape = self.page.new_shape()
        for a, b in segments:
            shape.draw_line(a, b)
        shape.finish(color=BLACK, width=width)
        shape.commit()

    def rect(self, x0, y0, x1, y1, width: float = 0.6) -> None:
        shape = self.page.new_shape()
        shape.draw_rect(pymupdf.Rect(x0, y0, x1, y1))
        shape.finish(color=BLACK, width=width)
        shape.commit()


def _choose(wordings: tuple[tuple[str, ...], tuple[str, ...]], style: Style, rng) -> str:
    """One wording in the sheet's language from an (English, Spanish) pair of options."""
    return rng.choice(wordings[1] if style.spanish else wordings[0])


def _label(path: str, style: Style, rng: random.Random) -> str:
    return _choose(LABELS[path], style, rng)


def _design_values(spec: Spec, style: Style, rng: random.Random) -> list[tuple[str, object, str]]:
    """(path, value, printed text) of the data the design block holds; optional ones may be off."""
    n = lambda v: _number(v, style)  # noqa: E731
    rows = [
        ("design.pressure", spec.pressure_barg, _pressure(spec.pressure_barg, style)),
        ("design.temperature", spec.temperature_c, _temperature(spec.temperature_c, style)),
        ("design.material", spec.material, spec.material),
        ("design.code", spec.code, spec.code),
        ("design.corrosion_allowance", spec.corrosion,
         f"{_number(spec.corrosion, style, 1)} mm"),
        ("shell.inner_diameter", spec.inner_diameter, f"{n(spec.inner_diameter)} mm"),
        ("shell.tangent_length", spec.tangent_length, f"{n(spec.tangent_length)} mm"),
        ("shell.thickness", spec.thickness, f"{n(spec.thickness)} mm"),
        ("heads.top.kind", spec.head_top, _choose(HEAD_TEXT[spec.head_top], style, rng)),
        ("support.kind", spec.support, _choose(SUPPORT_TEXT[spec.support], style, rng)),
        ("weights.empty", spec.weight_empty, _weight(spec.weight_empty, style)),
        ("weights.operating", spec.weight_operating, _weight(spec.weight_operating, style)),
        ("weights.test", spec.weight_test, _weight(spec.weight_test, style)),
    ]  # fmt: skip
    if spec.support in ("skirt", "legs", "saddles"):
        rows.append(("support.height", spec.support_height, f"{n(spec.support_height)} mm"))
    always = {"design.pressure", "design.temperature", "shell.inner_diameter"}
    return [r for r in rows if r[0] in always or rng.random() > MISSING_SHARE]


def _draw_design_block(sheet: Sheet, spec: Spec, x: float, y: float) -> float:
    style, rng, k = sheet.style, sheet.rng, sheet.k
    title = "DATOS DE DISEÑO" if style.spanish else "DESIGN DATA"
    sheet.text(x, y, title, 9)
    y += 16 * k
    for i, (path, value, text) in enumerate(_design_values(spec, style, rng)):
        label = _label(path, style, rng)
        if style.design_block == "table":
            sheet.text(x, y, label)
            sheet.value(path, value, x + 170 * k, y, text)
            sheet.lines([((x - 3 * k, y + 4 * k), (x + 290 * k, y + 4 * k))], 0.3)
        elif style.design_block == "list":
            box = sheet.text(x, y, f"{label}:")
            sheet.value(path, value, box[2] + 4 * k, y, text)
        else:
            box = sheet.text(x, y, f"{i + 1}. {label}")
            sheet.value(path, value, box[2] + 6 * k, y, text)
        y += 12 * k
    return y


def _cell_text(column: str, n: NozzleSpec, spec: Spec, style: Style) -> str:
    return {
        "mark": n.mark,
        "size": _size(n.nps, style),
        "rating": _rating(n.rating, style),
        "facing": n.facing,
        "service": SERVICES[n.service][1 if style.spanish else 0],
        "elevation": _elevation(n, spec, style),
        "orientation": f"{_number(n.orientation, style)}°" if n.location == "shell" else "-",
        "projection": _number(n.projection, style) if n.location == "shell" else "-",
        "quantity": "1",
        "schedule": "80",
    }[column]


COLUMN_WIDTH = {"mark": 40, "size": 55, "rating": 45, "facing": 38, "service": 120,
                "elevation": 70, "orientation": 55, "projection": 55, "quantity": 30,
                "schedule": 32}  # fmt: skip


def _draw_nozzle_table(sheet: Sheet, spec: Spec, x: float, y: float) -> float:
    """Draw the schedule (in one block or two stacked ones); return the y below it."""
    style, rng, k = sheet.style, sheet.rng, sheet.k
    columns = style.nozzle_columns
    widths = [COLUMN_WIDTH[c] * k for c in columns]
    fit = min(1.0, (sheet.width - x - 25 * k) / sum(widths))  # stay inside the sheet border
    widths = [w * fit for w in widths]
    row_h = 13 * k
    title = "LISTA DE TOBERAS" if style.spanish else rng.choice(("NOZZLE SCHEDULE", "NOZZLES LIST"))
    nozzles = spec.nozzles
    blocks = [nozzles]
    if style.split_table and len(nozzles) > 8:
        half = (len(nozzles) + 1) // 2
        blocks = [nozzles[:half], nozzles[half:]]
    for block in blocks:
        bx = x
        sheet.text(bx, y - 8 * k, title, 8.5)
        headers = [_choose(NOZZLE_HEADERS[c], style, rng) for c in columns]
        for col, header in enumerate(headers):
            sheet.text(bx + sum(widths[:col]) + 3 * k, y + 9 * k, header, 6.5)
        if style.ruled_table:
            rows = len(block) + 1
            sheet.lines(
                [((bx, y + r * row_h), (bx + sum(widths), y + r * row_h)) for r in range(rows + 1)]
                + [((bx + sum(widths[:c]), y), (bx + sum(widths[:c]), y + rows * row_h))
                   for c in range(len(widths) + 1)],
                0.4,
            )  # fmt: skip
        for r, n in enumerate(block, 1):
            cells = {}
            for col, column in enumerate(columns):
                text = _cell_text(column, n, spec, style)
                box = sheet.text(bx + sum(widths[:col]) + 3 * k, y + (r + 0.7) * row_h, text, 6.5)
                if column not in NOISE_COLUMNS and text != "-":
                    cells[column] = {"text": text, "bbox": box}
            sheet.nozzle_cells[n.mark] = cells
        y += (len(block) + 1) * row_h + 30 * k
    return y


def _draw_vessel(sheet: Sheet, spec: Spec, x0: float, y0: float, w: float, h: float) -> None:
    """Simplified elevation view with the main dimensions and nozzle marks."""
    style, k = sheet.style, sheet.k
    horizontal = spec.kind == "horizontal_vessel"
    outer = spec.inner_diameter + 2 * spec.thickness
    total = spec.tangent_length + (0 if horizontal else spec.support_height) + outer * 0.6
    along, across = (w, h) if horizontal else (h, w)
    scale = min(along * 0.8 / total, across * 0.5 / max(outer, 1))
    r = outer / 2 * scale
    length = spec.tangent_length * scale
    if horizontal:
        cx0, cy = x0 + (w - length) / 2, y0 + h * 0.45
        sheet.rect(cx0, cy - r, cx0 + length, cy + r)
        dim_y = cy - r - 25 * k
        sheet.lines([((cx0, dim_y), (cx0 + length, dim_y))])
        for x in (cx0, cx0 + length):
            sheet.text(x - 5 * k, dim_y - 10 * k, "TL")
        tl = _number(spec.tangent_length, style)
        sheet.value("shell.tangent_length", spec.tangent_length,
                    cx0 + length / 2, dim_y - 4 * k, tl)  # fmt: skip
        for n in spec.nozzles:
            nx = cx0 + n.elevation * scale
            up = math.cos(math.radians(n.orientation)) >= 0
            ny = cy - r - 15 * k if up else cy + r + 15 * k
            sheet.lines([((nx, cy - r if up else cy + r), (nx, ny))])
            sheet.text(nx - 6 * k, ny - 3 * k if up else ny + 9 * k, n.mark, 6)
        return
    cx, base = x0 + w * 0.4, y0 + h * 0.92
    bottom = base - spec.support_height * scale
    top = bottom - length
    sheet.rect(cx - r, top, cx + r, bottom)
    if spec.support in ("skirt", "legs", "lugs") and spec.support_height:
        sheet.rect(cx - r * 0.95, bottom, cx + r * 0.95, base)
    sheet.lines([((cx - r - 60 * k, base), (cx + r + 60 * k, base))])
    dim_x = cx - r - 45 * k
    sheet.lines([((dim_x, bottom), (dim_x, top)), ((dim_x, base), (dim_x, bottom))])
    for y in (bottom, top):
        sheet.lines([((dim_x - 8 * k, y), (cx - r, y))], 0.3)
        sheet.text(dim_x - 40 * k, y - 3 * k, "T.L.")
    sheet.value("shell.tangent_length", spec.tangent_length, dim_x - 4 * k, (top + bottom) / 2,
                _number(spec.tangent_length, style), rotate=90)  # fmt: skip
    if spec.support_height:
        sheet.value("support.height", spec.support_height, dim_x - 4 * k, (bottom + base) / 2,
                    _number(spec.support_height, style), rotate=90)  # fmt: skip
    diameter = f"Ø{_number(spec.inner_diameter, style)}" if sheet.rng.random() < 0.5 else (
        f"I.D. {_number(spec.inner_diameter, style)}")  # fmt: skip
    sheet.value("shell.inner_diameter", spec.inner_diameter, cx - r * 0.6, (top + bottom) / 2,
                diameter)  # fmt: skip
    sheet.lines([((cx - r, (top + bottom) / 2 + 4 * k), (cx + r, (top + bottom) / 2 + 4 * k))], 0.3)
    for n in spec.nozzles:
        ny = base - n.elevation * scale
        side = 1 if math.sin(math.radians(n.orientation)) >= 0 else -1
        if n.location == "shell":
            sheet.lines([((cx + side * r, ny), (cx + side * (r + 18 * k), ny))])
            sheet.text(cx + side * (r + 22 * k) - (14 * k if side < 0 else 0), ny + 2 * k,
                       n.mark, 6)  # fmt: skip
        else:
            sheet.text(cx + 4 * k, ny, n.mark, 6)


def _draw_plan(sheet: Sheet, spec: Spec, cx: float, cy: float, r: float) -> None:
    """Plan view: circle, 0/90/180/270 axes and radial stubs (orientation drawn, not printed)."""
    k = sheet.k
    shape = sheet.page.new_shape()
    shape.draw_circle((cx, cy), r)
    shape.finish(color=BLACK, width=0.6)
    shape.commit()
    for bearing, label in ((0, "0°"), (90, "90°"), (180, "180°"), (270, "270°")):
        lx, ly = cx + (r + 22 * k) * math.sin(math.radians(bearing)), cy - (r + 22 * k) * math.cos(
            math.radians(bearing))  # fmt: skip
        sheet.text(lx - 8 * k, ly + 3 * k, label)
    for n in spec.nozzles:
        if n.location != "shell":
            continue
        a = math.radians(n.orientation)
        sx, sy = math.sin(a), -math.cos(a)
        sheet.lines(
            [((cx + r * sx, cy + r * sy), (cx + (r + 14 * k) * sx, cy + (r + 14 * k) * sy))]
        )
        sheet.text(cx + (r + 16 * k) * sx - 5 * k, cy + (r + 16 * k) * sy + 3 * k, n.mark, 5.5)


def _draw_noise(sheet: Sheet, x: float, y: float) -> None:
    """Text a reader must not confuse with the answers: notes, BOM, revision table, stamps."""
    style, rng, k = sheet.style, sheet.rng, sheet.k
    if "notes" in style.noise:
        sheet.text(x, y, "NOTAS:" if style.spanish else "NOTES:", 8)
        for i in range(rng.randint(2, 6)):
            sheet.text(x, y + (i + 1) * 10 * k, f"{i + 1}. ALL DIMENSIONS IN mm UNLESS NOTED. "
                       f"REF. DWG {rng.randint(1000, 9999)}-{rng.randint(10, 99)}", 6)  # fmt: skip
        y += 80 * k
    if "bom" in style.noise:
        sheet.text(x, y, "ITEM  QTY  DESCRIPTION", 7)
        for i in range(rng.randint(3, 8)):
            od = rng.choice((60.3, 88.9, 114.3, 168.3, 219.1))
            pipe = f"PIPE Ø{od} x {rng.choice((5, 8, 11))} L= {rng.randint(100, 900)}mm"
            sheet.text(x, y + (i + 1) * 10 * k, f"{i + 1}    1    {pipe} SA 106 Gr.B", 6)
        y += 100 * k
    if "revisions" in style.noise:
        for i in range(3):
            sheet.text(
                x,
                y + i * 10 * k,
                f"{i}   {rng.randint(1, 28):02d}/{rng.randint(1, 12):02d}/2026"
                f"   ISSUED FOR {rng.choice(('APPROVAL', 'CONSTRUCTION', 'REVIEW'))}",
                6,
            )
    if "stamp" in style.noise:
        sheet.text(x, y + 50 * k, "PRELIMINARY - NOT FOR CONSTRUCTION", 12)


def draw(spec: Spec, style: Style, rng: random.Random, tag: str, rev: int) -> Sheet:
    sheet = Sheet(style, rng)
    w, h, k = sheet.width, sheet.height, sheet.k
    sheet.rect(15 * k, 15 * k, w - 15 * k, h - 15 * k, 1.0)
    _draw_vessel(sheet, spec, 30 * k, 30 * k, w * 0.48, h * 0.9)
    if "plan" in style.noise and spec.kind != "horizontal_vessel":
        _draw_plan(sheet, spec, w * 0.42, h * 0.25, min(w, h) * 0.09)
    right = w * 0.52
    y = _draw_design_block(sheet, spec, right, 45 * k)
    y = _draw_nozzle_table(sheet, spec, right, y + 25 * k)
    if y < h * 0.75:  # noise only where it does not cover the answers
        _draw_noise(sheet, right, max(y, h * 0.6))
    type_text = _choose(TYPE_TEXT[spec.kind], style, rng)
    prefix = "PLANO DE DISPOSICION GENERAL - " if style.spanish else "GENERAL ARRANGEMENT - "
    box = sheet.text(w - 330 * k, h - 50 * k, prefix, 9)
    sheet.value("equipment_type", spec.kind, box[2], h - 50 * k, type_text, size=9)
    sheet.text(w - 330 * k, h - 36 * k, f"TAG: {tag}   REV. {rev}", 8)
    return sheet


def _scan(sheet: Sheet, rng: random.Random) -> pymupdf.Document:
    """A scanned copy: no text layer, rendered at a low resolution, with specks. Not turned:
    turning a page in PyMuPDF also rescales it, which would move the truth boxes off the text."""
    pix = sheet.page.get_pixmap(dpi=rng.choice((100, 130, 160)))
    scanned = pymupdf.open()
    page = scanned.new_page(width=sheet.width, height=sheet.height)
    page.insert_image(page.rect, pixmap=pix)
    shape = page.new_shape()
    for _ in range(rng.randint(50, 300)):
        shape.draw_circle(
            (rng.uniform(0, sheet.width), rng.uniform(0, sheet.height)), rng.uniform(0.2, 1.0)
        )
    shape.finish(color=(0.3, 0.3, 0.3), fill=(0.3, 0.3, 0.3))
    shape.commit()
    return scanned


def write_drawing(spec: Spec, style: Style, seed: int, tag: str, rev: int, folder: Path) -> None:
    rng = random.Random(seed * 10 + rev)
    sheet = draw(spec, style, rng, tag, rev)
    doc = _scan(sheet, rng) if style.scan else sheet.doc
    (folder / "truth").mkdir(parents=True, exist_ok=True)
    doc.save(folder / f"GAD_{tag}_rev{rev}.pdf")
    printed = {
        "tag": tag,
        "rev": rev,
        "family": style.family,
        "style": asdict(style),
        "page": {"number": 1, "width": sheet.width, "height": sheet.height},
        "fields": sheet.fields,
        "nozzles": [{"mark": m, "cells": c} for m, c in sheet.nozzle_cells.items()],
    }
    (folder / "truth" / f"printed_rev{rev}.json").write_text(json.dumps(printed, indent=1))
    truth = canonical_truth(spec, tag)
    (folder / "truth" / f"truth_rev{rev}.json").write_text(json.dumps(truth, indent=1))


def generate(index: int, out: Path) -> str:
    tag = f"SG-{index:05d}"
    rng = random.Random(index)
    spec = random_spec(rng)
    style = random_style(rng, family=index % FAMILIES)
    folder = out / tag
    write_drawing(spec, style, index, tag, 1, folder)
    write_drawing(revise(spec, rng), style, index, tag, 2, folder)
    return tag


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Varied synthetic GA drawings with truth")
    parser.add_argument("--n", type=int, default=50)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    args = parser.parse_args(argv)
    for i in range(args.start, args.start + args.n):
        generate(i, args.out)
    print(f"{args.n} drawings (rev1 + rev2) written to {args.out}")


if __name__ == "__main__":
    main()
