"""Time every stage of the pipeline on the real drawings, for the pitch.

    uv run python -m eval.bench                       # data/tr, rules only (free, ~3 min)
    uv run python -m eval.bench --reader rules+local   # adds the vision model calls
    uv run python -m eval.bench --e2e                  # plus the CLI wall clock per TAG

Writes `outputs/bench/bench.json` (every measurement) and `outputs/bench/bench.md` (the tables
in the presentation). Stage names match the pipeline steps: ingest, classify, extract, hdm,
vesor, assemble, geometry, ifc, delta. Nothing here changes what the pipeline does: the same
functions, called in the same order, with a `perf_counter` around each one.
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ga2model.config import DATA_DIR, OUTPUTS_DIR
from ga2model.delta import compare, page_text_diff, to_markdown, write_report
from ga2model.extract.candidates import Candidate
from ga2model.extract.classify import classification_candidates, classify
from ga2model.extract.ga import read_pages, tag_from_filename, tag_type_candidates
from ga2model.extract.hdm import read_hdm
from ga2model.extract.mechanical import read_package
from ga2model.extract.reconcile import assemble
from ga2model.extract.vesor import read_vesor
from ga2model.geometry import build_parts
from ga2model.ifc import validate_ifc, write_delta_ifc, write_ifc
from ga2model.ingest import TagDocuments, discover, load_pages
from ga2model.schema import DocumentRef, iter_values

OUT_DIR = OUTPUTS_DIR / "bench"
STAGES = (
    "ingest",
    "classify",
    "extract",
    "hdm",
    "vesor",
    "assemble",
    "geometry",
    "ifc",
    "delta",
)


class Clock:
    """One stage: `with clock("ingest"):` adds its seconds to the running record."""

    def __init__(self) -> None:
        self.seconds: dict[str, float] = defaultdict(float)
        self.marks: dict[str, int] = defaultdict(int)

    def __call__(self, stage: str):
        clock = self

        class _Span:
            def __enter__(self):
                self.start = time.perf_counter()

            def __exit__(self, *_):
                clock.seconds[stage] += time.perf_counter() - self.start
                clock.marks[stage] += 1

        return _Span()


@dataclass
class Revision:
    tag: str
    rev: str
    kind: str
    seconds: dict[str, float] = field(default_factory=dict)
    pages: dict[str, int] = field(default_factory=dict)
    nozzles: int = 0
    values: int = 0
    calls: int = 0
    to_review: int = 0
    ifc_issues: int = 0

    @property
    def total(self) -> float:
        """The revision alone: the delta is a pair and is reported apart."""
        return sum(seconds for stage, seconds in self.seconds.items() if stage != "delta")


def _count_values(eq) -> int:
    """Every `Value` of the contract, counted the way the review queue keys them."""
    return sum(1 for _ in iter_values(eq))


def bench_revision(docs: TagDocuments, rev: str, reader: str) -> Revision:
    clock = Clock()
    ga_path = docs.ga[rev]
    record = Revision(docs.tag, rev, docs.tag)
    with clock("ingest"):
        ga_pages = load_pages(ga_path)
    record.pages[ga_path.name] = len(ga_pages)
    with clock("classify"):
        kind = classify(docs.tag, ga_path, ga_pages)
    record.kind = kind.value if hasattr(kind, "value") else str(kind)
    candidates: list[Candidate] = []
    with clock("extract"):
        candidates += [
            tag_from_filename(ga_path, docs.tag),
            *classification_candidates(kind, ga_path),
            *tag_type_candidates(ga_path, docs.tag),
            *read_pages(ga_pages),
        ]
        if kind.mechanical:
            candidates += read_package(ga_pages)
    documents = [DocumentRef(kind="GA", name=ga_path.name, pages=len(ga_pages))]
    hdm = docs.hdm_for(rev)
    if hdm:
        with clock("hdm"):
            candidates += read_hdm(hdm)
        documents.append(DocumentRef(kind="HDM", name=hdm.name))
    if docs.vesor:
        with clock("vesor"):
            vesor_pages = load_pages(docs.vesor)
            candidates += read_vesor(vesor_pages)
        record.pages[docs.vesor.name] = len(vesor_pages)
        documents.append(DocumentRef(kind="VESOR", name=docs.vesor.name, pages=len(vesor_pages)))
    with clock("assemble"):
        eq = assemble(docs.tag, rev, candidates, documents)
    if reader in ("rules+local", "rules+words"):
        from ga2model.extract.readers import local_vlm

        calls = {"n": 0, "cached": 0}
        ask = local_vlm._ask

        def timed_ask(*args, **kwargs):
            start = time.perf_counter()
            answer = ask(*args, **kwargs)
            clock.seconds["vlm_call"] += time.perf_counter() - start
            calls["n"] += 1
            return answer

        local_vlm._ask = timed_ask
        with clock("vlm"):
            model = local_vlm.served_model()
            extra = local_vlm.read_gaps(ga_pages, eq, model)
        local_vlm._ask = ask
        record.calls = calls["n"]
        candidates += extra
        with clock("assemble"):
            eq = assemble(docs.tag, rev, candidates, documents)
    record.values = _count_values(eq)
    record.nozzles = len(eq.nozzles)
    out = OUT_DIR / docs.tag / rev
    out.mkdir(parents=True, exist_ok=True)
    with clock("geometry"):
        parts = build_parts(eq)
    (out / "equipment.json").write_text(eq.model_dump_json(indent=2), encoding="utf-8")
    with clock("ifc"):
        write_ifc(eq, parts, out / "model.ifc")
        record.ifc_issues = len(validate_ifc(out / "model.ifc"))
    record.seconds = dict(clock.seconds)
    return record, eq


def bench_delta(docs: TagDocuments, old: str, new: str) -> float:
    """`write_delta`'s work: compare, page-text diff, markdown, report, delta IFC."""
    clock = Clock()
    tag_dir = OUT_DIR / docs.tag
    with clock("delta"):
        old_eq = _load(tag_dir / old)
        new_eq = _load(tag_dir / new)
        delta = compare(old_eq, new_eq)
        changes, _notes = page_text_diff(load_pages(docs.ga[old]), load_pages(docs.ga[new]))
        delta.text_changes = changes
        stem = tag_dir / f"delta_{old}_{new}"
        stem.with_suffix(".json").write_text(delta.model_dump_json(indent=2), encoding="utf-8")
        stem.with_suffix(".md").write_text(to_markdown(delta), encoding="utf-8")
        write_report(delta, old_eq, new_eq, (None, None), tag_dir)
        try:
            parts = build_parts(new_eq)
        except ValueError:
            return clock.seconds["delta"]
        write_delta_ifc(new_eq, parts, delta, stem.with_suffix(".ifc"))
    return clock.seconds["delta"]


