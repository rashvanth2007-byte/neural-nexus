"""Questions that name no part (clarify) and questions that name two or more parts (comparison).

Retrieval runs on a small synthetic store (four datasheets written straight into a temp DB, BM25 only, no
Ollama). The prompt and the verifier are checked with fixed model outputs: no LLM call is made.
"""
import hashlib

import pytest

from core import generate, store
from core.tokenizer import tokenize
from core.verify import verify

MCP_DC = ("[MCP1700] Table: TABLE 1-1: DC CHARACTERISTICS\nSection: 1.0 Electrical Characteristics\n"
          "| Parameters | Sym | Min | Typ | Max | Units | Conditions |\n|---|---|---|---|---|---|---|\n"
          "| Input Operating Voltage | VIN | 2.3 | - | 6.0 | V | |\n"
          "| Quiescent Current | Iq | - | 1.6 | 4 | uA | IL = 0 mA |\n"
          "| Output Current | IOUT | - | 250 | - | mA | |")
LD_DC = ("[LD1117] Table: Table 5. Electrical characteristics of LD1117\nSection: 5 Electrical characteristics\n"
         "| Symbol | Parameter | Min. | Typ. | Max. | Unit |\n|---|---|---|---|---|---|\n"
         "| Vin | Operating input voltage | - | - | 15 | V |\n"
         "| Id | Quiescent current | - | 5 | 10 | mA |\n"
         "| Io | Output current | 800 | - | - | mA |")
BME_I2C = ("[BME280] Table: Table 2. Electrical parameter specification\nSection: 1.1 Electrical specification\n"
           "| Parameter | Symbol | Min | Typ | Max | Unit |\n|---|---|---|---|---|---|\n"
           "| Supply voltage internal domains | VDD | 1.71 | 1.8 | 3.6 | V |\n"
           "| I2C clock frequency | fSCL | - | - | 3.4 | MHz |\n"
           "| Humidity operating range | RH | 0 | - | 100 | %RH |")
BME_REG = ("[BME280] Section: 5.4.3 Register 0xF2 ctrl_hum\nThe ctrl_hum register sets the humidity data "
           "acquisition options of the device. Bits 2:0 osrs_h[2:0] control oversampling of humidity data.")
INA_DC = ("[INA219] Table: 7.5 Electrical Characteristics\nSection: 7 Specifications\n"
          "| Parameter | Test conditions | Min | Typ | Max | Unit |\n|---|---|---|---|---|---|\n"
          "| Supply voltage VS | | 3 | - | 5.5 | V |\n"
          "| I2C clock frequency (SCL) | high-speed mode | 0.001 | - | 2.56 | MHz |\n"
          "| Quiescent current IQ | | - | 0.7 | 1 | mA |")
# extra MCP1700 chunks that outrank every LD1117 chunk for a quiescent-current question
MCP_MORE = [f"[MCP1700] Section: 4.{n} Quiescent current\nThe MCP1700 quiescent current is low: quiescent current "
            f"stays low at every load; quiescent current note {n}." for n in range(1, 7)]


def _add(title, texts, parts=None):
    doc_id = store.add_doc(filename=f"{title}.pdf", path=f"{title}.pdf", title=title, parts=parts or [title],
                           pages=10, sha256=hashlib.sha256(title.encode()).hexdigest(), parser="test",
                           n_tables=0, n_chunks=len(texts))
    for i, t in enumerate(texts, 1):
        store.add_chunk(doc_id, i, i, "", "table" if "\n|" in t else "prose", t, [], tokenize(t))
    store.commit()
    return doc_id


@pytest.fixture
def four(temp_db):
    ids = {"MCP1700": _add("MCP1700", [MCP_DC, *MCP_MORE]), "LD1117": _add("LD1117", [LD_DC]),
           "BME280": _add("BME280", [BME_I2C, BME_REG]), "INA219": _add("INA219", [INA_DC])}
    return ids


def _ret(q):
    from core.retrieve import retrieve
    return retrieve(q, mode="bm25")


# --------------------------------------------------------------------------- clarify
def test_partless_question_asks_which_part(four):
    r = _ret("What is the maximum supply voltage?")
    g = r["gate"]
    assert not g["ok"] and g["stage"] == "clarify", g
    assert len(g["candidates"]) >= 2 and set(g["candidates"]) <= set(four)
    assert g["reason"].startswith("This question doesn't name a part, and ")
    assert g["reason"].endswith("Which part do you mean?")
    assert all(t in g["reason"] for t in g["candidates"][:4])


