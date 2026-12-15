"""Hybrid retrieval (BM25 + vector, Reciprocal Rank Fusion) with deterministic refusal gates.

Gates run BEFORE the LLM, so a refused question costs no generation at all:
  1. scope gate   - the question names a part number that is not loaded            -> refuse
  2. entity gate  - a pin / register / hex value in the question is not in the docs -> refuse
  3. interface gate- an interface/peripheral the question names (CAN, USB, SPI ...) is not in the docs -> refuse
  4. evidence gate- half or more of the question's key terms never occur in the docs -> refuse
  5. confidence   - no retrieved passage covers enough of the question's key terms   -> refuse
  6. clarify      - the question names no part and two or more loaded datasheets each cover its key terms
                    (and its pins / registers / interfaces) -> refuse, asking which part is meant

A question that names parts of two or more different datasheets is a comparison: every named part gets its
own retrieval (and its own interface / entity check), merged into the top-k with a fair share per part, so
each part's datasheet is in the context. res["compare"] describes the parts for the prompt and the verifier.
"""
from __future__ import annotations

import math
import re
import time

import numpy as np

from . import config, llm
from .index import get_index
from .tokenizer import (PIN_RE, SYNONYMS, Vocab, content_terms, extract_entities, normalize, specific_entities,
                        stem, tokenize)
from .verify import INTERFACES, _IFACE_NUM_RE, _counts, _split_chunk, count_qualifiers


def interface_terms(question: str, ents: dict) -> list[str]:
    """Interfaces/peripherals/acronyms the question is about; each must exist in the scoped datasheets."""
    out = [a for a in ents["acronyms"] if not PIN_RE.fullmatch(a) and len(a) >= 2]
    out += [t.upper() for t in tokenize(question) if (t in INTERFACES or _IFACE_NUM_RE.fullmatch(t))]
    nice = {"BLUETOOTH": "Bluetooth", "ETHERNET": "Ethernet", "WIFI": "Wi-Fi", "WATCHDOG": "Watchdog", "TIMER": "Timer"}
    return list(dict.fromkeys(nice.get(a.upper(), a.upper()) for a in out))


def _part_match(a: str, b: str) -> bool:
    """Question part `a` vs a doc's registered part `b`: see tokenizer.part_match (LM35 != LM358,
    SN74HC595 ~ SNx4HC595, MSP430G2553 ~ MSP430G2x53, ESP32 != ESP32-C3)."""
    from .tokenizer import part_match
    return part_match(a, b)


def _title_match(qp: str, title: str) -> bool:
    """A doc title under part_match's rules, but a wildcard in the title ('SHT3x-DIS') is literal: it stands for
    the members the doc registers as parts, so 'SHT33' must match one of those, while 'SHT3x' still matches."""
    from .tokenizer import _pkey
    if not _part_match(qp, title):
        return False
    t, q = _pkey(title)[0], _pkey(qp)[0]
    return all(i < len(q) and q[i] == "?" for i, ch in enumerate(t) if ch == "?")


def doc_hits(qp: str, docs: list[dict]) -> set[int]:
    """Datasheets a question's part name refers to: a registered part, or the title (see _title_match).
    A datasheet whose title IS the named part wins over others that merely list a matching name among their
    parts (a sibling chip's datasheet that mentions 'ESP32' in its family list is not the ESP32 datasheet)."""
    from .tokenizer import _pkey
    hits = {d["doc_id"] for d in docs if any(_part_match(qp, p) for p in d["parts"]) or _title_match(qp, d["title"])}
    if len(hits) > 1:
        key = _pkey(qp)[0]
        exact = {d["doc_id"] for d in docs if d["doc_id"] in hits and _pkey(d["title"])[0] == key}
        if exact:
            return exact
    return hits


