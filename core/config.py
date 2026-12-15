"""Central settings. Everything is local; the only URL is Ollama on loopback."""
from __future__ import annotations

import os
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]          # the app folder (repo root)
PROJECT_ROOT = APP_ROOT                                  # eval/, docs/, testdata/ live inside the app folder
DATA_DIR = Path(os.environ.get("NN_DATA_DIR", APP_ROOT / "data"))
PDF_DIR = DATA_DIR / "pdfs"
DB_PATH = DATA_DIR / "chunks.db"
# Docling models: <app>/models (made by scripts/setup.ps1); a models/ folder next to the app also works.
MODELS_DIR = Path(os.environ.get("NN_MODELS_DIR") or next(
    (p for p in (APP_ROOT / "models", APP_ROOT.parent / "models") if (p / "docling").exists()), APP_ROOT / "models"))
DOCLING_ARTIFACTS = MODELS_DIR / "docling"
EVAL_FILE = PROJECT_ROOT / "eval" / "questions.json"
BENCH_FILE = PROJECT_ROOT / "eval" / "bench.json"
RESULTS_FILE = PROJECT_ROOT / "eval" / "results.json"
ARCH_SVG = PROJECT_ROOT / "docs" / "architecture.svg"

OLLAMA_URL = os.environ.get("NN_OLLAMA_URL", "http://127.0.0.1:11434")
LLM_MODEL = os.environ.get("NN_LLM", "phi4-mini")
LLM_FALLBACK = os.environ.get("NN_LLM_FALLBACK", "qwen2.5:1.5b")
EMBED_MODEL = os.environ.get("NN_EMBED", "nomic-embed-text")

# Generation: deterministic and cool-running
LLM_OPTIONS = {"temperature": 0, "seed": 42, "num_ctx": 6144, "num_predict": 320, "top_k": 1}
KEEP_ALIVE = "30m"

# Retrieval
CANDIDATES = 30         # per retriever before fusion
TOP_K = 5               # chunks given to the LLM
RRF_K = 60
ENTITY_BOOST = 0.02     # added to the RRF score of chunks containing every question entity

# Confidence gate (tuned with eval/run_eval.py)
GATE_MIN_COSINE = 0.50
GATE_MIN_COVERAGE = 0.34

# Chunking
PROSE_MAX_WORDS = 220
TABLE_MAX_WORDS = 260

NOT_FOUND = "NOT FOUND IN PROVIDED DATASHEET"   # exact string required by the jury (VTX-T3-04, p.31)


def set_offline_env() -> None:
    """Make every library that could phone home stay offline."""
    for k, v in {
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_DATASETS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "DO_NOT_TRACK": "1",
        "ANONYMIZED_TELEMETRY": "False",
        "NO_PROXY": "127.0.0.1,localhost",
    }.items():
        os.environ.setdefault(k, v)


DATA_DIR.mkdir(parents=True, exist_ok=True)
PDF_DIR.mkdir(parents=True, exist_ok=True)

# --- agent B (r2): generation output budget ----------------------------------------------------------------------
# 320 tokens cut replies off mid-quote (a copied table row, a loop over repeated cells) -> 'invalid JSON'.
# Quotes are also capped by the JSON schema in core/generate.py (SCHEMA maxLength / maxItems).
LLM_OPTIONS["num_predict"] = 448


# ---- Agent C (training round 2): retrieval ranking ------------------------------------------------------------
# (measured with tools/retrieval_eval.py on the train split: hit@5 is flat for BM25 weights 1.5-3 and table
# boosts 0.002-0.004; larger table boosts push formula / prose answers out of the top 5)
RRF_W_BM25 = 2.0        # weight of the BM25 ranking in Reciprocal Rank Fusion (lexical match of symbols matters)
RRF_W_VEC = 1.0         # weight of the vector ranking
DROP_PART_TOKENS = True # a named part's own name is not a ranking term inside its datasheet
TABLE_BOOST = 0.004     # parameter question: bonus for specification-table chunks (~ 6 RRF ranks)
PIN_TABLE_BOOST = 0.01  # pin question: bonus for pin-function tables / pin description sections
TOC_PENALTY = 0.0       # table-of-contents lines (dot leaders + page number): off, no measured effect on train
SUMMARY_BOOST = 0.008   # front-page feature list / description chunks (a summary of the key specifications)
SECTION_BOOST = 0.004   # question words in a chunk's caption / section title ('absolute maximum ratings')
SELECT_ONLY_BOOSTS = True  # SUMMARY/SECTION bonuses choose the top k but do not reorder it
if os.environ.get("NN_R2_RANKING") == "off":   # A/B switch for measurements: the round-1 ranking (equal RRF, no priors)
    RRF_W_BM25, DROP_PART_TOKENS = 1.0, False
    TABLE_BOOST = PIN_TABLE_BOOST = TOC_PENALTY = SUMMARY_BOOST = SECTION_BOOST = 0.0
