"""Round 3 (agent A): the verifier names the right source row and the retry prompt ends with it; quote forms and
yes/no relaxations measured on train captures. Synthetic parts only; no Ollama needed."""
import pytest

from core import generate
from core.verify import verify

CR1 = ("[QV32T1] Table: QTIM_CR1 bit fields\nSection: 9.4.1 QTIM control register 1 (QTIM_CR1)\n"
       "| Bit | Field | Access | Description |\n|---|---|---|---|\n"
       "| 4 | DIR | rw | Direction. 0: counter used as upcounter; 1: counter used as downcounter |\n"
       "| 3 | OPM | rw | One-pulse mode. 1: counter stops counting at the next update event |\n"
       "| 0 | CEN | rw | Counter enable. 0: counter disabled; 1: counter enabled |")
OFFSET = "[QV32T1] Section: 9.4.7 QTIM capture/compare mode register 1 (QTIM_CCMR1)\nAddress offset: 0x18 Reset value: 0x0000"
MAP = ("[QV32T1] Table: Memory map\nSection: 2.3 Memory map\n| Bus | Boundary address | Peripheral |\n|---|---|---|\n"
       "| APB2 | 0x4001 0000 - 0x4001 03FF | QTIM |")
ABS_LIST = ("[QV1700] Table: Table on page 3\nSection: Absolute Maximum Ratings\n| VDD ... +6.5V |\n|---|\n"
            "| Storage Temperature ... -65°C to +150°C |\n| Maximum Junction Temperature ... 150°C |")


def _c(text, typ="table", cid=1):
    return {"chunk_id": cid, "doc_id": 3, "type": typ, "text": text, "page_start": 4, "page_end": 4, "section": "",
            "doc_title": "QV32T1", "doc_path": "QV32T1.pdf", "rank": cid, "bbox_json": None, "table_id": None}


def test_wrong_row_issue_names_the_row_to_use():
    v = verify("Which bit of QTIM_CR1 enables the counter?", "Bit 4 (DIR) enables the counter.",
               [{"chunk": 1, "quote": "4 | DIR | rw | Direction. 0: counter used as upcounter; 1: counter used as downcounter"}],
               [_c(CR1)])
    assert not v["ok"] and any("CEN" in r for r in v["use_rows"]), v


def test_subject_issue_names_the_row_under_the_registers_heading():
    chunks = [_c(MAP), _c(OFFSET, "prose", 2)]
    q = "What is the address offset of the QTIM_CCMR1 register?"
    v = verify(q, "The address offset of QTIM_CCMR1 is 0x4001 0000.", [{"chunk": 1, "quote": "APB2 | 0x4001 0000 - 0x4001 03FF | QTIM"}],
               chunks)
    assert not v["ok"] and v["use_rows"] == ["Address offset: 0x18 Reset value: 0x0000"], v
    assert verify(q, "The address offset of QTIM_CCMR1 is 0x18.", [{"chunk": 2, "quote": "Address offset: 0x18 Reset value: 0x0000"}],
                  chunks)["ok"]


@pytest.fixture
def fake(monkeypatch):
    calls, script = [], []

    def setup(chunks, replies):
        script[:] = list(replies)
        monkeypatch.setattr(generate, "retrieve", lambda q, mode="hybrid": {
            "gate": {"ok": True, "reason": "ok", "stage": "passed"}, "chunks": chunks})
        monkeypatch.setattr(generate.llm, "health", lambda: {"ok": True, "llm": "fake"})
        monkeypatch.setattr(generate, "citation", lambda c, q: {"page": c["page_start"], "quote": q})

        def chat_json(messages, schema, model=None):
            calls.append([dict(m) for m in messages])
            r = script.pop(0)
            return (None, {"raw": r}) if isinstance(r, str) else (r, {"output_tokens": 10})
        monkeypatch.setattr(generate.llm, "chat_json", chat_json)
        return calls
    return setup


def test_retry_prompt_ends_with_the_row_to_answer_from(fake):
    calls = fake([_c(CR1)], [
        {"evidence": [{"chunk": 1, "quote": "4 | DIR | rw | Direction. 0: counter used as upcounter; 1: counter used as downcounter"}],
         "found": True, "answer": "Bit 4 (DIR) enables the counter."},
        {"evidence": [{"chunk": 1, "quote": "0 | CEN | rw | Counter enable. 0: counter disabled; 1: counter enabled"}],
         "found": True, "answer": "Bit 0 (CEN) enables the counter."},
    ])
    r = generate.answer("Which bit of QTIM_CR1 enables the counter?")
    last = calls[1][-1]["content"]
    assert "Answer from this text" in last and last.rstrip().endswith('counter enabled |"')
    assert r["status"] == "verified", r.get("debug")


# --------------------------------------------------------------------------- quote forms
def test_quote_with_dot_leaders_matches_verbatim():
    v = verify("What is the absolute maximum VDD of the QV1700?", "The absolute maximum VDD is +6.5 V.",
               [{"chunk": 1, "quote": "VDD ... +6.5V"}], [_c(ABS_LIST)])
    assert v["ok"], v["issues"]


