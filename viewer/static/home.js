// Start screen: one tile per equipment already read, a tile to load a new one, and the sheet where
// the documents are dropped. Opening a tile goes to the viewer as it is (/#tag=<TAG>&rev=<latest>).
import { keptPicture, picture } from "/static/home-thumbs.js";

const LANG_KEY = "ga2model.lang"; // the same switch as the viewer (i18n.js)
let lang = localStorage.getItem(LANG_KEY) === "es" ? "es" : "en";
const ES = {
  "Switch to light": "Cambiar a claro",
  "Switch to dark": "Cambiar a oscuro",
  Equipment: "Equipos",
  "Search by TAG": "Buscar por TAG",
  All: "Todos",
  equipment: "equipos",
  signed: "firmados",
  "values to check": "valores por revisar",
  "New equipment": "Nuevo equipo",
  "Drop a folder, a zip or its documents": "Suelta una carpeta, un zip o sus documentos",
  "to check": "por revisar",
  Signed: "Firmado",
  "Reading the documents…": "Leyendo los documentos…",
  "Waiting for its turn…": "Esperando su turno…",
  "The documents could not be read": "No se han podido leer los documentos",
  "The equipment could not be shown. Reload the page to try again.": "No se han podido mostrar los equipos. Recarga la página para volver a intentarlo.",
  "The documents could not be sent. Check them and try again.": "No se han podido enviar los documentos. Revísalos y vuelve a intentarlo.",
  "Add revision": "Añadir revisión",
  "Drop the next revision of the drawing": "Suelta la siguiente revisión del plano",
  "No equipment matches": "Ningún equipo coincide con",
  "Add a revision to": "Añadir una revisión a",
  "Drop a folder, a zip or the documents here": "Suelta aquí una carpeta, un zip o los documentos",
  "Just as you received them: we look inside for the drawings (GA), the data sheets (HDM) and their revisions.":
    "Tal como te llegaron: buscamos dentro los planos (GA), las hojas de datos (HDM) y sus revisiones.",
  "Choose files or a zip": "Elegir archivos o un zip",
  "Choose a folder": "Elegir una carpeta",
  "Looking inside…": "Mirando dentro…",
  Cancel: "Cancelar",
  "Read the documents": "Leer los documentos",
  Sending: "Enviando",
  Drawing: "Plano",
  "Data sheet": "Hoja de datos",
  "Vendor drawing": "Plano del fabricante",
  Structure: "Estructura",
  "To identify": "Por identificar",
  "We could not tell what these are from their names. Check our guess:": "No sabemos qué son por su nombre. Comprueba lo que suponemos:",
  "Drawing (GA)": "Plano (GA)",
  "Data sheet (HDM)": "Hoja de datos (HDM)",
  "Vendor drawing (VESOR)": "Plano del fabricante (VESOR)",
  new: "nuevo",
  "already here": "ya está aquí",
  "is for another equipment": "es de otro equipo",
  "other files left out (not drawings or data sheets)": "archivo(s) más que no se usan (no son planos ni hojas de datos)",
  "could not be opened": "no se pudo abrir",
  "Write the TAG of every file (letters, digits, dots and dashes).": "Escribe el TAG de cada archivo (letras, números, puntos y guiones).",
  "has no drawing (GA): the data sheet alone is not enough.": "no tiene plano (GA): la hoja de datos sola no basta.",
  "Reading takes from a few seconds to a few minutes.": "La lectura tarda de unos segundos a unos minutos.",
  "equipment found. They are read one after the other.": "equipos encontrados. Se leen uno detrás de otro.",
  Column: "Columna",
  "Vertical vessel": "Recipiente vertical",
  "Horizontal vessel": "Recipiente horizontal",
  Tank: "Tanque",
  Pump: "Bomba",
  Compressor: "Compresor",
};
const t = (text) => (lang === "es" && ES[text]) || text;