def test_partless_question_lists_at_most_four_parts():
    from core.retrieve import clarify_reason
    msg = clarify_reason(["BME280", "INA219", "MCP1700", "LD1117", "NE555"])
    assert "(BME280, INA219, MCP1700, LD1117, …)" in msg and "several" in msg
    assert "two loaded datasheets answer it (BME280, INA219)" in clarify_reason(["BME280", "INA219"])


def test_register_in_one_datasheet_is_not_ambiguous(four):
    r = _ret("Which bits of the ctrl_hum register control humidity oversampling?")
    assert r["gate"]["ok"], r["gate"]
    assert r["chunks"][0]["doc_title"] == "BME280"


def test_term_in_one_datasheet_is_not_ambiguous(four):
    r = _ret("What is the humidity operating range?")
    assert r["gate"]["ok"], r["gate"]
    assert r["chunks"][0]["doc_title"] == "BME280"


def test_interface_narrows_the_candidates(four):
    g = _ret("What is the maximum I2C clock frequency?")["gate"]
    assert g["stage"] == "clarify" and set(g["candidates"]) == {"BME280", "INA219"}, g


def test_named_part_is_answered(four):
    r = _ret("What is the maximum supply voltage of the INA219?")
    assert r["gate"]["ok"], r["gate"]
    assert {c["doc_title"] for c in r["chunks"]} == {"INA219"}


def test_one_datasheet_loaded_never_clarifies(temp_db):
    from core.index import get_index
    from core.retrieve import clarify_candidates
    from core.tokenizer import content_terms, extract_entities

    q = "What is the maximum supply voltage?"
    _add("INA219", [INA_DC])
    idx = get_index()
    ranked = list(range(len(idx.chunks)))
    assert clarify_candidates(q, extract_entities(q), content_terms(q), ranked, idx, {d["doc_id"] for d in idx.docs}) == []


def test_only_one_covering_datasheet_is_answered(temp_db):
    _add("INA219", [INA_DC])
    _add("BME280", [BME_REG])
    _add("LD1117", [LD_DC])                     # 'voltage' but no 'supply': does not answer it
    r = _ret("What is the maximum supply voltage?")
    assert r["gate"]["ok"], r["gate"]
    assert r["chunks"][0]["doc_title"] == "INA219"


def test_off_topic_is_still_refused_by_the_evidence_gate(four):
    g = _ret("Who won the 2018 FIFA World Cup?")["gate"]
    assert not g["ok"] and g["stage"] == "evidence"


def test_clarify_refusal_when_no_per_part_answer_is_verified(monkeypatch, four):
    """No part named + several datasheets cover it: each part is asked on its own first (VTX-T3-04 CC-04); only
    when none of those is verified does the clarify refusal come back - and then without an LLM call here."""
    asked = []
    monkeypatch.setattr(generate, "_per_part", lambda q, titles, *a: asked.append(titles) or None)
    monkeypatch.setattr(generate.llm, "health", lambda: pytest.fail("no LLM call for a clarify refusal"))
    res = generate.answer("What is the maximum supply voltage?", mode="bm25")
    assert asked and len(asked[0]) == generate.MAX_CLARIFY_PARTS
    assert res["status"] == "refused" and res["stage"] == "clarify"
    assert res["answer"] == generate.CLARIFY and "Which part do you mean?" in res["reason"]


def test_no_part_named_answers_each_datasheet_with_its_own_citation(monkeypatch, four):
    real = generate.answer

    def fake(question, mode="hybrid", model=None, on_stage=None, _expanded=False):
        if not _expanded:
            return real(question, mode=mode, model=model, on_stage=on_stage)
        part = question.rsplit(" of ", 1)[-1].rstrip("?")
        return {"question": question, "status": "verified", "answer": f"Max 4.0 V for {part}.",
                "citations": [{"doc": part, "file": f"{part}.pdf", "page": 3, "quote": "x"}], "debug": {}}
    monkeypatch.setattr(generate, "answer", fake)
    res = fake("What is the maximum supply voltage?", mode="bm25")
    assert res["status"] == "verified" and res["question"] == "What is the maximum supply voltage?"
    files = [c["file"] for c in res["citations"]]
    assert len(files) == generate.MAX_CLARIFY_PARTS and len(set(files)) == len(files)
    for f in files:
        assert f[:-4] + ": Max 4.0 V" in res["answer"]
    assert "each value cites its own PDF file" in res["scope_note"]


