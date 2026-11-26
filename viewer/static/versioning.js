// Version history panel: diffy commits, the artefacts each one indexed, a git-style line diff
// of the JSON and, per value, every candidate the extractor read for it (trace.jsonl).
const KIND = { "+": "add", "-": "del", "@": "hunk", " ": "ctx" };
const panel = () => document.getElementById("tab-history");
const esc = (t) => String(t).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));

let history = null;
let view = "values";
let diary = [];

// ---------- diary: what happened to this equipment, in words ----------
// Names come from app.js, so a value is called the same here as in Review ("Nozzle N1 · Angle").
const nameOf = (path) => window.ga2modelNames?.valueName(path) ?? path;
const objectOf = (path) => window.ga2modelNames?.objectName(path) ?? path;
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const clock = (iso) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const DOC_WORDS = { GAD: "GA drawing", HDM: "data sheet", VESOR: "vendor drawing", ESTRUCTURA: "structure drawing" };
const ACTION_WORDS = { approve: "Approved", correct: "Corrected", flag: "Flagged as wrong", unflag: "Flag removed", note: "Note added", undo: "Undone" };
const TONES = { approve: "ok", correct: "edit", flag: "bad", unflag: "ok", note: "note" };

// One line of the record: who did what to which item, with the value and the note when there is one.
function recordRow(event) {
  const row = { at: event.end, by: event.by || "—", rev: event.rev ?? "", value: "", note: event.comment ?? "", tone: "note", values: [] };
  if (event.kind === "run") {
    const docs = [...new Set(event.documents.map((d) => DOC_WORDS[d.split("_")[0]] ?? d))].join(", ");
    return { ...row, by: "System", action: event.revisions.length ? "Extracted" : "Compared", item: event.revisions.join(", ") || "revisions", value: docs, tone: "run" };
  }
  if (event.kind === "progress")
    return { ...row, action: "Progress saved", item: event.rev, value: `${event.approved} approved, ${event.corrected} corrected, ${event.flagged} flagged · ${event.left} left to check`, tone: "save" };
  if (event.kind === "signoff")
    return { ...row, action: "Signed off", item: event.rev, value: `${event.approved + event.rest} values approved${event.rest ? ` (${event.rest} read with high confidence, not checked one by one)` : ""}, ${event.corrected} corrected`, tone: "signed" };
  const n = event.values.length;
  const one = event.values[0];
  const objects = new Set(event.values.map((v) => objectOf(v.path))).size;
  const item = n === 1 ? nameOf(one.path) : objects === 1 ? `${plural(n, "value")} of ${objectOf(one.path)}` : `${plural(n, "value")} in ${plural(objects, "object")}`;
  return {
    ...row,
    action: event.signing ? "Approved at sign-off" : (ACTION_WORDS[event.action] ?? event.action),
    item,
    value: n !== 1 ? "" : event.action === "correct" ? (one.was === null || one.was === undefined ? String(one.value) : `${one.was} → ${one.value}`) : event.action === "undo" ? `the ${one.undid === "correct" ? "correction" : one.undid === "flag" ? "flag" : "approval"} was taken back` : "",
    note: n === 1 ? (one.note ?? "") : "",
    tone: TONES[event.action] ?? "note",
    values: event.values,
  };
}

function renderDiary() {
  const rows = diary
    .map((event, i) => {
      const r = recordRow(event);
      const list =
        r.values.length > 1
          ? `<details><summary>List them</summary>${r.values.map((v) => `<div class="diary-value" data-path="${esc(v.path)}">${esc(nameOf(v.path))}${v.note ? ` · ${esc(v.note)}` : ""}</div>`).join("")}</details>`
          : "";
      return `<tr class="record-row ${r.tone}"${r.values.length ? ` data-i="${i}" title="Click to see it in the 3D"` : ""}>
        <td class="num">${esc(clock(r.at))}</td><td>${esc(r.by)}</td><td><b>${esc(r.action)}</b></td>
        <td>${esc(r.item)}${r.rev && r.item !== r.rev ? ` <span class="muted">${esc(r.rev)}</span>` : ""}${r.value ? `<div>${esc(r.value)}</div>` : ""}${r.note ? `<div class="record-note">${esc(r.note)}</div>` : ""}${list}</td></tr>`;
    })
    .join("");
  return `<div class="diary"><div class="record-head"><b>Review record</b><span class="muted">every extraction, decision and sign-off of this equipment, newest first</span>
      <button class="secondary" id="recordCsv" title="Download the record as a CSV file">Download CSV</button></div>
    ${rows ? `<table class="record"><tr><th>Date</th><th>By</th><th>Action</th><th>Item</th></tr>${rows}</table>` : `<p class="muted">Nothing yet: what you confirm or correct will show up here.</p>`}</div>`;
}

