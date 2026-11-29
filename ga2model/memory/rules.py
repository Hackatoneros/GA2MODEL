"""Learned extraction rules: from an engineer's confirmed feedback to an active, versioned rule.

    engineer confirms -> candidate (code checks) -> evaluation gate -> a person approves -> active

- Candidates come from a confirmed chat card (`label_alias` on a field) and from a post-mortem
  rule proposal the reviewer accepted with a declarative alias. They live in the memory folder
  (`rules.jsonl`, append-only, latest snapshot wins): never in the code, never active.
- Code checks a candidate before anything runs: a known field, a label of 1-6 printed words, no
  equipment number, tag or file name, not already a label (of this field: nothing to learn; of
  another field: a conflict left for a person). The same feedback again merges its evidence.
- The gate evaluates the rule as data (another rules file, GA2MODEL_RULES_FILE) on the same inputs,
  reader (rules) and cache, against the rules of now: the example behind the feedback must be read
  through the rule, `eval.check` must show no new BROKEN line, `eval.run` + `eval.compare` on the
  dev and held-out vessels no WORSE metric and no REGRESSED truth field, and the rules file must
  load. Missing inputs leave it a candidate. Synthetic data alone never activates a rule.
- Only `approve` (with the approver's name) writes it, active, into the versioned rules file in
  the repo (ga2model/extract/learned_rules.json); the person then commits the diff. `retire` marks
  it retired there: it takes effect on the next extraction, not on a republish.

    uv run python -m ga2model.memory rules [list]
    uv run python -m ga2model.memory rules gate <id>
    uv run python -m ga2model.memory rules approve <id> --by <name>
    uv run python -m ga2model.memory rules retire <id> --by <name>
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from ga2model.config import CACHE_DIR, DATA_DIR, MEMORY_DIR, REPO_ROOT, RULES_FILE
from ga2model.extract.learned import KINDS, all_rules, reload, rules_version
from ga2model.extract.units import normalize
from ga2model.extract.vocab import BASE_FIELDS

CANDIDATES_FILE = "rules.jsonl"
MAX_LABEL_WORDS = 6
MIN_LABEL_CHARS = 2
EQUIPMENT_NUMBER = re.compile(r"\d{4,}")
DOCUMENT_NAME = re.compile(r"\.(?:PDF|XLSX?|IFC)\b|^(?:GAD|HDM|VESOR)_")
# The gate scores the dev and the held-out vessels (eval/sets.py): what the team tunes on, and
# what it never tunes on.
GATE_SETS = ("dev", "holdout")

Status = Literal["candidate", "gated", "failed", "conflict", "active", "retired"]


class Rule(BaseModel):
    id: str = Field(default_factory=lambda: "r-" + uuid.uuid4().hex[:6])
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    kind: Literal["label_alias"] = "label_alias"
    field: str
    label: str  # normalised, as printed
    status: Status = "candidate"
    source: dict = Field(default_factory=dict)  # from, decision commit, episode, quote
    evidence: list[dict] = Field(default_factory=list)  # tag, revision, document
    note: str = ""
    gate: dict = Field(default_factory=dict)
    approved_by: str | None = None
    approved_at: str | None = None

    def key(self) -> tuple[str, str]:
        return self.field, self.label


class RuleStore:
    def __init__(self, folder: Path = MEMORY_DIR) -> None:
        self.path = folder / CANDIDATES_FILE

    def rules(self) -> dict[str, Rule]:
        if not self.path.exists():
            return {}
        latest = {}
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rule = Rule.model_validate_json(line)
                latest[rule.id] = rule
        return latest

    def save(self, rule: Rule) -> Rule:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(rule.model_dump_json() + "\n")
        return rule


def _known_labels() -> dict[str, str]:
    """Label -> field of the labels the rules already read (vocab) and of the active rules."""
    known = {label: spec.path for spec in BASE_FIELDS for label in spec.labels}
    known |= {r["label"]: r["field"] for r in all_rules() if r.get("status") == "active"}
    return known


def check_rule(rule: Rule) -> str | None:
    """Why a rule cannot be learnt, or None. A label must be general: printed words, no value
    or name of one equipment, of one drawing or of one file."""
    if rule.kind not in KINDS:
        return f"unknown kind {rule.kind}"
    if rule.field not in {spec.path for spec in BASE_FIELDS}:
        return f"{rule.field} is not a field read by label"
    words = rule.label.split()
    if not 1 <= len(words) <= MAX_LABEL_WORDS:
        return f"a label has 1 to {MAX_LABEL_WORDS} words"
    if sum(c.isalnum() for c in rule.label) < MIN_LABEL_CHARS or not re.search("[A-Z]", rule.label):
        return "a label needs letters"
    if EQUIPMENT_NUMBER.search(rule.label) or DOCUMENT_NAME.search(rule.label):
        return "a label must not hold an equipment number or a file name"
    tags = {normalize(e["tag"]) for e in rule.evidence if e.get("tag")}
    if any(tag and tag in rule.label for tag in tags):
        return "a label must not hold the equipment's tag"
    return None


def propose(
    field: str, label: str, source: dict, evidence: list[dict], store: RuleStore | None = None
) -> tuple[Rule | None, str]:
    """A candidate rule from confirmed feedback, or why there is none. Never active."""
    store = store or RuleStore()
    rule = Rule(field=field, label=normalize(label).strip(" :"), source=source, evidence=evidence)
    if error := check_rule(rule):
        return None, f"no rule: {error}"
    known = _known_labels().get(rule.label)
    if known == rule.field:
        return None, f"no rule: {rule.field} is already read from {rule.label!r}"
    rules = store.rules().values()
    same = next((r for r in rules if r.key() == rule.key() and r.status != "retired"), None)
    if same:
        clash = _merge_evidence(same, evidence)
        if clash:
            same.status, same.note = "conflict", clash
        store.save(same)
        return same, f"rule {same.id}: same feedback again, evidence added ({same.status})"
    other = known or next(
        (r.field for r in rules if r.label == rule.label and r.status in ("candidate", "gated")),
        None,
    )
    if other:
        rule.status, rule.note = "conflict", f"{rule.label!r} is also a label of {other}"
        store.save(rule)
        return rule, f"rule {rule.id}: conflict, left for a person ({rule.note})"
    store.save(rule)
    return rule, f"rule {rule.id}: candidate ({rule.field} from {rule.label!r}), not active"


def _same_place(a: dict, b: dict) -> bool:
    return (a.get("tag"), a.get("revision")) == (b.get("tag"), b.get("revision"))


def _merge_evidence(rule: Rule, evidence: list[dict]) -> str | None:
    """Add evidence to a rule, each keeping its own confirmed value. Two different confirmed
    values for the same equipment revision are a conflict for a person (returned)."""
    for new in evidence:
        old = next((e for e in rule.evidence if _same_place(e, new)), None)
        if old is None:
            rule.evidence.append(new)
        elif new.get("expected") and old.get("expected") and new["expected"] != old["expected"]:
            place = f"{new.get('tag')} {new.get('revision')}"
            both = f"{old['expected']}, {new['expected']}"
            return f"two confirmed values for {rule.field} in {place}: {both}"
        elif new.get("expected") and not old.get("expected"):
            old["expected"] = new["expected"]
    return None


def confirmed_value(field: str, cards: list, rev_dir: Path | None) -> dict | None:
    """The value and unit the engineer confirmed for a field, if they did: a `set` directive on
    it in the same confirmation, else a correction of it in that revision's review. Never what a
    model or the candidate rule reads."""
    for card in cards:
        card = card if isinstance(card, dict) else card.model_dump()
        if (
            card.get("kind") == "directive"
            and card.get("type") == "set"
            and card.get("key") == field
        ):
            return {
                "value": card["value"],
                "unit": card.get("unit") or "",
                "from": "chat directive",
            }
    review = rev_dir / "review.json" if rev_dir else None
    if review and review.exists():
        decision = json.loads(review.read_text(encoding="utf-8")).get(field, {})
        if decision.get("action") == "correct":
            return {"value": str(decision["value"]), "unit": "", "from": "review correction"}
    return None


# ---------- the gate ----------
def _rules_file(path: Path, extra: Rule | None) -> Path:
    rules = [dict(r) for r in all_rules()]
    if extra is not None:
        rules.append({**json.loads(extra.model_dump_json()), "status": "active"})
    path.write_text(json.dumps({"rules": rules}, indent=2) + "\n", encoding="utf-8")
    return path


def _env(rules_file: Path, outputs: Path) -> dict[str, str]:
    """A run on the same inputs and cached answers, with this rules file and no memory."""
    return {
        **os.environ,
        "GA2MODEL_RULES_FILE": str(rules_file),
        "GA2MODEL_OUTPUTS": str(outputs),
        "GA2MODEL_CACHE": str(CACHE_DIR),
        "GA2MODEL_MEMORY": str(outputs / "memory"),
        "GA2MODEL_DATA": str(DATA_DIR),
        "PYTHONPATH": str(REPO_ROOT),
    }


def _run(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, *args], env=env, cwd=REPO_ROOT, capture_output=True, text=True
    )


def _read_field(out: Path, tag: str, rev: str, field: str) -> dict | None:
    path = out / tag / rev / "base.json"
    if not path.exists():
        return None
    node = json.loads(path.read_text(encoding="utf-8"))
    for part in field.split("."):
        node = node.get(part, {}) if isinstance(node, dict) else {}
    return node or None


class _Findings:
    """What the gate found. `failures`: the rule was measured and is wrong, or something fails
    only with it (it becomes `failed`). `problems`: the evaluation could not be trusted (a crash
    or a gap on the baseline side, lint, nothing scored): the rule stays a candidate."""

    def __init__(self) -> None:
        self.failures: list[str] = []
        self.problems: list[str] = []

    def side(self, side: str, text: str) -> None:
        if side == "candidate":
            self.failures.append(f"with the rule: {text}")
        else:
            self.problems.append(f"without the rule: {text}")


def _example(rule: Rule, envs: dict[str, dict], work: Path, found: _Findings) -> dict:
    """The feedback's own drawings, extracted with and without the rule."""
    examples = {}
    for e in rule.evidence:
        name = f"{e['tag']} {e['revision']}"
        reads = {}
        for side, env in envs.items():
            out = work / f"example_{side}"
            args = ["-m", "ga2model.pipeline", "--tag", e["tag"], "--rev", e["revision"]]
            done = _run([*args, "--reader", "rules", "--critic", "off", "--out", str(out)], env)
            if done.returncode != 0 or not (out / e["tag"] / e["revision"] / "base.json").exists():
                found.side(side, f"the extraction of {name} failed (exit {done.returncode})")
            reads[side] = _read_field(out, e["tag"], e["revision"], rule.field)
        after = reads["candidate"] or {}
        by_rule = any(str(s.get("rule", "")).startswith(rule.id) for s in after.get("sources", []))
        expected = _expected(rule.field, e.get("expected"))
        examples[name] = {
            "before": (reads["baseline"] or {}).get("value"),
            "after": after.get("value"),
            "after_unit": after.get("unit"),
            "read_by_rule": by_rule,
            "expected": expected,
            "matches": expected is not None and _matches(after, expected),
        }
        if expected is None:
            found.problems.append(f"no value confirmed by the engineer for {rule.field} in {name}")
    return examples


