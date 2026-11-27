"""Static demo of the viewer: no backend, outputs precomputed by the pipeline.

    uv run python demo/build.py --source tr            # every TR equipment -> outputs/demo/tr/site
    uv run python demo/build.py --source synthetic     # SYNTH-V101 -> outputs/demo/synthetic/site
    uv run python demo/build.py --source tr --serve    # build, then open http://localhost:8002

1. `tr`: runs the pipeline on every TAG of the dataset (data/tr, published openly by TR), reusing
   the model answers cached in outputs/cache so the agents' work comes back without the network.
   `synthetic`: writes the synthetic vessel SYNTH-V101 (eval/synthetic.py) and runs the pipeline
   on it with the rules reader and no critic: no model, no network, no TR data.
2. Calls the viewer's own API functions and saves every answer the viewer can ask for
   (equipment, meshes, deltas, drawings, evidence crops, traces, record) under `site/api/`.
3. Copies `viewer/static` with its absolute URLs made relative, so the site works under any
   path (GitHub Pages serves it under /<repo>/).
4. `sw.js` (a service worker) answers the viewer's `api/...` calls from those files and runs the
   review in the browser: approve, correct, mark, undo, validate, save progress and sign.
   Decisions stay in the visitor's browser. A correction does not rebuild the 3D or the IFC.
5. `--video FILE`: the demo video, at 720p, on its own page (video.html).
6. `synthetic` only: refuses to finish if any file of the site names a TR equipment.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # run as a script: ga2model and viewer live in the repo root
DEMO = Path(__file__).resolve().parent
TAG = "SYNTH-V101"
DEFAULT_OUT = ROOT / "outputs" / "demo"
TR_DATA = ROOT / "data" / "tr"
# Model answers of earlier runs (critic agents, vision reader), wherever they were written.
CACHES = (ROOT / "outputs" / "cache", ROOT / "outputs" / "tr" / "cache")
PORT = 8002
# encodeURIComponent leaves these unescaped: sw.js builds the same keys from the request URL.
URI_SAFE = "-_.!~*'()"
# Tags and names of the TR dataset: none of them may reach a public page.
CONFIDENTIAL = re.compile(
    r"(?:BF-C|BW-C|BP-T|BU-V)-\d+|62T02|80V01|81V01|BOMBA-GA|COMPRESOR-GA|Dataset-tecnicasreunidas",
    re.IGNORECASE,
)
TEXT_EXT = {".html", ".js", ".css", ".json", ".md", ".ifc", ".txt", ".csv"}
# Not shipped: the chat needs a language model, the score page shows the TR eval.
DROPPED = {"chat.js", "chat.css", "score.html", "score.js", "score.css"}


def js_number(x: float | int) -> str:
    """A number as JavaScript prints it in `bbox.join(",")`: 928 for 928.0."""
    x = float(x)
    return str(int(x)) if x.is_integer() else repr(x)


def key(path: str, query: dict | None = None) -> str:
    if not query:
        return path
    pairs = sorted((k, str(v)) for k, v in query.items())
    return path + "?" + "&".join(f"{k}={quote(v, safe=URI_SAFE)}" for k, v in pairs)


class Snapshot:
    """Every API answer of the demo, by request key, as files under site/api/f/."""

    def __init__(self, site: Path) -> None:
        self.site = site
        self.files: dict[str, str] = {}
        (site / "api" / "f").mkdir(parents=True)

    def put(self, path: str, body: bytes | dict | list, ext: str, query: dict | None = None):
        name = f"api/f/{len(self.files):04d}.{ext}"
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        (self.site / name).write_bytes(data)
        self.files[key(path, query)] = name

    def save_index(self, config: dict) -> None:
        index = {"files": self.files, **config}
        (self.site / "api" / "index.json").write_text(json.dumps(index), encoding="utf-8")


def folders(work: Path, data: Path) -> dict[str, str]:
    """Where the pipeline and the viewer read and write: outputs in the build's own folder."""
    outputs = work / "outputs"
    return {
        "GA2MODEL_DATA": str(data),
        "GA2MODEL_OUTPUTS": str(outputs),
        "GA2MODEL_MEMORY": str(outputs / "memory"),
    }


def run_pipeline(work: Path, data: Path, synthetic: bool) -> None:
    env = {**os.environ, **folders(work, data), "PYTHONUTF8": "1"}
    python = [sys.executable, "-m"]
    if synthetic:
        subprocess.run([*python, "eval.synthetic"], cwd=ROOT, env=env, check=True)
        target = ["--tag", TAG, "--reader", "rules", "--critic", "off"]
    else:
        for cache in CACHES:
            if cache.is_dir():
                shutil.copytree(cache, work / "outputs" / "cache", dirs_exist_ok=True)
        target = ["--all"]
    pipeline = ["ga2model.pipeline", *target, "--data", str(data), "--out", str(work / "outputs")]
    subprocess.run([*python, *pipeline], cwd=ROOT, env=env, check=True)


