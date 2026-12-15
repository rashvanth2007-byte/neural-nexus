"""PDF -> blocks -> table-preserving chunks -> SQLite (+ embeddings).

Two parsers produce the same intermediate "blocks":
    {"kind": "heading"|"text"|"caption", "page", "bbox", "text"}
    {"kind": "table", "page", "bbox", "header", "rows", "row_locs", "caption"}
* Docling (primary): layout model + TableFormer, OCR off (datasheets are digital PDFs).
* PyMuPDF (fallback): used automatically if Docling is missing or fails on a file.

Table rules: a row is never split; every table chunk starts with the header row; a table that continues
on the next page (with or without a repeated header) is merged into one logical table.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
import threading
import time
from collections import Counter
from pathlib import Path

from . import config, store
from .tokenizer import PART_RE, _is_part, normalize, tokenize


_CAPTION_RE = re.compile(r"^(Table|Figure)\s*\d+\s*[.:]")


# --------------------------------------------------------------------------- helpers
def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _norm_row(r) -> str:
    return "|".join(_clean(c).lower() for c in r)


def _union(boxes):
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


# --------------------------------------------------------------------------- Docling backend
def full_speed_cpu() -> bool:
    """Windows 11 runs a windowless pythonw process (the desktop app) as background work (EcoQoS): its threads
    are kept on the 4 efficiency cores while the 12 performance threads sit idle. Opt this process out, so
    CPU parsing uses the performance cores. No effect elsewhere."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class _Throttle(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        state = _Throttle(1, 0x1, 0x0)            # PROCESS_POWER_THROTTLING_EXECUTION_SPEED controlled, and off
        ok = k32.SetProcessInformation(wintypes.HANDLE(k32.GetCurrentProcess()), 4,   # ProcessPowerThrottling
                                       ctypes.byref(state), ctypes.sizeof(state))
        return bool(ok)
    except Exception:  # noqa: BLE001
        return False


full_speed_cpu()
_docling_lock = threading.Lock()
_docling_converters: dict[str, object] = {}

GPU_START_MAX_C = 62       # parse on the GPU only from this temperature or cooler (a 78-page parse adds ~14 C)
GPU_MIN_FREE_MB = 1800     # layout + TableFormer need ~1.6 GB of video memory next to the loaded LLM
GPU_RUN_FREE_MB = 500      # models already on the GPU in this process: room for one parse is enough
GPU_COOL_WAIT_S = 120      # a warm GPU gets this long to cool before the parse falls back to the CPU (GPU is the default)


def _gpu_state() -> tuple[int | None, int | None]:
    """(temperature C, free video memory MB) from nvidia-smi, or (None, None)."""
    import subprocess
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu,memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        t, free = (int(x) for x in out.splitlines()[0].split(","))
        return t, free
    except Exception:  # noqa: BLE001
        return None, None


def _cuda_ok() -> bool:
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001
        return False


def docling_device(log=lambda m: None) -> str:
    """'cuda' (about 4x faster) when a CUDA GPU is present, cool enough and has room; else 'cpu'.
    NN_DOCLING_DEVICE=cpu|cuda|auto overrides. Same models and same output on both."""
    pref = os.environ.get("NN_DOCLING_DEVICE", "auto").lower()
    if pref == "cpu" or not _cuda_ok():
        return "cpu"
    if pref == "cuda":
        return "cuda"
    t, free = _gpu_state()
    deadline = time.monotonic() + GPU_COOL_WAIT_S
    while t is not None and t > GPU_START_MAX_C and time.monotonic() < deadline:
        log(f"  GPU at {t} C: waiting for it to cool to {GPU_START_MAX_C} C")
        time.sleep(3)
        t, free = _gpu_state()
    need = GPU_RUN_FREE_MB if "cuda" in _docling_converters else GPU_MIN_FREE_MB
    if t is None or t > GPU_START_MAX_C or (free or 0) < need:
        log(f"  parsing on the CPU (GPU {t} C, {free} MB free)")
        return "cpu"
    return "cuda"


def warm_docling() -> None:
    """Load the Docling layout and TableFormer weights now (about 10 s), so the first upload does not wait."""
    from docling.datamodel.base_models import InputFormat
    _get_docling(docling_device()).initialize_pipeline(InputFormat.PDF)


def _get_docling(device: str = "cpu"):
    with _docling_lock:                      # the start-up warm-up and an early upload may both get here
        if device not in _docling_converters:
            _docling_converters[device] = _make_docling(device)
        return _docling_converters[device]


