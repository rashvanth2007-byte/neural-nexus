"""Deterministic answer verifier. Code, not the LLM, decides whether an answer may be shown.

An answer passes only if ALL of these hold:
  1. Evidence: at least one quote is a verbatim (normalised) substring of a retrieved chunk, at least
     8 characters and 2 words long. Each valid quote is widened to its atomic fact unit: the whole table
     row (read together with that table's header, caption and section) or the whole sentence.
  2. Values: every number in the answer, with its sign, appears in one evidence unit; when the answer
     gives a unit (mA, MHz, V ...) that same evidence unit carries the unit too. Hex values are compared
     by integer value. Pin / register / bit names must appear (whole-word) in the evidence or the question.
     Numbers spelled out in words are rejected.
  3. Binding: an evidence unit that supplies an answer value must mention the question's subject
     (interface, peripheral, register): an "SPI clock" question can't be answered from the system-clock
     row. If the question names a pin, table rows about a different pin are not evidence. A count
     ("how many GPIO pins") must come from a unit that names what is counted, so a package pin count
     is not passed off as a GPIO count.
  4. Polarity: for yes/no questions, "yes" needs one evidence unit (the pin's own row when a pin is asked
     about, with legend codes such as FT = 5 V tolerant expanded) that states every asked value; "no" must
     be justified by a stated fact from that unit and must not contradict it.
  5. Comparison (the question names parts of two or more datasheets): every value is bound to the part named
     in its clause and must be stated by a quote from THAT part's datasheet; each part gets a value or an
     explicit "not stated"; a stated comparison ("the MCP1700 has the lower ...") must follow from the bound
     values, and one that cannot be checked is refused.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from .textnorm import fold as normalize, match_form
from .tokenizer import GENERIC, PIN_RE, SYNONYMS, Vocab, content_terms, extract_entities, hexes, tokenize

_IDENT_RE = re.compile(r"\b(?:[A-Za-z]+\d[A-Za-z0-9]*|[A-Za-z0-9]+_[A-Za-z0-9_]+|[A-Z]{2,}[a-z]?)\b")
_IGNORE_IDENTS = {"OK", "NO", "YES", "THE", "AND", "NOT", "MHZ", "KHZ", "HZ", "GHZ", "MA", "UA", "MV", "KV", "PF",
                  "NF", "HPA", "RH", "KB", "MB", "IC", "MCU", "LSB", "MSB", "IO", "PCB", "BIT", "BITS", "MAX", "MIN",
                  "TYP", "DC", "AC", "KOHM", "MW", "UW", "DB", "DBM", "PPM", "BPS"}
_PAGE_REF = re.compile(r"\s*\(?\b(?:on\s+)?(?:page|pg\.?|p\.)\s*\d+\)?", re.I)

INTERFACES = {"spi", "qspi", "i2c", "i2s", "uart", "usart", "lpuart", "usb", "adc", "dac", "dma", "pwm", "rtc", "wdg",
              "iwdg", "wwdg", "sdio", "sdmmc", "eth", "ethernet", "wifi", "bluetooth", "ble", "lcd", "jtag", "swd",
              "crc", "rng", "aes", "comp", "opamp", "lptim", "exti", "nvic", "fsmc", "fmc", "sai", "cec", "lin",
              "irda", "smbus", "pmbus", "dcmi", "ltdc", "timer", "watchdog"}
_IFACE_NUM_RE = re.compile(r"(?:tim|usart|uart|spi|i2c|i2s|adc|dac|can|dma|lptim)\d+")

_NUM_WORDS = (r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
              r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|"
              r"thousand|million)")
_UNIT_WORDS = (r"(?:gigahertz|megahertz|kilohertz|hertz|volts?|millivolts?|amps?|amperes?|milliamps?|milliamperes?|"
               r"microamps?|microamperes?|ohms?|kilohms?|watts?|milliwatts?|bits?|bytes?|kilobytes?|degrees?|"
               r"seconds?|milliseconds?|microseconds?|nanoseconds?|percent)")
_SPELLED_RE = re.compile(rf"\b{_NUM_WORDS}(?:[\s-]+(?:and\s+)?{_NUM_WORDS})*\s+{_UNIT_WORDS}\b", re.I)

_UNIT = (r"(?:(?P<pre>[kKMGmunp]?)(?P<base>Hz|V|A|W|ohm|F|bps|baud|bits?|bytes?|LSB|ppm|dBm|dB|hPa|Pa|s|B)"
         r"(?![A-Za-z])|(?P<sym>°C|°F|%))")
_NUM = r"(?<![\w.])(?P<sign>[-+±]?)(?P<num>\d+(?:\.\d+)?)(?!\d)"
_NUM_UNIT_RE = re.compile(_NUM + r"(?:\s*" + _UNIT + ")?")
_UNIT_ANY_RE = re.compile(r"(?<![A-Za-z])" + _UNIT)
# names, not numbers: PA5, TIM1, LD1117#33 and part numbers that start with a digit (2N7002L, 1N4148)
_IDENT_STRIP_RE = re.compile(r"\b[A-Za-z_]+\d+[A-Za-z0-9_]*(?:#\w+)?|\b\d+[A-Za-z]+\d+[A-Za-z0-9_]*(?:#\w+)?")
_HEXTOK_RE = re.compile(r"\b0x[0-9A-Fa-f]+\b")
# 1 200 000 and 4,096 / 1,200,000 are one number (one separator kind per number; 3,3 V stays two digits)
_THOUSANDS_RE = re.compile(r"(?<![\d.,])\d{1,3}([ ,])\d{3}(?:\1\d{3})*\b")

_YESNO_Q = re.compile(r"^\s*(is|are|does|do|can|could|has|have|was|were|will|would|should|did)\b", re.I)
_NEG_RE = re.compile(r"\b(not|isn't|aren't|doesn't|don't|cannot|can't|never|no)\b", re.I)
_LEGEND_PAREN_RE = re.compile(r"((?:[\w.+/-]+\s+){0,3}[\w.+/-]+)\s*\(([A-Z][A-Za-z]{0,3})\)")
_LEGEND_RE = re.compile(r"(?<![\w/])([A-Z][A-Za-z]{0,3})\s*=\s*([^;|\n=]+?)(?=\s*(?:;|,\s*[A-Z][A-Za-z]{0,3}\s*=|\.\s|\.$|\n|\||$))")


# --------------------------------------------------------------------------- text helpers
def _squash(s: str) -> str:
    """Matching form (core.textnorm.match_form): case, pipes, whitespace and non-value symbols do not count."""
    return match_form(s)


def _pieces(q: str) -> list[str]:
    return [p.strip() for p in re.split(r"\.\.\.|…", q) if len(p.strip()) >= 5]


def _cells(line: str) -> list[str]:
    return [_squash(c) for c in line.strip().strip("|").split("|")]


_PAREN_RE = re.compile(r"\s*\(\s*([^()]{1,40}?)\s*\)\s*")


def _cell_in_row(c: str, rc: list[str], row: str) -> bool:
    if any(c == r or (len(c) >= 6 and c in r) for r in rc):
        return True
    # 'Gain Bandwidth Product (GBWP)' for the cells 'Gain Bandwidth Product' | 'GBWP': a parenthesis that repeats
    # what the row states elsewhere is the model's annotation, not a change of the cell
    inner = _PAREN_RE.findall(c)
    bare = _PAREN_RE.sub(" ", c).strip()
    if not inner or not bare or not all(x in row for x in inner):
        return False
    return any(bare == r or (len(bare) >= 6 and bare in r) for r in rc)


def _cell_match(quote: str, line: str) -> bool:
    """Every cell of a '|'-separated quote is a cell (or a long part of one) of this single table row."""
    if "|" not in quote or not line.lstrip().startswith("|"):
        return False
    qc = [c for c in (_squash(x) for x in quote.split("|")) if c and c != "-"]
    if len(qc) < 2:
        return False
    rc = _cells(line)
    row = _squash(line)
    return all(_cell_in_row(c, rc, row) for c in qc)


_SEG_SPLIT_RE = re.compile(r"\s*[|;]\s*|,\s+")


def _segments_match(quote: str, line: str) -> bool:
    """A quote whose comma / semicolon / pipe separated parts all occur in ONE line (one row or one sentence
    line), in any order: 'II = 350 uA, IC = 200 mA' for a cell 'IC = 200 mA, II = 350 uA', or a few cells of a
    row quoted without their neighbours. Each part must be at least 3 characters long."""
    segs = [s for s in (_squash(x) for x in _SEG_SPLIT_RE.split(quote)) if s and s != "-"]
    if len(segs) < 2 or any(len(s) < 3 for s in segs):
        return False
    ln = _squash(line)
    return all(s in ln for s in segs)


def _line_hit(quote: str, line: str) -> bool:
    return _cell_match(quote, line) or _segments_match(quote, line)


def quote_in(quote: str, text: str) -> bool:
    """Verbatim (after normalisation, see core.textnorm) and long enough to mean something: >= 8 chars and
    >= 2 words. A table quote may list one row's cells in a different order; the comma-separated parts of a
    quote may be reordered within one line."""
    q = _squash(quote)
    if len(q) < 8 or len(q.split()) < 2:
        return False
    t = _squash(text)
    if q in t:
        return True                                   # verbatim, '...' leaders included ('VDD ... 6.5V')
    pieces = _pieces(q)
    if pieces and all(p in t for p in pieces):
        return True
    return any(_line_hit(quote, ln) for ln in (text or "").splitlines())


def strip_page_refs(answer: str) -> str:
    """The LLM must never cite pages; any page reference it writes is removed before verification."""
    return _PAGE_REF.sub("", answer).strip()


def identifiers(text: str) -> set[str]:
    t = normalize(text)
    t = re.sub(r"\b0x[0-9A-Fa-f]+\b", " ", t)
    out = set()
    for m in _IDENT_RE.findall(t):
        if m.upper() in _IGNORE_IDENTS or re.fullmatch(r"\d+[A-Za-z]{1,3}", m):
            continue
        out.add(m.lower())
    return out


def _prep_numbers(text: str) -> str:
    t = normalize(text)
    t = _HEXTOK_RE.sub(" ", t)
    t = _IDENT_STRIP_RE.sub(" ", t)                     # PA5, TIM1, OC1M, I2C are names, not numbers
    return _THOUSANDS_RE.sub(lambda m: m.group(0).replace(m.group(1), ""), t)


def _canon_unit(m) -> str | None:
    if m.group("sym"):
        return m.group("sym")
    if not m.group("base"):
        return None
    pre = (m.group("pre") or "").replace("K", "k")
    base = m.group("base")
    base = {"bits": "bit", "bytes": "byte"}.get(base, base)
    return pre + base


def facts(text: str) -> list[tuple[str, Decimal, str | None]]:
    """(sign, value, unit) for every numeric literal; ranges such as 1.71-3.6 are not read as negatives."""
    out = []
    for m in _NUM_UNIT_RE.finditer(_prep_numbers(text)):
        try:
            val = Decimal(m.group("num"))
        except InvalidOperation:
            continue
        unit = _canon_unit(m) if (m.group("base") or m.group("sym")) else None
        out.append((m.group("sign") or "", val, unit))
    return out


def _units_in(text: str) -> set[str]:
    return {u for m in _UNIT_ANY_RE.finditer(_prep_numbers(text)) if (u := _canon_unit(m))}


def _num_ok(sign: str, val: Decimal, have: set) -> bool:
    if (sign, val) in have or ("±", val) in have:
        return True
    if sign in ("", "+"):
        return ("", val) in have or ("+", val) in have
    if sign == "±":                                    # '±4.5 mV' for a row stating Min -4.5 and Max +4.5
        return ("-", val) in have and (("+", val) in have or ("", val) in have)
    return False


def _hex_ints(text: str) -> set[int]:
    out = set()
    for h in hexes(text):
        try:
            out.add(int(h, 16))
        except ValueError:
            pass
    return out


def _has_ident(ident: str, lower_text: str) -> bool:
    return re.search(rf"(?<![a-z0-9_]){re.escape(ident)}(?![a-z0-9_])", lower_text) is not None


def _mentions(term: str, toks: set) -> bool:
    if term in toks:
        return True
    pat = re.compile(rf"{re.escape(term)}[a-z]?(?:\d|_|$)")
    if any(t.startswith(term) and pat.match(t) for t in toks):
        return True
    return any(s in toks for s in SYNONYMS.get(term, []))


# --------------------------------------------------------------------------- evidence units
def _split_chunk(chunk: dict) -> tuple[str, str, list[str]]:
    """(context, header_row, units): table rows, or prose sentences."""
    lines = (chunk.get("text") or "").split("\n")
    if chunk.get("type") == "table":
        hdr_i = next((i for i, ln in enumerate(lines) if ln.startswith("|")), len(lines))
        ctx = " ".join(lines[:hdr_i + 1])
        hdr = lines[hdr_i] if hdr_i < len(lines) else ""
        rows = [ln for ln in lines[hdr_i + 1:] if ln.startswith("|") and not re.fullmatch(r"\|(?:-+\|)+", ln)]
        return ctx, hdr, rows
    ctx = lines[0] if lines else ""
    units = []
    for ln in lines[1:]:
        for part in re.split(r"\s*[•▪●◦]\s*", ln):
            units += [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z(\[])|(?<=;)\s+", part) if s.strip()]
    return ctx, "", units


def _unit(chunk_index: int, chunk: dict, text: str, ctx: str, hdr: str) -> dict:
    body = f"{text}\n{hdr}"
    return {"chunk": chunk_index, "doc_id": chunk.get("doc_id"), "text": text, "ctx": ctx, "hdr": hdr,
            "nums": {(s, v) for s, v, _u in facts(body)}, "units": _units_in(body), "hex": _hex_ints(body),
            "lower": normalize(f"{text}\n{ctx}").lower(),
            "tokens": set(tokenize(f"{text}\n{ctx}", drop_stopwords=False)),
            "pins": {p.upper() for p in PIN_RE.findall(normalize(text))}}


def _units_for(quote: str, chunk_index: int, chunk: dict) -> list[dict]:
    ctx, hdr, units = _split_chunk(chunk)
    sq = [_squash(u) for u in units]
    picked: set[int] = set()
    rowhits = [j for j, u in enumerate(units) if _cell_match(quote, u)]
    if rowhits:
        return [_unit(chunk_index, chunk, units[j], ctx, hdr) for j in rowhits[:1]]
    for p in _pieces(_squash(quote)):
        hits = [j for j, s in enumerate(sq) if p in s]
        if hits:
            picked.add(min(hits, key=lambda j: len(sq[j])))
            continue
        found = False
        for w in range(2, 7):
            for s in range(0, len(sq) - w + 1):
                if p in " ".join(sq[s:s + w]):
                    picked.update(range(s, s + w))
                    found = True
                    break
            if found:
                break
        if not found:
            inside = [j for j, s in enumerate(sq) if len(s) >= 5 and s in p]   # quote = header/context + rows
            picked.update(inside)
    if not picked:
        seg = [j for j, u in enumerate(units) if _segments_match(quote, u)]    # reordered parts of one line
        if seg:
            return [_unit(chunk_index, chunk, units[seg[0]], ctx, hdr)]
    if not picked:
        return [_unit(chunk_index, chunk, quote, ctx, hdr) | {"caption": True}]
    return [_unit(chunk_index, chunk, units[j], ctx, hdr) for j in sorted(picked)]


def _legend(chunks: list[dict]) -> dict[str, str]:
    """Legend definitions such as 'FT = 5 V tolerant I/O' from the given chunks (and their whole documents)."""
    texts = [c.get("text") or "" for c in chunks]
    try:
        from .index import get_index
        doc_ids = {c.get("doc_id") for c in chunks}
        texts += [c["text"] for c in get_index().chunks if c["doc_id"] in doc_ids]
    except Exception:  # noqa: BLE001  (no database: use the given chunks only)
        pass
    defs: dict[str, str] = {}
    for t in texts:
        t = normalize(t)
        for code, meaning in _LEGEND_RE.findall(t):
            if len(meaning.strip()) >= 3:
                defs.setdefault(code, meaning.strip())
        for meaning, code in _LEGEND_PAREN_RE.findall(t):             # "All GPIO pins are 5 V tolerant (FT)"
            meaning = re.sub(r"^(?:(?:are|is|be|being)\s+)+", "", meaning.strip(), flags=re.I)
            defs.setdefault(code, meaning)
    return defs


def _expanded(u: dict, defs: dict[str, str]) -> dict:
    codes = {c for c in re.findall(r"(?<![\w/])([A-Z][A-Za-z]{0,3})(?![\w/])", u["text"]) if c in defs}
    if not codes:
        return u
    extra = " ".join(f"({c} = {defs[c]})" for c in sorted(codes))
    return _unit(u["chunk"], {"doc_id": u["doc_id"], "type": "prose"}, f"{u['text']} {extra}", u["ctx"], u["hdr"])


def subjects_of(question: str) -> list[str]:
    ents = extract_entities(question)
    subs = [a.lower() for a in ents["acronyms"] if not PIN_RE.fullmatch(a)]
    subs += [r.lower() for r in ents["regs"]]
    for t in tokenize(question):
        if t in INTERFACES or _IFACE_NUM_RE.fullmatch(t):
            subs.append(t)
    return list(dict.fromkeys(s for s in subs if s != "gpio"))   # GPIO is generic: any I/O pin row applies


_HOWMANY_RE = re.compile(r"\bhow\s+many\s+(.+?)(?=\s+(?:does|do|did|is|are|can|could|will|has|have|on|in|of|for|per|at|"
                         r"with|there)\b|\s*[?.,!]|$)", re.I)
_COUNT_GENERIC = {"pin", "pins", "bit", "bits", "byte", "bytes", "the", "total", "different", "available", "usable",
                  "separate", "independent", "maximum", "max", "number"}


def count_qualifiers(question: str) -> list[str]:
    """'How many GPIO pins ...' -> ['gpio']: what the counted number must be about. A package pin count
    ('Pin count | 48 pins') is not a GPIO count, so the row giving the number has to name the qualifier."""
    m = _HOWMANY_RE.search(normalize(question))
    if not m:
        return []
    out = []
    for t in tokenize(m.group(1)):
        if t in _COUNT_GENERIC or len(t) < 2 or t.isdigit():
            continue
        if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]                                                # channels -> channel (prefix match keeps both)
        out.append(t)
    return out


_UNIT_WORDS_LC = {"v", "mv", "kv", "a", "ma", "ua", "na", "hz", "khz", "mhz", "ghz", "w", "mw", "uw", "ohm", "kohm",
                  "mohm", "f", "pf", "nf", "uf", "s", "ms", "us", "ns", "bit", "bits", "byte", "bytes", "kb", "mb",
                  "kbytes", "mbytes", "c", "db", "dbm", "ppm", "lsb", "hpa", "pa", "x", "mbit", "kbit", "msps", "ksps"}
_COUNT_PHRASE_RE = re.compile(r"(?<![\w.\-])(\d+)(?![\d.\-])\s+(?:([a-z][a-z\-]*)\s+)?([a-z][a-z0-9_]*)")


def _counts(text: str, quals: list[str]) -> bool:
    """Does this text state a number OF the counted thing ('36 I/O ports', 'up to 10 channels')? The number
    must be followed, within two words, by every qualifier (or a synonym)."""
    return bool(_count_phrases(text, quals))


def _count_phrases(text: str, quals: list[str]) -> list[tuple[Decimal, str | None]]:
    """(number, modifier) for each phrase of this text that counts the asked thing: '36 I/O ports' ->
    (36, None); 'up to 30 fast I/Os' -> (30, 'fast'), a count of a subset only."""
    if not quals:
        return []
    t = re.sub(r"\bi/os?\b", "io", normalize(text).lower())
    line_toks = set(tokenize(t, drop_stopwords=False))
    if not all(_mentions(q, line_toks) for q in quals[:-1]):      # 'ADC channels': ADC anywhere in the line
        return []

    def toks_of(s):
        ts = set(tokenize(s, drop_stopwords=False))
        return ts | {x[:-1] for x in ts if len(x) > 3 and x.endswith("s") and not x.endswith("ss")}

    out = []
    for m in _COUNT_PHRASE_RE.finditer(t):
        num, mid, word = m.group(1), m.group(2), m.group(3)
        if mid and mid in _UNIT_WORDS_LC:
            continue                                             # '5 V tolerant I/O' is a voltage, not a count
        if _mentions(quals[-1], toks_of(f"{mid or ''} {word}")):   # the counted noun follows the number
            modifier = mid if mid and not any(_mentions(q, toks_of(mid)) for q in quals) else None
            out.append((Decimal(num), modifier))
    return out


def _subset_count_issues(question: str, answer_values: list[tuple[str, Decimal, str | None]], units: list[dict],
                         chunks: list[dict]) -> list[str]:
    """'How many GPIO pins?' answered with the 30 of 'up to 30 fast I/Os' while the context also states
    'Up to 36 I/O ports': a count of a subset is not the count asked for, unless the question names the subset."""
    quals = count_qualifiers(question)
    if not quals:
        return []
    q_toks = set(tokenize(question, drop_stopwords=False))
    whole = [(v, ln) for c in chunks for ln in _split_chunk(c)[2] for v, mod in _count_phrases(ln, quals)
             if mod is None or mod in q_toks]
    if not whole:
        return []
    a_vals = {v for _s, v, _u in answer_values}
    if a_vals & {v for v, _ln in whole}:
        return []
    issues = []
    for v in sorted(a_vals):
        mods = {mod for u in units for n, mod in _count_phrases(u["text"], quals) if n == v and mod and mod not in q_toks}
        if mods:
            issues.append(f"{v} counts only the '{sorted(mods)[0]}' ones; the text that counts what was asked reads "
                          f"\"{' '.join(whole[0][1].split())[:200]}\"")
    return issues


def focus_lines(question: str, chunks: list[dict], limit: int = 4) -> list[tuple[str, list[str]]]:
    """Lines of the retrieved chunks a small model tends to miss in a wide table: the row(s) of the pin the
    question names, and for 'how many X' the sentences/rows that state a number of X. Returned as
    (label, ['[C2] | 15 | PA5 | ...', ...]). These lines are verbatim context; they never relax verification."""
    out: list[tuple[str, list[str]]] = []
    ents = extract_entities(question)
    q_pins = set(ents["pins"])
    # a pin called by its signal name ('pin 5 SDO', 'the SDO pin'): rows of a pin table with a cell equal to the name.
    # Only names the question calls a pin: a symbol such as VDD also labels operating-condition rows, and
    # showing those for an absolute-maximum question would point the model at the wrong row.
    qn = normalize(question)
    names = {m.lower() for m in re.findall(r"\bpins?\s+(?:\d+\s+)?([A-Z][A-Za-z0-9_]+)\b", qn)
             + re.findall(r"\b([A-Z][A-Za-z0-9_]+)\s+pins?\b", qn)
             if m.upper() not in q_pins and m.lower() not in {p.lower() for p in ents["parts"]}}
    if q_pins or names:
        rows, hit = [], set()
        for i, c in enumerate(chunks):
            if c.get("type") != "table":
                continue
            _ctx, hdr, units = _split_chunk(c)
            pin_table = any(re.search(r"\bpins?\b", h) for h in _cells(hdr))
            for u in units:
                pins = {p.upper() for p in PIN_RE.findall(normalize(u))} & q_pins
                cells = set(_cells(u)) & names if pin_table else set()
                if pins or cells:
                    rows.append(f"[C{i + 1}] {hdr}\n[C{i + 1}] {u}")
                    hit |= pins | {n.upper() for n in cells}
        if rows:
            out.append((", ".join(sorted(hit)), rows[:limit]))
            # legend lines for the short codes in those rows ('FT', 'TTa'), so the meaning can be quoted too
            codes = sorted({c for r in rows[:limit] for c in (x.strip() for x in r.split("\n")[-1].split("|"))
                            if re.fullmatch(r"[A-Z][A-Za-z]{0,3}", c)})
            legend = []
            for i, c in enumerate(chunks):
                _ctx, _hdr, units = _split_chunk(c)
                for u in units:
                    nu = normalize(u)
                    if any(re.search(rf"(?<![\w/]){re.escape(k)}\s*=|\({re.escape(k)}\)", nu) for k in codes) \
                            and f"[C{i + 1}] {u}" not in legend:
                        legend.append(f"[C{i + 1}] {u}")
            if legend:
                out.append(("the meaning of " + ", ".join(codes), legend[:2]))
    quals = count_qualifiers(question)
    if quals:
        lines = []
        for i, c in enumerate(chunks):
            _ctx, _hdr, units = _split_chunk(c)
            lines += [f"[C{i + 1}] {u}" for u in units if _counts(u, quals)]
        if lines:
            out.append(("a number of " + " ".join(q.upper() for q in quals), lines[:limit]))
    return out


# words that name the KIND of thing asked for ("which bit", "what value"), not what distinguishes the row
_ASK_TYPE = {"bit", "bits", "field", "fields", "register", "registers", "value", "values", "name", "names", "code",
             "codes", "setting", "settings", "number", "pin", "pins", "function", "functions"}


def predicate_terms(question: str) -> list[str]:
    """Question words that say WHICH row is wanted ('enables', 'counter', 'sunk'), minus the names it
    contains (TIM1_CR1, PA5, part numbers), which every row of the right table shares anyway."""
    ents = extract_entities(question)
    named = set()
    for x in [*identifiers(question), *ents["pins"], *ents["parts"], *ents["regs"]]:
        named |= set(tokenize(x, drop_stopwords=False))
    return [t for t in content_terms(question) if len(t) >= 2 and t not in named and t not in _ASK_TYPE
            and not re.fullmatch(r"\d+(?:\.\d+)?", t)]


def _foreign_pin_row(text: str, q_pins: set) -> bool:
    pins = {p.upper() for p in PIN_RE.findall(normalize(text))}
    return bool(q_pins and pins and not (pins & q_pins))


_AGGREGATE = {"total", "sum", "sums", "combined", "overall", "aggregate"}


def _row_score(text: str, terms: list[str], q_toks: set | None = None) -> tuple[int, int]:
    """(question terms the row states, -aggregate words the question did not ask for). On equal coverage a
    per-item row beats a total: 'any I/O pin' is the IIO row (25 mA), not 'Total ... sum of all I/Os' (120 mA)."""
    toks = tokenize(text, drop_stopwords=False)
    v = Vocab(toks)
    cover = sum(1 for t in terms if v.has(t))
    if q_toks is None or cover == 0:
        return cover, 0
    return cover, -len({t for t in toks if t in _AGGREGATE} - set(q_toks))


def _label_row(row: str) -> bool:
    """A spanned section label such as '| Supply | Supply | Supply |' (every filled cell the same): not a data row."""
    cells = {c for c in _cells(row) if c not in ("", "-")}
    return len(cells) <= 1


def _row_choice_issues(question: str, answer_items: list[tuple[str, callable]], units: list[dict],
                       chunks: list[dict], q_pins: set) -> list[str]:
    """Every answer value must come from the row of its table that best matches the question. 'Which bit of
    TIM1_CR1 enables the counter?' answered with DIR ('Direction. 0: counter used as upcounter') is refused
    when the CEN row ('Counter enable') of the same table matches more of the question's words.
    Only table rows are compared, and only with rows of the same chunk (same table, same pin filter)."""
    terms = predicate_terms(question)
    if not terms:
        return []
    issues = []
    q_toks = set(tokenize(question, drop_stopwords=False))
    q_toks |= {s for t in list(q_toks) for s in SYNONYMS.get(t, [])}
    siblings: dict[int, list[str]] = {}
    # rows that supply some value of the answer: 'GBW and slew rate?' takes one value from each of two rows,
    # so the slew-rate row is not a better choice for the GBW value
    answer_rows = {u["text"].strip() for u in units for _l, sup_fn in answer_items if sup_fn(u)}
    for label, supplies in answer_items:
        sup = [u for u in units if u.get("hdr") and not u.get("caption") and supplies(u)]
        if not sup or len(sup) < sum(1 for u in units if supplies(u)):
            continue                                        # some support is prose: not a row choice
        beaten = []
        for u in sup:
            ci = u["chunk"]
            if ci not in siblings:
                _ctx, _hdr, rows = _split_chunk(chunks[ci]) if ci < len(chunks) else ("", "", [])
                own = [r for r in rows if {p.upper() for p in PIN_RE.findall(normalize(r))} & q_pins]
                # in a pin table the asked pin's own row(s) are the only candidates (NRST / VDD rows are other pins)
                siblings[ci] = [r for r in (own or [r for r in rows if not _foreign_pin_row(r, q_pins)])
                                if not _label_row(r)]
            mine = _row_score(u["text"], terms, q_toks)
            best = max(siblings[ci], key=lambda r: _row_score(r, terms, q_toks), default=None)
            if best is not None and _row_score(best, terms, q_toks) > mine and best.strip() not in answer_rows:
                beaten.append((u, best))
        if beaten and len(beaten) == len(sup):
            u, best = beaten[0]
            missing = [t for t in terms if not Vocab(tokenize(u["text"], drop_stopwords=False)).has(t)]
            mine_txt, best_txt = (" ".join(x.split())[:160] for x in (u["text"], best))
            why = (f"which does not say {', '.join(repr(m) for m in missing)}" if missing else
                   "which is a total / sum the question does not ask for")
            issues.append(f"{label} comes from the row \"{mine_txt}\", {why}; the row \"{best_txt}\" matches the "
                          "question better")
    return issues


_BOUND_WORDS = {"min": r"\b(?:min|minimum|at least|lowest)\b", "typ": r"\b(?:typ|typical|typically|nominal)\b",
                "max": r"\b(?:max|maximum|at most|up to|highest)\b"}
_KIND_WORD = {"min": r"min(?:imum)?\.?", "typ": r"typ(?:ical)?\.?", "nom": r"nom(?:inal)?\.?", "max": r"max(?:imum)?\.?"}
_BLANK_CELLS = {"", "-", "--", "n/a", "na"}


def _col_kind(h: str) -> str | None:
    """'MIN', 'Typ.', 'ULN2003AI MAX', 'mm Min.' -> the bound the column holds; 'MIN NOM' (two bounds) -> None."""
    kinds = {k for w in h.split() for k, pat in _KIND_WORD.items() if re.fullmatch(pat, w)}
    return kinds.pop() if len(kinds) == 1 else None


def _aligned(hdr_line: str, row_line: str) -> list[tuple[str, str]] | None:
    """(header cell, row cell) pairs of a table row, squashed. When the row has a different number of cells than
    the header (merged or split cells), the columns are aligned from the right (Min / Typ / Max / Unit end every
    row), and only if that puts a number or a blank under every Min / Typ / Max header."""
    h, r = _cells(hdr_line or ""), _cells(row_line or "")
    if len(h) < 2 or len(r) < 2 or not hdr_line.lstrip().startswith("|") or not row_line.lstrip().startswith("|"):
        return None
    if len(h) == len(r):
        return list(zip(h, r))
    n = min(len(h), len(r))
    pairs = list(zip(h[-n:], r[-n:]))
    if any(_col_kind(hc) and rc not in _BLANK_CELLS and not facts(rc) for hc, rc in pairs):
        return None
    return pairs


def _bound_cols(u: dict, every: bool = False) -> dict[str, tuple[set, str]]:
    """{'min' | 'typ' | 'max': (values, cell)} of a table row read with its header. A NOM column is the typical
    value when the table has no TYP column."""
    pairs = _aligned(u.get("hdr") or "", u["text"])
    cols: dict[str, tuple[set, str]] = {}
    for hc, rc in pairs or []:
        k = _col_kind(hc)
        if k and (every or k not in cols):     # every=True: several Max columns (one per speed grade) all count
            vals = {v for _s, v, _un in facts(rc)}
            old_vals, old_cell = cols.get(k, (set(), ""))
            cols[k] = (old_vals | vals, old_cell if old_vals or not vals else rc)
    if "nom" in cols:
        nom = cols.pop("nom")
        cols.setdefault("typ", nom)
    return cols


def asked_bounds(question: str) -> list[str]:
    """The bound(s) the question asks for: 'typical ...' -> ['typ']; 'absolute maximum ...' -> ['max']."""
    q = normalize(question).lower()
    return [b for b in ("min", "typ", "max") if re.search(_BOUND_WORDS[b], q)]


def _bound_issues(question: str, answer_values: list[tuple[str, Decimal, str | None]], answer: str,
                  units: list[dict]) -> list[str]:
    """Header-aware column binding for Min / Typ / Max rows.
    - The question asks ONE bound ('typical', 'maximum'): the answer must give the value of THAT column of the
      quoted row: a Min-Max range or the Max column is not the typical value when the row has a Typ.
    - The question names no bound: THE value of the row is its Typ (or its Min-Max range when it has no Typ).
    - A value from a Min / Typ / Max column must say which one it is when the row states more than one
      ('the pull-up is 30 kOhm' passes off the minimum of '30 | 40 | 50'); fine without a label when the question
      names that bound or the value is half of a Min-Max range the answer gives ('30 to 50'). A Typ must always be
      labelled: 'between 0.1 and 0.3 uA' passes Typ and Max off as a range.
    Yes/no questions are judged by the polarity check instead."""
    a_low, q_low = normalize(answer).lower(), normalize(question).lower()
    a_vals = {v for _s, v, _u in answer_values}
    yesno = bool(_YESNO_Q.match(question))
    asked_all = asked_bounds(question)
    issues = []
    for u in units:
        allcols = _bound_cols(u)
        if len(allcols) < 2:
            continue                                     # 'Samples/sec (typical)' alone is a quantity, not a Typ column
        cols = {k: vals for k, (vals, _cell) in allcols.items() if vals}
        row_txt = " ".join(u["text"].split())[:160]
        used_any = bool(a_vals & {v for _s, v in u["nums"]})
        if not used_any:
            continue
        stated = ", ".join(f"{k.capitalize()} {' / '.join(str(x) for x in sorted(cols[k]))}"
                           for k in ("min", "typ", "max") if k in cols)
        asked = [b for b in asked_all if b in allcols]
        every_col = {k: vals for k, (vals, _cell) in _bound_cols(u, every=True).items()}
        if (len(asked_all) == 1 and asked and cols.get(asked[0]) and not yesno and "range" not in q_low
                and not every_col.get(asked[0], set()) & a_vals):
            b = asked[0]
            issues.append(f"the question asks for the {b.capitalize()} value; in the row \"{row_txt}\" the "
                          f"{b.capitalize()} column reads {' / '.join(str(x) for x in sorted(cols[b]))} "
                          f"(the row states {stated}): give that value")
            continue
        if len(cols) < 2:
            continue
        min_max = bool("min" in cols and "max" in cols and cols["min"] & a_vals and cols["max"] & a_vals)
        used = [b for b, vals in cols.items() if vals & a_vals]
        asked = [b for b in cols if re.search(_BOUND_WORDS[b], q_low)]
        if used and not asked and "range" not in q_low and not yesno:
            # 'What is the pull-up value?' names no bound: THE value of a Min/Typ/Max row is its Typ
            need = ["typ"] if "typ" in cols else [b for b in ("min", "max") if b in cols]
            missing = [b for b in need if not cols[b] & a_vals]
            if missing:
                issues.append(f"the question asks for the value and the row \"{row_txt}\" "
                              f"states {stated}: give the {' and '.join(b.capitalize() for b in missing)} value "
                              "(and any other, labelled min / typ / max)")
                continue
        for v in sorted(a_vals):
            kinds = [b for b, vals in cols.items() if v in vals]
            if len(kinds) != 1:
                continue
            b = kinds[0]
            if re.search(_BOUND_WORDS[b], a_low) or re.search(_BOUND_WORDS[b], q_low):
                continue
            if b in ("min", "max") and min_max:
                continue                                  # '30 to 50 kOhm' gives the Min-Max range; a Typ needs its label
            issues.append(f"{v} is the {b.capitalize()} value of the row \"{row_txt}\", which "
                          f"states {stated}: say which value you give (min / typ / max) or give each of them")
    return list(dict.fromkeys(issues))


_LABEL_WORDS = {"min": r"(?:min|minimum)", "typ": r"(?:typ|typical|typically|nominal)", "max": r"(?:max|maximum)"}


def _label_conflicts(question: str, answer: str) -> list[str]:
    """The question asks ONE bound and the answer labels its value as another one: 'the maximum operating
    current is 200 uA (typical)' answers a maximum question with a typical value."""
    asked = asked_bounds(question)
    if len(asked) != 1 or _YESNO_Q.match(question):
        return []
    a = normalize(answer)
    for m in re.finditer(r"(?<![\w.])[-+±]?\d+(?:\.\d+)?(?:\s*[A-Za-z°%/]+)?", a):
        before, after = a[max(0, m.start() - 20):m.start()], a[m.end():m.end() + 16]
        for b in ("min", "typ", "max"):
            if b == asked[0]:
                continue
            w = _LABEL_WORDS[b]
            if re.search(rf"\b{w}\.?\s*(?:value\s*)?(?:is|of|=|:)?\s*$", before, re.I) or \
                    re.match(rf"\s*(?:\(\s*{w}\.?\s*\)|,\s*{w}\b)", after, re.I):
                return [f"the question asks for the {asked[0].capitalize()} value, but the answer gives "
                        f"\"{m.group(0).strip()}\" as the {b.capitalize()} value: give the {asked[0].capitalize()} "
                        "value the datasheet states"]
    return []


