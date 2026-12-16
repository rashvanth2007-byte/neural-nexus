"""Citations are built by code from chunk metadata, never by the LLM.

locate(): find the exact page and rectangles of a verified quote inside its chunk's region.
render(): draw the chunk region (blue) and the quote (yellow) on the original PDF page.
"""
from __future__ import annotations

import io
import re
from functools import lru_cache
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

from . import config
from .tokenizer import normalize


@lru_cache(maxsize=8)
def _open(path: str):
    # The library may have been built on another machine or folder: fall back to this install's PDF folder.
    p = Path(path)
    if not p.exists():
        local = config.PDF_DIR / Path(path.replace("\\", "/")).name
        if local.exists():
            p = local
    return pymupdf.open(str(p))


def pdf_name(chunk: dict) -> str:
    """The PDF file a chunk came from ('STM32F103.pdf'): the citation label names the FILE (VTX-T3-04 CC-04)."""
    try:
        from . import store
        d = store.get_doc(chunk["doc_id"]) or {}
        if d.get("filename"):
            return d["filename"]
    except Exception:  # noqa: BLE001
        pass
    return Path(str(chunk.get("doc_path") or chunk.get("doc_title") or "datasheet.pdf").replace("\\", "/")).name


def _pieces(quote: str) -> list[str]:
    parts = re.split(r"\s*\|\s*|\.\.\.|…|\s{2,}", quote)
    parts = [p.strip(" .;:,\"'") for p in parts]
    return sorted({p for p in parts if len(p) >= 2}, key=len, reverse=True)


def _variants(s: str) -> list[str]:
    micro = re.sub(r"(?<=\d)\s?u(?=[AVsWF]\b)|(?<=\s)u(?=[AVsWF]\b)", lambda m: m.group(0).replace("u", "µ"), s)
    alts = {s, s.replace("-", "−"), s.replace("-", "–"), micro}
    return list(alts)


def _sq(s: str) -> str:
    return re.sub(r"\s+", " ", normalize(s or "").lower().replace("|", " ")).strip(" .;:,\"'")


def source_row(chunk: dict, quote: str) -> dict | None:
    """The stored table row the quote comes from (cells + header + page/bbox), for table chunks."""
    if chunk.get("type") != "table" or not chunk.get("table_id"):
        return None
    from . import store
    t = store.get_table(chunk["table_id"])
    if not t or not t["rows"]:
        return None
    meta = chunk.get("meta") or {}
    lo, hi = meta.get("row_start", 0) or 0, min(meta.get("row_end") or len(t["rows"]), len(t["rows"]))
    q = _sq(quote)
    pieces = [_sq(p) for p in re.split(r"\s*\|\s*|\.\.\.|…", quote) if len(_sq(p)) >= 2]
    best, best_score = None, 0.0
    for j in range(lo, hi):
        line = _sq(" ".join(t["rows"][j]))
        if q and q in line:
            score = 2.0 - len(line) / 10000
        else:
            cells = {_sq(c) for c in t["rows"][j]}
            score = sum(1 for p in pieces if p in cells or (len(p) >= 4 and p in line)) / max(len(pieces), 1)
        if score > best_score:
            best, best_score = j, score
    if best is None or best_score < 0.5:
        return None
    loc = (t["row_locs"][best] if best < len(t["row_locs"]) else {}) or {}
    return {"index": best, "header": t["header"], "cells": t["rows"][best], "page": loc.get("page"),
            "bbox": loc.get("bbox"), "table_id": t["table_id"], "caption": t["caption"]}


def locate(chunk: dict, quote: str, prefer_page: int | None = None, prefer_bbox=None) -> dict:
    """Return {"page", "rects", "region"} for the quote. Falls back to the source row, then the chunk region."""
    regions = {b["page"]: b["bbox"] for b in chunk.get("bboxes", []) if b.get("bbox")}
    pages = sorted(regions) or list(range(chunk["page_start"], chunk["page_end"] + 1))
    if prefer_page in pages:
        pages = [prefer_page] + [p for p in pages if p != prefer_page]
    first = prefer_page or pages[0]
    best = {"page": first, "rects": [list(prefer_bbox)] if prefer_bbox else [], "region": regions.get(first)}
    try:
        pdf = _open(chunk["doc_path"])
    except Exception:  # noqa: BLE001
        return best
    pieces = _pieces(quote)
    if not pieces:
        return best
    for p in pages:
        page = pdf[p - 1]
        region = regions.get(p)
        clip = pymupdf.Rect(region) + (-6, -6, 6, 6) if region else page.rect
        whole = []
        for v in _variants(quote.strip()):
            whole = [r for r in page.search_for(v) if r.intersects(clip)]
            if whole:
                break
        if whole:
            return {"page": p, "rects": [list(r) for r in whole], "region": region}
        anchor = []
        for v in _variants(pieces[0]):
            anchor = [r for r in page.search_for(v) if r.intersects(clip)]
            if anchor:
                break
        if not anchor:
            continue
        rects = list(anchor)
        for piece in pieces[1:8]:
            for v in _variants(piece):
                hits = [r for r in page.search_for(v) if r.intersects(clip)
                        and any(abs(((r.y0 + r.y1) / 2) - ((a.y0 + a.y1) / 2)) < max(a.height, 6) for a in anchor)]
                if hits:
                    rects += hits
                    break
        if len(rects) > len(best["rects"]) or (len(rects) == len(best["rects"]) and p == prefer_page):
            best = {"page": p, "rects": [list(r) for r in rects], "region": region}
    return best


def render(doc_path: str, page: int, rects=(), region=None, zoom: float = 1.6) -> bytes:
    pdf = _open(doc_path)
    pg = pdf[page - 1]
    pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("RGBA")
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    if region:
        x0, y0, x1, y1 = [v * zoom for v in region]
        d.rectangle([x0 - 4, y0 - 4, x1 + 4, y1 + 4], outline=(37, 99, 235, 255), width=3, fill=(37, 99, 235, 28))
    for r in rects:
        x0, y0, x1, y1 = [v * zoom for v in r]
        d.rectangle([x0 - 1, y0 - 1, x1 + 1, y1 + 1], fill=(250, 204, 21, 110), outline=(202, 138, 4, 255), width=2)
    out = Image.alpha_composite(img, overlay).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def citation(chunk: dict, quote: str) -> dict:
    try:
        row = source_row(chunk, quote)
    except Exception:  # noqa: BLE001
        row = None
    loc = locate(chunk, quote, prefer_page=(row or {}).get("page"), prefer_bbox=(row or {}).get("bbox"))
    meta = chunk.get("meta") or {}
    caption = ""
    if chunk["type"] == "table":
        first = chunk["text"].split("\n", 1)[0]
        caption = first.split("Table:", 1)[-1].strip() if "Table:" in first else ""
    try:
        rect = _open(chunk["doc_path"])[loc["page"] - 1].rect
        size = [round(rect.width, 1), round(rect.height, 1)]
    except Exception:  # noqa: BLE001
        size = [595.3, 841.9]
    return {"doc": chunk.get("doc_title"), "file": pdf_name(chunk), "doc_id": chunk.get("doc_id"), "doc_path": chunk.get("doc_path"),
            "page": loc["page"], "page_size": size,
            "section": chunk.get("section"), "table": caption, "type": chunk["type"], "quote": quote,
            "rects": loc["rects"], "region": loc["region"], "chunk_id": chunk["chunk_id"],
            "rows": [meta.get("row_start"), meta.get("row_end")] if meta else None,
            "row": {k: row[k] for k in ("index", "header", "cells", "page", "bbox")} if row else None,
            "table_id": chunk.get("table_id")}