def _make_docling(device: str):
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption

    art = config.DOCLING_ARTIFACTS if config.DOCLING_ARTIFACTS.exists() else None
    opts = PdfPipelineOptions(artifacts_path=str(art) if art else None)
    opts.do_ocr = False
    opts.do_table_structure = True
    opts.table_structure_options.mode = TableFormerMode.ACCURATE
    opts.table_structure_options.do_cell_matching = True
    try:
        from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
        threads = max(1, int(os.environ.get("NN_DOCLING_THREADS", "4")))   # fewer threads = cooler CPU
        dev = AcceleratorDevice.CUDA if device == "cuda" else AcceleratorDevice.CPU
        opts.accelerator_options = AcceleratorOptions(num_threads=threads, device=dev)
    except Exception:  # noqa: BLE001  (older docling)
        pass
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})


def _tl_bbox(prov, doc):
    page = doc.pages.get(prov.page_no)
    h = page.size.height if page else 842
    b = prov.bbox.to_top_left_origin(page_height=h)
    return [round(b.l, 1), round(b.t, 1), round(b.r, 1), round(b.b, 1)]


def parse_docling(path: Path, log=lambda m: None) -> tuple[list[dict], int]:
    from docling.datamodel.base_models import ConversionStatus
    from docling_core.types.doc import DocItemLabel, PictureItem, SectionHeaderItem, TableItem, TextItem, TitleItem

    device = docling_device(log)
    log(f"  parsing with Docling on the {'GPU' if device == 'cuda' else 'CPU'}")
    res = _get_docling(device).convert(str(path))
    if res.status != ConversionStatus.SUCCESS:          # PARTIAL_SUCCESS silently drops pages
        raise RuntimeError(f"Docling conversion status {res.status}")
    doc = res.document

    def cell_text(c):
        try:
            return _clean(c._get_text(doc=doc))           # RichTableCell content
        except Exception:  # noqa: BLE001
            return _clean(c.text)

    blocks: list[dict] = []
    pdf = None
    for item, _level in doc.iterate_items():
        if not getattr(item, "prov", None):
            continue
        prov = item.prov[0]
        if isinstance(item, PictureItem):
            if pdf is None:
                import pymupdf
                pdf = pymupdf.open(str(path))
            bb = _tl_bbox(prov, doc)
            cap = _clean(item.caption_text(doc)) if hasattr(item, "caption_text") else ""
            fig = figure_block(pdf, prov.page_no, bb, cap)
            if fig:
                blocks.append(fig)
            continue
        if isinstance(item, TableItem):
            grid = item.data.grid
            n_rows = len(grid)
            if n_rows == 0:
                continue
            texts = [[cell_text(c) for c in row] for row in grid]
            row_boxes = []
            for row in grid:
                bs = []
                for c in row:
                    if c.bbox is not None:
                        page = doc.pages.get(prov.page_no)
                        bb = c.bbox.to_top_left_origin(page_height=page.size.height if page else 842)
                        bs.append([bb.l, bb.t, bb.r, bb.b])
                row_boxes.append(_union(bs))
            header_rows = [i for i, row in enumerate(grid) if any(c.column_header for c in row)]
            if header_rows and header_rows[0] == 0:
                hdr_n = 1                                     # only a contiguous run of header rows from the top
                while hdr_n < min(3, n_rows) and hdr_n in header_rows:
                    hdr_n += 1
                header = [" ".join(dict.fromkeys(texts[r][c] for r in range(hdr_n))).strip() for c in range(len(texts[0]))]
                rows, boxes = texts[hdr_n:], row_boxes[hdr_n:]
            else:
                header, rows, boxes = None, texts, row_boxes
            cap = _clean(item.caption_text(doc)) if hasattr(item, "caption_text") else ""
            blocks.append({"kind": "table", "page": prov.page_no, "bbox": _tl_bbox(prov, doc), "header": header,
                           "rows": rows, "row_locs": [{"page": prov.page_no, "bbox": b} for b in boxes],
                           "caption": cap})
        elif isinstance(item, (SectionHeaderItem, TitleItem)):
            t = _clean(item.text)
            # Docling often labels "Table 12. Current characteristics" as a section header
            kind = "caption" if _CAPTION_RE.match(t) else "heading"
            blocks.append({"kind": kind, "page": prov.page_no, "bbox": _tl_bbox(prov, doc), "text": t})
        elif isinstance(item, TextItem):
            if item.label in (DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER):
                continue
            if item.label in (DocItemLabel.CAPTION, DocItemLabel.FOOTNOTE) and getattr(item, "parent", None):
                try:   # captions linked to a table come AFTER it in iterate_items(); the table carries them already
                    if isinstance(item.parent.resolve(doc), (TableItem, PictureItem)):
                        continue
                except Exception:  # noqa: BLE001
                    pass
            kind = "caption" if item.label == DocItemLabel.CAPTION else "text"
            t = _clean(item.text)
            if t:
                blocks.append({"kind": kind, "page": prov.page_no, "bbox": _tl_bbox(prov, doc), "text": t})
    if pdf is not None:
        pdf.close()
    return blocks, len(doc.pages)


