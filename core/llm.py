"""Minimal Ollama client (loopback only, proxies ignored)."""
from __future__ import annotations

import json
import time

import httpx

from . import config

_client = httpx.Client(base_url=config.OLLAMA_URL, timeout=httpx.Timeout(180.0, connect=3.0), trust_env=False)


def health() -> dict:
    try:
        r = _client.get("/api/tags", timeout=3.0)
        r.raise_for_status()
        names = [m["name"] for m in r.json().get("models", [])]
        return {"ok": True, "models": names,
                "llm": _resolve(config.LLM_MODEL, names) or _resolve(config.LLM_FALLBACK, names),
                "embed": _resolve(config.EMBED_MODEL, names)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "models": [], "llm": None, "embed": None}


def _resolve(name, names):
    for n in names:
        if n == name or n.split(":")[0] == name or n == f"{name}:latest":
            return n
    return None


def model_info(model: str) -> dict:
    try:
        r = _client.post("/api/show", json={"model": model}, timeout=10.0)
        r.raise_for_status()
        d = r.json()
        det = d.get("details", {})
        return {"model": model, "family": det.get("family"), "parameters": det.get("parameter_size"),
                "quantization": det.get("quantization_level"), "format": det.get("format")}
    except Exception as e:  # noqa: BLE001
        return {"model": model, "error": str(e)}


def embed(texts: list[str], kind: str = "document", batch: int = 32) -> list[list[float]]:
    """nomic-embed-text expects task prefixes."""
    prefix = "search_query: " if kind == "query" else "search_document: "
    out: list[list[float]] = []
    for i in range(0, len(texts), batch):
        part = [prefix + t[:6000] for t in texts[i:i + batch]]
        r = _client.post("/api/embed", json={"model": config.EMBED_MODEL, "input": part,
                                             "keep_alive": config.KEEP_ALIVE, "truncate": True})
        r.raise_for_status()
        out.extend(r.json()["embeddings"])
    return out


def chat(messages: list[dict], schema: dict | None = None, model: str | None = None, options: dict | None = None):
    model = model or health().get("llm") or config.LLM_MODEL
    body = {"model": model, "messages": messages, "stream": False, "keep_alive": config.KEEP_ALIVE,
            "options": {**config.LLM_OPTIONS, **(options or {})}}
    if schema:
        body["format"] = schema
    if model.startswith("qwen3"):
        body["think"] = False
    t0 = time.perf_counter()
    r = _client.post("/api/chat", json=body)
    r.raise_for_status()
    d = r.json()
    ev_n, ev_ns = d.get("eval_count", 0), d.get("eval_duration", 0) or 1
    stats = {"model": model, "wall_ms": int((time.perf_counter() - t0) * 1000),
             "prompt_tokens": d.get("prompt_eval_count", 0), "output_tokens": ev_n,
             "tokens_per_s": round(ev_n / (ev_ns / 1e9), 1) if ev_n else None}
    return d["message"]["content"], stats


def chat_json(messages, schema, model=None):
    text, stats = chat(messages, schema=schema, model=model)
    try:
        return json.loads(text), stats
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end + 1]), stats
            except json.JSONDecodeError:
                pass
    return None, stats | {"raw": text[:500]}