def test_bare_hex_is_an_exact_search():
    assert generate._BARE.match("0x40013000") and generate._BARE.match("LM358") and generate._BARE.match("TIM1_CR1")
    assert not generate._BARE.match("What is the supply voltage?") and not generate._BARE.match("VDD")


# --------------------------------------------------------------------------- comparison retrieval
def test_comparison_gets_a_fair_share_per_part(four):
    r = _ret("Which has the lower quiescent current, MCP1700 or LD1117?")
    assert r["gate"]["ok"], r["gate"]
    titles = [c["doc_title"] for c in r["chunks"]]
    assert titles[:2] == ["MCP1700", "LD1117"] and "LD1117" in titles[:5], titles
    assert [g["part"] for g in r["compare"]] == ["MCP1700", "LD1117"]
    assert all(g["chunk_ranks"] for g in r["compare"])


def test_comparison_with_one_datasheet_crowding_out_the_other_without_fair_share(four):
    """Control: the same question about the MCP1700 alone ranks only MCP1700 chunks at the top."""
    r = _ret("What is the quiescent current of the MCP1700?")
    assert {c["doc_title"] for c in r["chunks"]} == {"MCP1700"} and "compare" not in r


def test_comparison_needs_the_interface_in_every_part(four):
    g = _ret("Which has the faster I2C clock, the BME280 or the MCP1700?")["gate"]
    assert not g["ok"] and g["stage"] == "entity" and "MCP1700" in g["reason"], g


# --------------------------------------------------------------------------- comparison verifier
def _ch(cid, doc_id, title, text):
    return {"chunk_id": cid, "doc_id": doc_id, "type": "table", "text": text, "doc_title": title,
            "page_start": 1, "page_end": 1, "section": "", "doc_path": f"{title}.pdf", "rank": cid, "table_id": None}


CHUNKS = [_ch(1, 1, "MCP1700", MCP_DC), _ch(2, 2, "LD1117", LD_DC)]
GROUPS = [{"part": "MCP1700", "doc_ids": [1], "aliases": ["MCP1700"]},
          {"part": "LD1117", "doc_ids": [2], "aliases": ["LD1117"]}]
Q = "Which has the lower quiescent current, MCP1700 or LD1117?"
EV = [{"chunk": 1, "quote": "Quiescent Current | Iq | - | 1.6 | 4 | uA"},
      {"chunk": 2, "quote": "Id | Quiescent current | - | 5 | 10 | mA"}]


@pytest.mark.parametrize("groups", [GROUPS, None])          # None: groups derived from the question + chunks
@pytest.mark.parametrize("ans", [
    "MCP1700: 1.6 uA typ, 4 uA max; LD1117: 5 mA typ, 10 mA max. The MCP1700 has the lower quiescent current.",
    "The MCP1700 (1.6 uA typ, 4 uA max) has a lower quiescent current than the LD1117 (5 mA typ, 10 mA max).",
    "The MCP1700 draws 1.6 uA typ (4 uA max), versus 5 mA typ (10 mA max) for the LD1117, so the MCP1700 is lower.",
])
def test_paired_values_with_the_right_comparison_pass(ans, groups):
    v = verify(Q, ans, EV, CHUNKS, groups=groups)
    assert v["ok"], v["issues"]
    assert {CHUNKS[q["chunk_index"]]["doc_id"] for q in v["valid_quotes"]} == {1, 2}     # cites both datasheets


def test_swapped_values_are_refused():
    v = verify(Q, "MCP1700: 5 mA typ, 10 mA max; LD1117: 1.6 uA typ, 4 uA max. The LD1117 has the lower quiescent "
                  "current.", EV, CHUNKS, groups=GROUPS)
    assert not v["ok"]
    assert any("5 mA is given for the MCP1700" in i and "LD1117 datasheet" in i for i in v["issues"]), v["issues"]


def test_one_parts_value_presented_as_the_others_is_refused():
    v = verify(Q, "MCP1700: 1.6 uA typ, 4 uA max; LD1117: 1.6 uA typ.", EV, CHUNKS, groups=GROUPS)
    assert not v["ok"] and any("given for the LD1117" in i for i in v["issues"]), v["issues"]


def test_wrong_comparison_is_refused():
    v = verify(Q, "MCP1700: 1.6 uA typ, 4 uA max; LD1117: 5 mA typ, 10 mA max. The LD1117 has the lower quiescent "
                  "current.", EV, CHUNKS, groups=GROUPS)
    assert not v["ok"] and any("contradicts" in i for i in v["issues"]), v["issues"]


