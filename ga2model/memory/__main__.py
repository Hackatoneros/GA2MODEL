"""Look after the engineers' memory from the terminal.

uv run python -m ga2model.memory episodes            # directives and rule tasks
uv run python -m ga2model.memory sessions            # chat sessions and what they confirmed
uv run python -m ga2model.memory wiki [--all]        # drawing wiki (default: not retired)
uv run python -m ga2model.memory stats [--retire]    # how often each note is shown / used
uv run python -m ga2model.memory retire <id>         # stop applying an episode / wiki entry
                                                     # (outputs it changed are rebuilt)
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
        print(f"{item} retired")
        _republish_episode(item)
        return
    else:
        raise SystemExit(f"no episode or wiki entry {item!r}")
    print(f"{item} retired")


def _rules(action: str, rule_id: str | None, by: str) -> None:
    from ga2model.extract.learned import RULES_FILE, all_rules, rules_version
    from ga2model.memory import rules

    if action == "list":
        for r in rules.RuleStore().rules().values():
            gate = r.gate.get("result", "not gated")
            print(f"{r.id} {r.status:9} {r.field} <- {r.label!r} | gate: {gate} | {r.note}")
        print(f"rules file {RULES_FILE} (version {rules_version()}):")
        for r in all_rules():
            print(f"  {r['id']} {r['status']:7} {r['field']} <- {r['label']!r} "
                  f"(approved by {r.get('approved_by')})")  # fmt: skip
        return
    if not rule_id:
        raise SystemExit(f"rules {action} needs a rule id")
    if action == "gate":
        rule = rules.gate(rule_id)
        print(f"{rule.id}: {rule.status} ({rule.gate.get('result')})")
        gate = rule.gate
        for line in gate.get("failures", []) + gate.get("problems", []) + gate.get("missing", []):
            print(f"  - {line}")
    elif action == "approve":
        rule = rules.approve(rule_id, by)
        print(f"{rule.id} active, approved by {rule.approved_by}: review and commit {RULES_FILE}")
        print("  it applies to new extractions: re-run the pipeline on the equipment to see it")
    else:
        tags = rules.retire(rule_id, by)
        print(f"{rule_id} retired in {RULES_FILE}: commit the change; it shows on a new extraction")
        for tag in tags:
            print(f"  re-extract {tag}: uv run python -m ga2model.pipeline --tag {tag}")


def _republish_episode(episode_id: str) -> None:
    """Rebuild every output whose published values a retired episode changed, from the first
    such revision on (base snapshots, commits, deltas): the retirement shows at once, everywhere
    the directive applied. Outputs older than the snapshots are listed with their command."""
    from ga2model.config import DATA_DIR, OUTPUTS_DIR
    from ga2model.ingest import discover
    from ga2model.pipeline import load_equipment, republish_from
    from ga2model.schema import iter_values
    from ga2model.snapshot import MissingBase, published_revisions

    marker = f"memory: episode {episode_id} ("
    docs = discover(DATA_DIR)
    tags = sorted(p for p in OUTPUTS_DIR.iterdir() if p.is_dir()) if OUTPUTS_DIR.exists() else []
    found = False
    for tag_dir in tags:
        revs = published_revisions(tag_dir)
        first = next(
            (
                rev
                for rev in revs
                for _, value in iter_values(load_equipment(tag_dir / rev))
                if any(check.startswith(marker) for check in value.checks)
            ),
            None,
        )
        if first is None:
            continue
        found = True
        try:
            republish_from(tag_dir, first, docs.get(tag_dir.name))
            print(f"  republished {tag_dir.name} from {first} without it")
        except MissingBase as err:
            print(f"  not republished: {err}")
    if not found:
        print("  no published output carries it: nothing to rebuild")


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
    rules = sub.add_parser("rules", help="learned extraction rules: list, gate, approve, retire")
    rules.add_argument(
        "action", nargs="?", default="list", choices=("list", "gate", "approve", "retire")
    )
    rules.add_argument("id", nargs="?")
    rules.add_argument("--by", default="")
    args = parser.parse_args(argv)
    if args.command == "episodes":
        _episodes()
    elif args.command == "sessions":
        _sessions()
    elif args.command == "wiki":
        _wiki(args.all)
    elif args.command == "stats":
        _stats(args.retire)
    elif args.command == "rules":
        _rules(args.action, args.id, args.by)
    else:
        _retire(args.item)
    return 0


if __name__ == "__main__":
    sys.exit(main())
