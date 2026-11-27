// The viewer's backend, in the browser, for the static demo (demo/build.py).
// GET api/... is answered from the files the build saved (api/index.json maps each request to
// one). The review runs here: the same rules as viewer/app.py and ga2model/review.py, on the
// equipment as the pipeline wrote it plus the visitor's decisions, kept in Cache Storage.
// Not here: rebuilding the 3D and the IFC after a correction, the chat, uploads and new runs.

const STATE_CACHE = "ga2model-demo-state";
const STATE_KEY = "state.json";
const ACTIONS = ["approve", "correct", "flag", "unflag", "note", "undo"];
const FLAG_CHECK = "flagged by engineer";
const RECHECK_CHECK = "changed since reviewed in";
const KEPT_CHECK = "reviewed in";
const ENGINEER_CHECKS = [FLAG_CHECK, RECHECK_CHECK];
const REOPENING = ["correct", "flag"];
const GROUPS = ["shell", "support", "package", "design", "weights"];
const COURSED = ["shell", "support"];
const TOP_LEVEL = ["tag", "equipment_type"];
const NUMBER_TEXT = /^[+-]?\d+(?:[.,]\d+)?$/;
const NOT_IN_DEMO = "Not available in the static demo: run the full app for this.";

const scope = () => new URL(self.registration.scope).pathname;
let index = null; // api/index.json
let state = null; // { decisions: {tag: {rev: {path: entry}}}, log: {tag: {rev: []}}, record: {tag: []} }
const bases = new Map(); // "tag/rev" -> equipment answer as the pipeline wrote it

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== location.origin || !url.pathname.startsWith(scope() + "api/")) return;
  if (url.pathname === scope() + "api/index.json" || url.pathname.startsWith(scope() + "api/f/")) return;
  event.respondWith(handle(event.request, url).catch((error) => reply(error.status || 500, { detail: error.message })));
});

class ApiError extends Error {
  constructor(status, detail) {
    super(detail);
    this.status = status;
  }
}
const fail = (status, detail) => {
  throw new ApiError(status, detail);
};
const reply = (status, body) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const now = () => new Date().toISOString().replace("Z", "+00:00");
const clone = (x) => structuredClone(x);

async function load() {
  if (!index) index = await (await fetch(scope() + "api/index.json")).json();
  if (!state) {
    const saved = await (await caches.open(STATE_CACHE)).match(STATE_KEY);
    state = saved ? await saved.json() : { decisions: {}, log: {}, record: {} };
  }
}
async function save() {
  await (await caches.open(STATE_CACHE)).put(STATE_KEY, new Response(JSON.stringify(state)));
}

function keyOf(url) {
  const path = url.pathname.slice(scope().length);
  const pairs = [...url.searchParams].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return pairs.length ? `${path}?${pairs.map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&")}` : path;
}
async function saved(key) {
  const file = index.files[key];
  if (!file) fail(404, `Not included in the static demo (${key.split("?")[0]})`);
  return fetch(scope() + file);
}
async function base(tag, rev) {
  const id = `${tag}/${rev}`;
  if (!bases.has(id)) {
    if (!index.revisions[tag]?.includes(rev)) fail(404, `no outputs for ${tag} ${rev}`);
    bases.set(id, await (await saved(`api/${tag}/${rev}/equipment`)).json());
  }
  return clone(bases.get(id).equipment);
}

// ---------- values: ga2model/schema/paths.py ----------
const isValue = (x) => x && typeof x === "object" && !Array.isArray(x) && "confidence" in x && "review" in x;
const known = (v) => v != null && v.value != null;
const fieldsOf = (obj) => Object.entries(obj || {}).filter(([, v]) => isValue(v));

