"""Chat with tools against the critic's model server: the OpenAI-compatible API that Databricks
model serving speaks, with Claude behind it. Answers are cached on disk by request content, so a
re-run replays them for free and gives the same model; each answer reports its token usage."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

from ga2model.config import CACHE_DIR, CRITIC_URL, VLM_DATABRICKS_PROFILE, VLM_KEY

CACHE = CACHE_DIR / "critic"
MAX_ANSWER_TOKENS = 32000
TIMEOUT_S = 900
CLI_TIMEOUT_S = 60
RETRIES = 5
RETRY_STATUS = {429, 500, 502, 503, 504}
UNAUTHORIZED = {401, 403}

_lock = threading.Lock()
_token_value = ""


def token(refresh: bool = False) -> str:
    """GA2MODEL_VLM_KEY, else a short-lived token from the Databricks CLI login; empty if none."""
    global _token_value
    if VLM_KEY:
        return VLM_KEY
    with _lock:
        if (refresh or not _token_value) and shutil.which("databricks"):
            try:
                out = subprocess.run(
                    ["databricks", "auth", "token", "-p", VLM_DATABRICKS_PROFILE],
                    capture_output=True, text=True, timeout=CLI_TIMEOUT_S, check=True,
                )  # fmt: skip
                _token_value = json.loads(out.stdout).get("access_token", "")
            except (subprocess.SubprocessError, OSError, ValueError):
                _token_value = ""
        return _token_value


def _post(payload: dict) -> dict:
    body = json.dumps(payload).encode()
    refreshed = False
    for attempt in range(RETRIES):
        request = urllib.request.Request(
            f"{CRITIC_URL}/chat/completions",
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token()}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
                return json.load(response)
        except urllib.error.HTTPError as err:
            detail = err.read()[:2000].decode(errors="replace")
            if err.code in UNAUTHORIZED and not refreshed:
                token(refresh=True)
                refreshed = True
                continue
            if err.code not in RETRY_STATUS or attempt == RETRIES - 1:
                raise RuntimeError(f"HTTP {err.code} from {payload['model']}: {detail}") from err
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == RETRIES - 1:
                raise
        time.sleep(3 * 2**attempt)
    raise AssertionError("unreachable")


def _with_cache_breakpoint(messages: list[dict]) -> list[dict]:
    """Mark the end of the conversation for the server's prompt cache: each turn of an agent
    then pays full price only for what the previous turn added."""
    messages = copy.deepcopy(messages)
    last = messages[-1]
    if isinstance(last.get("content"), str):
        last["content"] = [{"type": "text", "text": last["content"]}]
    if isinstance(last.get("content"), list) and last["content"]:
        last["content"][-1]["cache_control"] = {"type": "ephemeral"}
    return messages


def chat(model: str, messages: list[dict], tools: list[dict]) -> tuple[dict, dict]:
    """One answer: (assistant message, usage)."""
    payload = {
        "model": model,
        "messages": _with_cache_breakpoint(messages),
        "max_tokens": MAX_ANSWER_TOKENS,
        "tools": tools,
    }
    key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    cached = CACHE / f"{key}.json"
    if cached.exists():
        response = json.loads(cached.read_text())
    else:
        response = _post(payload)
        CACHE.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(response))
    return response["choices"][0]["message"], response.get("usage", {})
