// Eval scoreboard: read the stored report and show the numbers the jury scores.
const $ = (id) => document.getElementById(id);
const esc = (t) => String(t).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
const pct = (v) => (v === null || v === undefined ? "—" : `${Math.round(v * 100)}%`);
const num = (v, digits = 2) => (v === null || v === undefined ? "—" : Number(v).toFixed(digits));

let report = null;
let tag = null;

async function api(path) {
  const res = await fetch(path);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

function kpi(label, value, cls = "") {
  return `<div class="kpi"><b class="${cls}">${value}</b><span>${esc(label)}</span></div>`;
}

function binsTable(calibration) {
  const rows = calibration.bins
    .map(
      (b) => `<tr><td>${esc(b.range)}</td><td class="num">${b.n}</td>
        <td class="num">${num(b.confidence)}</td><td class="num">${pct(b.accuracy)}</td></tr>`,
    )
    .join("");
  return `<table><thead><tr><th>confidence</th><th class="num">n</th><th class="num">mean conf</th>
    <th class="num">accuracy</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function methodTable(byMethod) {
  const rows = Object.entries(byMethod)
    .map(
      ([method, m]) => `<tr><td>${esc(method)}</td><td class="num">${m.n}</td>
        <td class="num">${pct(m.accuracy)}</td><td class="num">${num(m.mean_confidence)}</td></tr>`,
    )
    .join("");
  return `<table><thead><tr><th>method</th><th class="num">n</th><th class="num">accuracy</th>
    <th class="num">mean conf</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function listBlock(title, items, render) {
  if (!items || !items.length) return "";
  return `<details><summary>${esc(title)} (${items.length})</summary>
    <table>${items.map(render).join("")}</table></details>`;
}

function geometryBlock(geometry) {
  if (!geometry) return "";
  const vessel = geometry.vessel;
  const nozzles = geometry.nozzles;
  let html = `<h3>Geometry vs reference</h3><p class="muted">${esc(geometry.reference_kind || "")}</p>`;
  if (!vessel) {
    html += `<div class="kpis">
      ${kpi("height err", `${num(geometry.height_error_pct)}%`)}
      ${kpi("width err", `${num(geometry.width_error_pct)}%`)}
    </div><p class="muted">The reference models the steel structure, not the equipment: only the
      overall envelope can be compared.</p>`;
  }
  if (vessel) {
    html += `<div class="kpis">
      ${kpi("height err", `${num(vessel.height_error_pct)}%`)}
      ${kpi("diameter err", `${num(vessel.diameter_error_pct)}%`)}
      ${kpi("length err", `${num(vessel.length_error_pct)}%`)}
    </div>
    <table><thead><tr><th></th><th class="num">reference</th><th class="num">ours</th></tr></thead><tbody>
      <tr><td>height mm</td><td class="num">${num(vessel.reference.height, 1)}</td><td class="num">${num(vessel.ours.height, 1)}</td></tr>
      <tr><td>diameter mm</td><td class="num">${num(vessel.reference.diameter, 1)}</td><td class="num">${num(vessel.ours.diameter, 1)}</td></tr>
      <tr><td>length mm</td><td class="num">${num(vessel.reference.length, 1)}</td><td class="num">${num(vessel.ours.length, 1)}</td></tr>
    </tbody></table>`;
  }
  if (nozzles) {
    const err = nozzles.position_error_mm || {};
    html += `<div class="kpis">
      ${kpi("nozzles matched", `${nozzles.matched}/${nozzles.reference_flanges}`)}
      ${kpi("position median mm", num(err.median, 1))}
      ${kpi("position max mm", num(err.max, 1))}
      ${kpi("azimuth offset deg", num(nozzles.azimuth_offset_deg, 1))}
    </div>
    ${listBlock(
      "worst nozzles",
      nozzles.worst,
      (w) => `<tr><td>${esc(w.ours)}</td><td class="num">DN ${num(w.ref_dn, 0)}</td>
        <td class="num">z ${num(w.ref_elevation, 0)}</td><td class="num">Δz ${num(w.elevation_mm, 0)}</td>
        <td class="num">Δaz ${num(w.azimuth_mm, 0)}</td></tr>`,
    )}`;
  }
  return html;
}

function revisionCard(rev, entry) {
  if (!entry.accuracy && entry.accuracy !== 0) {
    return `<div class="card"><h2>${esc(rev)}</h2><p class="muted">no scored fields</p>
      ${geometryBlock(entry.geometry)}</div>`;
  }
  const cal = entry.calibration || {};
  return `<div class="card">
    <h2>${esc(rev)} <span class="muted">· ${entry.fields} fields</span></h2>
    <div class="kpis">
      ${kpi("accuracy", pct(entry.accuracy), entry.accuracy >= 0.9 ? "ok" : "warn")}
      ${kpi("coverage", pct(entry.coverage))}
      ${kpi("Brier", num(cal.brier, 4))}
      ${kpi("ECE", num(cal.ece, 4))}
      ${kpi("spurious", entry.spurious)}
    </div>
    ${binsTable(cal)}
    ${methodTable(entry.by_method || {})}
    ${listBlock("wrong", entry.wrong, (w) => `<tr><td><code>${esc(w.path)}</code></td>
      <td>${esc(w.found)}</td><td>${esc(w.expected)}</td><td class="num">${num(w.confidence)}</td></tr>`)}
    ${listBlock("missing", entry.missing, (p) => `<tr><td><code>${esc(p)}</code></td></tr>`)}
    ${geometryBlock(entry.geometry)}
  </div>`;
}

function deltaCard(key, value) {
  return `<div class="card">
    <h2>${esc(key.replace("delta_", "delta ").replace("_", " → "))}</h2>
    <div class="kpis">
      ${kpi("precision", pct(value.precision), value.precision >= 0.9 ? "ok" : "warn")}
      ${kpi("recall", pct(value.recall), value.recall >= 0.9 ? "ok" : "warn")}
      ${kpi("missed", value.missed.length)}
      ${kpi("spurious", value.spurious.length)}
    </div>
    ${listBlock("missed", value.missed, (p) => `<tr><td><code>${esc(p)}</code></td></tr>`)}
    ${listBlock("spurious", value.spurious, (p) => `<tr><td><code>${esc(p)}</code></td></tr>`)}
  </div>`;
}

function render() {
  const found = report.tags.find((t) => t.tag === tag) || report.tags[0];
  tag = found.tag;
  $("tags").innerHTML = report.tags
    .map((t) => `<button class="chip${t.tag === tag ? " active" : ""}" data-tag="${esc(t.tag)}">${esc(t.tag)}</button>`)
    .join("");
  $("tags").querySelectorAll(".chip").forEach((chip) =>
    chip.addEventListener("click", () => {
      tag = chip.dataset.tag;
      render();
    }),
  );
  const cards = Object.entries(found.revisions)
    .map(([rev, entry]) => revisionCard(rev, entry))
    .join("");
  const deltas = Object.entries(found)
    .filter(([key]) => key.startsWith("delta_"))
    .map(([key, value]) => deltaCard(key, value))
    .join("");
  $("tagbody").innerHTML =
    cards + deltas ||
    `<div class="card"><h2>${esc(tag)}</h2>
      <p class="muted">Nothing scored for this TAG: no hand-read answer key and no reference IFC,
      so the eval has no truth to compare against.</p></div>`;
}

function scored(t) {
  const entries = Object.values(t.revisions);
  if (entries.some((r) => r.accuracy !== undefined)) return 0; // attributes with an answer key
  if (entries.some((r) => r.geometry?.vessel)) return 1; // a real vessel to compare
  if (entries.some((r) => r.geometry)) return 2; // structure only
  return 3; // nothing scored
}

async function main() {
  try {
    report = await api("/api/score");
  } catch (err) {
    $("tagbody").innerHTML = `<p class="muted">${esc(err.message)}</p>`;
    return;
  }
  // The tags with something to show first: an empty TAG must never be the landing view.
  report.tags.sort((a, b) => scored(a) - scored(b) || a.tag.localeCompare(b.tag));
  $("source").textContent = `${report.source} · ${report.updated.replace("T", " ")}`;
  render();
}

main();
