"""The TR equipments we score on: tune on `dev`, never on `holdout` (see docs/EVAL_PLAN.md)."""

from __future__ import annotations

from pathlib import Path

from ga2model.config import DATA_DIR
from ga2model.ingest import TagDocuments

TR_DIR = DATA_DIR / "tr"
# Hand-read answer keys, in git (AGENTS.md > Data): one place for eval.check and eval.run.
ANSWERS_DIR = Path(__file__).resolve().parent / "answers"
DEV = ("BF-C-0003", "BF-V-0016", "80V01", "BP-T-710")
HOLDOUT = ("81V01", "BF-C-0008")
EVAL_SETS = {"dev": DEV, "holdout": HOLDOUT}


def split_of(tag: str) -> str:
    return next((name for name, tags in EVAL_SETS.items() if tag in tags), "other")


def truth_dir(docs: TagDocuments) -> Path:
    """TR answer keys live in `eval/answers/<TAG>/`, one place for eval.check and eval.run;
    the synthetic samples keep theirs in `truth/` next to their documents."""
    ga_path = next(iter(docs.ga.values()))
    if ga_path.resolve().is_relative_to(TR_DIR.resolve()):
        return ANSWERS_DIR / docs.tag
    return ga_path.parent / "truth"
