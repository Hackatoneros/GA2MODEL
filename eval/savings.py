"""The presentation's savings model, computed from what we measured and what is published.

    uv run python -m eval.bench            # 1. per-stage times -> outputs/bench/bench.json
    uv run python -m ga2model.pipeline --all --out outputs/bench/e2e
    uv run python -m eval.savings           # 2. -> outputs/bench/savings.md

Everything here is either measured on this repo (`outputs/bench/bench.json` and the published
`equipment.json`, which give the seconds per revision and the size of the review queue) or
citable, and every citable number says where it comes from:

- 2–4 h of manual modelling per equipment and revision, and 300–500 equipments with 3–5 GA
  revisions per project (`indesiahack-2026-reto-tecnicas-reunidas.pdf`, page 6, the company's
  own estimate). 300*3*2 = 1,800 h and 500*5*4 = 10,000 h: the brief's range is the same product.
- 15–25 s to verify one field against its document: the range two industry write-ups give for
  manual data entry (https://imagetotable.ai/blog/handwritten-ledger-ocr-vs-manual-data-entry
  gives 15 s per field to read, type and verify one; https://www.timecraftadvisory.com/blog/ai-reduce-manual-data-entry
  gives 20–25 s). We use 15–25 s: checking against a crop is not faster than typing it.
- 32.2 EUR per hour worked in Spain, NACE M "professional, scientific and technical activities",
  2025 (Eurostat `lc_lci_lev`, employer's total labour cost, wages plus non-wage costs):
  https://ec.europa.eu/eurostat/databrowser/view/lc_lci_lev/default/table (DOI 10.2908/LC_LCI_LEV).

The comparison is deliberately pessimistic: it charges the engineer for every flagged field as
if each one were an independent lookup, and it does not count the model the agent also builds.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

from ga2model.config import OUTPUTS_DIR
from ga2model.review import review_queue
from ga2model.schema import Equipment

BENCH_FILE = OUTPUTS_DIR / "bench" / "bench.json"
PUBLISHED_DIR = OUTPUTS_DIR / "bench" / "e2e"
REPORT_FILE = OUTPUTS_DIR / "bench" / "savings.md"
EQUIPMENT_FILE = "equipment.json"
DELTA_STAGE = "delta"

# Human baseline: the brief's own numbers (page 6).
HUMAN_HOURS_PER_REVISION = (2.0, 4.0)
EQUIPMENTS_PER_PROJECT = (300, 500)
REVISIONS_PER_EQUIPMENT = (3, 5)
# Verifying one value against its crop, seconds (see module docstring).
REVIEW_SECONDS_PER_FIELD = (15, 25)
REVIEW_SECONDS_CENTRAL = 20
# Eurostat lc_lci_lev, Spain, NACE M, 2025: EUR per hour worked, employer's total cost.
LABOUR_COST_EUR_PER_HOUR = 32.2


def revision_seconds(bench: dict) -> float:
    """Median seconds the agent spends on one equipment and revision, model excluded."""
    totals = [
        sum(seconds for stage, seconds in row["seconds"].items() if stage != DELTA_STAGE)
        for row in bench["revisions"]
    ]
    return statistics.median(totals)


def delta_seconds(bench: dict) -> float:
    """Median seconds to compare two revisions: values, drawing text, IFC and PDF report."""
    deltas = [
        row["seconds"][DELTA_STAGE] for row in bench["revisions"] if DELTA_STAGE in row["seconds"]
    ]
    return statistics.median(deltas) if deltas else 0.0


def review_fields(published: Path) -> float:
    """Median number of flagged fields per published equipment revision."""
    counts = [
        len(review_queue(Equipment.model_validate_json(path.read_text(encoding="utf-8"))))
        for path in published.glob(f"*/rev*/{EQUIPMENT_FILE}")
    ]
    if not counts:
        raise SystemExit(f"no published equipment.json under {published}: run the pipeline first")
    return statistics.median(counts)


def agent_hours(
    equipments: int,
    revisions: int,
    machine_s: float,
    delta_s: float,
    review_s: float,
) -> float:
    """One project: every equipment's revisions, plus one delta per consecutive pair."""
    per_equipment = revisions * (machine_s + review_s) + (revisions - 1) * delta_s
    return equipments * per_equipment / 3600


def _es(number: float, decimals: int = 0) -> str:
    """Spanish thousands separator in the tables the slides copy."""
    text = f"{number:,.{decimals}f}"
    return text.replace(",", "\0").replace(".", ",").replace("\0", ".")