def traces(file: Path) -> dict[str, dict]:
    """The trace of each value of a revision, read once: the first record of each path wins,
    as in viewer/insight_api.py."""
    found: dict[str, dict] = {}
    for line in file.read_text(encoding="utf-8").splitlines():
        if line and (record := json.loads(line)).get("path") not in found:
            found[record["path"]] = record
    return found


def _sources(node) -> set[tuple[str, int, tuple]]:
    """Every (document, page, bbox) in a JSON tree: the evidence crops the viewer may show."""
    found: set[tuple[str, int, tuple]] = set()
    if isinstance(node, dict):
        bbox, page, doc = node.get("bbox"), node.get("page"), node.get("document")
        if doc and page and isinstance(bbox, list | tuple) and len(bbox) == 4:
            found.add((doc, int(page), tuple(bbox)))
        for child in node.values():
            found |= _sources(child)
    elif isinstance(node, list):
        for child in node:
            found |= _sources(child)
    return found


def snapshot_api(site: Path, work: Path, data: Path) -> None:
    os.environ.update(folders(work, data))  # the viewer reads its folders when it is imported
    from fastapi import HTTPException

    from ga2model.config import REVIEW_THRESHOLD
    from ga2model.review import PACKAGE_REQUIRED, REQUIRED
    from ga2model.schema.models import MECHANICAL_TYPES
    from viewer import app as viewer
    from viewer import home_api, versioning_api

    snap = Snapshot(site)
    tags = viewer.tags()
    snap.put("api/tags", tags, "json")
    snap.put("api/home/status", home_api.status(), "json")
    revisions = {t["tag"]: t["revisions"] for t in tags}
    for tag, revs in revisions.items():
        print(f"  {tag}: {', '.join(revs)}", flush=True)
        tag_dir = work / "outputs" / tag
        deltas = viewer.deltas(tag)
        snap.put(f"api/{tag}/deltas", deltas, "json")
        trees: list = [deltas]
        history = versioning_api.history(tag)
        snap.put(f"api/{tag}/versioning", history, "json")
        snap.put(f"api/{tag}/activity", versioning_api.activity(tag), "json")
        for entry in history["commits"]:
            for artefact in entry.get("artefacts", []):
                file = tag_dir / artefact["path"]
                if file.is_file():
                    query = {"path": artefact["path"]}
                    snap.put(f"api/{tag}/download", file.read_bytes(), file.suffix[1:], query)
        for old, new in zip(revs, revs[1:], strict=False):
            for view in ("values", "file"):
                diff = versioning_api.line_diff(tag, old, new, view=view)
                query = {"old": old, "new": new, "view": view}
                snap.put(f"api/{tag}/versioning/diff", diff, "json", query)
        for rev in revs:
            base = f"api/{tag}/{rev}"
            answer = viewer.equipment(tag, rev)
            snap.put(f"{base}/equipment", answer, "json")
            trees.append(answer)
            snap.put(f"{base}/meshes", viewer.meshes(tag, rev), "json")
            if (ifc := tag_dir / rev / "model.ifc").is_file():
                snap.put(f"{base}/model.ifc", ifc.read_bytes(), "ifc")
            if (trace_file := tag_dir / rev / "trace.jsonl").is_file():
                for path, record in traces(trace_file).items():
                    trace = {"tag": tag, "rev": rev, **record}
                    snap.put(f"{base}/trace", trace, "json", {"path": path})
        for doc, page, bbox in sorted(_sources(trees)):
            try:
                crop = viewer.evidence(tag, doc, page, ",".join(map(str, bbox))).body
                page_query = {"tag": tag, "doc": doc, "page": page}
                query = {**page_query, "bbox": ",".join(map(js_number, bbox))}
                snap.put("api/evidence", crop, "png", query)
                if key("api/drawing", page_query) not in snap.files:
                    drawing = viewer.drawing(tag, doc, page).body
                    snap.put("api/drawing", drawing, "png", page_query)
            except HTTPException:
                continue  # "(engineer)" and other sources with no document behind them
    snap.save_index(
        {
            "revisions": revisions,
            "threshold": REVIEW_THRESHOLD,
            "required": REQUIRED,
            "package_required": PACKAGE_REQUIRED,
            "mechanical_types": list(MECHANICAL_TYPES),
            "number_fields": sorted(viewer.NUMBER_FIELDS),
            "signed_fields": sorted(viewer.SIGNED_FIELDS),
            "angle_fields": sorted(viewer.ANGLE_FIELDS),
        }
    )
    print(f"api: {len(snap.files)} answers saved")