function* iterValues(eq) {
  for (const name of TOP_LEVEL) yield [name, eq[name]];
  for (const group of GROUPS) for (const [name, v] of fieldsOf(eq[group])) yield [`${group}.${name}`, v];
  for (const group of COURSED)
    for (const [i, course] of (eq[group]?.courses || []).entries())
      for (const [name, v] of fieldsOf(course)) yield [`${group}.courses.${i + 1}.${name}`, v];
  for (const head of eq.heads || []) for (const [name, v] of fieldsOf(head)) yield [`heads.${head.position}.${name}`, v];
  for (const nozzle of eq.nozzles || []) for (const [name, v] of fieldsOf(nozzle)) yield [`nozzles.${nozzle.mark}.${name}`, v];
}
function getValue(eq, path) {
  for (const [p, v] of iterValues(eq)) if (p === path) return v;
  return null;
}
function emptyValue() {
  return { value: null, unit: null, confidence: 0, sources: [], checks: [], review: "draft" };
}
function setValue(eq, path, value) {
  const parts = path.split(".");
  if (parts.length === 1) return void (eq[parts[0]] = value);
  if (COURSED.includes(parts[0]) && parts[1] === "courses") {
    const courses = eq[parts[0]].courses;
    while (courses.length < Number(parts[2])) courses.push({});
    return void (courses[Number(parts[2]) - 1][parts[3]] = value);
  }
  if (GROUPS.includes(parts[0])) return void (eq[parts[0]][parts[1]] = value);
  const [list, id] = parts[0] === "heads" ? ["heads", "position"] : ["nozzles", "mark"];
  let item = eq[list].find((x) => x[id] === parts[1]);
  if (!item) eq[list].push((item = { [id]: parts[1] }));
  item[parts[2]] = value;
}

// ---------- review: ga2model/review.py ----------
const mechanical = (eq) => index.mechanical_types.includes(eq.equipment_type?.value);
const startsWithAny = (text, prefixes) => prefixes.some((p) => text.startsWith(p));
const needsEngineer = (v) => v.review === "draft" && (v.checks || []).some((c) => startsWithAny(c, ENGINEER_CHECKS));

function reviewQueue(eq) {
  const required = mechanical(eq) ? index.package_required : index.required;
  const position = mechanical(eq) ? ["x", "y", "z"] : ["elevation", "orientation"];
  const missing = Object.keys(required).filter((p) => !known(getValue(eq, p)));
  for (const n of eq.nozzles || []) {
    if (n.state?.value === "deleted" || n.kind?.value === "surface_sensor") continue;
    for (const field of ["size_dn", ...position, "state"]) if (!known(n[field])) missing.push(`nozzles.${n.mark}.${field}`);
  }
  const all = [...iterValues(eq)];
  const weak = all.filter(([, v]) => known(v) && v.review === "draft" && v.confidence < index.threshold).map(([p]) => p);
  const geometry = (eq.findings || [])
    .filter((f) => f.message.startsWith("geometry: ") && getValue(eq, f.path)?.review === "draft")
    .map((f) => f.path);
  const asked = all.filter(([, v]) => needsEngineer(v)).map(([p]) => p);
  return [...new Set([...missing, ...weak, ...geometry, ...asked])];
}
function reviewedStatus(eq, reopened) {
  if (reopened || reviewQueue(eq).length || [...iterValues(eq)].some(([, v]) => known(v) && v.review === "draft")) return "DRAFT";
  return "APPROVED";
}
const reading = (v) => (v.sources || []).find((s) => s.method !== "human")?.raw_text ?? null;