def test_quote_joining_several_list_rows_is_split_into_rows():
    q = "What is the absolute maximum VDD of the QV1700?"
    ev = [{"chunk": 1, "quote": "Storage Temperature ... -65°C to +150°C | VDD ... +6.5V"}]
    assert verify(q, "The absolute maximum VDD is +6.5 V.", ev, [_c(ABS_LIST)])["ok"]
    assert not verify(q, "The absolute maximum VDD is +7.0 V.", ev, [_c(ABS_LIST)])["ok"]


def test_trailing_unit_cell_the_row_lacks_is_tolerated():
    text = ("[QV595] Table: Timing requirements\nSection: 6.6 Timing\n| Parameter | VCC | MIN | MAX | UNIT |\n|---|---|---|---|---|\n"
            "| - | 2 V | 6 | 5 | MHz |\n| fclock Clock frequency | 4.5 V | 31 | 25 | - |")
    v = verify("What is the maximum clock frequency fclock of the QV595?", "The maximum fclock is 25 MHz.",
               [{"chunk": 1, "quote": "fclock Clock frequency | 4.5 V | 31 | 25 | - | MHz"}], [_c(text)])
    assert v["valid_quotes"], v


# --------------------------------------------------------------------------- binding relaxations
def test_package_alias_in_parentheses_binds():
    text = ("[QV7A20] Table: Pin functions\nSection: Pin Functions: X2SON, SOT-23\n| PIN NAME | PIN X2SON | PIN SOT-23 | I/O |\n"
            "|---|---|---|---|\n| EN | 3 | 3 | I |")
    v = verify("Which pin is EN on the QV7A20 5-pin SOT-23 (DBV) package?", "EN is pin 3 in the SOT-23 (DBV) package.",
               [{"chunk": 1, "quote": "EN | 3 | 3 | I"}], [_c(text)])
    assert v["ok"], v["issues"]


def test_range_condition_symbol_is_not_the_subject():
    text = ("[QV3X] Table: Timing\nSection: 2.2 Timing specification\n| Parameter | Symbol | Conditions | Typ | Max | Unit |\n"
            "|---|---|---|---|---|---|\n| Measurement duration | tMEAS,h | High repeatability | 12.5 | 15 | ms |")
    v = verify("What is the maximum measurement duration of the QV3X at high repeatability for VDD between 2.4 V and 5.5 V?",
               "The maximum measurement duration at high repeatability is 15 ms.",
               [{"chunk": 1, "quote": "Measurement duration | tMEAS,h | High repeatability | 12.5 | 15 | ms"}], [_c(text)])
    assert v["ok"], v["issues"]


def test_trailing_device_class_word_is_not_the_subject_but_a_function_word_is():
    text = ("[QV4921] Table: AC characteristics\nSection: 1.0 Electrical characteristics\n| Parameter | Sym | Min | Max | Units |\n"
            "|---|---|---|---|---|\n| Clock frequency | FCLK | - | 20 | MHz |")
    ev = [{"chunk": 1, "quote": "Clock frequency | FCLK | - | 20 | MHz"}]
    assert verify("max clock for qv4921 dac?", "The maximum clock frequency is 20 MHz.", ev, [_c(text)])["ok"]
    assert not verify("max spi clock for the qv4921 dac?", "The maximum clock frequency is 20 MHz.", ev, [_c(text)])["ok"]


# --------------------------------------------------------------------------- yes / no
def test_need_and_require_are_the_same_predicate():
    text = ("[QV9808] Section: 5.2.3 ALERT OUTPUT CONFIGURATION\nThe external diodes are required when inductive loads are "
            "driven; Schottky diodes would be preferred.")
    v = verify("Does the QV9808 need external diodes with inductive loads, and which type is recommended?",
               "Yes, external diodes are required when inductive loads are driven; Schottky diodes are preferred.",
               [{"chunk": 1, "quote": "The external diodes are required when inductive loads are driven; Schottky diodes would be preferred."}],
               [_c(text, "prose")])
    assert v["ok"], v["issues"]


def test_bare_no_is_enough_when_the_datasheet_says_nothing_more():
    deny = "[QV712] Section: DESCRIPTION\nThe device is not intended for automotive applications."
    assert verify("Is the QV712 intended for automotive applications?", "No, the QV712 is not intended for automotive applications.",
                  [{"chunk": 1, "quote": "The device is not intended for automotive applications."}], [_c(deny, "prose")])["ok"]
    more = "[QV3X] Section: 3.4 ADDR pin\nThe ADDR pin must not be left floating; connect it to logic high or low."
    assert not verify("Can the ADDR pin of the QV3X be left floating?", "No, the ADDR pin cannot be left floating.",
                      [{"chunk": 1, "quote": "The ADDR pin must not be left floating; connect it to logic high or low."}],
                      [_c(more, "prose")])["ok"]
