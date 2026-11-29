<div align="center">

# GA2MODEL

### From vendor PDF drawings to a reviewed 3D model, with every number traceable

**The AI writes the draft. The engineer knows where to look.**

<p><a href="https://hackatoneros.github.io/ga2model-demo/"><img alt="Try the live demo" src="https://img.shields.io/badge/%E2%96%B6%20Try%20the%20live%20demo-2f7cf6?style=for-the-badge"></a>&nbsp;&nbsp;<a href="https://hackatoneros.github.io/ga2model-demo/video.html"><img alt="Watch the demo video" src="https://img.shields.io/badge/Watch%20the%20video-1d2433?style=for-the-badge"></a></p>

<sub>Built in three days at <b>IndesIAHack 2026</b> (ETSIT-UPM, Madrid) for the engineering challenge set by <b>Técnicas Reunidas</b>.</sub>

<br><br>

<table>
  <tr>
    <td align="center"><img src="docs/img/hero.gif" alt="A vertical vessel modelled from its vendor drawings, turning in the viewer" height="430"></td>
    <td align="center"><img src="docs/img/modes.gif" alt="The same vessel in the viewer's modes: 3D model, confidence, review and rev1 to rev2 changes" height="430"></td>
  </tr>
  <tr>
    <td align="center"><sub>A vertical vessel, built from its GA drawing and data sheet</sub></td>
    <td align="center"><sub>The same vessel: confidence, review, and what changed in rev2</sub></td>
  </tr>
</table>

</div>

---

## The problem

Every piece of equipment in a plant (vessels, columns, tanks) arrives from its vendor as a
**General Arrangement drawing in PDF** plus a mechanical data sheet. Before it can enter the
plant's 3D model, an engineer reads the drawing and **types every dimension by hand**: shell
diameter, heights, heads, supports, and the position, size and rating of every nozzle.

| | |
|---|---|
| **2–4 hours** | per equipment and per revision, and vendors send several revisions |
| **300–500** | equipment items in a large EPC project |
| **1,800–10,000 hours** | of transcription per project |

<sub>Figures from Técnicas Reunidas' challenge brief.</sub>

It is slow, it is repeated at every revision, and the comparison between revisions is done by
eye, so a weight change reaches the civil team, or a moved nozzle reaches piping, late.

## What we achieved

<table>
  <tr>
    <td align="center" width="25%"><h1>10 / 10</h1><sub>vessels, columns and tanks of the client turned into a valid 3D model</sub></td>
    <td align="center" width="25%"><h1>360 / 360</h1><sub>values read right on the reference column, none invented</sub></td>
    <td align="center" width="25%"><h1>24 / 24</h1><sub>nozzles in place against the client's own 3D model</sub></td>
    <td align="center" width="25%"><h1>&lt; 30 s</h1><sub>per drawing revision for the draft, instead of 2–4 hours</sub></td>
  </tr>
</table>

Measured on the challenge dataset from Técnicas Reunidas: **13 real equipment items** (10
vessels, columns and tanks, plus pump and compressor drawings), **23 revisions**.

| What | Result |
|---|---|
| Equipment processed end to end | **10 / 10** vessels, columns and tanks with a 3D model; **23 / 23** IFC4 files pass schema and EXPRESS rules |
| Data extraction, reference column (hand-read answer key) | **360 / 360** values correct, 0 spurious |
| Geometry vs the client's own IFC of that column | height **0.0 %** off, diameter **0.29 %**, **24 / 24** nozzles matched |
| Change detection rev1 → rev2 (same column) | recall **1.0**, precision **0.84** |
| Confidence calibration (same column) | expected calibration error **0.045–0.079** with the agents |
| Speed | **11–30 s** per revision with rules only; all 23 revisions in **8.5 min**; ~1–2 min more with the agents |