# Numbers the parser converted (kg/cm2 -> barg) are compared to this relative tolerance; values
# in the field's own unit must be equal.
CONVERTED_TOLERANCE = 1e-3


def _expected(field: str, confirmed: dict | None) -> dict | None:
    """The confirmed value normalised like the pipeline reads it (layout.parse_field)."""
    from ga2model.extract.layout import parse_field

    spec = next((s for s in BASE_FIELDS if s.path == field), None)
    if not confirmed or spec is None:
        return None
    text = f"{confirmed['value']} {confirmed.get('unit') or ''}".strip()
    parsed = parse_field(spec, text)
    if parsed is None:
        return None
    value, unit = parsed
    raw = confirmed["value"].replace(",", ".") if isinstance(confirmed["value"], str) else ""
    converted = (
        isinstance(value, float) and raw.replace(".", "", 1).isdigit() and float(raw) != value
    )
    return {"value": value, "unit": unit, "converted": converted}


def _matches(read: dict, expected: dict) -> bool:
    if read.get("unit") != expected["unit"]:
        return False
    value, wanted = read.get("value"), expected["value"]
    if isinstance(value, int | float) and isinstance(wanted, int | float) and expected["converted"]:
        return abs(value - wanted) <= CONVERTED_TOLERANCE * max(abs(wanted), 1.0)
    return value == wanted


