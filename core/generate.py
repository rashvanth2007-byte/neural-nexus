"""Question -> gated retrieval -> grounded JSON generation -> verifier -> answer with code-built citations."""
from __future__ import annotations

import json
import re
import sys
import time

from . import config, llm
from .cite import citation, pdf_name
from .retrieve import retrieve
from .tokenizer import extract_entities, find_parts, normalize, specific_entities, tokenize
from . import codegen, pincheck
from .verify import _NEG_UNIT_RE, _YESNO_Q, focus_lines, quote_in, strip_page_refs, verify

MAX_CALLS = 3          # LLM calls per question: at most 2 verified attempts, plus 1 spare (invalid JSON / second look)
COMPARE_NUM_PREDICT = 480   # a comparison quotes one row per part: more output than the default budget
CLARIFY = "Please name the part."
MAX_QUOTE_CHARS = 320       # one row or sentence; a longer quote is a copied table, which runs out of output tokens
MAX_READINGS = 3            # table rows repeated after the context with their column names

SCHEMA = {
    "type": "object",
    "properties": {
        "evidence": {"type": "array", "maxItems": 3, "items": {"type": "object", "properties": {
            "chunk": {"type": "integer"}, "quote": {"type": "string", "maxLength": MAX_QUOTE_CHARS}},
            "required": ["chunk", "quote"]}},
        "found": {"type": "boolean"},
        "answer": {"type": "string", "maxLength": 400},
    },
    "required": ["evidence", "found", "answer"],
}

SYSTEM = """You are a hardware datasheet lookup tool. You answer ONLY from the numbered context chunks.

Reading the chunks: each chunk starts with [PART] and its section. A table row "| a | b | c |" is read with the column names in the first "|" line of its table (Min, Typ, Max, Unit, a pin number per package, ...). After the chunks, the rows that best match the question are repeated with their column names to help you; still copy evidence from the row itself.

Rules:
1. "evidence": copy the ONE table row or ONE sentence that states the answer, character for character, with its chunk number. At most 3 items; never a whole table or a header line alone.
2. "found": true when your evidence states the asked value or fact for the asked part. The datasheet may word it differently from the question, and the question may add a package, condition or temperature the row does not mention at all: that row is still the answer. But when rows or columns differ by a condition, package or part version, use the one the question names; a row that states a different condition value (VCC = 1.8 V when asked about 5.5 V) is not the answer.
   "found": false (and "answer": "") only when no chunk states the asked thing. A different parameter is NOT the answer (system clock is not SPI clock; junction temperature limit is not thermal shutdown), nor another pin's row, nor another part's value.
3. "answer": 1-3 short sentences using only values, units, names and hex codes from your evidence; copy numbers exactly with sign and unit. Do not repeat the question's conditions, package names or numbers unless your evidence contains them.
   - If the question asks for the typical, minimum or maximum value, give only the value in that column of the row and name the column ("Typ 1.8 uA"). Otherwise give every value the row states, each with its column name.
   - What a pin or bit does / what something is: give its name and number and copy its description from its row in the datasheet's own words.
   - Lists (alternate functions, packages, options): give every item of the cell. Registers: name and address or value.
   - "How many X": use a number the text states as a count OF X, never a number that counts something else.
4. Yes/no questions ("Does / Is / Can ..."): start with "Yes" or "No", then give the datasheet value that decides it. Your evidence is the row or sentence that states the asked feature's actual value, range, limit, list or condition.
   "Yes" and "No" answer the question exactly as it is worded. Answer "No" when that evidence shows the asked thing is not so: the asked value is outside the stated range or limit, it is not in the stated list of versions, packages or options, or the text says the opposite ("disabled" when asked "enabled", "must not" when asked "can", "no delay" when asked "does it need a delay"). In a "No" answer give the value or statement the datasheet gives instead.
   Answer "Yes" only when the evidence states the asked thing. If no chunk mentions the asked feature at all, set "found": false.
5. Never mention page numbers, sections or chunk numbers in the answer. Never use outside knowledge.

Example 1
Context:
[C1]
[QV7720] Table: Table 6. Electrical characteristics
| Symbol | Parameter | Conditions | Min | Typ | Max | Unit |
|---|---|---|---|---|---|---|
| IQ | Quiescent current | IOUT = 0 mA | - | 1.8 | 4.5 | uA |
| ISD | Shutdown current | EN = 0 V | - | 0.1 | 1 | uA |
Question: What is the typical quiescent current of the QV7720 in the SOT-23-5 package with no load?
Output: {"evidence":[{"chunk":1,"quote":"IQ | Quiescent current | IOUT = 0 mA | - | 1.8 | 4.5 | uA"}],"found":true,"answer":"The typical quiescent current is Typ 1.8 uA (IQ, IOUT = 0 mA)."}

Example 2
Context:
[C1]
[QV7720] Table: Pin functions
| PIN NAME | SOT-23-5 | DFN-6 | TYPE | DESCRIPTION |
|---|---|---|---|---|
| EN | 3 | 4 | I | Enable input. Drive high to turn the regulator on. |
Question: What does pin 4 of the QV7720 DFN-6 do?
Output: {"evidence":[{"chunk":1,"quote":"EN | 3 | 4 | I | Enable input. Drive high to turn the regulator on."}],"found":true,"answer":"Pin 4 (DFN-6) is EN: Enable input. Drive high to turn the regulator on."}

Example 3
Context:
[C1]
[QV7720] Section: 1 Features
Fixed output voltages: 1.2 V, 1.8 V and 3.3 V
Question: Is a 3.0 V fixed output version of the QV7720 available?
Output: {"evidence":[{"chunk":1,"quote":"Fixed output voltages: 1.2 V, 1.8 V and 3.3 V"}],"found":true,"answer":"No. The fixed output voltages are 1.2 V, 1.8 V and 3.3 V."}

Example 4
Context:
[C1]
[QV7720] Table: Absolute maximum ratings
| Symbol | Parameter | Min | Max | Unit |
|---|---|---|---|---|
| TJ | Junction temperature | -40 | 150 | °C |
Question: At what temperature does the QV7720 thermal shutdown trip?
Output: {"evidence":[],"found":false,"answer":""}"""