function inheritReview(eq, previous, decisions) {
  const earlier = previous.revision || "the previous revision";
  for (const [path, old] of iterValues(previous)) {
    let current = getValue(eq, path);
    if (old.review === "draft" || path in decisions || !current) continue;
    if (current.review !== "draft" || !known(current)) continue;
    const sameValue = current.value === old.value && current.unit === old.unit;
    const sameReading = reading(current) !== null && reading(current) === reading(old);
    if (sameValue) {
      current.review = old.review;
      current.checks = [...current.checks, `${KEPT_CHECK} ${earlier}`];
    } else if (old.review === "corrected" && sameReading) {
      const human = old.sources.filter((s) => s.method === "human");
      current = { ...current, value: old.value, unit: old.unit, confidence: 1, review: "corrected", sources: [...human, ...current.sources], checks: ["human correction", `${KEPT_CHECK} ${earlier}`] };
    } else if (!current.checks.some((c) => c.startsWith(RECHECK_CHECK))) {
      const was = old.unit ? `${old.value} ${old.unit}` : `${old.value}`;
      current.checks = [...current.checks, `${RECHECK_CHECK} ${earlier}: it was ${was}`];
    }
    setValue(eq, path, current);
  }
}
function applyReview(eq, decisions) {
  for (const [path, decision] of Object.entries(decisions)) {
    if (decision.action === "note") continue;
    if (decision.action === "flag" || decision.action === "unflag") {
      const flagged = getValue(eq, path);
      if (!flagged) continue; // a mark on a whole object lives in the decisions only
      flagged.checks = flagged.checks.filter((c) => !c.startsWith(FLAG_CHECK));
      if (decision.action === "flag") {
        flagged.review = "draft";
        flagged.checks.push(decision.note ? `${FLAG_CHECK}: ${decision.note}` : FLAG_CHECK);
      }
      continue;
    }
    const current = getValue(eq, path) || emptyValue();
    if (decision.action === "approve") {
      current.review = "approved";
      current.checks = current.checks.filter((c) => !startsWithAny(c, ENGINEER_CHECKS));
      setValue(eq, path, current);
      continue;
    }
    const value = decision.value;
    if (current.review === "corrected" && current.value === value) continue;
    const source = { document: "(engineer)", page: null, bbox: null, raw_text: String(value), method: "human" };
    setValue(eq, path, {
      ...current,
      value,
      unit: current.unit || index.required[path] || index.package_required[path] || null,
      confidence: 1,
      review: "corrected",
      sources: [source, ...current.sources.filter((s) => s.method !== "human")],
      checks: ["human correction"],
    });
  }
}

// ---------- per tag state ----------
const decisionsOf = (tag, rev) => (((state.decisions[tag] ||= {})[rev] ||= {}));
const logOf = (tag, rev) => (((state.log[tag] ||= {})[rev] ||= []));
const recordOf = (tag) => (state.record[tag] ||= []);
function lastSignoff(tag, rev) {
  return recordOf(tag).filter((e) => e.kind === "signoff" && e.rev === rev).at(-1) ?? null;
}
function changedAfterSignoff(tag, rev, decisions) {
  const signoff = lastSignoff(tag, rev);
  return !!signoff && Object.values(decisions).some((d) => REOPENING.includes(d.action) && d.at > signoff.at);
}

async function computed(tag, rev) {
  const revs = index.revisions[tag] || [];
  const at = revs.indexOf(rev);
  const eq = await base(tag, rev);
  const decisions = decisionsOf(tag, rev);
  if (at > 0) inheritReview(eq, await computed(tag, revs[at - 1]), decisions);
  applyReview(eq, decisions);
  eq.status = reviewedStatus(eq, changedAfterSignoff(tag, rev, decisions));
  return eq;
}
async function equipmentAnswer(tag, rev) {
  const eq = await computed(tag, rev);
  const decisions = decisionsOf(tag, rev);
  const signoff = lastSignoff(tag, rev);
  return {
    equipment: eq,
    queue: reviewQueue(eq),
    decisions,
    signed: eq.status === "APPROVED" ? signoff : null,
    reopened: changedAfterSignoff(tag, rev, decisions) ? signoff : null,
    record: recordOf(tag).filter((e) => e.rev === rev),
  };
}

