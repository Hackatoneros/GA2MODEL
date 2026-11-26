"""Look after the engineers' memory from the terminal.

uv run python -m ga2model.memory episodes            # directives and rule tasks
uv run python -m ga2model.memory sessions            # chat sessions and what they confirmed
uv run python -m ga2model.memory wiki [--all]        # drawing wiki (default: not retired)
uv run python -m ga2model.memory stats [--retire]    # how often each note is shown / used
uv run python -m ga2model.memory retire <id>         # stop applying an episode / wiki entry
uv run python -m eval.wiki_gate <id>                 # evaluation gate of a wiki entry
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

from ga2model.memory.episodes import MemoryStore
from ga2model.memory.session import Sessions
from ga2model.memory.wiki import USAGE_FILE, Wiki, render


def _episodes() -> None:
    for e in MemoryStore().episodes().values():
        what = e.directive and f"{e.directive.op} {e.directive.path}" or e.code_task or ""
        scope = e.scope.model_dump(exclude_none=True)
        print(f"{e.id} {e.status:9} {e.kind or '-':10} {scope} {what} | {e.instruction[:60]}")


def _sessions() -> None:
    folder = Sessions().folder
    for path in sorted(folder.glob("*.json")) if folder.exists() else []:
        s = Sessions().load(path.stem)
        print(f"{s.id} {s.status:9} {s.tag} {s.revision} {len(s.turns)} turns | {s.result}")


def _wiki(show_all: bool) -> None:
    for e in Wiki().entries().values():
        if show_all or e.status != "retired":
            print(f"{e.id} {e.status:9} {len(e.evidence)} evidence | {render(e)[2:]} | {e.gate}")


# A note shown this often and never used only takes room in the readers' prompts.
RETIRE_AFTER_SHOWN = 20


def _stats(retire: bool) -> None:
    wiki, counts = Wiki(), {"shown": Counter(), "used": Counter()}
    usage = wiki.root / USAGE_FILE
    for line in usage.read_text(encoding="utf-8").splitlines() if usage.exists() else []:
        record = json.loads(line)
        counts[record["event"]].update(record["ids"])
    for entry in wiki.entries().values():
        shown, used = counts["shown"][entry.id], counts["used"][entry.id]
        print(f"{entry.id} {entry.status:9} shown {shown:4} used {used:4} | {render(entry)[2:]}")
        if retire and entry.status == "validated" and shown >= RETIRE_AFTER_SHOWN and not used:
            wiki.set_status(entry.id, "retired", f"shown {shown} times, never used")
            print("  -> retired")


def _retire(item: str) -> None:
    wiki, store = Wiki(), MemoryStore()
    if item in wiki.entries():
        wiki.set_status(item, "retired", "retired by hand")
    elif item in store.episodes():
        episode = store.get(item)
        episode.status = "rejected"
        store.save(episode)
    else:
        raise SystemExit(f"no episode or wiki entry {item!r}")
    print(f"{item} retired")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Engineers' memory: episodes, sessions, wiki")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("episodes")
    sub.add_parser("sessions")
    wiki = sub.add_parser("wiki")
    wiki.add_argument("--all", action="store_true")
    stats = sub.add_parser("stats")
    stats.add_argument("--retire", action="store_true")
    retire = sub.add_parser("retire")
    retire.add_argument("item")
    args = parser.parse_args(argv)
    if args.command == "episodes":
        _episodes()
    elif args.command == "sessions":
        _sessions()
    elif args.command == "wiki":
        _wiki(args.all)
    elif args.command == "stats":
        _stats(args.retire)
    else:
        _retire(args.item)
    return 0


if __name__ == "__main__":
    sys.exit(main())