_CUT_OFF = ("\n\nIMPORTANT: a previous reply was too long and was cut off. Copy only ONE table row or ONE sentence per "
            "evidence item (at most 2 items, each under 300 characters); never copy a whole table, a header or "
            "repeated cells.")


# --------------------------------------------------------------------------- what the model sees
_BLANK = {"", "-", "–", "—", "−"}
_LEADER_RE = re.compile(r"(?:\s?\.){4,}\s*")            # 'Write control (WC). . . . . . . 5'


def _row_cells(line: str) -> list[str] | None:
    s = line.strip()
    if not (s.startswith("|") and s.endswith("|")) or re.fullmatch(r"\|(?:\s*:?-+:?\s*\|)+", s):
        return None
    return [c.strip() for c in s[1:-1].split("|")]


def _row_line(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _first_value_col(cells: list[str]) -> int:
    return next((j for j in range(1, len(cells)) if re.search(r"\d", cells[j])), len(cells))


def _present_table(text: str) -> str:
    """Table chunk text as the model sees it. Rows keep their cells and their order (quotes stay verifiable):
    - a continuation row (same symbol as the row above, or no symbol and no name) gets the label cells it left
      blank filled from the row above, so '| TA | - | - | PARTxI | -40 | - | 85 |' names its parameter;
    - a merged cell the parser repeated across columns is shown once (repeats are emptied), which also stops
      the model from looping on it;
    - dot leaders ('. . . . .') are shortened."""
    out, prev, seen_header = [], None, False
    for line in text.split("\n"):
        cells = _row_cells(line)
        if cells is None:
            out.append(line)
            continue
        cells = [_LEADER_RE.sub(" ... ", c).strip() for c in cells]
        if seen_header and prev is not None and len(prev) == len(cells) and len(cells) >= 3:
            same_symbol = cells[0] not in _BLANK and cells[0] == prev[0]
            no_label = cells[0] in _BLANK and cells[1] in _BLANK
            if same_symbol or no_label:
                stop = _first_value_col(cells)
                for j in range(0 if no_label else 1, stop):
                    if cells[j] in _BLANK and prev[j] not in _BLANK:
                        cells[j] = prev[j]
        shown = list(cells)
        for j in range(1, len(shown)):
            if len(cells[j]) >= 8 and re.search(r"[A-Za-z]", cells[j]) and cells[j] == cells[j - 1]:
                shown[j] = ""
        out.append(_row_line(shown))
        prev, seen_header = cells, True
    return "\n".join(out)


def present(chunks: list[dict]) -> list[dict]:
    """Copies of the chunks with the text the model is shown; the verifier checks quotes against this text."""
    out = []
    for c in chunks:
        text = c.get("text") or ""
        text = _present_table(text) if c.get("type") == "table" else _LEADER_RE.sub(" ... ", text)
        out.append({**c, "text": text})
    return out


def _context(chunks):
    return "\n\n".join(f"[C{i}]\n{c['text']}" for i, c in enumerate(chunks, 1))


def _focus(question, chunks) -> str:
    """Verbatim key lines of the context (the asked pin's row, lines that state a count of the asked thing),
    repeated after the context so a small model does not lose them in a wide table."""
    blocks = [f"Lines in the chunks above that state {label}:\n" + "\n".join(lines)
              for label, lines in focus_lines(question, chunks)]
    return ("\n\n" + "\n\n".join(blocks)) if blocks else ""


_ASK_WORDS = {"value", "values", "typical", "typ", "minimum", "min", "maximum", "max", "datasheet", "device", "part",
              "rated", "specified", "according", "table", "give", "state", "stated"}


def _question_terms(question: str) -> tuple[set[str], set[str]]:
    """(content tokens, pin numbers asked as 'pin N') of a question, without part names and ask words."""
    parts = {t for p in find_parts(question) for t in tokenize(p, drop_stopwords=False)}
    terms = {t for t in tokenize(question) if t not in parts and t not in _ASK_WORDS and (len(t) > 1 or t.isdigit())}
    pin_nos = set(re.findall(r"\bpins?\s*(?:number\s*|no\.?\s*|#\s*)?(\d{1,3})\b", question, re.I))
    return terms, pin_nos


def readings(question: str, chunks: list[dict], limit: int = MAX_READINGS) -> list[tuple[int, str, str]]:
    """The table rows that best match the question, each read with its column names:
    [(chunk_index, row_line, 'Symbol: TA; Parameter: ...; MIN: -40; MAX: 85; UNIT: °C')].
    A question word counts less the more rows contain it (VCC in every condition cell decides nothing)."""
    terms, pin_nos = _question_terms(question)
    if not terms and not pin_nos:
        return []
    rows = []
    for i, c in enumerate(chunks):
        if c.get("type") != "table":
            continue
        header = None
        for line in (c.get("text") or "").split("\n"):
            cells = _row_cells(line)
            if cells is None:
                continue
            if header is None:
                header = cells
                continue
            if sum(1 for x in cells if x not in _BLANK) >= 3:
                rows.append((i, line.strip(), cells, header, set(tokenize(" ".join(cells), drop_stopwords=False))))
    df = {t: sum(1 for r in rows if t in r[4]) for t in terms}
    parts = set(find_parts(question))
    names = {w for w in re.findall(r"[A-Z][A-Z0-9_]*[A-Z0-9](?:[#/][A-Z0-9_]+)*#?", question) if w not in parts}
    scored = []
    for i, line, cells, header, toks in rows:
        low = {x.lower() for x in cells}
        hits = [t for t in terms if t in toks]
        score = sum((1 + (t in low and not t.isdigit())) / df[t] ** 0.5 for t in hits)
        if len(hits) < 2:
            score = 0.0                                  # one shared word ('pins') does not make a row relevant
        pin_table = any(re.search(r"pin|terminal|no\.|number|[A-Z]{2,}\d", h, re.I) for h in header)
        if pin_table and pin_nos and any(x in pin_nos for x in cells[:4]):
            score += 3                                   # 'pin 4': the row whose pin-number cell is 4
        if pin_table and names & set(cells):
            score += 2                                   # 'which pin is VDD': the row whose name cell is VDD
        if score >= 1.0:
            if len(header) == len(cells):
                text = "; ".join(f"{h}: {x}" if h not in _BLANK and h != x else x
                                 for h, x in zip(header, cells) if x not in _BLANK)
            else:
                text = "; ".join(x for x in cells if x not in _BLANK)
            scored.append((round(score, 3), -i, i, line, text[:360]))
    scored.sort(reverse=True)
    best = scored[0][0] if scored else 0
    return [(i, row, text) for score, _neg, i, row, text in scored[:limit] if score >= 0.5 * best]


def _readings_block(rows) -> str:
    if not rows:
        return ""
    return ("\n\nRows that match the question, read with their column names (copy evidence from the row in its "
            "chunk):\n" + "\n".join(f"[C{i + 1}] {text}" for i, _row, text in rows))


def _pieces_in(quote: str, reading: str) -> bool:
    """Every 'name: value' piece of a quote (split at ';' or '|') is part of the reading line (the model may
    drop pieces such as an empty Min column)."""
    pieces = [p.strip() for p in re.split(r"[;|]", quote) if p.strip()]
    low = normalize(reading).lower()
    return len(pieces) >= 2 and all(normalize(p).lower() in low for p in pieces)


def _remap_quotes(evidence, rows, chunks):
    """A quote copied from a 'read with column names' line is mapped back to the table row it reads."""
    if not rows or not isinstance(evidence, list):
        return evidence
    out = []
    for ev in evidence:
        quote = str((ev or {}).get("quote", "")) if isinstance(ev, dict) else ""
        if quote and not any(quote_in(quote, c["text"]) for c in chunks):
            hit = next(((i, row) for i, row, text in rows if quote_in(quote, text) or _pieces_in(quote, text)), None)
            if hit:
                ev = {"chunk": hit[0] + 1, "quote": hit[1].strip().strip("|").strip()}
        out.append(ev)
    return out


def _compare_block(groups, chunks) -> str:
    """For a question about two or more parts: which chunks belong to which part, and how to answer per part."""
    if not groups or len(groups) < 2:
        return ""
    names = [g["part"] for g in groups]
    where = "; ".join(f"{g['part']}: " + ", ".join(f"C{i}" for i, c in enumerate(chunks, 1) if c.get("doc_id") in g["doc_ids"])
                      for g in groups)
    example = "; ".join(f"{n}: <value>" for n in names)
    return (f"\n\nThis question compares {len(groups)} parts. Their chunks are {where}.\n"
            "For EACH part, copy into \"evidence\" the row or sentence of THAT part's own chunks that states the asked "
            f"value. In \"answer\" write each part's value next to its name, for example \"{example}.\", then say "
            "which part's value is higher or lower. Never give one part a value from another part's chunk. If a "
            "part's chunks do not state the value, write \"<part>: not stated in its datasheet\" and do not compare.")


def build_messages(question: str, chunks: list[dict], groups=None) -> list[dict]:
    """The prompt for already-presented chunks (see present())."""
    focus = _focus(question, chunks) + _readings_block(readings(question, chunks)) + _compare_block(groups or [], chunks)
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"Context:\n{_context(chunks)}{focus}\n\nQuestion: {question}\nOutput:"}]