@pytest.mark.parametrize("ans", [
    "The quiescent currents are 1.6 uA typ (4 uA max) and 5 mA typ (10 mA max).",       # which is which?
    "The MCP1700 and the LD1117 draw 1.6 uA and 5 mA.",
])
def test_values_not_tied_to_a_part_are_refused(ans):
    v = verify(Q, ans, EV, CHUNKS, groups=GROUPS)
    assert not v["ok"], ans


def test_missing_part_must_be_said():
    ev = EV[:1]
    assert not verify(Q, "MCP1700: 1.6 uA typ, 4 uA max.", ev, CHUNKS, groups=GROUPS)["ok"]
    v = verify(Q, "MCP1700: 1.6 uA typ, 4 uA max; LD1117: not stated in its datasheet.", ev, CHUNKS, groups=GROUPS)
    assert v["ok"], v["issues"]


def test_comparison_without_the_other_value_is_refused():
    v = verify(Q, "MCP1700: 1.6 uA typ, 4 uA max; LD1117: not stated in its datasheet. The MCP1700 has the lower "
                  "quiescent current.", EV[:1], CHUNKS, groups=GROUPS)
    assert not v["ok"] and any("cannot be checked" in i for i in v["issues"]), v["issues"]


def test_vague_comparison_is_refused():
    v = verify(Q, "MCP1700: 1.6 uA typ, 4 uA max; LD1117: 5 mA typ, 10 mA max. The MCP1700 is better.",
               EV, CHUNKS, groups=GROUPS)
    assert not v["ok"]


def test_faster_clock_compares_maximum_values():
    a = ("[HDC1080] Table: 6.6 Timing\nSection: 6 Specifications\n| Parameter | Min | Max | Unit |\n|---|---|---|---|\n"
         "| fSCL Clock Frequency | 10 | 400 | kHz |")
    b = ("[SHT31] Section: 3.1 Interface\nThe clock frequency can be freely chosen between 0 to 1000 kHz.")
    chunks = [_ch(1, 1, "HDC1080", a), {**_ch(2, 2, "SHT31", b), "type": "prose"}]
    groups = [{"part": "HDC1080", "doc_ids": [1], "aliases": ["HDC1080"]},
              {"part": "SHT31", "doc_ids": [2], "aliases": ["SHT31"]}]
    q = "Which supports a faster clock frequency, the HDC1080 or the SHT31?"
    ev = [{"chunk": 1, "quote": "fSCL Clock Frequency | 10 | 400 | kHz"},
          {"chunk": 2, "quote": "The clock frequency can be freely chosen between 0 to 1000 kHz."}]
    ok = verify(q, "HDC1080: 10 to 400 kHz; SHT31: 0 to 1000 kHz. The SHT31 supports the faster clock.", ev, chunks,
                groups=groups)
    assert ok["ok"], ok["issues"]
    bad = verify(q, "HDC1080: 10 to 400 kHz; SHT31: 0 to 1000 kHz. The HDC1080 supports the faster clock.", ev,
                 chunks, groups=groups)
    assert not bad["ok"]


def test_value_repeated_from_the_question_needs_no_owner():
    q = "Can the MCP1700 and the LD1117 both run from 6 V? Give each part's input voltage range."
    ev = [{"chunk": 1, "quote": "Input Operating Voltage | VIN | 2.3 | - | 6.0 | V"},
          {"chunk": 2, "quote": "Vin | Operating input voltage | - | - | 15 | V"}]
    v = verify(q, "Yes, both can run from 6 V. MCP1700: 2.3 V min, 6.0 V max; LD1117: up to 15 V max.", ev, CHUNKS,
               groups=GROUPS)
    assert not any("belongs to" in i or "given for" in i for i in v["issues"]), v["issues"]


def test_single_part_answers_are_unaffected():
    v = verify("What is the quiescent current of the MCP1700?", "The MCP1700 quiescent current is 1.6 uA typ, 4 uA max.",
               EV[:1], CHUNKS[:1])
    assert v["ok"], v["issues"]


