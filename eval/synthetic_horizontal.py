"""Synthetic horizontal vessel on saddles, the companion of `eval.synthetic` (vertical).

Writes to `data/SYNTH-H201/` (gitignored), following the TR naming:
  GAD_SYNTH-H201_rev1.pdf, GAD_SYNTH-H201_rev2.pdf   vector GA drawings (side elevation)
  HDM_SYNTH-H201.xlsx                                 Spanish data sheet (not updated for rev2)
  SYNTH-H201.ifc                                      reference model built from the rev2 truth
  truth/truth_rev1.json, truth/truth_rev2.json        ground truth as {path: value}

Positions follow the schema conventions for horizontal vessels: nozzle `elevation` is X from the
first tangent line, `orientation` the angle around the axis (0 deg = up).

Rev2 changes: N2 moves +300 mm along the axis, saddle spacing +200 mm, operating weight +600 kg,
N6 rating 150# -> 300#, new nozzle N7.

    uv run python -m eval.synthetic_horizontal
"""

from __future__ import annotations

import json
import math
from copy import deepcopy
from pathlib import Path

import pymupdf
from openpyxl import Workbook

from eval.synthetic import FONT, PAGE_H, PAGE_W, _text, _thousands, truth_equipment
from ga2model.config import DATA_DIR
from ga2model.geometry import build_parts
from ga2model.ifc import write_ifc

TAG = "SYNTH-H201"
SCALE = 0.055  # pt per mm
BASE_Y = 790.0
TL_X = 160.0  # page x of the first tangent line

BASE = {
    "tag": TAG,
    "equipment_type": "horizontal_vessel",
    "shell.inner_diameter": 2000.0,
    "shell.thickness": 14.0,
    "shell.tangent_length": 6000.0,
    "heads.top.kind": "ellipsoidal_2_1",
    "heads.bottom.kind": "ellipsoidal_2_1",
    "support.kind": "saddles",
    "support.height": 1800.0,
    "support.spacing": 3600.0,
    "design.pressure": 8.0,
    "design.temperature": 120.0,
    "design.material": "SA-516 GR.70",
    "design.code": "ASME VIII DIV.1",
    "design.corrosion_allowance": 3.0,
    "weights.empty": 9800.0,
    "weights.operating": 21500.0,
    "weights.test": 26400.0,
}
# mark, size text, DN, rating, facing, service, location, position X, angle, projection
NOZZLES = [
    ("N1", '6"', 150, "CL150", "RF", "INLET", "shell", 800, 0, 1400),
    ("N2", '4"', 100, "CL150", "RF", "OUTLET", "shell", 5200, 180, 1400),
    ("N3", '2"', 50, "CL150", "RF", "VENT", "shell", 3000, 0, 1300),
    ("N4", '20"', 500, "CL150", "RF", "MANWAY", "bottom_head", -800, 0, None),
    ("N5", '2"', 50, "CL150", "RF", "LEVEL GAUGE", "top_head", 6800, 0, None),
    ("N6", '3"', 80, "CL150", "RF", "PSV", "shell", 4200, 0, 1350),
]
NEW_NOZZLE_REV2 = ("N7", '2"', 50, "CL150", "RF", "DRAIN", "shell", 1500, 180, 1300)
N2_MOVE = 300.0
SPACING_GROWTH = 200.0
OPERATING_GROWTH = 600.0


def nozzle_rows(rev: int) -> list[tuple]:
    rows = [list(n) for n in NOZZLES]
    if rev == 2:
        rows.append(list(NEW_NOZZLE_REV2))
        for row in rows:
            if row[0] == "N2":
                row[7] += N2_MOVE
            if row[0] == "N6":
                row[3] = "CL300"
    return [tuple(r) for r in rows]