# --------------------------------------------------------------------------- columns named by the question
_SEL_STOP = {"pin", "pins", "no", "number", "name", "type", "unit", "units", "min", "max", "typ", "nom", "value",
             "symbol", "parameter", "description", "function", "conditions", "test", "note", "notes", "i/o"}


_PACKAGES = {"soic", "pdip", "dip", "msop", "tssop", "ssop", "sop", "qfn", "dfn", "vqfn", "wqfn", "uqfn", "qfp", "lqfp",
             "tqfp", "bga", "wlcsp", "csp", "sot", "sc70", "plcc", "son", "wson", "vson", "lga", "dpak", "d2pak",
             "pwson", "vssop", "dsbga", "uson", "xson", "tdfn", "udfn", "wdfn", "mlf", "mlp"}


def _sel_tokens(cell: str) -> set[str]:
    """Tokens of a header cell (or question) that can name a column: package / part / version names such as
    TSSOP20, SN74HC595, MCP4921, SOT-223 (letters with digits) or a package family (SOIC, PDIP, MSOP ...).
    Signal symbols (VCC, VDD) are not column names: they head condition columns."""
    out = set()
    for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-]*[A-Za-z0-9]|[A-Za-z0-9]", normalize(cell)):
        lw = w.lower()
        if lw in _SEL_STOP:
            continue
        if (re.search(r"\d", w) and re.search(r"[A-Za-z]", w) and len(w) >= 3) or lw in _PACKAGES:
            out.add(lw)
    return out


