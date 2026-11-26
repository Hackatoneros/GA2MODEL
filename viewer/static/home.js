// Start screen: one tile per equipment already read, a tile to load a new one, and the sheet where
// the documents are dropped. Opening a tile goes to the viewer as it is (/#tag=<TAG>&rev=<latest>).
const LANG_KEY = "ga2model.lang"; // the same switch as the viewer (i18n.js)
const lang = localStorage.getItem(LANG_KEY) === "es" ? "es" : "en";
const ES = {
  Equipment: "Equipos",
  "Search by TAG": "Buscar por TAG",
  All: "Todos",
  equipment: "equipos",
  signed: "firmados",
  "values to check": "valores por revisar",
  "New equipment": "Nuevo equipo",
  "Drop its drawing and data sheet": "Suelta su plano y su hoja de datos",
  "to check": "por revisar",
  Signed: "Firmado",
  "Reading the documents…": "Leyendo los documentos…",
  "Could not read it": "No se pudo leer",
  "Add revision": "Añadir revisión",
  "Drop the next revision of the drawing": "Suelta la siguiente revisión del plano",
  "No equipment matches": "Ningún equipo coincide con",
  "Add a revision to": "Añadir una revisión a",
  "Drop the documents here, or click to choose them": "Suelta aquí los documentos, o haz clic para elegirlos",
  "The drawing (GA) and, if there is one, the data sheet (HDM). Names like GAD_BF-C-0003_rev1.pdf are recognised on their own.":
    "El plano (GA) y, si la hay, la hoja de datos (HDM). Los nombres como GAD_BF-C-0003_rev1.pdf se reconocen solos.",
  Cancel: "Cancelar",
  "Read the documents": "Leer los documentos",
  "Sending…": "Enviando…",
  Drawing: "Plano",
  "Data sheet": "Hoja de datos",
  "Vendor drawing": "Plano del fabricante",
  Structure: "Estructura",
  "Tell us what this file is:": "Dinos qué es este archivo:",
  "Drawing (GA)": "Plano (GA)",
  "Data sheet (HDM)": "Hoja de datos (HDM)",
  "Vendor drawing (VESOR)": "Plano del fabricante (VESOR)",
  "is for another equipment": "es de otro equipo",
  "not a document the program reads": "no es un documento que el programa lea",
  "Write the TAG of every file (letters, digits, dots and dashes).": "Escribe el TAG de cada archivo (letras, números, puntos y guiones).",
  "A drawing (GA) is needed: the data sheet alone is not enough.": "Hace falta un plano (GA): la hoja de datos sola no basta.",
  "Reading takes from a few seconds to a few minutes.": "La lectura tarda de unos segundos a unos minutos.",
  "equipment found: each one gets its own tile.": "equipos encontrados: cada uno tendrá su ficha.",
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
const REFRESH_MS = 2000;

const $ = (id) => document.getElementById(id);
const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const state = {
  cards: [],
  search: "",
  type: "",
  sheetTag: null, // the equipment a revision is being added to; null for a new equipment
  files: [], // dropped files: { file, kind, tag, rev, named }
  watching: new Map(), // TAG -> true when a revision was added: opened when its run ends
  timer: null,
};

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const detail = await response.json().then((body) => body.detail, () => null);
    throw new Error(detail || `${response.status} ${response.statusText}`);
  }
  return response.json();
}

// ---------- Grid ----------
async function refresh() {
  const [tags, status] = await Promise.all([api("/api/tags"), api("/api/home/status")]);
  const known = new Set(tags.map((x) => x.tag));
  const reading = Object.keys(status).filter((tag) => !known.has(tag) && status[tag].run && status[tag].run.state !== "done");
  state.cards = [...reading.map((tag) => ({ tag, revisions: [] })), ...tags].map((card) => ({ ...card, ...status[card.tag] }));
  render();
  for (const [tag, addedRevision] of state.watching) {
    const card = state.cards.find((c) => c.tag === tag);
    if (card?.run?.state === "running") continue;
    state.watching.delete(tag);
    // The run we started is over: with nothing else pending, open the model it made.
    if (card?.run?.state === "done" && !state.watching.size && !$("sheet").open) location.href = viewerLink(card, addedRevision ? "delta" : "");
  }
  clearTimeout(state.timer);
  if (state.cards.some((c) => c.run?.state === "running")) state.timer = setTimeout(() => refresh().catch(console.error), REFRESH_MS);
}

function viewerLink(card, tab) {
  const rev = card.revisions.at(-1);
  return `/#tag=${encodeURIComponent(card.tag)}${rev ? `&rev=${encodeURIComponent(rev)}` : ""}${tab ? `&tab=${tab}` : ""}`;
}

