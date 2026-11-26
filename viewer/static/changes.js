// Change view on the Delta tab: one changed object at a time (a nozzle, the support...), with
// every value it has in both revisions side by side and the changed ones highlighted, and the
// 3D scene isolated on that object: the older revision see-through, the newer one solid.
// app.js passes what it needs in `ctx`; this module keeps no state between openings.
import * as THREE from "three";

const KIND_VAR = { added: "--added", modified: "--changed", removed: "--removed" };
const OLD_OPACITY = 0.3; // the object as it was: see-through, so a move shows both places
const REMOVED_OPACITY = 0.55; // a removed object only exists as it was: keep it visible
const CONTEXT_OPACITY = 0.07; // the rest of the equipment, only to tell where the object sits
const ZOOM_SIZES = 3; // camera distance, in diagonals of the object's box
const MIN_DISTANCE_MM = 2500; // small nozzles: keep some of the shell around them in view
const FLY_MS = 400;
const CLICK_SLOP_PX = 5; // turning the view ends in a click too: only a press and release in place counts

let view = null; // { ctx, delta, keys, index, before, after }
// The isolated scene while the view is open, and what to put back when it closes.
let stage = null; // { group, saved, blockClick, observer }
let openings = 0; // the latest openChangeView call: an older one still loading drops its result
let flights = 0; // the latest camera flight, across openings: an older one stops moving the camera

// The objects a delta touches, in the order the Review tab lists them.
function changedObjects(ctx, delta) {
  const keys = [...new Set(delta.changes.map((c) => ctx.objectKey(c.path)))];
  return keys.sort((a, b) => ctx.objectRank(a) - ctx.objectRank(b) || a.localeCompare(b, undefined, { numeric: true }));
}

// added / removed when the whole object appears or disappears, else modified.
function objectKind(changes, key) {
  return changes.find((c) => c.path === key && c.kind !== "modified")?.kind ?? "modified";
}

// Every value path of the object in either revision, in the order the newer one lists them.
function objectRows(ctx, key) {
  const pick = (eq) => (eq ? ctx.valuesOf(eq).filter(({ path }) => ctx.objectKey(path) === key) : []);
  const after = new Map(pick(view.after).map(({ path, v }) => [path, v]));
  const before = new Map(pick(view.before).map(({ path, v }) => [path, v]));
  const paths = [...new Set([...after.keys(), ...before.keys()])];
  return paths
    .map((path) => ({ path, old: before.get(path), now: after.get(path) }))
    .filter(({ old, now }) => (old && old.value !== null) || (now && now.value !== null));
}

function diffText(change) {
  if (!change) return "";
  if (change.kind !== "modified") return change.kind;
  // The earlier revision only had a default (or nothing): the delta reports it as first stated.
  const old = change.old;
  if (!old || old.value === null || old.sources?.[0]?.method === "default") return "first stated";
  if (change.delta === null || change.delta === undefined) return "changed";
  const sign = change.delta > 0 ? "+" : "";
  return `${sign}${change.delta}${change.unit ? " " + change.unit : ""}`;
}

// ---------- 3D ----------
const cssColour = (name) => new THREE.Color(getComputedStyle(document.body).getPropertyValue(name).trim());

// Hide the normal scene and draw copies in a group of our own, so nothing of app.js's colouring
// (recolour, ghosts, outlines) has to know about this view.
function enterStage(ctx) {
  const { camera, controls, model, ghosts, canvas, scene } = ctx;
  const group = new THREE.Group();
  scene.add(group);
  // The canvas click of app.js would pick the hidden parts: swallow clicks while the view is open.
  // A click (not a drag) on the empty background goes back to every change, as it closes things in
  // the other tabs; one on the object itself keeps the view.
  let pressed = null;
  const press = (event) => (pressed = { x: event.clientX, y: event.clientY });
  const blockClick = (event) => {
    event.stopImmediatePropagation();
    if (!view || (pressed && Math.hypot(event.clientX - pressed.x, event.clientY - pressed.y) > CLICK_SLOP_PX)) return;
    const rect = canvas.getBoundingClientRect();
    const pointer = new THREE.Vector2(((event.clientX - rect.left) / rect.width) * 2 - 1, -((event.clientY - rect.top) / rect.height) * 2 + 1);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(pointer, camera);
    if (!ray.intersectObjects(stage.parts ?? []).length) close();
  };
  canvas.addEventListener("pointerdown", press, { capture: true });
  canvas.addEventListener("click", blockClick, { capture: true });
  // A redraw of the Delta tab (new revision, a review decision) drops the view: put the scene back.
  const observer = new MutationObserver(() => {
    if (document.getElementById("change-view")) return;
    view = null;
    closeLightbox();
    leaveStage(ctx);
  });
  observer.observe(ctx.container, { childList: true });
  stage = {
    group,
    press,
    blockClick,
    observer,
    saved: {
      position: camera.position.clone(),
      target: controls.target.clone(),
      near: camera.near,
      far: camera.far,
      model: model.visible,
      ghosts: ghosts.visible,
    },
  };
  model.visible = false;
  ghosts.visible = false;
}

