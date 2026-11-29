"""Single place for paths, thresholds and tunables."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("GA2MODEL_DATA", REPO_ROOT / "data"))
OUTPUTS_DIR = Path(os.environ.get("GA2MODEL_OUTPUTS", REPO_ROOT / "outputs"))
# Model answers, OCR and reference caches: shareable between output folders (the rules gate
# evaluates in temporary folders with the same cached answers).
CACHE_DIR = Path(os.environ.get("GA2MODEL_CACHE", OUTPUTS_DIR / "cache"))
# Learned extraction rules (ga2model/extract/learned.py): versioned data in the repo; another file
# only to evaluate a candidate rule.
RULES_FILE = Path(
    os.environ.get("GA2MODEL_RULES_FILE", REPO_ROOT / "ga2model" / "extract" / "learned_rules.json")
)
# Episodic memory: what technicians told the system (TR data: outputs/, never in git).
MEMORY_DIR = Path(os.environ.get("GA2MODEL_MEMORY", OUTPUTS_DIR / "memory"))

# Fields below this confidence go to the human review queue.
REVIEW_THRESHOLD = 0.8

# Two numeric readings agree when they differ by less than max(abs, rel * value).
AGREE_ABS_MM = 1.0
AGREE_REL = 0.005

# Delta tolerances: smaller differences are treated as unchanged.
DELTA_TOL = {"mm": 1.0, "kg": 1.0, "deg": 0.5, "barg": 0.01, "degC": 0.5}

# Base scores per extraction method, before cross-checks (calibrate on set A truth).
BASE_SCORE = {
    "table": 0.88,
    "label": 0.82,
    "excel": 0.9,
    "dimension": 0.8,
    "plan_angle": 0.8,
    # A head nozzle's offset measured in the plan view to its scale: right to a few mm.
    "plan_offset": 0.75,
    "filename": 0.95,
    # The equipment class decided up front from the document name and the drawing's words.
    "classifier": 0.9,
    "tag_code": 0.75,
    "keyword": 0.6,
    "model_grounded": 0.7,
    # Measured (Haiku 5.5, Nov 2026): unanchored readings were right 100% of the time on 241
    # fields (239 synthetic, 2 real) at 0.35. Raised, but kept below REVIEW_THRESHOLD: an
    # engineer still checks every value without a PDF word behind it.
    "model_ungrounded": 0.55,
    "derived": 0.6,
    "default": 0.2,
}

# Equipment type from the letter code in the TAG (BF-C-0001, 62T02): a plant naming convention,
# so a table to change per client, not a rule. V is left out: it can be vertical or horizontal.
TAG_TYPE_CODES = {"C": "column", "T": "tank"}

# Optional local vision-language model behind an OpenAI-compatible API:
# llama.cpp `llama-server` (default port 8080) or Ollama (`http://localhost:11434/v1`).
# Default: Claude Opus 5.5 served in the team's Databricks workspace (hackathon environment, EU).
# Haiku 5.5 matched it on the 6 hand-labelled TR GAs at a fraction of the cost: for cheap bulk runs
# GA2MODEL_VLM_MODEL=databricks-claude-haiku-5-5. A local server works too:
# GA2MODEL_VLM_URL=http://localhost:8080/v1 GA2MODEL_VLM_MODEL=.
VLM_URL = os.environ.get(
    "GA2MODEL_VLM_URL", "https://adb-7405608071222425.5.azuredatabricks.net/serving-endpoints"
)
VLM_MODEL = os.environ.get("GA2MODEL_VLM_MODEL", "databricks-claude-opus-5-5")
# Without GA2MODEL_VLM_KEY, a Databricks token is taken from the CLI with this profile.
VLM_DATABRICKS_PROFILE = os.environ.get("GA2MODEL_DATABRICKS_PROFILE", "hack")
# Bearer token for servers that need one (Databricks model serving); never commit it.
VLM_KEY = os.environ.get("GA2MODEL_VLM_KEY", "")
VLM_MAX_SIDE_PX = 1600
VLM_TILES = 2  # pages are read as a VLM_TILES x VLM_TILES grid of overlapping tiles
VLM_TILE_OVERLAP = 0.12  # fraction of a tile added on each side, so text on a seam is whole
VLM_SEED = 7
RENDER_DPI = 150

# Critic + reviewer agents, run after the rules (ga2model/critic): models that call tools, served
# in the team's Databricks workspace; the token comes as for the vision reader (VLM_KEY or CLI).
CRITIC_URL = os.environ.get(
    "GA2MODEL_CRITIC_URL", "https://adb-7405608071222425.5.azuredatabricks.net/serving-endpoints"
)
CRITIC_MODEL = os.environ.get("GA2MODEL_CRITIC_MODEL", "databricks-claude-opus-5-5")
REVIEWER_MODEL = os.environ.get("GA2MODEL_REVIEWER_MODEL", "databricks-claude-opus-5-5")
CRITIC_ROUNDS = 3  # a round runs again only while the reviewer rejects fixes
# per agent conversation: measuring and looking at the 3D take turns
CRITIC_TURNS = {"main": 24, "nozzles": 45, "reviewer": 22}