const ICONS = {
  column: '<path d="M26 12a6 4 0 0 1 12 0v34a6 4 0 0 1-12 0z"/><path d="M27 50l-2 9h14l-2-9M22 59h20M26 24h12M26 36h12M38 18h6M20 42h6"/>',
  vertical_vessel: '<path d="M22 18a10 7 0 0 1 20 0v24a10 7 0 0 1-20 0z"/><path d="M25 48v11M39 48v11M20 59h24M32 11V5M42 28h6"/>',
  horizontal_vessel: '<path d="M14 22h36a7 10 0 0 1 0 20H14a7 10 0 0 1 0-20z"/><path d="M20 42l-2 12h8l-2-12M42 42l-2 12h8l-2-12M12 54h40M26 22v-6M40 22v-6"/>',
  tank: '<path d="M12 24l20-8 20 8v30H12z"/><path d="M12 24h40M8 54h48M52 42h6"/>',
  pump: '<circle cx="22" cy="34" r="11"/><path d="M22 23V12h8M33 34h6M39 26h18v16H39zM8 54h50M16 44v10M50 42v12"/>',
  compressor: '<path d="M8 24h22v20H8zM36 27h20v14H36zM30 34h6"/><path d="M14 24v-8M24 24v-8M6 54h52M12 44v10M50 41v13"/>',
  unknown: '<path d="M18 8h20l10 10v38H18z"/><path d="M38 8v10h10M25 30h14M25 38h14M25 46h8"/>',
};
const icon = (type) => `<svg viewBox="0 0 64 64" aria-hidden="true">${ICONS[type] ?? ICONS.unknown}</svg>`;
const typeName = (type) => (type ? t(type.charAt(0).toUpperCase() + type.slice(1).replaceAll("_", " ")) : "");

// The naming convention of the dataset, as in ga2model/ingest/documents.py
const DOC_NAME = /^(GAD|HDM|VESOR|ESTRUCTURA)_(.+?)(?:_(rev\s*\d+))?$/i;
const MECHANICAL_GA_NAME = /^(.+?-GA\d+)-(rev\s*\d+)$/i;
const TAG_NAME = /^[A-Za-z0-9][A-Za-z0-9.\-]{0,63}$/;
const DOC_SUFFIXES = [".pdf", ".xlsx", ".xlsm", ".png", ".jpg", ".jpeg", ".tif", ".tiff"];
const KIND_NAMES = { GAD: "Drawing", HDM: "Data sheet", VESOR: "Vendor drawing", ESTRUCTURA: "Structure" };
const REVISIONS = ["rev0", "rev1", "rev2", "rev3", "rev4", "rev5"];
const REFRESH_MS = 2000;

const $ = (id) => document.getElementById(id);
const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const state = {
  cards: [],
  search: "",
  type: "",
  sheetTag: null, // the equipment a revision is being added to; null for a new equipment
  files: [], // dropped files: { file, path, kind, tag, rev, named }
  unopened: [], // zips that could not be read
  watching: new Map(), // TAG of a run we started -> when to open it: "first" revision ready, run "end", or its "delta"
  drawn: "", // the cards as last drawn: the grid is only redrawn when they change
  timer: null,
};
const active = (card) => card?.run?.state === "queued" || card?.run?.state === "running";

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const detail = await response.json().then((body) => body.detail, () => null);
    throw Object.assign(new Error(detail || `${response.status} ${response.statusText}`), { status: response.status });
  }
  return response.json();
}

// ---------- Grid ----------
// When each equipment was last opened from this browser, to list the latest first.
const OPENED_KEY = "ga2model.opened";
function lastOpened() {
  try {
    return JSON.parse(localStorage.getItem(OPENED_KEY)) ?? {};
  } catch {
    return {};
  }
}
function markOpened(tag) {
  localStorage.setItem(OPENED_KEY, JSON.stringify({ ...lastOpened(), [tag]: Date.now() }));
}