def markdown(machine_s: float, delta_s: float, fields: float, bench: dict) -> tuple[str, dict]:
    """Tables for the slides, and the same figures as plain numbers."""
    scenarios = {
        "pesimista (25 s/campo)": REVIEW_SECONDS_PER_FIELD[1],
        "central (20 s/campo)": REVIEW_SECONDS_CENTRAL,
        "optimista (15 s/campo)": REVIEW_SECONDS_PER_FIELD[0],
    }
    lines = [
        "# Qué tiempo ahorra el agente, con las fuentes",
        "",
        f"Medido en este repo: **{machine_s:.1f} s** por equipo y revisión (mediana de "
        f"{len(bench['revisions'])} revisiones reales, reglas, sin modelo) y **{delta_s:.1f} s** "
        f"para comparar dos revisiones.",
        f"Cola de revisión humana: **{fields:.0f} campos** por equipo y revisión (mediana).",
        "",
        "## Por equipo y revisión",
        "",
        "El agente tarda segundos; la persona, lo que tarde en validar los campos marcados. "
        "Frente a las 2–4 h de modelado manual del brief:",
        "",
        "| revisión humana | agente (máquina + persona) | ahorro vs 2 h | ahorro vs 4 h |",
        "|---|---:|---:|---:|",
    ]
    for name, per_field in scenarios.items():
        agent_s = machine_s + fields * per_field
        saved = [
            f"**{100 * (1 - agent_s / 3600 / human_h):.0f}%**"
            for human_h in HUMAN_HOURS_PER_REVISION
        ]
        lines.append(
            f"| {name} | {agent_s / 60:.1f} min ({fields * per_field / 60:.0f} min de persona) | "
            f"{saved[0]} | {saved[1]} |"
        )

    lines += [
        "",
        "## Por proyecto (300–500 equipos × 3–5 revisiones, el brief p.6)",
        "",
        "| equipos | revis. | horas a mano | horas con el agente | horas ahorradas | € ahorrados |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    project = {}
    central = fields * REVIEW_SECONDS_CENTRAL
    for equipments in EQUIPMENTS_PER_PROJECT:
        for revisions in REVISIONS_PER_EQUIPMENT:
            agent_h = agent_hours(equipments, revisions, machine_s, delta_s, central)
            human_h = [equipments * revisions * hours for hours in HUMAN_HOURS_PER_REVISION]
            saved_h = [human - agent_h for human in human_h]
            saved_eur = [hours * LABOUR_COST_EUR_PER_HOUR for hours in saved_h]
            key = f"{equipments}_{revisions}"
            project[key] = {
                "human_hours": human_h,
                "agent_hours": agent_h,
                "saved_hours": saved_h,
                "saved_eur": saved_eur,
            }
            lines.append(
                f"| {equipments} | {revisions} | {_es(human_h[0])}–{_es(human_h[1])} h "
                f"| {_es(agent_h)} h | **{_es(saved_h[0])}–{_es(saved_h[1])} h** "
                f"| {_es(saved_eur[0])}–{_es(saved_eur[1])} € |"
            )
    lines += [
        "",
        f"Coste de la hora: **{_es(LABOUR_COST_EUR_PER_HOUR, 1)} €/h** (Eurostat `lc_lci_lev`, "
        "España, NACE M, 2025: coste laboral total por hora trabajada, no tarifa de venta).",
        "",
        "## Fuentes",
        "",
        "| dato | valor | de dónde |",
        "|---|---|---|",
        "| modelado manual por revisión | 2–4 h | brief TR, p.6 "
        "(`indesiahack-2026-reto-tecnicas-reunidas.pdf`) |",
        "| equipos y revisiones por proyecto | 300–500 × 3–5 | brief TR, p.6 |",
        "| trabajo transcriptivo por proyecto | 1.800–10.000 h | brief TR, p.6 "
        "(el mismo producto) |",
        "| verificar un campo | 15–25 s | imagetotable.ai/blog/handwritten-ledger-ocr-vs-"
        "manual-data-entry, timecraftadvisory.com/blog/ai-reduce-manual-data-entry |",
        "| coste de la hora | 32,2 €/h | Eurostat lc_lci_lev, DOI 10.2908/LC_LCI_LEV |",
        "",
        "## Lo que esta cuenta no dice",
        "",
        "- El baseline son 2–4 h para modelar el equipo en la herramienta de diseño. Nuestro IFC "
        "es un modelo paramétrico simplificado (envuelta, cabezas, boquillas, apoyo), no el "
        "modelo detallado del vendor: el ahorro es sobre el primer borrador, no sobre el detalle "
        "de fabricación.",
        "- Se cobra a la persona un campo marcado por cada vez, aunque varios caigan en la misma "
        "tabla del plano (cota superior del tiempo de revisión).",
        "- El agente produce un DRAFT: el ahorro supone que el ingeniero valida lo marcado, no "
        "que el resultado se publique sin mirar.",
        "",
    ]
    return "\n".join(lines), project


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="hours a project saves, from measured times")
    parser.add_argument("--bench", type=Path, default=BENCH_FILE)
    parser.add_argument("--published", type=Path, default=PUBLISHED_DIR)
    parser.add_argument("--out", type=Path, default=REPORT_FILE)
    args = parser.parse_args(argv)

    bench = json.loads(args.bench.read_text(encoding="utf-8"))
    machine_s = revision_seconds(bench)
    delta_s = delta_seconds(bench)
    fields = review_fields(args.published)
    text, project = markdown(machine_s, delta_s, fields, bench)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\nwritten: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