// The record as a file to attach to the document: one line per value, so nothing is folded away.
function downloadCsv() {
  const cell = (t) => `"${String(t ?? "").replaceAll('"', '""')}"`;
  const lines = [["date", "by", "action", "revision", "item", "value", "note"]];
  for (const event of diary) {
    const r = recordRow(event);
    if (r.values.length > 1) for (const v of r.values) lines.push([r.at, r.by, r.action, r.rev, nameOf(v.path), v.value ?? "", v.note ?? ""]);
    else lines.push([r.at, r.by, r.action, r.rev, r.item, r.value, r.note]);
  }
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob(["\ufeff" + lines.map((l) => l.map(cell).join(",")).join("\r\n")], { type: "text/csv" }));
  link.download = `${history.tag}_review_record.csv`;
  link.click();
  URL.revokeObjectURL(link.href);
}

// The export menu in the header asks for the record even when the Record tab was never opened.
async function exportRecordCsv() {
  if (!diary.length) await load();
  downloadCsv();
}
window.addEventListener("ga2model:exportRecord", () => exportRecordCsv());

// A click on a decision shows its object in the 3D (app.js listens), in the revision it was taken in.
function wireDiary() {
  const show = (path, rev) => window.dispatchEvent(new CustomEvent("ga2model:show", { detail: { path, rev } }));
  panel().querySelector("#recordCsv")?.addEventListener("click", downloadCsv);
  panel().querySelectorAll(".record-row[data-i]").forEach((row) =>
    row.addEventListener("click", (e) => {
      if (e.target.closest("summary")) return;
      const event = diary[row.dataset.i];
      show(e.target.closest(".diary-value")?.dataset.path ?? event.values[0].path, event.rev);
    }),
  );
}

async function api(path) {
  const res = await fetch(path);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function post(path, payload) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

function currentTag() {
  return document.getElementById("tag")?.value || null;
}

// app.js fills the tag select after its first fetch: wait for that instead of polling.
function waitTag() {
  const select = document.getElementById("tag");
  if (!select) return Promise.resolve(null);
  if (select.value) return Promise.resolve(select.value);
  return new Promise((resolve) => {
    const observer = new MutationObserver(() => {
      if (select.value) {
        observer.disconnect();
        resolve(select.value);
      }
    });
    observer.observe(select, { childList: true, subtree: true });
    select.addEventListener(
      "change",
      () => {
        observer.disconnect();
        resolve(select.value);
      },
      { once: true },
    );
  });
}

function when(iso) {
  return (iso || "").replace("T", " ").replace("+00:00", " UTC").slice(0, 20);
}

// Which two revisions a commit compares: a delta names its pair; a revision commit compares
// with the revision its parent commit built. A re-run of the same revision has no old content
// left on disk (diffy keeps hashes), so it gets no diff.
function pairOf(entry, commits) {
  if (entry.kind === "delta") return [entry.from, entry.to];
  const parent = commits.find((c) => c.commit === entry.parent);
  if (!parent || !parent.revision || parent.revision === entry.revision) return null;
  return [parent.revision, entry.revision];
}

function commitLabel(entry) {
  if (entry.kind === "delta") return `${entry.from} → ${entry.to}`;
  return entry.revision;
}

function tagsOf(commit) {
  return Object.entries(history.tags)
    .filter(([, sha]) => sha === commit)
    .map(([name]) => name);
}

function renderList(pick) {
  const list = history.commits
    .map((entry, i) => {
      const state = entry.revision ? history.revisions[entry.revision] : null;
      const dirty = state && !state.clean ? ` <span class="badge DRAFT">dirty</span>` : "";
      const what = entry.kind === "delta" ? "delta" : entry.status || "commit";
      const names = tagsOf(entry.commit);
      const tagged = names.includes("approved")
        ? `<button class="tagbtn tagged" data-commit="${esc(entry.commit)}">✓ approved</button>`
        : entry.status === "DRAFT"
          ? "" // a draft cannot be tagged approved (the server refuses it too)
          : `<button class="tagbtn" data-commit="${esc(entry.commit)}">tag approved</button>`;
      return `<div class="commit${i === pick ? " active" : ""}" data-i="${i}" role="button" tabindex="0">
        <code>${esc(entry.commit)}</code>
        <span>${esc(commitLabel(entry))}</span>
        <span class="badge ${esc(what)}">${esc(what)}</span>
        <span class="muted">${esc(when(entry.timestamp))}${dirty} ${tagged}</span>
      </div>`;
    })
    .join("");
  const states = Object.entries(history.revisions)
    .map(([rev, s]) => `${rev}: ${s.clean ? "clean" : "dirty"}`)
    .join(" · ");
  // The diary is what people read; the versions, their files and the line-by-line comparison stay
  // one click away, and take the whole width when opened.
  const techOpen = panel().querySelector(".techlog")?.open ? " open" : "";
  panel().innerHTML = `${renderDiary()}
    <details class="techlog"${techOpen}><summary>Version files: saved versions, files to download and line-by-line comparison</summary>
    <div id="techlog"><div class="commits">${list || `<p class="muted">No commits yet: the pipeline commits each run.</p>`}
      <p class="muted">${esc(states)}</p></div>
    <div class="diffpanel" id="diffbody"></div></div></details>`;
  wireDiary();
  panel().querySelectorAll(".commit").forEach((element) => {
    element.addEventListener("click", () => select(Number(element.dataset.i)));
    element.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") select(Number(element.dataset.i));
    });
  });
  panel().querySelectorAll(".tagbtn").forEach((button) =>
    button.addEventListener("click", async (event) => {
      event.stopPropagation();
      button.disabled = true;
      try {
        await post(`/api/${encodeURIComponent(history.tag)}/versioning/tag`, {
          name: "approved",
          commit: button.dataset.commit,
        });
        await load(history.commits.findIndex((c) => c.commit === button.dataset.commit));
      } catch (err) {
        button.title = err.message;
        button.disabled = false;
      }
    }),
  );
}

