"""Start screen of the viewer: the equipment grid, document upload and pipeline runs.

The grid reads the equipment from the viewer's own `/api/tags`; this module adds what it lacks:
when each one was last updated, saving dropped documents under the dataset naming convention, and
running the pipeline for one TAG in a separate process (a run with the vision model takes minutes
and several GB, so it must not block the server). Runs go one at a time: a dropped folder can
hold many equipment, and that many pipelines at once would not fit in memory.
"""

from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from ga2model.config import DATA_DIR, OUTPUTS_DIR, REPO_ROOT
from ga2model.ingest import discover
from ga2model.ingest.documents import DOC_NAME, DOC_SUFFIXES, MECHANICAL_GA_NAME
from ga2model.pipeline import EQUIPMENT_FILE

STATIC = Path(__file__).parent / "static"
UPLOADS_DIR = DATA_DIR / "uploads"
# A TAG becomes a folder name and a command-line argument: letters, digits, dot and dash only.
TAG_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,63}$")
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
LOG_FILE = "run.log"  # why a run failed is read here, not on the screen

router = APIRouter()


@dataclass
class Run:
    log: Path
    asked: datetime
    started: bool = False
    exit_code: int | None = None  # set when the pipeline ends

    @property
    def state(self) -> str:
        if not self.started:
            return "queued"
        if self.exit_code is None:
            return "running"
        return "done" if self.exit_code == 0 else "failed"


# The last run of each TAG since the server started. A restart forgets them: the outputs stay.
_runs: dict[str, Run] = {}
_waiting: queue.Queue[str] = queue.Queue()
_worker: threading.Thread | None = None


def _check_tag(tag: str) -> None:
    if not TAG_NAME.match(tag):
        raise HTTPException(400, f"{tag!r} is not a valid TAG: use letters, digits, '.' and '-'")


def _tag_in_name(stem: str) -> str | None:
    """The TAG a file name stands for under the dataset convention, or None when it follows none."""
    if match := DOC_NAME.match(stem):
        return match.group(2)
    if match := MECHANICAL_GA_NAME.match(stem):
        return match.group(1)
    return None


@router.get("/home")
def home_page() -> FileResponse:
    return FileResponse(STATIC / "home.html")


@router.put("/api/home/upload/{tag}/{filename}")
async def upload(tag: str, filename: str, request: Request) -> dict:
    """Save one document of a TAG, sent as the raw request body, under its convention name."""
    _check_tag(tag)
    name = Path(filename)
    if name.name != filename or name.suffix.lower() not in DOC_SUFFIXES:
        raise HTTPException(400, f"{filename!r} is not a document the program reads")
    if _tag_in_name(name.stem) != tag:
        raise HTTPException(400, f"{filename!r} is not named after {tag} (GAD_{tag}_rev1.pdf)")
    if int(request.headers.get("content-length", 0)) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "the file is too large")
    body = await request.body()
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "the file is too large")
    if name.suffix.lower() == ".pdf" and not body.startswith(b"%PDF"):
        raise HTTPException(400, f"{filename!r} is not a PDF")
    folder = UPLOADS_DIR / tag
    folder.mkdir(parents=True, exist_ok=True)
    (folder / filename).write_bytes(body)
    return {"saved": filename, "bytes": len(body)}


def _run_waiting() -> None:
    """Run the pipeline for each TAG in the queue, one after the other."""
    while True:
        tag = _waiting.get()
        run = _runs[tag]
        command = [sys.executable, "-m", "ga2model.pipeline", "--tag", tag]
        command += ["--data", str(DATA_DIR), "--out", str(OUTPUTS_DIR)]
        run.started = True
        try:
            with run.log.open("w", encoding="utf-8") as out:
                run.exit_code = subprocess.run(  # noqa: S603 (the TAG is checked against TAG_NAME)
                    command,
                    cwd=REPO_ROOT,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    # UTF-8 mode: on Windows the pipeline reads its own text files as
                    # cp1252 otherwise.
                    env={**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"},
                    check=False,
                ).returncode
        except OSError as error:
            # The run could not even start (log file locked, interpreter gone): it failed, and the
            # next equipment in the queue still gets its turn.
            run.exit_code = 1
            run.log.write_text(f"The pipeline could not be started: {error}\n", encoding="utf-8")


@router.post("/api/home/run/{tag}")
def start_run(tag: str) -> dict:
    """Queue a pipeline run for one TAG, over every document the data folder has of it: the
    ones just uploaded and the ones that were already there."""
    global _worker  # noqa: PLW0603 (one worker thread, started with the first run)
    _check_tag(tag)
    current = _runs.get(tag)
    if current and current.state in ("queued", "running"):
        raise HTTPException(409, f"{tag} is already being read")
    docs = discover(DATA_DIR).get(tag)
    if docs is None or not docs.ga:
        raise HTTPException(400, f"no drawing (GA) of {tag}: the data sheet alone is not enough")
    folder = UPLOADS_DIR / tag
    folder.mkdir(parents=True, exist_ok=True)
    run = _runs[tag] = Run(folder / LOG_FILE, datetime.now(UTC))
    run.log.unlink(missing_ok=True)
    _waiting.put(tag)
    if _worker is None:
        _worker = threading.Thread(target=_run_waiting, daemon=True)
        _worker.start()
    return {"tag": tag, "state": run.state, "revisions": docs.revisions}


def _run_state(tag: str, run: Run) -> dict:
    # The log is not there before the run's turn comes, or once someone clears the uploads folder.
    text = run.log.read_text(encoding="utf-8", errors="replace") if run.log.exists() else ""
    lines = text.splitlines()
    return {
        "state": run.state,
        "asked": run.asked.isoformat(),
        # The pipeline names the TAG on each line of progress: the rest is noise from its tools.
        "last": next((line for line in reversed(lines) if tag in line), ""),
    }


@router.get("/api/home/status")
def status() -> dict[str, dict]:
    """Per TAG: when its outputs were last written and the state of its run, if it had one."""
    out: dict[str, dict] = {}
    if OUTPUTS_DIR.exists():
        for folder in OUTPUTS_DIR.iterdir():
            times = [p.stat().st_mtime for p in folder.glob(f"*/{EQUIPMENT_FILE}")]
            if times:
                out[folder.name] = {"updated": datetime.fromtimestamp(max(times), UTC).isoformat()}
    for tag, run in _runs.items():
        out.setdefault(tag, {})["run"] = _run_state(tag, run)
    return out
