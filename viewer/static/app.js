import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const REVIEW_THRESHOLD = 0.8;
const ROLE_COLOURS = { SHELL: 0x9fb3c8, HEAD: 0x8aa4bf, SUPPORT: 0x7d8792, NOZZLE: 0x3d8bd9 };
const GROUPS = ["shell", "support", "design", "weights"];

const state = { tag: null, rev: null, eq: null, queue: [], deltas: [], selected: null, changed: new Set() };
const $ = (id) => document.getElementById(id);

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

// ---------- values ----------
function valuesOf(eq) {
  const out = [];
  const push = (path, v, group) => out.push({ path, v, group });
  push("tag", eq.tag, "general");
  push("equipment_type", eq.equipment_type, "general");
  for (const g of GROUPS) for (const [k, v] of Object.entries(eq[g])) push(`${g}.${k}`, v, g);
  for (const h of eq.heads) for (const [k, v] of Object.entries(h)) if (k !== "position") push(`heads.${h.position}.${k}`, v, "heads");
  for (const n of eq.nozzles) for (const [k, v] of Object.entries(n)) if (k !== "mark") push(`nozzles.${n.mark}.${k}`, v, `nozzle ${n.mark}`);
  return out;
}
const valueAt = (path) => valuesOf(state.eq).find((x) => x.path === path)?.v;

function confColour(c) {
  if (c >= REVIEW_THRESHOLD) return getComputedStyle(document.body).getPropertyValue("--ok");
  if (c >= 0.5) return getComputedStyle(document.body).getPropertyValue("--warn");
  return getComputedStyle(document.body).getPropertyValue("--bad");
}
const fmt = (v) => (v.value === null || v.value === undefined ? "–" : `${v.value}${v.unit ? " " + v.unit : ""}`);
function sourceText(s) {
  if (!s) return "";
  const where = s.cell || (s.page ? `p${s.page}` : "");
  return `${s.document} ${where} · ${s.method}`;
}
const escapeHtml = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

// ---------- evidence ----------
function evidenceUrl(s) {
  if (!s || !s.bbox || !s.page) return null;
  const q = new URLSearchParams({ tag: state.tag, doc: s.document, page: s.page, bbox: s.bbox.join(",") });
  return `/api/evidence?${q}`;
}
function evidenceBlock(title, value) {
  if (!value) return `<div><b>${title}</b><div class="muted">—</div></div>`;
  const s = value.sources?.[0];
  const url = evidenceUrl(s);
  const raw = s ? `“${escapeHtml(s.raw_text)}”` : "";
  const img = url ? `<img src="${url}" alt="evidence">` : `<div class="muted">${s?.cell ? "Excel cell " + s.cell : "no region"}</div>`;
  return `<div><b>${title}</b>: ${escapeHtml(fmt(value))} <span class="src">${escapeHtml(sourceText(s))} ${raw}</span>${img}</div>`;
}
function showEvidence(path, value) {
  const box = $("evidence");
  const checks = (value.checks || []).map((c) => `<span class="chip">${escapeHtml(c)}</span>`).join("");
  box.innerHTML = `<button class="close" onclick="this.parentElement.classList.add('hidden')">✕</button>
    <b>${escapeHtml(path)}</b> <span class="conf" style="background:${confColour(value.confidence)}">${value.confidence.toFixed(2)}</span>
    <div>${checks}</div>${evidenceBlock("Value", value)}`;
  box.classList.remove("hidden");
}
function showChangeEvidence(change) {
  const box = $("evidence");
  box.innerHTML = `<button class="close" onclick="this.parentElement.classList.add('hidden')">✕</button>
    <b>${escapeHtml(change.summary)}</b>
    <div class="evidence-pair">${evidenceBlock("Before", change.old)}${evidenceBlock("After", change.new)}</div>`;
  box.classList.remove("hidden");
}

