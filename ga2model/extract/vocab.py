"""Spanish / English vocabulary of GA drawings and HDM data sheets (the only place for it).

Labels are written in `units.normalize` form: upper case, no accents. Grow these lists from what
the real TR documents say.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

from ga2model.extract.learned import learned_labels


@dataclass(frozen=True)
class FieldSpec:
    path: str
    labels: tuple[str, ...]
    kind: str  # a key of layout.PARSERS: length, mass, head_kind, equipment_type, ...


FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("tag", ("EQUIPMENT TAG", "EQUIPMENT NO", "ITEM NO", "TAG NO", "TAG", "N° EQUIPO",
                      "NO EQUIPO", "EQUIPO"), "text"),
    # `INTERNAL DESIGN ...` rows of the bilingual design data tables (the EXTERNAL row is the
    # vacuum design, `FV`, and is not the design pressure).
    FieldSpec("design.pressure", ("DESIGN PRESSURE", "INTERNAL DESIGN PRESSURE",
                                  "PRESION DE DISENO", "PRESION DISENO", "P. DISENO"),
              "pressure"),
    FieldSpec("design.temperature", ("DESIGN TEMPERATURE", "INTERNAL DESIGN TEMPERATURE",
                                     "TEMPERATURA DE DISENO", "TEMPERATURA DISENO",
                                     "T. DISENO"), "temperature"),
    # `SHELL | SA-516 Gr.60N | CUERPO` rows of a material specification table: the value must
    # read as a material grade (layout.parse_field), so `SHELL : SYSTEM 4` is not one.
    FieldSpec("design.material", ("SHELL MATERIAL", "MATERIAL CARCASA", "MATERIAL ENVOLVENTE",
                                  "MATERIAL DE LA ENVOLVENTE", "MATERIAL", "SHELL"), "text"),
    FieldSpec("design.code", ("DESIGN CODE", "CODIGO DE DISENO", "CODIGO", "CODE"), "text"),
    FieldSpec("design.corrosion_allowance", ("CORROSION ALLOWANCE", "SOBRESPESOR DE CORROSION",
                                             "SOBREESPESOR CORROSION", "C.A."), "length"),
    FieldSpec("shell.inner_diameter", ("INSIDE DIAMETER", "INTERNAL DIAMETER", "DIAMETRO INTERIOR",
                                       "DIAMETRO INTERNO"), "length"),  # I.D. forms: main_dims
    FieldSpec("shell.tangent_length", ("TANGENT LENGTH", "LENGTH BETWEEN TANGENTS",
                                       "LENGTH T/T", "LENGTH TL-TL",
                                       "LONGITUD ENTRE TANGENTES", "LONGITUD T/T", "TL-TL",
                                       "T/T"), "length"),
    FieldSpec("shell.thickness", ("SHELL THICKNESS", "ESPESOR CARCASA", "ESPESOR ENVOLVENTE",
                                  "ESPESOR DE LA ENVOLVENTE"), "length"),
    FieldSpec("heads.top.kind", ("HEAD TYPE", "HEADS", "TIPO DE FONDOS", "TIPO DE FONDO",
                                 "FONDOS"), "head_kind"),
    FieldSpec("heads.bottom.kind", ("HEAD TYPE", "HEADS", "TIPO DE FONDOS", "TIPO DE FONDO",
                                    "FONDOS"), "head_kind"),
    FieldSpec("support.kind", ("SUPPORT TYPE", "SUPPORT", "TIPO DE SOPORTE", "SOPORTE"),
              "support_kind"),
    FieldSpec("support.height", ("SKIRT HEIGHT", "SKIRT LENGTH", "HEIGHT OF SKIRT",
                                 "ALTURA FALDON", "ALTURA DEL FALDON",
                                 "ALTURA DE FALDON", "LEG HEIGHT", "ALTURA PATAS",
                                 "AXIS ELEVATION", "CENTERLINE HEIGHT", "CENTRELINE HEIGHT",
                                 "ALTURA AL EJE", "ALTURA DEL EJE", "ELEVACION DEL EJE"), "length"),
    FieldSpec("support.spacing", ("SADDLE SPACING", "DISTANCE BETWEEN SADDLES",
                                  "DISTANCIA ENTRE SILLETAS", "DISTANCIA ENTRE CUNAS",
                                  "ENTRE SILLETAS"), "length"),
    FieldSpec("equipment_type", ("EQUIPMENT TYPE", "TIPO DE EQUIPO", "DISPOSICION"),
              "equipment_type"),
    FieldSpec("weights.empty", ("EMPTY WEIGHT", "ERECTION WEIGHT", "PESO VACIO", "PESO EN VACIO",
                                "PESO DE MONTAJE"), "mass"),
    FieldSpec("weights.operating", ("OPERATING WEIGHT", "OPERATING WEIGTH", "OPERATION WEIGHT",
                                    "PESO EN OPERACION", "PESO OPERACION",
                                    "PESO DE OPERACION"), "mass"),
    FieldSpec("weights.test", ("TEST WEIGHT", "HYDROTEST WEIGHT", "PESO EN PRUEBA",
                               "PESO DE PRUEBA", "PESO PRUEBA HIDRAULICA"), "mass"),
)  # fmt: skip
# The labels written here, without the ones learnt from engineers (extract/learned.py): what a
# learned rule is checked against (a label already known needs no rule).
BASE_FIELDS = FIELDS
# Learned labels: label -> rule ref per field, so a reading says which rule found it.
LEARNED_LABELS: dict[tuple[str, str], str] = {
    (path, label): ref for path, labels in learned_labels().items() for label, ref in labels
}
FIELDS = tuple(
    replace(spec, labels=(*spec.labels, *(lb for lb, _ in learned_labels().get(spec.path, []))))
    for spec in BASE_FIELDS
)

HEAD_KINDS: dict[str, tuple[str, ...]] = {
    "ellipsoidal_2_1": ("ELLIPTICAL", "ELLIPSOIDAL", "SEMIELIPTICO", "ELIPTICO", "2:1"),
    "hemispherical": ("HEMISPHERICAL", "SEMIESFERICO", "HEMIESFERICO"),
    "torispherical": ("TORISPHERICAL", "TORIESFERICO", "KLOPPER", "KORBBOGEN", "F&D"),
    "flat": ("FLAT", "PLANO"),
    "conical": ("CONICAL", "CONICO"),
    "dome": ("DOME ROOF", "DOMO ROOF", "DOMED ROOF", "TECHO DOMO", "TECHO CUPULA"),
}

SUPPORT_KINDS: dict[str, tuple[str, ...]] = {
    "skirt": ("SKIRT", "FALDON", "FALDA"),
    "legs": ("LEGS", "PATAS"),
    "saddles": ("SADDLES", "SADDLE", "SILLETAS", "CUNAS"),
    "lugs": ("LUGS", "OREJETAS", "MENSULAS", "BRACKETS"),
}

EQUIPMENT_TYPES: dict[str, tuple[str, ...]] = {
    "column": ("COLUMN", "COLUMNA", "TOWER", "TORRE"),
    "tank": ("STORAGE TANK", "TANQUE", "TANK"),
    "horizontal_vessel": ("HORIZONTAL",),
    "vertical_vessel": ("VERTICAL", "VESSEL", "RECIPIENTE", "DEPOSITO", "DRUM", "SEPARATOR"),
}

NOZZLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "mark": ("MARK", "MARCA", "NOZZLE", "TOBERA", "BOQUILLA", "CONEXION", "ITEM", "REF", "POS"),
    "size": ("SIZE", "NOMINAL", "TAMANO", "DIAMETRO", "DIAM", "DN", "NPS"),
    "rating": ("RATING", "CLASS", "CLASE", "SERIE", "PN"),
    "facing": ("FACING", "FACE", "CARA"),
    "flange_type": ("TYPE", "TIPO"),
    "schedule": ("SCHEDULE", "SCHED", "SCH", "THICKNESS", "ESPESOR", "WALL"),
    "standard": ("STANDARD", "NORMA", "FLANGE", "BRIDA"),
    "remarks": ("REMARKS", "OBSERVACIONES", "NOTES", "NOTAS", "COMMENTS", "COMENTARIOS"),
    "service": ("SERVICE", "SERVICIO", "DESCRIPTION", "DESCRIPCION", "DENOMINACION", "DESIGNATION"),
    "elevation": (
        "ELEVATION",
        "ELEV",
        "ELEVACION",
        "COTA",
        "ALTURA",
        "HEIGHT",
        "POSITION",
        "POSICION",
        "DISTANCE",
        "DISTANCIA",
    ),  # horizontal: X from TL
    "elevation_local": ("LOCAL",),
    "orientation": ("ORIENTATION", "ORIENT", "ORIENTACION", "ANGLE", "ANGULO", "ANG"),
    "radius": ("RADIUS", "RADIO"),  # roof nozzles of a tank: distance from the axis
    "projection": (
        "PROJECTION",
        "PROYECTION",
        "PROJ",
        "PROYECCION",
        "SALIDA",
        "STANDOUT",
        "LENGTH",
        "LONGITUD",  # a nozzle's length: from the shell face to the flange face
    ),  # fmt: skip
}
MIN_HEADER_COLUMNS = 3

# `Ns` / `Nd`: the suction and discharge flanges of a pump, lettered instead of numbered
NOZZLE_MARK = re.compile(r"^(?:[A-Z]{1,3}-?\d{1,3}[A-Z]?|N[SD])$")
# `L1-6`, `N18-N21` or `SV1÷8`: every mark from the first to the last, in one row
MARK_RANGE = re.compile(r"^([A-Z]{1,3})(\d{1,3})\s*[-÷~]\s*(?:\1)?(\d{1,3})$")
MARK_SERIES = re.compile(r"^([A-Z]{1,3})(\d{1,3}(?:-\d{1,3}){2,})$")  # `L1-3-5`: L1, L3 and L5
MAX_RANGE = 12
TANGENT_MARKS = ("TL", "T.L.", "T.L", "LT", "L.T.", "L.T./T.L.", "T.L./L.T.")
BASE_MARKS = ("BASE", "B.L.", "BL", "GRADE", "NPT", "N.P.T.", "BASE LINE", "LINEA BASE")
DIAMETER_PREFIX = re.compile(r"^(?:Ø|ID|I\.D\.|DI)\s*([\d.,]+)\s*(?:MM)?$")

# Standard material designations: ASME / ASTM plate and pipe specs with their grade
# (`SA-516 Gr.60N`, `SA-516-60N`, `ASTM A240 TP316L`), EN steels (`P265GH`, `S355J2`,
# `1.4404`), UNS numbers and AISI stainless grades. A material written this way is a grade;
# `Killed Carbon Steel` is only a description of one.
ASME_GRADE = re.compile(
    r"\b(?P<spec>(?:ASME\s*)?SA|ASTM\s*A)\s*-?\s*(?P<number>\d{2,4}[A-Z]?)"
    r"(?:\s*(?P<sep>-|GR\.?|GRADE|TP|TYPE)\s*(?P<grade>[A-Z0-9][A-Z0-9.]*))?",
    re.IGNORECASE,
)
OTHER_GRADE = re.compile(
    r"\bP\d{3}(?:GH|NL[12]|NH|QH|QL|N)\b|\bS\d{3}J[0-2R]\w*|\b1\.4\d{3}\b"
    r"|\bUNS\s*[SNK]\d{5}\b|\b(?:AISI|SS)\s*-?\s*3\d{2}L?H?\b",
    re.IGNORECASE,
)


def material_grade(text: str) -> str | None:
    """The first standard grade in `text`, in one canonical spelling, or None.

    `SA-516-60N` and `SA 516 GR.60N` both become `SA-516 Gr.60N`, so the same grade read from
    two documents agrees."""
    if match := ASME_GRADE.search(text):
        spec = "SA" if match["spec"].upper().endswith("SA") else "ASTM A"
        name = f"{spec}-{match['number'].upper()}" if spec == "SA" else f"{spec}{match['number']}"
        grade = (match["grade"] or "").rstrip(".").upper()
        if not grade:
            return name
        kind = "TP" if match["sep"].upper() in {"TP", "TYPE"} else "Gr."
        return f"{name} {kind}{grade}"
    if match := OTHER_GRADE.search(text):
        return re.sub(r"\s+", " ", match.group(0).upper())
    return None


OCR_MATCH = 0.8
TYPO_MATCH = 0.85
TYPO_MIN_LEN = 6


def column_for(header_word: str, *, ocr: bool = False) -> str | None:
    word = header_word.strip("().:,")
    for column, words in NOZZLE_COLUMNS.items():
        if word in words:
            return column
    if word in {
        "WEIGHT",
        "QUANTITY",
        "PIECE",
    }:
        return None
    # A typed header can carry a typo too (`Serivce`): long words of the same length only, so
    # plurals in notes (`NOZZLES`, `PROJECTIONS`) do not read as headers.
    if (ocr and len(word) >= 4) or len(word) >= TYPO_MIN_LEN:
        threshold = OCR_MATCH if ocr else TYPO_MATCH
        matches = sorted(
            (
                (SequenceMatcher(None, word, alias).ratio(), name)
                for name, aliases in NOZZLE_COLUMNS.items()
                for alias in aliases
                if len(alias) >= 4 and abs(len(alias) - len(word)) <= (1 if ocr else 0)
            ),
            reverse=True,
        )
        if matches and matches[0][0] >= threshold:
            best = matches[0]
            rivals = [score for score, name in matches if name != best[1]]
            if not rivals or best[0] - max(rivals) >= 0.08:
                return best[1]
    return None


def keyword_match(text: str, table: dict[str, tuple[str, ...]]) -> str | None:
    """First key of `table` whose keyword appears as a whole word in normalised `text`."""
    for key, words in table.items():
        for word in words:
            if re.search(rf"(?<![A-Z0-9]){re.escape(word)}(?![A-Z0-9])", text):
                return key
    return None


def keyword_matches(text: str, table: dict[str, tuple[str, ...]]) -> set[str]:
    """Every key of `table` with a keyword in `text`."""
    return {key for key in table if keyword_match(text, {key: table[key]})}


def clean_mark(text: str) -> str:
    """One spelling per nozzle across documents: `N-1`, `N01` and `N1` are all `N1`."""
    return re.sub(r"(?<=[A-Z])0+(?=\d)", "", text.replace("-", ""))


def _mark_list(text: str) -> list[str]:
    """`N4A/B` (one base, several letters), `N4A,N4B,N12` or `N1/N2`: one row, several nozzles.
    Every part must be a mark or a letter continuing the previous mark, or the text is no list."""
    marks: list[str] = []
    for part in re.split(r"[,/]", text):
        if NOZZLE_MARK.match(part):
            marks.append(clean_mark(part))
        elif re.fullmatch(r"[A-Z]", part) and marks and marks[-1][-1].isalpha():
            marks.append(marks[-1][:-1] + part)  # N4A/B -> N4B
        else:
            return []
    return marks if len(marks) > 1 else []


def marks_of(text: str) -> list[str]:
    """The nozzle marks a table cell names: one mark, a `L1-6` range, a `L1-3-5` series, a
    `N4A/B` or `N4A,N4B` list, `M1-3; M5-6` ranges in a list, or none."""
    text = text.strip(" ;")
    if NOZZLE_MARK.match(text):
        return [clean_mark(text)]
    if ";" in text:
        parts = [marks_of(part) for part in text.split(";")]
        return [m for part in parts for m in part] if all(parts) else []
    if "," in text or "/" in text:
        return _mark_list(text)
    if series := MARK_SERIES.match(text):
        return [f"{series.group(1)}{int(n)}" for n in series.group(2).split("-")]
    found = MARK_RANGE.match(text)
    if not found:
        return []
    prefix, first, last = found.group(1), int(found.group(2)), int(found.group(3))
    if not 0 < last - first < MAX_RANGE:
        return []
    return [f"{prefix}{n}" for n in range(first, last + 1)]
