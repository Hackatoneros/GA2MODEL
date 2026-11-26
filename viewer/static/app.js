import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { OutlinePass } from "three/addons/postprocessing/OutlinePass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { toCreasedNormals } from "three/addons/utils/BufferGeometryUtils.js";
import { openChangeView } from "./changes.js";

const REVIEW_THRESHOLD = 0.8;
const ROLE_COLOURS = {
  SHELL: 0x9fb3c8,
  HEAD: 0x8aa4bf,
  SUPPORT: 0x7d8792,
  NOZZLE: 0x3d8bd9,
  // Pump and compressor trains: the driven machine, its driver and what joins them.
  MACHINE: 0x9fb3c8,
  DRIVER: 0x6f8fae,
  GEARBOX: 0x8795a3,
  COUPLING: 0xb08a4f,
};
const ROLE_NAMES = { SHELL: "shell", HEAD: "heads", SUPPORT: "support", NOZZLE: "nozzles", MACHINE: "machine", DRIVER: "driver", GEARBOX: "gearbox", COUPLING: "coupling" };
// A pump or compressor package: base frame, driver, coupling, gearbox and casing are all drawn from
// its `package` values, so they are one object for the lists, like the shell or the support.
const PACKAGE_ROLES = new Set(["MACHINE", "DRIVER", "GEARBOX", "COUPLING"]);
// Faces meeting at more than this keep a sharp edge (a box, the end cap of a cylinder); below it
// they are shaded as one curved surface (the facets of a shell or a head).
const CREASE_ANGLE = Math.PI / 6;
const GROUPS = ["shell", "support", "package", "design", "weights"];
// Delta tab: colour of each kind of change, how faded the unchanged parts are, and the
// see-through "ghost" of a part as it is in the other revision (removed, added or moved).
const STATUS_VAR = { added: "--added", modified: "--changed", removed: "--removed" };
const STATUS_LABEL = { added: "added", modified: "modified", removed: "removed" };
const FADED_OPACITY = 0.22;
const GHOST_OPACITY = 0.3;
const MOVE_TOL_MM = 1;
const LOOSE_SHOWN = 5; // changes with no 3D part named in the legend; the rest are counted
// Main dimensions without which no 3D model is built (see REQUIRED in ga2model/review.py): a
// pump or compressor package is built from its base and shaft line instead of a shell.
const REQUIRED = ["shell.inner_diameter", "shell.tangent_length"];
const PACKAGE_REQUIRED = ["length", "width", "height", "base_height", "shaft_height"].map((f) => `package.${f}`);
const MECHANICAL_TYPES = ["pump", "compressor"];
const requiredPaths = () => (MECHANICAL_TYPES.includes(state.eq?.equipment_type?.value) ? PACKAGE_REQUIRED : REQUIRED);

// `other`: meshes of the revision the active delta compares against, drawn as ghosts.
// `openGroups`: objects unfolded on the Review tab, kept open across the redraw after a decision.
// `saving`: path -> "queued" | "saving" while a decision is on its way; `reviewErrors`: path -> why it failed.
const state = {
  tag: null,
  rev: null,
  eq: null,
  queue: [],
  decisions: {}, // path -> what the engineer decided or noted (review.json)
  tags: [], // every equipment with its kind, status and queue (the picker)
  filter: { text: "", kind: { data: "all", review: "all" } }, // search box and chips of Data and Review
  signed: null, // who closed the review and when, once the model is APPROVED
  deltas: [],
  selected: null,
  other: null,
  openGroups: new Set(),
  saving: new Map(),
  reviewErrors: new Map(),
  meshKeys: null, // partKey() of every 3D part drawn; null until the meshes of this revision arrive
};
// Which Data groups are expanded, so the collapse survives re-renders (like review's openGroups).
const openDataGroups = new Set();
const openDeltaGroups = new Set();
const $ = (id) => document.getElementById(id);
const css = (name) => getComputedStyle(document.body).getPropertyValue(name).trim();

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    // FastAPI answers {"detail": "..."}: show the sentence, not the JSON around it.
    const text = await response.text();
    let detail = text;
    try {
      detail = JSON.parse(text).detail ?? text;
    } catch {}
    throw new Error(typeof detail === "string" ? detail : text);
  }
  return response.json();
}

// ---------- values ----------
function valuesOf(eq) {
  const out = [];
  const push = (path, v, group) => out.push({ path, v, group });
  push("tag", eq.tag, "general");
  push("equipment_type", eq.equipment_type, "general");
  for (const g of GROUPS) for (const [k, v] of Object.entries(eq[g] ?? {})) if (k !== "courses") push(`${g}.${k}`, v, g);
  // Shell and skirt courses, numbered from the bottom like their schema paths.
  for (const g of ["shell", "support"])
    (eq[g]?.courses || []).forEach((c, i) => {
      for (const [k, v] of Object.entries(c)) push(`${g}.courses.${i + 1}.${k}`, v, `${g} course ${i + 1}`);
    });
  for (const h of eq.heads) for (const [k, v] of Object.entries(h)) if (k !== "position") push(`heads.${h.position}.${k}`, v, "heads");
  for (const n of eq.nozzles) for (const [k, v] of Object.entries(n)) if (k !== "mark") push(`nozzles.${n.mark}.${k}`, v, `nozzle ${n.mark}`);
  return out;
}
const valueAt = (path) => valuesOf(state.eq).find((x) => x.path === path)?.v;

// Confidence colours: red when nobody read the value (the model assumed it), orange when the reading
// is very weak, and from orange to green as the confidence rises from VERY_LOW_CONFIDENCE to 100%.
// The blend goes round the hue, so the middle passes through yellow tones instead of brown.
const VERY_LOW_CONFIDENCE = 0.5;
// Yellow is bright: the middle of the scale moves this much lightness away from the chip's text so
// it stays readable (WCAG AA, like the other status colours).
const MID_SCALE_SHIFT = 0.04;
// Below 1 the scale turns green sooner: a fair reading already looks mostly green, only the weak end
// stays orange.
const GREEN_BIAS = 0.5;
function confColour(c, assumed = false) {
  if (assumed) return css("--bad");
  const t = Math.min(1, Math.max(0, (c - VERY_LOW_CONFIDENCE) / (1 - VERY_LOW_CONFIDENCE))) ** GREEN_BIAS;
  const colour = new THREE.Color(css("--warn")).lerpHSL(new THREE.Color(css("--ok")), t);
  const away = new THREE.Color(css("--on-status")).getHSL({}).l > 0.5 ? -1 : 1;
  colour.offsetHSL(0, 0, away * MID_SCALE_SHIFT * Math.sin(Math.PI * t));
  return `#${colour.getHexString()}`;
}
const isAssumed = (v) => origin(v).key === "assumed";
const valueColour = (v) => confColour(v.confidence, isAssumed(v));
// The orange-to-green scale as a CSS gradient, in steps so it shows the same tones as the parts.
const confScale = () =>
  `linear-gradient(90deg, ${[0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 1].map((t) => confColour(VERY_LOW_CONFIDENCE + t * (1 - VERY_LOW_CONFIDENCE))).join(", ")})`;
// The colour key, shown over the Data table (`span` items) and over the 3D view (`div` items).
function confKey(wrap) {
  const item = (bg, text, cls = "swatch") => `<${wrap}><span class="${cls}" style="background:${bg}"></span>${text}</${wrap}>`;
  const pct = (c) => `${Math.round(c * 100)}%`;
  return (
    item(confScale(), `${pct(VERY_LOW_CONFIDENCE)} → 100%, under ${pct(REVIEW_THRESHOLD)} goes to Review`, "swatch scale") +
    item(confColour(0), `very low: under ${pct(VERY_LOW_CONFIDENCE)}`) +
    item(confColour(0, true), "assumed, not read")
  );
}
const fmt = (v) => (v.value === null || v.value === undefined ? "–" : `${v.value}${v.unit ? " " + v.unit : ""}`);
// Where a value comes from, in plain words: the document kind, the page and how it was read.
const METHOD_WORDS = {
  pdf_text: "read from the text",
  ocr: "read by OCR",
  vector: "read from the drawing lines",
  excel: "read from the sheet",
  model: "read by the vision model",
  derived: "calculated from other values",
};
function sourceText(s) {
  if (!s) return "";
  if (s.method === "default") return "Assumed: nobody read it";
  if (s.method === "human") return "Typed by the engineer";
  const where = s.cell || (s.page ? `page ${s.page}` : "");
  return `${docKind(s.document)} ${where} · ${METHOD_WORDS[s.method] ?? s.method}`;
}
// Only the readings that are not plain text carry a glyph; the sentence stays in the tooltip.
const METHOD_GLYPH = { ocr: "◱", vector: "⌁", model: "◉", derived: "ƒ" };
// Provenance as it fits a table cell: "HDM p3 ◱". sourceText() is what the tooltip says, in words.
// The document keeps its drawing code (HDM, GAD, VESOR): two or three characters, no repeated words.
const DOC_CODES = { GAD: "GA", HDM: "HDM", VESOR: "VESOR", ESTRUCTURA: "ESTR" };
function sourceShort(s) {
  if (!s) return "";
  if (s.method === "default") return "assumed";
  if (s.method === "human") return "typed";
  const doc = DOC_CODES[s.document?.split("_")[0]] ?? s.document?.split("_")[0] ?? "";
  const where = s.cell ? s.cell.split("!").pop() : s.page ? `p${s.page}` : "";
  return [doc, where, METHOD_GLYPH[s.method]].filter(Boolean).join(" ");
}
// The confidence in a word, for the places that want it spelled out beside the number.
const confWord = (c) => (c >= REVIEW_THRESHOLD ? "high" : c >= 0.5 ? "medium" : "low");
const confChip = (v) =>
  `<span class="conf" style="background:${valueColour(v)}" title="How sure the reading is: ${v.confidence.toFixed(2)} out of 1. Below ${REVIEW_THRESHOLD} it goes to Review.">${Math.round(v.confidence * 100)} %</span>`;
// Read on a document, calculated from other values, assumed by the model, or typed by the engineer.
function origin(v) {
  const s = v?.sources?.[0];
  const why = s?.raw_text ? ` (${s.raw_text})` : "";
  if (v?.review === "corrected" || s?.method === "human") return { key: "corrected", glyph: "✎", text: "corrected by the engineer", why: "Typed in Review by the engineer" };
  if (s?.method === "default") return { key: "assumed", glyph: "?", text: "assumed, nobody read it", why: `Nobody read it: the model assumed it${why}` };
  if (s?.method === "derived") return { key: "calculated", glyph: "ƒ", text: "calculated", why: `Calculated from other values${why}` };
  return { key: "read", glyph: "", text: "read", why: "Read from the document" };
}
// The word does not sit in the row: the glyph carries it and the title / aria-label spell it out.
const glyphChip = (o) => (o.glyph ? `<span class="chip glyph origin-${o.key}" title="${escapeHtml(o.why)}" aria-label="${escapeHtml(o.text)}">${o.glyph}</span>` : "");
function originChip(v) {
  const o = origin(v);
  // "reviewed in rev1": the decision was taken in an earlier revision and the value has not changed.
  const kept = (v?.checks ?? []).find((c) => c.startsWith("reviewed in "))?.replace("reviewed", "");
  const approved = v?.review === "approved"
    ? `<span class="chip glyph origin-approved" title="Approved by the engineer${escapeHtml(kept ?? "")}" aria-label="approved">✓</span>`
    : "";
  return glyphChip(o) + approved;
}
const escapeHtml = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

// ---------- evidence ----------
function evidenceUrl(s) {
  if (!s || !s.bbox || !s.page) return null;
  const q = new URLSearchParams({ tag: state.tag, doc: s.document, page: s.page, bbox: s.bbox.join(",") });
  return `/api/evidence?${q}`;
}
function evidenceBlock(title, value, source = null) {
  if (!value) return `<div><b>${title}</b><div class="muted">—</div></div>`;
  const s = source ?? value.sources?.[0];
  const url = evidenceUrl(s);
  const raw = s ? `“${escapeHtml(s.raw_text)}”` : "";
  const img = url ? `<img src="${url}" alt="evidence">` : `<div class="muted">${s?.cell ? "Excel cell " + s.cell : "no region"}</div>`;
  return `<div><b>${title}</b>: ${escapeHtml(fmt(value))} <span class="src">${escapeHtml(sourceText(s))} ${raw}</span>${img}</div>`;
}
// `source`: the reading to show when the value was read in several places (default: the first).
function showEvidence(path, value, source = null) {
  const box = $("evidence");
  state.evidencePath = path;
  const checks = (value.checks || [])
    .filter((c) => !c.startsWith("sources agree:"))
    .map((c) => `<span class="chip">${escapeHtml(checkWords(c))}</span>`)
    .join("");
  box.innerHTML = `<button class="close" onclick="this.parentElement.classList.add('hidden')">✕</button>
    <b title="${escapeHtml(path)}">${escapeHtml(valueName(path))}</b> ${confChip(value)} ${originChip(value)}
    <div>${checks}</div>${otherReadingNote(path)}${evidenceBlock("Value", value, source)}${valueAt(path) ? whyBox(path) + noteBox(path) : ""}`;
  wireNotes(box);
  wireWhy(box);
  // The crop opens the whole drawing at that place, like the pictures of the Review cards.
  if (valueAt(path)) box.querySelector("img")?.addEventListener("click", () => openDrawing(valueName(path), [path], source ?? value.sources?.[0]));
  box.classList.toggle("can-open", Boolean(valueAt(path)));
  box.classList.remove("hidden");
}
function showChangeEvidence(change) {
  const box = $("evidence");
  state.evidencePath = null;
  box.innerHTML = `<button class="close" onclick="this.parentElement.classList.add('hidden')">✕</button>
    <b>${escapeHtml(change.summary)}</b>
    <div class="evidence-pair">${evidenceBlock("Before", change.old)}${evidenceBlock("After", change.new)}</div>`;
  // Each crop opens its own drawing: the earlier revision's for Before, this one's for After.
  box.querySelectorAll(".evidence-pair > div").forEach((side, i) => {
    const value = i ? change.new : change.old;
    side.querySelector("img")?.addEventListener("click", () => openDrawing(change.summary, [change.path], value.sources[0], value));
  });
  box.classList.toggle("can-open", Boolean(box.querySelector("img")));
  box.classList.remove("hidden");
}

// ---------- follow the data: the part on its drawing ----------
// The page comes from /api/drawing at DRAWING_DPI (viewer/app.py); boxes are PDF points scaled to it.
const DRAWING_DPI = 100;
const PT_TO_PX = DRAWING_DPI / 72;
const DRAWING_MAX_ZOOM = 4;
const DRAWING_FIT_PAD = 2.5; // how many times the marked area to show around it
const DRAWING_CONTEXT_PT = 320; // never show less than this much drawing across (about 11 cm of sheet)
const DRAWING_FLIGHT_MS = 650;
const DRAWING_PULL_BACK = 1.8; // how far the flight pulls back halfway, when the value is elsewhere
const drawing = { pages: [], index: 0, title: "" };

// Every value of the part that was read at a place on a drawing, grouped by document page.
function drawingPages(paths) {
  const pages = new Map();
  for (const path of paths) {
    const v = valueAt(path);
    if (!v || v.value === null || v.value === undefined) continue;
    for (const s of v.sources || []) {
      if (!s.page || !s.bbox) continue;
      const key = `${s.document}|${s.page}`;
      if (!pages.has(key)) pages.set(key, { doc: s.document, page: s.page, marks: [] });
      const marks = pages.get(key).marks;
      if (!marks.some((m) => m.path === path && m.bbox.join() === s.bbox.join())) marks.push({ path, bbox: s.bbox, raw: s.raw_text });
    }
  }
  return [...pages.values()].sort((a, b) => b.marks.length - a.marks.length);
}

// Plain names for the drawing, which non-experts read: the JSON key stays in the tooltip.
const FIELD_NAMES = {
  size_dn: "size",
  orientation: "angle",
  projection: "standout",
  elevation: "elevation",
  location: "on",
  depth: "head depth",
  inner_diameter: "inside diameter",
  thickness: "wall thickness",
  tangent_length: "length between tangents",
  height: "height",
  spacing: "spacing",
};
function fieldName(path) {
  const field = path.split(".").pop();
  if (field === "kind") return path.startsWith("heads.") ? "head type" : path.startsWith("support") ? "support type" : "type";
  return FIELD_NAMES[field] ?? field.replaceAll("_", " ");
}
const cap = (t) => (t ? t[0].toUpperCase() + t.slice(1) : t);
// The name of a value inside its object: "nozzles.B1.size_dn" -> "Size", "shell.courses.2.thickness"
// -> "Course 2 · wall thickness". The JSON path stays in the tooltip.
function fieldLabel(path) {
  const parts = path.split(".");
  const name = parts.at(-1) === "location" ? "located on" : fieldName(path);
  return cap(parts[1] === "courses" ? `course ${parts[2]} · ${name}` : name);
}
// With its object in front, for places that show one value alone: "Nozzle B1 · Size".
const valueName = (path) => (path.includes(".") ? `${objectLabel(objectKey(path))} · ${fieldLabel(path)}` : fieldLabel(path));
// "ellipsoidal_2_1" -> "ellipsoidal 2:1", "340 deg" -> "340°".
function plainValue(v) {
  if (typeof v.value === "string") return v.value.replace(/_(\d+)_(\d+)$/, " $1:$2").replaceAll("_", " ");
  return v.unit === "deg" ? `${v.value}°` : fmt(v);
}
// "support type = skirt": the value and what was read for it, so each box says what it proves.
const markLabel = (path) => `${fieldName(path)} = ${plainValue(valueAt(path))}`;
// On the sheet the box already shows what was read, so its label only names the value. A calculated
// value has no place of its own: its boxes are the numbers it was worked out from.
const markTag = (path) => (valueAt(path)?.sources?.[0]?.method === "derived" ? `${fieldLabel(path).toLowerCase()}: calculated from this` : fieldLabel(path).toLowerCase());
// Labels of boxes on the same line of the sheet alternate above and below, so they stay readable.
const MARK_ROW_PT = 8;
function staggerMarks(stage, marks) {
  const labelled = [...stage.querySelectorAll(".mark")]
    .filter((el) => el.querySelector("span"))
    .map((el) => ({ el, bbox: marks[el.dataset.i].bbox }))
    .sort((a, b) => a.bbox[1] - b.bbox[1]);
  const rows = [];
  for (const m of labelled) {
    const row = rows.at(-1);
    if (row && Math.abs(m.bbox[1] - row[0].bbox[1]) <= MARK_ROW_PT) row.push(m);
    else rows.push([m]);
  }
  for (const row of rows) row.sort((a, b) => a.bbox[0] - b.bbox[0]).forEach((m, i) => m.el.classList.toggle("below", i % 2 === 1));
}
const DOC_KINDS = { GAD: "GA drawing", HDM: "Data sheet", VESOR: "Vendor drawing", ESTRUCTURA: "Structure" };
const docKind = (name) => DOC_KINDS[name.split("_")[0]] ?? name;

function drawingBox() {
  let box = $("drawing");
  if (!box) {
    box = document.createElement("div");
    box.id = "drawing";
    box.className = "overlay hidden";
    $("view").appendChild(box);
  }
  return box;
}

