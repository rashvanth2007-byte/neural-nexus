"""OffGrid AI local server (PRACTICE BUILD).

Run:  ..\\.venv\\Scripts\\python -m uvicorn server:app --host 127.0.0.1 --port 8765
Everything is served from this folder; the browser never fetches anything from the internet.
"""
from __future__ import annotations

import asyncio
import functools
import json
import queue
import re
import sys
import os
import threading
import time
import uuid
from pathlib import Path

import core  # noqa: F401  (installs the offline shield + offline env first)
import pymupdf
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core import cite, config, export, llm, netguard, store
from core import index as vindex
from core.generate import answer
from core.ingest import ingest_pdf

WEB = Path(__file__).resolve().parent / "web"
app = FastAPI(title="OffGrid AI", docs_url="/api/docs-ui", redoc_url=None)


@app.middleware("http")
async def _no_stale_ui(request, call_next):
    """The UI files (/, app.js, app.css) must never come from an old browser cache after an update: without a
    Cache-Control header browsers cache them heuristically. 'no-cache' still allows 304 revalidation, so it is free."""
    resp = await call_next(request)
    if not request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp
_ingest_lock = threading.Lock()
_jobs: dict[str, dict] = {}

EXAMPLES = [
    "What is the max current on GPIO pin PA5 of the NX32F401?",
    "Which OC1M bit values select PWM mode 1 and PWM mode 2 in TIM1_CCMR1?",
    "What is the maximum SPI clock frequency of the NXS280?",
    "What is the I2C address of the NXS280 when SDO is connected to GND?",
    "Is PA5 5V tolerant on the NX32F401?",                       # verified "No": PA5 is TTa (3.3 V tolerant)
    "What is the maximum current on pin PZ9 of the NX32F401?",   # refused: no such pin
    "What is the maximum SPI clock frequency of the STM32F407?", # refused: part not loaded
]


# --------------------------------------------------------------------------- helpers
_model_infos: dict[str, dict] = {}


def _model_info(model: str | None) -> dict | None:
    """Parameter size and quantization of a local model; failures are not cached (Ollama may still be starting)."""
    if not model:
        return None
    if model not in _model_infos:
        info = llm.model_info(model)
        if info.get("error"):
            return None
        _model_infos[model] = info
    return _model_infos[model]


@functools.lru_cache(maxsize=1)
def _gpu() -> str | None:
    """Name and memory of the local NVIDIA GPU, read once from nvidia-smi (a local tool, no network)."""
    import subprocess
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip().splitlines()
        name, mem = [x.strip() for x in out[0].split(",")]
        name = re.sub(r"^NVIDIA\s+(GeForce\s+)?", "", name).replace(" GPU", "")
        return f"{name} · {round(int(mem) / 1024)} GB"
    except Exception:  # noqa: BLE001  (no NVIDIA GPU or driver: the strip just leaves it out)
        return None


@functools.lru_cache(maxsize=64)
def _subtitle(path: str, title: str) -> str:
    """A short description for the drawer slip, read from the first lines of page 1."""
    try:
        with pymupdf.open(path) as pdf:
            lines = [ln.strip() for ln in pdf[0].get_text().splitlines() if ln.strip()][:10]
    except Exception:  # noqa: BLE001
        return ""
    for ln in lines:
        t = re.sub(r"[®™©]", "", ln)
        t = re.sub(rf"\b{re.escape(title)}\w*\b", "", t, flags=re.I)
        t = re.sub(r"^[\s·•:|–—-]+|[\s·•:|–—-]+$", "", t)
        t = re.split(r",\s*(?=\d)", t)[0].strip()          # drop spec lists ("…, 256 KB Flash"), keep word lists
        if len(t.split()) >= 2 and re.search(r"[a-z]", t) and not re.search(r"datasheet|semiconductor|confidential", t, re.I):
            return t[:90]                                   # the slip clips it with an ellipsis; full text in the tooltip
    return ""


def _doc_public(d: dict) -> dict:
    out = {k: d.get(k) for k in ("doc_id", "filename", "title", "parts", "pages", "parser", "n_tables", "n_chunks",
                                 "ingested_at", "ingest_seconds")}
    out["subtitle"] = _subtitle(d.get("path") or "", d.get("title") or "")
    return out


