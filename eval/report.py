"""The numbers for the jury, from a stored evaluation run, each in one plain sentence.

    uv run python -m eval.report [run]        # default: latest run (see eval.compare for names)

Reads `outputs/eval/runs/<run>/` (no pipeline run) and writes `jury.md` there, one section per
jury criterion: geometry (35 %), attributes and confidence (25 %), rev1 -> rev2 delta (20 %),
plus time per revision against manual modelling. Every number says what it is measured on:
the equipment with an answer key, or all TR vessels.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from eval.compare import _load, resolve_run
from ga2model.pipeline import EQUIPMENT_FILE, IFC_FILE, load_equipment
from ga2model.review import review_queue
from ga2model.schema import Value, get_value

MAIN_GEOMETRY = (
    "shell.inner_diameter",
    "shell.thickness",
    "shell.tangent_length",
    "heads.top.kind",
    "heads.bottom.kind",
    "support.kind",
    "support.height",
)
NOZZLE_GEOMETRY = ("size_dn", "elevation", "orientation", "projection")
HIGH_CONFIDENCE = 0.9
REVIEW_CONFIDENCE = 0.8
# Assumption, stated in the report: an engineer confirms or corrects one flagged value in ~20 s
# with the source crop in front of them.
REVIEW_SECONDS_PER_FIELD = 20
MANUAL_HOURS = (2, 4)  # manual modelling per GA revision (docs/BRIEFING.md)


def _pct(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.0%})" if whole else "0/0"


def _read(value: Value | None) -> bool:
    return bool(value and value.known and value.sources and value.sources[0].method != "default")


def _is_geometry(path: str) -> bool:
    if path in MAIN_GEOMETRY:
        return True
    return path.startswith("nozzles.") and path.rsplit(".", 1)[-1] in NOZZLE_GEOMETRY


def _truth_rows(report: dict) -> list[tuple[str, str, dict]]:
    return [
        (res["tag"], rev, row)
        for res in report["truth"]
        for rev, entry in res["revisions"].items()
        for row in entry.get("rows", [])
    ]


def _extracted(row: dict) -> bool:
    return not row["missing"] and row["found"] is not None and row["method"] != "default"


def geometry(report: dict, outputs: Path) -> list[str]:
    rows = [(t, r, row) for t, r, row in _truth_rows(report) if _is_geometry(row["path"])]
    stated = [x for x in rows if x[2]["expected"] is not None]
    read = [x for x in stated if _extracted(x[2])]
    exact = [x for x in read if x[2]["correct"]]
    wrong_kinds: dict[str, int] = {}
    for _, _, row in read:
        if not row["correct"]:
            kind = row["path"].rsplit(".", 1)[-1]
            wrong_kinds[kind] = wrong_kinds.get(kind, 0) + 1
    truth_tags = sorted({t for t, _, _ in rows})
    lines = ["## Geometría (35 %)", ""]
    if rows:
        lines += [
            f"**En {', '.join(truth_tags)}** (equipo con respuestas leídas de los planos):",
            f"- Medidas geométricas leídas de los documentos: {_pct(len(read), len(stated))}.",
            f"- De las leídas, exactas (±1 mm o 0,2 %): {_pct(len(exact), len(read))}.",
        ]
        if wrong_kinds:
            detail = ", ".join(f"{n} {kind}" for kind, n in sorted(wrong_kinds.items()))
            lines.append(f"- Las que no son exactas: {detail}.")
    revisions = sorted(p.parent for p in outputs.glob(f"*/*/{EQUIPMENT_FILE}"))
    with_ifc = [d for d in revisions if (d / IFC_FILE).exists()]
    main_read = main_total = nozzles = placed = 0
    for out_dir in revisions:
        eq = load_equipment(out_dir)
        main_read += sum(_read(get_value(eq, p)) for p in MAIN_GEOMETRY)
        main_total += len(MAIN_GEOMETRY)
        nozzles += len(eq.nozzles)
        placed += sum(_read(n.elevation) for n in eq.nozzles)
    missing_ifc = sorted({d.parent.name for d in revisions if d not in with_ifc})
    lines += [
        "",
        f"**En los {len({d.parent.name for d in revisions})} equipos TR ({len(revisions)} "
        "revisiones), sin respuestas:**",
        f"- Dimensiones principales leídas (diámetro, espesor, TL-TL, tapas, soporte): "
        f"{_pct(main_read, main_total)}.",
        f"- Boquillas encontradas: {nozzles}; con su elevación leída: {_pct(placed, nozzles)}.",
        f"- Modelo IFC generado: {_pct(len(with_ifc), len(revisions))}"
        + (f"; sin modelo: {', '.join(missing_ifc)}." if missing_ifc else "."),
    ]
    for res in report["truth"]:
        for rev, entry in res["revisions"].items():
            geo = entry.get("geometry")
            if geo and "error" not in geo:
                elev = geo.get("nozzle_elevation_error_mm") or {}
                lines.append(
                    f"- Frente al IFC de TR ({res['tag']} {rev}): altura total "
                    f"{geo.get('height_error_pct')} % de error, diámetro "
                    f"{geo.get('shell_diameter_error_pct')} %, elevación de boquillas "
                    f"{elev.get('median')} mm de error mediano."
                )
    return lines


def attributes(report: dict) -> list[str]:
    rows = [row for _, _, row in _truth_rows(report)]
    read = [r for r in rows if _extracted(r)]
    high = [r for r in read if r["confidence"] >= HIGH_CONFIDENCE]
    low = [r for r in read if r["confidence"] < REVIEW_CONFIDENCE]
    invented = [r for r in rows if r["spurious"]]
    return [
        "## Atributos y confianza (25 %)",
        "",
        f"- Valores leídos que son correctos: {_pct(sum(r['correct'] for r in read), len(read))}"
        f" (de {len(rows)} campos con respuesta; {len(rows) - len(read)} no se leen y quedan "
        "marcados para revisión).",
        f"- Cuando el sistema está seguro (confianza >= {HIGH_CONFIDENCE}): "
        f"{_pct(sum(r['correct'] for r in high), len(high))} correctos.",
        f"- Lo que manda a revisión (confianza < {REVIEW_CONFIDENCE}): "
        f"{_pct(sum(r['correct'] for r in low), len(low))} correctos: la revisión se concentra "
        "donde hay dudas.",
        f"- Valores inventados (el documento no los da): {len(invented)}.",
    ]


def delta(report: dict) -> list[str]:
    lines = ["## Cambios entre revisiones (20 %)", ""]
    for res in report["truth"]:
        for key, d in res.items():
            if key.startswith("delta_") and d.get("recall") is not None:
                lines.append(
                    f"- {res['tag']} {key.removeprefix('delta_').replace('_', ' -> ')}: "
                    f"detectamos {d['recall']:.0%} de los cambios reales; de lo que marcamos como "
                    f"cambio, {d['precision']:.0%} es real."
                )
    lines.append(
        "- Límite conocido (#62): un valor que aparece por primera vez en rev2 (p. ej. las "
        "orientaciones) no se informa como cambio."
    )
    return lines


def timing(report: dict, outputs: Path) -> list[str]:
    revisions = sorted(p.parent for p in outputs.glob(f"*/*/{EQUIPMENT_FILE}"))
    if not revisions:
        return []
    seconds = report["meta"]["seconds"] / len(revisions)
    flagged = sum(len(review_queue(load_equipment(d))) for d in revisions) / len(revisions)
    review_min = flagged * REVIEW_SECONDS_PER_FIELD / 60
    low, high = MANUAL_HOURS
    return [
        "## Tiempo",
        "",
        f"- Proceso automático: {seconds:.0f} s por revisión (media en {len(revisions)} "
        "revisiones, incluye validar el IFC y puntuar).",
        f"- Revisión del ingeniero: {flagged:.0f} valores marcados por revisión × "
        f"~{REVIEW_SECONDS_PER_FIELD} s = ~{review_min:.0f} min (supuesto).",
        f"- Total: ~{review_min + seconds / 60:.0f} min por revisión frente a {low}–{high} h de "
        "modelado manual.",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="jury numbers from an evaluation run")
    parser.add_argument("run", nargs="?", default="latest")
    args = parser.parse_args(argv)
    run = resolve_run(args.run)
    report, outputs = _load(run), run / "outputs"
    meta = report["meta"]
    lines = [
        f"# Números para el jurado: {run.name}",
        "",
        f"Commit {meta['git_sha']}{' (con cambios sin commitear)' if meta['dirty'] else ''}, "
        f"lector `{meta['reader']}`. Respuestas: `data/tr_truth/` (leídas de los planos por el "
        "equipo, sin revisar por TR).",
        "",
        *geometry(report, outputs),
        "",
        *attributes(report),
        "",
        *delta(report),
        "",
        *timing(report, outputs),
    ]
    text = "\n".join(lines) + "\n"
    (run / "jury.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
