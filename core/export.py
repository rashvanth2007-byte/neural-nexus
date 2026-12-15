"""Deterministic table exports: JSON rows and C header macros. No LLM involved, so nothing is invented."""
from __future__ import annotations

import json
import re

from . import store
from .tokenizer import normalize

_BITS = re.compile(r"^\s*(\d+)\s*(?::\s*(\d+))?\s*$")
_REG_IN = re.compile(r"\(([A-Z][A-Z0-9_]+)\)")
_OFFSET = re.compile(r"Address offset:\s*(0x[0-9A-Fa-f]+)")
_RESET = re.compile(r"Reset value:\s*(0x[0-9A-Fa-f_ ]+?)(?:\s{2,}|$|\n)")


def table_json(t: dict) -> str:
    rows = [dict(zip(t["header"], r)) for r in t["rows"]]
    return json.dumps({"caption": t["caption"], "section": t["section"], "pages": [t["page_start"], t["page_end"]],
                       "columns": t["header"], "rows": rows}, indent=2, ensure_ascii=False)


def _col(header, *names):
    for i, h in enumerate(header):
        if any(n in h.lower() for n in names):
            return i
    return None


def kind(t: dict) -> str:
    h = [x.lower() for x in t["header"]]
    if _col(t["header"], "bit") is not None and _col(t["header"], "name") is not None:
        return "register"
    if _col(t["header"], "address") is not None and _col(t["header"], "peripheral", "register name") is not None:
        return "memory-map"
    if any("pin" in x for x in h):
        return "pinout"
    return "generic"


def _ident(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", normalize(s)).strip("_").upper()


def _src(t: dict, part: str) -> str:
    pages = f"{t['page_start']}" + (f"-{t['page_end']}" if t["page_end"] != t["page_start"] else "")
    return f"{part}: {t['caption']} (datasheet p.{pages})"


def _hex(s: str) -> int:
    return int(re.sub(r"[ _]", "", s), 16)


def items(t: dict, part: str) -> list[dict]:
    """Language-neutral list of constants found in the table. Each item: name, kind, value (int), note.
    kind: offset | reset | pos+width (bit field) | base | pin. Values are copied verbatim from the table."""
    k = kind(t)
    out: list[dict] = []
    if k == "register":
        ctx = f"{t['section']} {t['caption']}"
        m = _REG_IN.search(ctx)
        reg = m.group(1) if m else _ident(t["caption"].split(".")[-1])[:24]
        sec_text = store.section_text(t["doc_id"], t["section"])
        off, rst = _OFFSET.search(sec_text), _RESET.search(sec_text)
        if off:
            out.append({"name": f"{reg}_OFFSET", "kind": "offset", "value": _hex(off.group(1))})
        if rst:
            out.append({"name": f"{reg}_RESET_VALUE", "kind": "reset", "value": _hex(rst.group(1))})
        bi, ni = _col(t["header"], "bit"), _col(t["header"], "name")
        di = _col(t["header"], "desc")
        for r in t["rows"]:
            mb = _BITS.match(r[bi])
            name = re.sub(r"\[.*?\]", "", r[ni]).strip()
            if not mb or not name or name.lower().startswith("reserved"):
                continue
            hi, lo = int(mb.group(1)), int(mb.group(2) or mb.group(1))
            hi, lo = max(hi, lo), min(hi, lo)
            out.append({"name": f"{reg}_{_ident(name)}", "kind": "field", "pos": lo, "width": hi - lo + 1,
                        "bits": r[bi], "note": (r[di] if di is not None else "")[:70]})
    elif k == "memory-map":
        ai = _col(t["header"], "address")
        pi = _col(t["header"], "peripheral", "register name")
        for r in t["rows"]:
            m = re.search(r"0x[0-9A-Fa-f]+", normalize(r[ai]))
            if m and r[pi]:
                out.append({"name": f"{_ident(r[pi])}_BASE", "kind": "base", "value": int(m.group(0), 16)})
    elif k == "pinout":
        ni = _col(t["header"], "pin name", "name")
        pi = _col(t["header"], "pin")
        if ni is not None and pi is not None and pi != ni:
            for r in t["rows"]:
                if re.fullmatch(r"\d+", r[pi] or "") and re.fullmatch(r"[A-Z][A-Z0-9_]*", r[ni] or ""):
                    out.append({"name": f"{_ident(part)}_PIN_{r[ni]}", "kind": "pin", "value": int(r[pi])})
    return out


def c_header(t: dict, part: str) -> str:
    lines = [f"/* {_src(t, part)} */", "/* Generated from the extracted table by Neural Nexus. Values copied verbatim. */"]
    its = items(t, part)
    for it in its:
        n, k = it["name"], it["kind"]
        if k == "offset":
            lines.append(f"#define {n:<28} 0x{it['value']:0{8 if it['value'] > 0xFFFF else 4}X}U")
        elif k == "reset":
            lines.append(f"#define {n:<28} 0x{it['value']:08X}U")
        elif k == "field":
            lines.append(f"#define {n + '_Pos':<28} {it['pos']}U   /* bits {it['bits']}: {it['note']} */")
            lines.append(f"#define {n + '_Msk':<28} (0x{(1 << it['width']) - 1:X}UL << {n}_Pos)")
        elif k == "base":
            lines.append(f"#define {n:<28} 0x{it['value']:08X}UL")
        elif k == "pin":
            lines.append(f"#define {n:<28} {it['value']}U")
    if not its:
        lines.append("/* Not a register, memory-map or pinout table: use the JSON export. */")
    return "\n".join(lines) + "\n"


def verilog_params(t: dict, part: str) -> str:
    """Verilog-2001 localparam block for the same constants as c_header."""
    def vh(v, bits=32):
        h = f"{v:0{bits // 4}X}"
        return f"{bits}'h" + "_".join(h[i:i + 4] for i in range(0, len(h), 4))

    lines = [f"// {_src(t, part)}", "// Generated from the extracted table by Neural Nexus. Values copied verbatim."]
    its = items(t, part)
    for it in its:
        n, k = it["name"], it["kind"]
        if k in ("offset", "reset", "base"):
            lines.append(f"localparam [31:0] {n:<28} = {vh(it['value'])};")
        elif k == "field":
            lines.append(f"localparam integer {n + '_POS':<27} = {it['pos']};   // bits {it['bits']}: {it['note']}")
            lines.append(f"localparam integer {n + '_WIDTH':<27} = {it['width']};")
            lines.append(f"localparam [31:0] {n + '_MSK':<28} = {vh(((1 << it['width']) - 1) << it['pos'])};")
        elif k == "pin":
            lines.append(f"localparam integer {n:<27} = {it['value']};")
    if not its:
        lines.append("// Not a register, memory-map or pinout table: use the JSON export.")
    return "\n".join(lines) + "\n"