function renderFiles(entry) {
  const files = entry.artefacts || [];
  if (!files.length) return "";
  const rows = files
    .map((file) => {
      const size = file.size === null ? "—" : `${(file.size / 1024).toFixed(1)} KB`;
      const url = `/api/${encodeURIComponent(history.tag)}/download?path=${encodeURIComponent(file.path)}`;
      const name = file.exists
        ? `<a href="${url}" download>${esc(file.name)}</a>`
        : `<span class="muted">${esc(file.name)}</span>`;
      return `<tr><td>${name}</td><td class="num">${size}</td>
        <td><code class="muted">${esc(file.sha256.slice(0, 10))}</code></td></tr>`;
    })
    .join("");
  return `<details class="files"><summary>${files.length} file(s)</summary>
    <table><tbody>${rows}</tbody></table></details>`;
}

function diffHead(diff, old, now) {
  return `<div class="diffhead">
    <strong>${esc(diff.file)}</strong>
    <span class="count add">+${diff.added}</span>
    <span class="count del">−${diff.removed}</span>
    <span class="muted">${esc(old)} → ${esc(now)}</span>
  </div>`;
}

function renderDiff(entry, pair) {
  const box = document.getElementById("diffview");
  if (!pair) {
    const why = history.commits.some((c) => c.commit === entry.parent)
      ? "re-run of the same revision: diffy keeps the hashes, not the old content"
      : "first commit of the tag: nothing before it to compare";
    box.innerHTML = `<p class="muted">${esc(commitLabel(entry))}: ${esc(why)}.</p>`;
    return;
  }
  const [old, now] = pair;
  box.innerHTML = `
    <div class="diffhead">
      <span class="muted">${esc(old)} → ${esc(now)}</span>
      <span class="views">
        <button data-view="values" class="${view === "values" ? "active" : ""}">values</button>
        <button data-view="file" class="${view === "file" ? "active" : ""}">raw file</button>
      </span>
    </div>
    <div id="difflines"><p class="muted">loading…</p></div>`;
  box.querySelectorAll(".views button").forEach((button) =>
    button.addEventListener("click", () => {
      view = button.dataset.view;
      renderDiff(entry, pair);
    }),
  );
  const query = `old=${encodeURIComponent(old)}&new=${encodeURIComponent(now)}&view=${view}`;
  api(`/api/${encodeURIComponent(history.tag)}/versioning/diff?${query}`)
    .then((diff) => {
      const lines = diff.lines
        .map((line) => {
          const path = diff.view === "values" ? line.text.slice(1).split(" = ")[0].trim() : "";
          const clickable = path && !path.startsWith("@") ? " clickable" : "";
          const data = path && !path.startsWith("@") ? ` data-path="${esc(path)}"` : "";
          return `<div class="dline ${KIND[line.kind] || "ctx"}${clickable}"${data}>${esc(line.text)}</div>`;
        })
        .join("");
      document.getElementById("difflines").innerHTML = `${diffHead(diff, old, now)}
        <div class="diff">${lines || `<div class="dline ctx">no line changed</div>`}</div>`;
      document.querySelectorAll("#difflines .dline.clickable").forEach((el) =>
        el.addEventListener("click", () => showTrace(el.dataset.path, now)),
      );
    })
    .catch((err) => {
      document.getElementById("difflines").innerHTML = `<p class="muted">${esc(err.message)}</p>`;
    });
}