def _public_result(res: dict) -> dict:
    """Trim internal fields (token lists, full chunk text) before sending to the browser."""
    ret = res.get("retrieval") or {}
    chunks = [{k: c.get(k) for k in ("chunk_id", "doc_id", "doc_title", "page_start", "page_end", "section", "type",
                                     "rank", "score", "bm25_rank", "vec_rank", "cosine", "coverage")}
              | {"preview": (c.get("text") or "")[:600]} for c in ret.get("chunks", [])]
    cites = [{k: v for k, v in c.items() if k != "doc_path"} for c in res.get("citations", [])]
    dbg = res.get("debug") or {}
    attempts = []
    for a in dbg.get("attempts", []):
        v = a.get("verify") or {}
        attempts.append({"answer": a.get("answer"), "found": a.get("found", True), "error": a.get("error"),
                         "issues": v.get("issues", []), "unsupported": v.get("unsupported", []),
                         "notes": v.get("notes", []), "checked": v.get("checked", []),
                         "quotes_ok": len(v.get("valid_quotes", [])), "ok": v.get("ok")})
    gen = dbg.get("gen") or []
    return {
        "question": res["question"], "status": res["status"], "answer": res["answer"],
        "reason": res.get("reason"), "stage": res.get("stage"), "latency_ms": res.get("latency_ms"),
        "citations": cites, "closest": res.get("closest", []),
        "retrieval": {"mode": ret.get("mode"), "entities": ret.get("entities"), "scope": ret.get("scope_note"),
                      "gate": {k: v for k, v in (ret.get("gate") or {}).items()}, "chunks": chunks,
                      "timings": ret.get("timings")},
        "attempts": attempts,
        "checked": attempts[-1]["checked"] if attempts and res["status"] == "verified" else [],
        "docs_ranked": ret.get("docs_ranked", []), "scope_ids": ret.get("scope", []),
        "model": gen[-1].get("model") if gen else None,
        "tokens_per_s": gen[-1].get("tokens_per_s") if gen else None,
        "llm_ms": sum(g.get("wall_ms", 0) for g in gen),
        "shield": netguard.stats(),
        "code": res.get("code"),
        "note": res.get("scope_note"),
    }


@app.on_event("startup")
def _warm_parser():
    """Load the PDF models in the background at start-up: the first datasheet upload then parses at once."""
    if "pytest" in sys.modules or os.environ.get("NN_NO_WARM"):
        return
    from core.ingest import warm_docling

    def work():
        try:
            warm_docling()
        except Exception:  # noqa: BLE001  (no Docling models: uploads fall back to PyMuPDF as before)
            pass
    threading.Thread(target=work, daemon=True).start()


@app.on_event("startup")
def _catch_up_vectors():
    """Chunks ingested while the embedding model was down get their vectors now (keyword search works meanwhile)."""
    from core.ingest import embed_missing

    def work():
        try:
            with _ingest_lock:
                embed_missing(log=lambda m: None)
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=work, daemon=True).start()


# --------------------------------------------------------------------------- API
@app.get("/api/status")
def status():
    h = llm.health()
    docs = store.list_docs()
    return {"shield": netguard.stats(), "ollama": h,
            "models": {"llm": h.get("llm"), "embed": h.get("embed"),
                       "llm_info": _model_info(h.get("llm")), "embed_info": _model_info(h.get("embed"))},
            "gpu": _gpu(), "vector_index": "BM25 + " + ("FAISS" if vindex.faiss is not None else "NumPy") + " vectors",
            "library": {"docs": len(docs), "pages": sum(d["pages"] or 0 for d in docs),
                        "tables": sum(d["n_tables"] or 0 for d in docs), "chunks": sum(d["n_chunks"] or 0 for d in docs)},
            "examples": EXAMPLES, "time": time.strftime("%H:%M:%S")}


@app.get("/api/docs")
def docs():
    return [_doc_public(d) for d in store.list_docs()]


@app.delete("/api/docs/{doc_id}")
def delete_doc(doc_id: int):
    if not store.get_doc(doc_id):
        raise HTTPException(404, "No such datasheet")
    store.delete_doc(doc_id)
    return {"ok": True}


@app.post("/api/upload")
async def upload(files: list[UploadFile] = File(...)):
    saved = []
    for f in files:
        name = Path(f.filename or "datasheet.pdf").name
        if not name.lower().endswith(".pdf"):
            raise HTTPException(400, f"{name} is not a PDF")
        data = await f.read()
        if not data.startswith(b"%PDF"):
            raise HTTPException(400, f"{name} does not look like a PDF file")
        inbox = config.DATA_DIR / "incoming"
        inbox.mkdir(parents=True, exist_ok=True)
        dest = inbox / name                       # ingest_pdf copies it into the library without overwriting
        dest.write_bytes(data)
        saved.append(dest)
    job = {"id": uuid.uuid4().hex[:10], "status": "queued", "log": [], "files": [p.name for p in saved], "docs": []}
    _jobs[job["id"]] = job

    def work():
        with _ingest_lock:
            job["status"] = "running"
            try:
                for p in saved:
                    d = ingest_pdf(p, log=lambda m: job["log"].append(m))
                    job["docs"].append(_doc_public(d))
                job["status"] = "done"
            except Exception as e:  # noqa: BLE001
                job["log"].append(f"! {type(e).__name__}: {e}")
                job["status"] = "error"

    threading.Thread(target=work, daemon=True).start()
    return job