function recordDecision(tag, rev, path, action, value, by, note, signing = false, before = null) {
  const decisions = decisionsOf(tag, rev);
  const previous = decisions[path] || {};
  const at = now();
  let entry;
  if (action === "note") {
    entry = Object.keys(previous).length ? { ...previous } : { action: "note", value: null, at };
    if (by && entry.action === "note") entry.by = by;
  } else {
    entry = { action, value, at };
    if ("note" in previous) entry.note = previous.note;
    if (by) entry.by = by;
  }
  if (signing) entry.signing = true;
  if (note != null) entry.note = note;
  if (!entry.note) delete entry.note;
  decisions[path] = entry;
  logOf(tag, rev).push({ path, action, value, at, by, note, signing, before, replaced: Object.keys(previous).length ? previous : null });
}
function undoDecision(tag, rev, path, by) {
  const standing = [];
  for (const entry of logOf(tag, rev)) {
    if (entry.path !== path || entry.action === "note") continue;
    if (entry.action === "undo") standing.pop();
    else standing.push(entry);
  }
  if (!standing.length) return null;
  const last = standing.at(-1);
  const decisions = decisionsOf(tag, rev);
  if (last.replaced) decisions[path] = last.replaced;
  else delete decisions[path];
  logOf(tag, rev).push({ path, action: "undo", undid: last.action, at: now(), by });
  return last;
}

function coerce(path, current, text) {
  const field = path.split(".").at(-1);
  const holdsNumber = current != null && typeof current.value === "number";
  if (text == null || !(index.number_fields.includes(field) || holdsNumber)) return text;
  text = String(text).trim();
  if (!NUMBER_TEXT.test(text)) fail(400, `'${text}' is not a number: type only the number, like 12.5`);
  const number = Number(text.replace(",", "."));
  const angle = index.angle_fields.includes(field);
  if (angle && !(number >= 0 && number <= 360)) fail(400, `${text} is not an angle: it goes from 0 to 360`);
  const unsigned = index.number_fields.includes(field) && !index.signed_fields.includes(field) && !angle;
  if (unsigned && number < 0) fail(400, `${text} is below zero: this value cannot be negative`);
  return number;
}
const guessed = (v) => !known(v) || (v.sources?.length > 0 && v.sources[0].method === "default");
function counts(eq, decisions) {
  const kinds = Object.values(decisions).filter((d) => !d.signing).map((d) => d.action);
  const count = (kind) => kinds.filter((k) => k === kind).length;
  return { approved: count("approve"), corrected: count("correct"), flagged: count("flag"), left: reviewQueue(eq).length };
}

// ---------- the endpoints of viewer/app.py ----------
async function review(tag, rev, d) {
  if (!ACTIONS.includes(d.action)) fail(400, `action must be one of ${ACTIONS.join(", ")}`);
  if (d.action === "undo") {
    if (!undoDecision(tag, rev, d.path, d.by)) fail(400, "nothing to undo here: this decision is older than the record");
  } else {
    const eq = await computed(tag, rev);
    const decides = d.action === "approve" || d.action === "correct";
    const current = getValue(eq, d.path);
    const value = decides ? coerce(d.path, current, d.value ?? null) : null;
    recordDecision(tag, rev, d.path, d.action, value, d.by, d.note ?? null, false, current ? clone(current) : null);
  }
  await save();
  return equipmentAnswer(tag, rev);
}
async function validate(tag, rev, v) {
  const eq = await computed(tag, rev);
  if (!v.paths?.length) fail(400, "no values to validate");
  const unread = v.paths.filter((p) => guessed(getValue(eq, p)));
  if (unread.length) fail(400, `nothing read to approve for ${unread.join(", ")}: fill it in`);
  for (const path of v.paths) recordDecision(tag, rev, path, "approve", null, v.by, null, false, clone(getValue(eq, path)));
  await save();
  return equipmentAnswer(tag, rev);
}
async function checkpoint(tag, rev, s) {
  const by = (s.by || "").trim();
  if (!by) fail(400, "type your name to save your progress");
  const eq = await computed(tag, rev);
  recordOf(tag).push({ kind: "progress", rev, by, at: now(), comment: s.comment || null, ...counts(eq, decisionsOf(tag, rev)) });
  await save();
  return equipmentAnswer(tag, rev);
}
async function sign(tag, rev, s) {
  const by = (s.by || "").trim();
  if (!by) fail(400, "type your name to sign");
  const eq = await computed(tag, rev);
  const queue = reviewQueue(eq);
  if (queue.length) fail(400, `${queue.length} value(s) still to review`);
  const marked = Object.entries(decisionsOf(tag, rev)).filter(([, d]) => d.action === "flag").map(([p]) => p);
  if (marked.length) fail(400, `marked as wrong: ${marked.join(", ")}`);
  const rest = [...iterValues(eq)].filter(([, v]) => known(v) && v.review === "draft");
  for (const [path, v] of rest) recordDecision(tag, rev, path, "approve", null, by, null, true, clone(v));
  const after = await computed(tag, rev);
  recordOf(tag).push({ kind: "signoff", rev, by, at: now(), comment: s.comment || null, rest: rest.length, ...counts(after, decisionsOf(tag, rev)) });
  await save();
  return equipmentAnswer(tag, rev);
}
async function tags() {
  const list = await (await saved("api/tags")).json();
  for (const t of list) {
    const eq = await computed(t.tag, t.revisions.at(-1));
    Object.assign(t, { status: eq.status, pending: reviewQueue(eq).length });
  }
  return list;
}

