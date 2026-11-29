# Engineer loop: chat, preview, confirm, learn

The engineer reviews the draft in the viewer, explains what is wrong (text or voice), sees a
preview, and confirms with a tick or by saying "confirmado". Only then is anything kept, and
each confirmed change goes where it belongs:

```
voice / text ──► interpreter (one Databricks Haiku call, strict JSON) ──► cards ──► code validators
                                                                                     │ survivors
                                              preview (_preview/<session>) ◄── pending proposals
                                                     │ engineer ✓ / "confirmado"
               ┌─────────────────────────────────────┼──────────────────────────────────────┐
               ▼                                     ▼                                      ▼
   directive (memory/episodes)        knowledge card (memory/wiki, files)       diffy decision commit
   set / default / carry_from_rev     guards 2-4, trigger index, log.jsonl      (words + cards + result),
   applied on every publish           ──► word reader (opt-in, new extraction   parent of the next
   (deterministic, no model)              only): notes for the page, cites ids   revision commit
```

## Directives and notes do different things

- **Directives** change published values. Every publish rebuilds a revision from its base snapshot
  (`<rev>/base.json`: what the extraction read, before any memory or review decision), then
  applies the active directives, the inheritance from the previous revision, the engineer's
  review decisions and the derived values. Retiring a directive and republishing gives back
  exactly what the base and the remaining memory give. `carry_from_revision` copies what the
  other revision *read* (its base), never its published values.
- **Knowledge notes** never change a published value by themselves. Only the word reader reads
  them (`--reader rules+words`), and only in a new extraction; `auto` and `rules` do not: a
  pipeline run says how many validated notes it left unused, and confirming a note says so too. A
  confirmed `label_alias` note also proposes a learned rule (next section), which is how it can
  reach the default readers.
- **Approvals** approve the value they were given to. If a later republish gives another value (a
  directive retired since), that value stays a draft, in the queue, saying what was approved; a
  signed revision with such a value goes back to DRAFT. An approval older than the review log has
  no record of its value and still approves the current one.
- **Outputs made before base snapshots existed** cannot be rebuilt without old memory or review
  effects. The viewer (HTTP 409), the chat and the CLI refuse to republish them and give the
  command to extract them again.

## Learned rules: confirmed feedback that changes later extractions

```
engineer confirms -> candidate rule -> evaluation gate -> a person approves -> active, versioned rule
```

- **Where candidates come from.** A confirmed chat card `label_alias` on a field read by label
  (`P. DIS.` is the design pressure), and a post-mortem rule proposal the reviewer accepted with a
  declarative `alias`. They stay in memory (`<memory>/rules.jsonl`), never active by themselves.
- **Declarative only, for now.** A rule is data: another printed label for a field
  (`ga2model/extract/learned_rules.json`, read by `extract/vocab.py`). Code checks it first: a
  field read by label, 1-6 printed words, no tag, equipment number or file name, not already a
  label. The same feedback again only adds evidence; a label of another field is a `conflict` for
  a person. A post-mortem proposal that needs new code never becomes a rule (no code is generated
  or applied).
- **The engineer's value.** Each piece of evidence keeps the value and unit the engineer confirmed
  for that field in that revision, when they did: a `set` directive on it in the same chat
  confirmation, or a correction of it in the review. A label card alone carries no value, and one
  is never taken from a model or from what the candidate rule reads. Evidence added later keeps
  its own value; two different values for one revision are a conflict for a person.
- **The gate** (`python -m ga2model.memory rules gate <id>`) runs with the rule and without it, on
  the same inputs, reader (rules) and cached answers, each side in its own folders:
  - the feedback's drawing must be read through the rule, with the confirmed value and unit after
    the pipeline's own unit parsing (a relative tolerance of 1e-3 only when it converted units);
  - `eval.check`: no field right without the rule and wrong with it (BROKEN);
  - `eval.run` + `eval.compare` on the dev and held-out vessels: no WORSE metric, no REGRESSED
    truth field, every vessel, revision and truth field scored on both sides;
  - lint passes.

  It fails closed. A rule becomes `gated` only when every step ran cleanly on both sides and found
  nothing. It becomes `failed` when it was measured wrong or something breaks only with it (a crash,
  a missing report, a vessel error, an unscored revision or field). It stays a `candidate`, with the
  reason in its record, when the evaluation cannot be trusted: a failure on the side without the
  rule, lint, nothing scored, no value confirmed by the engineer, or the TR data and answer keys
  missing. Synthetic data alone never activates a rule.
- **Approval** (`rules approve <id> --by <name>`) is the only way to activate one: it writes it into
  the rules file in the repo, with its source decision, evidence, gate results, approver and date.
  The change is then reviewed and committed like any code change.
- **Traceable.** A value read through a rule names it in its source (`rule: <id>@<file version>`),
  each version commit stamps `rules_version`, and `diffy why <TAG> <rev> <path>` goes from the
  value to the rule, who approved it, the engineer's words and their decision commit.
- **Retiring** (`rules retire <id> --by <name>`) keeps the rule in the file as `retired` and lists
  the equipment read through it. Rules are reading, so it shows on a **new extraction** (`pipeline
  --tag <TAG>`), not on a republish; the engineer's review decisions are replayed on it.
