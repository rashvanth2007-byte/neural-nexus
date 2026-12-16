"""In-memory BM25 + FAISS dense vector index, rebuilt automatically when the SQLite corpus changes.

Dense side: FAISS IndexFlatIP over L2-normalised embeddings (exact cosine search; no approximation, so an exact
register name never drops out because of index quantisation). If faiss is not installed, NumPy does the same maths.
"""
from __future__ import annotations

import math
import threading

import numpy as np
from rank_bm25 import BM25Okapi

try:
    import faiss  # dense vector index (spec: FAISS / Chroma / LanceDB)
except ImportError:  # pragma: no cover - optional, NumPy fallback below
    faiss = None

from . import store
from .tokenizer import Vocab, stem, tokenize

_lock = threading.Lock()
_cache = {"version": None, "index": None}


class Index:
    def __init__(self):
        self.chunks = store.all_chunks()
        self.pos = {c["chunk_id"]: i for i, c in enumerate(self.chunks)}
        self.doc_of = np.array([c["doc_id"] for c in self.chunks], dtype=np.int64)
        # tokens are rebuilt from the chunk text with the current tokenizer, so a tokenizer fix (I 2 C -> i2c,
        # Unicode folding) applies to an existing store without re-ingesting; BM25 ranks on stemmed tokens
        for c in self.chunks:
            c["tokens"] = tokenize(c["text"])
        toks = [c["tokens"] or ["_empty_"] for c in self.chunks]
        self.bm25 = BM25Okapi([[stem(t) for t in ts] for ts in toks]) if toks else None
        self.chunk_vocab = [set(t) for t in toks]
        from .retrieve import chunk_head, chunk_kind
        self.chunk_kinds = [chunk_kind(c) for c in self.chunks]
        self.chunk_heads = [set(chunk_head(c)) for c in self.chunks]
        df: dict[str, int] = {}
        for h in self.chunk_heads:
            for t in h:
                df[t] = df.get(t, 0) + 1
        n = max(1, len(self.chunks))
        self.head_idf = {t: math.log(1 + n / d) for t, d in df.items()}
        self._doc_vocab: dict[tuple, Vocab] = {}
        ids, mat = store.load_vectors()
        self.vec_rows = np.array([self.pos.get(i, -1) for i in ids], dtype=np.int64)
        if len(ids):
            mat = mat / np.maximum(np.linalg.norm(mat, axis=1, keepdims=True), 1e-9)
        self.mat = mat
        self.faiss = None
        if faiss is not None and len(ids):
            self.faiss = faiss.IndexFlatIP(mat.shape[1])
            self.faiss.add(np.ascontiguousarray(mat, dtype=np.float32))
        self.docs = store.list_docs()

    @property
    def engine(self) -> str:
        return "FAISS IndexFlatIP (exact cosine)" if self.faiss is not None else "NumPy exact cosine"

    @property
    def has_vectors(self) -> bool:
        return self.mat.size > 0

    def vocab(self, doc_ids) -> Vocab:
        key = tuple(sorted(doc_ids))
        if key not in self._doc_vocab:
            toks = set()
            for i, c in enumerate(self.chunks):
                if c["doc_id"] in doc_ids:
                    toks |= self.chunk_vocab[i]
            self._doc_vocab[key] = Vocab(toks)
        return self._doc_vocab[key]

    def bm25_rank(self, q_tokens, mask, n):
        if not self.bm25 or not q_tokens:
            return [], {}
        scores = self.bm25.get_scores([stem(t) for t in q_tokens])
        scores = np.where(mask, scores, -np.inf)
        order = [int(i) for i in np.argsort(-scores)[:n] if np.isfinite(scores[i]) and scores[i] > 0]
        return order, {i: float(scores[i]) for i in order}

    def vector_rank(self, qvec, mask, n):
        if not self.has_vectors:
            return [], {}
        q = np.asarray(qvec, dtype=np.float32)
        q = q / max(np.linalg.norm(q), 1e-9)
        if self.faiss is not None:
            sims, ids = self.faiss.search(q.reshape(1, -1).astype(np.float32), self.faiss.ntotal)
            pairs = ((self.vec_rows[j], s) for j, s in zip(ids[0], sims[0]) if j >= 0)
        else:
            pairs = zip(self.vec_rows, self.mat @ q)
        best = {}
        for row, s in pairs:
            if row >= 0 and mask[row]:
                best[int(row)] = max(best.get(int(row), -2.0), float(s))
        order = sorted(best, key=best.get, reverse=True)[:n]
        return order, {i: best[i] for i in order}


def get_index() -> Index:
    v = store.version()
    with _lock:
        if _cache["version"] != v or _cache["index"] is None:
            _cache["index"] = Index()
            _cache["version"] = v
        return _cache["index"]