// The drawing of a part sits beside the 3D (`beside`), so both can be compared; the comparison of
// two documents (Findings) needs the whole width and covers it.
const besideDrawing = () => $("view").classList.contains("with-drawing");
const closeDrawing = () => {
  drawingBox().classList.add("hidden");
  $("view").classList.remove("with-drawing");
};
// The comparison closes on a click anywhere else. Beside the 3D the drawing stays while the engineer
// turns the model or picks another part (it follows the selection): only ✕, Esc or a tab close it.
document.addEventListener("pointerdown", (e) => {
  if (drawingOpen() && !besideDrawing() && !e.target.closest("#drawing, #evidence, .show-drawing, .see-both")) closeDrawing();
});
const drawingOpen = () => !drawingBox().classList.contains("hidden");

// Opening the drawing or the comparison closes an open value card: one panel at a time.
const closeEvidence = () => $("evidence").classList.add("hidden");
// Esc closes what is on top: the drawing, then the value card, then the part panel.
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (drawingOpen()) closeDrawing();
  else if (!$("evidence").classList.contains("hidden")) closeEvidence();
  else $("selection").classList.add("hidden");
});

// `at`: the source whose crop was clicked. The drawing then opens on that page, centred on that box
// (a value read in several places would otherwise open on all of them at once).
// `value`: whose reading `at` is, when it is not this revision's (the Before of a change).
function openDrawing(name, paths, at = null, value = null) {
  closeEvidence();
  $("view").classList.add("with-drawing");
  drawing.pages = drawingPages(paths);
  const sameBox = (m) => m.bbox.join() === at?.bbox?.join();
  let page = drawing.pages.findIndex((pg) => pg.doc === at?.document && pg.page === at?.page && pg.marks.some(sameBox));
  if (page < 0 && at?.page && at?.bbox) {
    drawing.pages.unshift({ doc: at.document, page: at.page, marks: [{ path: paths[0], bbox: at.bbox, raw: at.raw_text, value }] });
    page = 0;
  }
  drawing.index = Math.max(page, 0);
  drawing.focus = page < 0 ? null : drawing.pages[page].marks.findIndex(sameBox);
  drawing.title = name;
  renderDrawing();
}

function renderDrawing() {
  const box = drawingBox();
  const current = drawing.pages[drawing.index];
  const tabs = drawing.pages
    .map((pg, i) => `<button class="secondary${i === drawing.index ? " active" : ""}" data-page="${i}" title="${escapeHtml(pg.doc)}, page ${pg.page}">${escapeHtml(docKind(pg.doc))} · page ${pg.page} · ${pg.marks.length} box${pg.marks.length > 1 ? "es" : ""}</button>`)
    .join("");
  const head = `<div class="drawing-head"><b>${escapeHtml(drawing.title)}</b>
    <span class="drawing-pages">${tabs}</span>
    <span class="drawing-zoom"><button class="secondary" data-zoom="out" title="Zoom out">−</button><button class="secondary" data-zoom="fit" title="Show every box of this page">All boxes</button><button class="secondary" data-zoom="in" title="Zoom in">+</button></span>
    <button class="close" title="Close">✕</button></div>
    <div class="drawing-marks"><span class="muted">Where each value was read:</span>${[...new Set((current?.marks ?? []).map((m) => m.path))]
      .map((path) => {
        const n = current.marks.filter((m) => m.path === path).length;
        return `<button class="secondary" data-mark="${escapeHtml(path)}" title="${escapeHtml(path)}${n > 1 ? ` · read in ${n} places: each click goes to the next` : ""}">${escapeHtml(markLabel(path))}${n > 1 ? ` <span class="mark-count">· ${n} places</span>` : ""}</button>`;
      })
      .join("")}</div>`;
  if (!current) {
    box.innerHTML = `${head}<p class="muted">None of the values of ${escapeHtml(drawing.title)} was read at a place on a drawing (they come from a table, an Excel cell or a default).</p>`;
  } else {
    const q = new URLSearchParams({ tag: state.tag, doc: current.doc, page: current.page });
    const marks = current.marks
      .map((m, i) => {
        // A value read in many places (a diameter in every line of a table) is labelled once.
        const first = current.marks.findIndex((o) => o.path === m.path) === i;
        return `<div class="mark" data-i="${i}" title="${escapeHtml(markLabel(m.path))}: “${escapeHtml(m.raw)}”">${first ? `<span>${escapeHtml(markTag(m.path))}</span>` : ""}</div>`;
      })
      .join("");
    box.innerHTML = `${head}<div class="drawing-scroll"><div class="drawing-stage"><img alt="drawing" src="/api/drawing?${q}">${marks}</div></div>
      <div class="muted drawing-hint">Press a red button above to jump to where that value was read · click a box for its card · wheel to zoom · drag to move · pick another part in the 3D to see its drawing</div>`;
  }
  box.classList.remove("hidden");
  box.querySelector(".close").addEventListener("click", closeDrawing);
  box.querySelectorAll("[data-page]").forEach((b) =>
    b.addEventListener("click", () => {
      drawing.index = Number(b.dataset.page);
      renderDrawing();
    }),
  );
  if (!current) return;
  const scroll = box.querySelector(".drawing-scroll");
  const stage = box.querySelector(".drawing-stage");
  const img = stage.querySelector("img");
  img.addEventListener("load", () => {
    stage.querySelectorAll(".mark").forEach((el) => {
      placeMark(el, current.marks[el.dataset.i].bbox, img);
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        const mark = current.marks[el.dataset.i];
        const value = mark.value ?? valueAt(mark.path);
        const source = value.sources?.find((s) => s.document === current.doc && s.page === current.page && s.bbox?.join() === mark.bbox.join());
        showEvidence(mark.path, value, source);
      });
    });
    staggerMarks(stage, current.marks);
    // Opened from a crop: that box only, in front and marked. Asked once: the page tabs show it all.
    const focus = stage.querySelector(`.mark[data-i="${drawing.focus}"]`);
    drawing.focus = null;
    if (!focus) return fitDrawing(scroll, stage, img, current);
    fitDrawing(scroll, stage, img, { marks: [current.marks[focus.dataset.i]] });
    focus.classList.add("active", "flash");
    if (!focus.querySelector("span")) focus.insertAdjacentHTML("beforeend", `<span>${escapeHtml(markTag(current.marks[focus.dataset.i].path))}</span>`);
  });
  // One button per value: zoom to where it was read and flash its box; read in several places, each
  // click goes to the next one.
  const visits = new Map();
  box.querySelectorAll("[data-mark]").forEach((b) =>
    b.addEventListener("click", () => {
      const places = current.marks.flatMap((m, i) => (m.path === b.dataset.mark ? [i] : []));
      const visit = visits.has(b.dataset.mark) ? (visits.get(b.dataset.mark) + 1) % places.length : 0;
      visits.set(b.dataset.mark, visit);
      const i = places[visit];
      const count = b.querySelector(".mark-count");
      if (count) count.textContent = `· ${visit + 1} of ${places.length}`;
      fitDrawing(scroll, stage, img, { marks: [current.marks[i]] }, true);
      const el = stage.querySelector(`.mark[data-i="${i}"]`);
      stage.querySelectorAll(".mark.active").forEach((m) => m.classList.remove("active"));
      el.classList.add("active");
      if (!el.querySelector("span")) el.insertAdjacentHTML("beforeend", `<span>${escapeHtml(markTag(current.marks[i].path))}</span>`);
      el.classList.remove("flash");
      void el.offsetWidth; // restart the animation
      el.classList.add("flash");
    }),
  );
  box.querySelector('[data-zoom="fit"]').addEventListener("click", () => fitDrawing(scroll, stage, img, current, true));
  box.querySelector('[data-zoom="in"]').addEventListener("click", () => zoomDrawing(scroll, stage, img, 1.4));
  box.querySelector('[data-zoom="out"]').addEventListener("click", () => zoomDrawing(scroll, stage, img, 1 / 1.4));
  wireDrawing(scroll, stage, img);
}

function wireDrawing(scroll, stage, img) {
  scroll.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      const r = scroll.getBoundingClientRect();
      zoomDrawing(scroll, stage, img, e.deltaY < 0 ? 1.2 : 1 / 1.2, e.clientX - r.left, e.clientY - r.top);
    },
    { passive: false },
  );
  let drag = null;
  scroll.addEventListener("pointerdown", (e) => {
    if (e.target.closest(".mark")) return;
    drawing.flight = null;
    drag = { x: e.clientX, y: e.clientY, left: scroll.scrollLeft, top: scroll.scrollTop };
    scroll.setPointerCapture(e.pointerId);
    scroll.classList.add("dragging");
  });
  scroll.addEventListener("pointermove", (e) => {
    if (!drag) return;
    scroll.scrollLeft = drag.left - (e.clientX - drag.x);
    scroll.scrollTop = drag.top - (e.clientY - drag.y);
  });
  const stop = () => {
    drag = null;
    scroll.classList.remove("dragging");
  };
  scroll.addEventListener("pointerup", stop);
  scroll.addEventListener("pointercancel", stop);
}

function placeMark(el, bbox, img) {
  const [x0, y0, x1, y1] = bbox;
  Object.assign(el.style, {
    left: `${((x0 * PT_TO_PX) / img.naturalWidth) * 100}%`,
    top: `${((y0 * PT_TO_PX) / img.naturalHeight) * 100}%`,
    width: `${(((x1 - x0) * PT_TO_PX) / img.naturalWidth) * 100}%`,
    height: `${(((y1 - y0) * PT_TO_PX) / img.naturalHeight) * 100}%`,
  });
}

function setDrawingZoom(stage, img, zoom) {
  // Never smaller than the whole page in the panel, never more than DRAWING_MAX_ZOOM x the image.
  const scroll = stage.parentElement;
  const whole = Math.min(scroll.clientWidth / img.naturalWidth, scroll.clientHeight / img.naturalHeight);
  stage.zoom = Math.min(Math.max(zoom, whole), DRAWING_MAX_ZOOM);
  stage.style.width = `${img.naturalWidth * stage.zoom}px`;
  stage.style.height = `${img.naturalHeight * stage.zoom}px`;
}

function zoomDrawing(scroll, stage, img, factor, cx = scroll.clientWidth / 2, cy = scroll.clientHeight / 2) {
  drawing.flight = null; // the user takes over
  const before = stage.zoom;
  const px = (scroll.scrollLeft + cx) / before;
  const py = (scroll.scrollTop + cy) / before;
  setDrawingZoom(stage, img, before * factor);
  scroll.scrollLeft = px * stage.zoom - cx;
  scroll.scrollTop = py * stage.zoom - cy;
}