def _use_rows_hint(v: dict) -> str:
    """Retry: the row the verifier found to be the right source goes last, as a plain instruction (a small model
    acts on the last line, not on a hint inside a long issue list)."""
    rows = v.get("use_rows") or []
    if not rows:
        return ""
    return "\n\nAnswer from this text and quote it as evidence:\n" + "\n".join(f'- "{r[:300]}"' for r in rows)


def _yesno_hint(question: str, v: dict) -> str:
    """Retry of a yes/no answer: say plainly which Yes/No to keep (a small model otherwise flips it or drops it)."""
    if not _YESNO_Q.match(question):
        return ""
    iss = " ".join(v.get("issues") or [])
    if "'no' must say what the datasheet states" in iss:
        return "\n\nKeep the answer 'No' and copy that datasheet statement into the answer, in its own words."
    if "'yes' is not supported" in iss or "'yes' contradicts" in iss:
        return ("\n\n'Yes' needs a row that states the asked thing itself. If the row the question is about gives a "
                "different value, range, limit, list or package, the answer is 'No' with what it gives instead.")
    if "'no' must be backed by the value" in iss:
        return ("\n\nIf a chunk states the value, range, list or condition the datasheet gives instead, keep 'No' and "
                "give it in the datasheet's words; otherwise set found=false.")
    return "\n\nThis is a yes/no question: the answer must start with Yes or No."


