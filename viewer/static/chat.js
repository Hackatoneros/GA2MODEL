// Engineer chat: explain by text or voice what is wrong, look at the preview, confirm or discard.
// The confirmation is never left to the model: the tick button, or saying / typing exactly
// "confirmado", calls the confirm endpoint directly.

const $ = (id) => document.getElementById(id);
const escapeHtml = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const CONFIRM_WORDS = ["confirmado", "confirmar", "confirmo", "confirmed", "confirm"];

const chat = { session: null, busy: false };

// The chat lives in the 3D view: an icon in the corner opens a drawer over the model, so asking the
// assistant never takes width away from the 3D.
const view = document.getElementById("view");
// The button sits in the bottom-right dock, next to the scale, so the two never overlap.
document.getElementById("viewDock").insertAdjacentHTML(
  "beforeend",
  `<button id="chatOpen" class="chat-fab" aria-expanded="false" aria-controls="chatPanel" title="Chat: say what is wrong with the model and see a preview before anything is saved">
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 5.5h16v10.5H9.5L4 20V5.5z"/><path d="M8 10h8"/></svg>
    <span class="sr-only">Chat</span>
  </button>`,
);
view.insertAdjacentHTML(
  "beforeend",
  `<aside id="chatPanel" class="chat-panel hidden" aria-label="Chat with the assistant">
    <header><strong>Fix the model by chat</strong><button id="chatClose" title="Close">×</button></header>
    <div id="chatLog" class="chat-log"><p class="muted">Say what is wrong in the model or the data, in your own words. You get a preview first: nothing is saved until you press Confirm.</p></div>
    <div id="chatPending" class="chat-pending hidden"></div>
    <div class="chat-actions">
      <button id="chatConfirm" class="ok" disabled title="Save the previewed changes">✓ Confirm</button>
      <button id="chatDiscard" disabled title="Drop the preview: nothing is saved">✗ Discard</button>
    </div>
    <form id="chatForm" class="chat-form">
      <textarea id="chatInput" rows="2" placeholder="e.g. nozzle N1 is at 203°, not 0°"></textarea>
      <button type="button" id="chatMic" title="Speak (Spanish)">🎤</button>
      <button type="submit" id="chatSend">Send</button>
    </form>
  </aside>`,
);

const where = () => `/api/${$("tag").value}/${$("rev").value}`;

function say(role, text) {
  $("chatLog").insertAdjacentHTML("beforeend", `<div class="chat-msg ${role}">${escapeHtml(text)}</div>`);
  $("chatLog").scrollTop = $("chatLog").scrollHeight;
}

function showState(state) {
  chat.session = state.status === "open" ? state.session : null;
  const pending = state.pending || [];
  $("chatPending").innerHTML = pending.length
    ? `<strong>Pendiente de confirmar</strong><ul>${pending
        .map((p) => `<li><span class="kind">${p.kind}</span> ${escapeHtml(p.directive ? `${p.directive.op} ${p.directive.path}` : p.wiki ? `${p.wiki.type} ${p.wiki.key}` : "")}<div class="muted">${escapeHtml(p.explanation)}</div></li>`)
        .join("")}</ul>`
    : "";
  $("chatPending").classList.toggle("hidden", !pending.length);
  $("chatConfirm").disabled = !(chat.session && pending.length);
  $("chatDiscard").disabled = !chat.session;
  window.dispatchEvent(new CustomEvent("ga2model:preview", { detail: { session: pending.length ? chat.session : null } }));
}

async function post(path, body) {
  const response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

// Confirming republishes the JSON, the IFC and the delta (a few seconds): one request only.
async function confirmChanges() {
  if (!chat.session || chat.busy) return;
  chat.busy = true;
  $("chatConfirm").disabled = $("chatDiscard").disabled = $("chatSend").disabled = true;
  say("agent pending", "Guardando…");
  try {
    const state = await post(`${where()}/chat/${chat.session}/confirm`);
    say("agent", [state.reply, ...(state.result || [])].join("\n"));
    chat.session = null;
    showState({ status: "confirmed", pending: [] });
    window.dispatchEvent(new CustomEvent("ga2model:reload"));
  } finally {
    $("chatLog").querySelector(".chat-msg.pending")?.remove();
    chat.busy = false;
    $("chatSend").disabled = false;
  }
}

async function send(text) {
  text = text.trim();
  if (!text || chat.busy) return;
  say("engineer", text);
  if (CONFIRM_WORDS.includes(text.toLowerCase().replace(/[.!]/g, ""))) return confirmChanges();
  chat.busy = true;
  $("chatSend").disabled = true;
  say("agent pending", "Thinking…");
  try {
    const state = await post(`${where()}/chat`, { text, session: chat.session });
    $("chatLog").querySelector(".chat-msg.pending")?.remove();
    say("agent", state.reply);
    showState(state);
  } catch (err) {
    $("chatLog").querySelector(".chat-msg.pending")?.remove();
    say("agent error", `Error: ${err.message}`);
  } finally {
    chat.busy = false;
    $("chatSend").disabled = false;
  }
}

$("chatOpen").addEventListener("click", () => {
  const open = $("chatPanel").classList.toggle("hidden");
  $("chatOpen").classList.toggle("active", !open);
  $("chatOpen").setAttribute("aria-expanded", String(!open));
});
$("chatClose").addEventListener("click", () => {
  $("chatPanel").classList.add("hidden");
  $("chatOpen").classList.remove("active");
  $("chatOpen").setAttribute("aria-expanded", "false");
});
$("chatForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("chatInput").value;
  $("chatInput").value = "";
  send(text);
});
$("chatInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    $("chatForm").requestSubmit();
  }
});
$("chatConfirm").addEventListener("click", () => confirmChanges().catch((err) => say("agent error", err.message)));
$("chatDiscard").addEventListener("click", async () => {
  if (!chat.session) return;
  const state = await post(`${where()}/chat/${chat.session}/discard`);
  say("agent", state.reply);
  showState(state);
});

// A new equipment or revision starts a new conversation.
for (const id of ["tag", "rev"]) {
  $(id).addEventListener("change", () => {
    chat.session = null;
    $("chatLog").innerHTML = "";
    showState({ status: "open", pending: [] });
  });
}

// Voice: the browser's speech recognition (Chrome, Edge) turns speech into the message text.
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
if (!Recognition) {
  $("chatMic").disabled = true;
  $("chatMic").title = "Este navegador no reconoce voz";
} else {
  const recognition = new Recognition();
  recognition.lang = "es-ES";
  recognition.interimResults = false;
  recognition.onresult = (e) => send(e.results[0][0].transcript);
  recognition.onend = () => $("chatMic").classList.remove("listening");
  $("chatMic").addEventListener("click", () => {
    $("chatMic").classList.add("listening");
    recognition.start();
  });
}
