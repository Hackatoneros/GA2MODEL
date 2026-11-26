// Change view on the Delta tab: one changed object at a time (a nozzle, the support...), with
// every value it has in both revisions side by side and the changed ones highlighted.
// app.js passes what it needs in `ctx`; this module keeps no state between openings.

const KIND_VAR = { added: "--added", modified: "--changed", removed: "--removed" };

let view = null; // { ctx, delta, keys, index, before, after }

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
  if (change.delta === null || change.delta === undefined) return "changed";
  const sign = change.delta > 0 ? "+" : "";
  return `${sign}${change.delta}${change.unit ? " " + change.unit : ""}`;
}

function render() {
  const { ctx, delta, keys, index } = view;
  const key = keys[index];
  const changes = delta.changes.filter((c) => ctx.objectKey(c.path) === key);
  const kind = objectKind(changes, key);
  const whole = kind !== "modified"; // every row of an added / removed object changed
  const changeAt = (path) => changes.find((c) => c.path === path) ?? (whole ? changes[0] : null);
  const e = ctx.escapeHtml;
  const rows = objectRows(ctx, key)
    .map(({ path, old, now }) => {
      const change = changeAt(path);
      return `<tr class="row${change ? " changed" : ""}" data-path="${e(path)}">
        <td>${e(path.slice(key.length + 1) || path)}</td>
        <td class="num">${old ? e(ctx.fmt(old)) : "–"}</td>
        <td class="num">${now ? e(ctx.fmt(now)) : "–"}</td>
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
      <span class="muted">${changes.length} change(s)</span></div>
    <table><tr><th>Field</th><th>${e(delta.from_revision)}</th><th>${e(delta.to_revision)}</th><th>Δ</th></tr>${rows}</table>
    <p class="muted cv-hint">◀ ▶ or the arrow keys move between changed objects · Esc goes back to the list</p>
  </div>`;
  ctx.container.querySelectorAll("[data-go]").forEach((btn) =>
    btn.addEventListener("click", () => (btn.dataset.go === "back" ? close() : go(Number(btn.dataset.go)))),
  );
  ctx.container.querySelectorAll("tr.changed").forEach((tr) =>
    tr.addEventListener("click", () => ctx.onShow(changeAt(tr.dataset.path))),
  );
  ctx.onShow(changes[0]);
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
  ctx.onClose();
}

// Open on the object that holds `path`, a change of `delta`.
export async function openChangeView(ctx, delta, path) {
  const load = (rev) => ctx.api(`/api/${ctx.state.tag}/${rev}/equipment`).then((r) => r.equipment).catch(() => null);
  const [before, after] = await Promise.all([load(delta.from_revision), load(delta.to_revision)]);
  const keys = changedObjects(ctx, delta);
  view = { ctx, delta, keys, index: Math.max(0, keys.indexOf(ctx.objectKey(path))), before, after };
  render();
}

// The view is open while its markup is on a visible Delta tab: a redraw of the tab closes it.
const isOpen = () => view && document.getElementById("change-view")?.offsetParent;

document.addEventListener("keydown", (event) => {
  if (!isOpen() || event.target.closest("input, textarea, select")) return;
  if (event.key === "ArrowLeft") go(-1);
  else if (event.key === "ArrowRight") go(1);
  else if (event.key === "Escape") close();
  else return;
  event.preventDefault();
});