# --------------------------------------------------------------------------- comparison prompt
def test_comparison_prompt_asks_for_each_parts_value(monkeypatch):
    calls = []
    monkeypatch.setattr(generate, "retrieve", lambda q, mode="hybrid": {
        "gate": {"ok": True, "reason": "ok", "stage": "passed"}, "chunks": CHUNKS, "compare": GROUPS})
    monkeypatch.setattr(generate.llm, "health", lambda: {"ok": True, "llm": "fake"})
    monkeypatch.setattr(generate, "citation", lambda c, q: {"doc_id": c["doc_id"], "quote": q})
    monkeypatch.setattr(generate.llm, "chat_json", lambda *a, **k: pytest.fail("comparisons use llm.chat"))
    reply = ('{"evidence": [{"chunk": 1, "quote": "Quiescent Current | Iq | - | 1.6 | 4 | uA"}, '
             '{"chunk": 2, "quote": "Id | Quiescent current | - | 5 | 10 | mA"}], "found": true, '
             '"answer": "MCP1700: 1.6 uA typ, 4 uA max; LD1117: 5 mA typ, 10 mA max. The MCP1700 has the lower '
             'quiescent current."}')

    def chat(messages, schema=None, model=None, options=None):
        calls.append((messages, options))
        return reply, {"output_tokens": 60}
    monkeypatch.setattr(generate.llm, "chat", chat)
    res = generate.answer(Q)
    prompt = calls[0][0][-1]["content"]
    assert "This question compares 2 parts. Their chunks are MCP1700: C1; LD1117: C2." in prompt
    assert "Never give one part a value from another part's chunk" in prompt and "not stated" in prompt
    assert calls[0][1] == {"num_predict": generate.COMPARE_NUM_PREDICT}
    assert res["status"] == "verified", res
    assert {c["doc_id"] for c in res["citations"]} == {1, 2}


def test_single_part_prompt_has_no_comparison_block():
    assert generate._compare_block([], CHUNKS) == "" and generate._compare_block(GROUPS[:1], CHUNKS) == ""


# --------------------------------------------------------------------------- scope: hyphenated and wildcard names
ESP_C3 = ("[ESP32-C3] Section: 1 Overview\nThe ESP32-C3 is a single-core RISC-V SoC with Wi-Fi and Bluetooth LE. "
          "The CPU clock frequency is up to 160 MHz.")
SHT_FAMILY = ("[SHT3x-DIS] Section: 2 Sensor performance\nThe SHT30, SHT31 and SHT35 humidity sensors measure "
              "relative humidity with an accuracy of 2 %RH.")


@pytest.fixture
def scoped(temp_db):
    # the C3 datasheet registered under a part list that part_match keeps apart from 'ESP32-C3' (another chip line)
    return {"esp": _add("ESP32", [ESP_C3], parts=["ESP32"]),
            "sht": _add("SHT3x-DIS", [SHT_FAMILY], parts=["SHT30", "SHT31", "SHT35"]),
            "ina": _add("INA219", [INA_DC])}


def test_hyphenated_part_written_in_the_text_is_not_refused_at_scope(scoped):
    r = _ret("What is the maximum CPU clock frequency of the ESP32-C3?")
    assert r["gate"]["stage"] != "scope", r["gate"]


def test_hyphenated_part_not_in_the_text_is_refused_at_scope(scoped):
    g = _ret("What is the maximum CPU clock frequency of the ESP32-S3?")["gate"]
    assert g["stage"] == "scope" and "ESP32" in g["reason"], g


def test_mentioned_in_text_needs_the_whole_name(scoped):
    from core.index import get_index
    from core.retrieve import mentioned_in_text
    idx = get_index()
    assert mentioned_in_text("ESP32-C3", idx) and mentioned_in_text("esp32 c3", idx) and mentioned_in_text("ESP32C3", idx)
    assert not mentioned_in_text("ESP32-S3", idx) and not mentioned_in_text("C3-ESP32", idx)


def test_wildcard_title_does_not_stand_for_an_unlisted_member(scoped):
    g = _ret("What is the humidity accuracy of the SHT33?")["gate"]
    assert g["stage"] == "scope" and "SHT33" in g["reason"], g


@pytest.mark.parametrize("q", ["What is the humidity accuracy of the SHT31?",
                               "What is the humidity accuracy of the SHT3x-DIS?",
                               "What is the humidity accuracy of the SHT3x?"])
def test_listed_member_and_family_name_resolve_to_the_family_datasheet(scoped, q):
    r = _ret(q)
    assert r.get("scope") == [scoped["sht"]], (r.get("scope_note"), r["gate"])


def test_title_match_rules():
    from core.retrieve import _title_match
    assert _title_match("SHT3x", "SHT3x-DIS") and _title_match("SHT3X-DIS", "SHT3x-DIS")
    assert not _title_match("SHT33", "SHT3x-DIS") and not _title_match("SHT31", "SHT3x-DIS")
    assert _title_match("MCP1700T-3302E", "MCP1700") and not _title_match("INA226", "INA219")