<sub>Honest limits: the accuracy, geometry and calibration figures come from the <b>one</b>
equipment that has both an answer key and a reference model. Most drawings in the dataset are
vector PDFs; drawings with text drawn as lines need the vision model; pumps and compressors are
only partly supported.</sub>

### What it means

The draft of an equipment revision goes from **hours of typing** to **a review of the 13–45
values the system flags**. Our estimate is that this saves 1.5–3.5 h per equipment and
revision, or **~1,350–7,500 hours on a large project**. This is an estimate: the drafting time
is measured, the human review time is not yet. A pilot on a live project with logged hours is
the next step.

The same contract (*value + unit + source + confidence, signed by a person*) applies to any
industry that receives technical drawings from suppliers: energy, aerospace, shipbuilding,
pharma.

## See it in action

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/img/review.png" alt="A review card with the drawing crop of nozzle A1 and the nozzle highlighted in 3D"><br>
      <b>Every number shows where it came from</b><br>
      <sub>Nozzle A1 was read at 78 % confidence, under the 80 % review threshold, so it is in the queue: the crop of the drawing it was read from sits next to the value, and the nozzle lights up in 3D.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/img/drawing.png" alt="The vendor drawing opened at the box where the elevation of nozzle A1 was read"><br>
      <b>One click opens the drawing at the exact box</b><br>
      <sub>The full page of the vendor drawing, zoomed to the value, with every box the reader used marked on it.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/img/confidence.png" alt="The vessel coloured by the confidence of the values behind each part"><br>
      <b>The 3D coloured by confidence</b><br>
      <sub>Green parts rest on values read with high confidence; red ones on values that were assumed. The engineer sees at a glance where to look first.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/img/delta.png" alt="The delta between rev1 and rev2: modified nozzles and support in orange over a ghost of rev1"><br>
      <b>What changed between revisions</b><br>
      <sub>Rev1 → rev2 part by part: modified parts in orange over a see-through ghost of the previous revision, grouped by discipline.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/img/compare.png" alt="The GA drawing and the data sheet side by side, disagreeing on the state of nozzle S1"><br>
      <b>When the drawing and the data sheet disagree</b><br>
      <sub>Both documents side by side, each zoomed to its reading. The engineer picks the right one with one click.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/img/record.png" alt="The review record with the engineer's decisions and the version history"><br>
      <b>A record of who decided what, and every version</b><br>
      <sub>Each approval, correction and sign-off with its author and time, and every output version saved and comparable line by line.</sub>
    </td>
  </tr>
</table>

## How we did it

### What it produces

GA2MODEL reads the drawings and produces, in seconds to minutes per revision:

1. **Traceable data.** A JSON where every value has *value + unit + source (document, page, box
   on the page) + confidence*. A value without a source is treated as a bug.
2. **A 3D model** in **IFC4**, the open BIM standard: shell, heads, support and nozzles, with
   the data attached as property sets. It opens in any BIM tool.
3. **A review that only shows what is doubtful.** Low-confidence values, disagreements between
   the drawing and the data sheet, and assumed values go to a queue. One click opens the drawing
   at the exact box a number came from. The engineer confirms or corrects with their name, can
   undo, and signs the revision.
4. **What changed between revisions, and who it affects.** Rev1 → rev2 changes, part by part,
   with before/after evidence, grouped by discipline ("operating weight +800 kg: tell civil").

### What makes it different

- **Rules first, AI second.** A deterministic reader (PDF text layer + vector lines + local OCR)
  builds the draft offline and for free. Vision and language models then fill gaps and **check
  the draft against the documents**, citing the text they read. They cannot invent a value
  without saying where it came from.
- **Nothing is silently guessed.** What was not read is not drawn: it waits in the queue.
  Values that agents measured or inferred are capped below the review threshold, so a person
  always looks at them.
- **The engineer signs.** Every decision is recorded (who, when, what it was before), versioned,
  and carried over to the next revision when the drawing still says the same thing. Decisions
  and chat directives are replayed on an untouched copy of what was read, so taking one back
  really removes its effect ([docs/ENGINEER_LOOP.md](docs/ENGINEER_LOOP.md)).
