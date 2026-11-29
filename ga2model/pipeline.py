"""Single entry point: documents -> JSON -> IFC -> delta.

    uv run python -m ga2model.pipeline --tag <TAG> [--rev rev1|rev2|all] [--critic auto|on|off]
    uv run python -m ga2model.pipeline --all

Architecture: the rules read the documents (deterministic), then the critic + reviewer agents
(ga2model/critic) check that model against the documents and correct it, then publish writes the
JSON and the final IFC. `--critic auto` (default) runs the agents when the Databricks token is
there (`databricks auth login -p hack`), else publishes the rules' model, saying so; `on` requires
them, `off` skips them. Their proposals and verdicts go to `<rev>/critic.json` and into the trace.

Reader `auto` (default): rules + the vision model filling gaps when it is reachable (Databricks
Opus 5.5 by default, token from the `databricks` CLI), else rules only, saying so; the agents then
check both. `rules`: rules only (fast, free, deterministic: what eval.check compares).
`rules+local` requires the vision model.
`rules+words` (opt-in, docs/HYBRID_READER.md): the model reads every text page as located
words and answers with word ids, a second reading of every field next to the rules.

Engineers' memory (docs/ENGINEER_LOOP.md): each extraction saves `<rev>/base.json` (rules, reader,
agents; no memory, no review decision). Publishing rebuilds `equipment.json` from it with the active
directives and the review decisions, so the viewer, the chat and `memory retire` can republish
without piling up effects (`republish_from`). Knowledge notes do not change published values: only
`rules+words` reads them, in a new extraction, and a run with another reader says how many it left.

Outputs go to `outputs/<TAG>/<rev>/` (base.json, equipment.json, model.ifc, review.json,
trace.jsonl) and `outputs/<TAG>/delta_<from>_<to>.{json,md}` plus the readable
`report_<from>_<to>.{md,pdf}` (generated from the delta; committed to diffy with it). Earlier
revisions are never overwritten.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
from dataclasses import asdict, replace
from functools import lru_cache
from pathlib import Path

from ga2model.config import DATA_DIR, OUTPUTS_DIR, VLM_URL
from ga2model.critic import Proposal, critique, sheets_for, token, trace_with_decisions
from ga2model.delta import compare, page_text_diff, to_markdown, write_report
from ga2model.extract.candidates import Candidate
from ga2model.extract.classify import classification_candidates, classify
from ga2model.extract.ga import read_pages, tag_from_filename, tag_type_candidates
from ga2model.extract.hdm import read_hdm
from ga2model.extract.mechanical import read_package
from ga2model.extract.readers import local_vlm, word_reader
from ga2model.extract.reconcile import assemble, refresh_derived, trace
from ga2model.extract.vesor import read_vesor
from ga2model.geometry import Part, build_parts
from ga2model.ifc import validate_ifc, write_delta_ifc, write_ifc
from ga2model.ingest import TagDocuments, discover, load_pages
from ga2model.memory import MemoryStore, apply_memory
from ga2model.memory.wiki import Wiki
from ga2model.review import (
    apply_review,
    changed_after_signoff,
    inherit_review,
    load_review,
    load_review_log,
    review_queue,
    reviewed_status,
)
from ga2model.schema import DocumentRef, Equipment, Finding, TextChange, get_value
from ga2model.snapshot import load_base, published_revisions, require_bases, save_base
from ga2model.versioning import commit, commit_delta, last_commit

READERS = ("auto", "rules", "rules+local", "rules+words")
MODEL_READERS = ("rules+local", "rules+words")
PDF_SUFFIX = ".pdf"
EQUIPMENT_FILE = "equipment.json"
IFC_FILE = "model.ifc"
TRACE_FILE = "trace.jsonl"
CRITIC_FILE = "critic.json"  # the agents' proposals, verdicts and token usage
CRITIC_MODES = ("auto", "on", "off")


def extract_revision(
    docs: TagDocuments, revision: str, reader: str, readings: list[Candidate] | None = None
) -> Equipment:
    """`readings`, when given, receives every candidate read, for the trace."""
    ga_path = docs.ga[revision]
    ga_pages = load_pages(ga_path)
    # The equipment class comes first: it decides which readings and which model apply.
    kind = classify(docs.tag, ga_path, ga_pages)
    candidates = [
        tag_from_filename(ga_path, docs.tag),
        *classification_candidates(kind, ga_path),
        *tag_type_candidates(ga_path, docs.tag),
        *read_pages(ga_pages),
        *(read_package(ga_pages) if kind.mechanical else []),
    ]
    documents = [DocumentRef(kind="GA", name=ga_path.name, pages=len(ga_pages))]
    hdm = docs.hdm_for(revision)
    if hdm:
        hdm_readings = read_hdm(hdm)
        if revision not in docs.hdm_revisions and revision != docs.revisions[0]:
            # One data sheet for every revision was issued with the first GA: where this
            # later GA says otherwise, the drawing changed since (reported, not a doubt).
            hdm_readings = [replace(c, superseded=True) for c in hdm_readings]
        candidates += hdm_readings
        documents.append(DocumentRef(kind="HDM", name=hdm.name))
    if docs.vesor:
        vesor_pages = load_pages(docs.vesor)
        candidates += read_vesor(vesor_pages)
        documents.append(DocumentRef(kind="VESOR", name=docs.vesor.name, pages=len(vesor_pages)))
    eq = assemble(docs.tag, revision, candidates, documents)
    if reader in MODEL_READERS:
        model = local_vlm.served_model()
        if model is None:
            raise RuntimeError(f"no local model at {VLM_URL}: start llama-server or Ollama")
        if reader == "rules+local":
            extra = local_vlm.read_gaps(ga_pages, eq, model)
        else:
            hdm_pages = load_pages(hdm) if hdm and hdm.suffix.lower() == PDF_SUFFIX else []
            extra = word_reader.read_pages([*ga_pages, *hdm_pages], eq, model)
        if extra:
            candidates += extra
            eq = assemble(docs.tag, revision, candidates, documents)
    if readings is not None:
        readings.extend(candidates)
    return eq


def add_geometry_notes(eq: Equipment, parts: list[Part]) -> None:
    """What the 3D had to assume or leave out, as findings (`geometry: <part>: <note>`). Every
    active nozzle is a part: one not placed has no solids and says so in its notes."""
    messages = {finding.message for finding in eq.findings}
    for part in parts:
        for note in part.notes:
            message = f"geometry: {part.name}: {note}"
            if message not in messages:
                path = part.paths[-1]
                value = get_value(eq, path)
                eq.findings.append(
                    Finding(
                        path=path,
                        severity="warning",
                        message=message,
                        sources=value.sources if value else [],
                    )
                )


def publish(
    eq: Equipment,
    out_dir: Path,
    previous: Equipment | None = None,
    memory: MemoryStore | None = None,
    review_dir: Path | None = None,
) -> list[str]:
    """Apply review decisions, write equipment.json + model.ifc with the rev changes
    marked; return IFC issues.

    Without the main dimensions there is no model to build: the JSON is still written and
    the missing values wait in the review queue. `previous` is the earlier published
    revision, when there is one: the delta against it colours the added / modified parts.
    The technicians' active directives (ga2model/memory) apply first, from `memory` (the real
    store by default; a preview passes its own), so a per-value review decision still wins.
    `review_dir` is where review.json and other revisions live, when it is not `out_dir`."""
    review_dir = review_dir or out_dir
    eq = eq.model_copy(deep=True)  # never change what the caller holds (a base snapshot)
    eq, remembered = apply_memory(eq, review_dir, memory)
    if remembered:
        # Dependants of a directive's value (head depths, nozzle locations) before the review
        # decisions, which then approve the values the engineer actually saw.
        eq = refresh_derived(eq)
    decisions = load_review(review_dir)
    reopened = changed_after_signoff(review_dir, decisions)
    corrected = any(
        decision["action"] == "correct"
        and ((current := get_value(eq, path)) is None or current.value != decision["value"])
        for path, decision in decisions.items()
    )
    if previous is not None:
        eq = inherit_review(eq, previous, decisions)
    log = load_review_log(review_dir)
    if corrected:
        # Corrections and their dependants first: an approval is compared with what was seen.
        fixes = {p: d for p, d in decisions.items() if d["action"] == "correct"}
        eq = refresh_derived(apply_review(eq, fixes, log))
    eq = apply_review(eq, decisions, log)
    eq.status = reviewed_status(eq, reopened)
    eq.findings = [f for f in eq.findings if not f.message.startswith("geometry: ")]
    out_dir.mkdir(parents=True, exist_ok=True)
    ifc_path = out_dir / IFC_FILE
    try:
        parts = build_parts(eq)
    except ValueError as err:
        ifc_path.unlink(missing_ok=True)
        (out_dir / EQUIPMENT_FILE).write_text(eq.model_dump_json(indent=2), encoding="utf-8")
        return [f"no IFC: {err}"]
    add_geometry_notes(eq, parts)
    eq.status = reviewed_status(eq, reopened)
    (out_dir / EQUIPMENT_FILE).write_text(eq.model_dump_json(indent=2), encoding="utf-8")
    changes = compare(previous, eq).changes if previous is not None else None
    write_ifc(eq, parts, ifc_path, changes)
    return validate_ifc(ifc_path)


def write_trace(records: list[dict], path: Path) -> None:
    lines = (json.dumps(r, ensure_ascii=False, default=str) for r in records)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_equipment(out_dir: Path) -> Equipment:
    return Equipment.model_validate_json((out_dir / EQUIPMENT_FILE).read_text(encoding="utf-8"))


@lru_cache(maxsize=32)
def _cached_text_diff(
    old_ga: Path, old_mtime: float, new_ga: Path, new_mtime: float
) -> tuple[tuple[TextChange, ...], tuple[str, ...]]:
    changes, notes = page_text_diff(load_pages(old_ga), load_pages(new_ga))
    return tuple(changes), tuple(notes)


def _text_diff(old_ga: Path, new_ga: Path) -> tuple[list[TextChange], list[str]]:
    """Reading both GAs takes seconds and a review decision never changes them: in a
    long-lived process (the viewer) the diff is kept until a PDF's mtime changes."""
    changes, notes = _cached_text_diff(
        old_ga, old_ga.stat().st_mtime, new_ga, new_ga.stat().st_mtime
    )
    return [c.model_copy() for c in changes], list(notes)