def truth(rev: int) -> dict[str, float | str]:
    data = deepcopy(BASE)
    if rev == 2:
        data["support.spacing"] += SPACING_GROWTH
        data["weights.operating"] += OPERATING_GROWTH
    for mark, _size, dn, rating, facing, service, location, pos, angle, proj in nozzle_rows(rev):
        base = f"nozzles.{mark}"
        data |= {
            f"{base}.size_dn": float(dn),
            f"{base}.rating": rating,
            f"{base}.facing": facing,
            f"{base}.service": service,
            f"{base}.location": location,
            f"{base}.elevation": float(pos),
        }
        if location == "shell":
            data[f"{base}.orientation"] = float(angle)
            data[f"{base}.projection"] = float(proj)
    return data


def _x(pos_mm: float) -> float:
    return TL_X + pos_mm * SCALE


def _half_ellipse_side(cx: float, cy: float, rx: float, ry: float, right: bool) -> list:
    sign = 1 if right else -1
    return [
        pymupdf.Point(
            cx + sign * rx * math.sin(math.pi * i / 32), cy - ry * math.cos(math.pi * i / 32)
        )
        for i in range(33)
    ]


def _centred(page: pymupdf.Page, x: float, y: float, text: str) -> None:
    _text(page, x - pymupdf.get_text_length(text, "helv", FONT) / 2, y, text)


def _draw_vessel(page: pymupdf.Page, data: dict, nozzles: list[tuple]) -> None:
    """Side elevation: shell, heads, saddles, TL marks, TL-TL dimension and nozzle stubs."""
    r_out_mm = data["shell.inner_diameter"] / 2 + data["shell.thickness"]
    r_out = r_out_mm * SCALE
    depth = (data["shell.inner_diameter"] / 4 + data["shell.thickness"]) * SCALE
    length = data["shell.tangent_length"]
    axis_y = BASE_Y - data["support.height"] * SCALE
    tl1, tl2 = _x(0), _x(length)
    shape = page.new_shape()
    shape.draw_line((tl1 - 60, BASE_Y), (tl2 + 60, BASE_Y))  # base line
    shape.draw_rect(pymupdf.Rect(tl1, axis_y - r_out, tl2, axis_y + r_out))
    shape.draw_polyline(_half_ellipse_side(tl1, axis_y, depth, r_out, right=False))
    shape.draw_polyline(_half_ellipse_side(tl2, axis_y, depth, r_out, right=True))
    dim_y = axis_y - r_out - 25
    for x in (tl1, tl2):  # tangent lines up to the dimension line
        shape.draw_line((x, axis_y + r_out), (x, dim_y - 4))
    shape.draw_line((tl1, dim_y), (tl2, dim_y))  # TL-TL dimension line
    span = 0.7 * r_out_mm
    saddle_top = BASE_Y - (data["support.height"] - math.sqrt(r_out_mm**2 - span**2)) * SCALE
    for side in (-1, 1):
        cx = _x(length / 2 + side * data["support.spacing"] / 2)
        shape.draw_rect(pymupdf.Rect(cx - 125 * SCALE, saddle_top, cx + 125 * SCALE, BASE_Y))
    for mark, _s, _dn, _r, _f, _svc, location, pos, angle, proj in nozzles:
        if location == "shell":
            y_end = axis_y - proj * SCALE * math.cos(math.radians(angle))
            shape.draw_line((_x(pos), axis_y), (_x(pos), y_end))
            _centred(page, _x(pos), y_end + (-6 if y_end < axis_y else 8), mark)
        else:
            tl = tl1 if location == "bottom_head" else tl2
            shape.draw_line((tl, axis_y), (_x(pos), axis_y))
            _centred(page, _x(pos), axis_y - 8, mark)
    shape.finish(color=(0, 0, 0), width=0.6)
    shape.commit()
    for x in (tl1, tl2):
        _centred(page, x, dim_y - 12, "TL")
    _centred(page, (tl1 + tl2) / 2, dim_y - 6, f"{length:.0f}")
    _text(page, tl1 - 60, BASE_Y + 10, "BASE")