// ---------- tabs ----------
function renderData() {
  const rows = valuesOf(state.eq);
  let group = null;
  let html = "<table>";
  for (const { path, v, group: g } of rows) {
    if (v.value === null || v.value === undefined) continue;
    if (g !== group) {
      html += `<tr><th colspan="3">${escapeHtml(g)}</th></tr>`;
      group = g;
    }
    const highlight = state.selected?.paths?.includes(path) ? " highlight" : "";
    html += `<tr class="row${highlight}" data-path="${path}">
      <td>${escapeHtml(path.split(".").slice(-1)[0])}<div class="src">${escapeHtml(sourceText(v.sources[0]))}</div></td>
      <td>${escapeHtml(fmt(v))}${v.review !== "draft" ? ` <span class="chip">${v.review}</span>` : ""}</td>
      <td><span class="conf" style="background:${confColour(v.confidence)}">${v.confidence.toFixed(2)}</span></td></tr>`;
  }
  $("tab-data").innerHTML = html + "</table>";
  $("tab-data").querySelectorAll("tr.row").forEach((tr) =>
    tr.addEventListener("click", () => showEvidence(tr.dataset.path, valueAt(tr.dataset.path))),
  );
}

function renderReview() {
  const cards = state.queue.map((path) => {
    const v = valueAt(path);
    const s = v.sources[0];
    const url = evidenceUrl(s);
    return `<div class="card" data-path="${path}">
      <h3>${escapeHtml(path)} <span class="conf" style="background:${confColour(v.confidence)}">${v.confidence.toFixed(2)}</span></h3>
      <div>${escapeHtml(fmt(v))} <span class="src">${escapeHtml(sourceText(s))} “${escapeHtml(s?.raw_text ?? "")}”</span></div>
      ${url ? `<img src="${url}" alt="evidence">` : ""}
      <div class="actions">
        <button data-act="approve">Approve</button>
        <input type="text" placeholder="corrected value" value="${escapeHtml(v.value ?? "")}">
        <button class="secondary" data-act="correct">Correct</button>
      </div></div>`;
  });
  $("tab-review").innerHTML = cards.length ? cards.join("") : `<p class="muted">Nothing left to review: the model is APPROVED.</p>`;
  $("tab-review").querySelectorAll(".card").forEach((card) => {
    card.querySelectorAll("button").forEach((btn) =>
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        const body = { path: card.dataset.path, action: btn.dataset.act, value: card.querySelector("input").value };
        const res = await api(`/api/${state.tag}/${state.rev}/review`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        await applyEquipment(res);
        await loadMeshes();
        state.deltas = await api(`/api/${state.tag}/deltas`);
        renderDelta();
      }),
    );
  });
}

function renderFindings() {
  const items = state.eq.findings.map(
    (f, i) => `<div class="card sev-${f.severity}" data-i="${i}"><b>${f.severity}</b> · ${escapeHtml(f.path)}<div>${escapeHtml(f.message)}</div></div>`,
  );
  $("tab-findings").innerHTML = items.length ? items.join("") : `<p class="muted">No conflicts or failed checks.</p>`;
  $("tab-findings").querySelectorAll(".card").forEach((card) =>
    card.addEventListener("click", () => {
      const f = state.eq.findings[card.dataset.i];
      showEvidence(f.path, valueAt(f.path) ?? { confidence: 0, sources: f.sources, checks: [] });
    }),
  );
}

function renderDelta() {
  const relevant = state.deltas.filter((d) => d.to_revision === state.rev || d.from_revision === state.rev);
  if (!relevant.length) {
    $("tab-delta").innerHTML = `<p class="muted">No other revision processed yet.</p>`;
    state.changed = new Set();
    return;
  }
  let html = "";
  state.changed = new Set();
  for (const d of relevant) {
    html += `<h3>${d.from_revision} → ${d.to_revision}: ${d.changes.length} change(s)</h3>`;
    html += d.notes.map((n) => `<div class="note">${escapeHtml(n)}</div>`).join("");
    d.changes.forEach((c, i) => {
      state.changed.add(c.path);
      html += `<div class="card" data-d="${state.deltas.indexOf(d)}" data-i="${i}"><div>${escapeHtml(c.summary)}</div>
        <div>${c.disciplines.map((x) => `<span class="chip">${x}</span>`).join("")}</div></div>`;
    });
  }
  $("tab-delta").innerHTML = html;
  $("tab-delta").querySelectorAll(".card").forEach((card) =>
    card.addEventListener("click", () => showChangeEvidence(state.deltas[card.dataset.d].changes[card.dataset.i])),
  );
  recolour();
}