def mentioned_in_text(qp: str, idx) -> set[int]:
    """Datasheets whose text writes this part name (separators optional: ESP32-C3 = ESP32 C3 = ESP32C3).
    The name is matched as a whole, so 'ESP32' in one place and 'C3' in another does not count."""
    pieces = re.findall(r"[A-Za-z]+|[0-9]+", normalize(qp))        # a separator may sit at any letter/digit edge
    if not pieces:
        return set()
    pat = re.compile(r"(?<![A-Za-z0-9])" + r"[\s\-_/]?".join(map(re.escape, pieces)) + r"(?![A-Za-z0-9])", re.I)
    first = pieces[0].lower()
    return {c["doc_id"] for i, c in enumerate(idx.chunks)
            if (first in idx.chunk_vocab[i] or any(t.startswith(first) for t in idx.chunk_vocab[i]))
            and pat.search(normalize(c["text"]))}


def resolve_scope(ents, docs, idx):
    all_ids = {d["doc_id"] for d in docs}
    matched, mentioned, unknown = set(), set(), []
    for qp in ents["parts"]:
        hits = doc_hits(qp, docs)
        if hits:
            matched |= hits
            continue
        where = mentioned_in_text(qp, idx)
        if where:
            mentioned |= where
        else:
            unknown.append(qp)
    if unknown and not matched:
        return None, f"Part {', '.join(unknown)} is not in the loaded datasheets."
    # A part that is only written somewhere is looked up there, never in every datasheet: otherwise a
    # loaded part's values answer for a part that is not loaded.
    matched = matched or mentioned
    return (matched or all_ids), ("scoped to " + ", ".join(sorted({d['title'] for d in docs if d['doc_id'] in matched}))
                                  if matched else "all datasheets")


def part_groups(question: str, ents: dict, docs: list[dict]) -> list[dict]:
    """The named parts grouped by the datasheet(s) they resolve to, in question order. Parts that resolve to the
    same (or overlapping) datasheets are one group: '24AA256 or 24LC256' in one datasheet is not a comparison."""
    groups: list[dict] = []
    for qp in ents["parts"]:
        hits = doc_hits(qp, docs)
        if not hits:
            continue
        names = [qp]
        for g in [g for g in groups if g["doc_ids"] & hits]:
            groups.remove(g)
            hits |= g["doc_ids"]
            names = g["parts"] + names
        groups.append({"parts": names, "doc_ids": hits})
    qu = normalize(question).upper()

    def pos(g):
        found = [qu.find(p.upper()) for p in g["parts"] if qu.find(p.upper()) >= 0]
        return min(found, default=len(qu))

    out = []
    for g in sorted(groups, key=pos):
        mine = [d for d in docs if d["doc_id"] in g["doc_ids"]]
        aliases = list(dict.fromkeys([*g["parts"], *(d["title"] for d in mine), *(p for d in mine for p in d["parts"])]))
        out.append({"part": g["parts"][0], "parts": g["parts"], "doc_ids": sorted(g["doc_ids"]),
                    "titles": [d["title"] for d in mine], "aliases": [a for a in aliases if a]})
    return out


def _where(scope_note: str) -> str:
    """Refusal wording: 'any loaded datasheet' when the question names no part, else 'the NX32F401 datasheet'."""
    if not scope_note.startswith("scoped to "):
        return "any loaded datasheet"
    titles = scope_note[len("scoped to "):]
    return f"the {titles} datasheet" + ("s" if "," in titles else "")


def _coverage(terms, chunk_tokens: set) -> float:
    if not terms:
        return 1.0
    v = Vocab(chunk_tokens)
    return sum(1 for t in terms if v.has_word(t)) / len(terms)


# ---- question shape -> which kind of datasheet passage answers it (structure, not content)
# a parameter question ('typical sleep current', 'absolute maximum VCC', 'turn-on delay') is answered by a row
# of a specification table; a pin question ('what does pin 9 do', 'which pin is OE') by the pin-function table
_PARAM_WORDS = {stem(w) for w in (
    "voltage", "voltages", "current", "currents", "time", "delay", "frequency", "resistance", "capacitance",
    "temperature", "power", "dissipation", "leakage", "slew", "rate", "gain", "offset", "noise", "drift",
    "accuracy", "resolution", "threshold", "hysteresis", "typical", "typ", "minimum", "min", "maximum", "max",
    "rating", "ratings", "impedance", "bandwidth", "clock", "endurance", "retention", "quiescent", "dropout",
    "consumption", "supply", "range", "speed", "period", "width", "efficiency", "regulation", "sensitivity",
    "error", "nonlinearity", "jitter", "duration", "setup", "hold", "propagation", "transition", "conversion")}