// Show the marked values with some drawing around them, centred. Never closer than
// DRAWING_CONTEXT_PT of drawing across, so you still see where on the sheet the value is.
function fitDrawing(scroll, stage, img, page, animate = false) {
  const xs = page.marks.flatMap((m) => [m.bbox[0], m.bbox[2]]).map((v) => v * PT_TO_PX);
  const ys = page.marks.flatMap((m) => [m.bbox[1], m.bbox[3]]).map((v) => v * PT_TO_PX);
  const x0 = Math.min(...xs);
  const x1 = Math.max(...xs);
  const y0 = Math.min(...ys);
  const y1 = Math.max(...ys);
  const region = Math.max((x1 - x0) * DRAWING_FIT_PAD, (y1 - y0) * DRAWING_FIT_PAD, DRAWING_CONTEXT_PT * PT_TO_PX);
  const zoom = Math.min(scroll.clientWidth, scroll.clientHeight) / region;
  const centre = { x: (x0 + x1) / 2, y: (y0 + y1) / 2 };
  if (!animate) return placeDrawing(scroll, stage, img, zoom, centre);
  // A short flight: pull back a little when the value is somewhere else on the sheet, then go in,
  // so the eye follows where it moves.
  const from = { zoom: stage.zoom, x: (scroll.scrollLeft + scroll.clientWidth / 2) / stage.zoom, y: (scroll.scrollTop + scroll.clientHeight / 2) / stage.zoom };
  const far = Math.hypot(centre.x - from.x, centre.y - from.y) > region / 2;
  const dip = far ? Math.log(DRAWING_PULL_BACK) : 0;
  const token = (drawing.flight = {});
  const start = performance.now();
  const step = (now) => {
    if (drawing.flight !== token) return; // another click took over
    const t = Math.min((now - start) / DRAWING_FLIGHT_MS, 1);
    const e = t * t * (3 - 2 * t);
    const z = Math.exp(Math.log(from.zoom) + (Math.log(zoom) - Math.log(from.zoom)) * e - dip * Math.sin(Math.PI * t));
    placeDrawing(scroll, stage, img, z, { x: from.x + (centre.x - from.x) * e, y: from.y + (centre.y - from.y) * e });
    if (t < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function placeDrawing(scroll, stage, img, zoom, centre) {
  setDrawingZoom(stage, img, zoom);
  scroll.scrollLeft = centre.x * stage.zoom - scroll.clientWidth / 2;
  scroll.scrollTop = centre.y * stage.zoom - scroll.clientHeight / 2;
}

// ---------- search and filters (Data and Review) ----------
const FILTER_KINDS = {
  data: [["all", "All"], ["doubtful", "Doubtful"], ["nozzles", "Nozzles only"]],
  review: [["all", "All"], ["fill", "To fill in"], ["confirm", "To confirm"], ["nozzles", "Nozzles only"]],
};
// The words on screen, in the language of the screen (i18n.js), so a search in Spanish finds them.
const say = (text) => window.ga2modelSay?.(text) ?? text;
const filterActive = (tab) => state.filter.text.trim() !== "" || state.filter.kind[tab] !== "all";
function passes(tab, path, v) {
  const kind = state.filter.kind[tab];
  if (kind === "nozzles" && !path.startsWith("nozzles.")) return false;
  if (kind === "doubtful" && !(v && v.confidence < REVIEW_THRESHOLD)) return false;
  if (kind === "fill" && !isGuess(v)) return false;
  if (kind === "confirm" && isGuess(v)) return false;
  const words = state.filter.text.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const object = objectLabel(objectKey(path));
  const value = v && v.value !== null && v.value !== undefined ? fmt(v) : "";
  const hay = `${object} ${say(object)} ${fieldLabel(path)} ${say(fieldLabel(path))} ${path} ${value}`.toLowerCase();
  return words.every((w) => hay.includes(w));
}
const activeTab = () => document.querySelector("nav button.active")?.dataset.tab ?? "data";
function renderFilterBar() {
  const tab = activeTab();
  const kinds = FILTER_KINDS[tab];
  $("filterBar").classList.toggle("hidden", !kinds);
  if (!kinds) return;
  $("filterKinds").innerHTML = kinds
    .map(([kind, label]) => `<button class="secondary${state.filter.kind[tab] === kind ? " active" : ""}" data-kind="${kind}">${label}</button>`)
    .join("");
  $("filterKinds").querySelectorAll("button").forEach((btn) =>
    btn.addEventListener("click", () => {
      state.filter.kind[tab] = btn.dataset.kind;
      renderFilterBar();
      (tab === "data" ? renderData : renderReview)();
    }),
  );
}
// "12 of 398": said by the tab that is on screen, when something is filtered out.
function showFilterCount(tab, shown, total) {
  if (activeTab() === tab) $("filterCount").textContent = filterActive(tab) ? `${shown} of ${total}` : "";
}

// ---------- one block per object inside a section ----------
// "Nozzles" holds every nozzle and "Heads" both heads: inside, each object gets its own block to open,
// named by what it is (N1 · FEED · DN 200), so thirty nozzles are thirty lines and not one long list.
// The blocks left open are remembered: the tabs are drawn again after every decision.
const openSubs = new Set();
// The block of a value: its object, or its course when the shell or the skirt is read course by course.
function subKey(path) {
  const parts = path.split(".");
  return parts[1] === "courses" ? parts.slice(0, 3).join(".") : objectKey(path);
}
function subLabel(key) {
  if (key.includes(".courses.")) return `Course ${key.split(".")[2]}`;
  if (!key.startsWith("nozzles.")) return objectLabel(key);
  const service = valueAt(`${key}.service`)?.value;
  const size = valueAt(`${key}.size_dn`)?.value;
  return [key.split(".")[1], service, size ? `DN ${size}` : null].filter(Boolean).join(" · ");
}
// items -> blocks by object. One object only: no block, the section is already that object.
// autoOpen: with none open, the first one is (Review: the next thing to check is in sight).
function subgroups(scope, items, pathOf, body, count, { openAll = false, autoOpen = false } = {}) {
  const by = new Map();
  for (const item of items) {
    const key = subKey(pathOf(item));
    if (!by.has(key)) by.set(key, []);
    by.get(key).push(item);
  }
  if (by.size <= 1) return body(items);
  const keys = [...by.keys()].sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  const first = autoOpen && !keys.some((key) => openSubs.has(`${scope}:${key}`)) ? keys[0] : null;
  return keys
    .map((key) => {
      const mine = by.get(key);
      const open = openAll || key === first || openSubs.has(`${scope}:${key}`);
      return `<details class="sub" data-sub="${escapeHtml(`${scope}:${key}`)}" data-path="${escapeHtml(pathOf(mine[0]))}"${open ? " open" : ""}>
        <summary><span class="obj-name">${escapeHtml(subLabel(key))}</span><span class="obj-count muted">${count(mine)}</span></summary>${body(mine)}</details>`;
    })
    .join("");
}
function wireSubgroups(root) {
  root.querySelectorAll("details.sub").forEach((block) => {
    block.addEventListener("toggle", () => (block.open ? openSubs.add(block.dataset.sub) : openSubs.delete(block.dataset.sub)));
    // Opening a block turns the 3D to its object, as opening a section does.
    // One block open at a time, like the sections: the one before closes with what it had open.
    block.querySelector("summary").addEventListener("click", () => {
      if (block.open) return;
      block.parentElement.querySelectorAll(":scope > details.sub[open]").forEach((other) => (other.open = false));
      showObject(block.dataset.path);
    });
  });
}
// A block the 3D or a link asks for: open, with its section, and in sight.
function openSubgroup(root, scope, key) {
  const block = root.querySelector(`details.sub[data-sub="${CSS.escape(`${scope}:${key}`)}"]`);
  if (!block) return null;
  for (const other of [...openSubs]) if (other.startsWith(`${scope}:`)) openSubs.delete(other);
  root.closest(".tab").querySelectorAll("details.sub[open]").forEach((other) => (other.open = other === block));
  openSubs.add(block.dataset.sub);
  block.open = true;
  return block;
}

// ---------- tabs ----------
function renderData() {
  // One collapsible group per object (like the Review tab), instead of one endless table.
  const known = valuesOf(state.eq).filter(({ v }) => v.value !== null && v.value !== undefined);
  const rows = known.filter(({ path, v }) => passes("data", path, v));
  const filtering = filterActive("data");
  showFilterCount("data", rows.length, known.length);
  const groups = new Map();
  for (const row of rows) {
    const key = sectionKey(row.path);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  const ordered = [...groups.entries()].sort(([a], [b]) => sectionRank(a) - sectionRank(b));
  const renderRow = ({ path, v }) => {
    const highlight = state.selected?.paths?.includes(path) ? " highlight" : "";
    return `<tr class="row${highlight}" data-path="${escapeHtml(path)}">
      <td title="${escapeHtml(path)}">${escapeHtml(rowLabel(path))}<div class="src" title="${escapeHtml(sourceText(v.sources[0]))}">${escapeHtml(sourceShort(v.sources[0]))}</div></td>
      <td>${escapeHtml(plainValue(v))} ${originChip(v)}${otherReading(path) ? `<span class="warn-mark" title="Another reading says ${escapeHtml(otherReading(path).value)}: see Findings">⚠</span>` : ""}${noteMark(path)}</td>
      <td>${confChip(v)}</td></tr>`;
  };
  const dataTable = (mine) => `<table><tr><th>Value</th><th>What was read</th><th>Confidence</th></tr>${mine.map(renderRow).join("")}</table>`;
  $("tab-data").innerHTML = ordered.map(([group, groupRows]) =>
    `<details class="obj" data-group="${escapeHtml(group)}" data-path="${escapeHtml(groupRows[0].path)}"${filtering || openDataGroups.has(group) ? " open" : ""}>
      <summary><span class="obj-name">${escapeHtml(sectionLabel(group))}</span><span class="obj-count muted">${groupRows.length} value${groupRows.length > 1 ? "s" : ""}</span></summary>
      ${subgroups("data", groupRows, (row) => row.path, dataTable, (mine) => `${mine.length} value${mine.length > 1 ? "s" : ""}`, { openAll: filtering })}</details>`,
  ).join("");
  wireSubgroups($("tab-data"));
  // Centred, one line, and only the ranges: the words "high / medium / low" were three ways of
  // saying what the colour already says.
  const key = (c, label, why) => `<span class="conf-key" title="${why}"><i style="background:${c}"></i>${label}</span>`;
  $("tab-data").insertAdjacentHTML(
    "afterbegin",
    `${rows.length ? "" : `<p class="muted">Nothing matches the search.</p>`}<div class="data-legend"><b>Confidence</b>${key(confColour(1), `≥ ${REVIEW_THRESHOLD * 100} %`, "Read with confidence 80% or more")}${key(confColour(0.6), `50 – ${REVIEW_THRESHOLD * 100} %`, "Between 50 and 80%: it goes to Review")}${key(confColour(0), "< 50 %", "Under 50%: weak")}<span class="conf-key" title="Nobody read it: the model assumed the value"><i class="assumed"></i>assumed</span></div>`,
  );
  $("tab-data").querySelectorAll("tr.row").forEach((tr) =>
    tr.addEventListener("click", () => {
      showObject(tr.dataset.path);
      showEvidence(tr.dataset.path, valueAt(tr.dataset.path));
    }),
  );
  $("tab-data").querySelectorAll("details.obj").forEach((group) => {
    group.addEventListener("toggle", () => {
      oneOpenAtATime(group, openDataGroups, group.dataset.group, "#tab-data");
      if (!group.open) maybeRestoreView("#tab-data");
    });
    group.querySelector("summary").addEventListener("click", () => {
      if (group.open) return;
      focusSection(group.dataset.group);
      renderSelection();
      markSelectedGroup();
    });
  });
}

// A note or a flag on "the whole part" only makes sense when the section is one part: with all the
// nozzles together there is no single path to write it to.
const keySectionNote = (key) => (sectionHasOneObject(key) ? `<div class="card part-note">${noteBox(key)}</div>` : "");

// ---------- review by object ----------
// The object a value belongs to, named like partKey() names a 3D part, so both sides line up.
function objectKey(path) {
  const parts = path.split(".");
  if (parts.length === 1) return "general"; // tag, equipment_type
  if (parts[0] === "nozzles" || parts[0] === "heads") return `${parts[0]}.${parts[1]}`;
  return parts[0];
}
const OBJECT_LABELS = {
  shell: "Shell",
  "heads.top": "Top head",
  "heads.bottom": "Bottom head",
  support: "Support",
  package: "Package",
  general: "General",
  design: "Design data",
  weights: "Weights",
};
const objectLabel = (key) => OBJECT_LABELS[key] ?? (key.startsWith("nozzles.") ? `Nozzle ${key.split(".")[1]}` : cap(key));
// The list is grouped in sections, not one group per nozzle: "Nozzles" holds all of them and each row
// says which one it is. Data, Review and Delta use the same sections, so a part is called the same
// everywhere.
const SECTION_LABELS = { general: "General", shell: "Shell", heads: "Heads", support: "Support", nozzles: "Nozzles", package: "Package", design: "Design data", weights: "Weights" };
const SECTION_ORDER = ["shell", "heads", "support", "nozzles", "package", "general", "design", "weights"];
const sectionOfKey = (key) => (key.startsWith("nozzles.") ? "nozzles" : key.startsWith("heads.") ? "heads" : key);
const sectionKey = (path) => sectionOfKey(objectKey(path));
const sectionLabel = (key) => SECTION_LABELS[key] ?? cap(key);
const sectionRank = (key) => {
  const rank = SECTION_ORDER.indexOf(key);
  return rank < 0 ? SECTION_ORDER.length : rank;
};
// Inside a section a row has to say which object it is: "N1 · Size", "Top head · Kind".
function rowLabel(path) {
  const parts = path.split(".");
  if (parts[0] === "nozzles") return `${parts[1]} · ${fieldLabel(path)}`;
  if (parts[0] === "heads") return `${cap(parts[1])} head · ${fieldLabel(path)}`;
  return fieldLabel(path);
}
// A section is in the 3D when any of its parts is: "nozzles" is, even though no part carries that name.
const sectionIn3D = (key) => (state.meshKeys ? [...state.meshKeys].some((meshKey) => covers(key, meshKey)) : false);
// A section with one object can be flagged and noted as a whole; one with several cannot.
const sectionHasOneObject = (key) => new Set(valuesOf(state.eq).map(({ path }) => objectKey(path)).filter((k) => sectionOfKey(k) === key)).size <= 1;
// Geometry first (shell, heads, support, nozzles by mark), then the objects with no 3D part.

// Every section of the equipment with its queued paths: a section with none left is "no pending".
function reviewSections() {
  // A section with no value at all and nothing asked of it (the package box of a vessel) is left out.
  const known = new Set(valuesOf(state.eq).filter(({ v }) => v && v.value !== null && v.value !== undefined).map(({ path }) => sectionKey(path)));
  const keys = [...new Set(valuesOf(state.eq).map(({ path }) => sectionKey(path)))].filter(
    (key) => known.has(key) || state.queue.some((p) => sectionKey(p) === key) || state.decisions[key],
  );
  keys.sort((a, b) => sectionRank(a) - sectionRank(b) || a.localeCompare(b, undefined, { numeric: true }));
  return keys.map((key) => ({ key, pending: state.queue.filter((p) => sectionKey(p) === key) }));
}

// Nobody read it: either missing, or a default the pipeline assumed. There is nothing to approve,
// only a value to fill in.
const isGuess = (v) => !v || v.value === null || v.value === undefined || v.sources[0]?.method === "default";

// Fields that only take a number: decided by the field, not by what it holds now (an empty
// elevation is still a number). Mirrors NUMBER_FIELDS in viewer/app.py, which checks again.
const NUMBER_FIELDS = new Set(
  "size_dn elevation orientation projection offset wall_thickness inner_diameter thickness tangent_length depth height spacing length width base_height pressure temperature corrosion_allowance empty operating test full machine_axis machine_length dbse driver_length".split(" "),
);
const SIGNED_FIELDS = new Set(["elevation", "temperature", "pressure"]); // may be below zero
const ANGLE_FIELDS = new Set(["orientation"]);
const NUMBER_TEXT = /^[+-]?\d+([.,]\d+)?$/; // 1250, 12.5 or 12,5
const lastPart = (path) => path.split(".").pop();
const isNumberField = (path) => NUMBER_FIELDS.has(lastPart(path));
// What is wrong with what was typed in a number field, in words; null when it can be saved.
function numberProblem(path, text) {
  const field = lastPart(path);
  if (!NUMBER_FIELDS.has(field) || !text) return null;
  if (!NUMBER_TEXT.test(text)) {
    const unit = valueAt(path)?.unit;
    return `“${text}” is not a number: type only the number, like 1250 or 12.5${unit ? ` (it is already in ${unit === "deg" ? "degrees" : unit})` : ""}`;
  }
  const number = Number(text.replace(",", "."));
  if (ANGLE_FIELDS.has(field)) return number < 0 || number > 360 ? "an angle goes from 0 to 360" : null;
  return number < 0 && !SIGNED_FIELDS.has(field) ? "this value cannot be negative" : null;
}
// A typed number as the program writes it, so "13415,0" is the same as the 13415 that was read.
const typedValue = (path, text) => (isNumberField(path) && NUMBER_TEXT.test(text) ? String(Number(text.replace(",", "."))) : text);
// Says it under the box without redrawing the card, so what was typed stays there to be fixed.
function typedNote(card, problem) {
  const input = card.querySelector("input");
  input.classList.toggle("invalid", Boolean(problem));
  let note = card.querySelector(".typed-note");
  if (!problem) return note?.remove();
  if (!note) {
    note = document.createElement("div");
    note.className = "error-note typed-note";
    input.closest(".actions").after(note);
  }
  note.textContent = `Not saved: ${problem}`;
}

// Why a value waits in Review, in one line: the engineer should know what is being asked.
function whyQueued(path, v) {
  if (isFlagged(path)) return "it was marked as wrong";
  if ((v?.checks ?? []).some((c) => c.startsWith("changed since reviewed"))) return "it changed since it was reviewed in an earlier revision";
  if (!v || v.value === null || v.value === undefined) return requiredPaths().includes(path) ? "nobody read it, and the 3D cannot be built without it" : "nobody read it";
  if (v.sources[0]?.method === "default") return "nobody read it: the 3D uses an assumed value";
  if (otherReading(path)) return "two readings disagree";
  if (state.eq.findings.some((f) => f.path === path && f.message.startsWith("geometry: "))) return "the 3D had to adapt it";
  return `the reading is not sure enough (${Math.round(v.confidence * 100)}%, under ${REVIEW_THRESHOLD * 100}%)`;
}
const queuedLine = (path, v) => `<div class="queue-why">In the queue because ${escapeHtml(whyQueued(path, v))}.</div>`;

function guessCard(path, v, off) {
  const assumed = v?.value !== null && v?.value !== undefined;
  const why = v?.sources[0]?.raw_text;
  const required = requiredPaths().includes(path) ? `<span class="chip needed">needed for the 3D model</span>` : "";
  const text = assumed
    ? `Not read from the drawing: the model assumes <b>${escapeHtml(fmt(v))}</b>${why ? ` (${escapeHtml(why)})` : ""}.`
    : "Not read from the drawing.";
  // The sentence already says it was not read: the chip would repeat the same words twice.
  return `<h3 title="${escapeHtml(path)}">${escapeHtml(rowLabel(path))}${required}</h3>
      ${queuedLine(path, v)}<div class="muted">${text}</div>
      <div class="actions">
        <input type="text" placeholder="${assumed ? `assumed ${escapeHtml(fmt(v))}` : "value"}"${off}>
        <button data-act="correct"${off}>Fill in</button>
      </div>
      <div class="implies">Fill in saves what you type as a value given by the engineer. It can be undone from the value's card in Data.</div>`;
}

function readCard(path, v, off) {
  const s = v.sources[0];
  const url = evidenceUrl(s);
  const derived = s?.method === "derived" ? `<div class="muted">Derived from other values: approve it if they are right.</div>` : "";
  return `<h3 title="${escapeHtml(path)}">${escapeHtml(rowLabel(path))} ${confChip(v)} ${originChip(v)}</h3>
      ${queuedLine(path, v)}<div><b>${escapeHtml(plainValue(v))}</b> <span class="src" title="${escapeHtml(sourceText(s))}">${escapeHtml(sourceShort(s))} “${escapeHtml(s?.raw_text ?? "")}”</span></div>
      ${derived}${otherReadingNote(path)}${url ? `<img src="${url}" alt="evidence" loading="lazy">` : ""}
      <div class="actions">
        <input type="text" title="Right as it is? Press Confirm. Wrong? Type the right value, then press the button" value="${escapeHtml(v.value ?? "")}"${off}>
        <button data-act="confirm"${off}>Confirm</button>
      </div>
      <div class="implies">Confirm keeps this value and records it as approved by you. Type another value to save it as your correction. Either can be undone from the value's card in Data.</div>`;
}

// Why an object has no mesh: data with no part, a nozzle the drawing deletes or a sensor (both left out
// of the model on purpose), or a nozzle the geometry could not place.
function noPartReason(key) {
  if (!key.startsWith("nozzles.")) return "no 3D part";
  if (valueAt(`${key}.state`)?.value === "deleted") return "deleted: not drawn";
  if (valueAt(`${key}.kind`)?.value === "surface_sensor") return "sensor: not drawn";
  return "not placed in 3D";
}

function reviewCard(path) {
  const v = valueAt(path);
  const busy = state.saving.get(path);
  const off = busy ? " disabled" : "";
  const note = busy
    ? `<div class="saving-note">${busy === "queued" ? "Queued: waiting for the previous decision…" : "Saving: rewriting the JSON, the IFC and the delta…"}</div>`
    : state.reviewErrors.has(path)
      ? `<div class="error-note">Not saved: ${escapeHtml(state.reviewErrors.get(path))}</div>`
      : "";
  const body = isGuess(v) ? guessCard(path, v, off) : readCard(path, v, off);
  const asked = (v?.checks ?? []).find((c) => c.startsWith("changed since reviewed"));
  const again = asked ? `<div class="warn-note">↻ ${escapeHtml(cap(asked))}: check it again.</div>` : "";
  return `<div class="card${busy ? " saving" : ""}${isGuess(v) ? " guess" : ""}${isFlagged(path) ? " flagged" : ""}" data-path="${escapeHtml(path)}">${again}${body}${note}${v ? whyBox(path) + noteBox(path, true) : ""}</div>`;
}

// Decisions go to the server one at a time: each one rewrites review.json and the outputs, so two
// at once could lose one. The card shows it is queued or saving; the rest of the list stays usable.
let decisions = Promise.resolve();
// Decisions go one request at a time, in order: each regenerates the JSON, the IFC and the deltas.
function send(paths, url, body) {
  const { tag, rev } = state;
  paths.forEach((path) => {
    state.reviewErrors.delete(path);
    state.saving.set(path, "queued");
  });
  renderReview();
  refreshPanels();
  // The user may switch equipment or revision while this waits: then it must not touch the new one.
  const stillHere = () => state.tag === tag && state.rev === rev;
  decisions = decisions.then(async () => {
    if (!stillHere()) return;
    paths.forEach((path) => state.saving.set(path, "saving"));
    renderReview();
    try {
      const res = await api(`/api/${tag}/${rev}/${url}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body, by: reviewer() || null }),
      });
      if (!stillHere()) return;
      paths.forEach((path) => state.saving.delete(path));
      await applyEquipment(res);
      const [deltas] = await Promise.all([api(`/api/${tag}/deltas`), loadMeshes()]);
      state.deltas = deltas;
      renderDelta();
      refreshPanels();
      showSaved();
    } catch (err) {
      if (!stillHere()) return;
      paths.forEach((path) => {
        state.saving.delete(path);
        state.reviewErrors.set(path, err.message);
      });
      renderReview();
      refreshPanels();
    }
  });
}

// Who is reviewing: typed once in the header, remembered by the browser, saved with every decision.
const reviewer = () => $("reviewer").value.trim();
const isFlagged = (path) => state.decisions[path]?.action === "flag";
// "Something is wrong here" without knowing the right value, or a note for whoever comes next. On a
// value or on a whole part (`path` is then the object key, e.g. "nozzles.B1").
function noteBox(path, quiet = false) {
  const d = state.decisions[path] ?? {};
  const flagged = d.action === "flag";
  const who = d.by ? ` by ${escapeHtml(d.by)}` : "";
  const line =
    flagged || d.note
      ? `<div class="${flagged ? "flag-note" : "kept-note"}">${flagged ? "⚑ Marked as wrong" : "✎ Note"}${who}${d.note ? `: ${escapeHtml(d.note)}` : ""}</div>`
      : "";
  // `quiet`: inside a Review card, which already says it is saving or why it failed.
  // A decision of this revision can be taken back: the value returns to how it was before it.
  const decided = d.action === "approve" || d.action === "correct";
  const decision = decided
    ? `<div class="decided-note">${d.action === "approve" ? "✓ Approved" : "✎ Corrected"}${d.signing ? " at sign-off" : ""}${who}${d.at ? ` · ${escapeHtml(dateTime(d.at))}` : ""}
        <button class="secondary undo" data-note-act="undo" title="Take this decision back: the value returns to how it was before">Undo</button></div>`
    : "";
  const busy = !quiet && state.saving.has(path) ? `<div class="saving-note">Saving…</div>` : "";
  const error = !quiet && state.reviewErrors.has(path) ? `<div class="error-note">Not saved: ${escapeHtml(state.reviewErrors.get(path))}</div>` : "";
  return `<div class="note-box" data-note-path="${escapeHtml(path)}">${decision}${line}
    <details><summary>${flagged ? "Change the note or remove the mark" : "Wrong, or not sure? Mark it or leave a note"}</summary>
      <div class="actions"><input type="text" class="note-input" placeholder="e.g. check with the vendor" value="${escapeHtml(d.note ?? "")}">
        ${flagged ? `<button class="secondary" data-note-act="unflag">Remove the mark</button>` : `<button class="secondary flag" data-note-act="flag">Mark as wrong</button>`}
        <button class="secondary" data-note-act="note">Save note</button></div>
    </details>${busy}${error}</div>`;
}
function wireNotes(root) {
  root.querySelectorAll("[data-note-act]").forEach((btn) =>
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const box = btn.closest(".note-box");
      const path = box.dataset.notePath;
      const action = btn.dataset.noteAct;
      const note = box.querySelector(".note-input").value.trim();
      send([path], "review", { path, action, ...(action === "unflag" || action === "undo" ? {} : { note }) });
    }),
  );
  // The 3D and the lists behind must not react to a click or a key inside the box.
  root.querySelectorAll(".note-box").forEach((box) => box.addEventListener("click", (e) => e.stopPropagation()));
}
// The part panel and the value card show review state too: redraw them when it changes.
function refreshPanels() {
  renderSelection();
  if (state.evidencePath && !$("evidence").classList.contains("hidden") && valueAt(state.evidencePath)) showEvidence(state.evidencePath, valueAt(state.evidencePath));
}

const decide = (path, action, value) => send([path], "review", { path, action, value });

// Validate object: approve at once every value of the object that was read. Missing or assumed
// values have nothing to approve and stay, waiting for Fill in.
const validateObject = (paths) => send(paths, "review/validate", { paths });

const reviewTabOpen = () => document.querySelector('nav button[data-tab="review"]').classList.contains("active");
const reviewGroup = (key) => $("tab-review").querySelector(`details.obj[data-key="${CSS.escape(key)}"]`);

// The object of the part selected in 3D is outlined in the list.
function markSelectedGroup() {
  const key = state.selected ? sectionOfKey(partKey(state.selected)) : null;
  $("tab-review").querySelectorAll("details.obj").forEach((g) => g.classList.toggle("selected", g.dataset.key === key));
}

// 3D -> list: open the object of the clicked part, bring it into view and flash it.
function revealGroup(objectKeyOrSection) {
  const key = sectionOfKey(objectKeyOrSection);
  state.openGroups.clear();
  state.openGroups.add(key);
  if (objectKeyOrSection !== key) {
    for (const other of [...openSubs]) if (other.startsWith("review:")) openSubs.delete(other);
    openSubs.add(`review:${objectKeyOrSection}`);
  }
  renderReview();
  const group = (objectKeyOrSection !== key && openSubgroup($("tab-review"), "review", objectKeyOrSection)) || reviewGroup(key);
  if (!group) return;
  group.scrollIntoView({ block: "nearest", behavior: "smooth" });
  group.classList.add("flash");
  setTimeout(() => group.classList.remove("flash"), 1200);
}

// 3D -> list, on any tab: the object of the clicked part unfolds on the left and comes into view.
// One object open at a time: opening a group closes the others, and the set remembers only that one.
function oneOpenAtATime(group, openSet, key, tabSelector) {
  if (!group.open) return openSet.delete(key);
  openSet.clear();
  openSet.add(key);
  document.querySelectorAll(`${tabSelector} details.obj[open]`).forEach((other) => {
    if (other !== group) other.open = false;
  });
}
// The panels belong to the open section: the values of its part, and the evidence of a row (which
// takes the same slot). Closing the section closes both, so nothing outlives what it explains.
function hidePartPanels() {
  $("selection").classList.add("hidden");
  $("evidence").classList.add("hidden");
  state.evidencePath = null;
}

// Nothing open in this tab any more: the camera goes back and the label of the part goes with it.
function maybeRestoreView(tabSelector) {
  if (document.querySelector(`${tabSelector} details.obj[open]`)) return;
  hidePartPanels();
  restoreView();
}

// A double click on the model closes what the list has open, as clicking the section again does.
function closeOpenSection() {
  for (const tab of ["data", "review", "delta"]) {
    const open = [...document.querySelectorAll(`#tab-${tab} details.obj[open]`)];
    if (!open.length) continue;
    open.forEach((group) => (group.open = false));
    hidePartPanels();
    restoreView();
    return true;
  }
  return false;
}

function revealInList(key) {
  const tab = document.querySelector("nav button.active")?.dataset.tab;
  if (tab === "review") return revealGroup(key);
  markSelectedGroup();
  const flash = (el) => {
    el.scrollIntoView({ block: "nearest", behavior: "smooth" });
    el.classList.add("flash");
    setTimeout(() => el.classList.remove("flash"), 1200);
  };
  if (tab === "data") {
    const groups = [...$("tab-data").querySelectorAll("details.obj")];
    const mine = groups.find((g) => [...g.querySelectorAll("tr.row")].some((tr) => sectionKey(tr.dataset.path) === sectionOfKey(key)));
    if (!mine) return;
    // One object open at a time, like Review, so the one just clicked is the one in sight.
    groups.forEach((g) => (g.open = g === mine));
    flash(openSubgroup(mine, "data", key) ?? mine);
  } else if (tab === "delta") {
    const groups = [...$("tab-delta").querySelectorAll("details.obj")];
    const mine = groups.find((g) => g.dataset.key === key);
    if (!mine) return;
    groups.forEach((g) => (g.open = g === mine));
    flash(mine);
  } else if (tab === "findings") {
    const card = [...$("tab-findings").querySelectorAll(".card.finding")].find((c) => objectKey(state.eq.findings[c.dataset.i].path) === key);
    if (!card) return;
    for (let box = card.closest("details"); box; box = box.parentElement.closest("details")) box.open = true;
    flash(card);
  }
}

const readPaths = (pending) => pending.filter((p) => !isGuess(valueAt(p)));

// One button per object: approves what was read, says how many values are left to fill in.
function validateBar(key, pending, missing) {
  const reads = readPaths(pending);
  if (!reads.length) return "";
  const busy = reads.some((p) => state.saving.has(p));
  const rest = missing ? `<span class="muted">${missing} to fill in below</span>` : "";
  const error = state.reviewErrors.get(`object:${key}`);
  return `<div class="obj-actions"><button class="validate" data-key="${escapeHtml(key)}"${busy ? " disabled" : ""}>
    Validate ${reads.length} read value${reads.length > 1 ? "s" : ""}</button>${rest}
    ${error ? `<div class="error-note">${escapeHtml(error)}</div>` : ""}</div>`;
}

const dateTime = (at) => new Date(at).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
// What the engineer has decided in this revision, counted: for the sign-off and the saved points.
const toCheck = (pending) => {
  const missing = pending.filter((p) => isGuess(valueAt(p))).length;
  return `${pending.length} to check${missing ? ` · ${missing} to fill in` : ""}`;
};
function reviewCounts(since = "") {
  const mine = Object.values(state.decisions).filter((d) => !d.signing && d.at > since);
  const count = (action) => mine.filter((d) => d.action === action).length;
  return { approved: count("approve"), corrected: count("correct"), flagged: count("flag"), notes: Object.values(state.decisions).filter((d) => d.note).length };
}
// A small window that asks before something goes on the record: who, an optional comment and, for a
// sign-off, a statement to tick. Resolves to { by, comment }, or null when cancelled.
function askRecord({ title, rows, statement, confirm }) {
  let box = $("recordDialog");
  if (!box) {
    box = document.createElement("dialog");
    box.id = "recordDialog";
    document.body.appendChild(box);
  }
  box.innerHTML = `<h3>${escapeHtml(title)}</h3>
    <table>${rows.map(([name, value]) => `<tr><td>${escapeHtml(name)}</td><td><b>${escapeHtml(value)}</b></td></tr>`).join("")}</table>
    <label>Name <input type="text" class="by" value="${escapeHtml(reviewer())}" placeholder="your name"></label>
    <label>Comment (optional) <textarea class="comment" rows="2" placeholder="e.g. support still to check with the vendor"></textarea></label>
    ${statement ? `<label class="tick"><input type="checkbox" class="agree"> ${escapeHtml(statement)}</label>` : ""}
    <div class="actions"><button class="secondary" data-go="cancel">Cancel</button><button data-go="ok">${escapeHtml(confirm)}</button></div>`;
  const ok = box.querySelector('[data-go="ok"]');
  const ready = () => (ok.disabled = !box.querySelector(".by").value.trim() || (statement && !box.querySelector(".agree").checked));
  box.querySelectorAll("input").forEach((el) => el.addEventListener("input", ready));
  ready();
  box.showModal();
  return new Promise((resolve) => {
    const close = (result) => {
      box.close();
      resolve(result);
    };
    box.addEventListener("cancel", () => resolve(null), { once: true });
    box.querySelector('[data-go="cancel"]').addEventListener("click", () => close(null));
    ok.addEventListener("click", () => {
      const by = box.querySelector(".by").value.trim();
      $("reviewer").value = by;
      localStorage.setItem("ga2model.reviewer", by);
      close({ by, comment: box.querySelector(".comment").value.trim() });
    });
  });
}
async function signOff() {
  const { approved, corrected, notes } = reviewCounts();
  const rest = valuesOf(state.eq).filter(({ v }) => v && v.value !== null && v.value !== undefined && v.review === "draft").length;
  const answer = await askRecord({
    title: `Sign off ${state.tag} ${state.rev}`,
    rows: [
      ["Approved by you, one by one", approved],
      ["Corrected or filled in by the engineer", corrected],
      ["Read with high confidence: approved by this sign-off, not checked one by one", rest],
      ["Notes left on values or parts", notes],
    ],
    statement: "I have checked this model against the drawing and the data sheet.",
    confirm: "Sign off",
  });
  if (answer) send([SIGN], "review/sign", { comment: answer.comment });
}
// Every decision is saved when it is taken; this marks on the record where the reviewer stopped.
async function saveProgress() {
  const last = state.record.at(-1)?.at ?? "";
  const { approved, corrected, flagged } = reviewCounts(last);
  const answer = await askRecord({
    title: `Save progress on ${state.tag} ${state.rev}`,
    rows: [
      [last ? "Approved since the last save" : "Approved so far", approved],
      [last ? "Corrected since the last save" : "Corrected so far", corrected],
      [last ? "Flagged as wrong since the last save" : "Flagged as wrong so far", flagged],
      ["Still to check", state.queue.length],
    ],
    confirm: "Save progress",
  });
  if (!answer) return;
  const { tag, rev } = state;
  const res = await api(`/api/${tag}/${rev}/review/checkpoint`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(answer) });
  if (state.tag !== tag || state.rev !== rev) return;
  await applyEquipment(res);
  showSaved("✓ Progress saved on the record");
}
let savedTimer = null;
function showSaved(text = "✓ Saved") {
  $("savedNote").textContent = text;
  $("savedNote").classList.remove("hidden");
  clearTimeout(savedTimer);
  savedTimer = setTimeout(() => $("savedNote").classList.add("hidden"), 2500);
}

// Sign-off: with the queue empty, one button approves the values that never needed a check and
// closes the review in the name of who signs.
const SIGN = "sign"; // key of the signing request in state.saving / state.reviewErrors
function reviewSummary(objects) {
  const when = (at) => new Date(at).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  if (state.eq.status === "APPROVED") {
    const who = state.signed?.by ? ` by <b>${escapeHtml(state.signed.by)}</b>` : "";
    const comment = state.signed?.comment ? `<div class="kept-note">“${escapeHtml(state.signed.comment)}”</div>` : "";
    return `<div class="sign-box done"><b>✓ Checked and signed off</b>${who}${state.signed ? ` · ${when(state.signed.at)}` : ""}${comment}<div class="muted">Every value of this revision is approved or corrected by the engineer. A correction from now on reopens it.</div></div>`;
  }
  if (state.queue.length) {
    const open = objects.filter((o) => o.pending.length).length;
    return `<p class="obj-summary"><b>${open} of ${objects.length} sections</b> still have values to check (${state.queue.length} values).</p>
      <p class="keys-hint">Keyboard: <kbd>←</kbd> <kbd>→</kbd> previous / next section · <kbd>A</kbd> confirm · <kbd>C</kbd> correct</p>`;
  }
  const rest = valuesOf(state.eq).filter(({ v }) => v && v.value !== null && v.value !== undefined && v.review === "draft").length;
  const marked = Object.entries(state.decisions).filter(([, d]) => d.action === "flag").map(([path]) => objectLabel(objectKey(path)));
  const blocked = marked.length ? `<div class="error-note">Marked as wrong: ${escapeHtml([...new Set(marked)].join(", "))}. Solve it or remove the mark before signing.</div>` : "";
  const busy = state.saving.has(SIGN);
  const again = state.reopened ? `<div class="warn-note">Signed off by ${escapeHtml(state.reopened.by)} on ${escapeHtml(dateTime(state.reopened.at))}, and changed since: it has to be signed again.</div>` : "";
  const error = state.reviewErrors.has(SIGN) ? `<div class="error-note">Not signed: ${escapeHtml(state.reviewErrors.get(SIGN))}</div>` : "";
  return `<div class="sign-box"><b>Nothing left to check.</b>
    <div class="muted">${rest ? `${rest} more value${rest === 1 ? " was" : "s were"} read with high confidence and never needed a check. Signing off approves ${rest === 1 ? "it" : "them"} too and marks this revision as APPROVED.` : "Signing off marks this revision as APPROVED."}</div>
    ${again}${blocked}<button class="sign"${busy || marked.length ? " disabled" : ""}>${busy ? "Signing…" : "Sign off…"}</button>${error}</div>`;
}

function renderReview() {
  const objects = reviewSections();
  const filtering = filterActive("review");
  let shownCount = 0;
  const groups = objects.map(({ key, pending: all }) => {
    // With a search or a filter on, only what matches is listed (and can be validated at once).
    const pending = all.filter((p) => passes("review", p, valueAt(p)));
    shownCount += pending.length;
    if (filtering && !pending.length) return "";
    const mine = valuesOf(state.eq).filter(({ path, v }) => objectKey(path) === key && v);
    const marked = isFlagged(key) || mine.some(({ path }) => isFlagged(path));
    const checked = mine.some(({ v }) => v.review !== "draft");
    // Pending rows say "N to check" in the count: a pill repeating it would be the same words twice.
    const status = marked
      ? `<span class="obj-state flagged">⚑ marked</span>`
      : pending.length
        ? `<span class="dot draft" title="values still to review"></span>`
        : `<span class="obj-state done">${checked ? "✓ checked" : "nothing to check"}</span>`;
    const missing = pending.filter((p) => isGuess(valueAt(p))).length;
    const count = pending.length ? toCheck(pending) : "";
    const noPart = state.meshKeys && !sectionIn3D(key) ? `<span class="obj-flag">${noPartReason(key)}</span>` : "";
    return `<details class="obj" data-key="${escapeHtml(key)}"${filtering || state.openGroups.has(key) ? " open" : ""}>
      <summary><span class="obj-name">${escapeHtml(sectionLabel(key))}</span>${noPart}<span class="obj-count muted">${count}</span>${status}</summary>
      ${validateBar(key, pending, missing)}${subgroups("review", pending, (path) => path, (mine) => mine.map(reviewCard).join(""), toCheck, { openAll: filtering, autoOpen: true })}
      ${keySectionNote(key)}</details>`;
  });
  showFilterCount("review", shownCount, state.queue.length);
  const summary = reviewSummary(objects) + (filtering && !shownCount ? `<p class="muted">Nothing matches the search.</p>` : "");
  $("tab-review").innerHTML = summary + groups.join("");
  wireSubgroups($("tab-review"));
  $("tab-review").querySelectorAll("details.obj").forEach((group) => {
    group.addEventListener("toggle", () => {
      oneOpenAtATime(group, state.openGroups, group.dataset.key, "#tab-review");
      if (!group.open) maybeRestoreView("#tab-review");
    });
    // List -> 3D: opening an object turns the camera to its part. An object with no part clears the
    // selection, so the highlighted part never belongs to another object, and leaves the camera alone.
    group.querySelector("summary").addEventListener("click", () => {
      if (group.open) return;
      // One object open at a time, so the list stays short.
      $("tab-review").querySelectorAll("details.obj[open]").forEach((other) => (other.open = false));
      focusSection(group.dataset.key);
      renderSelection();
      markSelectedGroup();
    });
  });
  markSelectedGroup();
  wireNotes($("tab-review"));
  wireWhy($("tab-review"));
  $("tab-review").querySelector("button.sign")?.addEventListener("click", signOff);
  $("tab-review").querySelectorAll("button.validate").forEach((btn) =>
    btn.addEventListener("click", () => {
      const key = btn.dataset.key;
      const reads = readPaths(reviewSections().find((o) => o.key === key)?.pending ?? []);
      // Validate keeps the values that were read: a box edited in this object would be thrown away.
      const edited = [...reviewGroup(key).querySelectorAll(".card")].filter((card) => {
        if (!reads.includes(card.dataset.path)) return false;
        return card.querySelector("input").value.trim() !== String(valueAt(card.dataset.path)?.value ?? "");
      });
      if (edited.length) {
        state.reviewErrors.set(`object:${key}`, `you changed ${edited.length} box${edited.length > 1 ? "es" : ""}: press Save correction on it first, or put the value back`);
        return renderReview();
      }
      state.reviewErrors.delete(`object:${key}`);
      validateObject(reads);
    }),
  );
  // The button says what it will do: confirm what was read, or save what was typed instead.
  $("tab-review").querySelectorAll('.card[data-path] button[data-act="confirm"]').forEach((btn) => {
    const input = btn.closest(".card").querySelector("input");
    const read = String(valueAt(btn.closest(".card").dataset.path)?.value ?? "");
    input.addEventListener("input", () => {
      const edited = typedValue(btn.closest(".card").dataset.path, input.value.trim()) !== read;
      btn.textContent = edited ? "Save correction" : "Confirm";
      btn.classList.toggle("correcting", edited);
    });
  });
  $("tab-review").querySelectorAll(".card[data-path]").forEach((card) => {
    card.addEventListener("click", (e) => {
      // The picture is a tight crop: a click opens the whole drawing beside the 3D, centred on where
      // the value was read with the drawing around it, and the card stays here to confirm it.
      if (e.target.closest("img")) leavePrevious(card.dataset.path);
      if (e.target.closest("img")) return openDrawing(valueName(card.dataset.path), [card.dataset.path], valueAt(card.dataset.path)?.sources[0]);
      if (!e.target.closest("button, input, summary")) showObject(card.dataset.path);
    });
    card.querySelector(".actions input")?.addEventListener("input", (e) => typedNote(card, numberProblem(card.dataset.path, e.target.value.trim())));
    card.querySelectorAll("button[data-act]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const typed = card.querySelector("input").value.trim();
        const problem = numberProblem(card.dataset.path, typed);
        if (problem) return typedNote(card, problem);
        const value = typedValue(card.dataset.path, typed);
        if (btn.dataset.act === "correct" && !value) {
          state.reviewErrors.set(card.dataset.path, "type a value first");
          return renderReview();
        }
        // One button for a value that was read: untouched, it approves what was read; edited, it
        // saves what the engineer typed as a correction.
        const read = String(valueAt(card.dataset.path)?.value ?? "");
        if (btn.dataset.act === "confirm" && !value) {
          state.reviewErrors.set(card.dataset.path, `type the right value, or put back ${read}`);
          return renderReview();
        }
        const action = btn.dataset.act === "confirm" ? (value === read ? "approve" : "correct") : btn.dataset.act;
        decide(card.dataset.path, action, value);
      }),
    );
  });
}

// A conflict reads "path: A (docs) vs B (docs)[ (older document)]" (ga2model/extract/reconcile.py),
// with the sources of A first and those of B last.
const DOC_FILE = String.raw`[^,()]+?\.(?:pdf|png|jpe?g|tiff?|xlsx?|xlsm)`;
const DOC_LIST = `${DOC_FILE}(?:, ${DOC_FILE})*`;
const CONFLICT_RE = new RegExp(String.raw`^[^:]+: (.+) \((${DOC_LIST})\) vs (.+) \((${DOC_LIST})\)( \(older document\))?$`, "i");
// "600.0 DN" -> "600 DN", "340.0 deg" -> "340°", "ellipsoidal_2_1" -> "ellipsoidal 2:1".
const plainText = (t) =>
  t
    .replace(/(\d)\.0\b/g, "$1")
    .replace(/ deg$/, "°")
    .replace(/_(\d+)_(\d+)$/, " $1:$2")
    .replaceAll("_", " ");
function conflictSides(f) {
  const m = f.message.match(CONFLICT_RE);
  if (!m) return null;
  const side = (value, docs, pick) => {
    const names = docs.split(", ");
    const from = (f.sources || []).filter((s) => names.includes(s.document));
    return { raw: value, value: plainText(value), docs: names, source: pick(from), where: [...new Set(names.map(docKind))].join(" + ") };
  };
  return { a: side(m[1], m[2], (l) => l[0]), b: side(m[3], m[4], (l) => l[l.length - 1]), older: !!m[5] };
}
// Another reading of the same value that disagrees, while the engineer has not chosen: Review and the
// part panel warn about it, Findings has both side by side.
function otherReading(path) {
  if (valueAt(path)?.review !== "draft") return null;
  for (const f of state.eq.findings) {
    const sides = f.path === path ? conflictSides(f) : null;
    if (sides) return sides.b;
  }
  return null;
}
function otherReadingNote(path) {
  const other = otherReading(path);
  return other ? `<div class="warn-note">⚠ Another reading says <b>${escapeHtml(other.value)}</b> (${escapeHtml(other.where)}): compare them in Findings.</div>` : "";
}
// A small mark beside a value the engineer flagged as wrong or left a note on.
function noteMark(path) {
  const d = state.decisions[path];
  if (!d || (d.action !== "flag" && !d.note)) return "";
  const text = `${d.action === "flag" ? "Marked as wrong" : "Note"}${d.note ? `: ${d.note}` : ""}${d.by ? ` (${d.by})` : ""}`;
  return `<span class="${d.action === "flag" ? "flag-mark" : "note-mark"}" title="${escapeHtml(text)}">${d.action === "flag" ? "⚑" : "✎"}</span>`;
}
const choiceText = (v, raw) => (typeof v.value === "number" ? String(parseFloat(raw)) : raw);
// Which document the 3D uses now, by its value: the pipeline picked A, but a decision may have
// changed it (approving keeps whatever value is there, so the value is what counts).
function chosenSide(path, { a, b }) {
  const v = valueAt(path);
  const byYou = v?.review === "approved" || v?.review === "corrected";
  if (!v || !byYou) return { side: "a", byYou: false };
  const side = [a, b].find((s) => choiceText(v, s.raw) === String(v.value));
  return { side: side === a ? "a" : side === b ? "b" : null, byYou };
}
// One line per document: what it says and, for the one the 3D uses, a tag; for the other, a button.
function sideLine(f, i, sides, key) {
  const side = sides[key];
  const { side: used, byYou } = chosenSide(f.path, sides);
  const busy = state.saving.has(f.path);
  const tag =
    used === key
      ? `<span class="chip used">${byYou ? "✓ your choice" : "used in 3D"}</span>`
      : `<button class="secondary use-this" data-i="${i}" data-side="${key}"${busy ? " disabled" : ""} title="Use ${escapeHtml(side.value)} in the 3D and the JSON">Use this</button>`;
  return `<span class="finding-side${used === key ? " used" : ""}">${escapeHtml(side.where)}: <b>${escapeHtml(side.value)}</b> ${tag}</span>`;
}
function chooseSide(f, sides, key) {
  // Untouched, the 3D already uses A: approving it is enough. Otherwise send the value itself, since
  // approving would keep an earlier correction.
  const v = valueAt(f.path);
  const untouched = key === "a" && chosenSide(f.path, sides).side === "a";
  if (untouched) send([f.path], "review", { path: f.path, action: "approve" });
  else send([f.path], "review", { path: f.path, action: "correct", value: choiceText(v ?? {}, sides[key].raw) });
  renderFindings();
  decisions.then(renderFindings); // also on failure, to show the error
}

// "nozzles.B1.size_dn" -> "Nozzle B1 · size", "heads.top.kind" -> "Top head · head type".
function findingName(path) {
  const [group, item] = path.split(".");
  const what =
    group === "nozzles" ? `Nozzle ${item}` : group === "heads" ? `${item} head` : path.includes(".") ? group : "Equipment";
  return `${what[0].toUpperCase()}${what.slice(1)} · ${fieldName(path)}`;
}

function renderFindings() {
  const all = state.eq.findings.map((f, i) => ({ f, i, sides: conflictSides(f) }));
  const apart = (x) => x.sides && x.sides.a.docs.every((d) => !x.sides.b.docs.includes(d));
  const rank = (x) => (x.f.severity === "conflict" ? 0 : 1);
  // A disagreement the engineer has settled (Use this, or a decision in Review) leaves the open groups.
  const settled = (x) => x.sides && chosenSide(x.f.path, x.sides).byYou;
  const between = all.filter((x) => apart(x) && !settled(x)).sort((x, y) => rank(x) - rank(y));
  const within = all.filter((x) => x.sides && !apart(x) && !settled(x));
  const resolved = all.filter(settled);
  $("findingCount").textContent = all.length - resolved.length;
  const others = all.filter((x) => !x.sides);
  const conflictCard = ({ f, i, sides: { a, b, older } }) => `<div class="card finding sev-${f.severity}" data-i="${i}">
      <div class="finding-name"><b>${escapeHtml(findingName(f.path))}</b>${older ? ` <span class="chip" title="The ${escapeHtml(b.where)} is older than the ${escapeHtml(a.where)}">${escapeHtml(b.where)} is older: it may have changed since</span>` : ""}</div>
      <div class="finding-sides">${sideLine(f, i, { a, b }, "a")}${sideLine(f, i, { a, b }, "b")}</div>
      ${state.saving.has(f.path) ? `<div class="muted">Saving your choice…</div>` : ""}${state.reviewErrors.has(f.path) ? `<div class="error-note">${escapeHtml(state.reviewErrors.get(f.path))}</div>` : ""}
      ${chosenSide(f.path, { a, b }).side === null ? `<div class="muted">You typed another value in Review: ${escapeHtml(fmt(valueAt(f.path)))}</div>` : ""}
      <button class="secondary see-both" data-i="${i}">See both</button></div>`;
  const otherCard = ({ f, i }) =>
    `<div class="card finding sev-${f.severity}" data-i="${i}"><b>${escapeHtml(findingName(f.path))}</b><div>${escapeHtml(f.message.replace(/^geometry: /, ""))}</div></div>`;
  const group = (title, hint, items, card, open) =>
    items.length
      ? `<details class="findings-group"${open ? " open" : ""}><summary><b>${title}</b> · ${items.length}</summary><p class="muted">${hint}</p>${subgroups(`findings ${title}`, items, (x) => x.f.path, (mine) => mine.map(card).join(""), (mine) => mine.length)}</details>`
      : "";
  $("tab-findings").innerHTML = all.length
    ? group("GA drawing and data sheet disagree", "The same value says one thing in one document and another in the other. Press See both to compare them, and Use this on the one that is right.", between, conflictCard, true) +
      group("Two readings in the same document", "Two different numbers were read for the same value: usually one of them belongs to something else.", within, conflictCard, !between.length) +
      group("How the 3D was drawn", "What was missing and how the 3D model filled it in.", others, otherCard, false) +
      group("Settled by you", "You chose which value to use. Press Use this on the other one to change your mind.", resolved, conflictCard, false)
    : `<p class="muted">No conflicts or failed checks.</p>`;
  wireSubgroups($("tab-findings"));
  $("tab-findings").querySelectorAll(".card").forEach((card) =>
    card.addEventListener("click", (e) => {
      const x = all[card.dataset.i];
      showObject(x.f.path);
      if (e.target.closest(".see-both")) return openCompare(x.f, x.sides);
      const use = e.target.closest(".use-this");
      if (use) return chooseSide(x.f, x.sides, use.dataset.side);
      showEvidence(x.f.path, valueAt(x.f.path) ?? { confidence: 0, sources: x.f.sources, checks: [] });
    }),
  );
}

// The two places that disagree, side by side, each zoomed to its box.
function openCompare(f, { a, b, older }) {
  closeEvidence();
  $("view").classList.remove("with-drawing");
  const box = drawingBox();
  const i = state.eq.findings.indexOf(f);
  const col = (side, key) => {
    const s = side.source;
    const cap = `<div class="compare-cap" data-side="${key}">${sideLine(f, i, { a, b }, key)}${s?.page ? ` <span class="muted">page ${s.page}</span>` : ""}${s?.raw_text ? ` <span class="muted">“${escapeHtml(s.raw_text)}”</span>` : ""}</div>`;
    if (!s?.page || !s?.bbox)
      return `<div class="compare-col">${cap}<p class="muted">Not read at a place on a page${s?.method ? ` (${escapeHtml(s.method)})` : ""}.</p></div>`;
    const q = new URLSearchParams({ tag: state.tag, doc: s.document, page: s.page });
    return `<div class="compare-col" title="${escapeHtml(s.document)}, page ${s.page}">${cap}<div class="drawing-scroll"><div class="drawing-stage"><img alt="page" src="/api/drawing?${q}"><div class="mark active" data-bbox="${s.bbox.join(",")}"><span>${escapeHtml(side.value)}</span></div></div></div></div>`;
  };
  box.innerHTML = `<div class="drawing-head"><b>${escapeHtml(findingName(f.path))}</b>
      <span class="muted">${older ? `the ${escapeHtml(b.where)} is older: it may have changed since` : a.docs.some((d) => b.docs.includes(d)) ? "two different readings: one of them is probably something else" : "the two documents say different things"}</span>
      <button class="close" title="Close">✕</button></div>
    <div class="compare">${col(a, "a")}${col(b, "b")}</div>
    <div class="muted drawing-hint">Each picture is zoomed to where the value was read · wheel to zoom · drag to move</div>`;
  box.classList.remove("hidden");
  box.querySelector(".close").addEventListener("click", closeDrawing);
  // Choosing here keeps the pictures where they are: only the two captions change.
  const refresh = () =>
    box.querySelectorAll(".compare-cap").forEach((cap) => {
      cap.querySelector(".finding-side").outerHTML = sideLine(f, i, { a, b }, cap.dataset.side);
    });
  box.querySelector(".compare").addEventListener("click", (e) => {
    const use = e.target.closest(".use-this");
    if (!use) return;
    chooseSide(f, { a, b }, use.dataset.side);
    refresh();
    decisions.then(() => {
      if (state.eq.findings.some((g) => g.path === f.path && g.message === f.message)) refresh();
    });
  });
  box.querySelectorAll(".compare-col .drawing-scroll").forEach((scroll) => {
    const stage = scroll.querySelector(".drawing-stage");
    const img = stage.querySelector("img");
    const mark = stage.querySelector(".mark");
    const bbox = mark.dataset.bbox.split(",").map(Number);
    img.addEventListener("load", () => {
      placeMark(mark, bbox, img);
      fitDrawing(scroll, stage, img, { marks: [{ bbox }] });
    });
    wireDrawing(scroll, stage, img);
  });
}

// The revision pair, drawn: rev1 → rev2, with the counts of each kind of change next to it.
function deltaHead(d, real) {
  const count = (kind) => real.filter((c) => c.kind === kind).length;
  const badge = (kind) =>
    count(kind)
      ? `<span class="delta-kind" style="color:${css(STATUS_VAR[kind])};border-color:${css(STATUS_VAR[kind])}"><b>${count(kind)}</b> ${STATUS_LABEL[kind]}</span>`
      : "";
  return `<div class="delta-head">
    <span class="rev">${escapeHtml(d.from_revision)}</span>
    <span class="arrow" title="From ${escapeHtml(d.from_revision)} to ${escapeHtml(d.to_revision)}">→</span>
    <span class="rev to">${escapeHtml(d.to_revision)}</span>
    <span class="delta-kinds">${badge("added")}${badge("modified")}${badge("removed")}</span>
  </div>`;
}

function renderDelta() {
  const relevant = state.deltas.filter((d) => d.to_revision === state.rev || d.from_revision === state.rev);
  if (!relevant.length) {
    $("tab-delta").innerHTML = `<p class="muted">No other revision processed yet.</p>`;
    recolour();
    return;
  }
  // One group per object (like Review and Data): what changed in nozzle A1, all together.
  let html = "";
  for (const d of relevant) {
    const di = state.deltas.indexOf(d);
    // A value that the earlier revision never stated is not a design change: it gets its own group.
    const real = d.changes.map((c, i) => ({ c, i })).filter(({ c }) => !firstStated(c));
    const firsts = d.changes.map((c, i) => ({ c, i })).filter(({ c }) => firstStated(c));
    const objects = new Map();
    real.forEach(({ c, i }) => {
      const key = sectionKey(c.path);
      if (!objects.has(key)) objects.set(key, []);
      objects.get(key).push({ c, i });
    });
    const keys = [...objects.keys()].sort((a, b) => sectionRank(a) - sectionRank(b) || a.localeCompare(b, undefined, { numeric: true }));
    html += deltaHead(d, real);
    html += d.notes.map((n) => `<div class="note">${escapeHtml(n)}</div>`).join("");
    html += keys.map((key) => deltaGroup(d, di, key, objects.get(key))).join("");
    if (firsts.length)
      html += `<details class="obj delta-obj first-stated" data-key="first-stated"${openDeltaGroups.has("first-stated") ? " open" : ""}>
        <summary><span class="obj-name">First stated in ${escapeHtml(d.to_revision)}</span>
          <span class="obj-count muted">${firsts.length} value${firsts.length === 1 ? "" : "s"} the earlier revision never read</span></summary>
        <div class="delta-body">
          ${firsts.map((it) => deltaRow(d, di, it, true)).join("")}
        </div></details>`;
  }
  $("tab-delta").innerHTML = html;
  wireSubgroups($("tab-delta"));
  $("tab-delta").querySelectorAll("details.obj").forEach((group) => {
    group.addEventListener("toggle", () => {
      oneOpenAtATime(group, openDeltaGroups, group.dataset.key, "#tab-delta");
      if (!group.open) maybeRestoreView("#tab-delta");
    });
    // As in Review: one object open at a time, and opening it turns the camera to its part.
    group.querySelector("summary").addEventListener("click", () => {
      if (group.open) return;
      $("tab-delta").querySelectorAll("details.obj[open]").forEach((other) => (other.open = false));
      focusSection(group.dataset.key);
    });
  });
  $("tab-delta").querySelectorAll("[data-open]").forEach((el) =>
    el.addEventListener("click", () => openChangeView(changeContext(), state.deltas[el.dataset.d], el.dataset.open)),
  );
  recolour();
}

// The earlier revision only had a default (or nothing): the value is stated for the first time.
const firstStated = (c) => c.kind === "modified" && (!c.old || c.old.value === null || c.old.sources?.[0]?.method === "default");
const deltaValue = (v) => (v && v.value !== null && v.value !== undefined ? plainValue(v) : "–");
function deltaRow(d, di, { c }, inFirstGroup = false) {
  const whole = c.path === objectKey(c.path);
  const what = whole
    ? c.kind === "added"
      ? `New in ${d.to_revision}`
      : `Removed in ${d.to_revision}`
    : `<span class="delta-field">${escapeHtml(rowLabel(c.path))}</span> ${escapeHtml(deltaValue(c.old))} → <b>${escapeHtml(deltaValue(c.new))}</b>`;
  const step = typeof c.delta === "number" && c.delta ? ` <span class="muted">(${c.delta > 0 ? "+" : "−"}${Math.abs(c.delta)}${c.unit ? " " + escapeHtml(c.unit) : ""})</span>` : "";
  const first = !inFirstGroup && firstStated(c) ? ` <span class="chip" title="Not read in ${d.from_revision}: check before treating it as a design change">first stated</span>` : "";
  // Reviewed in the earlier revision and different now: it is back in the Review queue.
  const again = state.rev === d.to_revision && (valueAt(c.path)?.checks ?? []).some((ch) => ch.startsWith("changed since reviewed")) && valueAt(c.path).review === "draft";
  const recheck = again ? ` <span class="chip missing" title="You reviewed this value in ${d.from_revision} and it changed: check it again in Review">↻ check again</span>` : "";
  return `<div class="delta-row" data-d="${di}" data-open="${escapeHtml(c.path)}" title="${escapeHtml(c.summary)}"><span class="swatch" style="background:${css(STATUS_VAR[c.kind])}"></span>${what}${whole ? "" : step}${first}${recheck}</div>`;
}
function deltaGroup(d, di, key, items) {
  const kind = items.find(({ c }) => c.path === key && c.kind !== "modified")?.c.kind ?? "modified";
  const label = { added: "new", removed: "removed", modified: `${items.length} change${items.length === 1 ? "" : "s"}` }[kind];
  const firsts = items.filter(({ c }) => firstStated(c)).length;
  const disciplines = [...new Set(items.flatMap(({ c }) => c.disciplines))];
  // One clear button per object: the 3D keeps only that object, as it was and as it is, and the
  // list its values in both revisions. A click on the empty background brings every change back.
  const compareAndRows = (mine) =>
    `<button class="compare-revs" data-d="${di}" data-open="${escapeHtml(mine[0].c.path)}">Compare ${d.from_revision} and ${d.to_revision}</button>${mine.map((it) => deltaRow(d, di, it)).join("")}`;
  return `<details class="obj delta-obj" data-key="${escapeHtml(key)}"${openDeltaGroups.has(key) ? " open" : ""}>
    <summary><span class="swatch" style="background:${css(STATUS_VAR[kind])}"></span><span class="obj-name">${escapeHtml(sectionLabel(key))}</span>
      <span class="obj-count muted">${label}${firsts && kind === "modified" ? ` · ${firsts} first stated` : ""}</span></summary>
    <div class="delta-body">
      ${subgroups(`delta ${di}`, items, (it) => it.c.path, compareAndRows, (mine) => `${mine.length} change${mine.length === 1 ? "" : "s"}`)}
      <div class="delta-foot">${disciplines.length ? `<span class="muted">Affects:</span> ${disciplines.map((x) => `<span class="chip">${escapeHtml(x)}</span>`).join("")}` : ""}</div>
    </div></details>`;
}
// What the change view (changes.js) reads from here; it isolates the object in 3D and shows
// the evidence crops of both revisions on its own.
const changeContext = () => ({
  state, api, valuesOf, objectKey, objectLabel, sectionKey, sectionLabel, fmt, escapeHtml, partKey, fieldLabel, plainValue, valueName,
  evidenceUrl, sourceText, noPartReason,
  // The changed objects in the order of the list: by section, then by name.
  objectRank: (key) => sectionRank(sectionOfKey(key)),
  scene, camera, controls, model, ghosts, canvas,
  container: $("tab-delta"),
  onClose: renderDelta,
});

// ---------- 3D ----------
const canvas = $("scene");
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(window.devicePixelRatio);
const scene = new THREE.Scene();
scene.background = new THREE.Color(getComputedStyle(document.body).getPropertyValue("--scene-bg").trim());
const camera = new THREE.PerspectiveCamera(40, 1, 10, 500000);
camera.up.set(0, 0, 1);
const controls = new OrbitControls(camera, canvas);
// The camera never goes under the floor: turning stops just above the level of what it looks at.
const MAX_POLAR = THREE.MathUtils.degToRad(88);
controls.maxPolarAngle = MAX_POLAR;
scene.add(new THREE.HemisphereLight(0xffffff, 0x445566, 1.6));
const sun = new THREE.DirectionalLight(0xffffff, 1.4);
sun.position.set(8000, -12000, 20000);
scene.add(sun);
const grid = new THREE.GridHelper(20000, 20, 0x8a96a3, 0xaab4bf);
grid.rotateX(Math.PI / 2);
scene.add(grid);
const model = new THREE.Group();
scene.add(model);
const ghosts = new THREE.Group();
scene.add(ghosts);
// While the chat shows a preview: the parts of the saved model that the preview moves or removes,
// see-through, so the engineer sees before and after together. Not pickable.
const before = new THREE.Group();
scene.add(before);
// Outline of the selected part, drawn on the rendered image: the same width in pixels from any angle,
// the accent blue of the Review list, and fainter where another part hides it (a nozzle inside the skirt).
const OUTLINE_STRENGTH = 6;
const OUTLINE_THICKNESS = 1.5;
const OUTLINE_HIDDEN = 0.45; // brightness of the hidden part of an outline
function makeOutline(colour) {
  const pass = new OutlinePass(new THREE.Vector2(1, 1), scene, camera);
  pass.edgeStrength = OUTLINE_STRENGTH;
  pass.edgeThickness = OUTLINE_THICKNESS;
  pass.edgeGlow = 0;
  pass.visibleEdgeColor.set(colour);
  pass.hiddenEdgeColor.set(colour).multiplyScalar(OUTLINE_HIDDEN);
  // Painted over, not added: added light washes the colour out on the pale background.
  pass.overlayMaterial.blending = THREE.NormalBlending;
  return pass;
}
// Review tab: a part still to review that sits inside another one (a nozzle inside the skirt, the bottom
// head inside it) is outlined in amber through it. Added light with a black visible edge, so only the
// hidden outline shows.
function makeHiddenOutline(colour) {
  const pass = new OutlinePass(new THREE.Vector2(1, 1), scene, camera);
  pass.edgeStrength = OUTLINE_STRENGTH;
  pass.edgeThickness = OUTLINE_THICKNESS;
  pass.edgeGlow = 0;
  pass.visibleEdgeColor.set(0x000000);
  pass.hiddenEdgeColor.set(colour);
  return pass;
}
const composer = new EffectComposer(renderer);
composer.addPass(new RenderPass(scene, camera));
const hiddenDrafts = makeHiddenOutline(css("--review-draft"));
const outline = makeOutline(css("--accent"));
composer.addPass(hiddenDrafts);
composer.addPass(outline); // after the amber one, so the selection is drawn on top
composer.addPass(new OutputPass());

function resize() {
  // The canvas, not its parent: with a drawing beside it the 3D only takes part of the view.
  const { clientWidth: w, clientHeight: h } = canvas;
  if (!w || !h) return;
  renderer.setSize(w, h, false);
  composer.setSize(w, h);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(canvas);
// A short camera flight (focusPart) eased in the render loop; dragging the view cancels it.
const FLIGHT_MS = 500;
let flight = null;
// The camera as it was before the list flew it somewhere: closing the group puts it back.
let viewBefore = null;
function rememberView() {
  if (!viewBefore) viewBefore = { position: camera.position.clone(), target: controls.target.clone() };
}
function flyTo(position, target) {
  flight = { from: camera.position.clone(), to: position.clone(), fromTarget: controls.target.clone(), toTarget: target.clone(), start: performance.now() };
}
function restoreView() {
  if (!viewBefore) return;
  flyTo(viewBefore.position, viewBefore.target);
  viewBefore = null;
  // The part the list highlighted goes with the zoom: the 3D goes back exactly as it was.
  state.selected = null;
  recolour();
}
controls.addEventListener("start", () => (flight = null));
// Where the camera stands around its target: distance, tilt from straight above, and turn round Z.
function aroundTarget(position, target) {
  const v = position.clone().sub(target);
  const r = Math.max(v.length(), 1e-6);
  return { r, tilt: Math.acos(THREE.MathUtils.clamp(v.z / r, -1, 1)), turn: Math.atan2(v.y, v.x) };
}
renderer.setAnimationLoop(() => {
  if (flight && !model.visible) flight = null; // the change view (changes.js) has taken the camera
  if (flight) {
    const t = Math.min(1, (performance.now() - flight.start) / FLIGHT_MS);
    const k = t * t * (3 - 2 * t);
    // The camera goes round what it looks at (angle and distance each ease on their own) instead of
    // in a straight line, which cut through the equipment and dipped under the floor on the way.
    const a = aroundTarget(flight.from, flight.fromTarget);
    const b = aroundTarget(flight.to, flight.toTarget);
    b.tilt = Math.min(b.tilt, MAX_POLAR);
    // Looking straight down has no side: take the side of the other end, so it does not spin.
    if (a.tilt < 0.02) a.turn = b.turn;
    if (b.tilt < 0.02) b.turn = a.turn;
    const sweep = Math.atan2(Math.sin(b.turn - a.turn), Math.cos(b.turn - a.turn)); // the short way round
    const r = a.r + (b.r - a.r) * k;
    const tilt = a.tilt + (b.tilt - a.tilt) * k;
    const turn = a.turn + sweep * k;
    controls.target.lerpVectors(flight.fromTarget, flight.toTarget, k);
    camera.position.set(Math.sin(tilt) * Math.cos(turn), Math.sin(tilt) * Math.sin(turn), Math.cos(tilt)).multiplyScalar(r).add(controls.target);
    if (t === 1) flight = null;
  }
  controls.update();
  composer.render();
  placeLabels();
  placeScale();
});

// A part is as weak as its weakest value, and red when a value behind it was assumed or none was read.
function partColour(paths) {
  const values = paths.map((p) => valueAt(p)).filter((v) => v && v.value !== null);
  if (!values.length || values.some(isAssumed)) return confColour(0, true);
  return confColour(Math.min(...values.map((v) => v.confidence)));
}
// The value group a part stands for: a change there highlights the part on the Delta tab.
function partKey(m) {
  if (m.object_type === "NOZZLE") return `nozzles.${m.name}`;
  if (m.object_type === "HEAD") return `heads.${m.name.split(" ")[1]}`;
  if (PACKAGE_ROLES.has(m.object_type) || m.paths?.[0]?.startsWith("package.")) return "package";
  return m.object_type.toLowerCase();
}
// What the selection panel calls a part: its object, and which piece of a package it is.
const partTitle = (m) => (partKey(m) === "package" ? `Package · ${m.name}` : objectLabel(partKey(m)));
const covers = (key, path) => path === key || path.startsWith(`${key}.`);

// The delta shown in 3D: the one that ends at this revision, else the one that starts from it.
function activeDelta() {
  return state.deltas.find((d) => d.to_revision === state.rev) ?? state.deltas.find((d) => d.from_revision === state.rev) ?? null;
}
const deltaTabOpen = () => document.querySelector('nav button[data-tab="delta"]').classList.contains("active");
// On the Delta tab the change colours always win, so a red part never means two things.
const showingChanges = () => deltaTabOpen() && activeDelta() !== null;

// added / removed when the whole part appears or disappears, modified when any of its values changed.
function partStatus(part) {
  const delta = activeDelta();
  if (!delta) return null;
  const key = partKey(part);
  let status = null;
  for (const c of delta.changes) {
    if (c.path === key && c.kind !== "modified") return c.kind;
    if (covers(key, c.path)) status = "modified";
  }
  return status;
}
const partChanges = (part) => (activeDelta()?.changes ?? []).filter((c) => covers(partKey(part), c.path));

function bboxOf(verts) {
  const box = [Infinity, Infinity, Infinity, -Infinity, -Infinity, -Infinity];
  for (let i = 0; i < verts.length; i += 3) {
    for (let k = 0; k < 3; k++) {
      box[k] = Math.min(box[k], verts[i + k]);
      box[k + 3] = Math.max(box[k + 3], verts[i + k]);
    }
  }
  return box;
}
const moved = (a, b) => a.bbox.some((v, i) => Math.abs(v - b.bbox[i]) > MOVE_TOL_MM);

function makeMesh(m, material) {
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(m.verts, 3));
  geometry.setIndex(m.faces);
  // Averaging the normals at every shared corner makes a box look like a pillow and melts a
  // cylinder's cap into its side: only smooth across faces that are nearly in line.
  const mesh = new THREE.Mesh(toCreasedNormals(geometry, CREASE_ANGLE), material);
  mesh.userData = { ...m, bbox: bboxOf(m.verts) };
  return mesh;
}
// The selected part is slightly lighter and outlined in the accent blue (outline pass above).
const SELECTED_LIGHTEN = 0.08;

function setLook(mesh, colour, opacity) {
  const material = mesh.material;
  material.color = colour;
  material.opacity = opacity;
  material.depthWrite = opacity === 1;
  if (material.transparent !== opacity < 1) {
    material.transparent = opacity < 1;
    material.needsUpdate = true;
  }
}

// Review tab: a part with values still to review is see-through amber; a part with none left keeps
// its Data colours, as "we have this one". What changed between revisions stays on the Delta tab.
const REVIEW_DRAFT_OPACITY = 0.5;
const reviewColours = () => reviewTabOpen() && model.children.length > 0;
const partFlagged = (part) => Object.entries(state.decisions).some(([path, d]) => d.action === "flag" && covers(partKey(part), path));
const hasPending = (part) => state.queue.some((p) => objectKey(p) === partKey(part));
// Inside another part: a nozzle in the skirt, the bottom head in it, or a nozzle drawn on top of another
// one. A part merely behind or touching another is not, so it never lights up.
const INTERIOR_TOL_MM = 20;
const CYLINDERS = ["Shell", "Support skirt"]; // checked against the round shape, not their square box
const NOT_CONTAINERS = ["Support saddles", "Support legs"]; // separate blocks: their box is mostly air
function corners([x0, y0, z0, x1, y1, z1]) {
  return [x0, x1].flatMap((x) => [y0, y1].flatMap((y) => [z0, z1].map((z) => [x, y, z])));
}
function contains(outer, inner) {
  if (outer === inner || NOT_CONTAINERS.includes(outer.name)) return false;
  const t = INTERIOR_TOL_MM;
  const inBox = [0, 1, 2].every((k) => inner.bbox[k] >= outer.bbox[k] - t && inner.bbox[k + 3] <= outer.bbox[k + 3] + t);
  if (!inBox || !CYLINDERS.includes(outer.name)) return inBox;
  // Round part: every corner of the inner box within the radius around its axis (its longest side).
  const size = [0, 1, 2].map((k) => outer.bbox[k + 3] - outer.bbox[k]);
  const axis = size.indexOf(Math.max(...size));
  const across = [0, 1, 2].filter((k) => k !== axis);
  const centre = across.map((k) => (outer.bbox[k] + outer.bbox[k + 3]) / 2);
  const radius = Math.min(...across.map((k) => size[k] / 2));
  // A head is round too: its centre's distance from the axis plus its radius. Anything else: its corners.
  if (inner.name.startsWith("Head")) {
    const offset = Math.hypot(...across.map((k, i) => (inner.bbox[k] + inner.bbox[k + 3]) / 2 - centre[i]));
    return offset + Math.max(...across.map((k) => (inner.bbox[k + 3] - inner.bbox[k]) / 2)) <= radius + t;
  }
  return corners(inner.bbox).every((c) => Math.hypot(c[across[0]] - centre[0], c[across[1]] - centre[1]) <= radius + t);
}
const isInterior = (part) => model.children.some(({ userData: outer }) => contains(outer, part));

function recolour() {
  const review = reviewColours();
  const changes = !review && showingChanges();
  const toggle = $("colorConf");
  toggle.disabled = changes || review;
  toggle.parentElement.title = review
    ? "The Review tab colours parts by what is left to review; open Data to colour by confidence"
    : changes
      ? "The Delta tab colours parts by change; open another tab to colour by confidence"
      : "";
  // The tooltip already says it: the hint in the header cost a hundred pixels of a one-line bar.
  $("colorConfWhy").textContent = "";
  const byConf = toggle.checked && !changes && !review;
  const current = new Map(model.children.map((m) => [m.userData.guid, m.userData]));
  for (const mesh of model.children) {
    const part = mesh.userData;
    let colour = new THREE.Color(ROLE_COLOURS[part.object_type] ?? 0x999999);
    let opacity = 1;
    if (byConf) colour = new THREE.Color(partColour(part.paths || []));
    else if (review) {
      if (partFlagged(part)) colour = new THREE.Color(css("--bad"));
      else if (hasPending(part)) {
        colour = new THREE.Color(css("--review-draft"));
        opacity = REVIEW_DRAFT_OPACITY;
      }
    } else if (changes) {
      const status = partStatus(part);
      colour = new THREE.Color(css(status ? STATUS_VAR[status] : "--faded"));
      if (!status) opacity = FADED_OPACITY;
    }
    if (state.selected === part) {
      colour.offsetHSL(0, 0, SELECTED_LIGHTEN);
      opacity = 1;
    }
    setLook(mesh, colour, opacity);
  }
  const picked = [...model.children, ...ghosts.children].find((m) => m.userData === state.selected);
  outline.selectedObjects = picked ? [picked] : [];
  hiddenDrafts.selectedObjects = review ? model.children.filter((m) => hasPending(m.userData) && isInterior(m.userData)) : [];
  // Ghosts: parts of the other revision that are missing here, or that moved and changed.
  for (const ghost of ghosts.children) {
    const part = ghost.userData;
    const status = partStatus(part);
    const twin = current.get(part.guid);
    ghost.visible = changes && status !== null && (!twin || moved(part, twin));
    const colour = new THREE.Color(css(status ? STATUS_VAR[status] : "--faded"));
    setLook(ghost, colour, state.selected === part ? 0.6 : GHOST_OPACITY);
  }
  refreshLabels();
  renderLegend();
  syncUrl();
}

// ---------- names on the 3D ----------
// Every nozzle carries its mark, and an arrow on the ground shows where the angles start, so the
// model can be checked against the drawing without opening the list. Plain HTML over the canvas:
// the text stays sharp and the same size at any zoom.
const LABEL_GAP = 1.15; // label this far past the nozzle's outer end, in half nozzle lengths
const GUIDE_REACH = 1.5; // length of the 0° arrow, in vessel radii
const PACKAGE_LABEL_MM = 60; // a package nozzle's label this much past its flange
const labelLayer = $("labels");
const guides = new THREE.Group();
scene.add(guides);
let labels = [];
function addLabel(text, anchor, cls, part = null) {
  const el = document.createElement("div");
  el.className = `part-label ${cls}`;
  el.textContent = text;
  labelLayer.appendChild(el);
  labels.push({ el, anchor, part, text });
}
function buildLabels() {
  labelLayer.innerHTML = "";
  labels = [];
  guides.clear();
  const shell = model.children.find((m) => m.userData.object_type === "SHELL");
  if (!shell) return labelPackageNozzles();
  const body = new THREE.Box3().setFromObject(shell);
  const size = body.getSize(new THREE.Vector3());
  const centre = body.getCenter(new THREE.Vector3());
  const horizontal = size.x > size.z;
  const axis = horizontal ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 0, 1);
  const radius = (horizontal ? Math.min(size.y, size.z) : Math.min(size.x, size.y)) / 2;
  for (const mesh of model.children) {
    if (mesh.userData.object_type !== "NOZZLE") continue;
    const box = new THREE.Box3().setFromObject(mesh);
    const mid = box.getCenter(new THREE.Vector3());
    const from = mid.clone().sub(centre);
    const along = from.dot(axis);
    let out = from.clone().addScaledVector(axis, -along);
    if (out.length() < radius * 0.2) out = axis.clone().multiplyScalar(Math.sign(along) || 1); // on a head, along the axis
    out.normalize();
    const half = box.getSize(new THREE.Vector3()).multiplyScalar(0.5);
    const reach = Math.abs(out.x) * half.x + Math.abs(out.y) * half.y + Math.abs(out.z) * half.z;
    addLabel(mesh.userData.name, mid.addScaledVector(out, reach * LABEL_GAP), "nozzle", mesh.userData);
  }
  // Where 0° is and which way the angles grow (ga2model/geometry: plan_direction, section_direction):
  // standing, 0° = +Y and 90° = +X on the ground; lying, 0° = up and 90° = -Y, drawn at one end.
  const whole = new THREE.Box3().setFromObject(model);
  const origin = horizontal ? new THREE.Vector3(whole.min.x - radius * 0.4, centre.y, centre.z) : new THREE.Vector3(centre.x, centre.y, whole.min.z);
  const zero = horizontal ? new THREE.Vector3(0, 0, 1) : new THREE.Vector3(0, 1, 0);
  const ninety = horizontal ? new THREE.Vector3(0, -1, 0) : new THREE.Vector3(1, 0, 0);
  const colour = new THREE.Color(css("--accent"));
  const reach = radius * GUIDE_REACH;
  guides.add(new THREE.ArrowHelper(zero, origin, reach, colour, reach * 0.18, reach * 0.09));
  guides.add(new THREE.ArrowHelper(ninety, origin, reach * 0.6, colour, reach * 0.12, reach * 0.06));
  addLabel("0°", origin.clone().addScaledVector(zero, reach * 1.12), "guide");
  addLabel("90°", origin.clone().addScaledVector(ninety, reach * 0.72), "guide");
}
// A pump or compressor package's nozzles carry their marks too, set off the machines they stand
// on: away from the middle of the driver, coupling and casing, on the side the nozzle points to.
// There is no vessel axis, so no angle arrows.
function labelPackageNozzles() {
  const machinery = model.children.filter((m) => !["NOZZLE", "SUPPORT"].includes(m.userData.object_type));
  if (!machinery.length) return;
  const centre = new THREE.Box3();
  for (const m of machinery) centre.expandByObject(m);
  const middle = centre.getCenter(new THREE.Vector3());
  for (const mesh of model.children) {
    if (mesh.userData.object_type !== "NOZZLE") continue;
    const box = new THREE.Box3().setFromObject(mesh);
    const mid = box.getCenter(new THREE.Vector3());
    const out = mid.clone().sub(middle);
    if (out.length() < 1) out.set(0, 0, 1);
    out.normalize();
    const half = box.getSize(new THREE.Vector3()).multiplyScalar(0.5);
    const reach = Math.abs(out.x) * half.x + Math.abs(out.y) * half.y + Math.abs(out.z) * half.z;
    addLabel(mesh.userData.name, mid.addScaledVector(out, reach * LABEL_GAP + PACKAGE_LABEL_MM), "nozzle", mesh.userData);
  }
}
// The selected nozzle's label also says where it is: "A1 · EL 23090 mm · 90°".
function refreshLabels() {
  for (const { el, part, text } of labels) {
    if (!part) continue;
    const selected = part === state.selected;
    const at = (field, write) => {
      const v = valueAt(`nozzles.${part.name}.${field}`);
      return v && v.value !== null && v.value !== undefined ? ` · ${write(v)}` : "";
    };
    el.textContent = selected ? `${text}${at("elevation", (v) => `EL ${v.value} ${v.unit ?? ""}`.trim())}${at("orientation", (v) => `${v.value}°`)}` : text;
    el.classList.toggle("selected", selected);
    el.classList.toggle("flagged", partFlagged(part));
  }
}
const projected = new THREE.Vector3();
function placeLabels() {
  const show = $("showLabels").checked && model.visible && labels.length > 0;
  labelLayer.classList.toggle("hidden", !show);
  guides.visible = show;
  if (!show) return;
  const { clientWidth: w, clientHeight: h } = canvas;
  for (const { el, anchor } of labels) {
    projected.copy(anchor).project(camera);
    const behind = projected.z > 1;
    el.style.display = behind ? "none" : "";
    if (!behind) el.style.transform = `translate(${((projected.x + 1) / 2) * w}px, ${((1 - projected.y) / 2) * h}px) translate(-50%, -50%)`;
  }
}

function reviewLegend() {
  const parts = model.children.map((m) => m.userData);
  const done = parts.filter((p) => !hasPending(p)).length;
  const noPart = state.meshKeys ? reviewSections().filter((o) => !state.meshKeys.has(o.key)).length : 0;
  const fill = (colour, opacity, text) =>
    `<div><span class="swatch" style="background:${colour};opacity:${opacity}"></span>${text}</div>`;
  const shell = `#${new THREE.Color(ROLE_COLOURS.SHELL).getHexString()}`;
  return `<b>Review: ${done} / ${parts.length} parts done</b>
    ${fill(css("--review-draft"), REVIEW_DRAFT_OPACITY, `<span title="Values still to review">to check</span>`)}
    ${parts.some(partFlagged) ? fill(css("--bad"), 1, `<span title="Marked as wrong by the engineer">marked</span>`) : ""}
    ${fill(shell, 1, `<span title="Nothing to check: read with confidence 80% or more, or already reviewed">done</span>`)}
    <div><span class="swatch ring dashed" style="border-color:${css("--review-draft")}"></span><span title="A value still to review inside a part that is otherwise done">inside</span></div>
    <div><span class="swatch ring" style="border-color:${css("--accent")}"></span>selected</div>
    ${noPart ? `<div class="muted" title="These have data but no 3D part: see the list of objects">${noPart} without part</div>` : ""}`;
}

function renderLegend() {
  let box = $("legend");
  if (!box) {
    box = document.createElement("div");
    box.id = "legend";
    box.className = "overlay hidden";
    $("view").appendChild(box);
  }
  const delta = activeDelta();
  if (!model.children.length) return box.classList.add("hidden");
  if (reviewColours()) {
    box.innerHTML = reviewLegend();
    return box.classList.remove("hidden");
  }
  if (!showingChanges()) {
    const swatch = (c, text) => `<div><span class="swatch" style="background:${c}"></span>${text}</div>`;
    if (!$("colorConf").checked) {
      // The plain colours: which kind of part each one is.
      const roles = [...new Set(model.children.map((m) => m.userData.object_type))];
      const hex = (role) => `#${new THREE.Color(ROLE_COLOURS[role] ?? 0x999999).getHexString()}`;
      box.innerHTML = `<b>Parts of the 3D model</b>${roles.map((r) => swatch(hex(r), ROLE_NAMES[r] ?? r.toLowerCase())).join("")}
        <div class="muted">Click a part to see its values</div>`;
      return box.classList.remove("hidden");
    }
    box.innerHTML = `<b>Confidence of the values behind each part</b>${confKey("div")}`;
    return box.classList.remove("hidden");
  }
  const counts = { added: new Set(), modified: new Set(), removed: new Set() };
  for (const mesh of [...model.children, ...ghosts.children]) {
    const status = partStatus(mesh.userData);
    if (status) counts[status].add(mesh.userData.name);
  }
  const keys = [...model.children, ...ghosts.children].map((m) => partKey(m.userData));
  const loose = delta.changes.filter((c) => !keys.some((k) => covers(k, c.path)));
  const row = (status) =>
    `<div><span class="swatch" style="background:${css(STATUS_VAR[status])}"></span>${counts[status].size} ${STATUS_LABEL[status]}</div>`;
  const named = loose.map((c) => c.path).slice(0, LOOSE_SHOWN).join(", ");
  const more = loose.length > LOOSE_SHOWN ? ` +${loose.length - LOOSE_SHOWN}` : "";
  // The path of the value is the tooltip: in the legend it only needs to say how many are not drawn.
  const looseText = loose.length ? `<div class="muted" title="${escapeHtml(named + more)}">${loose.length} without a 3D part</div>` : "";
  box.innerHTML = `<b>${delta.from_revision} → ${delta.to_revision}</b>
    ${row("added")}${row("modified")}${row("removed")}
    <div><span class="swatch" style="background:${css("--faded")}"></span>unchanged (faded)</div>
    <div><span class="swatch ghost" style="background:${css("--faded")}"></span>see-through: as in ${state.other?.rev ?? "the other revision"}</div>
    ${looseText}`;
  box.classList.remove("hidden");
}

// Without the main dimensions there is no IFC: say why instead of showing an empty scene.
function renderEmpty(hasModel) {
  let box = $("empty");
  if (!box) {
    box = document.createElement("div");
    box.id = "empty";
    box.className = "overlay hidden";
    $("view").appendChild(box);
  }
  if (hasModel) return box.classList.add("hidden");
  const missing = requiredPaths().filter((p) => !valueAt(p) || valueAt(p).value === null);
  const why = missing.length ? `${missing.join(" and ")} could not be read from the drawing.` : "the geometry could not be built.";
  box.innerHTML = `<b>No 3D model for ${escapeHtml(state.tag)} ${escapeHtml(state.rev)} yet</b>
    <div class="muted">${escapeHtml(why)} Fill ${missing.length ? "it" : "the missing values"} in the Review tab to build the model.</div>`;
  box.classList.remove("hidden");
}

async function loadMeshes() {
  const { tag, rev, preview } = state;
  // While the engineer chat shows a preview (chat.js), draw its model instead of the real one.
  const base = `/api/${tag}/${rev}`;
  const meshes = await api(preview ? `${base}/chat/${preview}/meshes` : `${base}/meshes`);
  // Another revision was picked, or the preview opened or closed, meanwhile: that load draws instead.
  if (state.tag !== tag || state.rev !== rev || state.preview !== preview) return;
  const keepView = model.children.length > 0;
  const selectedKey = state.selected ? partKey(state.selected) : null;
  model.clear();
  for (const m of meshes) {
    const material = new THREE.MeshStandardMaterial({ metalness: 0.25, roughness: 0.55, side: THREE.DoubleSide });
    model.add(makeMesh(m, material));
  }
  // The meshes are new objects after a decision: keep the same part selected.
  if (selectedKey) state.selected = model.children.find((m) => partKey(m.userData) === selectedKey)?.userData ?? null;
  buildLabels();
  await loadGhosts();
  await loadBefore(preview, meshes);
  state.meshKeys = new Set(model.children.map((m) => partKey(m.userData)));
  renderReview(); // the "no 3D part" flags need the meshes
  renderEmpty(meshes.length > 0);
  recolour();
  if (!keepView && meshes.length) frame();
}

const BEFORE_OPACITY = 0.22; // in the accent colour: grey disappears on the dark background
async function loadBefore(preview, previewMeshes) {
  before.clear();
  if (!preview) return;
  const saved = await api(`/api/${state.tag}/${state.rev}/meshes`).catch(() => []);
  if (state.preview !== preview) return;
  const after = new Map(previewMeshes.map((m) => [partKey(m), { bbox: bboxOf(m.verts) }]));
  for (const m of saved) {
    // Outer faces only, pushed back in depth: where it coincides with the new model (same shell
    // radius) the solid always wins instead of flickering in stripes, and it is drawn first.
    const material = new THREE.MeshBasicMaterial({ polygonOffset: true, polygonOffsetFactor: 4, polygonOffsetUnits: 4 });
    const mesh = makeMesh(m, material);
    mesh.renderOrder = -1;
    const twin = after.get(partKey(m));
    if (twin && !moved(mesh.userData, twin)) continue;
    setLook(mesh, new THREE.Color(css("--accent")), BEFORE_OPACITY);
    before.add(mesh);
  }
}

async function loadGhosts() {
  ghosts.clear();
  state.other = null;
  const delta = activeDelta();
  if (!delta) return;
  const rev = delta.to_revision === state.rev ? delta.from_revision : delta.to_revision;
  const meshes = await api(`/api/${state.tag}/${rev}/meshes`).catch(() => []);
  state.other = { rev };
  for (const m of meshes) {
    const material = new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false, side: THREE.DoubleSide });
    ghosts.add(makeMesh(m, material));
  }
}

function partForPath(path) {
  const all = [...model.children, ...ghosts.children.filter((g) => g.visible)];
  return all.find((m) => covers(partKey(m.userData), path)) ?? null;
}
// A section with one part flies to it; one with several (all nozzles, both heads) frames them all and
// singles out none, because there is no single part to point at.
function focusSection(key) {
  leavePrevious(`section ${key}`);
  const meshes = model.children.filter((m) => covers(partKey(m.userData), key));
  if (!meshes.length) {
    state.selected = null;
    recolour();
    flyHome();
    return;
  }
  if (meshes.length === 1) return focusPart(meshes[0]);
  const box = new THREE.Box3();
  meshes.forEach((m) => box.expandByObject(m));
  const centre = box.getCenter(new THREE.Vector3());
  const reach = Math.max(box.getSize(new THREE.Vector3()).length(), 1);
  const direction = camera.position.clone().sub(controls.target).normalize();
  rememberView();
  state.selected = null;
  recolour();
  flyTo(centre.clone().add(direction.multiplyScalar(Math.max(reach * 1.25, fitDistance(box, direction)))), centre);
}

// Any click on something that belongs to an object (a Data group or row, a Finding, a part in 3D)
// brings that object in front of the camera. One with no 3D part shows the whole equipment.
// Picking something else puts away what belonged to the one before: the card of its value with the
// picture, and its drawing. `what` names the thing picked (a value, a section, a part); picking the
// same one again closes nothing. A part picked in the 3D keeps the drawing: it changes to that part.
function leavePrevious(what, keepDrawing = false) {
  if (state.picked === what) return;
  state.picked = what;
  closeEvidence();
  state.evidencePath = null;
  if (!keepDrawing && drawingOpen()) closeDrawing();
}
function showObject(path) {
  leavePrevious(path);
  const mesh = partForPath(objectKey(path));
  if (mesh) focusPart(mesh);
  else {
    state.selected = null;
    recolour();
    flyHome();
  }
  if (!mesh || !$("selection").classList.contains("hidden")) renderSelection();
  markSelectedGroup();
}
const FOCUS_RISE = 0.35; // look slightly down on the part
const FOCUS_TURN = 1; // how far round the vessel axis from straight out (1 = 45 deg)
const FOCUS_REACH = 0.85; // aim this far out along a nozzle, from the vessel axis to its flange
const FOCUS_SIZES = 1.5; // camera distance in part sizes...
const FOCUS_DIAMETERS = 1.8; // ...but never closer than this many vessel diameters
// Highlight a part and fly the camera in front of it: on the side of the vessel the part sticks out
// of, so a nozzle behind the shell is not hidden by it. Parts on the axis (shell, heads, support)
// keep the current viewing side.
function focusPart(mesh) {
  if (!mesh) return;
  state.selected = mesh.userData;
  recolour();
  const part = new THREE.Box3().setFromObject(mesh);
  if (!model.children.some((m) => m.userData.object_type === "SHELL")) return focusPackagePart(part);
  const vessel = new THREE.Box3().setFromObject(model);
  const size = vessel.getSize(new THREE.Vector3());
  const horizontal = size.x > size.z; // the vessel axis is its longest side: X lying, Z standing
  const axis = horizontal ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 0, 1);
  const diameter = horizontal ? Math.min(size.y, size.z) : Math.min(size.x, size.y);
  const axisPoint = vessel.getCenter(new THREE.Vector3());
  const radial = (v) => v.clone().sub(axis.clone().multiplyScalar(v.dot(axis)));
  let aim = part.getCenter(new THREE.Vector3());
  const out = radial(aim.clone().sub(axisPoint));
  // A part on the axis keeps the side it is seen from: with the turn below added on every click, each
  // click on the shell or a head sent the camera another 45 degrees round, without end.
  const onAxis = out.length() < diameter * 0.1;
  if (onAxis) {
    out.copy(radial(camera.position.clone().sub(controls.target)));
    if (out.lengthSq() < 1e-6) out.set(...HOME_FROM).copy(radial(out)); // looking along the axis: the usual side
  } else {
    // A nozzle is drawn from the vessel axis outwards, so the middle of its box can be inside the
    // shell: aim near its outer end, the flange, instead.
    const outward = out.clone().normalize();
    let reach = 0;
    for (const x of [part.min.x, part.max.x])
      for (const y of [part.min.y, part.max.y])
        for (const z of [part.min.z, part.max.z]) reach = Math.max(reach, new THREE.Vector3(x, y, z).sub(axisPoint).dot(outward));
    aim = aim.addScaledVector(outward, reach * FOCUS_REACH - out.length());
  }
  // Three-quarter view: straight down a nozzle's axis it is just a ring (and the shell shows through
  // its bore), so turn part of the way round the vessel axis to see it side-on against the shell.
  // The rise only counts across the nozzle: on top of a lying vessel "up" is the nozzle's own axis.
  out.normalize();
  const round = axis.clone().cross(out).normalize().multiplyScalar(FOCUS_TURN);
  const up = new THREE.Vector3(0, 0, 1);
  const rise = up.sub(out.clone().multiplyScalar(up.dot(out))).multiplyScalar(FOCUS_RISE);
  // On the axis the camera only comes nearer, along the line it already looks: the turn and the rise
  // are for nozzles, and added on every click they walked the view round and up without end.
  const current = camera.position.clone().sub(controls.target);
  const direction = onAxis && current.lengthSq() > 1e-6 ? current.normalize() : out.clone().add(round).add(rise).normalize();
  // Far enough to see the whole part in this panel, tall or narrow (the 3D shrinks beside the drawing).
  const distance = Math.max(part.getSize(new THREE.Vector3()).length() * FOCUS_SIZES, diameter * FOCUS_DIAMETERS, fitDistance(part, direction));
  rememberView();
  flyTo(aim.clone().add(direction.multiplyScalar(distance)), aim);
}
// A pump or compressor package has no vessel axis to look along: its parts are seen from the
// usual corner, near enough to pick out the part, never closer than a share of the whole view.
const PACKAGE_FOCUS_ROOM = 2.5; // the part and some of the machines around it
const PACKAGE_FOCUS_MIN = 0.35; // of the distance that shows the whole package
function focusPackagePart(part) {
  const home = homeView();
  const direction = home.position.clone().sub(home.target).normalize();
  const whole = home.position.distanceTo(home.target);
  const distance = THREE.MathUtils.clamp(fitDistance(part, direction) * PACKAGE_FOCUS_ROOM, whole * PACKAGE_FOCUS_MIN, whole);
  const aim = part.getCenter(new THREE.Vector3());
  rememberView();
  flight = {
    from: camera.position.clone(),
    to: aim.clone().addScaledVector(direction, distance),
    fromTarget: controls.target.clone(),
    toTarget: aim,
    start: performance.now(),
  };
}
// The whole equipment in view, from the usual corner.
const HOME_FROM = [0.9, -1.3, 0.5];
const FIT_MARGIN = 1.08; // a little room around the equipment
function homeView(from = HOME_FROM) {
  const box = new THREE.Box3().setFromObject(model);
  const size = box.getSize(new THREE.Vector3());
  const centre = box.getCenter(new THREE.Vector3());
  const radius = Math.max(size.x, size.y, size.z);
  const direction = new THREE.Vector3(...from).normalize();
  return { radius, target: centre, position: centre.clone().addScaledVector(direction, fitDistance(box, direction)) };
}
// How far back along `direction` the camera stands to see the whole box, in both directions of the
// view: a long pump skid in a narrow 3D panel is held by its width, a column by its height.
function fitDistance(box, direction) {
  const centre = box.getCenter(new THREE.Vector3());
  const forward = direction.clone().negate();
  const right = forward.clone().cross(camera.up);
  if (right.lengthSq() < 1e-9) right.set(1, 0, 0); // looking straight down
  right.normalize();
  const up = right.clone().cross(forward).normalize();
  const tanV = Math.tan(THREE.MathUtils.degToRad(camera.fov / 2));
  const tanH = tanV * camera.aspect;
  let distance = 0;
  for (const x of [box.min.x, box.max.x])
    for (const y of [box.min.y, box.max.y])
      for (const z of [box.min.z, box.max.z]) {
        const corner = new THREE.Vector3(x, y, z).sub(centre);
        const toward = corner.dot(direction); // corners nearer the camera need more room
        distance = Math.max(distance, toward + Math.abs(corner.dot(right)) / tanH, toward + Math.abs(corner.dot(up)) / tanV);
      }
  return distance * FIT_MARGIN;
}
function frame() {
  const { radius, target, position } = homeView();
  camera.position.copy(position);
  controls.target.copy(target);
  camera.near = radius / 100;
  camera.far = radius * 100;
  camera.updateProjectionMatrix();
}
// The views of a drawing: front (elevation), plan (from above) and side. `fit` is the usual corner.
const VIEW_FROM = { front: [0, -1, 0], side: [1, 0, 0], plan: [0, -0.001, 1] }; // plan: a hair off straight down, which the orbit cannot hold
function viewFrom(name) {
  if (!model.children.length) return;
  if (name === "fit") return flyHome();
  const { target, position } = homeView(VIEW_FROM[name]);
  flight = { from: camera.position.clone(), to: position, fromTarget: controls.target.clone(), toTarget: target, start: performance.now() };
}
document.querySelectorAll("#viewTools button").forEach((btn) => btn.addEventListener("click", () => viewFrom(btn.dataset.view)));
// A scale bar for the centre of the view: a round length (1, 2 or 5 times a power of ten) about
// SCALE_PX wide. In perspective it only holds at that depth, which is where the eye is looking.
const SCALE_PX = 110;
let scaleShown = "";
function placeScale() {
  const bar = $("scaleBar");
  const h = canvas.clientHeight;
  bar.classList.toggle("hidden", !h || !model.children.length || !model.visible);
  if (!h || !model.children.length) return;
  const mmPerPx = (2 * camera.position.distanceTo(controls.target) * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2))) / h;
  const power = 10 ** Math.floor(Math.log10(mmPerPx * SCALE_PX));
  const length = [5, 2, 1].map((n) => n * power).find((v) => v <= mmPerPx * SCALE_PX) ?? power;
  const width = Math.round(length / mmPerPx);
  const text = length >= 1000 ? `${length / 1000} m` : `${length} mm`;
  if (scaleShown === `${width}|${text}`) return;
  scaleShown = `${width}|${text}`;
  bar.querySelector("i").style.width = `${width}px`;
  bar.querySelector("span").textContent = text;
}
// Fly back out to the whole equipment, e.g. on opening an object that has no 3D part.
function flyHome() {
  if (!model.children.length) return;
  const { target, position } = homeView();
  flight = { from: camera.position.clone(), to: position, fromTarget: controls.target.clone(), toTarget: target, start: performance.now() };
}