# Absolute URLs of the viewer, made relative to the site (or to the file, inside static/).
HTML_REWRITES = [
    ('"/static/', '"./static/'),  # ./ : an import map takes no bare paths
    ('location.replace("/home")', 'location.replace("home.html")'),
    ('href="/home"', 'href="home.html"'),
]
CSS_REWRITES = [('url("/static/', 'url("'), ("url('/static/", "url('"), ("url(/static/", "url(")]
JS_REWRITES = [
    ('"/static/', '"./'),
    ("`/api/", "`api/"),
    ('"/api/', '"api/'),
    ("`/#tag=", "`viewer.html#tag="),
]
BOOT = '<script src="boot.js"></script>'


def copy_viewer(site: Path) -> None:
    static = ROOT / "viewer" / "static"
    shutil.copytree(static, site / "static", ignore=shutil.ignore_patterns(*DROPPED, "*.html"))
    for file in (site / "static").rglob("*"):
        rules = {".css": CSS_REWRITES, ".js": JS_REWRITES}.get(file.suffix)
        if rules and "vendor" not in file.parts:
            text = file.read_text(encoding="utf-8")
            for old, new in rules:
                text = text.replace(old, new)
            # Examples in the code's comments name TR equipment: the demo names its own.
            text = CONFIDENTIAL.sub(TAG, text) if file.suffix == ".js" else text
            file.write_text(text, encoding="utf-8")
    for source, target in (("index.html", "viewer.html"), ("home.html", "home.html")):
        text = (static / source).read_text(encoding="utf-8")
        for old, new in HTML_REWRITES:
            text = text.replace(old, new)
        text = re.sub(r'\s*<(link|script)[^>]*chat\.(css|js)"[^>]*>(</script>)?', "", text)
        # boot.js first: a page not yet served by the worker goes through index.html.
        text = text.replace("<head>", f"<head>\n  {BOOT}", 1)
        (site / target).write_text(text, encoding="utf-8")
    for name in ("index.html", "boot.js", "sw.js", "demo.css"):
        shutil.copy(DEMO / name, site / name)
    (site / ".nojekyll").write_text("", encoding="utf-8")  # serve files as they are


def add_video(site: Path, source: Path) -> None:
    """The demo video at 720p, small enough to serve whole, and the page that plays it."""
    folder = site / "video"
    folder.mkdir()
    mp4, poster = folder / "ga2model-demo.mp4", folder / "poster.jpg"
    encode = ["-vf", "scale=1280:-2", "-c:v", "libx264", "-preset", "slow", "-crf", "28"]
    encode += ["-pix_fmt", "yuv420p", "-movflags", "+faststart", "-c:a", "aac", "-b:a", "96k"]
    ffmpeg = ["ffmpeg", "-y", "-v", "error"]
    subprocess.run([*ffmpeg, "-i", str(source), *encode, str(mp4)], check=True)
    subprocess.run([*ffmpeg, "-ss", "2", "-i", str(mp4), "-frames:v", "1", str(poster)], check=True)
    shutil.copy(DEMO / "video.html", site / "video.html")
    print(f"video: {mp4.stat().st_size / 1e6:.1f} MB")


def check_confidential(site: Path) -> None:
    hits = [
        f"{file.relative_to(site)}: {match.group(0)}"
        for file in site.rglob("*")
        if file.suffix in TEXT_EXT and "vendor" not in file.parts
        for match in [CONFIDENTIAL.search(file.read_text(encoding="utf-8", errors="ignore"))]
        if match
    ]
    if hits:
        raise SystemExit("TR data in the demo, not published:\n  " + "\n  ".join(hits))
    print("check: no TR equipment named in the site")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", choices=("tr", "synthetic"), default="synthetic")
    parser.add_argument("--data", type=Path, default=TR_DATA, help="the TR dataset (--source tr)")
    parser.add_argument("--out", type=Path, help=f"default: {DEFAULT_OUT}/<source>")
    parser.add_argument("--video", type=Path, help="the demo video (any format ffmpeg reads)")
    parser.add_argument("--serve", action="store_true", help=f"serve the site on :{PORT}")
    args = parser.parse_args()
    synthetic = args.source == "synthetic"
    out = (args.out or DEFAULT_OUT / args.source).resolve()
    work, site = out / "work", out / "site"
    data = work / "data" if synthetic else args.data.resolve()
    shutil.rmtree(out, ignore_errors=True)
    site.mkdir(parents=True)
    run_pipeline(work, data, synthetic)
    snapshot_api(site, work, data)
    copy_viewer(site)
    if args.video:
        add_video(site, args.video.resolve())
    if synthetic:
        check_confidential(site)
    size = sum(f.stat().st_size for f in site.rglob("*") if f.is_file()) / 1e6
    print(f"site: {site} ({size:.1f} MB)")
    if args.serve:
        print(f"serving on http://localhost:{PORT}")
        server = [sys.executable, "-m", "http.server", str(PORT), "-d", str(site)]
        subprocess.run(server, check=False)


if __name__ == "__main__":
    main()