_PIN_Q_RE = re.compile(r"\b(?:which|what)\s+(?:\w+\s+)?pins?\b|(?<![-\d])\bpin\s*(?:no\.?|number|#)?\s*\d+\b|"
                       r"\bpin\s+(?:number|name|function)s?\b|\bpinout\b|"
                       r"(?<![-\d])\bpin\b[^?]*\b(?:used for|do|does|function|purpose)\b", re.I)
_FORMULA_Q_RE = re.compile(r"\b(?:formula|equation|calculat\w*|comput\w*|derive\w*)\b", re.I)
_DOT_LEADER_RE = re.compile(r"(?:\.\s?){5,}\s*\d{1,3}\s*(?=\||$)", re.M)   # 'Pin Definitions ......... 3'
# a pin-function table header names the pin AND what it is ('PIN NAME | PIN NO. | TYPE | DESCRIPTION'); a packing
# table that merely counts 'Pins' ('Package Type | Package Drawing | Pins | SPQ') is not one
_PIN_HEAD_RE = re.compile(r"\b(?:pins?|terminals?|balls?)\b", re.I)
_PIN_HEAD_WHAT_RE = re.compile(r"\b(?:names?|descriptions?|functions?|signals?)\b", re.I)
_PIN_SECTION_RE = re.compile(r"pin\s*(?:-?out|description|function|configuration|assignment|definition)s?|"
                             r"terminal\s+functions?", re.I)
# the front-page feature list / description: a summary of the key specifications ('1.2 Mbps (open drain)')
_SUMMARY_SECTION_RE = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:key\s+|general\s+|product\s+)?"
                                 r"(?:features|description|overview|summary|highlights)\b", re.I)
_HEAD_LINE_RE = re.compile(r"^(?:Table|Section|Figure):\s*(.*)$", re.M)


def question_kind(question: str) -> str:
    """'pin' (asks what a pin is / does / which pin), 'param' (asks a parameter value) or '' (anything else)."""
    if _PIN_Q_RE.search(normalize(question)):
        return "pin"
    if _FORMULA_Q_RE.search(question):
        return ""                                      # an equation is in the text, not in a value table
    if {stem(t) for t in tokenize(question)} & _PARAM_WORDS:
        return "param"
    return ""


def chunk_kind(chunk: dict) -> str:
    """'toc' (table-of-contents lines), 'pin' (a pin-function table / pin description section),
    'table' (any other table), 'summary' (front-page feature list / description) or 'prose'."""
    text = chunk["text"]
    if len(_DOT_LEADER_RE.findall(text)) >= 3:
        return "toc"
    head = next((ln for ln in text.split("\n") if ln.startswith("|")), "")
    if ((chunk.get("type") == "table" and _PIN_HEAD_RE.search(head) and _PIN_HEAD_WHAT_RE.search(head))
            or _PIN_SECTION_RE.search(chunk.get("section") or "")):
        return "pin"
    if chunk.get("type") == "table":
        return "table"
    if (chunk.get("page_start") or 99) <= 2 and _SUMMARY_SECTION_RE.search(chunk.get("section") or ""):
        return "summary"
    return "prose"


def chunk_head(chunk: dict) -> list[str]:
    """Stemmed words of the chunk's caption and section title ('Table 1. Absolute maximum ratings')."""
    return [stem(t) for t in tokenize(" ".join(_HEAD_LINE_RE.findall(chunk["text"][:400])))]