def _selected_columns(question: str, u: dict):
    """For a table row: (pairs, selected column indexes, sibling column indexes) when the question names a
    column of the table (a package, part or version that heads one column of several), else None."""
    if not u.get("hdr"):
        return None
    pairs = _aligned(u["hdr"], u["text"])
    if not pairs:
        return None
    raw_hdr = [c.strip() for c in normalize(u["hdr"]).strip().strip("|").split("|")]
    raw_hdr = raw_hdr[-len(pairs):] if len(raw_hdr) >= len(pairs) else raw_hdr
    if len(raw_hdr) != len(pairs):
        return None
    q_toks = {t.lower() for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-]*[A-Za-z0-9]", normalize(question))}
    q_toks -= _condition_symbols(question)          # VCC = 6 V names a condition column, not a package / part column
    sel, sib = [], []
    for j, h in enumerate(raw_hdr):
        toks = _sel_tokens(h)
        if not toks:
            continue
        (sel if toks & q_toks else sib).append(j)
    if not sel or not sib:
        return None
    return pairs, sel, sib, raw_hdr


def _cell_vals(cell: str) -> set:
    return {v for _s, v, _u in facts(cell)}


def _column_issues(question: str, answer_values, answer: str, units: list[dict]) -> list[str]:
    """The question names a column (TSSOP20, MCP4921, SN74HC595): a number the answer takes from a row of that
    table must be the one in THAT column. 'PF2-NRST is pin 4 in TSSOP20' takes the SO8N column's 4 when the
    TSSOP20 column reads 6. A row whose cell in the named column is blank says nothing about that package/part."""
    a_vals = {v for _s, v, _u in answer_values}
    if not a_vals:
        return []
    issues = []
    for u in units:
        got = _selected_columns(question, u)
        if not got:
            continue
        pairs, sel, sib, raw_hdr = got
        sel_vals = set().union(*[_cell_vals(pairs[j][1]) for j in sel])
        sib_vals = set().union(*[_cell_vals(pairs[j][1]) for j in sib])
        row_txt = " ".join(u["text"].split())[:160]
        names = " / ".join(raw_hdr[j] for j in sel)
        if not (a_vals & (sel_vals | sib_vals)):
            continue
        if all(pairs[j][1] in _BLANK_CELLS for j in sel) and a_vals & sib_vals:
            issues.append(f"the row \"{row_txt}\" has no entry in the {names} column the question names; "
                          f"{', '.join(str(v) for v in sorted(a_vals & sib_vals))} belongs to another column")
        elif a_vals & sib_vals - sel_vals and not a_vals & sel_vals:
            shown = ", ".join(pairs[j][1] for j in sel)
            issues.append(f"the question names {names}: in the row \"{row_txt}\" that column reads {shown}; "
                          f"{', '.join(str(v) for v in sorted(a_vals & sib_vals - sel_vals))} is from another column")
    return list(dict.fromkeys(issues))


def _blank_for_question(question: str, u: dict) -> bool:
    """A table row whose cell in every column the question names is blank ('-'): the row does not apply to
    that package / part (the SHDN pin row of a pin table with '-' in the MCP4921 column)."""
    got = _selected_columns(question, u)
    if not got:
        return False
    pairs, sel, _sib, _hdr = got
    return all(pairs[j][1] in _BLANK_CELLS for j in sel)


# --------------------------------------------------------------------------- conditions named by the question
_COND_VAL = (r"[-+±]?\d+(?:\.\d+)?(?:\s*[kKMGmunpµμ]?(?:Hz|V|A|W|ohm|Ω|F|s)\b|\s*°C|\s*%)?"
             r"(?:\s*(?:-|–|to|~)\s*[-+]?\d+(?:\.\d+)?(?:\s*[kKMGmunpµμ]?(?:Hz|V|A|W|ohm|Ω|F|s)\b|\s*°C|\s*%)?)?"
             r"|[A-Za-z][A-Za-z0-9_]*")
