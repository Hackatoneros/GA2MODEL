// Version history panel: diffy commits and, per commit, a git-style line diff of the JSON.
const KIND = { "+": "add", "-": "del", "@": "hunk", " ": "ctx" };
const panel = () => document.getElementById("tab-history");
const esc = (t) => String(t).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));

let history = null;
let view = "values";

async function api(path) {
  const res = await fetch(path);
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

function renderList(pick) {
  const list = history.commits
    .map((entry, i) => {
      const state = entry.revision ? history.revisions[entry.revision] : null;
      const badge = state && !state.clean ? ` <span class="badge DRAFT">dirty</span>` : "";
      const what = entry.kind === "delta" ? "delta" : entry.status || "";
      return `<button class="commit${i === pick ? " active" : ""}" data-i="${i}">
        <code>${esc(entry.commit)}</code>
        <span>${esc(commitLabel(entry))}</span>
        <span class="badge ${esc(what)}">${esc(what || "commit")}</span>
        <span class="muted">${esc(when(entry.timestamp))}${badge}</span>
      </button>`;
    })
    .join("");
  const states = Object.entries(history.revisions)
    .map(([rev, s]) => `${rev}: ${s.clean ? "clean" : "dirty"}`)
    .join(" · ");
  const tags = Object.entries(history.tags).map(([n, c]) => `${n} → ${c.slice(0, 12)}`).join(" · ");
  panel().innerHTML = `
    <div class="commits">${list || `<p class="muted">No commits yet: the pipeline commits each run.</p>`}</div>
    <div class="diffpanel" id="diffbody"></div>`;
  panel().querySelectorAll(".commit").forEach((el) =>
    el.addEventListener("click", () => select(Number(el.dataset.i))),
  );
  const foot = [`<p class="muted">${esc(states)}${tags ? ` · tags: ${esc(tags)}` : ""}</p>`];
  panel().querySelector(".commits").insertAdjacentHTML("beforeend", foot.join(""));
}

function renderDiff(entry, pair) {
  const body = document.getElementById("diffbody");
  if (!pair) {
    const why = history.commits.some((c) => c.commit === entry.parent)
      ? "re-run of the same revision: diffy keeps the hashes, not the old content"
      : "first commit of the tag: nothing before it to compare";
    body.innerHTML = `<p class="muted">${esc(commitLabel(entry))}: ${esc(why)}.</p>`;
    return;
  }
  const [old, now] = pair;
  body.innerHTML = `
    <div class="diffhead">
      <span class="muted">${esc(old)} → ${esc(now)}</span>
      <span class="views">
        <button data-view="values" class="${view === "values" ? "active" : ""}">values</button>
        <button data-view="file" class="${view === "file" ? "active" : ""}">raw file</button>
      </span>
    </div>
    <div id="difflines"><p class="muted">loading…</p></div>`;
  body.querySelectorAll(".views button").forEach((button) =>
    button.addEventListener("click", () => {
      view = button.dataset.view;
      renderDiff(entry, pair);
    }),
  );
  const query = `old=${encodeURIComponent(old)}&new=${encodeURIComponent(now)}&view=${view}`;
  api(`/api/${encodeURIComponent(history.tag)}/versioning/diff?${query}`)
    .then((diff) => {
      const lines = diff.lines
        .map((l) => `<div class="dline ${KIND[l.kind] || "ctx"}">${esc(l.text)}</div>`)
        .join("");
      document.getElementById("difflines").innerHTML = `
        <div class="diffhead">
          <strong>${esc(diff.file)}</strong>
          <span class="count add">+${diff.added}</span>
          <span class="count del">−${diff.removed}</span>
        </div>
        <div class="diff">${lines || `<div class="dline ctx">no line changed</div>`}</div>`;
    })
    .catch((err) => {
      document.getElementById("difflines").innerHTML = `<p class="muted">${esc(err.message)}</p>`;
    });
}

function select(i) {
  const entry = history.commits[i];
  panel().querySelectorAll(".commit").forEach((el) =>
    el.classList.toggle("active", Number(el.dataset.i) === i),
  );
  renderDiff(entry, pairOf(entry, history.commits));
}

async function load() {
  const tag = currentTag();
  if (!tag) return;
  try {
    history = await api(`/api/${encodeURIComponent(tag)}/versioning`);
  } catch (err) {
    panel().innerHTML = `<p class="muted">${esc(err.message)}</p>`;
    return;
  }
  const first = history.commits.findIndex((c) => pairOf(c, history.commits));
  const pick = first >= 0 ? first : 0;
  renderList(pick);
  if (history.commits.length) select(pick);
}

await waitTag();
await load();
document.getElementById("tag")?.addEventListener("change", load);