def _prior(idx, i: int, qkind: str) -> float:
    """Additive RRF bonus of chunk i for a question of kind qkind (config.KIND_BOOST)."""
    kinds = idx.chunk_kinds if hasattr(idx, "chunk_kinds") else None
    ck = kinds[i] if kinds is not None else chunk_kind(idx.chunks[i])
    if ck == "toc":
        return -config.TOC_PENALTY
    if qkind == "pin" and ck == "pin":
        return config.PIN_TABLE_BOOST
    if qkind == "param" and ck in ("table", "pin"):
        return config.TABLE_BOOST
    return 0.0


def _selection_bonus(idx, fused: dict, q_tokens: list[str], qkind: str, named: bool = False) -> dict[int, float]:
    """Bonuses that decide WHETHER a candidate enters the top k, not its place in it (see retrieve()):
    - caption / section-title match: 'absolute maximum DC input voltage' -> the 'Absolute maximum ratings' table.
      Each question word found in a chunk's heading adds its heading IDF; the best candidate gets
      config.SECTION_BOOST, the others proportionally less;
    - the front-page feature list (config.SUMMARY_BOOST): it states the key specifications in one line each;
      not for pin questions or questions naming a pin / register / hex value (`named`): a feature list does
      not describe one pin's or one register's bits."""
    out: dict[int, float] = {}
    heads = getattr(idx, "chunk_heads", None)
    if config.SECTION_BOOST and heads is not None and fused and q_tokens:
        qs = {stem(t) for t in q_tokens if len(t) >= 3 and not t.isdigit()}
        sc = {i: sum(idx.head_idf.get(t, 0.0) for t in qs if t in heads[i]) for i in fused}
        top = max(sc.values(), default=0.0)
        if top > 0:
            out = {i: config.SECTION_BOOST * v / top for i, v in sc.items() if v}
    if config.SUMMARY_BOOST and qkind != "pin" and not named:
        kinds = getattr(idx, "chunk_kinds", None)
        for i in fused:
            if (kinds[i] if kinds is not None else chunk_kind(idx.chunks[i])) == "summary":
                out[i] = out.get(i, 0.0) + config.SUMMARY_BOOST
    return out


def _fuse(idx, orders, must: list[str], quals: list[str], weights=None, qkind: str = "",
          q_tokens: list[str] | None = None, sel: dict | None = None) -> dict[int, float]:
    """Weighted Reciprocal Rank Fusion of the given rankings, plus the entity, count and passage-kind boosts.
    The selection-only bonuses are added too and, when `sel` is given, also recorded there."""
    fused: dict[int, float] = {}
    weights = weights or [1.0] * len(orders)
    for order, w in zip(orders, weights):
        for rank, i in enumerate(order):
            fused[i] = fused.get(i, 0.0) + w / (config.RRF_K + rank + 1)
    for i in fused:
        fused[i] += _prior(idx, i, qkind)
    for i, b in _selection_bonus(idx, fused, q_tokens or [], qkind, bool(must)).items():
        fused[i] += b
        if sel is not None:
            sel[i] = b
    if must:
        for i in fused:
            if all(m in idx.chunk_vocab[i] for m in must):
                fused[i] += config.ENTITY_BOOST
    if quals:
        # 'How many GPIO pins': a passage that states a number OF the counted thing ('36 I/O ports') outranks
        # tables that merely mention I/O many times; the verifier still requires the count to name GPIO / I/O
        for i in fused:
            if any(_counts(u, quals) for u in _split_chunk(idx.chunks[i])[2]):
                fused[i] += config.ENTITY_BOOST
    return fused


def _hard_interfaces(question: str, ents: dict) -> list[str]:
    """Interfaces / peripherals the question names (SPI, I2C, CAN, TIM1 ...): each compared part must have them."""
    out = [t.upper() for t in tokenize(question) if t in INTERFACES or _IFACE_NUM_RE.fullmatch(t)]
    out += [a for a in ents["acronyms"] if a.upper() == "CAN"]
    return list(dict.fromkeys(out))