_COND_RE = re.compile(r"(?<![\w(])([A-Za-z][A-Za-z0-9_]*(?:\([A-Za-z0-9_,]+\))?)\s*=\s*(" + _COND_VAL + ")")


def _cond_value(v: str):
    nums = [d for _s, d, _u in facts(v)] if re.match(r"\s*[-+±]?\d", v) else []
    signed = []
    for m in re.finditer(r"([-+±]?)(\d+(?:\.\d+)?)", v):
        try:
            signed.append(Decimal(m.group(2)) * (-1 if m.group(1) == "-" else 1))
        except InvalidOperation:
            pass
    if nums:
        return ("num", tuple(signed))
    return ("id", v.strip().lower())


def conditions(text: str) -> dict[str, list]:
    """'VCC = 5 V, IOH = -100 mA' -> {'vcc': [('num', (5,))], 'ioh': [('num', (-100,))]}."""
    out: dict[str, list] = {}
    for m in _COND_RE.finditer(normalize(text)):
        sym = m.group(1).lower()
        if sym in {"x", "n", "d"} or len(sym) > 24:
            continue
        out.setdefault(sym, []).append(_cond_value(m.group(2)))
    return out


def _cond_same(asked, stated) -> bool:
    if asked[0] != stated[0]:
        return True                                          # a number against a name: cannot be compared
    if asked[0] == "id":
        return asked[1] == stated[1]
    a, s = asked[1], stated[1]
    if set(a) == set(s):
        return True
    if len(a) == 1 and len(s) == 2:                          # 5 V inside a stated range 4.5 V to 5.5 V
        return min(s) <= a[0] <= max(s)
    return False


def _condition_conflict(q_conds: dict, u: dict) -> str | None:
    """The row / sentence states the question's condition symbol with a different value (VCC = 15 V for a
    question at VCC = 5 V; PD0 = 1 for PD0 = 0; AINN = AIN3 for AINN = GND), and never with the asked one."""
    if not q_conds:
        return None
    stated = conditions(u["text"])
    pairs = _aligned(u.get("hdr") or "", u["text"]) if u.get("hdr") else None
    for hc, rc in pairs or []:
        if hc in q_conds and rc not in _BLANK_CELLS:           # a column named by the condition symbol (PD1, VCC)
            stated.setdefault(hc, []).append(_cond_value(rc))
    for sym, asked in q_conds.items():
        have = stated.get(sym)
        if not have:
            continue
        if not any(_cond_same(a, h) for a in asked for h in have):
            return sym
    return None


def _condition_issues(question: str, items: list[tuple[str, callable]], units: list[dict]) -> list[str]:
    """Every answer value must come from a row/sentence whose test condition is the one the question names."""
    q_conds = conditions(question)
    if not q_conds:
        return []
    issues = []
    for label, supplies in items:
        sup = [u for u in units if supplies(u)]
        if not sup:
            continue
        bad = [(u, _condition_conflict(q_conds, u)) for u in sup]
        if all(sym for _u, sym in bad):
            u, sym = bad[0]
            asked = re.search(rf"(?<![\w(]){re.escape(sym)}\s*=\s*({_COND_VAL})", normalize(question), re.I)
            issues.append(f"{label} comes from the row/sentence \"{' '.join(u['text'].split())[:160]}\", which is for a "
                          f"different {sym.upper()}; the question asks for {sym.upper()} = "
                          f"{asked.group(1) if asked else '?'}: take the value from the row for that condition")
    return issues


_CODE_TOKEN_RE = re.compile(r"(?<![\w.\[:])([01]{2,8}b|\d{1,4}|0x[0-9A-Fa-f]+)(?![\w.\]])")


def _enum_condition_issues(question: str, answer: str, units: list[dict]) -> list[str]:
    """A cell that lists codes ('010b : AINP = AIN0 and AINN = AIN3 011b : AINP = AIN2 and AINN = AIN3 ...'):
    the code the answer gives must be the one whose OWN clause matches the question's conditions
    (AINN = GND), not a neighbour that shares part of them."""
    q_conds = conditions(question)
    if not q_conds:
        return []
    a_codes = {c.lower().rstrip("b") for c in _CODE_TOKEN_RE.findall(normalize(answer))}
    a_codes -= {c.lower().rstrip("b") for c in _CODE_TOKEN_RE.findall(normalize(question))}
    if not a_codes:
        return []
    issues = []
    for u in units:
        text = normalize(u["text"])
        marks = [m for m in re.finditer(r"(?<![\w.\[:])([01]{2,8}b|\d{1,4}|0x[0-9A-Fa-f]+)\s*:\s*", text)]
        for k, m in enumerate(marks):
            code = m.group(1).lower().rstrip("b")
            if code not in a_codes:
                continue
            clause = text[m.start():marks[k + 1].start() if k + 1 < len(marks) else len(text)].strip(" |;,")
            sym = _condition_conflict(q_conds, {"text": clause})
            if sym:
                issues.append(f"{m.group(1)} means \"{clause[:120]}\", which is for a different {sym.upper()}; "
                              "give the code whose own description matches the question")
    return list(dict.fromkeys(issues))


# --------------------------------------------------------------------------- which table a value comes from
_ABS_RE = re.compile(r"absolute\s+max(?:imum)?|maximum\s+ratings?|abs\.?\s*max|\bstress(?:es)?\b", re.I)
_REC_RE = re.compile(r"recommended\s+operating|operating\s+conditions|operating\s+ratings", re.I)
_CHAR_RE = re.compile(r"(?:electrical|dc|ac|switching|timing|thermal)\s+(?:characteristics|specifications|requirements)",
                      re.I)


def _section_kinds(u: dict) -> set[str]:
    where = normalize(u.get("ctx") or "")
    kinds = set()
    if _ABS_RE.search(where) or (not u.get("hdr") and _ABS_RE.search(normalize(u["text"]))):
        kinds.add("abs")
    if _REC_RE.search(where):
        kinds.add("rec")
    if _CHAR_RE.search(where):
        kinds.add("char")
    return kinds


def _section_issues(question: str, items: list[tuple[str, callable]], units: list[dict]) -> list[str]:
    """An absolute-maximum question is answered from the Absolute Maximum Ratings (a row of that table, or a
    sentence that says 'absolute maximum'); a recommended-operating question is not answered from them."""
    q = normalize(question)
    want_abs = bool(_ABS_RE.search(q))
    want_rec = bool(re.search(r"\brecommended\b", q, re.I)) and not want_abs
    if not (want_abs or want_rec):
        return []
    issues = []
    for label, supplies in items:
        sup = [u for u in units if supplies(u)]
        if not sup:
            continue
        kinds = [_section_kinds(u) for u in sup]
        if want_abs and not any("abs" in k for k in kinds):
            where = next((k for k in kinds if k), set())
            issues.append(f"{label} is not from the Absolute Maximum Ratings"
                          + (f" (it is from the {'Recommended Operating Conditions' if 'rec' in where else 'characteristics'} table)"
                             if where else "")
                          + ": take the absolute maximum rating from that table")
        elif want_rec and all(k == {"abs"} for k in kinds):
            issues.append(f"{label} is an absolute maximum rating, not a recommended operating condition")
    return issues


_ENUM_RE = re.compile(r"(?<![\w.\[:])(\d{1,4}|0x[0-9A-Fa-f]+)\s*:\s*([^;|:]*[A-Za-z][^;|:]*)")
_CLAUSE_RE = re.compile(r"[;.]\s|,\s|\band\b|\bor\b|\bwhile\b|\bwhereas\b|\n", re.I)


def _respectively_pairs(a: str) -> dict[str, str]:
    """'110 and 111 select PWM mode 1 and PWM mode 2, respectively': the n-th code goes with the n-th phrase."""
    out = {}
    for sent in re.split(r"(?<=[.;])\s+", a):
        if not re.search(r"\brespectively\b", sent, re.I):
            continue
        codes = re.findall(r"(?<![\w.])(\d{2,4}|0x[0-9A-Fa-f]+)(?![\w.])", sent)
        m = re.search(r"(?<![\w.])(?:\d{2,4}|0x[0-9A-Fa-f]+)(?![\w.])(?:[^,;]*?\b(?:and|or)\b\s*|\s*,\s*)"
                      r"(?:\d{2,4}|0x[0-9A-Fa-f]+)", sent)
        if not m or len(codes) < 2:
            continue
        tail = sent[m.end():]
        tail = re.sub(r"\brespectively\b.*", "", tail, flags=re.I)
        phrases = [x.strip(" ,.") for x in re.split(r",\s*|\s+\band\b\s+|\s+\bor\b\s+", tail) if x.strip(" ,.")]
        uniq = list(dict.fromkeys(codes))
        if len(phrases) >= len(uniq):
            for c, ph in zip(uniq, phrases[-len(uniq):]):
                out[c] = ph
    return out


def _enum_code_issues(answer: str, units: list[dict], question: str = "") -> list[str]:
    """A cell such as '000: frozen; ... 110: PWM mode 1; 111: PWM mode 2' defines codes. A code the answer
    takes from it must stand next to ITS meaning (same clause): 'PWM mode 1 (000)' passes off the 'frozen'
    code, and '111 selects PWM mode 1' swaps two codes, although every number is in the row."""
    a = normalize(answer)
    clauses = [c for c in _CLAUSE_RE.split(a) if c and c.strip()]
    clauses += [f"{c} {ph}" for c, ph in _respectively_pairs(a).items()]
    issues = []
    # 'Which OC1M values select PWM mode 1 and PWM mode 2?': every meaning the question names needs its code
    qm = " " + match_form(question) + " "
    a_tokens = set(re.findall(r"(?<![\w.])(\d{2,4}|0x[0-9a-f]+)(?![\w.])", a.lower()))
    for u in units:
        defs = _ENUM_RE.findall(normalize(u["text"]))
        if len(defs) < 3:
            continue
        named = [(c, m.strip()) for c, m in defs if len(tokenize(m.strip())) >= 2
                 and f" {match_form(m.strip())} " in qm]
        if len(named) >= 2:
            for c, m in named:
                if c.lower() not in a_tokens:
                    issues.append(f"the question also asks for \"{m}\": the row gives its code as {c}; answer every item")
            if issues:
                return issues
    for tok in dict.fromkeys(re.findall(r"(?<![\w.])(\d{2,4}|0x[0-9A-Fa-f]+)(?![\w.])", a)):
        for u in units:
            text = normalize(u["text"])
            codes = [(c, m.strip()) for c, m in _ENUM_RE.findall(text) if c == tok]
            seen = len(re.findall(rf"(?<![\w.]){re.escape(tok)}(?![\w.])", text))
            if not codes or seen != len(codes):
                continue                                       # also used as a plain value in this row
            meaning = codes[0][1]
            need = set(tokenize(meaning))
            if not need or any(need <= set(tokenize(c)) for c in clauses if re.search(rf"(?<![\w.]){re.escape(tok)}(?![\w.])", c)):
                continue
            issues.append(f"{tok} means \"{meaning}\" in the row \"{' '.join(u['text'].split())[:200]}\"; write each "
                          "code next to its own meaning (for example \"" + tok + ": " + meaning + "\")")
            break
    return issues


_REGISTER_Q = re.compile(r"\b(?:which|what)\s+register\b|\bregister\s+(?:holds|contains|stores)\b|\bwhich\s+.*\bregister\s+holds\b",
                         re.I)
_ADDR_COL = {"address", "addr", "offset", "address offset", "register address"}


def _register_address_issues(question: str, answer: str, units: list[dict]) -> list[str]:
    """'Which register holds it?' answered from a register-map row must give that register's address, not only
    its name ('the id register' -> 'id at 0xD0')."""
    if not _REGISTER_Q.search(question):
        return []
    a = normalize(answer)
    a_hex = _hex_ints(a)
    for u in units:
        hdr = _cells(u.get("hdr") or "")
        row = [x.strip() for x in normalize(u["text"]).strip().strip("|").split("|")]
        if not hdr or len(hdr) != len(row):
            continue
        col = next((k for k, h in enumerate(hdr) if h in _ADDR_COL), None)
        if col is None:
            continue
        addr = _hex_ints(row[col])
        used = bool(a_hex & u["hex"]) or any(_has_ident(x.lower(), a.lower()) for x in row[:1] if len(x) >= 2)
        if used and addr and not (addr & a_hex):
            return [f"the register's row \"{' '.join(u['text'].split())[:160]}\" gives its address {row[col]}: "
                    "name the register and give its address"]
    return []


_LIST_ITEM_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_\-\[\]:/]*$")


def _list_omissions(question: str, answer: str, units: list[dict]) -> list[str]:
    """A table cell that lists several names (alternate functions 'SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5') must be
    reported whole once the answer takes any item from it, unless the question itself names an item."""
    a_lower = normalize(answer).lower()
    q_lower = normalize(question).lower()
    issues = []
    for u in units:
        if not u.get("hdr"):
            continue
        for cell in u["text"].strip().strip("|").split("|"):
            items = [x.strip() for x in normalize(cell).split(",")]
            if len(items) < 2 or not all(_LIST_ITEM_RE.match(x) for x in items):
                continue
            low = [x.lower() for x in items]
            if any(_has_ident(x, q_lower) for x in low) or not any(_has_ident(x, a_lower) for x in low):
                continue
            miss = [items[k] for k, x in enumerate(low) if not _has_ident(x, a_lower)]
            if miss:
                issues.append(f"the row lists {', '.join(items)}; the answer omits {', '.join(miss)} - give every item")
    return list(dict.fromkeys(issues))


# --------------------------------------------------------------------------- verify
def _all_units(chunks: list[dict], q_pins: set) -> list[dict]:
    out = []
    for i, c in enumerate(chunks):
        ctx, hdr, units = _split_chunk(c)
        for u in units:
            unit = _unit(i, c, u, ctx, hdr)
            if q_pins and unit["pins"] and not (unit["pins"] & q_pins):
                continue
            out.append(unit)
    return out