_YESNO_LOOK = ("This is a yes/no question. Look again at the chunks for the row or sentence about the asked feature: its "
               "value, range or limit, its list of versions, packages or options, or a statement such as \"must not\", "
               "\"input-only\" or \"not recommended\". If it shows the asked thing is not so, reply with found=true and "
               "answer \"No\" with the value or statement it gives instead; if it states the asked thing, answer \"Yes\" "
               "with it. If no chunk is about the asked feature, keep found=false.")


def _denial(text: str) -> str | None:
    """'No.' plus the datasheet's own negated sentence(s) from a row: 'GPIO pins 34-39 are input-only. These pins do
    not feature an output driver ...'. A sentence starting 'These/This/It' keeps the sentence before it."""
    cells = [c.strip() for c in text.split("|") if c.strip()] or [text.strip()]
    negs = [c for c in cells if _NEG_UNIT_RE.search(normalize(c))]
    if not negs:
        return None
    sents = [x.strip() for x in re.split(r"(?<=[.;])\s+", max(negs, key=len)) if x.strip()]
    out: list[str] = []
    for i, x in enumerate(sents):
        if _NEG_UNIT_RE.search(normalize(x)):
            if i and re.match(r"(?i)(these|this|it|they|such)\b", x) and sents[i - 1] not in out:
                out.append(sents[i - 1])
            out.append(x)
        if len(out) >= 2:
            break
    body = " ".join(out).strip()
    return f"No. {body}" if body and len(body) <= 400 else None


def _rescue_no(question: str, attempts: list[dict], shown) -> tuple[str, dict] | None:
    """The model answered 'No' and quoted a row that denies the asked thing, but kept its own wording, which the
    verifier rejects ("'no' must say what the datasheet states, in its words"). Answer 'No' with that row's own
    negated sentence instead, and verify the result again like any answer. Nothing else is rescued."""
    for a in attempts:
        v = a.get("verify") or {}
        row, ans = v.get("no_row"), a.get("answer") or ""
        if not row or not re.match(r"^\W*no\b", ans, re.I):
            continue
        if any(not i.startswith("'no' must say what the datasheet states") for i in v.get("issues") or []):
            continue
        new = _denial(row["text"])
        if not new:
            continue
        v2 = verify(question, new, [{"chunk": row["chunk_index"] + 1, "quote": row["text"]}], shown)
        if v2["ok"]:
            return new, v2
    return None


_HEAD_RE = re.compile(r"^\[[^\]]+\]|^(?:\[[^\]]+\]\s*)?(?:Section|Table):.*$", re.M)


def _quote_context(q: str, chunks) -> str:
    """The part tag and section/table heading of the chunk a quote comes from: a register or pin row often names its
    subject only in the heading ('Address offset: 0x18' under 'Section: ... (TIM1_CCMR1)')."""
    for c in chunks or []:
        if quote_in(q, c["text"]):
            heads = []
            for line in c["text"].splitlines()[:3]:
                line = line.strip()
                if _HEAD_RE.match(line) and line not in heads:
                    heads.append(line[:160])
            return f" (in: {' / '.join(heads)})" if heads else ""
    return ""


