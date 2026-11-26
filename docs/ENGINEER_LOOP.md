# Engineer loop: chat, preview, confirm, learn

The engineer reviews the draft in the viewer, explains what is wrong (text or voice), sees a
preview, and confirms with a tick or by saying "confirmado". Only then is anything kept, and
each confirmed change goes where it belongs:

```
viewer chat ──► agent (Claude API, Tool Runner) ──► pending proposals ──► preview (_preview/<session>)
                                                                              │ engineer ✓ / "confirmado"
              ┌──────────────────────────────┬────────────────────────────────┴──────────────┐
              ▼                              ▼                                               ▼
   directive (memory/episodes)     wiki entry (memory/wiki)                       rule task (memory/episodes)
   set / default / carry_from_rev  label / header / format / datum / layout       for the patch agent + a person
   applied on every publish        guards 1-4, then eval gate (guard 5)
   (deterministic, no model)       ──► word reader: notes for the page only
```

## Pieces

| Piece | File | What it does |
|---|---|---|
| Episodes + directives | `ga2model/memory/episodes.py`, `apply.py` | Append-only store; `apply_memory` runs in `pipeline.publish`, before review decisions |
| Sessions | `ga2model/memory/session.py` | Pending proposals, preview build, confirm (routes each proposal), discard |
| Chat agent | `ga2model/memory/agent.py` | Claude Opus 5.5, Tool Runner; tools: summary, get_value_info, find_text, propose_directive / wiki / rule, preview |
| Viewer chat | `viewer/chat_api.py`, `viewer/static/chat.js`, `chat.css` | Chat panel, mic (browser speech), preview meshes, ✓ / ✗ |
| Drawing wiki | `ga2model/memory/wiki.py` | Typed entries with triggers; admission guards; `notes_for(page)` |
| Generaliser hook | `ga2model/extract/readers/word_reader.py` | Adds the page's validated notes to its prompt (max 8 notes, 1500 chars) |
| Evaluation gate | `eval/wiki_gate.py` | Word reader with vs without the entry on its tags + BF-C-0003; validated only with 0 regressions |
| CLI | `python -m ga2model.memory` | episodes, sessions, wiki, retire |

## Rules that keep the agent from inventing or overfitting

1. **Nothing is kept without the engineer.** The agent only adds pending proposals; the confirm
   endpoint is called by the ✓ button or the literal word, never decided by the model.
2. **Tools enforce the rules, not just the prompt.** A directive needs an existing field path and
   a stated value; a wiki entry needs triggers printed in this equipment's documents, a short
   general statement and no equipment value (4+ digit numbers are rejected).
3. **The prompt does not grow with the knowledge.** The chat agent's system prompt is fixed. The
   generaliser sees only validated notes whose triggers are on the page it reads, capped at
   8 notes / 1500 characters; a page with no relevant note keeps its cached answer.
4. **Duplicates merge, contradictions stop.** Same type + key + statement: evidence is merged.
   Same type + key, other statement: the new entry is kept as `conflict` for a person.
5. **Every wiki entry is measured before it is used.** `eval.wiki_gate` runs the word reader with
   and without it; one regression keeps it a `candidate`.
6. **Everything can be undone.** Append-only history; `python -m ga2model.memory retire <id>`.
7. **Equipment facts are directives, drawing knowledge is wiki.** "This column is 18 mm" is a
   directive for that TAG; "'P. DIS.' is the design pressure" is a wiki entry for every drawing.

## Running it

```bash
export ANTHROPIC_API_KEY=...            # or `ant auth login`; never in git
GA2MODEL_OUTPUTS=outputs/tr GA2MODEL_DATA=data/tr uv run uvicorn viewer.app:app --port 8000
uv run python -m ga2model.memory wiki   # what the engineers taught
uv run python -m eval.wiki_gate <id>    # measure a candidate entry (calls the model)
```

## Experiments to iterate on

| Question | How to measure |
|---|---|
| Does a confirmed entry help other drawings? | `eval.wiki_gate` on tags not in its evidence (`--tags`) |
| Does the wiki overfit as it grows? | Replay the gate for all validated entries on the public set (`data/public`) and the synthgen held-out family; retire entries that regress |
| How many notes per page are useful? | Sweep `MAX_NOTES` / `MAX_NOTE_CHARS` in `wiki.py` with `eval.run --reader rules+words` |
| Can wiki knowledge become rules? | `label_alias` / `header_alias` entries validated on 3+ equipments are candidates for `extract/vocab.py` (rule task) |
| Does the vision reader learn it? | Turn validated label/header aliases into `eval/synthgen.py` wordings and rebuild the fine-tuning dataset |

## Not done yet

- Patch agent for rule tasks (worktree + ruff + eval.check + `.patch` for review).
- Feeding validated aliases into `eval/synthgen.py` wordings automatically.
- Usage counters on wiki notes (which notes were shown and whether the field was right).