def _ground(question: str, answer: str, chunks: list[dict], q_pins: set, quotes: list[str] = ()) -> list[dict] | None:
    """The LLM's quotes did not hold up: look for the row/sentence(s) of the retrieved chunks that state every
    value of the answer. Same rules apply afterwards; this only replaces a sloppy quote with the real one."""
    q_lower = normalize(question).lower()
    q_nums = {v for _s, v, _u in facts(question)}
    ans = re.sub(r"\bnot\s+(?:a\s+|an\s+)?[-+±]?(\d+(?:\.\d+)?)\s*(?:[kKMGmunp]?(?:Hz|V|A|W|ohm|F)\b|°C|%)?",
                 lambda m: " " if Decimal(m.group(1)) in q_nums else m.group(0), answer)
    need_nums = [(s, v, u) for s, v, u in facts(ans)]
    need_hex = _hex_ints(answer)
    need_ids = [i for i in identifiers(answer) if not _has_ident(i, q_lower)]
    if not (need_nums or need_hex or need_ids):
        return None
    pool = _all_units(chunks, q_pins)

    def covers(u, item):
        kind, x = item
        if kind == "num":
            s, v, unit = x
            return _num_ok(s, v, u["nums"]) and (unit is None or unit in u["units"])
        if kind == "hex":
            return x in u["hex"]
        return _has_ident(x, u["lower"])

    items = [("num", n) for n in need_nums] + [("hex", h) for h in need_hex] + [("id", i) for i in need_ids]
    qtoks = [{t for t in tokenize(q) if len(t) >= 2} for q in quotes]

    def likeness(u):                                      # tie-break: the row the model's quote was copying
        return max((sum(t in u["tokens"] for t in qt) / len(qt) for qt in qtoks if qt), default=0.0)

    scored = sorted(((sum(covers(u, it) for it in items), likeness(u), -len(u["text"]), k) for k, u in enumerate(pool)),
                    reverse=True)
    if not scored or scored[0][0] == 0:
        return None
    best = pool[scored[0][-1]]
    if scored[0][0] == len(items):
        return [best]
    for *_rest, k in scored[1:12]:                      # two rows/sentences together (e.g. 110 and 111 rows)
        u = pool[k]
        if all(covers(best, it) or covers(u, it) for it in items):
            return [best, u]
    return None


def _near_copies(evidence: list[dict], chunks: list[dict], q_pins: set, need: float = 0.8) -> list[dict] | None:
    """Each quote is a near-verbatim copy (most of its words, in the same row/sentence) of one real unit: the
    model shortened or re-punctuated a row ('Code indicators: U = matte tin'). Those units, else None."""
    pool = _all_units(chunks, q_pins)
    out = []
    for ev in evidence or []:
        qt = {t for t in tokenize(str((ev or {}).get("quote", ""))) if len(t) >= 2}
        if len(qt) < 3 or not pool:
            continue
        score, k = max((sum(t in u["tokens"] for t in qt) / len(qt), k) for k, u in enumerate(pool))
        if score >= need and pool[k] not in out:
            out.append(pool[k])
    return out or None


def _resembles(quote: str, units: list[dict], need: float = 0.6) -> bool:
    """Is this (non-verbatim) quote a sloppy copy of these units? Most of its terms must be in them."""
    qt = {t for t in tokenize(quote) if len(t) >= 2}
    if len(qt) < 2:
        return False
    have = set().union(*[set(u["tokens"]) for u in units])
    return sum(t in have for t in qt) / len(qt) >= need


def _condition_symbols(question: str) -> set[str]:
    """Symbols the question uses only to set a test condition ('... at VCC = 2.7 V'): they say WHICH row, not
    WHAT is asked, so the evidence need not repeat them (the condition check compares them instead)."""
    qn = normalize(question)
    out = set()
    for sym in conditions(question):
        every = len(re.findall(rf"(?<![\w]){re.escape(sym)}(?![\w])", qn, re.I))
        as_cond = len(re.findall(rf"(?<![\w]){re.escape(sym)}\s*=", qn, re.I))
        if every and every == as_cond:
            out.add(sym)
    # '... for VDD between 2.4 V and 5.5 V', 'with VCC from 3 V to 5 V': a range condition, not the subject
    for m in re.finditer(r"(?<![\w-])([A-Z][A-Za-z0-9_]{1,10})\s+(?:between|from|in\s+the\s+range(?:\s+of)?)\s+[-+]?\d", qn):
        sym = m.group(1).lower()
        every = len(re.findall(rf"(?<![\w]){re.escape(m.group(1))}(?![\w])", qn, re.I))
        if every == 1:
            out.add(sym)
    return out


def _part_descriptors(question: str) -> set[str]:
    """'max spi clock for mcp4921 dac?': the last word, right after the part number, describes the part (its
    device class); it does not name a function of it ('MCP2551 TXD timeout' and 'MCP9808 I2C address' keep it)."""
    qn = normalize(question)
    out = set()
    for part in extract_entities(question)["parts"]:
        for m in re.finditer(rf"{re.escape(part)}\s+([A-Za-z][A-Za-z0-9]{{1,8}})\s*\??\s*$", qn, re.I):
            if m.group(1).lower() not in _PACKAGES:
                out.add(m.group(1).lower())
    return out


def _is_interface(s: str) -> bool:
    return s in INTERFACES or bool(_IFACE_NUM_RE.fullmatch(s))


_SUPPLY_SYMS = {"vdd", "vcc", "vs", "vsupply", "vbat"}
_SUPPLY_TOKEN_RE = re.compile(r"v(?:dd|cc|ss|ee|bat|io|in|s)[a-z0-9_]*")


_ALIAS_RE = re.compile(r"([A-Za-z][\w-]*\d[\w-]*|[A-Z]{2,}[\w-]*)\s*\(\s*([A-Za-z][\w-]{1,15})\s*\)")


def _question_aliases(question: str) -> dict[str, set[str]]:
    """'5-pin SOT-23 (DBV) package', '20-pin PDIP (N20)': the question gives two names for one thing; a row
    or table that uses either of them names it."""
    out: dict[str, set[str]] = {}
    for a, b in _ALIAS_RE.findall(normalize(question)):
        ia, ib = identifiers(a) or {a.lower()}, identifiers(b) or {b.lower()}
        for x in ia:
            out.setdefault(x, set()).update(ib)
        for y in ib:
            out.setdefault(y, set()).update(ia)
    return out


_ANAPHOR_RE = re.compile(r"\b(?:this|these|that|those|its?|they|their)\b", re.I)


def _subject_in(s: str, u: dict, passage: dict, chunks: list[dict]) -> bool:
    """Is the question's subject s (an acronym, register or interface) named by this evidence unit?
    - by the unit itself or its table caption / section / header (also as a synonym);
    - by another row/sentence of the SAME quoted passage (a quote of two sentences is read as one statement);
    - as a datasheet symbol: a quantity letter before the name (VEN for EN, fSCL for SCL, tSU ...);
    - a single supply pin (VDD, VCC): by a sentence about 'the supply' that names no supply pin;
    - for an interface (I2C, SPI ...): by the chunk the unit is in, when that chunk names no other interface."""
    if _mentions(s, u["tokens"]):
        return True
    key = (u.get("chunk"), u.get("qid"))
    if u.get("qid") is not None and _mentions(s, passage.get(key, set())):
        return True
    raw = normalize(f"{u['text']}\n{u.get('ctx') or ''}")
    if re.search(rf"(?<![A-Za-z0-9])[VIftRCP]{re.escape(s.upper())}(?![A-Za-z0-9])", raw):
        return True
    if s in _SUPPLY_SYMS and re.search(r"\bsupply\b", raw, re.I) and not any(
            t != s and _SUPPLY_TOKEN_RE.fullmatch(t) for t in u["tokens"]):
        return True                                  # 'requires a voltage supply within 2.7V and 5.5V' for VDD
    ci = u.get("chunk")
    if isinstance(ci, int) and ci < len(chunks):
        if s in _PACKAGES or any(s.startswith(p) and len(p) >= 3 for p in _PACKAGES):
            # a package name only says WHICH part variant: named anywhere in this part's retrieved text is enough
            # (a pin table with one column per package is judged by the pin-column check)
            doc = chunks[ci].get("doc_id")
            if any(c.get("doc_id") == doc and _mentions(s, set(tokenize(c.get("text") or "", drop_stopwords=False)))
                   for c in chunks):
                return True
        if chunks[ci].get("type") != "table" and _ANAPHOR_RE.search(u["text"]):
            # 'The maximum current this LDO can offer is 40 mA.': 'this' refers to the 1-2 sentences before it
            _ctx, _hdr, sents = _split_chunk(chunks[ci])
            if u["text"] in sents:
                j = sents.index(u["text"])
                prev = set(tokenize(" ".join(sents[max(0, j - 2):j]), drop_stopwords=False))
                if _mentions(s, prev):
                    return True
    if _is_interface(s) and isinstance(u.get("chunk"), int) and u["chunk"] < len(chunks):
        toks = set(tokenize(chunks[u["chunk"]].get("text") or "", drop_stopwords=False))
        others = {t for t in toks if _is_interface(t) and t != s and t not in SYNONYMS.get(s, [])
                  and not t.startswith(s) and not s.startswith(t)}
        if _mentions(s, toks) and not others:
            return True
    return False


_COND_LEAD_RE = re.compile(r"(?:=|<|>|\bat|\bwith|\bfor(?:\s+an?)?|\bto|\bfrom|\bbelow|\babove|\bover|\bunder|"
                           r"\bbetween|\band)\s*(?:a\s+|an\s+)?[-+±]?$", re.I)


def _question_values(question: str) -> tuple[list, list]:
    """(descriptor values, condition values) of the question. '... the internal 1.8 V LDO', '(3.3 V version)' name
    WHAT is asked; '... at VCC = 2.7 V', 'with 5 mV overdrive', 'RL = 5.1 kOhm' set the test condition."""
    qn = _prep_numbers(question)
    desc, cond = [], []
    for m in _NUM_UNIT_RE.finditer(qn):
        try:
            val = Decimal(m.group("num"))
        except InvalidOperation:
            continue
        unit = _canon_unit(m) if (m.group("base") or m.group("sym")) else None
        lead = qn[max(0, m.start() - 16):m.start()]
        (cond if _COND_LEAD_RE.search(lead) else desc).append((val, unit))
    return desc, cond


def _echoes(question: str, values: list[tuple[str, Decimal, str | None]]) -> tuple[list, list]:
    """(descriptor echoes, condition echoes): answer values that repeat a value the question states."""
    desc, cond = _question_values(question)

    def hit(v, u, pool):
        return any(v == qv and (u is None or qu is None or u == qu) for qv, qu in pool)
    d = [(s, v, u) for s, v, u in values if hit(v, u, desc) and not hit(v, u, cond)]
    c = [(s, v, u) for s, v, u in values if hit(v, u, cond)]
    return d, c


_WHICH_PIN_Q = re.compile(r"\b(?:which|what)\s+pin\b(?!s)|\bpin\s+number\b(?!s)", re.I)