def _check(envs: dict[str, dict], work: Path, found: _Findings) -> list[str]:
    """eval.check (hand-read answers) with and without the rule, each in its own folder: the
    fields that were right without the rule and are not with it (BROKEN)."""
    results = {}
    for side, env in envs.items():
        out = work / f"check_{side}"
        done = _run(["-m", "eval.check", "--reader", "rules", "--out", str(out)], env)
        path = out / "results.json"
        if done.returncode != 0 or not path.exists():
            found.side(
                side, f"eval.check failed (exit {done.returncode}, results: {path.exists()})"
            )
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if not sum(len(entry["fields"]) for entry in data["tags"].values()):
            found.problems.append(f"eval.check scored no field ({side})")
            continue
        results[side] = data["tags"]
    if len(results) < 2:
        return []
    base, cand = results["baseline"], results["candidate"]
    for key in sorted(set(base) - set(cand)):
        found.side("candidate", f"eval.check did not score {key}")
    for key in sorted(set(cand) - set(base)):
        found.side("baseline", f"eval.check did not score {key}")
    broken = []
    for key in sorted(set(base) & set(cand)):
        before = {f["path"]: f for f in base[key]["fields"]}
        after = {f["path"]: f for f in cand[key]["fields"]}
        for path in sorted(set(before) - set(after)):
            found.side("candidate", f"eval.check did not score {key} {path}")
        for path in sorted(set(before) & set(after)):
            old, new = before[path], after[path]
            if old["status"] != new["status"] and new["status"] != "ok":
                broken.append(f"BROKEN {key} `{path}`: {old['status']} ({old['found']}) -> "
                              f"{new['status']} ({new['found']})")  # fmt: skip
    return broken


