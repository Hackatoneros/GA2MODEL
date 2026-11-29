"""diffy command line: log, status, diff, blame, why, tag (see docs/DIFFY.md)."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from ga2model.config import OUTPUTS_DIR
from ga2model.extract.learned import all_rules
from ga2model.memory.wiki import Wiki
from ga2model.schema import Equipment, get_value
from ga2model.versioning.store import (
    EQUIPMENT_FILE,
    delta_file_hashes,
    file_hashes,
    last_commit,
    last_delta,
    read_log,
    read_tags,
)
from ga2model.versioning.store import (
    tag as write_tag,
)


def _tag_dir(tag: str) -> Path:
    return OUTPUTS_DIR / tag


def _load_equipment(tag: str, rev: str) -> Equipment:
    path = _tag_dir(tag) / rev / EQUIPMENT_FILE
    return Equipment.model_validate_json(path.read_text(encoding="utf-8"))


def _where(source) -> str:
    return source.cell or (f"p{source.page}" if source.page else "")


def cmd_log(args) -> int:
    log = read_log(_tag_dir(args.tag))
    if not log:
        print(f"no commits for {args.tag} (run the pipeline, commits are automatic)")
        return 1
    tags = read_tags(_tag_dir(args.tag))
    for entry in log:
        marker = " ".join(
            f"[{name}: {cid}]" for name, cid in tags.items() if cid == entry["commit"]
        )
        if entry.get("kind") == "delta":
            print(f"{entry['commit']}  delta {entry['from']} -> {entry['to']}")
            parents = ", ".join(entry["parents"])
            print(f"    parents {parents}  {entry['timestamp']}  {marker}".rstrip())
            print(f"    files {', '.join(entry['files'])}")
            continue
        if entry.get("kind") == "decision":
            print(f"{entry['commit']}  decision on {entry['revision']}  (chat {entry['session']})")
            print(f"    parent {entry['parent'] or '-'}  {entry['timestamp']}  {marker}".rstrip())
            print(f"    said \u201c{entry['said'][:100]}\u201d")
            for line in entry["result"]:
                print(f"    -> {line}")
            continue
        parent = entry["parent"] or "-"
        docs = ", ".join(f"{d['kind']} {d['name']}" for d in entry["documents"]) or "-"
        print(f"{entry['commit']}  rev {entry['revision']}  {entry['status']}")
        print(f"    parent {parent}  {entry['timestamp']}  {marker}".rstrip())
        print(f"    from {docs}")
    return 0


def cmd_status(args) -> int:
    entry = last_commit(_tag_dir(args.tag), args.rev)
    if entry is None:
        print(f"no commit for {args.tag} {args.rev}")
        return 1
    current = file_hashes(_tag_dir(args.tag) / args.rev)
    changed = {name for name, digest in entry["files"].items() if current.get(name) != digest}
    missing = set(entry["files"]) - set(current)
    extra = set(current) - set(entry["files"])
    state = "clean" if not (changed or missing or extra) else "dirty"
    print(f"{args.tag} {args.rev}: {state} (commit {entry['commit']})")
    for name in sorted(changed):
        print(f"  modified: {name}")
    for name in sorted(missing):
        print(f"  missing: {name}")
    for name in sorted(extra):
        print(f"  untracked: {name}")
    return 0 if state == "clean" else 1


def cmd_diff(args) -> int:
    tag_dir = _tag_dir(args.tag)
    old, new = last_commit(tag_dir, args.rev1), last_commit(tag_dir, args.rev2)
    if not old or not new:
        print("both revisions need a commit: run the pipeline first")
        return 1
    delta_md = tag_dir / f"delta_{args.rev1}_{args.rev2}.md"
    if not delta_md.exists():
        print(f"no delta file: {delta_md.name}")
        return 1
    delta = last_delta(tag_dir, args.rev1, args.rev2)
    if delta is None:
        print("delta not committed yet: rerun the pipeline")
        return 1
    current = delta_file_hashes(tag_dir, args.rev1, args.rev2)
    state = "clean" if current == delta["files"] else "dirty"
    print(f"delta commit {delta['commit']} ({state}), parents {', '.join(delta['parents'])}")
    for name, digest in delta["files"].items():
        print(f"  {name} {digest[:12]}")
    print()
    print(delta_md.read_text(encoding="utf-8"), end="")
    return 0 if state == "clean" else 1


def cmd_blame(args) -> int:
    eq = _load_equipment(args.tag, args.rev)
    value = get_value(eq, args.path)
    if value is None:
        print(f"{args.path}: no such field")
        return 1
    if not value.known:
        print(f"{args.path}: not extracted (confidence {value.confidence})")
        return 1
    unit = f" {value.unit}" if value.unit else ""
    print(f"{args.path}: {value.value}{unit}  (confidence {value.confidence:.2f}, {eq.status})")
    for s in value.sources:
        print(f"  {s.document} {_where(s)} `{s.raw_text}` [{s.method}]")
    return 0


MEMORY_CHECK = re.compile(r"memory: episode (\w+)")


def _decision(log: list[dict], match) -> dict | None:
    return next((e for e in log if e.get("kind") == "decision" and match(e)), None)


def _print_decision(log: list[dict], decision: dict | None) -> None:
    if decision is None:
        print("    (no decision commit found)")
        return
    after = next((e for e in log if e.get("parent") == decision["commit"]), None)
    print(f"    decision {decision['commit']} on {decision['revision']}  {decision['timestamp']}")
    print(f"    engineer said \u201c{decision['said'][:200]}\u201d")
    if after:
        print(f"    applied in commit {after['commit']} (rev {after.get('revision', '-')})")


def cmd_why(args) -> int:
    """Why a field has its value: the agentic decisions behind it, back to the engineer's words
    (a directive confirmed in the chat, or the notes the reader relied on)."""
    eq = _load_equipment(args.tag, args.rev)
    value = get_value(eq, args.path)
    if value is None or not value.known:
        print(f"{args.path}: no value")
        return 1
    log, found = read_log(_tag_dir(args.tag)), False
    print(f"{args.path}: {value.value} {value.unit or ''} (confidence {value.confidence:.2f})")
    for episode in {m.group(1) for c in value.checks if (m := MEMORY_CHECK.search(c))}:
        found = True
        print(f"  set by directive {episode}")
        prefix = f"directive {episode}:"
        made = _decision(log, lambda e, p=prefix: any(r.startswith(p) for r in e["result"]))
        _print_decision(log, made)
    entries = Wiki().entries()
    for note in {n for s in value.sources for n in s.notes}:
        found = True
        entry = entries.get(note)
        print(f"  read with note {note}: {entry.statement if entry else '(deleted)'}")
        for evidence in entry.evidence if entry else []:
            _print_decision(log, _decision(log, lambda e, ev=evidence: e["session"] == ev.episode))
    rules = {r["id"]: r for r in all_rules()}
    for ref in sorted({s.rule for s in value.sources if s.rule}):
        found = True
        rule_id, _, version = ref.partition("@")
        rule = rules.get(rule_id)
        if rule is None:
            print(f"  read by learned rule {ref}: no longer in the rules file")
            continue
        print(f"  read by learned rule {rule_id} (rules file version {version}): {rule['field']} "
              f"from {rule['label']!r}, {rule['status']}, approved by {rule.get('approved_by')} "
              f"on {rule.get('approved_at')}")  # fmt: skip
        source = rule.get("source", {})
        for evidence in rule.get("evidence", []):
            origin = read_log(_tag_dir(evidence["tag"]))
            wanted = source.get("decision")
            made = _decision(origin, lambda e, wanted=wanted: e["commit"] == wanted)
            if made:
                _print_decision(origin, made)
                break
        else:  # the decision commit is not in these outputs: the rule keeps the words
            print(f"    engineer said \u201c{source.get('quote', '')[:200]}\u201d")
    if not found:
        print("  no agentic decision: read from the documents (see `blame`)")
    return 0


def cmd_tag(args) -> int:
    tag_dir = _tag_dir(args.tag)
    entry = last_commit(tag_dir, args.rev)
    if entry is None:
        print(f"no commit for {args.tag} {args.rev}")
        return 1
    tags = write_tag(tag_dir, args.name, entry["commit"])
    print(f"{args.name} -> {entry['commit']} ({args.tag} {args.rev})")
    print(f"tags: {tags}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="diffy", description="git-style versioning for equipment models"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("log", help="the commit history of a TAG")
    p.add_argument("tag")
    p.set_defaults(func=cmd_log)

    p = sub.add_parser("status", help="working folder vs last commit of a revision")
    p.add_argument("tag")
    p.add_argument("rev")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("diff", help="print the delta between two committed revisions")
    p.add_argument("tag")
    p.add_argument("rev1")
    p.add_argument("rev2")
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser("blame", help="value + source + confidence of one field")
    p.add_argument("tag")
    p.add_argument("rev")
    p.add_argument("path")
    p.set_defaults(func=cmd_blame)

    p = sub.add_parser("why", help="the engineer decisions and notes behind one field")
    p.add_argument("tag")
    p.add_argument("rev")
    p.add_argument("path")
    p.set_defaults(func=cmd_why)

    p = sub.add_parser("tag", help="point a tag (approved, released...) at a commit")
    p.add_argument("tag")
    p.add_argument("rev")
    p.add_argument("name")
    p.set_defaults(func=cmd_tag)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
