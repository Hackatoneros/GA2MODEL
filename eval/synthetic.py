"""Synthetic test equipment while the TR dataset is not on this machine.

Writes to `data/SYNTH-V101/` (gitignored, like the real data), following the TR naming:
  GAD_SYNTH-V101_rev1.pdf, GAD_SYNTH-V101_rev2.pdf   vector GA drawings
  HDM_SYNTH-V101.xlsx                                 Spanish data sheet (not updated for rev2)
  VESOR_SYNTH-V101.pdf                                nozzle orientation plan view (rev1)
  SYNTH-V101.ifc                                      reference model built from the rev2 truth
  truth/truth_rev1.json, truth/truth_rev2.json        ground truth as {path: value}
and `data/SYNTH-V102/GAD_SYNTH-V102_rev1.png`: the rev1 GA as a raster image only.

Rev2 changes (as in the brief): skirt +150 mm (every elevation follows), N3 +200 mm in Z on top,
operating weight +800 kg, N6 rating 300# -> 600#, new nozzle N8.

    uv run python -m eval.synthetic
"""

from __future__ import annotations

import json
import math
from copy import deepcopy
from pathlib import Path

import pymupdf
from openpyxl import Workbook

from ga2model.config import DATA_DIR
from ga2model.geometry import build_parts
from ga2model.ifc import write_ifc
from ga2model.schema import Equipment, Source, Value, set_value

TAG = "SYNTH-V101"
SCAN_TAG = "SYNTH-V102"  # same vessel, GA as a raster image only (tests the image path)
SCAN_DPI = 200
PAGE_W, PAGE_H = 1191, 842  # A3 landscape, pt
SCALE = 0.055  # pt per mm
BASE_Y = 790.0
AXIS_X = 300.0
FONT = 7.5

BASE = {
    "tag": TAG,
    "equipment_type": "vertical_vessel",
    "shell.inner_diameter": 2400.0,
    "shell.thickness": 16.0,
    "shell.tangent_length": 8000.0,
    "heads.top.kind": "ellipsoidal_2_1",
    "heads.bottom.kind": "ellipsoidal_2_1",
    "support.kind": "skirt",
    "support.height": 2500.0,
    "design.pressure": 12.5,
    "design.temperature": 180.0,
    "design.material": "SA-516 GR.70",
    "design.code": "ASME VIII DIV.1",
    "design.corrosion_allowance": 3.0,
    "weights.empty": 18500.0,
    "weights.operating": 42300.0,
    "weights.test": 61200.0,
}
# mark, size text, DN, rating, facing, service, location, elevation, orientation, projection
NOZZLES = [
    ("N1", '8"', 200, "CL300", "RF", "INLET", "shell", 9200, 0, 1650),
    ("N2", '6"', 150, "CL300", "RF", "OUTLET", "bottom_head", 1300, 0, None),
    ("N3", '4"', 100, "CL300", "RF", "VAPOUR OUTLET", "top_head", 11700, 0, None),
    ("N4", '24"', 600, "CL300", "RF", "MANWAY", "shell", 4000, 180, 1700),
    ("N5", '2"', 50, "CL300", "RF", "LEVEL TRANSMITTER", "shell", 3200, 90, 1500),
    ("N6", '2"', 50, "CL300", "RF", "LEVEL TRANSMITTER", "shell", 9800, 90, 1500),
    ("N7", '3"', 80, "CL300", "RF", "PSV", "shell", 10200, 270, 1550),
]
NEW_NOZZLE_REV2 = ("N8", '2"', 50, "CL300", "RF", "VENT", "shell", 6000, 45, 1500)
SKIRT_GROWTH = 150.0
N3_MOVE = 200.0
OPERATING_GROWTH = 800.0


def nozzle_rows(rev: int) -> list[tuple]:
    rows = [list(n) for n in NOZZLES]
    if rev == 2:
        rows.append(list(NEW_NOZZLE_REV2))
        for row in rows:
            row[7] += SKIRT_GROWTH if row[0] != "N8" else 0
            if row[0] == "N3":
                row[7] += N3_MOVE
            if row[0] == "N6":
                row[3] = "CL600"
    return [tuple(r) for r in rows]