def clarify_candidates(question: str, ents: dict, terms: list[str], ranked: list[int], idx, scope) -> list[int]:
    """Datasheets (best-ranked first) that could each answer a question that names no part: the datasheet has
    every pin / register / hex value, interface and key term of the question, and one of its retrieved passages
    covers enough of the key terms. Two or more such datasheets make the question ambiguous."""
    if ents["parts"] or len(scope) < 2:
        return []
    must = specific_entities(ents)
    ifaces = interface_terms(question, ents)
    best: dict[int, float] = {}
    for i in ranked:
        d = int(idx.doc_of[i])
        best[d] = max(best.get(d, 0.0), _coverage(terms, idx.chunk_vocab[i]))
    out = []
    for d, cov in best.items():                        # dict order = best rank first
        if cov < config.GATE_MIN_COVERAGE:
            continue
        v = idx.vocab({d})
        if (all(v.has_exact(e) for e in must) and all(v.has_ident(a) for a in ifaces)
                and all(v.has_word(t) for t in terms)):
            out.append(d)
    return out


def clarify_reason(titles: list[str], shown: int = 4) -> str:
    names = ", ".join(titles[:shown]) + (", …" if len(titles) > shown else "")
    how_many = "two" if len(titles) == 2 else "several"
    return (f"This question doesn't name a part, and {how_many} loaded datasheets answer it ({names}). "
            "Which part do you mean?")


