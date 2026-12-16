"""Chat route for live question (2): "generate a C #define header / Verilog localparam block for <register>".

No LLM: the table is found by the normal hybrid retrieval (with its refusal gates, so a fake register is refused),
then core/export.py turns the extracted table into code. Every value is copied from the table, never generated.
"""
from __future__ import annotations

import re
import time

from . import config, export, store
from .cite import citation

_VERILOG = re.compile(r"(?i)\bverilog\b|\blocalparams?\b|\bsystem\s*verilog\b|\bhdl\b")
_C = re.compile(r"(?i)#\s*define|\bc\s*header|\bheader\s*file|\bc\s*macros?\b|\b\.h\b")
_GEN_VERB = re.compile(r"(?i)\b(generate|auto-?generate|create|write|make|produce|give|export|emit)\b")
_GEN_OBJ = re.compile(r"(?i)\b(header|macros?|defines?|code|params?|parameters)\b")

# Words that only describe the requested output format; removed before retrieval so the evidence gate does not
# refuse because "verilog" or "header" is not in the datasheet.
_FORMAT_WORDS = re.compile(
    r"(?i)#\s*define\w*|\b(please|can|could|you|me|us|generate|auto-?generate|create|write|make|produce|give|export|"
    r"emit|ready|to|paste|ready-to-paste|a|an|the|for|of|from|with|that|this|its|c|header|headers|file|"
    r"defines?|verilog|system|systemverilog|hdl|localparams?|params?|parameters|macros?|block|code|snippet|"
    r"constants?|and|or|in|using|based|on)\b")
_PREFER = (("register", re.compile(r"(?i)\bregisters?\b|\bbit[- ]?fields?\b|\bbits?\b|_CR\d|_SR\b|\bCTRL")),
           ("memory-map", re.compile(r"(?i)\bmemory[- ]?map\b|\bbase\s*address|\baddress(es)?\b|\bperipherals?\b")),
           ("pinout", re.compile(r"(?i)\bpins?\b|\bpinout\b|\bpin[- ]?map")))


def wants_code(question: str) -> str | None:
    """'verilog', 'c' or None. 'both' is never returned: the answer always carries both, this picks the tab shown."""
    if _VERILOG.search(question):
        return "verilog"
    if _C.search(question) or (_GEN_VERB.search(question) and _GEN_OBJ.search(question)):
        return "c"
    return None


def retrieval_query(question: str) -> str:
    q = _FORMAT_WORDS.sub(" ", question)
    q = re.sub(r"(?<![\w])-+|-+(?![\w])", " ", re.sub(r"[?!.,:;]+", " ", q))   # dashes left by "ready-to-paste"
    return re.sub(r"\s+", " ", q).strip()


def _table_text(t: dict) -> str:
    return " ".join([t.get("caption") or "", t.get("section") or "", " ".join(t["header"] or []),
                     " ".join(" ".join(r) for r in t["rows"])]).upper()


def pick_table(question: str, chunks: list[dict], named: list[str]) -> tuple[dict, dict] | None:
    """Best (chunk, table) whose table yields constants, preferring the kind the question asks about and a table
    that literally contains every named register/symbol."""
    want = [k for k, rx in _PREFER if rx.search(question)]
    cands, seen = [], set()
    for rank, c in enumerate(chunks):
        tid = c.get("table_id")
        if not tid or tid in seen:
            continue
        seen.add(tid)
        t = store.get_table(tid)
        if not t or not t.get("header"):
            continue
        d = store.get_doc(t["doc_id"]) or {}
        part = d.get("title") or "PART"
        if not export.items(t, part):
            continue
        k = export.kind(t)
        txt = _table_text(t) + " " + (store.section_text(t["doc_id"], t["section"]) or "").upper()
        has_names = all(n.upper() in txt for n in named)
        score = (0 if has_names else 1, want.index(k) if k in want else len(want), rank)
        cands.append((score, c, t))
    if not cands:
        return None
    cands.sort(key=lambda x: x[0])
    score, c, t = cands[0]
    if named and score[0] == 1:
        return None                      # a register was named but no code-capable table mentions it
    return c, t


def _quote(chunk: dict) -> str:
    for line in (chunk.get("text") or "").split("\n")[1:]:
        if "|" in line and re.search(r"[A-Za-z0-9]", line):
            return line.strip()[:160]
    return (chunk.get("text") or "").split("\n", 1)[0][:160]


def answer_code(question: str, lang: str, ret: dict, t0: float, named: list[str]) -> dict | None:
    picked = pick_table(question, ret.get("chunks") or [], named)
    if not picked:
        return None
    chunk, t = picked
    d = store.get_doc(t["doc_id"]) or {}
    part = d.get("title") or "PART"
    its = export.items(t, part)
    try:
        cit = citation(chunk, _quote(chunk))
    except Exception:  # noqa: BLE001
        cit = {"doc": d.get("title"), "file": d.get("filename"), "doc_id": t["doc_id"], "page": t["page_start"], "section": t["section"],
               "table": t["caption"], "type": "table", "quote": t["caption"], "table_id": t["table_id"]}
    cit["table_id"] = t["table_id"]
    cit["table"] = cit.get("table") or t["caption"]
    k = export.kind(t)
    what = {"register": "bit-field", "memory-map": "base-address", "pinout": "pin"}.get(k, "")
    n = sum(1 for i in its if i["kind"] != "reset" and i["kind"] != "offset")
    return {"question": question, "status": "code",
            "answer": f"{'Verilog localparam' if lang == 'verilog' else 'C #define'} block for {t['caption'] or 'the table'}: "
                      f"{n} {what} constant{'s' if n != 1 else ''}, copied from the table on page "
                      f"{t['page_start']}{'-' + str(t['page_end']) if t['page_end'] != t['page_start'] else ''}.",
            "code": {"lang": lang, "c": export.c_header(t, part), "verilog": export.verilog_params(t, part),
                     "table_id": t["table_id"], "kind": k, "caption": t["caption"]},
            "citations": [cit], "closest": [], "reason": "", "stage": "code",
            "latency_ms": int((time.perf_counter() - t0) * 1000), "retrieval": ret, "debug": {}}


NO_TABLE = "No register, memory-map or pinout table for this was found, so no code was generated."
__all__ = ["wants_code", "retrieval_query", "answer_code", "NO_TABLE", "config"]