def _truth_keys(report: dict) -> set[tuple[str, str, str]]:
    """(tag, revision, path) of every truth field an eval.run report scored."""
    return {
        (res["tag"], rev, row["path"])
        for res in report["truth"]
        for rev, entry in res["revisions"].items()
        for row in entry.get("rows", [])
    }


def _compare(envs: dict[str, dict], work: Path, found: _Findings) -> dict:
    """eval.run on the dev and held-out vessels with and without the rule, eval.compare's
    verdicts: health metrics that got WORSE, truth fields REGRESSED, core values that changed.
    Every vessel and revision must be scored on both sides, without errors."""
    from eval.compare import (
        compare_summary,
        compare_tags,
        compare_truth,
        compare_values,
    )
    from eval.sets import EVAL_SETS

    tags = [tag for name in GATE_SETS for tag in EVAL_SETS[name]]
    runs, reports = {}, {}
    for side, env in envs.items():
        label = f"gate-{side}"
        done = _run(["-m", "eval.run", "--label", label, "--reader", "rules", "--tags", *tags], env)
        dirs = sorted((work / "runs" / "eval" / "runs").glob(f"*_{label}"))
        if done.returncode != 0 or len(dirs) != 1 or not (dirs[0] / "report.json").exists():
            found.side(side, f"eval.run failed (exit {done.returncode}, {len(dirs)} run folder(s))")
            continue
        report = json.loads((dirs[0] / "report.json").read_text(encoding="utf-8"))
        errors = sorted(t for t, h in report["health"].items() if "error" in h)
        absent = sorted(set(tags) - set(report["health"]))
        if errors or absent:
            found.side(side, f"eval.run failed on {', '.join(errors + absent)}")
            continue
        if not _truth_keys(report):
            found.problems.append(f"eval.run scored no truth field ({side})")
            continue
        runs[side], reports[side] = dirs[0], report
    if len(reports) < 2:
        return {}
    a, b = reports["baseline"], reports["candidate"]
    for tag in tags:
        lost = set(a["health"][tag]["revisions"]) - set(b["health"][tag]["revisions"])
        if lost:
            found.side("candidate", f"eval.run did not score {tag} {', '.join(sorted(lost))}")
    unscored = sorted(_truth_keys(a) - _truth_keys(b))
    if unscored:
        found.side("candidate", f"{len(unscored)} truth field(s) not scored, as {unscored[0]}")
    lines = compare_summary(a, b) + compare_tags(a, b)
    return {
        "worse": [line for line in lines if "WORSE" in line],
        "regressed": [line for line in compare_truth(a, b) if "REGRESSED" in line],
        "changed": compare_values(runs["baseline"], runs["candidate"]),
    }


def _missing_inputs(rule: Rule) -> list[str]:
    from eval.sets import ANSWERS_DIR, TR_DIR
    from ga2model.ingest import discover

    missing = [str(p) for p in (TR_DIR, ANSWERS_DIR) if not p.exists()]
    docs = discover(DATA_DIR)
    missing += [
        f"documents of {e['tag']} {e['revision']}"
        for e in rule.evidence
        if e["tag"] not in docs or e["revision"] not in docs[e["tag"]].ga
    ]
    return missing