def revision_commit_id(tag_dir: Path, rev: str) -> str | None:
    entry = last_commit(tag_dir, rev)
    return entry["commit"] if entry else None


def write_delta(
    tag_dir: Path, old_rev: str, new_rev: str, docs: TagDocuments
) -> tuple[Path, Path, int | None]:
    old_eq, new_eq = load_equipment(tag_dir / old_rev), load_equipment(tag_dir / new_rev)
    delta = compare(old_eq, new_eq)
    old_ga, new_ga = docs.ga.get(old_rev), docs.ga.get(new_rev)
    if old_ga and new_ga:
        delta.text_changes, notes = _text_diff(old_ga, new_ga)
        delta.notes += notes
    stem = tag_dir / f"delta_{old_rev}_{new_rev}"
    stem.with_suffix(".json").write_text(delta.model_dump_json(indent=2), encoding="utf-8")
    stem.with_suffix(".md").write_text(to_markdown(delta), encoding="utf-8")
    report = write_report(
        delta,
        old_eq,
        new_eq,
        (revision_commit_id(tag_dir, old_rev), revision_commit_id(tag_dir, new_rev)),
        tag_dir,
    )[0]
    count = None
    try:  # no IFC when the geometry cannot be built (missing main dimensions, #61)
        parts = build_parts(new_eq)
    except ValueError:
        commit_delta(tag_dir, old_rev, new_rev)
        return stem.with_suffix(".md"), report, count
    count = write_delta_ifc(new_eq, parts, delta, stem.with_suffix(".ifc"))
    for issue in validate_ifc(stem.with_suffix(".ifc")):
        print(f"  delta IFC: {issue}")
    commit_delta(tag_dir, old_rev, new_rev)
    return stem.with_suffix(".md"), report, count