const raycaster = new THREE.Raycaster();
// The part whose label is under the pointer, shaped like a raycaster hit.
function labelHit(event) {
  if (!$("showLabels").checked || !model.visible) return null;
  const under = labels.find(({ el, part }) => {
    if (!part) return false;
    const r = el.getBoundingClientRect();
    return event.clientX >= r.left && event.clientX <= r.right && event.clientY >= r.top && event.clientY <= r.bottom;
  });
  const object = under && model.children.find((m) => m.userData === under.part);
  return object ? { object } : null;
}
// Turning the view ends in a click too: only a press and release on the same spot picks a part.
const CLICK_SLOP_PX = 5;
let pressedAt = null;
canvas.addEventListener("pointerdown", (e) => (pressedAt = { x: e.clientX, y: e.clientY }));
canvas.addEventListener("click", (event) => {
  if (pressedAt && Math.hypot(event.clientX - pressedAt.x, event.clientY - pressedAt.y) > CLICK_SLOP_PX) return;
  const rect = canvas.getBoundingClientRect();
  const pointer = new THREE.Vector2(((event.clientX - rect.left) / rect.width) * 2 - 1, -((event.clientY - rect.top) / rect.height) * 2 + 1);
  raycaster.setFromCamera(pointer, camera);
  const targets = [...model.children, ...ghosts.children.filter((g) => g.visible)];
  // A label lets the click through to the canvas: on a nozzle's mark it picks that nozzle.
  const hit = raycaster.intersectObjects(targets)[0] ?? labelHit(event);
  state.selected = hit ? hit.object.userData : null;
  // A click on the empty background puts away what is open over the 3D: the card of a value with its
  // picture, and the drawing beside the model. Turning the model (a drag) closes nothing.
  if (!hit) {
    hidePartPanels();
    if (drawingOpen()) closeDrawing();
    state.picked = null;
    // ...and the camera goes back to the whole equipment, from the usual corner.
    viewBefore = null;
    flyHome();
  } else leavePrevious(partKey(hit.object.userData), true);
  if (hit && model.children.includes(hit.object)) focusPart(hit.object);
  recolour();
  renderData();
  if (state.selected) revealInList(partKey(state.selected));
  else markSelectedGroup();
  renderSelection();
});