- **Knowledge notes in the default flow.** A confirmed `label_alias` note reaches `auto` and `rules`
  through this path (candidate rule, gate, approval), deterministically. Other note classes stay
  for the opt-in word reader.

## The card contract (`ga2model/memory/contract.py`)

The interpreter may only produce cards; the knowledge base only stores cards.
- `directive`: `set` / `default` / `carry_from_revision` on a schema path, with a scope.
- `knowledge`: `label_alias`, `header_alias`, `value_format`, `datum_convention`, `layout_hint`,
  `equipment_convention`, with `triggers` (words as printed) and a short general `statement`.
- Every card carries `quote`: the engineer's literal words. No quote, no card.

## Pieces

| Piece | File | What it does |
|---|---|---|
| Contract | `ga2model/memory/contract.py` | `Card`, `Interpretation`, the strict answer schema |
| Interpreter | `ga2model/memory/agent.py` | One request with code-built context (values, valid paths, revisions, drawing lines with the engineer's words); validates every card |
| Sessions | `ga2model/memory/session.py` | Pending proposals, preview, confirm (routes cards + diffy decision commit), discard |
| Episodes + directives | `ga2model/memory/episodes.py`, `apply.py` | Append-only store; `apply_memory` runs in `pipeline.publish` |
| Knowledge base | `ga2model/memory/wiki.py` | `knowledge/<class>/<key>/<id>.md` (JSON header + readable text), `log.jsonl` (its length = knowledge version), `usage.jsonl`, n-gram trigger index |
| Generaliser | `ga2model/extract/readers/word_reader.py` | Page notes in the prompt (max 8 / 1500 chars); answers cite note ids, only shown ids kept, stored in `Source.notes` |
| Versioning | `ga2model/versioning` | decision commits, `knowledge_version` in revision commits, `why` |
| Viewer chat | `viewer/chat_api.py`, `viewer/static/chat.js` | Chat panel, mic (browser speech), preview meshes, ✓ / ✗ |
| Evaluation gate | `eval/wiki_gate.py` | Word reader with vs without an entry; validated only with 0 regressions |
| Learned rules | `ga2model/memory/rules.py`, `ga2model/extract/learned.py` | Candidates, code checks, evaluation gate, approval, retirement; the active rules file read by the vocabulary |
| CLI | `python -m ga2model.memory` | episodes, sessions, wiki, stats [--retire], retire, rules [list / gate / approve / retire] |

## Rules that keep the agents from inventing or over-interpreting

1. **Nothing is kept without the engineer.** Confirmation is the ✓ button or the literal word,
   never decided by the model.
2. **Code decides, the model proposes.** A card must quote the engineer; a directive needs an
   existing path and a value that is in the quote; a knowledge card needs triggers printed in
   this equipment's documents, a short general statement and no 4+ digit numbers. Rejected cards
   are listed back to the engineer. The preview text is built by code.
3. **No model manages the knowledge base.** Merge of duplicates, conflict queue, versioning,
   counters and retirement are code.
4. **The prompts do not grow with the knowledge.** The generaliser sees only validated notes whose
   triggers are on its page; a page with no relevant note keeps its cached answer.
5. **Notes are hints, not values.** The reader still answers with word ids from the page; the
   note ids it cites are checked against the ones it was shown.
6. **Traceable.** `diffy why <TAG> <rev> <path>` goes from a value to the directive or notes
   behind it, to the decision commit and the engineer's words.
7. **Everything can be undone.** Append-only logs. `python -m ga2model.memory retire <id>` retires
   a directive and republishes, from their base snapshots, every output whose values it changed
   (revisions in order, version commits, deltas). Undoing a review decision rebuilds from the base
   too, so a value never comes back from a decision or a directive that no longer stands.

## Running it

```bash
# the interpreter uses the Databricks endpoint of the readers (GA2MODEL_VLM_*, `databricks auth`)
GA2MODEL_OUTPUTS=outputs/tr GA2MODEL_DATA=data/tr uv run uvicorn viewer.app:app --port 8000
uv run python -m ga2model.memory wiki   # what the engineers taught
uv run python -m ga2model.memory stats  # notes shown / used
uv run python -m ga2model.versioning why BF-C-0003 rev1 shell.thickness
uv run python -m eval.wiki_gate <id>    # measure a candidate entry (calls the model)
```

## Experiments to iterate on

| Question | How to measure |
|---|---|
| Does a confirmed entry help other drawings? | `eval.wiki_gate` on tags not in its evidence (`--tags`) |
| Does the wiki overfit as it grows? | Replay the gate for all validated entries on the public set (`data/public`) and the synthgen held-out family; retire entries that regress |
| How many notes per page are useful? | Sweep `MAX_NOTES` / `MAX_NOTE_CHARS` in `wiki.py` with `eval.run --reader rules+words` |
| Can wiki knowledge become rules? | `label_alias` / `header_alias` entries validated on 3+ equipments are candidates for `extract/vocab.py` |
| Does the vision reader learn it? | Turn validated label/header aliases into `eval/synthgen.py` wordings and rebuild the fine-tuning dataset |

## Not done yet

- Feeding validated aliases into `eval/synthgen.py` wordings automatically.
- Harmful counter: notes used on a field the engineer later corrected.