def check_with_agents(
    eq: Equipment, docs: TagDocuments, rev: str
) -> tuple[Equipment, list[Proposal], dict[str, int]]:
    """The critic + reviewer agents on the rules' model; the rules' model as it is if they fail
    (no network, no token): the run goes on and says so."""
    start = time.perf_counter()
    # The agents see what the 3D could not place or had to assume, as an engineer would; with no
    # main dimensions yet there is no 3D to say anything about.
    with contextlib.suppress(ValueError):
        add_geometry_notes(eq, build_parts(eq))
    try:
        corrected, proposals, usage = critique(eq, sheets_for(docs, rev))
    except (RuntimeError, OSError) as err:  # HTTP errors; URLError and timeouts are OSErrors
        print(f"  critic: skipped ({err}); the rules' model is published as is")
        return eq, [], {}
    accepted = sum(p.verdict == "accept" for p in proposals)
    print(f"  critic: {len(proposals)} proposals, {accepted} accepted by the reviewer, "
          f"{time.perf_counter() - start:.0f}s")  # fmt: skip
    return corrected, proposals, usage


def run_tag(
    docs: TagDocuments, revisions: list[str], reader: str, out_root: Path, critic: bool = False
) -> None:
    """Rules, then (with `critic`) the critic + reviewer agents, then publish: JSON + IFC."""
    tag_dir = out_root / docs.tag
    previous: Equipment | None = None
    for rev in revisions:
        start = time.perf_counter()
        readings: list[Candidate] = []
        eq = extract_revision(docs, rev, reader, readings)
        proposals: list[Proposal] = []
        if critic:
            eq, proposals, usage = check_with_agents(eq, docs, rev)
        save_base(eq, tag_dir / rev)  # what was read, before memory and review decisions
        issues = publish(eq, tag_dir / rev, previous)
        eq = load_equipment(tag_dir / rev)
        records = trace(eq, readings)
        if proposals:
            records = trace_with_decisions(records, eq, proposals)
            log = {"proposals": [asdict(p) for p in proposals], "usage": usage}
            (tag_dir / rev / CRITIC_FILE).write_text(json.dumps(log, indent=1, ensure_ascii=False))
        write_trace(records, tag_dir / rev / TRACE_FILE)
        elapsed = time.perf_counter() - start
        print(
            f"{docs.tag} {rev}: {len(eq.nozzles)} nozzles, {len(eq.findings)} findings, "
            f"{len(review_queue(eq))} to review, IFC issues: {len(issues)}, {elapsed:.1f}s"
        )
        for issue in issues[:5]:
            print(f"  IFC: {issue}")
        entry = commit(tag_dir, rev)
        if entry:
            print(f"  committed {entry['commit']}")
        previous = eq
    done = [r for r in docs.revisions if (tag_dir / r / EQUIPMENT_FILE).exists()]
    for old_rev, new_rev in zip(done, done[1:], strict=False):
        delta_md, report, elements = write_delta(tag_dir, old_rev, new_rev, docs)
        summary = f"{delta_md} · report: {report}"
        if elements:
            summary += f" (delta ifc: {elements} elements)"
        print(f"{docs.tag} delta: {summary}")