@app.get("/api/jobs/{job_id}")
def job(job_id: str):
    if job_id not in _jobs:
        raise HTTPException(404, "No such job")
    return _jobs[job_id]


class AskReq(BaseModel):
    question: str
    mode: str = "hybrid"


@app.post("/api/ask")
async def ask(req: AskReq):
    """Server-sent events: `stage` events while working, then one `result` event."""
    if not req.question.strip():
        raise HTTPException(400, "Empty question")
    if req.mode not in ("hybrid", "bm25", "vector"):
        raise HTTPException(400, "mode must be hybrid, bm25 or vector")
    q: queue.Queue = queue.Queue()
    t0 = time.perf_counter()

    def work():
        try:
            res = answer(req.question, mode=req.mode,
                         on_stage=lambda s, info: q.put(("stage", {"stage": s, "t_ms": int((time.perf_counter() - t0) * 1000), **info})))
            q.put(("result", _public_result(res)))
        except Exception as e:  # noqa: BLE001
            q.put(("error", {"message": f"{type(e).__name__}: {e}"}))
        q.put(None)

    threading.Thread(target=work, daemon=True).start()

    async def stream():
        while True:
            item = await asyncio.to_thread(q.get)
            if item is None:
                break
            yield f"event: {item[0]}\ndata: {json.dumps(item[1], default=str, ensure_ascii=False)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/api/page/{doc_id}/{page}.png")
def page_png(doc_id: int, page: int, zoom: float = 2.0):
    d = store.get_doc(doc_id)
    if not d:
        raise HTTPException(404, "No such datasheet")
    pdf = cite._open(d["path"])
    if not 1 <= page <= pdf.page_count:
        raise HTTPException(404, "No such page")
    zoom = max(0.5, min(zoom, 3.0))
    pix = pdf[page - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return Response(pix.tobytes("png"), media_type="image/png", headers={"Cache-Control": "max-age=3600"})


@app.get("/api/page/{doc_id}/{page}")
def page_info(doc_id: int, page: int):
    d = store.get_doc(doc_id)
    if not d:
        raise HTTPException(404, "No such datasheet")
    pdf = cite._open(d["path"])
    r = pdf[page - 1].rect
    return {"doc_id": doc_id, "page": page, "pages": pdf.page_count, "size": [r.width, r.height], "title": d["title"]}


@app.get("/api/tables")
def tables(doc_id: int | None = None):
    out = []
    for t in store.list_tables(doc_id):
        out.append({"table_id": t["table_id"], "doc_id": t["doc_id"], "caption": t["caption"], "section": t["section"],
                    "page_start": t["page_start"], "page_end": t["page_end"], "n_rows": len(t["rows"]),
                    "n_cols": len(t["header"]), "kind": export.kind(t)})
    return out


@app.get("/api/tables/{table_id}")
def table(table_id: int):
    t = store.get_table(table_id)
    if not t:
        raise HTTPException(404, "No such table")
    d = store.get_doc(t["doc_id"])
    pdf = cite._open(d["path"])
    sizes = {p: [pdf[p - 1].rect.width, pdf[p - 1].rect.height] for p in range(t["page_start"], t["page_end"] + 1)}
    return {**t, "kind": export.kind(t), "doc_title": d["title"], "page_sizes": sizes,
            "json": export.table_json(t), "c_header": export.c_header(t, d["title"]),
            "verilog": export.verilog_params(t, d["title"])}


@app.get("/api/evidence")
def evidence():
    def load(p: Path):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
    h = llm.health()
    infos = [llm.model_info(m) for m in h.get("models", [])] if h["ok"] else []
    return {"bench": load(config.BENCH_FILE), "eval": load(config.RESULTS_FILE), "models": infos,
            "shield": netguard.stats(), "has_architecture": config.ARCH_SVG.exists()}


@app.get("/api/architecture.svg")
def architecture():
    if not config.ARCH_SVG.exists():
        raise HTTPException(404, "Diagram not generated yet")
    return FileResponse(config.ARCH_SVG, media_type="image/svg+xml")


@app.exception_handler(Exception)
async def unhandled(_req, exc):
    return JSONResponse({"detail": f"{type(exc).__name__}: {exc}"}, status_code=500)


app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