def _load(directory: Path):
    from ga2model.schema import Equipment

    return Equipment.model_validate_json((directory / "equipment.json").read_text(encoding="utf-8"))


def e2e(tag: str, reader: str, repeat: int) -> list[float]:
    """Wall clock of the real entry point for one TAG, in a fresh interpreter."""
    times = []
    for _ in range(repeat):
        start = time.perf_counter()
        subprocess.run(
            [
                sys.executable,
                "-m",
                "ga2model.pipeline",
                "--tag",
                tag,
                "--reader",
                reader,
                "--out",
                str(OUT_DIR / "e2e"),
            ],
            check=True,
            capture_output=True,
            env={**os.environ, "GA2MODEL_OUTPUTS": str(OUT_DIR / "e2e")},
        )
        times.append(time.perf_counter() - start)
    return times


def read_seconds() -> float:
    """Import cost of the entry point: what the user waits before any work starts."""
    start = time.perf_counter()
    subprocess.run([sys.executable, "-c", "import ga2model.pipeline"], check=True)
    return time.perf_counter() - start


def markdown(records: list[dict], e2e_by_tag: dict, import_s: float) -> str:
    lines = [
        "# Benchmarks del pipeline",
        "",
        f"Generado por `eval/bench.py` el {time.strftime('%Y-%m-%d %H:%M')} "
        f"(Python {sys.version.split()[0]}, {os.cpu_count()} vCPU).",
        "",
        f"Arranque del intérprete + import del entry point: **{import_s:.2f} s**.",
        "",
        "## Segundos por etapa y revisión",
        "",
        "| TAG | rev | páginas GA | valores | boquillas | " + " | ".join(STAGES) + " | total |",
        "|---" * (len(STAGES) + 6) + "|",
    ]

    def revision_total(row: dict) -> float:
        return sum(seconds for stage, seconds in row["seconds"].items() if stage != "delta")

    for row in records:
        cells = [
            row["tag"],
            row["rev"],
            str(row["pages"][next(iter(row["pages"]))]) if row["pages"] else "0",
            str(row["values"]),
            str(row["nozzles"]),
            *[f"{row['seconds'].get(s, 0):.2f}" if row["seconds"].get(s) else "·" for s in STAGES],
            f"**{revision_total(row):.2f}**",
        ]
        lines.append("| " + " | ".join(cells) + " |")
    totals = defaultdict(float)
    for row in records:
        for stage, seconds in row["seconds"].items():
            totals[stage] += seconds
    lines += [
        "",
        "## Reparto del tiempo (todas las revisiones)",
        "",
        "| etapa | s totales | % |",
        "|---|---:|---:|",
    ]
    grand = sum(totals.values())
    for stage in sorted(totals, key=lambda s: -totals[s]):
        lines.append(f"| {stage} | {totals[stage]:.2f} | {100 * totals[stage] / grand:.0f}% |")
    lines.append(f"| **total** | **{grand:.2f}** | 100% |")
    if e2e_by_tag:
        lines += ["", "## De punta a punta (CLI, intérprete nuevo)", ""]
        lines += ["| TAG | s |", "|---|---:|"]
        for tag, times in e2e_by_tag.items():
            lines.append(f"| {tag} | {', '.join(f'{t:.1f}' for t in times)} |")
    lines += [
        "",
        "Etapas: `ingest` lee el PDF (texto, segmentos, círculos), `extract` aplica las reglas, "
        "`hdm`/`vesor` leen los otros documentos, `assemble` cruza lecturas y calcula confianza, "
        "`geometry` construye las piezas paramétricas, `ifc` escribe y valida el IFC4, "
        "`delta` compara dos revisiones y escribe el informe en PDF.",
        "",
    ]
    return "\n".join(lines)