def republish_from(tag_dir: Path, rev: str, docs: TagDocuments | None) -> list[str]:
    """Rebuild `rev` and every later revision from their base snapshots with the memory and
    review decisions of now, in revision order (each inherits from the one before it), commit
    them and write every delta. Nothing is written when a snapshot is missing (MissingBase).
    Returns the IFC issues of `rev`."""
    revs = published_revisions(tag_dir)
    index = revs.index(rev)
    require_bases(tag_dir, revs[index:])
    previous = load_equipment(tag_dir / revs[index - 1]) if index else None
    issues: list[str] = []
    for current in revs[index:]:
        found = publish(load_base(tag_dir / current), tag_dir / current, previous)
        issues = found if current == rev else issues
        commit(tag_dir, current)
        previous = load_equipment(tag_dir / current)
    if docs is not None:
        for old_rev, new_rev in zip(revs, revs[1:], strict=False):
            write_delta(tag_dir, old_rev, new_rev, docs)
    return issues


def resolve_reader(reader: str) -> str:
    """`auto` -> `rules+local` when the vision model answers, else `rules`, printed either way."""
    if reader != "auto":
        return reader
    model = local_vlm.served_model()
    if model:
        print(f"reader: rules + {model}")
        return "rules+local"
    print(f"reader: rules only (no vision model at {VLM_URL}: `databricks auth login -p hack`)")
    return "rules"


def warn_unused_notes(reader: str) -> None:
    """Say so when engineers' validated notes are in memory and this reader does not read them:
    only the word reader does (candidate, conflict and retired entries are not notes in use)."""
    if reader == "rules+words":
        return
    validated = sum(e.status == "validated" for e in Wiki().entries().values())
    if validated:
        print(
            f"notes: {validated} validated engineer note(s) in memory are not used by this "
            "reader; they apply to a new extraction with --reader rules+words"
        )


def resolve_critic(mode: str) -> bool:
    """`auto` -> the agents when a Databricks token is there, else none, printed either way."""
    if mode != "auto":
        return mode == "on"
    if token():
        print("critic: rules, then the critic + reviewer agents")
        return True
    print("critic: off (no Databricks token: `databricks auth login -p hack`)")
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GA2MODEL pipeline")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--tag", help="equipment TAG as in the file names")
    target.add_argument("--all", action="store_true", help="every TAG found in the data folder")
    parser.add_argument("--rev", default="all", help="rev1, rev2, ... or all (default)")
    parser.add_argument("--reader", choices=READERS, default="auto")
    parser.add_argument("--critic", choices=CRITIC_MODES, default="auto")
    parser.add_argument("--data", type=Path, default=DATA_DIR)
    parser.add_argument("--out", type=Path, default=OUTPUTS_DIR)
    args = parser.parse_args(argv)

    tags = discover(args.data)
    selected = list(tags.values()) if args.all else [tags.get(args.tag)]
    if not selected or selected[0] is None:
        print(f"TAG {args.tag!r} not found in {args.data} (found: {sorted(tags)})")
        return 1
    reader = resolve_reader(args.reader)
    warn_unused_notes(reader)
    critic = resolve_critic(args.critic)
    for docs in selected:
        revisions = docs.revisions if args.rev == "all" else [args.rev]
        run_tag(docs, revisions, reader, args.out, critic)
    return 0


if __name__ == "__main__":
    sys.exit(main())