// ---------- the record: viewer/versioning_api.py activity() ----------
const GROUP_GAP_MS = 3_000;
const CONFIRM_GAP_MS = 10 * 60_000; // confirmations one after another read as one sitting

function decisionEvents(tag) {
  const decisions = Object.entries(state.log[tag] || {})
    .flatMap(([rev, log]) => log.map((d) => ({ ...d, rev, when: Date.parse(d.at) })))
    .sort((a, b) => a.when - b.when);
  const events = [];
  for (const d of decisions) {
    const last = events.at(-1);
    const signing = !!d.signing;
    const same = last && last.action === d.action && last.by === (d.by ?? null) && last.rev === d.rev && last.signing === signing;
    const gap = d.action === "approve" ? CONFIRM_GAP_MS : GROUP_GAP_MS;
    let event = last;
    if (same && d.when - last.endMs <= gap) last.endMs = d.when;
    else events.push((event = { kind: "decision", action: d.action, by: d.by ?? null, rev: d.rev, signing, startMs: d.when, endMs: d.when, values: [] }));
    event.values.push({ path: d.path, value: d.value ?? null, note: d.note ?? null, was: d.before?.value ?? null, undid: d.undid ?? null });
  }
  return events;
}
async function activity(tag) {
  const runs = await (await saved(`api/${tag}/activity`)).json();
  const record = recordOf(tag);
  const signed = new Set(record.filter((e) => e.kind === "signoff").map((e) => e.rev));
  const iso = (ms) => new Date(ms).toISOString().replace("Z", "+00:00");
  const events = decisionEvents(tag)
    .filter((e) => !(e.signing && signed.has(e.rev)))
    .map(({ startMs, endMs, ...e }) => ({ ...e, start: iso(startMs), end: iso(endMs) }));
  const points = record.map((e) => ({ ...e, start: e.at, end: e.at }));
  return [...events, ...points, ...runs].sort((a, b) => Date.parse(b.end) - Date.parse(a.end));
}

const POSTS = { review, "review/validate": validate, "review/checkpoint": checkpoint, "review/sign": sign };

async function handle(request, url) {
  await load();
  const path = url.pathname.slice(scope().length);
  const parts = path.split("/").map(decodeURIComponent); // ["api", tag, rev, ...]
  if (request.method === "POST") {
    if (path === "api/demo/reset") {
      state = { decisions: {}, log: {}, record: {} };
      await save();
      return reply(200, { reset: true });
    }
    const action = POSTS[parts.slice(3).join("/")];
    if (!action || parts.length < 4) fail(501, NOT_IN_DEMO);
    return reply(200, await action(parts[1], parts[2], await request.json()));
  }
  if (request.method !== "GET") fail(405, NOT_IN_DEMO);
  if (path === "api/tags") return reply(200, await tags());
  if (parts.length === 3 && parts[2] === "activity") return reply(200, await activity(parts[1]));
  if (parts.length === 4 && parts[3] === "equipment") return reply(200, await equipmentAnswer(parts[1], parts[2]));
  return saved(keyOf(url));
}