def gate(rule_id: str, store: RuleStore | None = None) -> Rule:
    """Evaluate a candidate rule. It becomes `gated` (ready for approval) only when every step ran
    cleanly on both sides and found nothing; `failed` when it was measured wrong or something
    fails only with it; it stays a candidate when inputs are missing or the evaluation could not
    be trusted (see _Findings). Nothing becomes active here."""
    store = store or RuleStore()
    rule = store.rules()[rule_id]
    if rule.status not in ("candidate", "failed"):
        raise SystemExit(f"{rule_id} is {rule.status}: only candidates go through the gate")
    missing = _missing_inputs(rule)
    if missing:
        rule.gate = {"result": "missing inputs", "missing": missing}
        return store.save(rule)
    found = _Findings()
    with tempfile.TemporaryDirectory(prefix="rules-gate-") as tmp:
        work = Path(tmp)
        envs = {
            "baseline": _env(_rules_file(work / "baseline.json", None), work / "runs"),
            "candidate": _env(_rules_file(work / "candidate.json", rule), work / "runs"),
        }
        example = _example(rule, envs, work, found)
        broken = _check(envs, work, found)
        compared = _compare(envs, work, found)
        lint = _run(["-m", "ruff", "check", "."], envs["baseline"]).returncode == 0
    for name, e in example.items():
        if e["expected"] is None:
            continue  # no confirmed value: a problem, the rule stays a candidate
        if not e["read_by_rule"]:
            found.failures.append(f"{name}: {rule.field} is not read through the rule")
        elif not e["matches"]:
            wanted = f"{e['expected']['value']} {e['expected']['unit']}"
            found.failures.append(
                f"{name}: the rule reads {e['after']} {e['after_unit']}, "
                f"the engineer confirmed {wanted}"
            )
    if not example:
        found.problems.append("the rule has no evidence to check")
    if not lint:
        found.problems.append("lint fails (the code, not the rule)")
    found.failures += [*broken, *compared.get("worse", []), *compared.get("regressed", [])]
    result = "failed" if found.failures else "could not evaluate" if found.problems else "passed"
    rule.gate = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "against_rules": rules_version(),
        "example": example,
        "check_broken": broken,
        "compare": compared,
        "lint": lint,
        "result": result,
        "failures": found.failures,
        "problems": found.problems,
    }
    rule.status = {"passed": "gated", "failed": "failed"}.get(result, "candidate")
    return store.save(rule)


# ---------- a person's decision ----------
def _write_active(rules: list[dict]) -> None:
    RULES_FILE.write_text(json.dumps({"rules": rules}, indent=2) + "\n", encoding="utf-8")
    reload()


def approve(rule_id: str, by: str, store: RuleStore | None = None) -> Rule:
    """Write a gated rule, active, into the versioned rules file. Only a person calls this; the
    gate must have run against the rules file as it is now."""
    store = store or RuleStore()
    rule = store.rules()[rule_id]
    if not by.strip():
        raise SystemExit("approve needs the approver's name (--by)")
    if rule.status != "gated" or rule.gate.get("result") != "passed":
        raise SystemExit(
            f"{rule_id} is {rule.status}: only a rule that passed the gate is approved"
        )
    if rule.gate.get("against_rules") != rules_version():
        raise SystemExit(f"the rules changed since {rule_id} was gated: run the gate again")
    rule.status, rule.approved_by = "active", by.strip()
    rule.approved_at = datetime.now(UTC).isoformat(timespec="seconds")
    _write_active([*all_rules(), json.loads(rule.model_dump_json())])
    return store.save(rule)


def retire(rule_id: str, by: str, store: RuleStore | None = None) -> list[str]:
    """Mark an active rule retired in the rules file (kept for the record). Returns the tags whose
    outputs were read through it: they need a new extraction for the retirement to show."""
    store = store or RuleStore()
    rules = all_rules()
    if not any(r["id"] == rule_id and r["status"] == "active" for r in rules):
        raise SystemExit(f"{rule_id} is not an active rule")
    now = datetime.now(UTC).isoformat(timespec="seconds")
    for r in rules:
        if r["id"] == rule_id:
            r.update(status="retired", retired_by=by.strip(), retired_at=now)
    _write_active(rules)
    if rule_id in store.rules():
        rule = store.rules()[rule_id]
        rule.status = "retired"
        store.save(rule)
    return _read_through(rule_id)


def _read_through(rule_id: str) -> list[str]:
    from ga2model.config import OUTPUTS_DIR

    tags = []
    for base in sorted(OUTPUTS_DIR.glob("*/*/base.json")):
        if f'"rule": "{rule_id}@' in base.read_text(encoding="utf-8"):
            tags.append(base.parent.parent.name)
    return sorted(set(tags))