async function refresh() {
  // One failed answer must not stop the grid: while something is being read, it asks again.
  const [tags, status] = await Promise.all([api("/api/tags"), api("/api/home/status")]).catch((error) => {
    clearTimeout(state.timer);
    if (state.cards.some(active)) state.timer = setTimeout(() => refresh().catch(console.error), REFRESH_MS);
    throw error;
  });
  const known = new Set(tags.map((x) => x.tag));
  const reading = Object.keys(status).filter((tag) => !known.has(tag) && status[tag].run && status[tag].run.state !== "done");
  state.cards = [...reading.map((tag) => ({ tag, revisions: [] })), ...tags].map((card) => ({ ...card, ...status[card.tag] }));
  // The equipment last worked on comes first: opened here, or read again, whichever is later.
  const opened = lastOpened();
  const recency = (card) => Math.max(opened[card.tag] ?? 0, card.updated ? Date.parse(card.updated) : Date.now());
  state.cards.sort((a, b) => recency(b) - recency(a) || a.tag.localeCompare(b.tag));
  // Redrawing an unchanged grid every few seconds makes the pictures blink.
  const cards = JSON.stringify(state.cards);
  if (cards !== state.drawn) render();
  state.drawn = cards;
  // A single run we started: open its model as soon as there is one to see. A new equipment opens
  // on its first revision while the next ones are still being read; a new revision of a known one
  // waits for the end, when its changes are ready. With several runs, the grid shows them all.
  const alone = state.watching.size === 1;
  for (const [tag, when] of state.watching) {
    const card = state.cards.find((c) => c.tag === tag);
    const ready = when === "first" ? card?.revisions.length > 0 : card?.run?.state === "done";
    if (active(card) && !ready) continue;
    state.watching.delete(tag);
    if (alone && ready && !$("sheet").open) {
      markOpened(tag);
      location.href = viewerLink(card, when === "delta" ? "delta" : "");
    }
  }
  clearTimeout(state.timer);
  if (state.cards.some(active)) state.timer = setTimeout(() => refresh().catch(console.error), REFRESH_MS);
}

function viewerLink(card, tab) {
  const rev = card.revisions.at(-1);
  return `/#tag=${encodeURIComponent(card.tag)}${rev ? `&rev=${encodeURIComponent(rev)}` : ""}${tab ? `&tab=${tab}` : ""}`;
}

function stateLine(card) {
  if (card.run?.state === "queued") return `<span class="tile-state queued">${t("Waiting for its turn…")}</span>`;
  if (card.run?.state === "running") return `<span class="tile-state running">${t("Reading the documents…")}</span>`;
  if (card.run?.state === "failed") return `<span class="tile-state failed">${t("The documents could not be read")}</span>`;
  if (card.status === "APPROVED") return `<span class="tile-state signed">${t("Signed")}</span>`;
  return `<span class="tile-state pending">${card.pending} ${t("to check")}</span>`;
}