def retrieve(question: str, mode: str = "hybrid", k: int = config.TOP_K) -> dict:
    t0 = time.perf_counter()
    idx = get_index()
    ents = extract_entities(question)
    res = {"question": question, "mode": mode, "entities": ents, "chunks": [], "scope": [],
           "gate": {"ok": False, "reason": "", "stage": ""}, "timings": {}}
    if not idx.chunks:
        res["gate"].update(reason="No datasheets have been ingested yet.", stage="empty")
        return res

    scope, scope_note = resolve_scope(ents, idx.docs, idx)
    if scope is None:
        res["gate"].update(reason=scope_note, stage="scope")
        return res
    res["scope"] = sorted(scope)
    res["scope_note"] = scope_note
    vocab = idx.vocab(scope)

    where = _where(scope_note)
    missing_ents = [e for e in specific_entities(ents) if not vocab.has_exact(e)]
    if missing_ents:
        res["gate"].update(reason=f"{', '.join(missing_ents)} does not appear in {where}.",
                           stage="entity", missing=missing_ents)
        return res

    terms = content_terms(question)
    checked = [t for t in terms if len(t) >= 3]
    missing_terms = [t for t in checked if not vocab.has_word(t)]
    res["gate"]["missing_terms"] = missing_terms
    # a named part that resolved to a loaded datasheet is a key term the docs do contain ('chip ID of the NXS280
    # ... which register holds it' is not off-topic because 'holds' is missing)
    # (counted once: a tokenizer that keeps the 'nxs' fragment of 'NXS280' as a term already counts it)
    found_parts = (sum(1 for p in ents["parts"] if not any(p.lower().startswith(t) for t in checked))
                   if scope_note.startswith("scoped to ") else 0)
    off_topic = bool(checked and missing_terms and len(missing_terms) / (len(checked) + found_parts) >= 0.5)

    missing_if = [a for a in interface_terms(question, ents) if not vocab.has_ident(a)]
    if missing_if and not off_topic:
        # one unknown interface is enough to refuse, even when every other word of the question is in the docs
        res["gate"].update(reason=f"{', '.join(missing_if)} is not mentioned in {where}.",
                           stage="entity", missing=missing_if)
        return res
    if off_topic:
        # both gates refuse; an off-topic question ('Who won the FIFA World Cup?') gets the more telling reason
        named = {"".join(ch for ch in m.lower() if ch.isalnum()) for m in missing_if}
        shown = list(dict.fromkeys([*missing_if, *(t for t in missing_terms if t not in named)]))
        res["gate"].update(reason=f"Key terms not found in {where}: {', '.join(shown)}.", stage="evidence",
                           **({"missing": missing_if} if missing_if else {}))
        return res

    groups = part_groups(question, ents, [d for d in idx.docs if d["doc_id"] in scope]) if len(ents["parts"]) >= 2 else []
    groups = groups if len(groups) >= 2 else []
    if groups:
        # a comparison: what the question names must be in EACH part's datasheet ('SPI' only in one of them
        # means that part has no SPI value to compare)
        hard = [*specific_entities(ents), *_hard_interfaces(question, ents)]
        for g in groups:
            gv = idx.vocab(set(g["doc_ids"]))
            miss = [e for e in hard if not (gv.has_exact(e) if e in specific_entities(ents) else gv.has_ident(e))]
            if miss:
                res["gate"].update(reason=f"{', '.join(miss)} {'is' if len(miss) == 1 else 'are'} not mentioned in the "
                                          f"{g['part']} datasheet, so the parts cannot be compared.",
                                   stage="entity", missing=miss)
                return res

    mask = np.isin(idx.doc_of, list(scope))
    q_tokens = tokenize(question)
    q_tokens += [s for t in terms for s in SYNONYMS.get(t, [])]
    if scope_note.startswith("scoped to ") and config.DROP_PART_TOKENS:
        # inside the named part's datasheet its name says nothing about relevance (every chunk carries the title);
        # ranked on it, an ordering table that repeats the part number 40 times beats the asked row
        mine = [d for d in idx.docs if d["doc_id"] in scope]
        pnames = set(tokenize(" ".join(ents["parts"]))) | {t for d in mine for a in [d["title"], *d["parts"]]
                                                            for t in tokenize(a or "")}
        q_tokens = [t for t in q_tokens if t not in pnames] or q_tokens
    qkind = question_kind(question)
    weights = (config.RRF_W_BM25, config.RRF_W_VEC)

    bm_order, bm_scores = ([], {})
    vec_order, vec_scores = ([], {})
    qvec = None
    if mode in ("hybrid", "bm25"):
        bm_order, bm_scores = idx.bm25_rank(q_tokens, mask, config.CANDIDATES)
    if mode in ("hybrid", "vector"):
        if idx.has_vectors:
            try:
                qvec = llm.embed([question], kind="query")[0]
                vec_order, vec_scores = idx.vector_rank(qvec, mask, config.CANDIDATES)
            except Exception as e:  # noqa: BLE001
                res["vector_error"] = str(e)
        if not vec_order and mode == "vector":
            res["gate"].update(reason="Vector index unavailable (embedding model offline).", stage="vector")
            return res

    must = [e.lower() for e in specific_entities(ents)]
    quals = count_qualifiers(question)
    sel: dict[int, float] = {}
    fused = _fuse(idx, (bm_order, vec_order), must, quals, weights, qkind, q_tokens, sel)
    ranked = sorted(fused, key=fused.get, reverse=True)
    clarify = clarify_candidates(question, ents, terms, ranked, idx, scope)
    if groups:
        # per-part retrieval, merged with a fair share per part (A1, B1, A2, B2 ...), so neither datasheet is
        # crowded out of the context by the other
        per = max(2, math.ceil(k / len(groups)))
        # inside one part's datasheet the part names say nothing about relevance (every chunk is tagged with its
        # title); ranked on them, a selection-guide table full of 'ACS712' beats the supply-voltage row
        names = set(tokenize(" ".join(ents["parts"]))) | {t for g in groups for a in g["aliases"] for t in tokenize(a)}
        g_tokens = [t for t in q_tokens if t not in names] or q_tokens
        lists = []
        for g in groups:
            gmask = np.isin(idx.doc_of, g["doc_ids"])
            gbm, gbs = idx.bm25_rank(g_tokens, gmask, config.CANDIDATES) if mode in ("hybrid", "bm25") else ([], {})
            gvec, gvs = (idx.vector_rank(qvec, gmask, config.CANDIDATES)
                         if qvec is not None and mode in ("hybrid", "vector") else ([], {}))
            for sc, new in ((bm_scores, gbs), (vec_scores, gvs)):
                for i, v in new.items():
                    sc.setdefault(i, v)
            gf = _fuse(idx, (gbm, gvec), must, quals, weights, qkind, g_tokens)
            for i, v in gf.items():
                fused.setdefault(i, v)
            lists.append(sorted(gf, key=gf.get, reverse=True))
        merged: list[int] = []
        for r in range(per):
            for lst in lists:
                if r < len(lst) and lst[r] not in merged:
                    merged.append(lst[r])
        k = max(k, per * len(groups))
        merged += [i for i in ranked if i not in merged][:max(0, k - len(merged))]
        seen = set(merged)
        ranked = merged + [i for i in ranked if i not in seen]
    t_ret = time.perf_counter()

    top = ranked[:k]
    if sel and not groups and config.SELECT_ONLY_BOOSTS:
        # the heading / feature-list bonuses bring a passage INTO the context; inside it, the order stays that of
        # the match itself, so a feature list that only made the cut does not displace the best-matching row
        top = sorted(top, key=lambda i: fused[i] - sel.get(i, 0.0), reverse=True)
    docs_ranked: dict[int, dict] = {}
    for pos, i in enumerate(ranked, 1):
        d = docs_ranked.setdefault(int(idx.doc_of[i]), {"doc_id": int(idx.doc_of[i]), "best_rank": pos, "n_hits": 0, "in_top": 0})
        d["n_hits"] += 1
        d["in_top"] += pos <= k
    res["docs_ranked"] = sorted(docs_ranked.values(), key=lambda d: d["best_rank"])

    chunks = []
    for rank, i in enumerate(top, 1):
        c = dict(idx.chunks[i])
        c.update(rank=rank, score=round(fused[i], 4), bm25=round(bm_scores.get(i, 0.0), 2),
                 cosine=round(vec_scores[i], 3) if i in vec_scores else None,
                 bm25_rank=bm_order.index(i) + 1 if i in bm_order else None,
                 vec_rank=vec_order.index(i) + 1 if i in vec_order else None,
                 coverage=round(_coverage(terms, idx.chunk_vocab[i]), 2),
                 doc_title=next((d["title"] for d in idx.docs if d["doc_id"] == c["doc_id"]), "?"),
                 doc_path=next((d["path"] for d in idx.docs if d["doc_id"] == c["doc_id"]), ""))
        chunks.append(c)
    res["chunks"] = chunks
    if groups:
        for g in groups:
            mine = [c for c in chunks if c["doc_id"] in g["doc_ids"]]
            g.update(chunk_ranks=[c["rank"] for c in mine], max_coverage=max((c["coverage"] for c in mine), default=0.0))
        res["compare"] = groups

    max_cos = max((c["cosine"] for c in chunks if c["cosine"] is not None), default=None)
    max_cov = max((c["coverage"] for c in chunks), default=0.0)
    res["gate"].update(max_cosine=max_cos, max_coverage=max_cov)
    # nomic cosines sit at 0.6-0.85 even for unanswerable questions, so term coverage is the deciding signal
    if not chunks:
        res["gate"].update(reason="No relevant passage found.", stage="confidence")
    elif max_cov < config.GATE_MIN_COVERAGE:
        res["gate"].update(reason=f"No passage covers the question's key terms (best coverage {max_cov:.0%}).", stage="confidence")
    elif len(clarify) >= 2:
        # no part named, and the evidence comes from several datasheets that each cover the question: answering
        # from whichever ranks first would pick a part the user never chose
        titles = [next((d["title"] for d in idx.docs if d["doc_id"] == di), "?") for di in clarify]
        res["gate"].update(reason=clarify_reason(list(dict.fromkeys(titles))), stage="clarify",
                           candidates=list(dict.fromkeys(titles)), candidate_ids=clarify)
    else:
        res["gate"].update(ok=True, reason="ok", stage="passed")
    res["timings"] = {"retrieval_ms": int((t_ret - t0) * 1000), "total_ms": int((time.perf_counter() - t0) * 1000)}
    return res
