"""Round-2 retrieval changes: Unicode / inflection folding, passage kinds, ranking priors, part resolution.

Everything is synthetic (invented parts, chunks written straight into a temp DB, BM25 only): no Ollama.
"""
import hashlib

import pytest

from core import config, store
from core.tokenizer import Vocab, stem, tokenize


# --------------------------------------------------------------------------- tokenizer
@pytest.mark.parametrize("a,b", [("packages", "package"), ("operating", "operate"), ("rates", "rated"),
                                 ("voltages", "voltage"), ("addresses", "address"), ("pulling", "pull"),
                                 ("capacitors", "capacitor"), ("frequencies", "frequency")])
def test_stem_folds_inflections_symmetrically(a, b):
    assert stem(a) == stem(b)


@pytest.mark.parametrize("tok", ["spi1", "gpioa_moder", "0x40", "i2c", "vdd", "max", "bus", "status", "2out"])
def test_stem_leaves_identifiers_and_short_words(tok):
    assert stem(tok) == tok


def test_vocab_has_word_matches_other_inflection_but_has_does_not():
    v = Vocab(tokenize("Package options: SOT-23, offered in tape and reel"))
    assert v.has_word("packages") and not v.has("packages")
    assert v.has_word("offer")
    assert not v.has_word("capacitor")


@pytest.mark.parametrize("text", ["I 2 C interface", "I2C interface", "I²C interface"])
def test_split_i2c_is_one_token(text):
    assert "i2c" in tokenize(text)


@pytest.mark.parametrize("a,b", [("10 µA", "10 μA"), ("1 kΩ", "1 kΩ"), ("−0.3 V", "-0.3 V"), ("–40 °C", "-40 °C")])
def test_unicode_variants_tokenize_alike(a, b):
    assert tokenize(a) == tokenize(b)


# --------------------------------------------------------------------------- question / passage kinds
@pytest.mark.parametrize("q,kind", [
    ("What does pin 7 of the NX32F401 do?", "pin"),
    ("Which pin is EN on the NX16L0 5-pin SOT-23 package?", "pin"),
    ("What is the RST pin of the NX32F401 used for?", "pin"),
    ("On the NX16L0 in the 8-pin SOIC package, which pin number is 2OUT?", "pin"),
    ("What is the typical quiescent current of the NX16L0?", "param"),
    ("What is the absolute maximum supply voltage of the NX32F401?", "param"),
    ("What is the maximum current on any pin of the NX32F401?", "param"),
    ("What formula gives the output frequency of the NX555?", ""),
    ("Does the NX32F401 have a CAN controller?", ""),
])
def test_question_kind(q, kind):
    from core.retrieve import question_kind
    assert question_kind(q) == kind


def _chunk(text, type_="table", section="", page=5):
    return {"text": text, "type": type_, "section": section, "page_start": page}


def test_chunk_kinds():
    from core.retrieve import chunk_kind
    pin = _chunk("[NX1] Table: Pin Functions\n| PIN NAME | PIN NO. | TYPE | DESCRIPTION |\n|---|---|---|---|\n| EN | 3 | I | Enable |")
    toc = _chunk("[NX1] Section: Contents\nPinout ........ 3\nPin Definitions ......... 3\nMemory ....... 4\n"
                 "Electrical ........ 9", "prose")
    dotted_values = _chunk("[NX1] Table: Maximum Ratings\n| Storage temperature | ........ -55 °C to +150 °C |\n"
                           "| Supply voltage | ........ -1.0 V to +4.5 V |\n| Input voltage | ......... -1.0 V to +4.5 V |")
    spec = _chunk("[NX1] Table: Electrical Characteristics\n| Parameter | Min | Typ | Max | Unit |\n|---|---|---|---|---|")
    feat = _chunk("[NX1] Section: 1 Features\nMaximum data rate 2 Mbps", "prose", "1 Features", 1)
    late = _chunk("[NX1] Section: 7.3 Feature Description\nThe enable input ...", "prose", "7.3 Feature Description", 12)
    packing = _chunk("[NX1] Table: Packing\n| Device | Package Type | Package Drawing | Pins | SPQ | Reel Width |")
    assert [chunk_kind(c) for c in (pin, toc, dotted_values, spec, feat, late, packing)] == [
        "pin", "toc", "table", "table", "summary", "prose", "table"]


# --------------------------------------------------------------------------- ranking on a temp store
def _add(title, chunks, parts=None):
    doc_id = store.add_doc(filename=f"{title}.pdf", path=f"{title}.pdf", title=title, parts=parts or [title],
                           pages=20, sha256=hashlib.sha256(title.encode()).hexdigest(), parser="test",
                           n_tables=0, n_chunks=len(chunks))
    for page, section, text in chunks:
        store.add_chunk(doc_id, page, page, section, "table" if "\n|" in text else "prose", text, [], ["stale"])
    store.commit()
    return doc_id


NX_PIN = ("[NX7A20] Table: Pin Functions\nSection: 4 Pin Configuration and Functions\n"
          "| PIN NAME | PIN NO. | I/O | DESCRIPTION |\n|---|---|---|---|\n"
          "| IN | 1 | I | Input supply |\n| GND | 2 | - | Ground |\n| EN | 3 | I | Enable input. Drive high to turn on |\n"
          "| NC | 4 | - | No internal connection |\n| OUT | 5 | O | Regulated output |")