def _draw_blocks(page: pymupdf.Page, data: dict, nozzles: list[tuple], rev: int) -> None:
    x = 640
    lines = [
        "DESIGN DATA",
        f"DESIGN PRESSURE: {data['design.pressure']} barg",
        f"DESIGN TEMPERATURE: {data['design.temperature']:.0f} °C",
        f"DESIGN CODE: {data['design.code']}",
        f"SHELL MATERIAL: {data['design.material']}",
        f"CORROSION ALLOWANCE: {data['design.corrosion_allowance']:.0f} mm",
        f"INSIDE DIAMETER: {data['shell.inner_diameter']:.0f} mm",
        "HEADS: ELLIPTICAL 2:1",
        "SUPPORT: SADDLES",
        f"AXIS ELEVATION: {data['support.height']:.0f} mm",
        f"SADDLE SPACING: {data['support.spacing']:.0f} mm",
        "",
        f"EMPTY WEIGHT: {_thousands(data['weights.empty'])} kg",
        f"OPERATING WEIGHT: {_thousands(data['weights.operating'])} kg",
        f"TEST WEIGHT: {_thousands(data['weights.test'])} kg",
    ]
    for i, line in enumerate(lines):
        _text(page, x, 60 + i * 12, line)
    headers = ["MARK", "SIZE", "RATING", "FACING", "SERVICE", "POSITION", "ORIENTATION", "PROJ"]
    widths = [40, 40, 50, 45, 110, 60, 70, 45]
    top, row_h = 270.0, 14.0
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
    for r, (mark, size, _dn, rating, facing, service, location, pos, angle, proj) in enumerate(
        nozzles, 1
    ):
        angle_text = f"{angle}°" if location == "shell" else "-"
        rating_text = rating.replace("CL", "") + "#"
        cells = [
            mark,
            size,
            rating_text,
            facing,
            service,
            f"{pos:.0f}",
            angle_text,
            f"{proj or '-'}",
        ]
        for col, cell in enumerate(cells):
            _text(page, x + sum(widths[:col]) + 3, top + (r + 0.5) * row_h, cell, 6.5)
    _text(page, 900, 760, "GENERAL ARRANGEMENT - HORIZONTAL VESSEL", 9)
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


def write_hdm(path: Path) -> None:
    data = truth(1)
    wb = Workbook()
    ws = wb.active
    ws.title = "HDM"
    rows = [
        ["HOJA DE DATOS MECÁNICOS"],
        [],
        ["Nº Equipo", TAG],
        ["Disposición", "Horizontal"],
        ["Presión de diseño", data["design.pressure"], "barg"],
        ["Temperatura de diseño", data["design.temperature"], "°C"],
        ["Código de diseño", "ASME VIII Div.1"],
        ["Material envolvente", "SA-516 Gr.70"],
        ["Sobrespesor de corrosión", data["design.corrosion_allowance"], "mm"],
        ["Diámetro interior", data["shell.inner_diameter"], "mm"],
        ["Longitud entre tangentes", data["shell.tangent_length"], "mm"],
        ["Espesor envolvente", data["shell.thickness"], "mm"],
        ["Tipo de fondos", "Semielíptico 2:1"],
        ["Tipo de soporte", "Silletas"],
        ["Altura al eje", data["support.height"], "mm"],
        ["Distancia entre silletas", data["support.spacing"], "mm"],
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


def main() -> None:
    folder = DATA_DIR / TAG
    (folder / "truth").mkdir(parents=True, exist_ok=True)
    for rev in (1, 2):
        write_ga(folder / f"GAD_{TAG}_rev{rev}.pdf", rev)
        (folder / "truth" / f"truth_rev{rev}.json").write_text(json.dumps(truth(rev), indent=2))
    write_hdm(folder / f"HDM_{TAG}.xlsx")
    reference = truth_equipment(2, truth(2))
    write_ifc(reference, build_parts(reference), folder / f"{TAG}.ifc")
    print(f"synthetic horizontal vessel written to {folder}")


if __name__ == "__main__":
    main()
