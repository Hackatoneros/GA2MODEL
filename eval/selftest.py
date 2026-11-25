"""Prove the evaluation catches what it should: known errors in, known verdicts out.

    uv run python -m eval.selftest [--tag BF-C-0003] [--model]

Part 1 (seconds): builds a perfect output from the truth, checks it scores 100 %, then injects
one known error at a time and checks the score moves exactly as expected.
Part 2 (--model, about a minute): breaks the pipeline on purpose (no HDM, no nozzle table,
distorted confidence scores) and checks the comparison reports regressions, and that two
identical runs give identical numbers. Its runs are deleted afterwards.
"""

from __future__ import annotations

import argparse
import copy
import shutil
import sys
from collections.abc import Callable
from contextlib import contextmanager

from eval import compare as cmp
from eval.label import load_truth
from eval.run import RUNS_DIR, VESSELS_DIR
from eval.run import main as run_main
from eval.score import calibration, score_attributes, score_delta, score_nozzle_set
from ga2model import pipeline
from ga2model.config import BASE_SCORE
from ga2model.delta import compare as delta_compare
from ga2model.extract import ga
from ga2model.ingest import discover
from ga2model.schema import Equipment, Source, Value, find_nozzle, set_value

PERFECT_CONFIDENCE = 0.95
SELFTEST_PREFIX = "selftest-"
results: list[tuple[bool, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    results.append((ok, name))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail and not ok else ""))


# ---------------------------------------------------------------- part 1: sabotaged output


def perfect(truth: dict, revision: str) -> Equipment:
    """The output a perfect extractor would give: every truth value, read from a document."""
    eq = Equipment(revision=revision)
    for path, value in truth.items():
        if path.startswith("_") or value is None:
            continue
        first = value[0] if isinstance(value, list) else value
        source = Source(document="truth", method="human")
        set_value(eq, path, Value(value=first, confidence=PERFECT_CONFIDENCE, sources=[source]))
    return eq


def tally(eq: Equipment, truth: dict) -> dict:
    rows = score_attributes(eq, truth)
    return {
        "rows": rows,
        "wrong": [r["path"] for r in rows if not r["correct"] and not r["missing"]],
        "missing": [r["path"] for r in rows if r["missing"]],
        "spurious": [r["path"] for r in rows if r["spurious"]],
        "correct": sum(r["correct"] for r in rows),
    }


def _read(value: float | str) -> Value:
    return Value(value=value, confidence=0.9, sources=[Source(document="GAD", method="pdf_text")])


def output_tests(truth: dict, rev: str) -> None:
    base = perfect(truth, rev)
    t = tally(base, truth)
    fields = len(t["rows"])
    nozzle_set = score_nozzle_set(base, truth)
    check(
        t["correct"] == fields and not t["spurious"],
        f"{rev} perfect output scores {fields}/{fields}",
        f"wrong {t['wrong']} missing {t['missing']} spurious {t['spurious']}",
    )
    check(
        nozzle_set is not None and nozzle_set["precision"] == nozzle_set["recall"] == 1.0,
        f"{rev} perfect output finds every nozzle and no extra",
        str(nozzle_set),
    )

    def mutated(change: Callable[[Equipment], None]) -> dict:
        eq = copy.deepcopy(base)
        change(eq)
        return tally(eq, truth)

    t = mutated(lambda eq: set_value(eq, "shell.inner_diameter", _read(876.0)))
    check(t["wrong"] == ["shell.inner_diameter"], f"{rev} wrong diameter -> exactly 1 wrong field")

    diameter = truth["shell.inner_diameter"]
    t = mutated(lambda eq: set_value(eq, "shell.inner_diameter", _read(diameter + 0.5)))
    check(not t["wrong"], f"{rev} diameter off by 0.5 mm -> still correct (tolerance)")
    t = mutated(lambda eq: set_value(eq, "shell.inner_diameter", _read(diameter + 30)))
    check(t["wrong"] == ["shell.inner_diameter"], f"{rev} diameter off by 30 mm -> wrong")

    skirt = truth["support.height"]
    elevations = [p for p, v in truth.items() if p.endswith(".elevation") and v is not None]

    def tangent_line_datum(eq: Equipment) -> None:
        for path in elevations:
            mark = path.split(".")[1]
            find_nozzle(eq, mark).elevation.value -= skirt

    t = mutated(tangent_line_datum)
    check(
        sorted(t["wrong"]) == sorted(elevations),
        f"{rev} elevations from the T.L. instead of the base -> {len(elevations)} wrong",
        f"got {len(t['wrong'])} wrong",
    )

    a1 = [p for p, v in truth.items() if p.startswith("nozzles.A1.") and v is not None]
    eq = copy.deepcopy(base)
    eq.nozzles = [n for n in eq.nozzles if n.mark != "A1"]
    t, nozzle_set = tally(eq, truth), score_nozzle_set(eq, truth)
    check(
        sorted(t["missing"]) == sorted(a1) and nozzle_set["missed"] == ["A1"],
        f"{rev} nozzle A1 dropped -> {len(a1)} missing fields, A1 reported missed",
    )

    eq = copy.deepcopy(base)
    set_value(eq, "nozzles.Z9.size_dn", _read(50.0))
    t, nozzle_set = tally(eq, truth), score_nozzle_set(eq, truth)
    check(
        nozzle_set["spurious"] == ["Z9"] and t["correct"] == fields,
        f"{rev} invented nozzle Z9 -> reported as extra, fields unchanged",
    )

    absent = [p for p, v in truth.items() if v is None]
    if absent:
        t = mutated(lambda eq: [set_value(eq, p, _read(45.0)) for p in absent])
        check(
            sorted(t["spurious"]) == sorted(absent),
            f"{rev} value read where the documents say nothing -> {len(absent)} spurious",
        )
        default = Value(value=0.0, sources=[Source(document="(default)", method="default")])
        t = mutated(lambda eq: [set_value(eq, p, default.model_copy()) for p in absent])
        check(not t["spurious"], f"{rev} default where the documents say nothing -> not spurious")

    def half_wrong(eq: Equipment) -> None:
        numeric = [r["path"] for r in tally(eq, truth)["rows"] if isinstance(r["found"], float)]
        for path in numeric[::2]:
            set_value(
                eq,
                path,
                Value(
                    value=-1.0,
                    confidence=PERFECT_CONFIDENCE,
                    sources=[Source(document="GAD", method="pdf_text")],
                ),
            )

    # Every value says 0.95: the calibration error must be exactly |0.95 - accuracy|.
    rows = mutated(half_wrong)["rows"]
    read = [r for r in rows if r["found"] is not None]
    expected_ece = round(abs(PERFECT_CONFIDENCE - sum(r["correct"] for r in read) / len(read)), 3)
    ece = calibration(rows)["ece"]
    check(
        abs(ece - expected_ece) < 0.005,
        f"{rev} confident but wrong values -> calibration error {ece} (expected {expected_ece})",
    )