// ---------- 3D ----------
const canvas = $("scene");
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(window.devicePixelRatio);
const scene = new THREE.Scene();
scene.background = new THREE.Color(getComputedStyle(document.body).getPropertyValue("--scene-bg").trim());
const camera = new THREE.PerspectiveCamera(40, 1, 10, 500000);
camera.up.set(0, 0, 1);
const controls = new OrbitControls(camera, canvas);
scene.add(new THREE.HemisphereLight(0xffffff, 0x445566, 1.6));
const sun = new THREE.DirectionalLight(0xffffff, 1.4);
sun.position.set(8000, -12000, 20000);
scene.add(sun);
const grid = new THREE.GridHelper(20000, 20, 0x8a96a3, 0xaab4bf);
grid.rotateX(Math.PI / 2);
scene.add(grid);
const model = new THREE.Group();
scene.add(model);

function resize() {
  const { clientWidth: w, clientHeight: h } = canvas.parentElement;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(canvas.parentElement);
renderer.setAnimationLoop(() => {
  controls.update();
  renderer.render(scene, camera);
});

function partConfidence(paths) {
  const confs = paths.map((p) => valueAt(p)).filter((v) => v && v.value !== null).map((v) => v.confidence);
  return confs.length ? Math.min(...confs) : 0;
}
// The value group a part stands for: a change there highlights the part on the Delta tab.
function partKey(m) {
  if (m.object_type === "NOZZLE") return `nozzles.${m.name}`;
  if (m.object_type === "HEAD") return `heads.${m.name.split(" ")[1]}`;
  return m.object_type.toLowerCase();
}
function isChanged(mesh) {
  if (!document.querySelector('nav button[data-tab="delta"]').classList.contains("active")) return false;
  const key = partKey(mesh.userData);
  return [...state.changed].some((path) => path === key || path.startsWith(`${key}.`));
}
function recolour() {
  const byConf = $("colorConf").checked;
  for (const mesh of model.children) {
    let colour = new THREE.Color(ROLE_COLOURS[mesh.userData.object_type] ?? 0x999999);
    if (byConf) colour = new THREE.Color(confColour(partConfidence(mesh.userData.paths || [])).trim());
    if (isChanged(mesh) && !byConf) colour = new THREE.Color(getComputedStyle(document.body).getPropertyValue("--changed").trim());
    if (state.selected === mesh.userData) colour.offsetHSL(0, 0, 0.18);
    mesh.material.color = colour;
  }
}

async function loadMeshes() {
  const meshes = await api(`/api/${state.tag}/${state.rev}/meshes`);
  const keepView = model.children.length > 0;
  model.clear();
  for (const m of meshes) {
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.Float32BufferAttribute(m.verts, 3));
    geometry.setIndex(m.faces);
    geometry.computeVertexNormals();
    const material = new THREE.MeshStandardMaterial({ metalness: 0.25, roughness: 0.55, side: THREE.DoubleSide });
    const mesh = new THREE.Mesh(geometry, material);
    mesh.userData = m;
    model.add(mesh);
  }
  recolour();
  if (!keepView) frame();
}
function frame() {
  const box = new THREE.Box3().setFromObject(model);
  const size = box.getSize(new THREE.Vector3());
  const centre = box.getCenter(new THREE.Vector3());
  const radius = Math.max(size.x, size.y, size.z);
  camera.position.set(centre.x + radius * 0.9, centre.y - radius * 1.3, centre.z + radius * 0.5);
  controls.target.copy(centre);
  camera.near = radius / 100;
  camera.far = radius * 100;
  camera.updateProjectionMatrix();
}