def truth(rev: int) -> dict[str, float | str]:
    data = deepcopy(BASE)
    if rev == 2:
        data["support.height"] += SKIRT_GROWTH
        data["weights.operating"] += OPERATING_GROWTH
    for mark, _size, dn, rating, facing, service, location, elev, orient, proj in nozzle_rows(rev):
        base = f"nozzles.{mark}"
        data |= {
            f"{base}.size_dn": float(dn),
            f"{base}.rating": rating,
            f"{base}.facing": facing,
            f"{base}.service": service,
            f"{base}.location": location,
            f"{base}.elevation": float(elev),
        }
        if location == "shell":
            data[f"{base}.orientation"] = float(orient)
            data[f"{base}.projection"] = float(proj)
    return data


def _y(z_mm: float) -> float:
    return BASE_Y - z_mm * SCALE


def _text(page: pymupdf.Page, x: float, y_centre: float, text: str, size: float = FONT) -> None:
    page.insert_text((x, y_centre + 0.35 * size), text, fontsize=size, fontname="helv")


def _vertical_text(page: pymupdf.Page, x: float, y_centre: float, text: str) -> None:
    width = pymupdf.get_text_length(text, fontname="helv", fontsize=FONT)
    page.insert_text((x, y_centre + width / 2), text, fontsize=FONT, fontname="helv", rotate=90)


def _half_ellipse(cx: float, cy: float, rx: float, ry: float, up: bool) -> list[pymupdf.Point]:
    sign = -1 if up else 1
    return [
        pymupdf.Point(
            cx + rx * math.cos(math.pi * i / 32), cy + sign * ry * math.sin(math.pi * i / 32)
        )
        for i in range(33)
    ]


def _draw_vessel(page: pymupdf.Page, data: dict, nozzles: list[tuple]) -> None:
    r_out = (data["shell.inner_diameter"] / 2 + data["shell.thickness"]) * SCALE
    depth = (data["shell.inner_diameter"] / 4 + data["shell.thickness"]) * SCALE
    bottom_tl = data["support.height"]
    top_tl = bottom_tl + data["shell.tangent_length"]
    shape = page.new_shape()
    shape.draw_line((AXIS_X - 160, BASE_Y), (AXIS_X + 160, BASE_Y))  # base line
    shape.draw_rect(pymupdf.Rect(AXIS_X - r_out, _y(bottom_tl), AXIS_X + r_out, BASE_Y))  # skirt
    shape.draw_rect(pymupdf.Rect(AXIS_X - r_out, _y(top_tl), AXIS_X + r_out, _y(bottom_tl)))
    shape.draw_polyline(_half_ellipse(AXIS_X, _y(top_tl), r_out, depth, up=True))
    shape.draw_polyline(_half_ellipse(AXIS_X, _y(bottom_tl), r_out, depth, up=False))
    for z in (bottom_tl, top_tl):  # tangent lines
        shape.draw_line((AXIS_X - r_out - 130, _y(z)), (AXIS_X + r_out + 20, _y(z)))
    dim_x = AXIS_X - r_out - 70
    shape.draw_line((dim_x, BASE_Y), (dim_x, _y(bottom_tl)))
    shape.draw_line((dim_x, _y(bottom_tl)), (dim_x, _y(top_tl)))
    id_y = _y((bottom_tl + top_tl) / 2)
    r_in = data["shell.inner_diameter"] / 2 * SCALE
    shape.draw_line((AXIS_X - r_in, id_y), (AXIS_X + r_in, id_y))
    for mark, _s, _dn, _r, _f, _svc, location, elev, orient, proj in nozzles:
        if location == "shell":
            x_end = AXIS_X + proj * SCALE * math.sin(math.radians(orient))
            if abs(x_end - AXIS_X) < 1:
                x_end = AXIS_X + r_out + 20
            shape.draw_line((AXIS_X, _y(elev)), (x_end, _y(elev)))
            _text(page, x_end + 3, _y(elev), mark)
        else:
            shape.draw_line(
                (AXIS_X, _y(top_tl if location == "top_head" else bottom_tl)), (AXIS_X, _y(elev))
            )
            _text(page, AXIS_X + 4, _y(elev), mark)
    shape.finish(color=(0, 0, 0), width=0.6)
    shape.commit()
    _text(page, AXIS_X - r_out - 128, _y(bottom_tl) - 5, "TL")
    _text(page, AXIS_X - r_out - 128, _y(top_tl) - 5, "TL")
    _text(page, AXIS_X - 200, BASE_Y, "BASE")
    _vertical_text(page, dim_x - 4, _y(bottom_tl / 2), f"{bottom_tl:.0f}")
    _vertical_text(
        page, dim_x - 4, _y((bottom_tl + top_tl) / 2), f"{data['shell.tangent_length']:.0f}"
    )
    label = f"Ø{data['shell.inner_diameter']:.0f}"
    _text(page, AXIS_X - pymupdf.get_text_length(label, "helv", FONT) / 2, id_y - 6, label)
    _text(page, AXIS_X + r_out + 6, _y(bottom_tl / 2), "SKIRT")