def _becomes_known(truth_old: dict, truth_new: dict) -> set[str]:
    return {p for p, v in truth_new.items() if v is not None and truth_old.get(p, 0) is None}


def delta_test(truth_old: dict, truth_new: dict, old_rev: str, new_rev: str) -> None:
    delta = delta_compare(perfect(truth_old, old_rev), perfect(truth_new, new_rev))
    scored = score_delta(delta, truth_old, truth_new)
    stated_late = _becomes_known(truth_old, truth_new)
    missed = set(scored["missed"]) - stated_late
    check(
        not missed and not scored["spurious"],
        f"perfect {old_rev}->{new_rev} outputs -> every change between stated values found, "
        "none invented",
        f"missed {sorted(missed)} spurious {scored['spurious']}",
    )
    not_reported = sorted(stated_late & set(scored["missed"]))
    if not_reported:
        print(
            f"  [WARN] {len(not_reported)} values first stated in {new_rev} (e.g. "
            f"{not_reported[0]}) are not reported by ga2model.delta: it skips a value that was "
            f"missing before. Delta recall here: {scored['recall']}"
        )


# ---------------------------------------------------------------- part 2: sabotaged model


@contextmanager
def patched(obj, name: str, value):
    old = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, old)


@contextmanager
def label_score(score: float):
    old = BASE_SCORE["label"]
    BASE_SCORE["label"] = score
    try:
        yield
    finally:
        BASE_SCORE["label"] = old


def _run(tag: str, label: str) -> dict:
    run_main(["--label", SELFTEST_PREFIX + label, "--tags", tag])
    return cmp._load(cmp.resolve_run(SELFTEST_PREFIX + label))


def _flips(a: dict, b: dict) -> list[str]:
    return [line for line in cmp.compare_truth(a, b) if "REGRESSED" in line or "FIXED" in line]


def model_tests(tag: str) -> None:
    for old in RUNS_DIR.glob(f"*_{SELFTEST_PREFIX}*"):
        shutil.rmtree(old)
    try:
        control = _run(tag, "control")
        again = _run(tag, "control-again")
        check(not _flips(control, again), "same model twice -> no field flips (deterministic)")
        check(
            control["summary"] == again["summary"], "same model twice -> identical summary metrics"
        )
        sabotages = {
            "no-hdm": patched(pipeline, "read_hdm", lambda path: []),
            "no-nozzle-table": patched(ga, "nozzle_table", lambda page: []),
            "label-score-low": label_score(0.5),
        }
        for label, sabotage in sabotages.items():
            with sabotage:
                broken = _run(tag, label)
            flips = _flips(control, broken)
            regressed = [f for f in flips if "REGRESSED" in f]
            check(bool(regressed), f"model sabotage '{label}' -> {len(regressed)} fields regressed")
            for line in regressed[:4]:
                print(f"         {line[2:]}")
    finally:
        for run in RUNS_DIR.glob(f"*_{SELFTEST_PREFIX}*"):
            shutil.rmtree(run)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="check that the evaluation catches errors")
    parser.add_argument("--tag", default="BF-C-0003")
    parser.add_argument("--model", action="store_true", help="also sabotage the pipeline")
    args = parser.parse_args(argv)
    docs = discover(VESSELS_DIR)[args.tag]
    truths = {rev: t for rev in docs.revisions if (t := load_truth(docs, rev))}
    if not truths:
        print(f"no truth for {args.tag}")
        return 1
    print(f"Part 1: sabotaged output ({args.tag})")
    for rev, truth in truths.items():
        output_tests(truth, rev)
    revs = list(truths)
    for old_rev, new_rev in zip(revs, revs[1:], strict=False):
        delta_test(truths[old_rev], truths[new_rev], old_rev, new_rev)
    if args.model:
        print(f"Part 2: sabotaged model ({args.tag})")
        model_tests(args.tag)
    failed = [name for ok, name in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
