"""Retrieval gates on the real synthetic corpus (PyMuPDF parse, no embeddings -> BM25 + coverage gates only).

The vector side of `hybrid` is empty here (no Ollama needed); questions that only a cosine threshold would
refuse are therefore NOT covered by these tests.
"""
import json

import pytest

from core import config

GOLD = json.loads(config.EVAL_FILE.read_text(encoding="utf-8")) if config.EVAL_FILE.exists() else []


@pytest.fixture(scope="module")
def corpus(module_db, synthetic_dir):
    from core.ingest import ingest_pdf

    for name in ("NX16L0_datasheet.pdf", "NX32F401_datasheet.pdf", "NXS280_sensor_datasheet.pdf"):
        ingest_pdf(synthetic_dir / name, parser="pymupdf", embed=False, log=lambda *_: None)
    return module_db


def _ret(q, mode="bm25"):
    from core.retrieve import retrieve

    return retrieve(q, mode=mode)


@pytest.mark.parametrize("q", [
    "What is the pinout of the STM32H743 PA5 pin?",
    "What is the pinout of the stm32h743 PA5 pin?",
    "what is the max current on pa5 of the stm32f407?",
])
def test_unknown_part_hits_scope_gate(corpus, q):
    g = _ret(q)["gate"]
    assert not g["ok"] and g["stage"] == "scope", (
        f"{q!r} -> stage={g['stage']!r} reason={g['reason']!r}. CORE BUG (lowercase case): tokenizer.PART_RE is "
        "uppercase-only and extract_entities() does not upper-case the question, so 'stm32h743' is never a part")


def test_lowercase_known_part_scopes_to_doc(corpus):
    r = _ret("what are the alternate functions of pa5 on the nx16l0?")
    assert r["gate"]["ok"], r["gate"]
    assert {c["doc_title"] for c in r["chunks"]} == {"NX16L0"}, (
        "lowercase part number should scope retrieval to that datasheet; got "
        f"{sorted({c['doc_title'] for c in r['chunks']})} (scope_note={r.get('scope_note')!r})")


@pytest.mark.parametrize("q", [
    "What is the CAN bus baud rate supported by the NXS280?",
    "Can the NXS280 communicate over CAN bus?",
    "Does the NXS280 have a USB interface?",
    "What is the USB data rate of the NXS280?",
    "Does the NXS280 support Wi-Fi?",
    "What is the Wi-Fi transmit power of the NXS280?",
    "What is the Bluetooth transmit power of the NXS280?",
])
@pytest.mark.parametrize("mode", ["bm25", "hybrid"])
def test_absent_interfaces_refused_at_gates(corpus, q, mode):
    r = _ret(q, mode)
    g = r["gate"]
    assert not g["ok"], (f"{q!r} [{mode}] passed the retrieval gates (max_coverage={g.get('max_coverage')}, "
                         f"missing_terms={g.get('missing_terms')}); top chunk: "
                         f"{(r['chunks'][0]['text'][:120] if r['chunks'] else None)!r}")


@pytest.mark.parametrize("q", [q for q in GOLD if not q["answerable"] and q["id"] != "Q31"], ids=lambda q: q["id"])
def test_gold_unanswerable_refused_at_gates(corpus, q):
    """Q31 (NX16L0 SPI clock) is excluded: its terms exist in the doc, so the verifier must catch it."""
    g = _ret(q["question"])["gate"]
    assert not g["ok"], f"{q['id']} passed the gates: {g}"


@pytest.mark.parametrize("q", [q for q in GOLD if q["answerable"]], ids=lambda q: q["id"])
def test_gold_answerable_pass_gates_and_hit_at_5(corpus, q):
    from pathlib import Path

    r = _ret(q["question"])
    assert r["gate"]["ok"], f"{q['id']} falsely refused: {r['gate']}"
    hit = any(Path(c["doc_path"]).name == q["doc"] and any(c["page_start"] <= p <= c["page_end"]
                                                          for p in q["expected_pages"]) for c in r["chunks"][:5])
    assert hit, f"{q['id']}: expected page {q['expected_pages']} of {q['doc']} not in top 5: " + \
        ", ".join(f"{c['doc_title']} p{c['page_start']}-{c['page_end']}" for c in r["chunks"][:5])


@pytest.mark.parametrize("q, stage, want", [
    ("Who won the FIFA World Cup in 2022?", "evidence", "not found in any loaded datasheet: FIFA, won, world, cup."),
    ("What is the max current on pin PZ9?", "entity", "PZ9 does not appear in any loaded datasheet."),
    ("What is the max current on pin PZ9 of the NX32F401?", "entity", "PZ9 does not appear in the NX32F401 datasheet."),
    ("What is the CAN bus baud rate supported by the NXS280?", "evidence", "in the NXS280 datasheet: CAN, bus, baud."),
    ("Does the NXS280 support Wi-Fi?", "evidence", "in the NXS280 datasheet: Wi-Fi."),
    ("Does the NXS280 have a USB interface?", "entity", "USB is not mentioned in the NXS280 datasheet."),
])
@pytest.mark.parametrize("mode", ["bm25", "hybrid"])
def test_refusal_wording(corpus, q, stage, want, mode):
    """No 'the all datasheets datasheet text'. Off-topic questions are reported by the key-terms gate (with the
    unknown interface listed first); a single unknown interface in an on-topic question still refuses."""
    g = _ret(q, mode)["gate"]
    assert not g["ok"] and g["stage"] == stage and g["reason"].endswith(want), g
    assert "all datasheets datasheet" not in g["reason"]