def _second_look(quotes: list[str], chunks=None) -> str:
    shown = "\n".join(f'- "{q[:300]}"{_quote_context(q, chunks)}' for q in quotes[:2])
    return ("You copied this text from the chunks:\n" + shown + "\nRead it again, with the heading it sits under. If it states the asked value or "
            "fact for the asked part, reply with found=true and answer from it: the datasheet may use other words "
            "than the question, and a row need not repeat a package, condition or temperature the question adds. "
            "For a yes/no question, answer Yes or No from the value it states. If it is about a different "
            "parameter, pin or part, reply with found=false.")


def _chat(messages, model, compare: bool):
    """llm.chat_json, with a larger output budget for comparisons (two quoted rows plus the answer)."""
    if not compare:
        return llm.chat_json(messages, SCHEMA, model=model)
    text, stats = llm.chat(messages, schema=SCHEMA, model=model, options={"num_predict": COMPARE_NUM_PREDICT})
    start, end = text.find("{"), text.rfind("}")
    for cand in (text, text[start:end + 1] if 0 <= start < end else ""):
        try:
            return json.loads(cand), stats
        except (json.JSONDecodeError, ValueError):
            continue
    return None, stats | {"raw": text[:500]}


def _refused(question, reason, stage, ret=None, t0=None, closest=None, debug=None):
    return {"question": question, "status": "refused", "answer": CLARIFY if stage == "clarify" else config.NOT_FOUND,
            "reason": reason,
            "stage": stage, "citations": [], "closest": closest or [],
            "latency_ms": int((time.perf_counter() - t0) * 1000) if t0 else None,
            "retrieval": ret, "debug": debug or {}}


def _closest(chunks, n=2):
    return [{"doc": c["doc_title"], "file": pdf_name(c), "page": c["page_start"], "section": c["section"],
             "snippet": c["text"][:400], "chunk_id": c["chunk_id"]} for c in chunks[:n]]


_VALUE_Q = re.compile(r"^\s*(?:what|which)\s+(?:is|are)\s+the\s+(?:typical|minimum|maximum|max|min|nominal|absolute)\b"
                      r"|\bwhat\s+value\b|^\s*how\s+(?:many|much|long|fast|large|high|low)\b", re.I)
_FORMULA_Q = re.compile(r"\b(?:formula|equation)s?\b", re.I)
_FORMULA_A = re.compile(r"=|[\w)]\s*[*/\u00d7+\u2212]\s*[\w(]")   # an equation, or terms joined by an operator
_NUM_WORD_RE = re.compile(r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|sixteen)\b", re.I)


# an 'answer' that is really a refusal ('... is not specified in the provided context') is treated as found=false
_SAYS_NOT_STATED = re.compile(r"\bnot\s+(?:specified|stated|provided|given|mentioned|listed|available|included|found)\s+"
                              r"(?:in|by|within)\s+(?:the\s+)?(?:provided\s+|given\s+)?(?:context|chunks?|evidence|text|"
                              r"datasheets?|passages?|information)|\b(?:context|evidence|chunks?)\s+(?:does|do)\s+not\s+"
                              r"(?:contain|state|specify|provide|mention)|\bno\s+information\b", re.I)
_CHUNK_REF_RE = re.compile(r"\s*[(\[]\s*(?:chunk\s*|C)\d+(?:\s*[,;]\s*(?:chunk\s*|C)?\d+)*\s*[)\]]", re.I)


def _no_value(question: str, ans: str) -> dict | None:
    """A question that asks for a number ('what is the maximum ...', 'what value', 'how many') answered without
    any number is not an answer ('the current is internally limited'): a failed check, so the model gets a retry."""
    if _FORMULA_Q.search(question) and not _FORMULA_A.search(ans):
        return {"ok": False, "issues": ["the question asks for a formula but the answer gives no equation; copy the "
                                        "equation from your evidence (for example 'VOUT = ...'), or set found=false "
                                        "if no chunk states it"],
                "notes": [], "valid_quotes": [], "unsupported": [], "checked": [], "located": False, "cited_chunks": []}
    if not _VALUE_Q.search(question) or _NUM_WORD_RE.search(ans):
        return None
    return {"ok": False, "issues": ["the question asks for a value but the answer gives no number; give the value "
                                    "with its unit from your evidence, or set found=false if no chunk states it"],
            "notes": [], "valid_quotes": [], "unsupported": [], "checked": [], "located": False, "cited_chunks": []}


_YES_THEN_NOT = re.compile(r"^\s*yes\b[^.;]*?\b(?:not|cannot|never)\b|^\s*yes\b[^.;]*?n't\b", re.I)


def _self_contradiction(ans: str) -> dict | None:
    """'Yes, the part does not have X' answers both ways; the model flips to 'Yes' after a failed check."""
    if not _YES_THEN_NOT.search(ans):
        return None
    return {"ok": False, "issues": ["the answer starts with 'Yes' but then says the asked thing is not so; start with "
                                    "'No' when the datasheet says it is not so, and give the value it states"],
            "notes": [], "valid_quotes": [], "unsupported": [], "checked": [], "located": False, "cited_chunks": []}