def vlm_probe(tag: str, data: Path, wanted: int) -> list[float]:
    """Seconds per vision-model call, asked of tiles the disk cache has not seen yet.

    The endpoint rate-limits (HTTP 429), so this asks only `wanted` tiles, one at a time.
    """
    from ga2model.extract.readers import local_vlm

    docs = discover(data)[tag]
    ga = docs.ga[docs.revisions[0]]
    pages = load_pages(ga)
    candidates = [tag_from_filename(ga, tag), *read_pages(pages)]
    eq = assemble(tag, docs.revisions[0], candidates, [DocumentRef(kind="GA", name=ga.name)])
    model = local_vlm.served_model()
    gaps = [path for path in local_vlm.gaps(eq) if path not in local_vlm.KEY_FIELDS]
    paths = [*local_vlm.KEY_FIELDS, *gaps]
    prompt, schema = local_vlm._prompt(paths, True), local_vlm._schema(paths)
    page = pages[0]
    times: list[float] = []
    for tile in local_vlm.tiles(page)[:wanted]:
        start = time.perf_counter()
        local_vlm._ask(page, tile, prompt, schema, model)
        times.append(time.perf_counter() - start)
    return times


def main(argv: list[str] | None = None) -> int:
    global OUT_DIR
    parser = argparse.ArgumentParser(description="benchmark every pipeline stage")
    parser.add_argument("--data", type=Path, default=DATA_DIR / "tr")
    parser.add_argument("--tag", action="append", help="only these TAGs (default: all)")
    parser.add_argument("--reader", default="rules")
    parser.add_argument("--out", type=Path, default=OUT_DIR, help="where the artefacts go")
    parser.add_argument("--e2e", action="store_true", help="also time the CLI per TAG")
    parser.add_argument(
        "--report-only", action="store_true", help="rebuild bench.md from the last bench.json"
    )
    parser.add_argument("--vlm-probe", action="store_true", help="time single vision-model calls")
    parser.add_argument("--tiles", type=int, default=2, help="calls in a --vlm-probe")
    parser.add_argument("--e2e-repeat", type=int, default=1)
    args = parser.parse_args(argv)
    OUT_DIR = args.out

    if args.vlm_probe:
        for tag in args.tag or ["BF-C-0008"]:
            times = vlm_probe(tag, args.data, args.tiles)
            print(f"{tag}: " + ", ".join(f"{t:.1f} s" for t in times))
        return 0

    if args.report_only:
        payload = json.loads((OUT_DIR / "bench.json").read_text(encoding="utf-8"))
        report = markdown(payload["revisions"], payload["e2e"], payload["import_s"])
        (OUT_DIR / "bench.md").write_text(report, encoding="utf-8")
        print(OUT_DIR / "bench.md")
        return 0

    tags = discover(args.data)
    selected = [tags[t] for t in args.tag] if args.tag else list(tags.values())
    records = []
    for docs in selected:
        for rev in docs.revisions:
            record, _eq = bench_revision(docs, rev, args.reader)
            records.append(record)
            print(
                f"{docs.tag} {rev}: {record.total:.2f}s "
                + " ".join(f"{k}={v:.2f}" for k, v in record.seconds.items())
            )
        done = [r for r in docs.revisions if (OUT_DIR / docs.tag / r / "equipment.json").exists()]
        for old, new in zip(done, done[1:], strict=False):
            seconds = bench_delta(docs, old, new)
            for record in records:
                if record.tag == docs.tag and record.rev == new:
                    record.seconds["delta"] = seconds
            print(f"{docs.tag} delta {old}->{new}: {seconds:.2f}s")

    e2e_by_tag = {}
    if args.e2e:
        for docs in selected:
            e2e_by_tag[docs.tag] = e2e(docs.tag, args.reader, args.e2e_repeat)

    import_s = read_seconds()
    payload = {
        "when": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "reader": args.reader,
        "cpu_count": os.cpu_count(),
        "python": sys.version.split()[0],
        "import_s": import_s,
        "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
        "revisions": [
            {
                "tag": r.tag,
                "rev": r.rev,
                "kind": r.kind,
                "seconds": r.seconds,
                "total": r.total,
                "pages": r.pages,
                "values": r.values,
                "nozzles": r.nozzles,
                "ifc_issues": r.ifc_issues,
            }
            for r in records
        ],
        "e2e": e2e_by_tag,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "bench.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    report = markdown(payload["revisions"], e2e_by_tag, import_s)
    (OUT_DIR / "bench.md").write_text(report, encoding="utf-8")
    totals = [r.total for r in records]
    print(
        f"\n{len(records)} revisions · mediana {statistics.median(totals):.2f}s · "
        f"max {max(totals):.2f}s · import {import_s:.2f}s · "
        f"pico RSS {payload['peak_rss_mb']:.0f} MB"
    )
    print(f"{OUT_DIR / 'bench.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
