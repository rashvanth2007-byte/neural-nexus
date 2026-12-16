"""Cross-pin voltage compatibility check (VTX-T3-04 Tier B): "Can I drive PA5 with a 5 V signal?"

No LLM. Two rows are read from the datasheet tables and both are cited:
  1. the pin's row in a pin-definition table -> its I/O structure (FT, TC, TTa, ...) or I/O type
  2. the absolute-maximum input-voltage row for that structure ("Input voltage on FT pins | VSS - 0.3 | VDD + 4.0")
The applied voltage is compared with that maximum (VDD / VDDIO in the limit is the supply the question gives, else
3.3 V, stated in the answer). Anything not found in the tables -> None, and the normal pipeline answers instead.
"""
from __future__ import annotations

import re

from . import store

_VOLT = re.compile(r"(?i)(?<![\w.])(\d+(?:\.\d+)?)\s*-?\s*v(?:olts?)?\b")
_ASK = re.compile(r"(?i)\b(connect|connecting|apply|applying|drive|driving|feed|feeding|tolerant|tolerate|safe|"
                  r"compatible|compatibility|interface|signal|logic|level|input|wire|hook)\b")
_SUPPLY = re.compile(r"(?i)(\d+(?:\.\d+)?)\s*v\s*(?:supply|vdd|vddio|vcc|powered|power)|"
                     r"(?:vdd|vddio|vcc|supply|powered\s+(?:at|from|by))\s*(?:=|of|at|is)?\s*(\d+(?:\.\d+)?)\s*v")
DEFAULT_SUPPLY = 3.3


def _num(s: str) -> float | None:
    m = re.search(r"[-+]?\d+(?:\.\d+)?", (s or "").replace("−", "-").replace(",", "."))
    return float(m.group(0)) if m else None


def _limit(expr: str, supply: float) -> float | None:
    """'5.5' -> 5.5 ; 'VDD + 4.0' -> supply + 4.0 ; 'VDDIO + 0.3' -> supply + 0.3."""
    e = (expr or "").replace("−", "-").replace(" ", "").upper()
    m = re.fullmatch(r"V(?:DD|DDIO|CC|IO)[A-Z0-9]*([+-]\d+(?:\.\d+)?)?V?", e)
    if m:
        return round(supply + (float(m.group(1)) if m.group(1) else 0.0), 3)
    return _num(e) if re.fullmatch(r"[+-]?\d+(?:\.\d+)?V?", e) else None


def _col(header, *names) -> int | None:
    for i, h in enumerate(header or []):
        hl = (h or "").lower()
        if any(n in hl for n in names):
            return i
    return None


def _pin_row(question: str, doc_ids) -> tuple[dict, list[str], int] | None:
    """(table, row, row index) of the pin named in the question, from a pin-definition table."""
    words = {w.upper() for w in re.findall(r"\b[A-Za-z][A-Za-z0-9_]{1,15}\b", question)}
    nums = set(re.findall(r"(?i)\bpin\s*(?:#|no\.?|number)?\s*(\d{1,3})\b", question))
    found = {}
    for t0 in store.list_tables():
        if doc_ids and t0["doc_id"] not in doc_ids:
            continue
        t = store.get_table(t0["table_id"])
        hdr = t.get("header") or []
        name_c = _col(hdr, "pin name", "name", "signal")
        if name_c is None or not re.search(r"(?i)\bpin", " ".join(hdr) + " " + (t.get("caption") or "")):
            continue
        num_c = _col(hdr, "pin", "number", "no.")
        num_c = None if num_c == name_c else num_c
        for i, row in enumerate(t["rows"]):
            if len(row) <= name_c:
                continue
            names = {x.strip().upper() for x in re.split(r"[/,\s]+", row[name_c] or "") if x.strip()}
            hit = names & words and not names & {"VDD", "VSS", "GND"} - words
            if not hit and nums and num_c is not None and len(row) > num_c and (row[num_c] or "").strip() in nums:
                hit = True
            if hit and t["doc_id"] not in found:
                found[t["doc_id"]] = (t, row, i)
    for d in doc_ids or found:                          # best-ranked datasheet first
        if d in found:
            return found[d]
    return None


def _structure(t: dict, row: list[str]) -> str:
    hdr = t.get("header") or []
    c = _col(hdr, "structure", "i/o level", "io level", "tolerance")
    if c is None:
        c = _col(hdr, "i/o type", "type")
    return (row[c] if c is not None and len(row) > c else "").strip()