NX_PROSE = [f"[NX7A20] Section: 8.{n} Enable pin\nThe EN pin turns the regulator on and off; pin EN note {n}. "
            f"Pin EN must not float; the pin EN threshold is in the table." for n in range(1, 7)]
NX_ABS = ("[NX7A20] Table: Table 1. Absolute maximum ratings\nSection: 6 Maximum ratings\n"
          "| Symbol | Parameter | Value | Unit |\n|---|---|---|---|\n| VIN | DC input voltage | 15 | V |")
NX_EC = [f"[NX7A20] Table: Table {n}. Electrical characteristics of NX7A20-{n}\nSection: 7 Electrical characteristics\n"
         "| Symbol | Parameter | Min | Typ | Max | Unit |\n|---|---|---|---|---|---|\n"
         f"| VIN | Operating input voltage | - | - | 15 | V |\n| VOUT | Output voltage | {n}.2 | {n}.25 | {n}.3 | V |"
         for n in range(2, 8)]
NX_TOC = ("[NX7A20] Section: Table of Contents\nPin Configuration and Functions ........ 4\n"
          "Enable pin description ......... 8\nEnable pin threshold ....... 9\nPin EN usage ........ 10")


@pytest.fixture
def nx(temp_db):
    return _add("NX7A20", [(4, "4 Pin Configuration and Functions", NX_PIN), (6, "6 Maximum ratings", NX_ABS),
                           (2, "Table of Contents", NX_TOC),
                           *[(8, "8 Enable pin", t) for t in NX_PROSE],
                           *[(7 + i, "7 Electrical characteristics", t) for i, t in enumerate(NX_EC)]])


def _ret(q):
    from core.retrieve import retrieve
    return retrieve(q, mode="bm25")


def test_index_retokenizes_stale_tokens(nx):
    from core.index import get_index
    idx = get_index()
    assert all(c["tokens"] != ["stale"] for c in idx.chunks)
    assert any("i2c" in v or "en" in v for v in idx.chunk_vocab)


def test_pin_question_ranks_the_pin_table_first(nx):
    r = _ret("Which pin is EN on the NX7A20 and what is pin 4?")
    assert r["gate"]["ok"] and r["chunks"][0]["page_start"] == 4


def test_pin_table_boost_is_what_lifts_it(nx, monkeypatch):
    monkeypatch.setattr(config, "PIN_TABLE_BOOST", 0.0)
    monkeypatch.setattr(config, "SECTION_BOOST", 0.0)
    r = _ret("Which pin is EN on the NX7A20 and what is pin 4?")
    assert r["chunks"][0]["page_start"] != 4


def test_absolute_maximum_question_finds_the_ratings_table(nx):
    r = _ret("What is the absolute maximum DC input voltage of the NX7A20?")
    assert r["gate"]["ok"] and 6 in [c["page_start"] for c in r["chunks"][:2]]


def test_toc_penalty_keeps_a_toc_chunk_from_first_place(nx, monkeypatch):
    monkeypatch.setattr(config, "TOC_PENALTY", 0.01)
    r = _ret("Where is the enable pin description of the NX7A20?")
    assert r["chunks"][0]["page_start"] != 2


def test_plural_question_term_passes_the_gates(nx):
    r = _ret("Which packages and pin functions does the NX7A20 have?")
    assert r["gate"]["stage"] != "evidence"


# --------------------------------------------------------------------------- part resolution
def test_title_exact_datasheet_wins_over_a_sibling_that_lists_the_name(temp_db):
    from core.retrieve import doc_hits
    a = _add("NXC32", [(1, "1 Features", "[NXC32] Section: 1 Features\nNXC32 dual-core MCU")])
    _add("NXC32-C3", [(1, "1 Features", "[NXC32-C3] Section: 1 Features\nNXC32-C3 single-core MCU")],
         parts=["NXC32-C3", "NXC32"])
    assert doc_hits("NXC32", store.list_docs()) == {a}


def test_name_listed_by_two_datasheets_without_a_title_match_keeps_both(temp_db):
    from core.retrieve import doc_hits
    a = _add("NXF100", [(1, "", "[NXF100] Section: x\ntext")], parts=["NXF100", "NXF101"])
    b = _add("NXF200", [(1, "", "[NXF200] Section: x\ntext")], parts=["NXF200", "NXF101"])
    assert doc_hits("NXF101", store.list_docs()) == {a, b}


class _FakeIdx:
    chunk_kinds = ["summary", "prose"]
    chunk_heads = [set(), set()]
    head_idf: dict = {}
    chunks = [{"text": "", "type": "prose"}, {"text": "", "type": "prose"}]


def test_feature_list_bonus_only_for_questions_without_a_named_pin_or_register():
    from core.retrieve import _selection_bonus
    fused = {0: 0.03, 1: 0.03}
    assert _selection_bonus(_FakeIdx, fused, ["data", "rate"], "param") == {0: config.SUMMARY_BOOST}
    assert _selection_bonus(_FakeIdx, fused, ["oc1m", "bits"], "", named=True) == {}
    assert _selection_bonus(_FakeIdx, fused, ["enable"], "pin") == {}