function clearStage() {
  for (const mesh of stage.group.children) mesh.material.dispose(); // geometry is app.js's
  stage.group.clear();
  document.getElementById("cv-no-part")?.remove();
}

// Why the scene shows no single part, over the 3D, so an empty-looking scene does not read as a bug.
function showNoPartNote(ctx, key) {
  const label = ctx.escapeHtml(ctx.objectLabel(key));
  const note = document.createElement("div");
  note.id = "cv-no-part";
  note.className = "overlay";
  note.innerHTML = key.startsWith("nozzles.")
    ? `<b>${label}: ${ctx.escapeHtml(ctx.noPartReason(key))}</b>
       <div class="muted">There is no 3D part to show. Compare the values and the drawing on the left.</div>`
    : `<b>${label} has no 3D part</b>
       <div class="muted">The change applies to the whole equipment, shown in its colour. Compare the values and the drawing on the left.</div>`;
  ctx.canvas.parentElement.appendChild(note);
}

function leaveStage(ctx) {
  if (!stage) return;
  const { camera, controls, model, ghosts, canvas, scene } = ctx;
  clearStage();
  scene.remove(stage.group);
  canvas.removeEventListener("click", stage.blockClick, { capture: true });
  canvas.removeEventListener("pointerdown", stage.press, { capture: true });
  stage.observer.disconnect();
  const { saved } = stage;
  camera.position.copy(saved.position);
  controls.target.copy(saved.target);
  camera.near = saved.near;
  camera.far = saved.far;
  camera.updateProjectionMatrix();
  model.visible = saved.model;
  ghosts.visible = saved.ghosts;
  stage = null;
}

// The object in both revisions plus a faint outline of the rest; returns the object's copies.
// Values with no part of their own (design data, weights) colour the whole equipment instead.
function showObject(ctx, key, kind) {
  clearStage();
  const newer = ctx.state.rev === view.delta.to_revision;
  const [after, before] = newer ? [ctx.model, ctx.ghosts] : [ctx.ghosts, ctx.model];
  const colour = cssColour(KIND_VAR[kind]);
  const ofObject = (group) => group.children.filter((m) => ctx.partKey(m.userData) === key);
  const add = (source, material) => {
    const copy = new THREE.Mesh(source.geometry, material);
    stage.group.add(copy);
    return copy;
  };
  const solid = () => new THREE.MeshStandardMaterial({ color: colour, metalness: 0.25, roughness: 0.55, side: THREE.DoubleSide });
  const see = (opacity, tint) =>
    new THREE.MeshBasicMaterial({ color: tint, transparent: true, opacity, depthWrite: false, side: THREE.DoubleSide });
  const parts = [
    ...ofObject(after).map((m) => add(m, solid())),
    ...ofObject(before).map((m) => add(m, see(kind === "removed" ? REMOVED_OPACITY : OLD_OPACITY, colour))),
  ];
  const around = after.children.length ? after : before;
  const faded = cssColour("--faded");
  const wholeEquipment = !parts.length && !key.startsWith("nozzles.");
  for (const m of around.children) {
    if (ctx.partKey(m.userData) === key) continue;
    add(m, wholeEquipment ? solid() : see(CONTEXT_OPACITY, faded));
  }
  if (!parts.length) showNoPartNote(ctx, key);
  return parts;
}