def figure_text(page, bbox) -> str:
    """Selectable (vector) text drawn inside a figure: block-diagram labels, pin names around a package outline,
    axis labels. Docling files these under the picture, so without this they never reach the index. Lines are
    kept in reading order and joined with ' | ' so neighbouring labels stay apart."""
    import pymupdf
    r = pymupdf.Rect(bbox) + (-2, -2, 2, 2)
    lines = []
    for b in page.get_text("dict", clip=r, sort=True)["blocks"]:
        if b.get("type") != 0:
            continue
        for ln in b["lines"]:
            t = _clean("".join(sp["text"] for sp in ln["spans"]))
            if t and pymupdf.Rect(ln["bbox"]).intersects(r):
                lines.append(t)
    return " | ".join(dict.fromkeys(lines))


def figure_block(pdf, page_no: int, bbox, caption: str) -> dict | None:
    try:
        labels = figure_text(pdf[page_no - 1], bbox)
    except Exception:  # noqa: BLE001
        labels = ""
    if not labels and not caption:
        return None                                   # pure image with no caption: nothing searchable
    return {"kind": "figure", "page": page_no, "bbox": bbox, "caption": caption, "text": labels}


# --------------------------------------------------------------------------- PyMuPDF backend
_HEADING_NUM = re.compile(r"^(\d+(\.\d+)*)\s+[A-Z]")