const raycaster = new THREE.Raycaster();
canvas.addEventListener("click", (event) => {
  const rect = canvas.getBoundingClientRect();
  const pointer = new THREE.Vector2(((event.clientX - rect.left) / rect.width) * 2 - 1, -((event.clientY - rect.top) / rect.height) * 2 + 1);
  raycaster.setFromCamera(pointer, camera);
  const hit = raycaster.intersectObjects(model.children)[0];
  state.selected = hit ? hit.object.userData : null;
  recolour();
  renderData();
  const panel = $("selection");
  if (!state.selected) return panel.classList.add("hidden");
  const rows = state.selected.paths
    .map((p) => [p, valueAt(p)])
    .filter(([, v]) => v && v.value !== null)
    .map(([p, v]) => `<tr class="row" data-path="${p}"><td>${escapeHtml(p)}</td><td>${escapeHtml(fmt(v))}</td><td><span class="conf" style="background:${confColour(v.confidence)}">${v.confidence.toFixed(2)}</span></td></tr>`)
    .join("");
  panel.innerHTML = `<button class="close" onclick="this.parentElement.classList.add('hidden')">✕</button>
    <b>${escapeHtml(state.selected.name)}</b> <span class="muted">${state.selected.ifc_class} · ${state.selected.guid}</span><table>${rows}</table>`;
  panel.classList.remove("hidden");
  panel.querySelectorAll("tr.row").forEach((tr) => tr.addEventListener("click", () => showEvidence(tr.dataset.path, valueAt(tr.dataset.path))));
});

// ---------- loading ----------
async function applyEquipment(res) {
  state.eq = res.equipment;
  state.queue = res.queue;
  $("status").textContent = state.eq.status;
  $("status").className = `badge ${state.eq.status}`;
  $("queueCount").textContent = state.queue.length;
  $("findingCount").textContent = state.eq.findings.length;
  $("counts").textContent = `${state.eq.nozzles.length} nozzles`;
  $("download").href = `/api/${state.tag}/${state.rev}/model.ifc`;
  renderData();
  renderReview();
  renderFindings();
}

async function loadRevision() {
  state.selected = null;
  $("selection").classList.add("hidden");
  $("evidence").classList.add("hidden");
  await applyEquipment(await api(`/api/${state.tag}/${state.rev}/equipment`));
  state.deltas = await api(`/api/${state.tag}/deltas`);
  renderDelta();
  await loadMeshes();
}

async function init() {
  const tags = await api("/api/tags");
  if (!tags.length) {
    $("tab-data").innerHTML = `<p class="muted">No outputs yet: run the pipeline first.</p>`;
    return;
  }
  $("tag").innerHTML = tags.map((t) => `<option>${t.tag}</option>`).join("");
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
  const showTab = (name) => {
    document.querySelectorAll("nav button, .tab").forEach((el) => el.classList.remove("active"));
    document.querySelector(`nav button[data-tab="${name}"]`).classList.add("active");
    $(`tab-${name}`).classList.add("active");
    recolour();
  };
  document.querySelectorAll("nav button").forEach((btn) => btn.addEventListener("click", () => showTab(btn.dataset.tab)));
  // Deep links for the demo: #tag=<TAG>&rev=<rev>&tab=<data|review|findings|delta>
  const link = new URLSearchParams(location.hash.slice(1));
  if (link.get("tag")) $("tag").value = link.get("tag");
  fillRevs();
  if (link.get("rev")) $("rev").value = state.rev = link.get("rev");
  await loadRevision();
  if (link.get("tab")) showTab(link.get("tab"));
}

init().catch((err) => {
  $("tab-data").innerHTML = `<p class="muted">Error: ${escapeHtml(err.message)}</p>`;
});
