"""Evaluation gate for one drawing-wiki entry (admission guard 5 of ga2model/memory/wiki.py).

Runs the generalising word reader twice with eval.run, without and with the entry, on the
equipments of its evidence plus the hand-answered ones (BF-C-0003), and compares the runs with
eval.compare. The entry becomes `validated` only if no truth field regressed; otherwise it stays
a `candidate` with what the gate measured. It calls the model, so it costs: run it on purpose.

    uv run python -m eval.wiki_gate <entry id> [--tags BF-C-0003 80V01]
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ga2model.memory.wiki import KNOWLEDGE, Wiki

ANSWERED_TAGS = ("BF-C-0003",)
READER = "rules+words"


def _run(label: str, tags: list[str], memory: Path) -> None:
    env = {**os.environ, "GA2MODEL_MEMORY": str(memory)}
    command = [sys.executable, "-m", "eval.run", "--label", label, "--reader", READER, "--tags"]
    subprocess.run([*command, *tags], env=env, check=True)


def gate(entry_id: str, tags: list[str] | None = None) -> str:
    wiki = Wiki()
    entry = wiki.entries()[entry_id]
    if entry.status != "candidate":
        return f"{entry_id} is {entry.status}: only candidates go through the gate"
    tags = tags or sorted({e.tag for e in entry.evidence if e.tag} | set(ANSWERED_TAGS))
    with tempfile.TemporaryDirectory() as tmp:
        off, on = Path(tmp) / "off", Path(tmp) / "on"
        for folder in (off, on):
            folder.mkdir()
            if wiki.root.exists():
                shutil.copytree(wiki.root, folder / KNOWLEDGE)
        Wiki(on).save(entry.model_copy(update={"status": "validated"}))
        _run(f"wiki-{entry_id}-off", tags, off)
        _run(f"wiki-{entry_id}-on", tags, on)
    compare = subprocess.run(
        [sys.executable, "-m", "eval.compare", f"wiki-{entry_id}-off", f"wiki-{entry_id}-on"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    fixed = len(re.findall(r"\bFIXED\b", compare))
    regressed = len(re.findall(r"\bREGRESSED\b", compare))
    entry.gate = f"{fixed} fixed, {regressed} regressed on {', '.join(tags)} ({READER})"
    entry.status = "validated" if regressed == 0 else "candidate"
    wiki.save(entry, "gate")
    return f"{entry_id}: {entry.status} - {entry.gate}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluation gate for a drawing-wiki entry")
    parser.add_argument("entry")
    parser.add_argument("--tags", nargs="*")
    args = parser.parse_args(argv)
    print(gate(args.entry, args.tags))
    return 0


if __name__ == "__main__":
    sys.exit(main())