def _runkey(text: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", "", text or ""))


def _running_texts(pdf) -> set[str]:
    """Text that repeats in the top/bottom band of many pages = running header/footer."""
    seen: Counter = Counter()
    for page in pdf:
        H = page.rect.height
        keys = set()
        for b in page.get_text("blocks"):
            x0, y0, x1, y1, text = b[:5]
            if y1 < H * 0.11 or y0 > H * 0.89:
                keys.add(_runkey(text))
        seen.update(keys)
    n = pdf.page_count
    return {k for k, c in seen.items() if n >= 2 and c >= max(2, 0.4 * n)}


def parse_pymupdf(path: Path) -> tuple[list[dict], int]:
    import pymupdf
    # pymupdf_layout (pulled in by pymupdf4llm) runs an ONNX model inside find_tables: ~18x slower on ruled
    # datasheet tables with identical results, so the classic detector is used here.
    if hasattr(pymupdf, "_layout_enabled"):
        pymupdf._layout_enabled = False
    if hasattr(pymupdf, "no_recommend_layout"):
        pymupdf.no_recommend_layout()

    blocks: list[dict] = []
    with pymupdf.open(path) as pdf:
        running = _running_texts(pdf)
        for pno, page in enumerate(pdf, 1):
            H = page.rect.height
            page_blocks = []
            tabs = page.find_tables()
            rects = []
            for t in tabs.tables:
                data = [[_clean(c) for c in row] for row in t.extract()]
                if not data or len(data[0]) < 2:
                    continue
                rects.append(pymupdf.Rect(t.bbox))
                rboxes = [list(r.bbox) for r in t.rows]
                header, rows, boxes = data[0], data[1:], rboxes[1:]
                if getattr(t.header, "external", False):
                    header, rows, boxes = [_clean(n) for n in t.header.names], data, rboxes
                page_blocks.append({"kind": "table", "page": pno, "bbox": list(t.bbox), "header": header,
                                    "rows": rows, "row_locs": [{"page": pno, "bbox": b} for b in boxes],
                                    "caption": "", "_raw_header_is_bold": _row_is_bold(page, rboxes[0] if rboxes else None)})
            for b in page.get_text("dict")["blocks"]:
                if b.get("type") != 0:
                    continue
                r = pymupdf.Rect(b["bbox"])
                if r.y1 < H * 0.055 or r.y0 > H * 0.95:          # running header / footer
                    continue
                if any(r.intersects(tr) and (r & tr).get_area() > 0.5 * r.get_area() for tr in rects):
                    continue
                spans = [s for ln in b["lines"] for s in ln["spans"] if s["text"].strip()]
                if not spans:
                    continue
                text = _clean(" ".join(" ".join(s["text"] for s in ln["spans"]) for ln in b["lines"]))
                if (r.y1 < H * 0.11 or r.y0 > H * 0.89) and _runkey(text) in running:
                    continue
                size = max(s["size"] for s in spans)
                bold = all(("bold" in s["font"].lower()) or (s["flags"] & 16) for s in spans)
                if bold and re.match(r"^(Table|Figure)\s+\d+", text):
                    kind = "caption"
                elif (bold and size >= 10.5 and len(text) < 140) or (_HEADING_NUM.match(text) and bold):
                    kind = "heading"
                else:
                    kind = "text"
                page_blocks.append({"kind": kind, "page": pno, "bbox": [round(v, 1) for v in b["bbox"]], "text": text})
            page_blocks.sort(key=lambda x: (round(x["bbox"][1]), x["bbox"][0]))
            blocks.extend(page_blocks)
        return blocks, pdf.page_count


def _row_is_bold(page, bbox):
    if not bbox:
        return False
    import pymupdf
    spans = [s for b in page.get_text("dict", clip=pymupdf.Rect(bbox))["blocks"] if b.get("type") == 0
             for ln in b["lines"] for s in ln["spans"] if s["text"].strip()]
    return bool(spans) and all(("bold" in s["font"].lower()) or (s["flags"] & 16) for s in spans)


# --------------------------------------------------------------------------- table post-processing
def _cap_key(c: str) -> str:
    c = re.sub(r"\s*\(?\b(?:continued|cont'd|cont\.)\)?\s*$", "", (c or "").strip(), flags=re.I)
    return c.lower()


def _pymupdf_table_at(path: Path, page_no: int, bbox) -> dict | None:
    """Re-read one table region with PyMuPDF (used when Docling's column count disagrees across pages)."""
    import pymupdf
    if hasattr(pymupdf, "_layout_enabled"):
        pymupdf._layout_enabled = False
    with pymupdf.open(path) as pdf:
        page = pdf[page_no - 1]
        target = pymupdf.Rect(bbox) if bbox else page.rect
        best, best_area = None, 0.0
        for t in page.find_tables().tables:
            area = (pymupdf.Rect(t.bbox) & target).get_area()
            if area > best_area:
                best, best_area = t, area
        if best is None:
            return None
        data = [[_clean(c) for c in row] for row in best.extract()]
        if not data or len(data[0]) < 2:
            return None
        rboxes = [list(r.bbox) for r in best.rows]
        return {"kind": "table", "page": page_no, "bbox": list(best.bbox), "header": data[0], "rows": data[1:],
                "row_locs": [{"page": page_no, "bbox": b} for b in rboxes[1:]], "caption": ""}


def _header_like(cells) -> bool:
    """Column labels ('Bus | Boundary address | Peripheral'), not a data row ('fSPI | ... | 10 | MHz', '43 | PB7 | -')."""
    if not cells:
        return False
    vals = [_clean(c) for c in cells]
    return all(v and v not in ("-", "–", "—") and not re.match(r"[-+±−]?\d|0x", v, re.I) for v in vals)


def attach_captions_and_merge(blocks: list[dict], repair=None) -> list[dict]:
    """repair(page, bbox) -> table block: optional second reading of a continuation whose column count differs."""
    out: list[dict] = []
    for b in blocks:
        if b["kind"] != "table":
            out.append(b)
            continue
        # caption = nearest preceding caption-like block on the same page, never reaching past the previous table
        if not b.get("caption"):
            for prev in reversed(out[-4:]):
                if prev["kind"] == "table":
                    break
                if prev["page"] == b["page"] and prev["kind"] in ("caption", "text", "heading") \
                        and _CAPTION_RE.match(prev["text"]) and len(prev["text"]) < 160:
                    b["caption"] = prev["text"]
                    break
        # previous table; only captions, or short notes under it on its own last page, may sit in between
        prev_i = next((i for i in range(len(out) - 1, -1, -1) if out[i]["kind"] == "table"), None)
        between = out[prev_i + 1:] if prev_i is not None else []
        prev_tbl = None
        if prev_i is not None and all(x["kind"] == "caption" or (x["page"] == out[prev_i]["page_end"]
                                                                  and len(x.get("text", "")) < 200) for x in between):
            prev_tbl = out[prev_i]
        first_on_page = prev_tbl is not None and not any(x["page"] == b["page"] and x["kind"] != "caption" for x in between)
        ncols = len(b["header"] or (b["rows"][0] if b["rows"] else []))
        continues = (prev_tbl is not None and prev_tbl["page_end"] == b["page"] - 1 and first_on_page
                     and (not b.get("caption") or _cap_key(b["caption"]) == _cap_key(prev_tbl["caption"])))
        if continues and ncols != len(prev_tbl["header"]) and repair is not None:
            try:
                nb = repair(b["page"], b["bbox"])
            except Exception:  # noqa: BLE001
                nb = None
            if nb and len(nb["header"] or []) == len(prev_tbl["header"]):
                b, ncols = nb, len(nb["header"])
        if continues and ncols != len(prev_tbl["header"]) and _header_like(b["header"]):
            continues = False                     # a different table with its own header that starts the page
        if continues and ncols != len(prev_tbl["header"]):
            # same table, but the parser saw a different column count: keep it apart, and never promote a data row
            b["caption"] = (prev_tbl["caption"] or f"Table on page {prev_tbl['page']}") + " (continued)"
            if b["header"]:                       # a continuation has no header of its own: that row is data
                b["rows"] = [b["header"], *b["rows"]]
                b["row_locs"] = [{"page": b["page"], "bbox": None}, *b["row_locs"]]
            b["header"] = [f"Column {i + 1}" for i in range(ncols)]
            continues = False
        if continues:
            if b["header"] and _norm_row(b["header"]) == _norm_row(prev_tbl["header"]):
                extra_rows, extra_locs = b["rows"], b["row_locs"]                     # repeated header: drop it
            elif b["header"]:
                hdr_loc = {"page": b["page"], "bbox": None}
                extra_rows, extra_locs = [b["header"], *b["rows"]], [hdr_loc, *b["row_locs"]]  # header was a data row
            else:
                extra_rows, extra_locs = b["rows"], b["row_locs"]
            prev_tbl["rows"].extend(extra_rows)
            prev_tbl["row_locs"].extend(extra_locs)
            prev_tbl["page_end"] = b["page"]
            prev_tbl["merged_pages"].append(b["page"])
            prev_tbl.setdefault("page_bboxes", {})[b["page"]] = b["bbox"]
            continue
        if not b["header"]:
            b["header"], b["rows"], b["row_locs"] = b["rows"][0], b["rows"][1:], b["row_locs"][1:]
        b["page_end"] = b["page"]
        b["merged_pages"] = [b["page"]]
        b["page_bboxes"] = {b["page"]: b["bbox"]}
        out.append(b)
    return out


# --------------------------------------------------------------------------- chunking
def _md_row(cells) -> str:
    return "| " + " | ".join(_clean(c).replace("|", "/") or "-" for c in cells) + " |"


def _bbox_list(locs) -> list[dict]:
    by_page: dict[int, list] = {}
    for loc in locs:
        by_page.setdefault(loc["page"], []).append(loc.get("bbox"))
    return [{"page": p, "bbox": _union(bs)} for p, bs in sorted(by_page.items()) if _union(bs)]


def chunk_blocks(doc_id: int, blocks: list[dict], part_label: str) -> tuple[int, int]:
    section = "Front matter"
    buf: list[dict] = []
    n_chunks = n_tables = 0

    def flush():
        nonlocal buf, n_chunks
        if not buf:
            return
        body = "\n".join(b["text"] for b in buf)
        text = f"[{part_label}] Section: {section}\n{body}"
        locs = [{"page": b["page"], "bbox": b["bbox"]} for b in buf]
        store.add_chunk(doc_id, min(b["page"] for b in buf), max(b["page"] for b in buf), section, "prose",
                        text, _bbox_list(locs), tokenize(text))
        n_chunks += 1
        buf = []

    for b in blocks:
        if b["kind"] == "heading":
            flush()
            section = b["text"]
            continue
        if b["kind"] == "figure":
            flush()
            cap = b.get("caption") or f"Figure on page {b['page']}"
            text = f"[{part_label}] Section: {section}\nFigure: {cap}\nDiagram labels: {b['text'] or '(no text in figure)'}"
            store.add_chunk(doc_id, b["page"], b["page"], section, "prose", text,
                            _bbox_list([{"page": b["page"], "bbox": b["bbox"]}]), tokenize(text))
            n_chunks += 1
            continue
        if b["kind"] in ("text", "caption"):
            if b["kind"] == "caption" or (_CAPTION_RE.match(b["text"]) and len(b["text"]) < 120):
                continue                                 # captions travel with their table; lead-in paragraphs stay
            words = sum(len(x["text"].split()) for x in buf) + len(b["text"].split())
            if buf and words > config.PROSE_MAX_WORDS:
                flush()
            buf.append(b)
            continue
        # ---- table
        flush()
        header = [_clean(h) for h in b["header"]]
        rows = [[_clean(c) for c in r] + [""] * (len(header) - len(r)) for r in b["rows"]]
        caption = b.get("caption") or f"Table on page {b['page']}"
        # rows without a bbox inherit the table's box on their page
        locs = [{"page": loc["page"], "bbox": loc.get("bbox") or b["page_bboxes"].get(loc["page"])} for loc in b["row_locs"]]
        table_id = store.add_table(doc_id, b["page"], b["page_end"], section, caption, header, rows, locs)
        n_tables += 1
        head = f"[{part_label}] Table: {caption}\nSection: {section}\n{_md_row(header)}\n|{'---|' * len(header)}"
        start, group, words = 0, [], 0
        for i, r in enumerate(rows):
            w = len(" ".join(r).split())
            if group and words + w > config.TABLE_MAX_WORDS:
                _emit_table_chunk(doc_id, section, table_id, head, header, rows, locs, start, i)
                n_chunks += 1
                start, words = i, 0
                group = []
            group.append(r)
            words += w
        if rows:
            _emit_table_chunk(doc_id, section, table_id, head, header, rows, locs, start, len(rows))
            n_chunks += 1
    flush()
    store.commit()
    return n_chunks, n_tables


def _emit_table_chunk(doc_id, section, table_id, head, header, rows, locs, start, end):
    body = "\n".join(_md_row(r) for r in rows[start:end])
    text = f"{head}\n{body}"
    sel = locs[start:end]
    pages = [loc["page"] for loc in sel] or [0]
    store.add_chunk(doc_id, min(pages), max(pages), section, "table", text, _bbox_list(sel), tokenize(text),
                    table_id=table_id, meta={"row_start": start, "row_end": end, "header": header})


# --------------------------------------------------------------------------- documents
PART_PAGES = 2            # family members / variants are printed in the title, device table and ordering info
_LIST_GAP = re.compile(r"[\s,;&/]*(?:(?:and|or)\s+)?(?:the\s+)?[\s,;&/]*", re.I)


def _first_pages_text(path: Path | None, blocks: list[dict], pages: int = PART_PAGES) -> str:
    """Raw text of the first pages. PyMuPDF text keeps running headers ('ULN2002A, ULN2003A, ULN2003AI ...'),
    which the layout parsers drop as page furniture; the parsed blocks are the fallback."""
    if path is not None:
        try:
            import pymupdf
            with pymupdf.open(path) as pdf:
                return "\n".join(pdf[i].get_text() for i in range(min(pages, pdf.page_count)))
        except Exception:  # noqa: BLE001
            pass
    out = []
    for b in blocks:
        if (b.get("page") or 1) > pages:
            continue
        if b.get("kind") == "table":
            out += [" | ".join(str(c) for c in row if c) for row in [b.get("header") or [], *(b.get("rows") or [])]]
            out.append(b.get("caption") or "")
        else:
            out.append(b.get("text") or b.get("caption") or "")
    return "\n".join(out)


def _similar(a: str, b: str) -> bool:
    """Same-length keys differing in <= 2 same-class characters (ST3485EB/EC, 24LC256/24AA256, BQ24074/BQ24072)."""
    if len(a) != len(b) or a[0] != b[0]:
        return False
    diffs = [(x, y) for x, y in zip(a, b) if x != y and "?" not in (x, y)]
    return (0 < len(diffs) <= 2 and 3 * len(diffs) <= len(a)
            and all(x.isdigit() == y.isdigit() for x, y in diffs))


def _other_line(a: str, b: str) -> bool:
    """ESP32 vs ESP32-C3 / ESP32-C3FH4, LM358 vs LM358LV: a different device that only shares a prefix."""
    from .tokenizer import _DISTINCT_LINE_RE, _DISTINCT_SUFFIX, _wm
    s, l = (a, b) if len(a) <= len(b) else (b, a)
    if len(s) == len(l) or not _wm(l[:len(s)], s):
        return False
    rest = l[len(s):]
    return bool((re.fullmatch(r"[A-Z]+\d+", s) and _DISTINCT_LINE_RE.fullmatch(rest)) or rest in _DISTINCT_SUFFIX)


def doc_parts_from_text(text: str, stem: str) -> list[str]:
    """Parts a datasheet covers, from the text of its first pages and its file name (stem 'SHT3x-DIS_sensirion').

    The file's own part comes first. Registered too: its ordering codes and variants (2N7002LT1G, M24C64-R,
    LD1117C), family members the datasheet lists next to it (LM358 / LM2904 / LM258, NE555 / SA555 / SE555,
    ADS1113 / ADS1114 / ADS1115), and close siblings it repeats (ST3485EC, SN65HVD231). Parts merely mentioned
    ('Please use MCP2561', 'upgraded model: ESP8684', 'replacement for the PCA82C250', 'PT100 RTD') are not.
    A wildcard family name (ADS111x, MSP430G2x53, TL07x) is registered only when the pages do not list its
    members; when they do, the members are registered instead, so ADS1118 does not resolve to the ADS111x sheet."""
    from .tokenizer import _part_match, _pkey, _scan_parts, _wm

    def key(n):
        return _pkey(n)[0]

    def clean(n):
        # '2N7002L/D', 'BSS138/D' (onsemi publication numbers), 'ACS712-DS' (Allegro document id)
        return re.sub(r"(?:/[A-Za-z]|-DS)$", "", n)

    head = stem.split("_")[0]
    prim = [clean(n) for n, _s, _e in _scan_parts(head)]
    # candidates with counts, first printed form, and list groups ('LM393B, LM2903B, LM193, LM293, LM393 and LM2903')
    lines = re.sub(r"([,/])[ \t]*\n\s*", r"\1 ", normalize(text)).splitlines()
    count: Counter = Counter()
    shown: dict[str, str] = {}
    groups: list[set] = []
    for line in lines:
        hits = sorted(((clean(n), s, e) for n, s, e in _scan_parts(line)), key=lambda h: h[1])
        grp: set = set()
        prev_end = None
        for n, s, e in hits:
            k = key(n)
            if len(k) < 3:
                continue
            count[k] += 1
            shown.setdefault(k, n)
            if prev_end is not None and (s <= prev_end or _LIST_GAP.fullmatch(line[prev_end:s])):
                grp.add(k)
            else:
                if len(grp) > 1:
                    groups.append(grp)
                grp = {k}
            prev_end = max(e, prev_end or 0)
        if len(grp) > 1:
            groups.append(grp)
    if prim:
        P = prim[0]
    elif count:
        P = shown[count.most_common(1)[0][0]]
    else:
        return [head]
    pk = key(P)
    shown[pk] = P

    def related(a, b):
        return _part_match(a, b, lenient=True) or _part_match(b, a, lenient=True)

    roots = [P] + [shown[k] for k in count if "?" in k and related(shown[k], P)]
    acc = {pk}
    for k in count:
        if _other_line(k, pk) or (pk.startswith(k) and len(pk) - len(k) >= 2):
            continue                                           # ESP32-C3 in the ESP32 sheet; bare 'MSP430', 'STM32'
        if any(related(shown[k], r) for r in roots):
            acc.add(k)
        elif _similar(k, pk) and (count[k] >= 2 or any(k in g and (g & acc or pk in g) for g in groups)):
            acc.add(k)
    for _ in range(2):                                         # members listed with an accepted part
        for g in groups:
            if g & acc:
                acc |= {k for k in g if not any(_other_line(k, a) for a in acc)}
    for k in count:                                            # ordering codes of accepted members (2V7002LT1G)
        if k not in acc and not pk.startswith(k) and not any(_other_line(k, a) for a in acc) and any(
                _part_match(shown[k], shown[a], lenient=True) for a in acc):
            acc.add(k)

    def cut(printed: str, nkey: int) -> int:
        """Index into a printed name just after its first `nkey` key characters."""
        i = 0
        while i < len(printed) and len(key(printed[:i])) < nkey:
            i += 1
        return i

    # wildcard family names: registered only when the pages list none of the members they stand for
    derived: dict[str, str] = {}
    for w in [a for a in acc if "?" in a]:
        wseps = _pkey(shown[w])[1]
        explicit = [a for a in acc if "?" not in a and count[a]]
        # members printed in full: ADS1113 for ADS111x, MSP430G2553IPW28 for MSP430G2x53, SHT31 for SHT3x-DIS
        # (the rest of that name follows a separator); not TL072 for TL07xC, which names the C grade
        members = [a for a in explicit if (len(a) >= len(w) and _wm(a[:len(w)], w))
                   or (len(a) < len(w) and len(a) in wseps and _wm(w[:len(a)], a))]
        if members:
            acc.discard(w)
            for m in members:                                   # MSP430G2553IPW28 -> member MSP430G2553
                if len(m) - len(w) >= 3 and m[len(w)].isalpha() and "#" not in m:
                    i = cut(shown[m], len(w))
                    derived[key(shown[m][:i])] = shown[m][:i]
            continue
        # members of the family printed without this suffix (TL071/TL072/TL074 for TL07xC; ULN2002A/3A/4A for
        # ULN200xAN): the pattern stands for exactly those, so register TL071C, TL072C, TL074C instead
        k_w = w.rindex("?") + 1
        fam = {a[:k_w]: a for a in explicit if len(a) >= k_w and _wm(a[:k_w], w[:k_w])}
        if fam:
            acc.discard(w)
            tail = shown[w][cut(shown[w], k_w):]
            for a in fam.values():
                n = shown[a][:cut(shown[a], k_w)] + tail
                derived[key(n)] = n
    for k, n in derived.items():
        if k not in acc:
            acc.add(k)
            shown[k] = n
            count[k] = count.get(k, 0)
    if derived:                                                # drop the ordering codes now covered by a base
        acc = {a for a in acc if not any(d != a and a.startswith(d) and len(a) - len(d) >= 3 for d in derived)}
    order = sorted(acc - {pk}, key=lambda k: (-count[k], shown[k]))
    return [P] + [shown[k] for k in order]


def detect_parts(path: Path, blocks: list[dict]) -> list[str]:
    """Part numbers a datasheet covers (the file's own part first); see doc_parts_from_text()."""
    path = Path(path)
    return doc_parts_from_text(_first_pages_text(path, blocks), path.stem)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ingest_pdf(path, parser: str = "auto", embed: bool = True, log=print) -> dict:
    path = Path(path)
    digest = sha256(path)
    existing = store.doc_by_sha(digest)
    if existing:
        log(f"= {path.name}: already ingested (doc {existing['doc_id']})")
        return dict(existing) | {"skipped": True}
    dest = config.PDF_DIR / path.name
    if dest.exists() and path.resolve() != dest.resolve() and sha256(dest) != digest:
        dest = config.PDF_DIR / f"{path.stem}_{digest[:8]}{path.suffix}"   # never overwrite another datasheet
    if path.resolve() != dest.resolve():
        shutil.copy2(path, dest)
    t0 = time.perf_counter()
    used = parser
    blocks, pages = [], 0
    if parser in ("auto", "docling"):
        try:
            blocks, pages = parse_docling(dest, log)
            used = "docling"
        except Exception as e:  # noqa: BLE001
            if parser == "docling":
                raise
            log(f"! Docling failed on {path.name} ({type(e).__name__}: {e}); falling back to PyMuPDF")
            blocks = []
    if not blocks:
        blocks, pages = parse_pymupdf(dest)
        used = "pymupdf"
    repair = (lambda pg, bb: _pymupdf_table_at(dest, pg, bb)) if used == "docling" else None
    blocks = attach_captions_and_merge(blocks, repair=repair)
    parts = detect_parts(path, blocks)
    doc_id = store.add_doc(filename=path.name, path=str(dest), title=parts[0], parts=parts, pages=pages,
                           sha256=digest, parser=used, n_tables=0, n_chunks=0)
    n_chunks, n_tables = chunk_blocks(doc_id, blocks, parts[0])
    secs = round(time.perf_counter() - t0, 1)
    store.update_doc(doc_id, n_chunks=n_chunks, n_tables=n_tables, ingest_seconds=secs)
    log(f"+ {path.name}: {pages} pages, {n_tables} tables, {n_chunks} chunks via {used} in {secs}s; parts={parts}")
    if embed:
        try:
            embed_missing(log=log)
        except Exception as e:  # noqa: BLE001  (keyword search still works; vectors are retried at next start)
            log(f"! embedding failed ({type(e).__name__}: {e}); vector search will catch up later")
    return store.get_doc(doc_id)


def embed_missing(log=print) -> int:
    from . import llm

    todo = store.chunks_without_vectors()
    if not todo:
        return 0
    if not llm.health().get("embed"):
        log("! Embedding model not available; vector search disabled until `python -m core.ingest --embed`")
        return 0
    vecs = llm.embed([c["text"] for c in todo], kind="document")
    store.add_vectors(zip([c["chunk_id"] for c in todo], vecs))
    log(f"  embedded {len(todo)} chunks")
    return len(todo)


if __name__ == "__main__":
    args = sys.argv[1:]
    parser = "auto"
    if "--pymupdf" in args:
        parser, args = "pymupdf", [a for a in args if a != "--pymupdf"]
    if "--embed" in args:
        embed_missing()
        args = [a for a in args if a != "--embed"]
    files = []
    for a in args:
        p = Path(a)
        files += sorted(p.glob("*.pdf")) if p.is_dir() else [p]
    for f in files:
        ingest_pdf(f, parser=parser)
