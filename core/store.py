"""SQLite chunk store: the single source of truth for docs, chunks, tables and vectors."""
from __future__ import annotations

import json
import sqlite3
import threading
import time

import numpy as np

from .config import DB_PATH

_SCHEMA = """
CREATE TABLE IF NOT EXISTS docs(
  doc_id INTEGER PRIMARY KEY, filename TEXT, path TEXT, title TEXT, parts_json TEXT,
  pages INTEGER, sha256 TEXT UNIQUE, parser TEXT, n_tables INTEGER, n_chunks INTEGER, ingested_at TEXT,
  ingest_seconds REAL);
CREATE TABLE IF NOT EXISTS chunks(
  chunk_id INTEGER PRIMARY KEY, doc_id INTEGER, page_start INTEGER, page_end INTEGER, section TEXT,
  type TEXT, table_id INTEGER, text TEXT, bbox_json TEXT, tokens_json TEXT, meta_json TEXT);
CREATE TABLE IF NOT EXISTS tables(
  table_id INTEGER PRIMARY KEY, doc_id INTEGER, page_start INTEGER, page_end INTEGER, section TEXT,
  caption TEXT, header_json TEXT, rows_json TEXT, row_locs_json TEXT);
CREATE TABLE IF NOT EXISTS vectors(chunk_id INTEGER PRIMARY KEY, dim INTEGER, vec BLOB);
CREATE INDEX IF NOT EXISTS ix_chunks_doc ON chunks(doc_id);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v INTEGER);
"""
_local = threading.local()


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.executescript(_SCHEMA)
        _local.conn = c
    return c


def _bump(c):
    c.execute("INSERT INTO meta(k,v) VALUES('gen',1) ON CONFLICT(k) DO UPDATE SET v=v+1")


def version() -> tuple:
    """Changes whenever the corpus changes; used to invalidate in-memory indexes.
    A monotonic generation counter, because ids are reused after a delete."""
    g = conn().execute("SELECT v FROM meta WHERE k='gen'").fetchone()
    r = conn().execute("SELECT COUNT(*), COALESCE(MAX(chunk_id),0) FROM chunks").fetchone()
    v = conn().execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
    return (g[0] if g else 0, r[0], r[1], v)


def doc_by_sha(sha: str):
    return conn().execute("SELECT * FROM docs WHERE sha256=?", (sha,)).fetchone()


def add_doc(**kw) -> int:
    kw.setdefault("ingested_at", time.strftime("%Y-%m-%d %H:%M:%S"))
    kw["parts_json"] = json.dumps(kw.pop("parts", []))
    cols = ",".join(kw)
    cur = conn().execute(f"INSERT INTO docs({cols}) VALUES({','.join('?' * len(kw))})", tuple(kw.values()))
    _bump(conn())
    conn().commit()
    return cur.lastrowid


def update_doc(doc_id: int, **kw):
    sets = ",".join(f"{k}=?" for k in kw)
    conn().execute(f"UPDATE docs SET {sets} WHERE doc_id=?", (*kw.values(), doc_id))
    conn().commit()


def add_table(doc_id, page_start, page_end, section, caption, header, rows, row_locs) -> int:
    cur = conn().execute(
        "INSERT INTO tables(doc_id,page_start,page_end,section,caption,header_json,rows_json,row_locs_json)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (doc_id, page_start, page_end, section, caption, json.dumps(header), json.dumps(rows), json.dumps(row_locs)))
    return cur.lastrowid


def add_chunk(doc_id, page_start, page_end, section, type_, text, bboxes, tokens, table_id=None, meta=None) -> int:
    cur = conn().execute(
        "INSERT INTO chunks(doc_id,page_start,page_end,section,type,table_id,text,bbox_json,tokens_json,meta_json)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (doc_id, page_start, page_end, section, type_, table_id, text, json.dumps(bboxes), json.dumps(tokens),
         json.dumps(meta or {})))
    return cur.lastrowid


def add_vectors(pairs):
    conn().executemany("INSERT OR REPLACE INTO vectors(chunk_id,dim,vec) VALUES(?,?,?)",
                       [(cid, len(v), np.asarray(v, dtype=np.float32).tobytes()) for cid, v in pairs])
    _bump(conn())
    conn().commit()


def commit():
    _bump(conn())
    conn().commit()


def list_docs():
    return [dict(r) | {"parts": json.loads(r["parts_json"] or "[]")}
            for r in conn().execute("SELECT * FROM docs ORDER BY doc_id")]


def get_doc(doc_id):
    r = conn().execute("SELECT * FROM docs WHERE doc_id=?", (doc_id,)).fetchone()
    return dict(r) | {"parts": json.loads(r["parts_json"] or "[]")} if r else None


def delete_doc(doc_id):
    c = conn()
    c.execute("DELETE FROM vectors WHERE chunk_id IN (SELECT chunk_id FROM chunks WHERE doc_id=?)", (doc_id,))
    for t in ("chunks", "tables", "docs"):
        c.execute(f"DELETE FROM {t} WHERE doc_id=?", (doc_id,))
    _bump(c)
    c.commit()


def _chunk(r) -> dict:
    d = dict(r)
    d["bboxes"] = json.loads(d.pop("bbox_json") or "[]")
    d["tokens"] = json.loads(d.pop("tokens_json") or "[]")
    d["meta"] = json.loads(d.pop("meta_json") or "{}")
    return d


def all_chunks() -> list[dict]:
    return [_chunk(r) for r in conn().execute("SELECT * FROM chunks ORDER BY chunk_id")]


def get_chunks(ids) -> list[dict]:
    if not ids:
        return []
    rows = conn().execute(f"SELECT * FROM chunks WHERE chunk_id IN ({','.join('?' * len(ids))})", list(ids))
    by_id = {r["chunk_id"]: _chunk(r) for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def chunks_without_vectors() -> list[dict]:
    return [_chunk(r) for r in conn().execute(
        "SELECT * FROM chunks WHERE chunk_id NOT IN (SELECT chunk_id FROM vectors) ORDER BY chunk_id")]


def load_vectors():
    rows = conn().execute("SELECT chunk_id, dim, vec FROM vectors ORDER BY chunk_id").fetchall()
    if not rows:
        return [], np.zeros((0, 0), dtype=np.float32)
    ids = [r["chunk_id"] for r in rows]
    mat = np.vstack([np.frombuffer(r["vec"], dtype=np.float32) for r in rows])
    return ids, mat


def list_tables(doc_id=None):
    q = "SELECT * FROM tables" + (" WHERE doc_id=?" if doc_id else "") + " ORDER BY table_id"
    out = []
    for r in conn().execute(q, (doc_id,) if doc_id else ()):
        d = dict(r)
        d["header"] = json.loads(d.pop("header_json"))
        d["rows"] = json.loads(d.pop("rows_json"))
        d["row_locs"] = json.loads(d.pop("row_locs_json") or "[]")
        out.append(d)
    return out


def get_table(table_id):
    r = conn().execute("SELECT * FROM tables WHERE table_id=?", (table_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["header"] = json.loads(d.pop("header_json"))
    d["rows"] = json.loads(d.pop("rows_json"))
    d["row_locs"] = json.loads(d.pop("row_locs_json") or "[]")
    return d


def section_text(doc_id, section) -> str:
    rows = conn().execute("SELECT text FROM chunks WHERE doc_id=? AND section=? AND type='prose' ORDER BY chunk_id",
                          (doc_id, section)).fetchall()
    return "\n".join(r["text"] for r in rows)