def _thousands(value: float) -> str:
    return f"{value:,.0f}".replace(",", ".")


def _draw_blocks(page: pymupdf.Page, data: dict, nozzles: list[tuple], rev: int) -> None:
    x = 640
    lines = [
        "DESIGN DATA",
        f"DESIGN PRESSURE: {data['design.pressure']} barg",
        f"DESIGN TEMPERATURE: {data['design.temperature']:.0f} °C",
        f"DESIGN CODE: {data['design.code']}",
        f"SHELL MATERIAL: {data['design.material']}",
        f"CORROSION ALLOWANCE: {data['design.corrosion_allowance']:.0f} mm",
        "HEADS: ELLIPTICAL 2:1",
        "SUPPORT: SKIRT",
        "",
        f"EMPTY WEIGHT: {_thousands(data['weights.empty'])} kg",
        f"OPERATING WEIGHT: {_thousands(data['weights.operating'])} kg",
        f"TEST WEIGHT: {_thousands(data['weights.test'])} kg",
    ]
    for i, line in enumerate(lines):
        _text(page, x, 60 + i * 12, line)
    headers = [
        "MARK",
        "SIZE",
        "RATING",
        "FACING",
        "SERVICE",
        "ELEVATION",
        "ORIENTATION",
        "PROJECTION",
    ]
    widths = [40, 40, 50, 45, 110, 60, 70, 65]
    top, row_h = 240.0, 14.0
    _text(page, x, top - 12, "NOZZLE SCHEDULE", 8.5)
    shape = page.new_shape()
    for r in range(len(nozzles) + 2):
        shape.draw_line((x, top + r * row_h), (x + sum(widths), top + r * row_h))
    for col in range(len(widths) + 1):
        cx = x + sum(widths[:col])
        shape.draw_line((cx, top), (cx, top + (len(nozzles) + 1) * row_h))
    shape.finish(color=(0, 0, 0), width=0.4)
    shape.commit()
    for col, header in enumerate(headers):
        _text(page, x + sum(widths[:col]) + 3, top + row_h / 2, header, 6.5)
    for r, (mark, size, _dn, rating, facing, service, location, elev, orient, proj) in enumerate(
        nozzles, 1
    ):
        angle = f"{orient}°" if location == "shell" else "-"
        rating_text = rating.replace("CL", "") + "#"
        cells = [mark, size, rating_text, facing, service, f"{elev:.0f}", angle, f"{proj or '-'}"]
        for col, cell in enumerate(cells):
            _text(page, x + sum(widths[:col]) + 3, top + (r + 0.5) * row_h, cell, 6.5)
    _text(page, 900, 760, "GENERAL ARRANGEMENT - VERTICAL VESSEL", 9)
    _text(page, 900, 775, f"TAG: {TAG}")
    _text(page, 900, 788, f"REVISION {rev}")


def write_ga(path: Path, rev: int) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    data, nozzles = truth(rev), nozzle_rows(rev)
    _draw_vessel(page, data, nozzles)
    _draw_blocks(page, data, nozzles, rev)
    doc.save(path)
    doc.close()


VESOR_CENTRE = (500.0, 420.0)
VESOR_RADIUS = 150.0
VESOR_STUB = 50.0