def _vin_rows(doc_id: int):
    """Absolute-maximum input voltage rows: (table, row, text, max cell)."""
    out = []
    for t0 in store.list_tables(doc_id):
        t = store.get_table(t0["table_id"])
        hdr = t.get("header") or []
        cap = (t.get("caption") or "") + " " + (t.get("section") or "")
        if not re.search(r"(?i)absolute|voltage characteristics|maximum ratings", cap):
            continue
        max_c = _col(hdr, "max")
        if max_c is None:
            continue
        for row in t["rows"]:
            text = " ".join(row)
            if len(row) > max_c and re.search(r"(?i)\bVIN\b|input voltage|voltage (?:at|on) any (?:interface|i/o|input|other)|"
                                              r"voltage on (?:any )?(?:i/o|input|digital)", text):
                out.append((t, row, text, row[max_c]))
    return out


def _pick_vin(rows, struct: str):
    s = struct.upper()
    if s and s not in ("-", "I/O", "I", "O"):
        for r in rows:                                    # "Input voltage on FT pins"
            if re.search(rf"(?i)\bon\s+{re.escape(s)}\b", r[2]) or re.search(rf"(?i)\b{re.escape(s)}\s+pins?\b", r[2]):
                return r
    for r in rows:                                        # "... any other pin" / "any interface pin"
        if re.search(r"(?i)any (?:other|interface|i/o|input)", r[2]):
            return r
    return rows[0] if len(rows) == 1 else None


def wants_check(question: str) -> float | None:
    """The applied voltage when the question asks whether a voltage may be put on a pin, else None."""
    if not re.search(r"(?i)\bpins?\b|\bP[A-K]\d{1,2}\b|\bGPIO", question) or not _ASK.search(question):
        return None
    sup = _SUPPLY.search(question)
    volts = [float(m.group(1)) for m in _VOLT.finditer(question)
             if not (sup and m.start() >= sup.start() and m.end() <= sup.end())]
    return max(volts) if volts else None


def check(question: str, doc_ids=None, cite=None) -> dict | None:
    applied = wants_check(question)
    if applied is None:
        return None
    pin = _pin_row(question, doc_ids)
    if not pin:
        return None
    t, row, idx = pin
    struct = _structure(t, row)
    vin = _pick_vin(_vin_rows(t["doc_id"]), struct)
    if not vin:
        return None
    sup = _SUPPLY.search(question)
    supply = float(sup.group(1) or sup.group(2)) if sup else DEFAULT_SUPPLY
    limit = _limit(vin[3], supply)
    if limit is None:
        return None
    hdr = t.get("header") or []
    name_c = _col(hdr, "pin name", "name", "signal")
    pin_name = row[name_c] if name_c is not None else "the pin"
    ok = applied <= limit
    uses_supply = bool(re.search(r"(?i)V(DD|DDIO|CC)", vin[3]))
    rail = re.search(r"(?i)V(DDIO|DD|CC|IO)", vin[3])
    rail = rail.group(0).upper() if rail else "VDD"
    basis = (f"{rail} = {supply:g} V {'(given)' if sup else '(assumed; name your supply to change it)'}"
             if uses_supply else "")
    lim_txt = vin[3].strip() + ("" if re.search(r"(?i)v\s*$", vin[3].strip()) else " V")
    if uses_supply:
        lim_txt += f" = {limit:g} V"
    yes_no = ""
    if re.search(r"(?i)toleran", question):
        yes_no = ("Yes. " if ok else "No. ")
    answer = (f"{yes_no}{'OK' if ok else 'CONFLICT'}: {applied:g} V on {pin_name} "
              f"{'is within' if ok else 'exceeds'} its absolute maximum input {lim_txt} "
              f"(I/O structure {struct or 'not stated'}{', ' + basis if basis else ''}). "
              + ("Absolute maximum is a damage limit, not an operating level; check VIH/VIL for logic levels."
                 if ok else f"Do not connect it directly: use a level shifter or divider to {min(limit, supply):g} V."))
    doc = store.get_doc(t["doc_id"]) or {}
    cites = []
    if cite:
        chunks = store.all_chunks()
        for tab, r in ((t, row), (vin[0], vin[1])):
            i = tab["rows"].index(r)
            mine = [c for c in chunks if c.get("table_id") == tab["table_id"]]
            chunk = next((c for c in mine if ((c.get("meta") or {}).get("row_start") or 0) <= i
                          < ((c.get("meta") or {}).get("row_end") or 10 ** 9)), mine[0] if mine else None)
            if chunk:
                d = store.get_doc(chunk["doc_id"]) or {}
                chunk = {**chunk, "doc_title": d.get("title"), "doc_path": d.get("path")}
                try:
                    cites.append(cite(chunk, " | ".join(x for x in r if x)))
                except Exception:  # noqa: BLE001
                    pass
    return {"status": "verified", "stage": "pincheck", "answer": answer, "citations": cites,
            "pincheck": {"pin": pin_name, "structure": struct, "applied_v": applied, "limit_v": limit,
                         "limit_text": vin[3], "supply_v": supply, "ok": ok, "doc": doc.get("title")}}
