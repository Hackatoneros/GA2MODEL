"""The TR equipments we score on: tune on `dev`, never on `holdout` (see docs/EVAL_PLAN.md)."""

from __future__ import annotations

from pathlib import Path

from ga2model.config import DATA_DIR

TR_DIR = DATA_DIR / "tr"
DEV = ("BF-C-0003", "BF-V-0016", "80V01", "BP-T-710")
HOLDOUT = ("81V01", "BF-C-0008")
EVAL_SETS = {"dev": DEV, "holdout": HOLDOUT}


def split_of(tag: str) -> str:
    return next((name for name, tags in EVAL_SETS.items() if tag in tags), "other")


def truth_dir(ga_path: Path) -> Path:
    """Truth lives next to the TAG's documents, in `truth/` (never committed)."""
    return ga_path.parent / "truth"
