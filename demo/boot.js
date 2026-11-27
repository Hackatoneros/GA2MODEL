// First script of every demo page. Without the service worker in charge (first visit, or a
// hard reload) the api/ calls would reach the static host: start it on index.html first.
(() => {
  if (!navigator.serviceWorker?.controller) {
    const here = location.pathname.split("/").pop() + location.search + location.hash;
    location.replace(`index.html?next=${encodeURIComponent(here)}`);
    return;
  }
  const css = document.createElement("link");
  css.rel = "stylesheet";
  css.href = "demo.css";
  document.head.append(css);
  addEventListener("DOMContentLoaded", () => {
    const note = document.createElement("aside");
    note.className = "demo-note";
    note.innerHTML = `<b>Live demo</b>
      <span>Outputs precomputed by the pipeline with rules only (no AI model). Your decisions stay in this browser; a correction does not rebuild the 3D.</span>
      <a href="video.html" title="The demo video">Video</a>
      <button type="button" data-reset title="Forget every decision taken in this demo">Reset</button>
      <button type="button" data-close title="Hide" aria-label="Hide">×</button>`;
    note.querySelector("[data-reset]").addEventListener("click", async () => {
      await fetch("api/demo/reset", { method: "POST" });
      location.reload();
    });
    note.querySelector("[data-close]").addEventListener("click", () => note.remove());
    document.body.append(note);
  });
})();