def _check(question: str, answer: str, units: list[dict], chunks: list[dict], q_pins: set,
           pol_out: dict | None = None):
    issues: list[str] = []
    unsupported: list[str] = []
    checked: list[dict] = []
    cond_syms = _condition_symbols(question)
    descr = _part_descriptors(question)
    subjects = [s for s in dict.fromkeys(subjects_of(question) + count_qualifiers(question))
                if s not in cond_syms and s not in descr]
    q_facts = facts(question)
    q_nums = {v for _s, v, _u in q_facts}
    q_lower = normalize(question).lower()
    yesno = bool(_YESNO_Q.match(question))

    # numbers repeated from the question only to deny them ("not 5 V tolerant") are judged by the polarity check
    ans_for_values = re.sub(r"\bnot\s+(?:a\s+|an\s+)?[-+±]?(\d+(?:\.\d+)?)\s*(?:[kKMGmunp]?(?:Hz|V|A|W|ohm|F)\b|°C|%)?",
                            lambda m: " " if Decimal(m.group(1)) in q_nums else m.group(0), answer)
    all_facts = facts(ans_for_values)
    echo_desc, echo_cond = _echoes(question, all_facts)
    # a value the question itself states is not a new claim. One that names the asked thing ('the 1.8 V LDO',
    # 'the 2x3 DFN') needs no evidence; one that sets a test condition ('at VCC = 2.7 V', 'RL = 5.1 kOhm') must be
    # in the quoted evidence (any quoted unit) but need not name the subject. In a yes/no answer neither is a claim
    # (the polarity check judges them). An answer made only of echoed values is checked in full.
    own = [f for f in all_facts if f not in echo_desc and f not in echo_cond]
    negative = bool(re.match(r"^\W*no\b", answer, re.I) or (not re.match(r"^\W*yes\b", answer, re.I)
                                                            and _NEG_RE.search(answer)))
    if yesno and negative:
        val_facts, cond_facts = own, []                    # 'No, it cannot be powered from 5 V': 5 V is denied
    elif yesno:
        val_facts, cond_facts = all_facts, []              # 'Yes, 3.3 V ...': the echoed value is the claim
    elif own:
        val_facts, cond_facts = own, echo_cond
    else:
        val_facts, cond_facts = all_facts, []
    # ... and in the SAME row/sentence (or its quoted passage, or its table caption) as the answer's own values:
    # the 1.3 us of one row is not the value at the conditions of another row
    own_sup = [u for u in units if any(_num_ok(s, v, u["nums"]) and (un is None or un in u["units"]) for s, v, un in own)]
    own_keys = {(u.get("chunk"), u.get("qid")) for u in own_sup if u.get("qid") is not None}
    cond_pool = own_sup + [u for u in units if (u.get("chunk"), u.get("qid")) in own_keys and u not in own_sup]
    cond_have = [(u["nums"] | {(s, v) for s, v, _un in facts(u.get("ctx") or "")},
                  u["units"] | _units_in(u.get("ctx") or "")) for u in cond_pool]
    for sign, val, unit in cond_facts:
        if not any(_num_ok(sign, val, nums) and (unit is None or unit in uns) for nums, uns in cond_have):
            label = f"{sign}{val}" + (f" {unit}" if unit else "")
            issues.append(f"{label} (the question's condition) is not in the quoted source text: quote the row or "
                          "sentence for that condition")
            unsupported.append(label)
            checked.append({"kind": "value", "value": label, "ok": False})

    passage: dict = {}
    for u in units:
        if u.get("qid") is not None:
            passage.setdefault((u.get("chunk"), u.get("qid")), set()).update(u["tokens"])

    aliases = _question_aliases(question)

    def has_subj(s: str, u: dict) -> bool:
        return any(_subject_in(x, u, passage, chunks) for x in {s} | aliases.get(s, set()))

    def bound(cands: list[dict]) -> list[dict]:
        return [u for u in cands if all(has_subj(s, u) for s in subjects)] if subjects else cands

    def missing_subjects(cands: list[dict]) -> list[str]:
        return [s for s in subjects if not any(has_subj(s, u) for u in cands)] or subjects

    def subject_row(miss: list[str], has_value) -> str:
        """Retry hint: the retrieved row/sentence that names the missing subject, holds a value of the asked
        kind and shares the most words with the question (Q: 'address offset of REG' -> 'Address offset: 0x18'
        under REG's heading)."""
        q_terms = {t for t in content_terms(question) if len(t) >= 3}
        best, best_score = None, 0
        for u in _all_units(chunks, q_pins):
            if not has_value(u) or not all(has_subj(s, u) for s in miss):
                continue
            score = len(q_terms & set(tokenize(u["text"])))
            if score > best_score:
                best, best_score = u, score
        if best is None:
            return ""
        return f"; the row \"{' '.join(best['text'].split())[:200]}\" names {', '.join(s.upper() for s in miss)}"

    for sign, val, unit in val_facts:
        label = f"{sign}{val}" + (f" {unit}" if unit else "")
        sup = [u for u in units if _num_ok(sign, val, u["nums"]) and (unit is None or unit in u["units"])]
        if not sup:
            near = [u for u in units if _num_ok(sign, val, u["nums"])]
            issues.append(f"{label}: the quoted row/sentence has {val} but not the unit {unit}" if near and unit else
                          f"{label} is not in the quoted source text")
            unsupported.append(label)
            checked.append({"kind": "value", "value": label, "ok": False})
            continue
        if not bound(sup):
            miss = missing_subjects(sup)
            names = ", ".join(s.upper() + "".join(f" or {a.upper().replace('IO', 'I/O')}" for a in SYNONYMS.get(s, [])[:1])
                              for s in miss)
            issues.append(f"{label} comes from a passage that does not mention {', '.join(s.upper() for s in miss)}; "
                          f"take the value from a row or sentence that names {names}"
                          + subject_row(miss, lambda u, s=sign, v=val: _num_ok(s, v, u["nums"]) or bool(u["nums"])))
            unsupported.append(label)
            checked.append({"kind": "value", "value": label, "ok": False})
            continue
        checked.append({"kind": "value", "value": label, "ok": True})

    have_hex = set().union(*[u["hex"] for u in units]) if units else set()
    written = {}
    for hs in sorted(hexes(answer)):
        try:
            written.setdefault(int(hs, 16), hs)
        except ValueError:
            pass
    q_hex = _hex_ints(question)
    for h in sorted(_hex_ints(answer)):
        label = written.get(h, f"0x{h:X}")
        sup = [u for u in units if h in u["hex"]]
        ok = (h in q_hex and yesno) or (bool(sup) and bool(bound(sup)))
        if not ok:
            issues.append(f"{label} is not in the quoted source text" if h not in have_hex else
                          f"{label} comes from a passage that does not mention "
                          f"{', '.join(s.upper() for s in missing_subjects(sup))}"
                          + subject_row(missing_subjects(sup), lambda u: bool(u["hex"])))
            unsupported.append(label)
        checked.append({"kind": "hex", "value": label, "ok": ok})

    for ident in sorted(identifiers(answer)):
        ok = _has_ident(ident, q_lower) or any(_has_ident(ident, u["lower"]) for u in units)
        if not ok:
            unsupported.append(ident.upper())
        checked.append({"kind": "name", "value": ident.upper(), "ok": ok})
    bad_names = [c["value"] for c in checked if c["kind"] == "name" and not c["ok"]]
    if bad_names:
        issues.append("names not present in the quoted source text: " + ", ".join(bad_names))

    if _SPELLED_RE.search(answer):
        issues.append("numbers must be written as digits copied from the datasheet")

    if _WHICH_PIN_Q.search(question) and not yesno and not all_facts and not _hex_ints(answer) \
            and not [i for i in identifiers(answer) if not _has_ident(i, q_lower)]:
        issues.append("the answer does not name the pin: give its number (and name) from the pin table")

    # the row a value comes from must be the row of its table that matches the question best
    num_items: list[tuple[str, callable]] = []
    for sign, val, unit in val_facts:
        num_items.append((f"{sign}{val}" + (f" {unit}" if unit else ""),
                          lambda u, s=sign, v=val, un=unit: _num_ok(s, v, u["nums"]) and (un is None or un in u["units"])))
    items = list(num_items)
    for h in sorted(_hex_ints(answer)):
        items.append((written.get(h, f"0x{h:X}"), lambda u, h=h: h in u["hex"]))
    for ident in sorted(identifiers(answer)):
        if not _has_ident(ident, q_lower):
            items.append((ident.upper(), lambda u, i=ident: _has_ident(i, u["lower"])))
    if not issues:
        issues += _row_choice_issues(question, items, units, chunks, q_pins)
    issues += _list_omissions(question, answer, units)
    issues += _bound_issues(question, val_facts, answer, units)
    issues += _label_conflicts(question, answer)
    issues += _column_issues(question, val_facts, answer, units)
    issues += _condition_issues(question, items, units)
    issues += _enum_condition_issues(question, answer, units)
    issues += _section_issues(question, num_items, units)
    issues += _subset_count_issues(question, val_facts, units, chunks)
    issues += _enum_code_issues(answer, units, question)
    issues += _register_address_issues(question, answer, units)

    if yesno:
        pol_issue = _check_polarity(question, answer, q_pins, q_facts, units, chunks, subjects, pol_out)
        word = re.split(r"[,.;]", answer.strip())[0][:24]
        if pol_issue:
            issues.append(pol_issue)
            checked.append({"kind": "polarity", "value": word, "ok": False})
        elif re.match(r"^\W*(yes|no)\b", answer, re.I):
            checked.append({"kind": "polarity", "value": word, "ok": True})
    issues += _pin_row_issues(question, answer, units, chunks)
    issues += _circular_issues(question, answer)
    return list(dict.fromkeys(issues)), unsupported, checked


_PIN_NO_Q = re.compile(r"\b(?:which|what)\s+(?:pin|pin\s+number|pin\s+no\.?|ball)\b|\bpin\s+number\s+(?:is|of|for)\b", re.I)
_NAME_TOK_RE = re.compile(r"(?<![\w])[A-Za-z0-9][A-Za-z0-9_+\-#/]*")


def _pin_tables(chunks: list[dict]):
    for i, c in enumerate(chunks):
        if c.get("type") != "table":
            continue
        _ctx, hdr, rows = _split_chunk(c)
        if re.search(r"\bpin\b|\bball\b|\bterminal\b", hdr, re.I):
            yield i, rows


def _pin_row_issues(question: str, answer: str, units: list[dict], chunks: list[dict]) -> list[str]:
    """'Which pin is 2OUT?': the pin number must come from the row of 2OUT, not from the 1OUT row next to it."""
    if not _PIN_NO_Q.search(question):
        return []
    names = set()
    for _i, rows in _pin_tables(chunks):
        for row in rows:
            cells = {c.upper() for c in _cells(row)}
            names |= {t.upper() for t in _NAME_TOK_RE.findall(question) if t.upper() in cells and re.search(r"[A-Za-z]", t)}
    loose = not names
    if loose:
        # no pin table was retrieved: the asked pin's name still has to be in the row/sentence of the number
        titles = {str(c.get("doc_title") or "").upper() for c in chunks}
        for t in _NAME_TOK_RE.findall(question):
            tu = t.upper()
            if (2 <= len(t) <= 8 and re.search(r"[A-Z]", t) and (re.search(r"\d", t) or t.isupper())
                    and not any(tu and (tu in ti or ti in tu) for ti in titles if ti)
                    and not any(t.lower().startswith(p) for p in _PACKAGES) and tu not in {"PIN", "NO", "ID"}):
                names.add(tu)
    if not names:
        return []

    def nums_of(text: str) -> set:                       # numbers, not the digits inside a name such as 2OUT
        for n in names:
            text = re.sub(rf"(?<![\w]){re.escape(n)}(?![\w])", " ", text, flags=re.I)
        return {v for _s, v, _u in facts(text)}
    ans_nums = nums_of(answer)
    if not ans_nums:
        return []
    rows_used = [u for u in units if loose or u["text"].startswith("|")]
    if not rows_used:
        return []
    for u in rows_used:
        if loose:
            named = any(re.search(rf"(?<![\w]){re.escape(n)}(?![\w])", u["text"], re.I) for n in names)
        else:
            named = bool({c.upper() for c in _cells(u["text"])} & names)
        if named and ans_nums & nums_of(u["text"]):
            return []
    return [f"the pin number must come from the row/sentence of {', '.join(sorted(names))}; the quoted text "
            f"\"{' '.join(rows_used[0]['text'].split())[:120]}\" does not give that pin's number"]


def _misquote_hints(question: str, answer: str, evidence: list[dict], chunks: list[dict], q_pins: set) -> list[str]:
    """Retry feedback only (the attempt has already failed): for a quote that is not verbatim, show the real
    row/sentence it was copying, and whether a sibling row matches the question better."""
    pool = _all_units(chunks, q_pins)
    hints = []
    for ev in evidence or []:
        quote = str((ev or {}).get("quote", ""))
        qt = {t for t in tokenize(quote) if len(t) >= 2}
        if len(qt) < 2 or not pool:
            continue
        best = max(pool, key=lambda u: sum(t in u["tokens"] for t in qt) / len(qt))
        if not _resembles(quote, [best]):
            continue
        hints.append(f"your quote is not in the chunks; the row/sentence it resembles reads \"{' '.join(best['text'].split())[:200]}\"")
        items = [(i.upper(), lambda u, i=i: _has_ident(i, u["lower"])) for i in sorted(identifiers(answer))
                 if not _has_ident(i, normalize(question).lower())]
        hints += _row_choice_issues(question, items, [best], chunks, q_pins)
    return list(dict.fromkeys(hints))[:3]


_CODE_RE = re.compile(r"[A-Z][A-Za-z]{1,3}")


def _pin_code_binding(answer: str, chunks: list[dict], q_pins: set):
    """Codes a pin table assigns per pin (FT, TTa: cells of pin rows that the legend defines) may only be
    attributed to the asked pin if its own row carries them. Returns (issue, (chunk_index, row) to cite)."""
    defs = _legend(chunks)
    own, codes = [], set()
    for i, c in enumerate(chunks):
        if c.get("type") != "table":
            continue
        _ctx, _hdr, rows = _split_chunk(c)
        for r in rows:
            pins = {p.upper() for p in PIN_RE.findall(normalize(r))}
            if not pins:
                continue
            cells = {x.strip() for x in normalize(r).strip().strip("|").split("|")}
            codes |= {x for x in cells if _CODE_RE.fullmatch(x) and x in defs}
            if pins & q_pins:
                own.append((i, r, cells))
    # codes defined on the same legend line as a pin-row code are pin codes too ('FT = ...; TTa = ...; TC = ...')
    for c in chunks:
        for line in normalize(c.get("text") or "").split("\n"):
            line_codes = {k for k, _m in _LEGEND_RE.findall(line)} | {k for _m, k in _LEGEND_PAREN_RE.findall(line)}
            if line_codes & codes:
                codes |= {k for k in line_codes if _CODE_RE.fullmatch(k)}
    a = normalize(answer)
    said = {k for k in codes if re.search(rf"(?<![\w/]){re.escape(k)}(?![\w/])", a)}
    if not said:
        return None, None
    pin = ", ".join(sorted(q_pins))
    match = [(i, r) for i, r, cells in own if said <= cells]
    if match:
        return None, match[0]
    if own:
        return (f"the {pin} row reads \"{' '.join(own[0][1].split())[:200]}\", which does not show "
                f"{', '.join(sorted(said))}; take the code from the {pin} row"), None
    return f"no {pin} row was found in the context to confirm {', '.join(sorted(said))}", None


_DESC_Q = re.compile(r"^\s*what\s+(?:does|do)\s+.+?\s+do\b|^\s*what\s+is\s+the\s+(?:function|purpose|role)\s+of\b", re.I)


def _covers_words(description: str, answer: str, need: float = 0.75) -> bool:
    """The answer states the description in the datasheet's words, maybe reordered or with small joining
    words: at least 75 % of the description's content words (5 or more) are in the answer."""
    want = {t for t in tokenize(description) if len(t) >= 2}
    if len(want) < 5:
        return False                      # a short cell ('Serial data output') is quoted as is
    have = set(tokenize(answer))
    have |= {t[:-1] for t in have if t.endswith("s")} | {t + "s" for t in have}
    return sum(1 for t in want if t in have) >= need * len(want)


def _description_issues(question: str, answer: str, chunks: list[dict]) -> list[str]:
    """'What does pin 5 SDO do?': the asked pin's row has a Description cell ('Serial data output'); the answer
    must give it, in the datasheet's words, instead of a free gloss."""
    if not _DESC_Q.match(question) or re.search(r"\b(?:if|when|while|whenever)\b", question, re.I):
        return []                                    # 'what does it do IF the pin floats' asks a behaviour, not the cell
    qn = normalize(question)
    ents = extract_entities(question)
    names = {p.lower() for p in ents["pins"]}
    names |= {m.lower() for m in re.findall(r"\bpins?\s+(?:\d+\s+)?([A-Z][A-Za-z0-9_]+)\b", qn)
              + re.findall(r"\b([A-Z][A-Za-z0-9_]+)\s+pins?\b", qn)}
    names -= {p.lower() for p in ents["parts"]}
    if not names:
        return []
    a = _squash(answer)
    for c in chunks:
        if c.get("type") != "table":
            continue
        _ctx, hdr, rows = _split_chunk(c)
        h = _cells(hdr)
        col = next((k for k, x in enumerate(h) if x in ("description", "function", "pin function")), None)
        if col is None:
            continue
        for r in rows:
            cells = _cells(r)
            if len(cells) == len(h) and set(cells) & names and len(cells[col]) >= 3 and cells[col] not in a                     and not _covers_words(cells[col], answer):
                return [f"the row \"{' '.join(r.split())[:200]}\" describes it as \"{r.strip().strip('|').split('|')[col].strip()}\": "
                        "give that description in the datasheet's words"]
    return []