- **What engineers teach becomes a rule only on approval.** A label convention they confirm
  (`P. DIS.` is the design pressure) is proposed as a learned rule, evaluated with and without it on
  the hand-read answers and the held-out vessels, and activated only when a person approves it;
  every value it reads names the rule and the engineer's decision behind it.

### The pipeline

```mermaid
flowchart LR
    GA["GA drawing<br/>(PDF, rev1 / rev2)"] --> ING
    HDM["Data sheet<br/>(HDM)"] --> ING
    ING["<b>Ingest</b><br/>text layer, vector lines,<br/>local OCR where needed"] --> RULES
    RULES["<b>Rules</b><br/>candidates with source<br/>→ reconcile → confidence"] --> VLM
    VLM["<b>Vision model</b><br/>fills gaps<br/>(optional)"] --> CRITIC
    CRITIC["<b>Critic + reviewer agents</b><br/>check the draft against<br/>the documents (≤ 3 rounds)"] --> PUB
    PUB["<b>Publish</b><br/>JSON with sources<br/>+ IFC4 model"] --> VIEW
    PUB --> DELTA["<b>Delta rev1 → rev2</b><br/>by discipline, with<br/>evidence + coloured IFC"]
    VIEW["<b>Viewer</b><br/>3D + review queue<br/>+ sign-off"] -- "engineer's decisions" --> PUB
```

One entry point (`ga2model/pipeline.py`) runs the whole flow. Each step talks to the next only
through one data contract (Pydantic models in `ga2model/schema/`), so readers, models and
output formats can be swapped without touching the rest.

### The AI models: what we used, and how to plug in yours

The pipeline does not depend on one AI provider. Two optional steps call a model; everything
else (reading the PDF, reconciling values, building the IFC, the delta and the viewer) runs
offline.

| Step | What it does | What we used at the hackathon |
|---|---|---|
| **Vision reader** | reads what the PDF text layer does not give (text drawn as lines, scans) and fills the gaps the rules left | Claude Opus 5.5, served on the event's **Databricks** workspace |
| **Critic + reviewer agents** | two critics check the draft against the documents and propose fixes citing the text they read; a reviewer accepts or rejects each fix | Claude Opus 5.5 on the same workspace |

We used those models because **the organisers gave every team access to them on Databricks
for the challenge**. They are not built into the code: both steps talk to any server with an
**OpenAI-compatible `/chat/completions` API**, chosen with environment variables:

```bash
# Where the models live and how to authenticate (a bearer token; never commit it)
export GA2MODEL_VLM_URL=https://your-server/v1          # vision reader
export GA2MODEL_CRITIC_URL=https://your-server/v1       # critic + reviewer agents
export GA2MODEL_VLM_KEY=...                             # token for both

# Which model does each job
export GA2MODEL_VLM_MODEL=your-vision-model
export GA2MODEL_CRITIC_MODEL=your-model
export GA2MODEL_REVIEWER_MODEL=your-model

uv run python -m ga2model.pipeline --all --data data/your-drawings
```

- **Without `GA2MODEL_VLM_KEY`**, the token is taken from a Databricks CLI login
  (`databricks auth login -p hack`; another profile with `GA2MODEL_DATABRICKS_PROFILE`).
- **A cheaper model for bulk runs:** on our hand-labelled drawings, Claude Haiku 5.5 matched
  Opus 5.5 as the vision reader at a fraction of the cost
  (`GA2MODEL_VLM_MODEL=databricks-claude-haiku-5-5`).
- **Fully local, no data leaves the machine:** the vision reader was tested with Qwen2.5-VL 7B
  on an 8 GB laptop GPU through llama.cpp (`GA2MODEL_VLM_URL=http://localhost:8080/v1`, then
  `--reader rules+local`); Ollama works the same way. The critic agents need a model that
  supports tool calling; we only ran them on Claude.