// Turn and move the camera onto the meshes, keeping the direction it looks from.
function fly(ctx, meshes) {
  const { camera, controls } = ctx;
  const box = new THREE.Box3();
  for (const m of meshes) box.expandByObject(m);
  if (box.isEmpty()) return;
  const centre = box.getCenter(new THREE.Vector3());
  const distance = Math.max(box.getSize(new THREE.Vector3()).length() * ZOOM_SIZES, MIN_DISTANCE_MM);
  const direction = camera.position.clone().sub(controls.target).normalize();
  const to = centre.clone().addScaledVector(direction, distance);
  const from = { position: camera.position.clone(), target: controls.target.clone() };
  camera.near = distance / 100;
  camera.far = distance * 1000;
  camera.updateProjectionMatrix();
  const flight = ++flights; // a newer flight (fast ▶ ▶, or a reopened view) stops this one
  const start = performance.now();
  const step = (now) => {
    if (!stage || flights !== flight) return;
    const t = Math.min(1, (now - start) / FLY_MS);
    const eased = t * (2 - t);
    camera.position.lerpVectors(from.position, to, eased);
    controls.target.lerpVectors(from.target, centre, eased);
    if (t < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

// ---------- evidence: where each revision read the value ----------
// One revision's side: the value, where it was read and the crop of the drawing around it.
function evidenceSide(ctx, rev, value) {
  const e = ctx.escapeHtml;
  if (!value || value.value === null) return `<div class="cv-side"><b>${e(rev)}</b><div class="muted">not in this revision</div></div>`;
  const source = value.sources?.[0];
  const url = ctx.evidenceUrl(source);
  const raw = source?.raw_text ? ` “${e(source.raw_text)}”` : "";
  const crop = url
    ? `<img src="${url}" alt="${e(rev)} evidence" title="Click to enlarge">`
    : `<div class="muted">${source?.cell ? "Excel cell " + e(source.cell) : "no drawing region (" + e(source?.method ?? "no source") + ")"}</div>`;
  return `<div class="cv-side"><b>${e(rev)}</b>: ${e(ctx.plainValue(value))}
    <div class="src">${e(ctx.sourceText(source))}${raw}</div>${crop}</div>`;
}

function showRowEvidence(ctx, row) {
  ctx.container.querySelectorAll("#change-view tr.row").forEach((tr) => tr.classList.toggle("selected", tr.dataset.path === row.path));
  const box = ctx.container.querySelector(".cv-evidence");
  box.innerHTML = `<div class="cv-evidence-title">Where each revision read it · ${ctx.escapeHtml(ctx.valueName(row.path))}</div>
    ${evidenceSide(ctx, view.delta.from_revision, row.old)}${evidenceSide(ctx, view.delta.to_revision, row.now)}`;
  box.querySelectorAll("img").forEach((img) => img.addEventListener("click", () => openLightbox(box)));
}

// Both crops side by side at full size; any click or Esc closes it.
function openLightbox(box) {
  const shade = document.createElement("div");
  shade.className = "cv-lightbox";
  shade.innerHTML = `<div class="cv-lightbox-row">${[...box.querySelectorAll(".cv-side")].map((s) => `<div class="cv-side">${s.innerHTML}</div>`).join("")}</div>
    <div class="muted">Click anywhere or press Esc to close</div>`;
  shade.addEventListener("click", () => shade.remove());
  document.body.appendChild(shade);
}
const closeLightbox = () => {
  const shade = document.querySelector(".cv-lightbox");
  shade?.remove();
  return Boolean(shade);
};

function render() {
  const { ctx, delta, keys, index } = view;
  const key = keys[index];
  const changes = delta.changes.filter((c) => ctx.objectKey(c.path) === key);
  const kind = objectKind(changes, key);
  const whole = kind !== "modified"; // every row of an added / removed object changed
  const changeAt = (path) => changes.find((c) => c.path === path) ?? (whole ? changes[0] : null);
  const e = ctx.escapeHtml;
  const objectData = objectRows(ctx, key);
  const rows = objectData
    .map(({ path, old, now }) => {
      const change = changeAt(path);
      return `<tr class="row${change ? " changed" : ""}" data-path="${e(path)}">
        <td title="${e(path)}">${e(ctx.fieldLabel(path))}</td>
        <td class="num">${old && old.value !== null ? e(ctx.plainValue(old)) : "–"}</td>
        <td class="num">${now && now.value !== null ? e(ctx.plainValue(now)) : "–"}</td>
        <td class="num cv-diff">${e(diffText(change))}</td></tr>`;
    })
    .join("");
  ctx.container.innerHTML = `<div id="change-view">
    <div class="cv-nav">
      <button class="secondary" data-go="back">← All changes</button>
      <span class="spacer"></span>
      <button class="secondary" data-go="-1" ${index === 0 ? "disabled" : ""}>◀</button>
      <span class="cv-count">${index + 1} / ${keys.length}</span>
      <button class="secondary" data-go="1" ${index === keys.length - 1 ? "disabled" : ""}>▶</button>
    </div>
    <div class="cv-title"><h3>${e(ctx.objectLabel(key))}</h3>
      <span class="cv-kind" style="background:var(${KIND_VAR[kind]})">${kind}</span>
      <span class="muted">${changes.length} change${changes.length === 1 ? "" : "s"}</span></div>
    <table><tr><th>Value</th><th>${e(delta.from_revision)}</th><th>${e(delta.to_revision)}</th><th>Change</th></tr>${rows}</table>
    <div class="cv-evidence"></div>
    <p class="muted cv-hint">Click a row to see where each revision read it · ◀ ▶ or the arrow keys move between changed objects · Esc or a click on the empty background goes back to all the changes</p>
  </div>`;
  ctx.container.querySelectorAll("[data-go]").forEach((btn) =>
    btn.addEventListener("click", () => (btn.dataset.go === "back" ? close() : go(Number(btn.dataset.go)))),
  );
  const byPath = new Map(objectData.map((row) => [row.path, row]));
  ctx.container.querySelectorAll("#change-view tr.row").forEach((tr) =>
    tr.addEventListener("click", () => showRowEvidence(ctx, byPath.get(tr.dataset.path))),
  );
  // Start on the first changed value (an added / removed object: its first row).
  const first = objectData.find((row) => changeAt(row.path)) ?? objectData[0];
  if (first) showRowEvidence(ctx, first);
  const parts = showObject(ctx, key, kind);
  stage.parts = parts;
  fly(ctx, parts.length ? parts : stage.group.children); // no 3D part: frame the whole equipment
}

function go(step) {
  const next = view.index + step;
  if (next < 0 || next >= view.keys.length) return;
  view.index = next;
  render();
}

function close() {
  const { ctx } = view;
  view = null;
  closeLightbox();
  leaveStage(ctx);
  ctx.onClose();
}

// Open on the object that holds `path`, a change of `delta`.
export async function openChangeView(ctx, delta, path) {
  const ticket = ++openings;
  const { tag, rev } = ctx.state;
  const load = (r) => ctx.api(`/api/${tag}/${r}/equipment`).then((res) => res.equipment).catch(() => null);
  const [before, after] = await Promise.all([load(delta.from_revision), load(delta.to_revision)]);
  // While loading, the user may click another card, pick another equipment or leave the Delta tab.
  const stale = ticket !== openings || ctx.state.tag !== tag || ctx.state.rev !== rev || !ctx.container.offsetParent;
  if (stale) return;
  const keys = changedObjects(ctx, delta);
  view = { ctx, delta, keys, index: Math.max(0, keys.indexOf(ctx.objectKey(path))), before, after };
  if (!stage) enterStage(ctx);
  document.getElementById("evidence")?.classList.add("hidden"); // the panel shows the crops now
  render();
}

// The view is open while its markup is on a visible Delta tab: a redraw of the tab closes it.
const isOpen = () => view && document.getElementById("change-view")?.offsetParent;

document.addEventListener("keydown", (event) => {
  if (!isOpen() || event.target.closest("input, textarea, select")) return;
  if (event.key === "Escape" && closeLightbox()) event.preventDefault();
  else if (document.querySelector(".cv-lightbox")) return;
  else if (event.key === "ArrowLeft") go(-1);
  else if (event.key === "ArrowRight") go(1);
  else if (event.key === "Escape") close();
  else return;
  event.preventDefault();
});

// Leaving the Delta tab closes the view, so the other tabs get the normal scene back.
document.addEventListener("click", (event) => {
  const tab = event.target.closest("nav button[data-tab]");
  if (view && tab && tab.dataset.tab !== "delta") close();
});