# --------------------------------------------------------------------------- comparisons (two or more parts)
_PART_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]*")
_CLAUSE_SPLIT_RE = re.compile(r"\s*,?\s*\b(?:versus|vs\.?|while|whereas|than|compared\s+(?:to|with)|but|so|hence|thus)\b\s*", re.I)
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?;:])\s+|\n+")
_NOT_STATED_RE = re.compile(r"\bnot\s+(?:stated|found|given|specified|listed|provided|shown)\b|"
                            r"\bdoes(?:\s+not|n't)\s+(?:state|specify|give|list)\b|\bno\s+(?:value|data)\b", re.I)
_QUANT_RE = re.compile(r"\b(?:both|each|all|neither)\b", re.I)
_CMP_UP = r"higher|greater|larger|bigger|more|faster|longer|highest|greatest|largest|biggest|most|fastest|longest|exceeds?"
_CMP_DOWN = r"lower|less|fewer|smaller|slower|shorter|lowest|least|fewest|smallest|slowest|shortest"
_CMP_VAGUE = r"better|worse|best|worst|wider|narrower|widest|narrowest"
_CMP_RE = re.compile(rf"\b(?:(?P<up>{_CMP_UP})|(?P<down>{_CMP_DOWN})|(?P<vague>{_CMP_VAGUE}))\b(?P<num>\s+than\s+[-+±]?\d)?", re.I)
_CMP_MARK_RE = re.compile(r"\b(?:than|versus|vs\.?|compared\s+(?:to|with)|over)\b", re.I)
_PREFIX = {"": Decimal(1), "k": Decimal(10) ** 3, "M": Decimal(10) ** 6, "G": Decimal(10) ** 9,
           "m": Decimal(10) ** -3, "u": Decimal(10) ** -6, "n": Decimal(10) ** -9, "p": Decimal(10) ** -12}
_BASES = {"Hz", "V", "A", "W", "ohm", "F", "bps", "baud", "bit", "byte", "LSB", "ppm", "dBm", "dB", "hPa", "Pa", "s", "B"}
_DENY_Q_NUM_RE = re.compile(r"\bnot\s+(?:a\s+|an\s+)?[-+±]?(\d+(?:\.\d+)?)\s*(?:[kKMGmunp]?(?:Hz|V|A|W|ohm|F)\b|°C|%)?")


def _alias_match(token: str, alias: str) -> bool:
    a, b = token.upper().strip("-_"), alias.upper()
    return (len(a) >= 4 and len(b) >= 4 and any(ch.isdigit() for ch in b)
            and (a.startswith(b) or b.startswith(a)))


def comparison_groups(question: str, chunks: list[dict]) -> list[dict]:
    """Fallback when retrieval did not pass its part groups: the question's parts, each with the doc_ids of the
    retrieved chunks whose datasheet title matches it. Two or more groups make the question a comparison."""
    groups: list[dict] = []
    titles = {c.get("doc_id"): c.get("doc_title") or "" for c in chunks}
    qu = normalize(question).upper()
    for p in sorted(extract_entities(question)["parts"], key=lambda x: qu.find(x.upper()) % (len(qu) + 1)):
        ids = {d for d, t in titles.items() if t and _alias_match(p, t)}
        if not ids:
            continue
        same = next((g for g in groups if set(g["doc_ids"]) & ids), None)
        if same:
            same["doc_ids"] = sorted(set(same["doc_ids"]) | ids)
            same["aliases"].append(p)
        else:
            groups.append({"part": p, "doc_ids": sorted(ids), "aliases": [p, *(titles[d] for d in sorted(ids))]})
    return groups if len(groups) >= 2 else []


def _mentions_of(text: str, groups: list[dict]) -> list[tuple[int, int, int]]:
    """(start, end, group index) of every part name in the text."""
    out = []
    for m in _PART_TOKEN_RE.finditer(text):
        for gi, g in enumerate(groups):
            if any(_alias_match(m.group(0), a) for a in g["aliases"]):
                out.append((m.start(), m.end(), gi))
    return out


def _masked(text: str, spans) -> str:
    for s, e, _g in sorted(spans, reverse=True):
        text = text[:s] + " " * (e - s) + text[e:]
    return text


def _clauses(sentence: str, groups: list[dict]) -> list[str]:
    """A sentence split where one part's statement ends and another's begins: '... 1.6 uA, versus 5 mA for the
    LD1117' / '... (800 mA) than the TPS7A20 (300 mA)' / 'the A ... and the B ...'."""
    out = []
    for c in _CLAUSE_SPLIT_RE.split(sentence):
        parts = {g for _s, _e, g in _mentions_of(c, groups)}
        if len(parts) >= 2:
            out += re.split(r"\s*,?\s*\band\b\s*", c)
        else:
            out.append(c)
    return [c for c in out if c.strip()]


def _magnitude(val: Decimal, unit: str | None) -> tuple[str, Decimal] | None:
    if unit is None:
        return None
    if unit in ("°C", "°F", "%") or unit in _BASES:
        return unit, val
    if unit[0] in _PREFIX and unit[1:] in _BASES:
        return unit[1:], val * _PREFIX[unit[0]]
    return unit, val


def _comparison_issues(question: str, answer: str, units: list[dict], groups: list[dict]) -> list[str]:
    """A comparison answer must bind every value to the right part: a number quoted from the MCP1700 datasheet
    cannot be presented as the LD1117's. Every part needs a value (or an explicit 'not stated'), and a stated
    comparison ('the MCP1700 has the lower ...') must agree with the bound values."""
    q_nums = {v for _s, v, _u in facts(question)}
    q_hex = _hex_ints(question)
    names = [g["part"] for g in groups]
    issues: list[str] = []
    bound: dict[int, list[tuple[str, Decimal, str | None]]] = {gi: [] for gi in range(len(groups))}
    not_stated: set[int] = set()
    has_value: set[int] = set()
    any_value = False

    def supported(gi, kind, x):
        ids = set(groups[gi]["doc_ids"])
        for u in units:
            if u["doc_id"] not in ids:
                continue
            if kind == "hex" and x in u["hex"]:
                return True
            if kind == "num" and _num_ok(x[0], x[1], u["nums"]) and (x[2] is None or x[2] in u["units"]):
                return True
        return False

    owner: int | None = None
    for sentence in _SENT_SPLIT_RE.split(normalize(answer)):
        if not sentence.strip():
            continue
        s_parts = sorted({g for _s, _e, g in _mentions_of(sentence, groups)})
        quant = bool(_QUANT_RE.search(sentence))
        for clause in _clauses(sentence, groups):
            spans = _mentions_of(clause, groups)
            parts = sorted({g for _s, _e, g in spans})
            if len(parts) == 1:
                owner = parts[0]
            owners = (s_parts or list(range(len(groups)))) if quant else (parts if parts else
                                                                          ([owner] if owner is not None else []))
            if _NOT_STATED_RE.search(clause):
                not_stated.update(owners)
            text = _DENY_Q_NUM_RE.sub(lambda m: " " if Decimal(m.group(1)) in q_nums else m.group(0), _masked(clause, spans))
            items = [("num", f) for f in facts(text)] + [("hex", h) for h in sorted(_hex_ints(text))]
            for kind, x in items:
                label = (f"{x[0]}{x[1]}" + (f" {x[2]}" if x[2] else "")) if kind == "num" else f"0x{x:X}"
                from_q = (x[1] in q_nums) if kind == "num" else (x in q_hex)
                if not from_q:
                    any_value = True
                if len(owners) != 1 and not quant:
                    if not from_q:
                        issues.append(f"{label}: say which part it belongs to - write each part's value next to its "
                                      f"name, for example \"{names[0]}: ...; {names[1]}: ...\"")
                    continue
                for gi in owners:
                    if supported(gi, kind, x):
                        has_value.add(gi)
                        if kind == "num":
                            bound[gi].append(x)
                        continue
                    if from_q and (len(owners) != 1 or quant):
                        continue
                    other = [names[o] for o in range(len(groups)) if o != gi and supported(o, kind, x)]
                    issues.append(f"{label} is given for the {names[gi]}, but no quote from the {names[gi]} datasheet "
                                  "states it" + (f" (it is quoted from the {other[0]} datasheet)" if other else ""))

    if any_value:
        for gi, name in enumerate(names):
            if gi not in has_value and gi not in not_stated:
                issues.append(f"the answer gives no value for the {name}: quote the {name} row or sentence that "
                              f"states it and give its value, or write \"{name}: not stated in its datasheet\"")
    else:
        cited = {u["doc_id"] for u in units}
        for gi, name in enumerate(names):
            if not set(groups[gi]["doc_ids"]) & cited and gi not in not_stated:
                issues.append(f"no quote from the {name} datasheet: quote the {name} row or sentence too, or write "
                              f"\"{name}: not stated in its datasheet\"")

    # the comparison itself ('the MCP1700 has the lower quiescent current') must follow from the bound values
    for sentence in _SENT_SPLIT_RE.split(normalize(answer)):
        claims = [m for m in _CMP_RE.finditer(sentence) if not m.group("num")]
        spans = _mentions_of(sentence, groups)
        if not claims or not spans:
            continue
        m = claims[0]
        word = m.group(0).split()[0]
        body = re.sub(r"^\W*(?:yes|no)\b\W*", "", sentence, flags=re.I)
        if m.group("vague") or _NEG_RE.search(body):
            issues.append(f"the comparison \"{' '.join(sentence.split())[:160]}\" cannot be checked: give each part's "
                          "value and say which one is higher or lower")
            continue
        mark = _CMP_MARK_RE.search(sentence)
        after = [g for s, _e, g in spans if mark and s > mark.start()]
        loser = after[0] if after else None
        winners = list(dict.fromkeys(g for _s, _e, g in spans if g != loser))
        losers = [loser] if loser is not None else [g for g in range(len(groups)) if g not in winners]
        if len(winners) != 1 or not losers:
            issues.append(f"the comparison \"{' '.join(sentence.split())[:160]}\" does not say clearly which part is "
                          f"{word}: write for example \"the {names[0]} has the {word.lower()} value\"")
            continue
        w = winners[0]

        def mags(gi):
            out: dict[str, list[Decimal]] = {}
            for _s, v, u in bound[gi]:
                mg = _magnitude(v, u)
                if mg:
                    out.setdefault(mg[0], []).append(mg[1])
            return out

        up = bool(m.group("up"))
        for lo in losers:
            a, b = mags(w), mags(lo)
            shared = [base for base in a if base in b]
            holds = [base for base in shared if (max(a[base]) > max(b[base]) if up else min(a[base]) < min(b[base]))]
            wrong = [base for base in shared if (max(a[base]) < max(b[base]) if up else min(a[base]) > min(b[base]))]
            if wrong or not holds:
                why = ("contradicts the quoted values" if wrong else
                       "cannot be checked: give both parts' values with their units")
                issues.append(f"\"the {names[w]} ... {word.lower()} ... {names[lo]}\" {why}")
    return list(dict.fromkeys(issues))


_UNIT_CELL_RE = re.compile(r"(?:[munpkMG]?(?:Hz|V|A|W|s|F|Ω|ohm)|°C|%|Mbps|kbps|bits?|bytes?|LSB)", re.I)


def _quote_parts(quote: str, text: str) -> list[str]:
    """Quotes that are not one verbatim line but still copy the chunk:
    - a row with a unit cell appended that the row does not have ('... | 25 | - | MHz': the unit is in a merged
      cell above): the quote without that trailing unit;
    - several rows of one list joined with ' | ' ('Storage Temperature ... -65°C to +150°C | VDD ... +6.5V'):
      each row on its own, every one of them found, each with words in it (a bare number never matches alone).
    The values are then checked against those rows as usual."""
    segs = [s.strip() for s in quote.strip().strip("|").split("|")]
    while len(segs) >= 3 and _UNIT_CELL_RE.fullmatch(segs[-1]):
        segs = segs[:-1]
        trimmed = " | ".join(segs)
        if quote_in(trimmed, text):
            return [trimmed]
    segs = [s.strip() for s in quote.strip().strip("|").split("|") if s.strip()]
    if len(segs) >= 2 and all(len(re.findall(r"[A-Za-z]", s)) >= 3 for s in segs) \
            and all(quote_in(s, text) for s in segs):
        lines = [ln for ln in text.splitlines() if ln.strip()]
        hits = [next((k for k, ln in enumerate(lines) if quote_in(s, ln)), None) for s in segs]
        if None not in hits and len(set(hits)) == len(segs):
            return segs
    return []


_LC_UNITS = {"v": "V", "mv": "mV", "kv": "kV", "ma": "mA", "ua": "uA", "na": "nA", "pf": "pF", "nf": "nF",
             "uf": "uF", "hz": "Hz", "khz": "kHz", "mhz": "MHz", "ghz": "GHz", "ns": "ns", "us": "us", "ms": "ms",
             "ps": "ps", "mw": "mW", "kohm": "kOhm", "ohm": "Ohm", "db": "dB", "dbm": "dBm"}
_LC_UNIT_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s?(" + "|".join(sorted(_LC_UNITS, key=len, reverse=True)) + r")\b")


def question_units(question: str) -> str:
    """'at 4.5v, 50pf' -> 'at 4.5 V, 50 pF': informal questions write units in lower case, which the value and
    condition checks would otherwise read as bare numbers."""
    return _LC_UNIT_RE.sub(lambda m: f"{m.group(1)} {_LC_UNITS[m.group(2)]}", question)


_REL_SYM_RE = re.compile(r"\b(V(?:DD|CC|IN|S|BAT|DDIO)[A-Z0-9_]*)\s*[+\-\u2212]\s*\d")


def _circular_issues(question: str, answer: str) -> list[str]:
    """'The absolute maximum supply voltage VDD is VDD+0.3 V': a limit written relative to the asked supply is a
    pin-voltage limit, not the supply's own value."""
    q_up = normalize(question).upper()
    out = []
    for m in _REL_SYM_RE.finditer(normalize(answer)):
        sym = m.group(1).upper()
        if re.search(rf"(?<![A-Z0-9_]){re.escape(sym)}(?![A-Z0-9_])", q_up) and not re.search(r"\b(?:PIN|PINS|INPUT|I/O|IO)\b", q_up):
            out.append(f"{m.group(0)}... is written relative to {sym} (a limit for other pins), not the value of {sym} "
                       f"itself: give the value the datasheet states for {sym}")
    return out