- **No model at all:** `--reader rules --critic off` gives the rules' draft, deterministic, free
  and offline. Every value still has its source, and whatever the rules could not read goes to
  the review queue.

| Flag | Values |
|---|---|
| `--reader` | `auto` (default: vision model when reachable) · `rules` · `rules+local` (requires it) |
| `--critic` | `auto` (default: agents when there is a token) · `on` (requires them) · `off` |

Model answers are cached in `outputs/cache/`, so re-running the same drawings costs nothing.

**The live demo was built with rules only**, so anyone can rebuild it without access to a
model. With the agents and the vision reader, the review queue of the reference column was
31–68 % shorter, and drawings whose text is drawn as lines (one of the tanks) get read instead
of waiting for the engineer.

## Try it

**[Open the live demo →](https://hackatoneros.github.io/ga2model-demo/)**. It runs in your
browser with no server, on **every equipment item of the challenge dataset**: columns of more
than 40 m, vertical and horizontal vessels, tanks, pumps and compressors. You can orbit the model, open
any value's evidence on the drawing, approve, correct, mark as wrong, undo, and sign the
revision, then look at the rev1 → rev2 delta. Your decisions stay in your browser. The demo
does not rebuild the 3D after a correction; the full app does.

Run the full app locally (Python 3.11 + [uv](https://docs.astral.sh/uv/)):

```bash
uv sync
uv run python -m eval.synthetic                     # synthetic vessel, rev1 + rev2
uv run python -m ga2model.pipeline --tag SYNTH-V101 # JSON + IFC + delta in outputs/
uv run uvicorn viewer.app:app --port 8000           # http://localhost:8000
```

To rebuild the static demo: `uv run python demo/build.py --source tr --serve` (or
`--source synthetic` for a build with no client data at all). Everything else (the real
dataset, the agents, the evaluation, how we worked) is in the
[developer guide](docs/DEVELOPMENT.md).

## Demo video

<p align="center">
  <a href="https://hackatoneros.github.io/ga2model-demo/video.html"><img src="docs/img/video-teaser.gif" alt="Demo video: click to watch it whole" width="560"></a>
  <br><a href="https://hackatoneros.github.io/ga2model-demo/video.html"><b>▶ Watch the full demo video</b></a> <sub>(1:48, captions in Spanish)</sub>
</p>

## Stack

| Layer | Tools |
|---|---|
| Reading documents | **PyMuPDF** (text layer, vector paths, local Tesseract OCR), openpyxl |
| Models | **Claude Opus 5.5 / Haiku 5.5** on the event's **Databricks** workspace for the vision reader and the agents; swappable for any OpenAI-compatible server ([how](#the-ai-models-what-we-used-and-how-to-plug-in-yours)) |
| Data contract | **Pydantic** (value, unit, source, confidence, review state) |
| 3D | **IfcOpenShell** (IFC4 writing and tessellation), **three.js** viewer |
| App | **FastAPI** + vanilla JS, light/dark, English/Spanish |
| Quality | an evaluation harness against hand-read answer keys and the client's reference IFC, synthetic drawing generator, ruff, versioned outputs |

## Team

| | |
|---|---|
| Adrián Hernández | [@adriihdezz](https://github.com/adriihdezz) |
| Álvaro Pérez | [@Coolgolf1](https://github.com/Coolgolf1) |
| Guillermo Ruiz de Azúa | [@gra1111](https://github.com/gra1111) |
| Jorge Carnicero | [@jorgecarnicero](https://github.com/jorgecarnicero) |
| Liam Esgueva | [@liiiaamm](https://github.com/liiiaamm) |

<sub>The challenge drawings are not stored in this repository; the live demo shows the
pipeline's outputs on them, as published openly for the hackathon. Released as
<code>v1.0-hackathon</code>.</sub>