def write_vesor(path: Path) -> None:
    """Plan view: vessel circle, radial nozzle stubs at their orientation, 0°/90°/... labels."""
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    cx, cy = VESOR_CENTRE
    r = VESOR_RADIUS
    shape = page.new_shape()
    shape.draw_circle((cx, cy), r)

    def at(bearing: float, dist: float) -> tuple[float, float]:
        rad = math.radians(bearing)
        return cx + dist * math.sin(rad), cy - dist * math.cos(rad)

    for mark, *_rest, location, _elev, orient, _proj in nozzle_rows(1):
        if location != "shell":
            continue
        shape.draw_line(at(orient, r), at(orient, r + VESOR_STUB))
        x, y = at(orient, r + VESOR_STUB + 14)
        _text(page, x - 6, y, mark)
    shape.finish(color=(0, 0, 0), width=0.6)
    shape.commit()
    for bearing, label in ((0, "0°"), (90, "90°"), (180, "180°"), (270, "270°")):
        x, y = at(bearing, r + 110)
        _text(page, x - 8, y, label)
    _text(page, 900, 775, f"NOZZLE ORIENTATION - {TAG}")
    doc.save(path)
    doc.close()


def write_hdm(path: Path) -> None:
    data = truth(1)
    wb = Workbook()
    ws = wb.active
    ws.title = "HDM"
    rows = [
        ["HOJA DE DATOS MECÁNICOS"],
        [],
        ["Nº Equipo", TAG],
        ["Presión de diseño", data["design.pressure"], "barg"],
        ["Temperatura de diseño", data["design.temperature"], "°C"],
        ["Código de diseño", "ASME VIII Div.1"],
        ["Material envolvente", "SA-516 Gr.70"],
        ["Sobrespesor de corrosión", data["design.corrosion_allowance"], "mm"],
        ["Diámetro interior", data["shell.inner_diameter"], "mm"],
        ["Longitud entre tangentes", data["shell.tangent_length"], "mm"],
        ["Espesor envolvente", data["shell.thickness"], "mm"],
        ["Tipo de fondos", "Semielíptico 2:1"],
        ["Tipo de soporte", "Faldón"],
        ["Altura faldón", data["support.height"], "mm"],
        ["Peso en vacío", data["weights.empty"], "kg"],
        ["Peso en operación", data["weights.operating"], "kg"],
        ["Peso de prueba", data["weights.test"], "kg"],
        [],
        ["Marca", "Tamaño", "Serie", "Cara", "Servicio"],
    ]
    rows += [
        [m, s, r.replace("CL", "") + "#", f, svc] for m, s, _d, r, f, svc, *_ in nozzle_rows(1)
    ]
    for row in rows:
        ws.append(row)
    wb.save(path)


def truth_equipment(rev: int, data: dict | None = None) -> Equipment:
    """The truth of `rev` as an `Equipment` (`data` defaults to this vessel's truth)."""
    eq = Equipment(revision=f"rev{rev}")
    source = Source(document="(truth)", method="human")
    for path, value in (data or truth(rev)).items():
        set_value(eq, path, Value(value=value, confidence=1.0, sources=[source]))
    for head in eq.heads:
        head.depth = Value(
            value=eq.shell.inner_diameter.number / 4, confidence=1.0, sources=[source]
        )
    return eq


def write_scan(pdf: Path, png: Path) -> None:
    """A raster copy of a GA (no text layer), as a scanned drawing or a photo would arrive."""
    with pymupdf.open(pdf) as doc:
        doc[0].get_pixmap(dpi=SCAN_DPI).save(png)


def main() -> None:
    folder = DATA_DIR / TAG
    (folder / "truth").mkdir(parents=True, exist_ok=True)
    for rev in (1, 2):
        write_ga(folder / f"GAD_{TAG}_rev{rev}.pdf", rev)
        (folder / "truth" / f"truth_rev{rev}.json").write_text(json.dumps(truth(rev), indent=2))
    write_hdm(folder / f"HDM_{TAG}.xlsx")
    write_vesor(folder / f"VESOR_{TAG}.pdf")
    reference = truth_equipment(2)
    write_ifc(reference, build_parts(reference), folder / f"{TAG}.ifc")
    scan_folder = DATA_DIR / SCAN_TAG
    (scan_folder / "truth").mkdir(parents=True, exist_ok=True)
    write_scan(folder / f"GAD_{TAG}_rev1.pdf", scan_folder / f"GAD_{SCAN_TAG}_rev1.png")
    scan_truth = truth(1) | {"tag": SCAN_TAG}
    (scan_folder / "truth" / "truth_rev1.json").write_text(json.dumps(scan_truth, indent=2))
    print(f"synthetic equipment written to {folder} and {scan_folder}")


if __name__ == "__main__":
    main()