def verify(question: str, answer: str, evidence: list[dict], chunks: list[dict], groups: list[dict] | None = None) -> dict:
    """chunks: the retrieved chunks in prompt order ([C1] = chunks[0]). groups: the compared parts
    (retrieve's res["compare"]); when None they are derived from the question's part names and the chunks."""
    pol_out: dict = {}
    question = question_units(question)
    notes: list[str] = []
    valid: list[dict] = []
    for ev in evidence or []:
        quote = str((ev or {}).get("quote", ""))
        n = (ev or {}).get("chunk")
        cand = [n - 1] if isinstance(n, int) and 1 <= n <= len(chunks) else []
        cand += [i for i in range(len(chunks)) if i not in cand]          # tolerate a wrong chunk number
        hit = next((i for i in cand if quote_in(quote, chunks[i]["text"])), None)
        if hit is None:
            parts = next(((i, ps) for i in cand for ps in [_quote_parts(quote, chunks[i]["text"])] if ps), None)
            if parts:
                valid += [{"chunk_index": parts[0], "quote": p} for p in parts[1]]
                continue
            notes.append(f"quote not found verbatim: {quote[:80]!r}")
        else:
            valid.append({"chunk_index": hit, "quote": quote})

    q_pins = set(extract_entities(question)["pins"])
    units: list[dict] = []
    kept: list[dict] = []
    for qid, v in enumerate(valid):
        us = _units_for(v["quote"], v["chunk_index"], chunks[v["chunk_index"]])
        for u in us:
            u["qid"] = qid
        if q_pins:
            foreign = [u for u in us if u["pins"] and not (u["pins"] & q_pins)]
            if foreign:
                notes.append("ignored evidence about pin " + ", ".join(sorted(set().union(*[u["pins"] for u in foreign])))
                             + " (the question asks about " + ", ".join(sorted(q_pins)) + ")")
            us = [u for u in us if u not in foreign]
        if us:
            units += us
            kept.append(v)

    issues, unsupported, checked = (_check(question, answer, units, chunks, q_pins, pol_out) if units
                                    else (["no usable evidence quote"] + _misquote_hints(question, answer, evidence, chunks,
                                                                                          q_pins), [], []))
    located = False
    attempted = any(len(str((ev or {}).get("quote", "")).strip()) >= 8 for ev in evidence or [])
    if issues and attempted:
        g = _ground(question, answer, chunks, q_pins, [str((ev or {}).get("quote", "")) for ev in evidence or []])
        if g and units:
            # the model's own quote held up but does not carry the answer: the located rows may extend it
            # (the 110 row plus the 111 row), never replace it (a 'sunk' quote does not license the 'sourced' value)
            quoted = {u["text"] for u in units}
            same = {u.get("chunk") for u in units}
            if not any(u["text"] in quoted for u in g) and not all(u.get("chunk") in same for u in g):
                g = None                          # only rows of the passage the model quoted may stand in for it
        elif g and not any(_resembles(str((ev or {}).get("quote", "")), g) for ev in evidence or []):
            g = None                              # no quote held up: swap in a row only for a sloppy copy OF that row
        if not g and not units:
            g = _near_copies(evidence, chunks, q_pins)
        if g:
            g_issues, g_unsup, g_checked = _check(question, answer, g, chunks, q_pins, pol_out)
            if g_issues and not units:
                issues += [i for i in g_issues if i not in issues]    # why the located row does not answer it either
            if not g_issues:
                issues, unsupported, checked, units, located = [], [], g_checked, g, True
                kept = [{"chunk_index": u["chunk"], "quote": u["text"], "located": True} for u in g]
                notes.append("the model's quote was imprecise; the verifier located the exact source row/sentence")

    groups = groups if groups is not None else comparison_groups(question, chunks)
    if len(groups or []) >= 2 and units:
        # comparisons: each value must be quoted from ITS part's datasheet, every part answered or 'not stated',
        # and a stated comparison must follow from the values
        cmp_issues = _comparison_issues(question, answer, units, groups)
        issues += [i for i in cmp_issues if i not in issues]

    if not issues and q_pins and any(c["kind"] == "polarity" and c["ok"] for c in checked) \
            and not any(u["pins"] & q_pins for u in units):
        # a yes/no about a pin was decided with the pin's own row: cite that row next to the legend line
        cited_docs = {u["doc_id"] for u in units}
        for i, c in enumerate(chunks):
            if c.get("doc_id") not in cited_docs:
                continue
            ctx, hdr, rows = _split_chunk(c)
            row = next((r for r in rows if _unit(i, c, r, ctx, hdr)["pins"] & q_pins), None)
            if row:
                kept.append({"chunk_index": i, "quote": row, "located": True})
                break

    if not issues and q_pins and not any(u["pins"] & q_pins for u in units):
        # 'PB9 is FT (5 V tolerant)' quoted from the legend line alone: the code must be in PB9's own row
        pin_issue, cite_row = _pin_code_binding(answer, chunks, q_pins)
        if pin_issue:
            issues.append(pin_issue)
        elif cite_row and not any(cite_row[1].strip() == str(k["quote"]).strip() for k in kept):
            kept.append({"chunk_index": cite_row[0], "quote": cite_row[1], "located": True})

    if not issues:
        issues += _description_issues(question, answer, chunks)

    return {"ok": not issues and bool(kept), "issues": issues, "notes": notes, "valid_quotes": kept,
            "unsupported": unsupported, "checked": checked, "located": located,
            "cited_chunks": sorted({v["chunk_index"] for v in kept}), "use_rows": use_rows(issues),
            "no_row": pol_out.get("no_row")}


_USE_ROW_RE = re.compile(r"the row \"([^\"]{8,})\" (?:matches the question better|names [A-Z0-9_, /-]+)")


def use_rows(issues: list[str]) -> list[str]:
    """Rows the issues point to as the right source (for the retry prompt: 'Answer from this row')."""
    return list(dict.fromkeys(m.group(1) for i in issues for m in _USE_ROW_RE.finditer(i)))[:2]


_NEG_UNIT_RE = re.compile(r"\b(?:not|no|never|cannot|can't|isn't|aren't|doesn't|don't|won't|without|unnecessary|"
                          r"neither|nor)\b", re.I)


_PRED_SYN = {w: g for g in ({"need", "needs", "needed", "require", "requires", "required"},
                             {"recommended", "recommend", "preferred", "suggested"})
             for w in g}


def _check_polarity(question, answer, q_pins, q_facts, units, chunks, subjects, out: dict | None = None) -> str | None:
    """What evidence a yes or a no needs (the predicate = the question's numbers, hex values, names and content
    words, e.g. 'Does the HDC1080 support a 1 MHz I2C clock?' -> 1 MHz, I2C, support, clock):
    - every answer to a yes/no question starts with Yes or No (or is plainly negative: 'X does not ...');
    - 'yes' needs a positive (not negated) row/sentence that states the predicate: all its numbers, hex values
      and names, and at least 60 % of its content words (the datasheet may say 'remains functional' for
      'keeps working'); about a pin, the pin's own row, naming the code that decides it (FT);
    - 'no' needs either a negated statement of the predicate ('The device is not intended for automotive
      applications', a '-' in the asked part's column of a table), or the value the datasheet does state
      (400 kHz for a 1 MHz question);
    - 'no' is contradicted by a positive row/sentence that states the whole predicate; 'yes' by a negated
      statement of it when no positive one exists."""
    q_ents = extract_entities(question)
    pred_nums = {(s, v) for s, v, _u in q_facts}
    pred_hex = _hex_ints(question)
    skip = {p.lower() for p in q_ents["pins"]} | {p.lower() for p in q_ents["parts"]}
    skip |= {i for p in q_ents["parts"] for i in identifiers(p)}          # 'SHT3x-DIS' -> sht3x, dis
    pred_idents = {i for i in identifiers(question) if i not in skip}
    pred_terms = [t for t in content_terms(question) if len(t) >= 3 and t not in skip and t not in pred_idents
                  and not re.fullmatch(r"\d+(?:\.\d+)?", t)]

    a = answer.strip()
    a_lower = normalize(a).lower()
    a_nums = {(s, v) for s, v, _u in facts(a)}
    a_says_all = (all(_num_ok(s, v, a_nums) for s, v in pred_nums) and all(h in _hex_ints(a) for h in pred_hex)
                  and all(_has_ident(i, a_lower) for i in pred_idents)
                  and all(t in a_lower for t in pred_terms))
    if re.match(r"^\W*yes\b", a, re.I):
        pol = "yes"
    elif re.match(r"^\W*no\b", a, re.I) or _NEG_RE.search(a):
        pol = "no"
    elif a_says_all and (pred_nums or pred_hex or pred_idents or pred_terms):
        pol = "yes"
    else:
        return "this is a yes/no question: start the answer with Yes or No, then give the datasheet value that decides it"
    if not (pred_nums or pred_hex or pred_idents or pred_terms):
        return "a yes/no answer needs a stated value to check against" if pol else None

    defs = _legend(chunks)
    if q_pins:
        targets = [u for u in units if u["pins"] & q_pins]
        if not targets:
            for i, c in enumerate(chunks):
                ctx, hdr, rows = _split_chunk(c)
                targets += [u for r in rows if (u := _unit(i, c, r, ctx, hdr))["pins"] & q_pins]
        if not targets:
            return f"no datasheet row for {', '.join(sorted(q_pins))} was found to confirm a yes/no answer"
    else:
        targets = units
    targets = [_expanded(u, defs) | {"blank": _blank_for_question(question, u)} for u in targets]

    def has_term(v, t):
        return v.has(t) or any(v.has(x) for x in _PRED_SYN.get(t, ()))

    def strict(u):
        v = Vocab(u["tokens"])
        return (all(_num_ok(s, v_, u["nums"]) for s, v_ in pred_nums) and pred_hex <= u["hex"]
                and all(_has_ident(i, u["lower"]) for i in pred_idents)
                and all(has_term(v, t) for t in pred_terms))

    q_tok_set = set(tokenize(question, drop_stopwords=False))
    a_words = {t for t in tokenize(a) if len(t) >= 3 and t not in GENERIC and t not in q_tok_set
               and t not in {"yes", "not", "cannot", "does", "doesn"} and not re.fullmatch(r"\d+(?:\.\d+)?", t)}

    def brings(u):
        """The answer reports the datasheet's own wording: a content word of this unit the question lacks."""
        return bool(a_words & set(u["tokens"]))

    def covers(u):
        if not (all(_num_ok(s, v, u["nums"]) for s, v in pred_nums) and pred_hex <= u["hex"]
                and all(_has_ident(i, u["lower"]) or (_is_interface(i) and _subject_in(i, u, {}, chunks))
                        for i in pred_idents)):
            return False
        if not pred_terms:
            return True
        v = Vocab(u["tokens"])
        have = sum(1 for t in pred_terms if has_term(v, t))
        # a paraphrase ('remains functional' for 'keeps working') counts only when the answer uses the
        # datasheet's words for it
        return have == len(pred_terms) or (len(pred_terms) >= 3 and 5 * have >= 3 * len(pred_terms) and brings(u))

    def negated(u):
        return u["blank"] or bool(_NEG_UNIT_RE.search(normalize(u["text"])))

    states = strict                                              # kept name for the pin-code hint below
    pos_full = any(strict(u) and not negated(u) for u in targets)
    pos_cov = any(covers(u) and not negated(u) for u in targets)
    neg_cov = [u for u in targets if covers(u) and negated(u)]
    if pol == "yes" and not pos_cov:
        if neg_cov:
            row = re.sub(r"\s+", " ", neg_cov[0]["text"]).strip()[:300]
            return f"'yes' contradicts the datasheet, which reads \"{row}\""
        if q_pins and targets:                                   # show the model the row it has to read
            row = re.sub(r"\s+", " ", targets[0]["text"]).strip()[:300]
            return (f"'yes' is not supported: the {', '.join(sorted(q_pins))} row reads \"{row}\", "
                    "which does not state what was asked")
        return "'yes' is not supported: the datasheet row does not state what was asked"
    q_ids = identifiers(question)
    if pol == "yes" and q_pins:
        # a bare "Yes, PA5 is 5 V tolerant" cannot be audited: name the row's code that decides it (FT)
        new_ids = [i for i in identifiers(a) if i not in q_ids]
        new_nums = [(s, v) for s, v, _u in facts(a) if (s, v) not in pred_nums]
        if not any((any(_has_ident(i, u["lower"]) for i in new_ids) or any(_num_ok(s, v, u["nums"]) for s, v in new_nums))
                   and covers(u) for u in targets):
            row = re.sub(r"\s+", " ", targets[0]["text"]).strip()[:300]
            pin = ", ".join(sorted(q_pins))
            codes = sorted({c for u in targets if states(u)
                            for c in re.findall(r"(?<![\w/])([A-Z][A-Za-z]{0,3})(?![\w/])", u["text"].split("(")[0])
                            if c in defs and states(_unit(u["chunk"], {"type": "prose"}, f"{c} = {defs[c]}", "", ""))})
            hint = (f": write for example \"Yes, {pin} is {codes[0]} ({defs[codes[0]]}).\"" if codes else "")
            return (f"'yes' must name the code in the {pin} row that decides it; the row reads \"{row}\"{hint}")
    if pol == "no":
        if neg_cov:
            if any(brings(u) for u in neg_cov):
                return None                                      # the datasheet itself says no, in these words
            q_terms = set(content_terms(question)) | skip | pred_idents
            if any(strict(u) and len(set(content_terms(u["text"])) - q_terms - GENERIC - {"device"}) <= 1
                   for u in neg_cov):
                return None                                      # a bare denial that says nothing more: 'no' is all of it
            row = re.sub(r"\s+", " ", neg_cov[0]["text"]).strip()[:300]
            if out is not None and not neg_cov[0]["blank"]:
                # the model's own quoted row denies the asked thing: generate may answer from that row verbatim
                out["no_row"] = {"chunk_index": neg_cov[0]["chunk"], "text": neg_cov[0]["text"]}
            return f"'no' must say what the datasheet states, in its words: \"{row}\""
        if pos_full:
            return "'no' contradicts the datasheet row, which states what was asked"
        new_ids = [i for i in identifiers(a) if i not in q_ids]
        new_nums = [(s, v) for s, v, _u in facts(a) if (s, v) not in pred_nums]
        new_hex = _hex_ints(a) - pred_hex
        if not any(any(_has_ident(i, u["lower"]) for i in new_ids) or any(_num_ok(s, v, u["nums"]) for s, v in new_nums)
                   or bool(new_hex & u["hex"]) for u in targets):
            return "'no' must be backed by the value the datasheet does state"
    return None