def _valid_quotes(evidence, chunks) -> list[str]:
    out = []
    for ev in evidence if isinstance(evidence, list) else []:
        q = str((ev or {}).get("quote", "")) if isinstance(ev, dict) else ""
        if q and any(quote_in(q, c["text"]) for c in chunks):
            out.append(q)
    return out


# A bare search term (VTX-T3-04 CC-03: '0x40013000', 'LM358', 'TIM1_CR1'): show the exact rows, no LLM.
_BARE = re.compile(r"(?i)^\s*(?:find|search|search\s+for|where\s+is|lookup|look\s+up)?\s*['\"]?"
                   r"(0x[0-9a-f][0-9a-f_ ]*[0-9a-f]|[A-Z][A-Z0-9]*(?:[_-][A-Z0-9]+)*\d[A-Z0-9_-]*|[A-Z0-9]+_[A-Z0-9_]+)"
                   r"['\"]?\s*\??\s*$")


def _squash(s: str) -> str:
    return re.sub(r"[\s_]+", "", normalize(s or "")).lower()


def exact_search(question: str, chunks: list[dict], ret: dict, t0: float, limit: int = 3) -> dict | None:
    """Bare hex / part code / register name: the top retrieved chunks that literally contain it, with the exact
    table row (or text line) quoted and cited. Returns None when the question is a real question or nothing matches."""
    m = _BARE.match(question)
    if not m:
        return None
    term = m.group(1).strip()
    key = _squash(term)
    if len(key) < 3:
        return None
    from . import store
    cites, lines = [], []
    for c in chunks:
        if key not in _squash(c["text"]):
            continue
        quote = None
        if c.get("type") == "table" and c.get("table_id"):
            t = store.get_table(c["table_id"]) or {}
            for row in t.get("rows") or []:
                if key in _squash(" ".join(row)):
                    quote = " | ".join(x for x in row if x)
                    break
        if not quote:
            body = [re.sub(r"^\||\|$", "", ln.strip()).strip() for ln in c["text"].split("\n")[1:]
                    if ln.strip() and not re.match(r"^(Section:|Table:|\|?\s*-{3})", ln.strip())]
            quote = next((ln for ln in body if key in _squash(ln)), None)
            if not quote and body:            # the term is in the heading/caption: quote the first content line
                quote = body[1] if c.get("type") == "table" and len(body) > 1 else body[0]
        if not quote:
            continue
        try:
            cites.append(citation(c, quote[:MAX_QUOTE_CHARS]))
        except Exception:  # noqa: BLE001
            continue
        lines.append(quote[:200])
        if len(cites) >= limit:
            break
    if not cites:
        return None
    first = cites[0]
    where = f"{first.get('file')} page {first['page']}" + (f", {first['table']}" if first.get("table") else "")
    return {"question": question, "status": "verified", "stage": "search",
            "answer": f"Exact match for {term} ({len(cites)} place{'s' if len(cites) != 1 else ''}); first: {lines[0]} "
                      f"({where}).",
            "citations": cites, "closest": [], "reason": "",
            "latency_ms": int((time.perf_counter() - t0) * 1000), "retrieval": ret, "debug": {}}


def _pin_check(question, ret, t0, stage) -> dict | None:
    """Tier B: 3.3 V / 5 V pin-level conflict check from two cited table rows (core/pincheck.py), else None."""
    ranked = list(dict.fromkeys([c["doc_id"] for c in ret.get("chunks") or []] + list(ret.get("scope") or [])))
    try:
        if pincheck.wants_check(question) is None:
            return None
        named = (ret.get("entities") or {}).get("parts")
        has_pin = [d for d in ranked if pincheck._pin_row(question, [d])]
        if not named and len(has_pin) >= 2:      # same pin name in several loaded datasheets: check each one
            each = [r for r in (pincheck.check(question, [d], citation) for d in has_pin[:MAX_CLARIFY_PARTS]) if r]
            if not each:
                return None
            pc = dict(each[0])
            pc["answer"] = " ".join(f"{r['pincheck']['doc']}: {r['answer']}" for r in each)
            pc["citations"] = [c for r in each for c in r["citations"]]
            pc["scope_note"] = ("No part was named and this pin exists in several loaded datasheets, so each is "
                                "checked; every row cites its own PDF file and page.")
        else:
            pc = pincheck.check(question, ranked, citation)
    except Exception:  # noqa: BLE001 - never block the normal answer
        return None
    if not pc:
        return None
    stage("generate", {"model": "pin voltage check (no LLM)", "attempt": 1})
    return pc | {"question": question, "closest": [], "reason": "", "retrieval": ret, "debug": {},
                 "latency_ms": int((time.perf_counter() - t0) * 1000)}


MAX_CLARIFY_PARTS = 2          # parts answered side by side when the question names none


def _name_part(question: str, title: str) -> str:
    """'What is the max supply voltage?' + 'NX32F401' -> 'What is the max supply voltage of NX32F401?'"""
    q = question.rstrip().rstrip("?").rstrip()
    return f"{q} for {title}" if codegen.wants_code(question) else f"{q} of {title}?"


