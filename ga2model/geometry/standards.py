"""Nozzle hardware from its specification: ASME B16.5 / B16.47 flanges, B36.10 pipe.

A nozzle schedule row (`8" WN RF #300 Sch 80`) defines the nozzle completely; the dimensions
come from the standards. Values are the nominal ones of the tables (mm), enough for a model at
LOD 300: flange outside diameter and thickness, weld-neck hub, raised face, pipe outside
diameter and wall. Sizes or classes outside the tables use the nearest one and say so in a note,
so the engineer sees which nozzles are approximated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ga2model.extract.units import NPS_TO_DN

DN_TO_NPS = {dn: nps for nps, dn in NPS_TO_DN.items()}

# B36.10 outside diameter by NPS (inch).
PIPE_OD = {
    0.5: 21.3, 0.75: 26.7, 1: 33.4, 1.25: 42.2, 1.5: 48.3, 2: 60.3, 2.5: 73.0, 3: 88.9,
    3.5: 101.6, 4: 114.3, 5: 141.3, 6: 168.3, 8: 219.1, 10: 273.0, 12: 323.8, 14: 355.6,
    16: 406.4, 18: 457.0, 20: 508.0, 22: 559.0, 24: 610.0, 26: 660.0, 28: 711.0, 30: 762.0,
    32: 813.0, 34: 864.0, 36: 914.0, 40: 1016.0, 42: 1067.0, 48: 1219.0, 56: 1422.0, 60: 1524.0,
}  # fmt: skip

# B36.10 wall thickness (mm) by NPS: (STD, XS, 40, 80, 160, XXS); None where not defined.
PIPE_WALL = {
    0.5: (2.77, 3.73, 2.77, 3.73, 4.78, 7.47),
    0.75: (2.87, 3.91, 2.87, 3.91, 5.56, 7.82),
    1: (3.38, 4.55, 3.38, 4.55, 6.35, 9.09),
    1.25: (3.56, 4.85, 3.56, 4.85, 6.35, 9.70),
    1.5: (3.68, 5.08, 3.68, 5.08, 7.14, 10.15),
    2: (3.91, 5.54, 3.91, 5.54, 8.74, 11.07),
    2.5: (5.16, 7.01, 5.16, 7.01, 9.53, 14.02),
    3: (5.49, 7.62, 5.49, 7.62, 11.13, 15.24),
    3.5: (5.74, 8.08, 5.74, 8.08, None, None),
    4: (6.02, 8.56, 6.02, 8.56, 13.49, 17.12),
    5: (6.55, 9.53, 6.55, 9.53, 15.88, 19.05),
    6: (7.11, 10.97, 7.11, 10.97, 18.26, 21.95),
    8: (8.18, 12.70, 8.18, 12.70, 23.01, 22.23),
    10: (9.27, 12.70, 9.27, 15.09, 28.58, 25.40),
    12: (9.53, 12.70, 10.31, 17.48, 33.32, 25.40),
    14: (9.53, 12.70, 11.13, 19.05, 35.71, None),
    16: (9.53, 12.70, 12.70, 21.44, 40.49, None),
    18: (9.53, 12.70, 14.27, 23.83, 45.24, None),
    20: (9.53, 12.70, 15.09, 26.19, 50.01, None),
    24: (9.53, 12.70, 17.48, 30.96, 59.54, None),
}
WALL_COLUMNS = ("STD", "XS", "SCH40", "SCH80", "SCH160", "XXS")
# Schedules defined only from some size up (B36.10): NPS -> wall, mm.
PARTIAL_SCHEDULES = {
    "SCH60": {8: 10.31, 10: 12.70, 12: 14.27, 14: 15.09, 16: 16.66, 18: 19.05, 20: 20.62,
              24: 24.61},
    "SCH120": {4: 11.13, 5: 12.70, 6: 14.27, 8: 18.26, 10: 21.44, 12: 25.40, 14: 27.79,
               16: 30.96, 18: 34.93, 20: 38.10, 24: 46.02},
}  # fmt: skip
LARGE_PIPE_WALL = {"STD": 9.53, "XS": 12.70}  # NPS 26 and up

# B16.5 raised face diameter by NPS, the same for every class.
RAISED_FACE = {
    0.5: 34.9, 0.75: 42.9, 1: 50.8, 1.25: 63.5, 1.5: 73.0, 2: 92.1, 2.5: 104.8, 3: 127.0,
    3.5: 139.7, 4: 157.2, 5: 185.7, 6: 215.9, 8: 269.9, 10: 323.8, 12: 381.0, 14: 412.8,
    16: 469.9, 18: 533.4, 20: 584.2, 24: 692.2,
}  # fmt: skip
RAISED_FACE_HEIGHT = {150: 1.6, 300: 1.6}  # class 400 and up: 6.4 mm
HIGH_CLASS_FACE_HEIGHT = 6.4

# B16.5 weld-neck flanges: class -> NPS -> (outside diameter, thickness, length through hub Y,
# hub diameter at the base X), mm.
B16_5 = {
    150: {
        0.5: (90, 9.6, 46, 30), 0.75: (100, 11.2, 51, 38), 1: (110, 12.7, 54, 49),
        1.25: (115, 14.3, 56, 59), 1.5: (125, 15.9, 60, 65), 2: (150, 17.5, 62, 78),
        2.5: (180, 20.7, 68, 90), 3: (190, 22.3, 68, 108), 3.5: (215, 22.3, 70, 122),
        4: (230, 22.3, 75, 135), 5: (255, 22.3, 87, 164), 6: (280, 23.9, 87, 192),
        8: (345, 27.0, 100, 246), 10: (405, 28.6, 100, 305), 12: (485, 30.2, 113, 365),
        14: (535, 33.4, 125, 400), 16: (595, 35.0, 125, 457), 18: (635, 38.1, 138, 505),
        20: (700, 41.3, 143, 559), 24: (815, 46.1, 151, 663),
    },
    300: {
        0.5: (95, 12.7, 51, 38), 0.75: (115, 14.3, 56, 48), 1: (125, 15.9, 60, 54),
        1.25: (135, 17.5, 64, 64), 1.5: (155, 19.1, 67, 70), 2: (165, 20.7, 68, 84),
        2.5: (190, 23.9, 75, 100), 3: (210, 27.0, 78, 117), 3.5: (230, 28.6, 79, 133),
        4: (255, 30.2, 84, 146), 5: (280, 33.4, 97, 178), 6: (320, 35.0, 97, 206),
        8: (380, 39.7, 110, 260), 10: (445, 46.1, 116, 321), 12: (520, 49.3, 129, 375),
        14: (585, 52.4, 141, 425), 16: (650, 55.6, 144, 483), 18: (710, 58.8, 157, 533),
        20: (775, 62.0, 160, 587), 24: (915, 68.3, 167, 702),
    },
    600: {
        0.5: (95, 14.3, 52, 38), 0.75: (115, 15.9, 57, 48), 1: (125, 17.5, 62, 54),
        1.25: (135, 20.7, 67, 64), 1.5: (155, 22.3, 70, 70), 2: (165, 25.4, 73, 84),
        2.5: (190, 28.6, 79, 100), 3: (210, 31.8, 83, 117), 3.5: (230, 35.0, 86, 133),
        4: (275, 38.1, 102, 152), 5: (330, 44.5, 114, 189), 6: (355, 47.7, 117, 222),
        8: (420, 55.6, 133, 273), 10: (510, 63.5, 152, 343), 12: (560, 66.7, 156, 400),
        14: (605, 69.9, 165, 432), 16: (685, 76.2, 178, 495), 18: (745, 82.6, 184, 546),
        20: (815, 88.9, 190, 610), 24: (940, 101.6, 203, 718),
    },
    900: {
        0.5: (120, 22.3, 60, 38), 0.75: (130, 25.4, 70, 44), 1: (150, 28.6, 73, 52),
        1.25: (160, 28.6, 73, 64), 1.5: (180, 31.8, 83, 70), 2: (215, 38.1, 102, 105),
        2.5: (245, 41.3, 105, 124), 3: (240, 38.1, 102, 127), 4: (290, 44.5, 114, 159),
        5: (350, 50.8, 127, 190), 6: (380, 55.6, 140, 235), 8: (470, 63.5, 162, 298),
        10: (545, 69.9, 184, 368), 12: (610, 79.4, 200, 419), 14: (640, 85.8, 213, 451),
        16: (705, 88.9, 216, 508), 18: (785, 101.6, 229, 565), 20: (855, 108.0, 248, 622),
        24: (1040, 139.7, 292, 749),
    },
    1500: {
        0.5: (120, 22.3, 60, 38), 0.75: (130, 25.4, 70, 44), 1: (150, 28.6, 73, 52),
        1.25: (160, 28.6, 73, 64), 1.5: (180, 31.8, 83, 70), 2: (215, 38.1, 102, 105),
        2.5: (245, 41.3, 105, 124), 3: (265, 47.7, 117, 133), 4: (310, 54.0, 124, 162),
        5: (375, 73.1, 155, 197), 6: (395, 82.6, 171, 229), 8: (485, 92.1, 213, 292),
        10: (585, 108.0, 254, 368), 12: (675, 123.9, 283, 451), 14: (750, 133.4, 298, 495),
        16: (825, 146.1, 311, 552), 18: (915, 162.0, 327, 597), 20: (985, 177.8, 356, 641),
        24: (1170, 203.2, 406, 762),
    },
    2500: {
        0.5: (135, 30.2, 73, 43), 0.75: (140, 31.8, 79, 51), 1: (160, 35.0, 89, 57),
        1.25: (185, 38.1, 95, 73), 1.5: (205, 44.5, 111, 79), 2: (235, 50.9, 127, 95),
        2.5: (265, 57.2, 143, 114), 3: (305, 66.7, 168, 133), 4: (355, 76.2, 190, 165),
        5: (420, 92.1, 229, 203), 6: (485, 108.0, 273, 235), 8: (550, 127.0, 318, 305),
        10: (675, 165.1, 419, 375), 12: (760, 184.2, 464, 441),
    },
}  # fmt: skip

# B16.47 Series A (MSS SP-44) weld-neck flanges, NPS 26-36: (outside diameter, thickness, Y).
B16_47A = {
    150: {26: (870, 68.3, 119), 28: (925, 71.4, 124), 30: (985, 74.7, 135),
          32: (1060, 81.0, 143), 34: (1110, 82.6, 148), 36: (1170, 90.5, 156)},
    300: {26: (970, 79.4, 183), 28: (1035, 85.9, 195), 30: (1090, 92.1, 206),
          32: (1150, 98.5, 214), 34: (1205, 101.6, 221), 36: (1270, 106.4, 230)},
    600: {26: (1015, 108.0, 222), 28: (1075, 111.3, 235), 30: (1130, 114.3, 248),
          32: (1195, 117.5, 260), 34: (1245, 120.7, 270), 36: (1315, 124.0, 283)},
}  # fmt: skip
# B16.47 Series B (API 605) weld-neck flanges, NPS 26-36: (outside diameter, thickness, length
# through hub Y, hub diameter at the base, raised face diameter). Thickness and Y as tabulated,
# raised face included (1.6 mm at class 150/300, 6.4 mm at 600).
B16_47B = {
    150: {26: (785, 41.4, 88.6, 684, 711), 28: (835, 44.6, 95.6, 735, 762),
          30: (885, 44.6, 99.6, 787, 813), 32: (940, 46.2, 107.6, 840, 864),
          34: (1005, 49.3, 110.6, 892, 921), 36: (1055, 52.5, 117.6, 945, 972)},
    300: {26: (865, 89.0, 169.6, 702, 737), 28: (920, 89.0, 149.6, 756, 787),
          30: (990, 93.7, 157.6, 813, 845), 32: (1055, 103.2, 168.6, 864, 902),
          34: (1110, 103.2, 172.6, 918, 953), 36: (1170, 103.2, 180.6, 965, 1010)},
    600: {26: (890, 117.6, 187.4, 698, 727), 28: (950, 122.3, 196.4, 752, 784),
          30: (1020, 131.9, 211.4, 806, 841), 32: (1085, 136.6, 222.4, 860, 895),
          34: (1160, 147.7, 239.4, 914, 953), 36: (1215, 152.5, 249.4, 968, 1010)},
}  # fmt: skip
SERIES_B = "ASME B16.47B"
LARGE_FACE_RATIO = 0.82  # raised face diameter / flange OD, B16.47 Series A sizes
LARGE_HUB_RATIO = 1.08  # hub base diameter / pipe OD, B16.47 Series A sizes

# PN ratings (EN 1092-1) mapped to the B16.5 class closest in pressure capacity.
PN_TO_CLASS = {6: 150, 10: 150, 16: 150, 25: 300, 40: 300, 63: 600, 100: 600, 160: 900}
CLASSES = tuple(B16_5)
DEFAULT_CLASS = 150


@dataclass(frozen=True)
class Flange:
    outside_diameter: float
    thickness: float
    hub_length: float  # length through hub minus the flange thickness (weld neck)
    hub_diameter: float
    face_diameter: float
    face_height: float
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Pipe:
    outside_diameter: float
    wall: float
    notes: tuple[str, ...] = ()


def nps_of(dn: float) -> float:
    """Nominal pipe size (inch) of a DN; sizes off the table take the nearest one."""
    return DN_TO_NPS.get(int(dn), min(PIPE_OD, key=lambda nps: abs(NPS_TO_DN.get(nps, 0) - dn)))


def class_of(rating: str | None) -> tuple[int, list[str]]:
    """B16.5 pressure class of a rating (`CL300`, `PN40`); unknown ratings use class 150."""
    text = (rating or "").upper()
    if match := re.fullmatch(r"CL(\d+)", text):
        value = int(match.group(1))
        if value in CLASSES:
            return value, []
        nearest = min((c for c in CLASSES if c >= value), default=CLASSES[-1])
        return nearest, [f"class {value} drawn as class {nearest}"]
    if match := re.fullmatch(r"PN(\d+)", text):
        value = int(match.group(1))
        nearest = PN_TO_CLASS.get(value, min(PN_TO_CLASS.values(), key=lambda c: abs(c - value)))
        return nearest, [f"PN{value} drawn as class {nearest} (B16.5)"]
    note = f"rating {text} not understood" if text else "rating unknown"
    return DEFAULT_CLASS, [f"{note}: drawn as class {DEFAULT_CLASS}"]


def _pipe_od(nps: float) -> float:
    return PIPE_OD[min(PIPE_OD, key=lambda n: abs(n - nps))]


def _beyond(nps: float, size: float, series: str, pressure_class: int, notes: list[str]) -> float:
    """Scale for a size past the largest one tabulated: the flange grows with its pipe, from
    the largest size (never a 36" flange on a 48" pipe). 1.0 inside the table."""
    if nps <= size:
        return 1.0
    notes.append(f'{nps:g}" class {pressure_class} scaled from B16.47{series} {size:g}"')
    return _pipe_od(nps) / _pipe_od(size)


def _series_b(nps: float, pressure_class: int, face_height: float, notes: list[str]) -> Flange:
    table = B16_47B.get(pressure_class) or B16_47B[max(B16_47B)]
    size = min(table, key=lambda n: abs(n - nps))
    scale = _beyond(nps, size, "B", pressure_class, notes)
    if scale == 1.0 and (size != nps or pressure_class not in B16_47B):
        notes.append(f'{nps:g}" class {pressure_class} drawn from B16.47B {size:g}"')
    od, thickness, hub_y, hub_x, face = (v * scale for v in table[size])
    return Flange(od, thickness, hub_y - thickness, hub_x, face, face_height, tuple(notes))


def flange(dn: float, rating: str | None, standard: str | None = None) -> Flange:
    """Weld-neck flange of a size and rating; above NPS 24 the B16.47 series the schedule
    names (Series A when it names none)."""
    nps = nps_of(dn)
    pressure_class, notes = class_of(rating)
    face_height = RAISED_FACE_HEIGHT.get(pressure_class, HIGH_CLASS_FACE_HEIGHT)
    pipe_od = _pipe_od(nps)
    if nps > max(B16_5[pressure_class]):
        if standard == SERIES_B:
            return _series_b(nps, pressure_class, face_height, notes)
        table = B16_47A.get(pressure_class) or B16_47A[max(B16_47A)]
        size = min(table, key=lambda n: abs(n - nps))
        scale = _beyond(nps, size, "A", pressure_class, notes)
        od, thickness, hub_y = (v * scale for v in table[size])
        if scale == 1.0 and (size != nps or pressure_class not in B16_47A):
            notes.append(f'{nps:g}" class {pressure_class} drawn from B16.47A {size:g}"')
        return Flange(
            od, thickness, hub_y - thickness, pipe_od * LARGE_HUB_RATIO,
            od * LARGE_FACE_RATIO, face_height, tuple(notes),
        )  # fmt: skip
    table = B16_5[pressure_class]
    size = nps if nps in table else min(table, key=lambda n: abs(n - nps))
    if size != nps:
        notes.append(f'{nps:g}" drawn with the class {pressure_class} {size:g}" flange')
    od, thickness, hub_y, hub_x = table[size]
    face = RAISED_FACE.get(size, od * LARGE_FACE_RATIO)
    return Flange(od, thickness, hub_y - thickness, hub_x, face, face_height, tuple(notes))


def schedule_wall(nps: float, schedule: str) -> float | None:
    if nps in PIPE_WALL and schedule in WALL_COLUMNS:
        return PIPE_WALL[nps][WALL_COLUMNS.index(schedule)]
    if schedule in PARTIAL_SCHEDULES:
        return PARTIAL_SCHEDULES[schedule].get(nps)
    if nps > max(PIPE_WALL):
        return LARGE_PIPE_WALL.get(schedule)
    return None


def pipe(dn: float, schedule: str | None = None, wall: float | None = None) -> Pipe:
    """Neck pipe: a stated wall thickness wins, then the schedule, else standard weight."""
    nps = nps_of(dn)
    od = PIPE_OD[min(PIPE_OD, key=lambda n: abs(n - nps))]
    if wall:
        return Pipe(od, min(wall, od / 2 - 1))
    if schedule and (thickness := schedule_wall(nps, schedule)):
        return Pipe(od, thickness)
    standard = schedule_wall(nps, "STD") or od * 0.05
    note = f"schedule {schedule} not tabulated: standard wall" if schedule else ""
    return Pipe(od, standard, (note,) if note else ())