// A double click on the model closes the section the list has open: same as clicking it again.
canvas.addEventListener("dblclick", (event) => {
  event.preventDefault();
  closeOpenSection();
});

// Floating panel with the values behind the selected part (and its changes on the Delta tab).
function renderSelection() {
  const panel = $("selection");
  // With the drawing beside the 3D, picking another part brings up its drawing.
  if (besideDrawing() && state.selected && drawing.title !== state.selected.name && model.children.some((m) => m.userData === state.selected))
    openDrawing(state.selected.name, state.selected.paths);
  if (!state.selected) return panel.classList.add("hidden");
  const rows = state.selected.paths
    .map((p) => [p, valueAt(p)])
    .filter(([, v]) => v && v.value !== null)
    .map(([p, v]) => `<tr class="row" data-path="${escapeHtml(p)}"><td title="${escapeHtml(p)}">${escapeHtml(fieldLabel(p))}</td><td>${escapeHtml(plainValue(v))} ${originChip(v)}${otherReading(p) ? `<span class="warn-mark" title="Another reading says ${escapeHtml(otherReading(p).value)}: see Findings">⚠ also ${escapeHtml(otherReading(p).value)}</span>` : ""}${noteMark(p)}</td><td>${confChip(v)}</td></tr>`)
    .join("");
  const changes = showingChanges() ? partChanges(state.selected) : [];
  const status = showingChanges() ? partStatus(state.selected) : null;
  const ghostNote = ghosts.children.some((g) => g.userData === state.selected) ? ` · as in ${state.other.rev}` : "";
  const changeRows = changes
    .map((c, i) => `<div class="change-row" data-i="${i}"><span class="swatch" style="background:${css(STATUS_VAR[c.kind])}"></span>${escapeHtml(c.summary)}</div>`)
    .join("");
  const header = status ? `<div><b>${STATUS_LABEL[status]}</b>${ghostNote}</div>${changeRows}` : "";
  panel.innerHTML = `<button class="close" onclick="this.parentElement.classList.add('hidden')">✕</button>
    <b title="${escapeHtml(`${state.selected.ifc_class} · ${state.selected.guid}`)}">${escapeHtml(partTitle(state.selected))}</b>${header}<table>${rows}</table>
    <div class="selection-actions">
      <button class="show-drawing">Show on drawing</button>
      <button class="show-review secondary">Review</button>
    </div>
    ${state.eq && !ghosts.children.some((g) => g.userData === state.selected) ? noteBox(partKey(state.selected)) : ""}`;
  wireNotes(panel);
  panel.classList.remove("hidden");
  const showOnDrawing = () => openDrawing(state.selected.name, state.selected.paths);
  panel.querySelector(".show-drawing").addEventListener("click", showOnDrawing);
  // Review of the part in front: the section opens and the camera keeps its place. The tab is a
  // click on its button, because showTab lives inside init().
  panel.querySelector(".show-review").addEventListener("click", () => {
    document.querySelector('nav button[data-tab="review"]')?.click();
    revealGroup(partKey(state.selected));
  });

  panel.querySelectorAll("tr.row").forEach((tr) => tr.addEventListener("click", () => showEvidence(tr.dataset.path, valueAt(tr.dataset.path))));
  panel.querySelectorAll(".change-row").forEach((div) => div.addEventListener("click", () => showChangeEvidence(changes[div.dataset.i])));
}

