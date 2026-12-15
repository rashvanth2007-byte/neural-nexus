"""Shared test setup.

* Puts practice-build/ on sys.path so `import core` works from any cwd.
* Importing `core` installs the offline shield (netguard), so every test runs behind it.
* EVERY test runs against a throw-away SQLite DB + PDF dir (autouse session fixture), so the real
  practice-build/data/chunks.db and data/pdfs/ are never touched.

`core.store` does `from .config import DB_PATH` at import time and caches a thread-local connection in
`store._local.conn`, so redirecting the DB means patching BOTH `config.DB_PATH` and `store.DB_PATH` and
dropping the cached connection (and the in-memory index cache, which is keyed on the corpus version).
"""
from __future__ import annotations

import contextlib
import sys
from pathlib import Path

import pytest

APP_ROOT = Path(__file__).resolve().parents[1]          # practice-build/
PROJECT_ROOT = APP_ROOT                                  # testdata/ is inside the app folder
SYNTHETIC = PROJECT_ROOT / "testdata" / "synthetic"

if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

import core  # noqa: E402,F401  (installs netguard)
from core import config, index, store  # noqa: E402

_REAL_DB = Path(config.DB_PATH).resolve()


def _close_cached_conn():
    c = getattr(store._local, "conn", None)
    if c is not None:
        with contextlib.suppress(Exception):
            c.close()
    store._local.conn = None


def _reset_index_cache():
    index._cache["version"] = None
    index._cache["index"] = None


@contextlib.contextmanager
def use_db(db_path: Path, pdf_dir: Path):
    """Point core.config / core.store at db_path + pdf_dir for the duration of the block."""
    pdf_dir.mkdir(parents=True, exist_ok=True)
    mp = pytest.MonkeyPatch()
    saved_conn = getattr(store._local, "conn", None)
    store._local.conn = None
    try:
        mp.setattr(config, "DB_PATH", db_path)
        mp.setattr(store, "DB_PATH", db_path)
        mp.setattr(config, "PDF_DIR", pdf_dir)
        _reset_index_cache()
        yield db_path
    finally:
        _close_cached_conn()
        _reset_index_cache()
        mp.undo()
        store._local.conn = saved_conn


@pytest.fixture(scope="session", autouse=True)
def _session_sandbox_db(tmp_path_factory):
    """Safety net: nothing in the test session may open the real data/chunks.db."""
    d = tmp_path_factory.mktemp("session_db")
    with use_db(d / "chunks.db", d / "pdfs"):
        yield


@pytest.fixture
def temp_db(tmp_path):
    """A fresh, empty SQLite DB for one test."""
    with use_db(tmp_path / "chunks.db", tmp_path / "pdfs") as db:
        yield db
    assert Path(store.DB_PATH).resolve() != _REAL_DB


@pytest.fixture(scope="module")
def module_db(tmp_path_factory):
    """A fresh DB shared by all tests in one module (for expensive ingestion)."""
    d = tmp_path_factory.mktemp("module_db")
    with use_db(d / "chunks.db", d / "pdfs") as db:
        yield db


@pytest.fixture(scope="session")
def synthetic_dir() -> Path:
    if not SYNTHETIC.exists():
        pytest.skip(f"synthetic test PDFs not found at {SYNTHETIC}")
    return SYNTHETIC