function stateLine(card) {
  if (card.run?.state === "running") return `<span class="tile-state running">${t("Reading the documents…")}</span>`;
  if (card.run?.state === "failed") return `<span class="tile-state failed">${t("Could not read it")}</span>`;
  if (card.status === "APPROVED") return `<span class="tile-state signed">${t("Signed")}</span>`;
  return `<span class="tile-state pending">${card.pending} ${t("to check")}</span>`;
}

function tile(card) {
  const tag = escapeHtml(card.tag);
  const running = card.run?.state === "running";
  const updated = card.updated
    ? new Date(card.updated).toLocaleString(lang, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
    : "";
  const name = card.revisions.length && !running ? `<a class="open" href="${viewerLink(card)}">${tag}</a>` : tag;
  const add = running ? "" : `<button class="tile-add" data-add="${tag}" title="${t("Drop the next revision of the drawing")}">+ ${t("Add revision")}</button>`;
  const revs = card.revisions.map((r) => `<span class="tile-rev">${escapeHtml(r)}</span>`).join("");
  const progress = running ? `<div class="tile-progress"><i></i></div><div class="tile-last">${escapeHtml(card.run.last)}</div>` : "";
  const log = card.run?.state === "failed" ? `<pre class="tile-log">${escapeHtml(card.run.log.join("\n"))}</pre>` : "";
  return `<div class="tile">
    <div class="tile-top"><span class="tile-icon">${icon(card.type)}</span>${add}</div>
    <div class="tile-kind">${escapeHtml(typeName(card.type))}</div>
    <div class="tile-tag">${name}</div>
    <div class="tile-meta">${revs}${stateLine(card)}</div>
    ${progress}${log}
    ${running || log ? "" : `<div class="tile-meta">${updated}</div>`}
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
  const newTile = `<button class="tile new" data-new><span class="plus">+</span><b>${t("New equipment")}</b><span>${t("Drop its drawing and data sheet")}</span></button>`;
  const empty = query && !shown.length ? `<p class="empty">${t("No equipment matches")} “${escapeHtml(state.search)}”.</p>` : "";
  $("grid").innerHTML = newTile + shown.map(tile).join("") + empty;
}

// ---------- Upload sheet ----------
function readName(fileName) {
  const dot = fileName.lastIndexOf(".");
  const stem = dot > 0 ? fileName.slice(0, dot) : fileName;
  const doc = DOC_NAME.exec(stem);
  if (doc) return { kind: doc[1].toUpperCase(), tag: doc[2], rev: (doc[3] ?? "").replace(/\s+/g, "").toLowerCase() };
  const mechanical = MECHANICAL_GA_NAME.exec(stem);
  if (mechanical) return { kind: "GAD", tag: mechanical[1], rev: mechanical[2].replace(/\s+/g, "").toLowerCase() };
  return null;
}
const suffix = (fileName) => (fileName.lastIndexOf(".") > 0 ? fileName.slice(fileName.lastIndexOf(".")).toLowerCase() : "");
// The name a file is saved under: its own when it follows the convention, else built from the answers.
function savedName(entry) {
  if (entry.named) return entry.file.name;
  const rev = entry.kind === "GAD" ? `_${entry.rev}` : "";
  return `${entry.kind}_${entry.tag}${rev}${suffix(entry.file.name)}`;
}
const readable = (entry) => DOC_SUFFIXES.includes(suffix(entry.file.name));
const misplaced = (entry) => entry.named && state.sheetTag && entry.tag !== state.sheetTag;

function openSheet(tag) {
  state.sheetTag = tag;
  state.files = [];
  $("sheetTitle").textContent = tag ? `${t("Add a revision to")} ${tag}` : t("New equipment");
  renderSheet();
  $("sheet").showModal();
}

function addFiles(fileList) {
  for (const file of fileList) {
    const read = readName(file.name);
    state.files.push(read ? { file, ...read, named: true } : { file, kind: "GAD", tag: state.sheetTag ?? "", rev: "rev1", named: false });
  }
  renderSheet();
}

function sheetProblem() {
  const files = state.files.filter((f) => readable(f) && !misplaced(f));
  if (!files.length) return " ";
  if (files.some((f) => !TAG_NAME.test(f.tag))) return t("Write the TAG of every file (letters, digits, dots and dashes).");
  const existing = new Set(state.cards.filter((c) => c.revisions.length).map((c) => c.tag));
  const withDrawing = new Set(files.filter((f) => f.kind === "GAD").map((f) => f.tag));
  if (files.some((f) => !withDrawing.has(f.tag) && !existing.has(f.tag))) return t("A drawing (GA) is needed: the data sheet alone is not enough.");
  return "";
}

function fileRow(entry, index) {
  const name = `<span class="file-name">${escapeHtml(entry.file.name)}</span>`;
  const remove = `<button class="file-remove" data-remove="${index}" aria-label="remove">×</button>`;
  if (!readable(entry)) return `<div class="file bad">${name}<span class="file-read">${t("not a document the program reads")}</span>${remove}</div>`;
  if (misplaced(entry)) return `<div class="file bad">${name}<span class="file-read">${escapeHtml(entry.tag)}: ${t("is for another equipment")}</span>${remove}</div>`;
  if (entry.named) {
    const what = [t(KIND_NAMES[entry.kind]), entry.tag, entry.rev].filter(Boolean).map(escapeHtml).join(" · ");
    return `<div class="file">${name}<span class="file-read">✓ ${what}</span>${remove}</div>`;
  }
  const option = (value, label, current) => `<option value="${value}"${value === current ? " selected" : ""}>${label}</option>`;
  const kinds = [["GAD", t("Drawing (GA)")], ["HDM", t("Data sheet (HDM)")], ["VESOR", t("Vendor drawing (VESOR)")]];
  return `<div class="file">${name}<span></span>${remove}
    <div class="file-ask">${t("Tell us what this file is:")}
      <input type="text" placeholder="TAG" value="${escapeHtml(entry.tag)}" data-field="tag" data-index="${index}"${state.sheetTag ? " readonly" : ""}>
      <select data-field="kind" data-index="${index}">${kinds.map(([value, label]) => option(value, label, entry.kind)).join("")}</select>
      ${entry.kind === "GAD" ? `<select data-field="rev" data-index="${index}">${["rev1", "rev2", "rev3", "rev4"].map((r) => option(r, r, entry.rev)).join("")}</select>` : ""}
    </div></div>`;
}

function renderSheetFoot(error) {
  const problem = sheetProblem();
  const tags = new Set(state.files.filter((f) => readable(f) && !misplaced(f)).map((f) => f.tag));
  $("sheetGo").disabled = Boolean(problem);
  $("sheetNote").classList.toggle("bad", Boolean(error));
  $("sheetNote").textContent = error || problem.trim() || (tags.size > 1 ? `${tags.size} ${t("equipment found: each one gets its own tile.")}` : t("Reading takes from a few seconds to a few minutes."));
}

function renderSheet() {
  $("files").innerHTML = state.files.map(fileRow).join("");
  renderSheetFoot();
}

async function send() {
  const files = state.files.filter((f) => readable(f) && !misplaced(f));
  const tags = [...new Set(files.map((f) => f.tag))];
  const addingRevision = Boolean(state.sheetTag);
  $("sheetGo").disabled = true;
  $("sheetGo").textContent = t("Sending…");
  try {
    for (const entry of files) {
      await api(`/api/home/upload/${encodeURIComponent(entry.tag)}/${encodeURIComponent(savedName(entry))}`, { method: "PUT", body: entry.file });
    }
    for (const tag of tags) {
      await api(`/api/home/run/${encodeURIComponent(tag)}`, { method: "POST" });
      state.watching.set(tag, addingRevision);
    }
    $("sheet").close();
    await refresh();
  } catch (error) {
    renderSheetFoot(error.message);
  } finally {
    $("sheetGo").textContent = t("Read the documents");
  }
}

// ---------- Wiring ----------
document.documentElement.lang = lang;
$("title").textContent = t("Equipment");
$("search").placeholder = t("Search by TAG");
$("dropTitle").textContent = t("Drop the documents here, or click to choose them");
$("dropHelp").textContent = t("The drawing (GA) and, if there is one, the data sheet (HDM). Names like GAD_BF-C-0003_rev1.pdf are recognised on their own.");
$("sheetCancel").textContent = t("Cancel");
$("sheetGo").textContent = t("Read the documents");
document.querySelectorAll("#lang button").forEach((button) => button.classList.toggle("on", button.dataset.lang === lang));
$("lang").addEventListener("click", (event) => {
  const choice = event.target.closest("button")?.dataset.lang;
  if (!choice || choice === lang) return;
  localStorage.setItem(LANG_KEY, choice);
  location.reload();
});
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
  if (add) openSheet(add.dataset.add);
  else if (event.target.closest("[data-new]")) openSheet(null);
});
const drop = $("drop");
drop.addEventListener("click", () => $("pick").click());
drop.addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") $("pick").click();
});
$("pick").addEventListener("change", () => {
  addFiles($("pick").files);
  $("pick").value = "";
});
drop.addEventListener("dragover", (event) => {
  event.preventDefault();
  drop.classList.add("over");
});
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (event) => {
  event.preventDefault();
  drop.classList.remove("over");
  addFiles(event.dataTransfer.files);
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
  // Typing the TAG keeps the cursor where it is: only the choice of kind redraws the row.
  if (field === "kind") renderSheet();
  else renderSheetFoot();
});
$("sheetCancel").addEventListener("click", () => $("sheet").close());
$("sheetGo").addEventListener("click", send);
window.addEventListener("focus", () => refresh().catch(console.error));

refresh().catch((error) => {
  $("grid").innerHTML = `<p class="empty">Error: ${escapeHtml(error.message)}</p>`;
});