// ---------- why this value ----------
// Every reading the program found for a value and why it used one of them (trace.jsonl), in words.
const WHY_REASON = {
  kept: "used",
  "non-preferred document": "not used: the other document has priority",
  "weaker agreement": "not used: fewer readings agree on it",
};
const WHY_PLACE = {
  table: "in a table",
  label: "on a label of the drawing",
  derived: "calculated from other values",
  plan_angle: "in the plan view",
  keyword: "beside its keyword",
  dimension: "on a dimension line",
  filename: "in the file name",
  tag_code: "in the tag",
};
function whyHtml(record) {
  const say = (value, unit) => plainValue({ value, unit });
  if (record.method === "default" || !record.clusters?.length) {
    const guess = record.value === null || record.value === undefined ? "" : ` The model uses ${say(record.value, record.unit)}${record.filled_by ? ` (${record.filled_by})` : ""} so that the 3D can be drawn.`;
    return `<p><b>Nobody read it.</b> The program did not find this value in the documents.${escapeHtml(guess)}</p>`;
  }
  const n = record.clusters.length;
  const readings = record.clusters
    .map((c) => {
      const kept = c.reason === "kept";
      const places = c.readings
        .map((r) => `${docKind(r.document)}${r.page ? ` page ${r.page}` : ""}, ${WHY_PLACE[r.origin] ?? r.origin ?? "read"}: “${r.raw_text ?? ""}”`)
        .map((line) => `<li>${escapeHtml(line)}</li>`)
        .join("");
      return `<div class="why-reading${kept ? " kept" : ""}"><b>${escapeHtml(say(c.value, c.unit))}</b> <span class="chip${kept ? " origin-approved" : ""}">${escapeHtml(WHY_REASON[c.reason] ?? c.reason ?? "")}</span><ul>${places}</ul></div>`;
    })
    .join("");
  const checks = (record.checks ?? []).map((c) => `<li>${escapeHtml(checkWords(c))}</li>`).join("");
  return `<p>The program found <b>${n === 1 ? "one reading" : `${n} different readings`}</b> for this value${n > 1 ? " and had to choose" : ""}:</p>${readings}
    ${checks ? `<p class="muted">Checks it ran afterwards:</p><ul class="muted">${checks}</ul>` : ""}
    <p class="muted">Confidence ${Math.round((record.confidence ?? 0) * 100)}%: how strong the reading it used is.</p>`;
}
// The program's own check lines, in words where they are common.
function checkWords(check) {
  const agree = check.match(/^sources agree: (\d+)$/);
  if (agree) return agree[1] === "1" ? "only one document gives this value" : `${agree[1]} documents give the same value`;
  const other = check.match(/^(?:conflict|changed since): (.+?) \((.+)\)$/);
  if (other) return `another reading says ${plainText(other[1])} (${docKind(other[2])})`;
  return check.replace(/^ok: /, "passed: ");
}
const whyBox = (path) => `<details class="why" data-why="${escapeHtml(path)}"><summary>Why this value?</summary><div class="why-body muted">Looking…</div></details>`;
function wireWhy(root) {
  root.querySelectorAll("details.why").forEach((box) => {
    box.addEventListener("click", (e) => e.stopPropagation());
    box.addEventListener("toggle", async () => {
      if (!box.open || box.dataset.loaded) return;
      box.dataset.loaded = "1";
      const body = box.querySelector(".why-body");
      try {
        const q = new URLSearchParams({ path: box.dataset.why });
        body.innerHTML = whyHtml(await api(`/api/${state.tag}/${state.rev}/trace?${q}`));
        body.classList.remove("muted");
      } catch {
        body.textContent = "The program kept no record of how it read this value.";
      }
    });
  });
}