def _per_part(question, titles, mode, model, on_stage, t0) -> dict | None:
    """One single-part answer per datasheet, joined: 'NX32F401: ... NXS280: ...' with every citation kept."""
    results = [(t, answer(_name_part(question, t), mode=mode, model=model, on_stage=on_stage, _expanded=True))
               for t in titles]
    good = [(t, r) for t, r in results if r.get("status") in ("verified", "code")]
    if not good:
        return None
    if len(results) == 1 or good[0][1].get("status") == "code":
        res = good[0][1]
    else:
        res = dict(good[0][1])
        res["answer"] = " ".join(f"{t}: {(r['answer'] if r.get('status') == 'verified' else config.NOT_FOUND).rstrip(' .')}."
                                 for t, r in results)
        res["citations"] = [c for _t, r in results for c in r.get("citations", [])]
        dbg = {"attempts": [], "gen": []}
        for _t, r in results:
            for k in dbg:
                dbg[k] += (r.get("debug") or {}).get(k, [])
        res["debug"] = dbg
    res["question"] = question
    res["scope_note"] = (f"No part was named, so this was answered for each loaded datasheet that covers it "
                         f"({', '.join(titles)}); each value cites its own PDF file and page.")
    res["latency_ms"] = int((time.perf_counter() - t0) * 1000)
    return res


