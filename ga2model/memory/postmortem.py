"""Post-mortem: learn from what engineers decided, after the fact. Never part of the pipeline.

Starts when an engineer saves a decision in the viewer (in the background, one run at a time),
or by hand. With no engineer decisions it finds nothing and calls nothing. It reads every
`review_log.jsonl` (approve = the reading was right, correct = it was wrong) and writes, without
changing any code or output:

1. confidence calibration per reading method: stated confidence vs how often it was right;
2. failure groups (field + method) with their corrections; once a group has MIN_GROUP of them, a
   rule fix proposed by one model call and accepted or rejected by a second, reviewer call, both
   on the examples only. A group's proposal is kept until the group grows: no repeated calls.

    uv run python -m ga2model.memory.postmortem --outputs outputs/tr [--no-model]
"""

from __future__ import annotations

import argparse
import json
import threading
from collections import defaultdict
from pathlib import Path

from ga2model.config import OUTPUTS_DIR, VLM_MODEL
from ga2model.review import REVIEW_LOG_FILE

REPORT_DIR = "postmortem"
MAX_GROUPS = 5
MIN_GROUP = 2  # corrections of one failure before asking for a rule fix
MAX_EXAMPLES = 6
MAX_TOKENS = 800

CRITIC = """You review an extraction rule of a GA drawing reader after engineers corrected it.
Below are corrections of one field read by one method: what the rules read (with the drawing
text it came from) and what the engineer set. Say in one short paragraph why the rule failed and
propose one concrete rule change. Use only these examples; do not invent drawings or values.
Answer JSON: {"diagnosis": "...", "rule_change": "..."}"""

REVIEWER = """You review a proposed rule change for a GA drawing reader. Accept it only if every
example below supports it and it would not obviously break other drawings. Answer JSON:
{"accepted": true|false, "reason": "..."}"""


def _decisions(outputs: Path) -> list[dict]:
    found = []
    for log in sorted(outputs.glob(f"*/*/{REVIEW_LOG_FILE}")):
        tag, rev = log.parent.parent.name, log.parent.name
        for line in log.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line) if line.strip() else None
            if not entry or entry["action"] not in ("approve", "correct") or not entry["before"]:
                continue
            before = entry["before"]
            source = (before.get("sources") or [{}])[0]
            found.append(
                {
                    "tag": tag,
                    "revision": rev,
                    "path": entry["path"],
                    "field": entry["path"].split(".")[-1],
                    "method": source.get("method", "none"),
                    "raw_text": source.get("raw_text", ""),
                    "confidence": before.get("confidence", 0.0),
                    "read": before.get("value"),
                    "set": entry["value"],
                    "right": entry["action"] == "approve",
                }
            )
    return found


def calibration(decisions: list[dict]) -> list[dict]:
    by_method: dict[str, list[dict]] = defaultdict(list)
    for d in decisions:
        by_method[d["method"]].append(d)
    rows = []
    for method, items in sorted(by_method.items()):
        stated = sum(d["confidence"] for d in items) / len(items)
        observed = sum(d["right"] for d in items) / len(items)
        rows.append(
            {
                "method": method,
                "n": len(items),
                "stated": round(stated, 3),
                "observed": round(observed, 3),
                "gap": round(stated - observed, 3),
            }
        )
    return rows


def failure_groups(decisions: list[dict]) -> list[tuple[tuple[str, str], list[dict]]]:
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for d in decisions:
        if not d["right"]:
            groups[d["field"], d["method"]].append(d)
    return sorted(groups.items(), key=lambda g: -len(g[1]))[:MAX_GROUPS]


def _ask(system: str, examples: str) -> dict:
    from ga2model.extract.readers.local_vlm import _answer_text, _post

    payload = {
        "model": VLM_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": examples + "\n\nAnswer with only the JSON object."},
        ],
        "max_tokens": MAX_TOKENS,
    }
    try:
        return json.loads(_answer_text(_post(payload)))
    except (OSError, ValueError) as err:
        return {"error": f"{type(err).__name__}: {err}"}


def _examples(items: list[dict]) -> str:
    return "\n".join(
        f"- {d['tag']} {d['revision']} {d['path']}: read {d['read']!r} from "
        f"“{d['raw_text'][:120]}”; engineer set {d['set']!r}"
        for d in items[:MAX_EXAMPLES]
    )


def _previous(out: Path) -> dict[str, dict]:
    """Groups of the last report by `field|method|n`: a proposal stands until its group grows."""
    path = out / "report.json"
    if not path.exists():
        return {}
    groups = json.loads(path.read_text(encoding="utf-8")).get("groups", [])
    return {f"{g['field']}|{g['method']}|{g['n']}": g for g in groups}


def run(outputs: Path, use_model: bool) -> Path:
    out = outputs / REPORT_DIR
    previous = _previous(out)
    decisions = _decisions(outputs)
    lines = [f"# Post-mortem of {outputs}", "", f"{len(decisions)} engineer decisions.", ""]
    lines += ["## Confidence calibration", "", "| method | n | stated | observed | gap |"]
    lines += ["|---|---|---|---|---|"]
    cal = calibration(decisions)
    lines += [
        f"| {r['method']} | {r['n']} | {r['stated']} | {r['observed']} | {r['gap']} |" for r in cal
    ]
    lines += ["", "## Failure groups", ""]
    groups = []
    for (field, method), items in failure_groups(decisions):
        examples = _examples(items)
        known = previous.get(f"{field}|{method}|{len(items)}", {})
        proposal, verdict = known.get("proposal", {}), known.get("review", {})
        if use_model and not proposal and len(items) >= MIN_GROUP:
            proposal = _ask(CRITIC, examples)
            verdict = _ask(REVIEWER, f"{examples}\n\nProposal: {json.dumps(proposal)}")
        groups.append({"field": field, "method": method, "n": len(items), "proposal": proposal,
                       "review": verdict})  # fmt: skip
        lines += [f"### {field} read by {method} ({len(items)} corrections)", "", examples, ""]
        if proposal:
            lines += [f"**Proposal:** {json.dumps(proposal, ensure_ascii=False)}", ""]
            lines += [f"**Reviewer:** {json.dumps(verdict, ensure_ascii=False)}", ""]
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    (out / "report.json").write_text(
        json.dumps({"calibration": cal, "groups": groups}, indent=1, ensure_ascii=False)
    )
    return out / "report.md"


_lock = threading.Lock()


def trigger(outputs: Path) -> None:
    """Run the post-mortem in the background after an engineer's decision; a run already going
    is left to finish (the next decision starts the next one)."""
    if not _lock.acquire(blocking=False):
        return

    def work() -> None:
        try:
            run(outputs, use_model=True)
        finally:
            _lock.release()

    threading.Thread(target=work, daemon=True).start()


def main() -> None:
    parser = argparse.ArgumentParser(description="Post-mortem of engineer review decisions")
    parser.add_argument("--outputs", type=Path, default=OUTPUTS_DIR)
    parser.add_argument("--no-model", action="store_true")
    args = parser.parse_args()
    print(run(args.outputs, not args.no_model))


if __name__ == "__main__":
    main()