// What the History diary (versioning.js) needs from here: the same names, and a way to show an object.
window.ga2modelNames = { valueName: (path) => (state.eq && !valueAt(path) ? objectLabel(path) : valueName(path)), objectName: (path) => objectLabel(objectKey(path)) };
window.addEventListener("ga2model:show", (e) => {
  if (e.detail.rev === state.rev && state.eq) showObject(e.detail.path);
});

// ---------- loading ----------
async function applyEquipment(res) {
  state.eq = res.equipment;
  state.queue = res.queue;
  state.decisions = res.decisions ?? {};
  state.signed = res.signed ?? null;
  state.reopened = res.reopened ?? null; // the sign-off this revision had before it was changed
  state.record = res.record ?? [];
  $("status").textContent = state.eq.status === "APPROVED" && state.signed?.by ? `APPROVED · ${state.signed.by}` : state.eq.status;
  $("status").className = `badge ${state.eq.status}`;
  $("status").title = state.eq.status === "APPROVED" ? "Every value was approved or corrected by the engineer" : "Draft made by the program: an engineer still has to check it in Review";
  renderProgress();
  $("queueCount").textContent = state.queue.length;
  $("counts").textContent = `${state.eq.nozzles.length} nozzles`; // the kind of equipment is in the picker
  $("download").href = `/api/${state.tag}/${state.rev}/model.ifc`;
  $("download").setAttribute("download", `${state.tag}_${state.rev}.ifc`);
  $("downloadJson").href = `/api/${state.tag}/${state.rev}/equipment`;
  $("downloadJson").setAttribute("download", `${state.tag}_${state.rev}.json`);
  renderData();
  renderReview();
  renderFindings();
  renderSteps();
  const option = $("tag").selectedOptions[0];
  const mine = state.tags.find((t) => t.tag === state.tag);
  if (option && mine && state.rev === mine.revisions.at(-1)) {
    Object.assign(mine, { status: state.eq.status, pending: state.queue.length });
    option.textContent = tagLabel(mine);
  }
  window.dispatchEvent(new CustomEvent("ga2model:changed"));
}