function tile(card) {
  const tag = escapeHtml(card.tag);
  const busy = active(card);
  const shot = card.revisions.length ? keptPicture(card) : null;
  const updated = card.updated
    ? new Date(card.updated).toLocaleString(lang, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
    : "";
  // Open as soon as one revision is read, even while the next ones are still on their way.
  const name = card.revisions.length ? `<a class="open" href="${viewerLink(card)}">${tag}</a>` : tag;
  const add = busy ? "" : `<button class="tile-add" data-add="${tag}" title="${t("Drop the next revision of the drawing")}">+ ${t("Add revision")}</button>`;
  const revs = card.revisions.map((r) => `<span class="tile-rev">${escapeHtml(r)}</span>`).join("");
  const progress =
    card.run?.state === "running"
      ? `<div class="tile-progress"><i></i></div><div class="tile-last">${escapeHtml(card.run.last)}</div>`
      : // A failed read says the last thing the program wrote about it: the whole line on hover.
        card.run?.state === "failed" && card.run.last
        ? `<div class="tile-last" title="${escapeHtml(card.run.last)}">${escapeHtml(card.run.last)}</div>`
        : "";
  return `<div class="tile">
    <div class="tile-shot" data-shot="${tag}">${shot ? `<img src="${shot}" alt="">` : icon(card.type)}</div>${add}
    <div class="tile-kind">${escapeHtml(typeName(card.type))}</div>
    <div class="tile-tag">${name}</div>
    <div class="tile-meta">${revs}${stateLine(card)}</div>
    ${progress}
    ${busy ? "" : `<div class="tile-meta">${updated}</div>`}
  </div>`;
}

function render() {
  const cards = state.cards;
  const signed = cards.filter((c) => c.status === "APPROVED").length;
  const pending = cards.reduce((sum, c) => sum + (c.status === "APPROVED" ? 0 : (c.pending ?? 0)), 0);
  $("summary").textContent = `${cards.length} ${t("equipment")} · ${signed} ${t("signed")} · ${pending} ${t("values to check")}`;
  const types = [...new Set(cards.map((c) => c.type).filter(Boolean))];
  if (!types.includes(state.type)) state.type = "";
  $("types").innerHTML = [["", t("All")], ...types.map((type) => [type, typeName(type)])]
    .map(([type, label]) => `<button data-type="${type}" class="${type === state.type ? "on" : ""}">${escapeHtml(label)}</button>`)
    .join("");
  const query = state.search.trim().toLowerCase();
  const shown = cards.filter((c) => c.tag.toLowerCase().includes(query) && (!state.type || c.type === state.type));
  const newTile = `<button class="tile new" data-new><span class="plus">+</span><b>${t("New equipment")}</b><span>${t("Drop a folder, a zip or its documents")}</span></button>`;
  const empty = query && !shown.length ? `<p class="empty">${t("No equipment matches")} “${escapeHtml(state.search)}”.</p>` : "";
  $("grid").innerHTML = newTile + shown.map(tile).join("") + empty;
  // The 3D pictures not drawn yet arrive one by one and take the place of the sketch.
  for (const card of shown.filter((c) => c.revisions.length && !keptPicture(c))) {
    picture(card).then((url) => {
      const frame = url && $("grid").querySelector(`[data-shot="${CSS.escape(card.tag)}"]`);
      if (frame) frame.innerHTML = `<img class="fresh" src="${url}" alt="">`;
    });
  }
}

// ---------- What was dropped: files, folders and zips ----------
const suffix = (fileName) => (fileName.lastIndexOf(".") > 0 ? fileName.slice(fileName.lastIndexOf(".")).toLowerCase() : "");
const readable = (entry) => DOC_SUFFIXES.includes(suffix(entry.file.name));

// Every file under a dropped folder, with its path inside it.
async function filesUnder(entry, prefix = "") {
  if (entry.isFile) {
    const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
    return [{ file, path: prefix + file.name }];
  }
  const reader = entry.createReader();
  const found = [];
  for (;;) {
    // A folder is listed in batches: an empty one means the end.
    const batch = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
    if (!batch.length) return found;
    for (const child of batch) found.push(...(await filesUnder(child, `${prefix}${entry.name}/`)));
  }
}

// The documents inside a zip, read in the browser: the list at its end says where each file starts.
// Only the files the program reads are unpacked (a reference IFC of 50 MB is left alone).
async function filesInZip(zip) {
  const view = new DataView(await zip.arrayBuffer());
  const END_OF_LIST = 0x06054b50, STORED = 0, DEFLATED = 8;
  let end = view.byteLength - 22;
  while (end >= 0 && view.getUint32(end, true) !== END_OF_LIST) end--;
  if (end < 0 || view.getUint16(end + 10, true) === 0xffff) throw new Error(zip.name);
  const found = [];
  let at = view.getUint32(end + 16, true);
  for (let n = view.getUint16(end + 10, true); n > 0; n--) {
    const method = view.getUint16(at + 10, true);
    const packedSize = view.getUint32(at + 20, true);
    const [nameSize, extraSize, commentSize] = [28, 30, 32].map((offset) => view.getUint16(at + offset, true));
    const header = view.getUint32(at + 42, true);
    const name = new TextDecoder().decode(new Uint8Array(view.buffer, at + 46, nameSize));
    at += 46 + nameSize + extraSize + commentSize;
    if (name.endsWith("/") || !DOC_SUFFIXES.includes(suffix(name)) || (method !== STORED && method !== DEFLATED)) continue;
    const start = header + 30 + view.getUint16(header + 26, true) + view.getUint16(header + 28, true);
    const packed = new Blob([new Uint8Array(view.buffer, start, packedSize)]);
    const content = method === STORED ? packed : await new Response(packed.stream().pipeThrough(new DecompressionStream("deflate-raw"))).blob();
    found.push({ file: new File([content], name.split("/").pop()), path: `${zip.name}/${name}` });
  }
  return found;
}

function readName(fileName) {
  const dot = fileName.lastIndexOf(".");
  const stem = dot > 0 ? fileName.slice(0, dot) : fileName;
  const doc = DOC_NAME.exec(stem);
  if (doc) return { kind: doc[1].toUpperCase(), tag: doc[2], rev: (doc[3] ?? "").replace(/\s+/g, "").toLowerCase() };
  const mechanical = MECHANICAL_GA_NAME.exec(stem);
  if (mechanical) return { kind: "GAD", tag: mechanical[1], rev: mechanical[2].replace(/\s+/g, "").toLowerCase() };
  return null;
}

// A file with a name of its own: our best guess from its folder and its words, for the user to check.
function guess(path) {
  const parts = path.split("/");
  const name = parts.at(-1);
  const folder = (parts.at(-2) ?? "").replace(/\.zip$/i, "");
  const rev = /rev\D{0,2}(\d)/i.exec(name);
  return {
    kind: /hdm|data.?sheet|hoja/i.test(name) ? "HDM" : /vesor|vendor/i.test(name) ? "VESOR" : "GAD",
    tag: state.sheetTag ?? (TAG_NAME.test(folder) ? folder : ""),
    rev: rev && REVISIONS.includes(`rev${rev[1]}`) ? `rev${rev[1]}` : "rev1",
  };
}

async function addFiles(found) {
  $("sheetNote").textContent = t("Looking inside…");
  const files = [];
  for (const item of await found) {
    if (suffix(item.file.name) !== ".zip") files.push(item);
    else files.push(...(await filesInZip(item.file).catch(() => (state.unopened.push(item.file.name), []))));
  }
  for (const { file, path } of files) {
    const read = readName(file.name);
    state.files.push(read ? { file, path, ...read, named: true } : { file, path, ...guess(path), named: false });
  }
  renderSheet();
}

// ---------- Upload sheet ----------
// The name a file is saved under: its own when it follows the convention, else built from the answers.
function savedName(entry) {
  if (entry.named) return entry.file.name;
  const rev = entry.kind === "GAD" ? `_${entry.rev}` : "";
  return `${entry.kind}_${entry.tag}${rev}${suffix(entry.file.name)}`;
}
const misplaced = (entry) => entry.named && state.sheetTag && entry.tag !== state.sheetTag;
const toSend = () => state.files.filter((f) => readable(f) && !misplaced(f));
const hasOutputs = (tag) => state.cards.some((c) => c.tag === tag && c.revisions.length);

function openSheet(tag) {
  state.sheetTag = tag;
  state.files = [];
  state.unopened = [];
  renderSheet();
  $("sheet").showModal();
}

function sheetProblem() {
  const files = toSend();
  if (!files.length) return " ";
  if (files.some((f) => !TAG_NAME.test(f.tag))) return t("Write the TAG of every file (letters, digits, dots and dashes).");
  const withDrawing = new Set(files.filter((f) => f.kind === "GAD").map((f) => f.tag));
  const noDrawing = files.find((f) => !withDrawing.has(f.tag) && !hasOutputs(f.tag));
  return noDrawing ? `${noDrawing.tag} ${t("has no drawing (GA): the data sheet alone is not enough.")}` : "";
}

function fileRow(entry, index) {
  const name = `<span class="file-name" title="${escapeHtml(entry.path)}">${escapeHtml(entry.file.name)}</span>`;
  const remove = `<button class="file-remove" data-remove="${index}" aria-label="remove">×</button>`;
  if (misplaced(entry)) return `<div class="file bad">${name}<span class="file-read">${escapeHtml(entry.tag)}: ${t("is for another equipment")}</span>${remove}</div>`;
  if (entry.named) {
    const what = [t(KIND_NAMES[entry.kind]), entry.rev].filter(Boolean).map(escapeHtml).join(" · ");
    return `<div class="file">${name}<span class="file-read">✓ ${what}</span>${remove}</div>`;
  }
  const option = (value, label, current) => `<option value="${value}"${value === current ? " selected" : ""}>${label}</option>`;
  const kinds = [["GAD", t("Drawing (GA)")], ["HDM", t("Data sheet (HDM)")], ["VESOR", t("Vendor drawing (VESOR)")]];
  return `<div class="file">${name}<span></span>${remove}
    <div class="file-ask">
      <input type="text" placeholder="TAG" value="${escapeHtml(entry.tag)}" data-field="tag" data-index="${index}"${state.sheetTag ? " readonly" : ""}>
      <select data-field="kind" data-index="${index}">${kinds.map(([value, label]) => option(value, label, entry.kind)).join("")}</select>
      ${entry.kind === "GAD" ? `<select data-field="rev" data-index="${index}">${REVISIONS.map((r) => option(r, r, entry.rev)).join("")}</select>` : ""}
    </div></div>`;
}

function renderSheetFoot(error) {
  const problem = sheetProblem();
  const tags = new Set(toSend().map((f) => f.tag));
  $("sheetGo").disabled = Boolean(problem);
  $("sheetNote").classList.toggle("bad", Boolean(error));
  $("sheetNote").textContent = error || problem.trim() || (tags.size > 1 ? `${tags.size} ${t("equipment found. They are read one after the other.")}` : t("Reading takes from a few seconds to a few minutes."));
}

// What was found, as the user thinks of it: one block per equipment with its documents and
// revisions, then the files we could not place, then a line for everything left out.
function renderSheet() {
  $("sheetTitle").textContent = state.sheetTag ? `${t("Add a revision to")} ${state.sheetTag}` : t("New equipment");
  const rows = state.files.map((entry, index) => ({ entry, index })).filter(({ entry }) => readable(entry));
  const named = rows.filter(({ entry }) => entry.named);
  const blocks = [...new Set(named.map(({ entry }) => entry.tag))].sort().map((tag) => {
    const badge = hasOutputs(tag) ? `<span class="found-badge">${t("already here")}</span>` : `<span class="found-badge new">${t("new")}</span>`;
    const mine = named.filter(({ entry }) => entry.tag === tag);
    return `<div class="found"><div class="found-head"><b>${escapeHtml(tag)}</b>${badge}</div>${mine.map(({ entry, index }) => fileRow(entry, index)).join("")}</div>`;
  });
  const unnamed = rows.filter(({ entry }) => !entry.named);
  if (unnamed.length) {
    blocks.push(`<div class="found"><div class="found-head"><b>${t("To identify")}</b></div>
      <p class="found-help">${t("We could not tell what these are from their names. Check our guess:")}</p>
      ${unnamed.map(({ entry, index }) => fileRow(entry, index)).join("")}</div>`);
  }
  const leftOut = state.files.length - rows.length;
  if (leftOut) blocks.push(`<p class="found-help">${leftOut} ${t("other files left out (not drawings or data sheets)")}</p>`);
  for (const zip of state.unopened) blocks.push(`<p class="found-help bad">${escapeHtml(zip)}: ${t("could not be opened")}</p>`);
  $("files").innerHTML = blocks.join("");
  renderSheetFoot();
}

async function send() {
  const files = toSend();
  const tags = [...new Set(files.map((f) => f.tag))];
  const addingRevision = Boolean(state.sheetTag);
  $("sheetGo").disabled = true;
  try {
    for (const [sent, entry] of files.entries()) {
      $("sheetGo").textContent = `${t("Sending")} ${sent + 1}/${files.length}…`;
      await api(`/api/home/upload/${encodeURIComponent(entry.tag)}/${encodeURIComponent(savedName(entry))}`, { method: "PUT", body: entry.file });
    }
    for (const tag of tags) {
      // 409: this equipment is already being read, with the documents just saved in its folder.
      await api(`/api/home/run/${encodeURIComponent(tag)}`, { method: "POST" }).catch((error) => {
        if (error.status !== 409) throw error;
      });
      state.watching.set(tag, addingRevision ? "delta" : hasOutputs(tag) ? "end" : "first");
    }
    $("sheet").close();
    await refresh();
  } catch (error) {
    console.error(error);
    renderSheetFoot(t("The documents could not be sent. Check them and try again."));
  } finally {
    $("sheetGo").textContent = t("Read the documents");
  }
}

// ---------- Wiring ----------
// The fixed words of the page, in the chosen language: said again when the language changes.
function words() {
  document.documentElement.lang = lang;
  $("title").textContent = t("Equipment");
  $("search").placeholder = t("Search by TAG");
  $("dropTitle").textContent = t("Drop a folder, a zip or the documents here");
  $("dropHelp").textContent = t("Just as you received them: we look inside for the drawings (GA), the data sheets (HDM) and their revisions.");
  $("chooseFiles").textContent = t("Choose files or a zip");
  $("chooseFolder").textContent = t("Choose a folder");
  $("sheetCancel").textContent = t("Cancel");
  $("sheetGo").textContent = t("Read the documents");
  document.querySelectorAll("#lang button").forEach((button) => button.classList.toggle("on", button.dataset.lang === lang));
}
words();
$("lang").addEventListener("click", (event) => {
  const choice = event.target.closest("button")?.dataset.lang;
  if (!choice || choice === lang) return;
  localStorage.setItem(LANG_KEY, choice);
  lang = choice;
  words();
  paintTheme();
  render();
  if ($("sheet").open) renderSheet();
});
// Light or dark: the same choice, key and icons as the viewer's switch (i18n.js).
const MOON = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/></svg>`;
const SUN = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4"/></svg>`;
const paintTheme = () => {
  const dark = document.documentElement.dataset.theme === "dark";
  $("theme").innerHTML = dark ? MOON : SUN;
  $("theme").title = t(dark ? "Switch to light" : "Switch to dark");
  $("theme").setAttribute("aria-label", $("theme").title);
};
$("theme").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme === "dark";
  document.documentElement.dataset.theme = dark ? "light" : "dark";
  localStorage.setItem("ga2model.theme", document.documentElement.dataset.theme);
  paintTheme();
});
paintTheme();
$("search").addEventListener("input", () => {
  state.search = $("search").value;
  render();
});
$("types").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  state.type = button.dataset.type;
  render();
});
$("grid").addEventListener("click", (event) => {
  const add = event.target.closest("[data-add]");
  const open = event.target.closest("a.open");
  if (open) markOpened(open.textContent);
  if (add) openSheet(add.dataset.add);
  else if (event.target.closest("[data-new]")) openSheet(null);
});
const drop = $("drop");
$("chooseFiles").addEventListener("click", () => $("pick").click());
$("chooseFolder").addEventListener("click", () => $("pickFolder").click());
for (const input of [$("pick"), $("pickFolder")]) {
  input.addEventListener("change", () => {
    addFiles([...input.files].map((file) => ({ file, path: file.webkitRelativePath || file.name })));
    input.value = "";
  });
}
drop.addEventListener("dragover", (event) => {
  event.preventDefault();
  drop.classList.add("over");
});
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (event) => {
  event.preventDefault();
  drop.classList.remove("over");
  // The dropped items stop being readable once this handler returns: take them all now.
  const entries = [...event.dataTransfer.items].map((item) => item.webkitGetAsEntry()).filter(Boolean);
  addFiles(Promise.all(entries.map((entry) => filesUnder(entry))).then((lists) => lists.flat()));
});
// A file dropped beside the drop zone must not make the browser open it and leave the page.
window.addEventListener("dragover", (event) => event.preventDefault());
window.addEventListener("drop", (event) => event.preventDefault());
$("files").addEventListener("click", (event) => {
  const remove = event.target.closest("[data-remove]");
  if (!remove) return;
  state.files.splice(Number(remove.dataset.remove), 1);
  renderSheet();
});
$("files").addEventListener("input", (event) => {
  const field = event.target.dataset.field;
  if (!field) return;
  state.files[Number(event.target.dataset.index)][field] = event.target.value.trim();
  // Typing the TAG keeps the cursor where it is: only the choice of kind redraws the rows.
  if (field === "kind") renderSheet();
  else renderSheetFoot();
});
$("sheetCancel").addEventListener("click", () => $("sheet").close());
$("sheetGo").addEventListener("click", send);
window.addEventListener("focus", () => refresh().catch(console.error));

refresh().catch((error) => {
  console.error(error);
  $("grid").innerHTML = `<p class="empty">${t("The equipment could not be shown. Reload the page to try again.")}</p>`;
});