function renderTrace(record) {
  const unit = record.unit ? ` ${record.unit}` : "";
  const checks = (record.checks || []).map((check) => `<li>${esc(check)}</li>`).join("");
  const clusters = (record.clusters || [])
    .map((cluster) => {
      const readings = (cluster.readings || [])
        .map(
          (reading) => `<tr>
            <td>${esc(reading.document)}</td>
            <td>${reading.page ? `p${reading.page}` : esc(reading.origin || "")}</td>
            <td class="num">${esc(String(reading.score))}</td>
            <td><code>${esc(reading.raw_text || "")}</code></td>
          </tr>`,
        )
        .join("");
      return `<div class="cluster">
        <div><b>${esc(String(cluster.value))}${esc(cluster.unit || "")}</b>
          <span class="muted">strength ${esc(String(cluster.strength))} · ${esc(cluster.reason || "")}</span></div>
        <table><tbody>${readings}</tbody></table>
      </div>`;
    })
    .join("");
  return `<div class="tracehead">
      <strong>${esc(record.path)}</strong>
      <span class="muted">${esc(record.rev)} · chosen ${esc(String(record.value))}${esc(unit)}
        · confidence ${esc(String(record.confidence))} · ${esc(record.method || "")}</span>
      <button class="close">close</button>
    </div>
    ${checks ? `<ul class="checks">${checks}</ul>` : ""}
    ${clusters || `<p class="muted">no candidates recorded</p>`}`;
}

async function showTrace(path, rev) {
  const box = document.getElementById("traceview");
  box.innerHTML = `<p class="muted">reading ${esc(path)}…</p>`;
  try {
    const record = await api(
      `/api/${encodeURIComponent(history.tag)}/${encodeURIComponent(rev)}/trace?path=${encodeURIComponent(path)}`,
    );
    box.innerHTML = renderTrace(record);
    box.querySelector(".close").addEventListener("click", () => {
      box.innerHTML = "";
    });
  } catch (err) {
    box.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
}

function select(i) {
  const entry = history.commits[i];
  panel().querySelectorAll(".commit").forEach((el) =>
    el.classList.toggle("active", Number(el.dataset.i) === i),
  );
  document.getElementById("diffbody").innerHTML = `
    <div id="artefacts">${renderFiles(entry)}</div>
    <div id="diffview"></div>
    <div id="traceview"></div>`;
  renderDiff(entry, pairOf(entry, history.commits));
}

async function load(keepIndex = null) {
  const tag = currentTag();
  if (!tag) return;
  try {
    [history, diary] = await Promise.all([api(`/api/${encodeURIComponent(tag)}/versioning`), api(`/api/${encodeURIComponent(tag)}/activity`)]);
  } catch (err) {
    panel().innerHTML = `<p class="muted">${esc(err.message)}</p>`;
    return;
  }
  const first = history.commits.findIndex((c) => pairOf(c, history.commits));
  const pick = Number.isInteger(keepIndex) && keepIndex >= 0 ? keepIndex : first >= 0 ? first : 0;
  renderList(pick);
  if (history.commits.length) select(pick);
}

await waitTag();
await load();
// app.js says when an equipment was loaded or a decision was saved: the diary follows.
window.addEventListener("ga2model:changed", () => load());