// The theme switch repaints the page, but the 3D reads its colours from the tokens once: follow it.
window.addEventListener("ga2model:theme", () => {
  scene.background = new THREE.Color(css("--scene-bg"));
  recolour();
  renderLegend();
});

// ---------- export menu ----------
// One control in the header for the three things an engineer takes away from a revision.
const exportMenu = () => $("exportMenu");
function showExportMenu(open) {
  exportMenu().classList.toggle("hidden", !open);
  $("exportBtn").setAttribute("aria-expanded", String(open));
  if (open) exportMenu().querySelector('[role="menuitem"]')?.focus();
}
function wireExportMenu() {
  $("exportBtn").addEventListener("click", () => showExportMenu(exportMenu().classList.contains("hidden")));
  // versioning.js owns the record and its CSV: it listens for this and answers.
  $("downloadCsv").addEventListener("click", () => {
    showExportMenu(false);
    window.dispatchEvent(new CustomEvent("ga2model:exportRecord"));
  });
  // A click on a link leaves the page (a download): close the menu behind it.
  exportMenu().querySelectorAll("a").forEach((a) => a.addEventListener("click", () => showExportMenu(false)));
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".export")) showExportMenu(false);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !exportMenu().classList.contains("hidden")) showExportMenu(false);
  });
}

// Delta and Record say how much there is behind them, so they are worth a click.
function renderTabCounts() {
  const changes = activeDelta()?.changes.length ?? 0;
  const decisions = Object.keys(state.decisions).length;
  $("deltaCount").textContent = changes ? String(changes) : "";
  $("recordCount").textContent = decisions ? String(decisions) : "";
}

// How far the review is, always in sight: values the engineer has decided against values left in the queue.
function renderProgress() {
  const known = valuesOf(state.eq).filter(({ v }) => v && v.value !== null && v.value !== undefined);
  const checked = known.filter(({ v }) => v.review !== "draft").length;
  const left = state.queue.length;
  const approved = state.eq.status === "APPROVED";
  renderTabCounts();
  $("introText").innerHTML = approved
    ? `Checked and signed off${state.signed?.by ? ` by <b>${escapeHtml(state.signed.by)}</b> · ${escapeHtml(dateTime(state.signed.at))}` : ""} · ${escapeHtml(state.rev)}: every value is approved or corrected by the engineer.`
    : state.reopened
      ? `<b>Changed after the sign-off</b> of ${escapeHtml(state.reopened.by)} (${escapeHtml(dateTime(state.reopened.at))}): it is a draft again until it is signed.`
      : "";
  $("saveProgress").classList.toggle("hidden", approved);
  $("progressBar").style.width = `${approved ? 100 : Math.round((checked / Math.max(checked + left, 1)) * 100)}%`;
  $("progressText").textContent = approved
    ? `Signed: all ${known.length} values approved`
    : left
      ? `${checked} of ${checked + left} checked (${Math.round((checked / Math.max(checked + left, 1)) * 100)}%) · ${left} left`
      : "Nothing left to check: ready to sign in Review";
}
async function loadRevision() {
  $("loading").textContent = `Loading ${state.tag} ${state.rev}…`;
  $("loading").classList.remove("hidden");
  try {
    await loadRevisionData();
  } finally {
    $("loading").classList.add("hidden");
  }
}

async function loadRevisionData() {
  state.selected = null;
  state.openGroups.clear();
  state.saving.clear();
  state.reviewErrors.clear();
  state.meshKeys = null;
  $("selection").classList.add("hidden");
  $("evidence").classList.add("hidden");
  state.evidencePath = null;
  state.picked = null;
  viewBefore = null; // the camera of the previous model is not a place in this one
  closeDrawing(); // its page belongs to the previous drawing
  await applyEquipment(await api(`/api/${state.tag}/${state.rev}/equipment`));
  state.deltas = await api(`/api/${state.tag}/deltas`);
  renderTabCounts();
  renderDelta();
  await loadMeshes();
}

// Engineer chat (chat.js): show or leave a preview, reload after a confirmed change.
window.addEventListener("ga2model:preview", async (e) => {
  state.preview = e.detail.session;
  await loadMeshes();
});
window.addEventListener("ga2model:reload", async () => {
  state.preview = null;
  await loadRevision();
});

// What the picker says of an equipment: "BF-C-0003 · Column · 56 to check".
const tagLabel = (t) =>
  `${t.tag}${t.type ? ` · ${cap(String(t.type).replaceAll("_", " "))}` : ""} · ${t.status === "APPROVED" ? "approved" : `${t.pending} to check`}`;
// The four steps of a review and where each stands: a tick when nothing is left in it.
function renderSteps() {
  const approved = state.eq.status === "APPROVED";
  const done = { review: state.queue.length === 0, findings: Number($("findingCount").textContent) === 0 };
  for (const [tab, isDone] of Object.entries(done)) document.querySelector(`nav button[data-tab="${tab}"]`).classList.toggle("done", isDone);
}
// The address always says what is on screen (equipment, revision, tab and selected part), so a
// copied link opens the same view: #tag=BF-C-0003&rev=rev2&tab=review&path=nozzles.B1
function syncUrl() {
  if (!state.tag || !state.eq) return;
  const tab = document.querySelector("nav button.active")?.dataset.tab ?? "data";
  const path = state.selected ? `&path=${encodeURIComponent(partKey(state.selected))}` : "";
  const hash = `#tag=${encodeURIComponent(state.tag)}&rev=${encodeURIComponent(state.rev)}&tab=${tab}${path}`;
  if (location.hash !== hash) window.history.replaceState(null, "", hash);
}
// Review by keyboard: ← → move between the objects with something to check, A confirms the first
// value of the open one, C puts the cursor in its box to correct it.
document.addEventListener("keydown", (e) => {
  if (!reviewTabOpen() || e.ctrlKey || e.metaKey || e.altKey || e.target.closest?.("input, textarea, select, dialog")) return;
  const groups = [...$("tab-review").querySelectorAll("details.obj")].filter((g) => g.querySelector(".card[data-path]"));
  const at = groups.findIndex((g) => g.open);
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    const next = groups[at < 0 ? 0 : Math.min(Math.max(at + (e.key === "ArrowRight" ? 1 : -1), 0), groups.length - 1)];
    if (next && !next.open) next.querySelector("summary").click();
    next?.scrollIntoView({ block: "nearest" });
    return e.preventDefault();
  }
  // The first card in sight: one inside a closed block is not what the engineer is looking at.
  const card = [...(groups[at]?.querySelectorAll(".card[data-path]") ?? [])].find((c) => !c.closest("details:not([open])"));
  const key = e.key.toLowerCase();
  if (!card || (key !== "a" && key !== "c")) return;
  e.preventDefault();
  if (key === "a") card.querySelector('button[data-act="confirm"]')?.click();
  else {
    card.querySelector(".actions input")?.focus();
    card.querySelector(".actions input")?.select();
  }
});

async function init() {
  wireExportMenu();
  const tags = await api("/api/tags");
  if (!tags.length) {
    $("tab-data").innerHTML = `<p class="muted">There is nothing to show yet. Read the documents first, then reload this page:</p>
      <pre class="command">uv run python -m ga2model.pipeline --all --data data/tr --out outputs/tr</pre>`;
    return;
  }
  state.tags = tags;
  $("tag").innerHTML = tags.map((t) => `<option value="${escapeHtml(t.tag)}">${escapeHtml(tagLabel(t))}</option>`).join("");
  const fillRevs = () => {
    const t = tags.find((x) => x.tag === $("tag").value);
    $("rev").innerHTML = t.revisions.map((r) => `<option>${r}</option>`).join("");
    state.tag = t.tag;
    state.rev = $("rev").value;
  };
  $("tag").addEventListener("change", async () => {
    fillRevs();
    model.clear();
    await loadRevision();
  });
  $("rev").addEventListener("change", async () => {
    state.rev = $("rev").value;
    await loadRevision();
  });
  $("colorConf").addEventListener("change", recolour);
  $("reviewer").value = localStorage.getItem("ga2model.reviewer") ?? "";
  $("saveProgress").addEventListener("click", saveProgress);
  $("reviewer").addEventListener("input", () => {
    localStorage.setItem("ga2model.reviewer", reviewer());
    if (state.eq) renderReview();
  });
  const showTab = (name) => {
    document.querySelectorAll("nav button, .tab").forEach((el) => el.classList.remove("active"));
    $("filterCount").textContent = "";
    document.querySelector(`nav button[data-tab="${name}"]`).classList.add("active");
    $(`tab-${name}`).classList.add("active");
    renderFilterBar();
    if (state.eq && FILTER_KINDS[name]) (name === "data" ? renderData : renderReview)();
    closeEvidence();
    state.evidencePath = null;
    state.picked = null;
    closeDrawing();
    recolour();
  };
  renderFilterBar();
  $("filterText").addEventListener("input", () => {
    state.filter.text = $("filterText").value;
    renderData();
    renderReview();
  });
  // Step 4: with nothing left to check it opens the sign-off; before that, it shows what is left.
  document.querySelectorAll("nav button[data-tab]").forEach((btn) => btn.addEventListener("click", () => showTab(btn.dataset.tab)));
  // Deep links for the demo: #tag=<TAG>&rev=<rev>&tab=<data|review|findings|delta>
  // A link to an equipment or revision that is not here opens the nearest thing and says so.
  const link = new URLSearchParams(location.hash.slice(1));
  const wrong = [];
  if (link.get("tag")) {
    if (tags.some((t) => t.tag === link.get("tag"))) $("tag").value = link.get("tag");
    else wrong.push(`Equipment “${link.get("tag")}” was not found: showing ${$("tag").value}.`);
  }
  fillRevs();
  if (link.get("rev") && !wrong.length) {
    if ([...$("rev").options].some((o) => o.value === link.get("rev"))) $("rev").value = state.rev = link.get("rev");
    else wrong.push(`${state.tag} has no ${link.get("rev")}: showing ${state.rev}.`);
  }
  $("linkNote").textContent = wrong.join(" ");
  $("linkNote").classList.toggle("hidden", !wrong.length);
  await loadRevision();
  if (document.querySelector(`nav button[data-tab="${CSS.escape(link.get("tab") ?? "")}"]`)) showTab(link.get("tab"));
  // A link to a part opens on it: in front of the camera, and unfolded when the tab is Review.
  if (link.get("path") && !wrong.length) {
    showObject(link.get("path"));
    renderSelection();
    if (reviewTabOpen()) revealGroup(objectKey(link.get("path")));
  }
}

init().catch((err) => {
  $("tab-data").innerHTML = `<p class="muted">Error: ${escapeHtml(err.message)}</p>`;
});