def answer(question: str, mode: str = "hybrid", model: str | None = None, on_stage=None, _expanded: bool = False) -> dict:
    """on_stage(stage, info) is called as the pipeline advances: retrieve, gate, generate, verify."""
    stage = on_stage or (lambda *_a, **_k: None)
    t0 = time.perf_counter()
    question = question.strip()
    stage("retrieve", {})
    lang = codegen.wants_code(question)
    rq = codegen.retrieval_query(question) if lang else question
    if lang and not rq:
        return _refused(question, "Name the register or table to generate code for.", "clarify", None, t0)
    ret = retrieve(rq, mode=mode)
    stage("gate", {"ok": ret["gate"]["ok"], "reason": ret["gate"]["reason"], "stage": ret["gate"].get("stage"),
                   "n_chunks": len(ret["chunks"]), "scope": ret.get("scope_note", ""), "scope_ids": ret.get("scope", []),
                   "docs_ranked": ret.get("docs_ranked", []),
                   "top": [{"doc_id": c["doc_id"], "page": c["page_start"], "rank": c["rank"]} for c in ret["chunks"]]})
    if not ret["gate"]["ok"] and ret["gate"]["stage"] == "clarify" and not _expanded:
        # No part named and several loaded datasheets each answer it (VTX-T3-04 CC-04: two PDFs loaded). Instead of
        # asking which part, ask the single-part question once per datasheet (best-ranked first) and join the
        # answers, so every value carries its own [file | page] citation. A code request takes the best one only.
        titles = list(dict.fromkeys(ret["gate"].get("candidates") or []))[:1 if lang else MAX_CLARIFY_PARTS]
        merged = _per_part(question, titles, mode, model, on_stage, t0) if titles else None
        if merged:
            return merged
    if not ret["gate"]["ok"] and ret["gate"]["stage"] in ("evidence", "confidence") and not lang:
        # "Can I connect a 5 V signal to PA5?": 'connect' / 'signal' are not datasheet words, so the key-term gates
        # fire, but the pin check answers only from the pin's own table row + the abs-max row (a missing pin or part
        # was already refused by the entity / scope gates above)
        hit = _pin_check(question, ret, t0, stage)
        if hit:
            return hit
    if not ret["gate"]["ok"]:
        return _refused(question, ret["gate"]["reason"], ret["gate"]["stage"], ret, t0)
    chunks = ret["chunks"]
    hit = exact_search(question, chunks, ret, t0) or (None if lang else _pin_check(question, ret, t0, stage))
    if hit:
        stage("generate", {"model": "exact match (no LLM)", "attempt": 1})
        return hit
    if lang:                                   # live question (2): deterministic code from the table, no LLM
        stage("generate", {"model": "table export (no LLM)", "attempt": 1})
        named = specific_entities(extract_entities(rq))
        res = codegen.answer_code(question, lang, ret, t0, named)
        return res or _refused(question, codegen.NO_TABLE, "code", ret, t0, closest=_closest(chunks, 2))

    health = llm.health()
    model = model or health.get("llm")
    if health["ok"] and model:
        stage("generate", {"model": model, "attempt": 1})
    if not health["ok"] or not model:
        return {"question": question, "status": "retrieval-only", "answer": "LLM offline - showing the best matching source passages only.",
                "citations": [], "closest": _closest(chunks, 3), "latency_ms": int((time.perf_counter() - t0) * 1000),
                "retrieval": ret, "debug": {"health": health}}

    groups = ret.get("compare") or []
    shown = present(chunks)                      # the text the model reads and the verifier checks quotes against
    rows = readings(question, shown)
    focus = _focus(question, shown) + _compare_block(groups, shown)
    base = build_messages(question, shown, groups)
    messages = [dict(m) for m in base]
    attempts, gen_stats = [], []

    def verified(ans, v):
        cites, seen = [], set()
        for q in v["valid_quotes"]:
            c = chunks[q["chunk_index"]]
            key = (c["chunk_id"], q["quote"])
            if key not in seen:
                seen.add(key)
                cites.append(citation(c, q["quote"]))
        return {"question": question, "status": "verified", "answer": ans, "citations": cites,
                "latency_ms": int((time.perf_counter() - t0) * 1000), "retrieval": ret,
                "debug": {"attempts": attempts, "gen": gen_stats, "model": model}}

    def rescued():
        res = _rescue_no(question, attempts, shown)
        if not res:
            return None
        attempts.append({"answer": res[0], "verify": res[1], "rescued": "denial row"})
        return verified(*res)

    attempt = 0                                     # verified attempts so far (an invalid-JSON reply is not one)
    looked_again = cut_off = False
    for _call in range(MAX_CALLS):
        if attempt >= 2:
            break
        try:
            out, stats = _chat(messages, model, compare=len(groups) >= 2)
        except Exception as e:  # noqa: BLE001  (timeout / model crash: show sources, never a guess)
            return {"question": question, "status": "retrieval-only",
                    "answer": "The local model did not respond - showing the best matching source passages only.",
                    "reason": f"{type(e).__name__}: {e}"[:200], "citations": [], "closest": _closest(chunks, 3),
                    "latency_ms": int((time.perf_counter() - t0) * 1000), "retrieval": ret,
                    "debug": {"attempts": attempts, "gen": gen_stats, "model": model}}
        gen_stats.append(stats)
        if out is None:
            attempts.append({"error": "invalid JSON", "raw": stats.get("raw")})
            if not cut_off:
                # a reply cut off by the output budget (a copied table, a loop over repeated cells): ask again
                # with a different prompt; repeating the same prompt would give the same reply at temperature 0
                cut_off = True
                messages = [dict(m) for m in base]
                messages[-1]["content"] = messages[-1]["content"].replace("\nOutput:", _CUT_OFF + "\nOutput:")
            continue
        evidence = _remap_quotes(out.get("evidence", []), rows, shown)
        ans = _CHUNK_REF_RE.sub("", strip_page_refs(str(out.get("answer", "")))).strip()
        if out.get("found") not in (True, "true", "True") or not ans or _SAYS_NOT_STATED.search(ans):
            attempts.append({"found": False, "evidence": evidence})
            quotes = _valid_quotes(evidence, shown)
            if quotes and not looked_again and len(gen_stats) < MAX_CALLS:
                # the model copied a real row/sentence and still said 'not stated': one second look at it (also
                # after a failed check, when the retry quotes the row the verifier pointed to)
                looked_again = True
                messages = messages + [{"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
                                       {"role": "user", "content": _second_look(quotes, shown)}]
                continue
            if (not quotes and not looked_again and attempt == 0 and _YESNO_Q.match(question)
                    and len(gen_stats) < MAX_CALLS):
                # yes/no: a small model reads 'the range is 4.5-16 V' as not answering 'does it run from 3.3 V?'
                looked_again = True
                messages = messages + [{"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
                                       {"role": "user", "content": _YESNO_LOOK}]
                continue
            if (res := rescued()):
                return res
            return _refused(question, "The retrieved passages do not state this explicitly.", "llm-not-found", ret, t0,
                            _closest(chunks), {"attempts": attempts, "gen": gen_stats})
        stage("verify", {"attempt": attempt + 1})
        v = (_no_value(question, ans) or _self_contradiction(ans)
             or verify(question, ans, evidence, shown, groups=groups if len(groups) >= 2 else None))
        attempts.append({"answer": ans, "evidence": evidence, "verify": v})
        attempt += 1
        if not v["ok"] and attempt == 1:
            stage("generate", {"model": model, "attempt": 2, "retry_reason": "; ".join(v["issues"])[:200]})
        if v["ok"]:
            return verified(ans, v)
        if (res := rescued()):
            # the 'No' was right and its quoted row says so: answer in the datasheet's words, no second LLM call
            return res
        messages = messages + [{"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
                               {"role": "user", "content": "Verification FAILED: " + "; ".join(v["issues"]) +
                                ". Copy evidence character for character from the chunks and use only values that "
                                "appear in it. If the chunks do not explicitly answer the question, set found=false."
                                + focus + _use_rows_hint(v) + _yesno_hint(question, v)}]
    if (res := rescued()):
        return res
    return _refused(question, "The answer could not be verified against the datasheet text, so it is withheld.",
                    "verifier", ret, t0, _closest(chunks), {"attempts": attempts, "gen": gen_stats})


if __name__ == "__main__":
    r = answer(" ".join(sys.argv[1:]) or "What is the max current on GPIO pin PA5?")
    print(f"[{r['status'].upper()}] {r['answer']}")
    if r.get("reason"):
        print("  reason:", r["reason"])
    for c in r["citations"]:
        print(f"  - {c['doc']} p.{c['page']} | {c['section']} | {c['table']} | \"{c['quote']}\"")
    print(f"  latency {r['latency_ms']} ms")
