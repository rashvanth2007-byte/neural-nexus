"""Round 2 (agent B): what the model sees (table presentation, rows read with column names), the second look at a
'not stated' reply that quoted a real row, and the invalid-JSON retry. All parts are synthetic; no Ollama needed."""
import pytest

from core import generate
from core.verify import quote_in

EC_TEXT = ("[QV7720] Table: Table 6. Electrical characteristics\nSection: 6.5 Recommended Operating Conditions\n"
           "| - | - | - | MIN | NOM | MAX | UNIT |\n|---|---|---|---|---|---|---|\n"
           "| VCC | Supply voltage | VCC = 3.3 V | 3 | 3.3 | 3.6 | V |\n"
           "| VCC | - | VCC = 5 V | 4.5 | 5 | 5.5 | V |\n"
           "| TA | Operating free-air temperature | QV7720C | 0 | - | 70 | °C |\n"
           "| TA | - | QV7720I | -40 | - | 85 | °C |\n"
           "| VIL | Low-level input voltage | - | - | - | 0.8 | V |")
MERGED_TEXT = ("[QV7720] Table: Table 3. Absolute maximum ratings\nSection: 6.1 Absolute Maximum Ratings\n"
               "| Symbol | Parameter | Parameter | Value | Unit |\n|---|---|---|---|---|\n"
               "| IO | Peak output current (each channel) | Peak output current (each channel) | 3 | A |\n"
               "| VS | Supply voltage | Supply voltage | 2.5 | V |\n"
               "| - | Contents . . . . . . . . . . . . 5 | - | - | - |")
PIN_TEXT = ("[QV7720] Table: Pin functions\nSection: 5 Pin Configuration and Functions\n"
            "| PIN NAME | PIN SOT-23-5 | PIN DFN-6 | TYPE | DESCRIPTION |\n|---|---|---|---|---|\n"
            "| VIN | 1 | 6 | P | Supply input |\n"
            "| GND | 2 | 3 | G | Ground |\n"
            "| EN | 3 | 4 | I | Enable input. Drive high to turn the regulator on. |\n"
            "| VOUT | 5 | 1 | O | Regulated output |")
PROSE_TEXT = ("[QV7720] Section: 1 Features\nFixed output voltages: 1.2 V, 1.8 V and 3.3 V\n"
              "Input voltage range: 2.5 V to 5.5 V")


def _chunk(cid, typ, text, page=4):
    return {"chunk_id": cid, "doc_id": 7, "type": typ, "text": text, "page_start": page, "page_end": page,
            "section": "", "doc_title": "QV7720", "doc_path": "QV7720.pdf", "rank": cid, "bbox_json": None,
            "table_id": None}


# --------------------------------------------------------------------------- presentation
def test_continuation_rows_get_their_parameter_name():
    shown = generate.present([_chunk(1, "table", EC_TEXT)])[0]["text"]
    assert "| TA | Operating free-air temperature | QV7720I | -40 | - | 85 | °C |" in shown
    assert "| VCC | Supply voltage | VCC = 5 V | 4.5 | 5 | 5.5 | V |" in shown
    # a new parameter (other symbol) is never filled from the row above
    assert "| VIL | Low-level input voltage | - | - | - | 0.8 | V |" in shown


def test_presentation_keeps_the_original_chunk_untouched():
    c = _chunk(1, "table", EC_TEXT)
    generate.present([c])
    assert c["text"] == EC_TEXT


def test_repeated_merged_cells_are_shown_once_and_leaders_shortened():
    shown = generate.present([_chunk(1, "table", MERGED_TEXT)])[0]["text"]
    assert shown.count("Peak output current (each channel)") == 1
    assert "| IO | Peak output current (each channel) |  | 3 | A |" in shown
    assert ". . . ." not in shown and "Contents ... 5" in shown


def test_a_quote_of_the_presented_row_still_matches_the_stored_row():
    """Quotes copied from a de-duplicated row verify against the shown text and the stored row's cells."""
    shown = generate.present([_chunk(1, "table", MERGED_TEXT)])[0]["text"]
    quote = "IO | Peak output current (each channel) | 3 | A"
    assert quote_in(quote, shown) and quote_in(quote, MERGED_TEXT)


def test_pin_table_continuation_with_a_number_is_not_filled():
    text = ("[QV7720] Table: Pins\n| QV7720 Pin No. | QV7721 Pin No. | Symbol | Function |\n|---|---|---|---|\n"
            "| 1 | 1 | VDD | Supply |\n| - | 2 | NC | No connection |")
    shown = generate.present([_chunk(1, "table", text)])[0]["text"]
    assert "| - | 2 | NC | No connection |" in shown


# --------------------------------------------------------------------------- rows read with column names
def test_readings_name_the_columns_of_the_asked_row():
    shown = generate.present([_chunk(1, "table", EC_TEXT)])
    rows = generate.readings("What is the operating free-air temperature range of the QV7720I?", shown)
    assert rows and "QV7720I" in rows[0][2]
    assert "MIN: -40" in rows[0][2] and "MAX: 85" in rows[0][2]
    assert rows[0][1] == "| TA | Operating free-air temperature | QV7720I | -40 | - | 85 | °C |"


def test_readings_find_a_pin_by_number_and_by_name():
    shown = [_chunk(1, "table", PIN_TEXT)]
    by_no = generate.readings("What does pin 4 of the QV7720 DFN-6 do?", shown)
    assert by_no and by_no[0][2].startswith("PIN NAME: EN; PIN SOT-23-5: 3; PIN DFN-6: 4")
    by_name = generate.readings("Which pin of the QV7720 (SOT-23-5) is VOUT?", shown)
    assert by_name and "VOUT" in by_name[0][2]


def test_one_shared_word_is_not_a_match():
    shown = [_chunk(1, "table", "[QV7720] Table: Ordering\n| Field | Code | Meaning |\n|---|---|---|\n"
                                "| Pin count | C | 48 pins |")]
    assert generate.readings("How many GPIO pins does the QV7720 have?", shown) == []


def test_prompt_has_the_readings_block_after_the_context():
    shown = generate.present([_chunk(1, "table", EC_TEXT)])
    user = generate.build_messages("What is the maximum operating free-air temperature of the QV7720I?", shown)[1]["content"]
    ctx, rest = user.split("Rows that match the question", 1)
    assert "[C1]" in ctx and "Question:" in rest and "MAX: 85" in rest


def test_a_quote_of_a_reading_is_mapped_back_to_its_row():
    shown = generate.present([_chunk(1, "table", EC_TEXT)])
    rows = generate.readings("What is the operating free-air temperature range of the QV7720I?", shown)
    ev = generate._remap_quotes([{"chunk": 1, "quote": rows[0][2]}], rows, shown)
    assert ev[0]["quote"] == "TA | Operating free-air temperature | QV7720I | -40 | - | 85 | °C"
    assert quote_in(ev[0]["quote"], shown[0]["text"])


def test_schema_caps_quote_length_and_count():
    ev = generate.SCHEMA["properties"]["evidence"]
    assert ev["maxItems"] == 3 and ev["items"]["properties"]["quote"]["maxLength"] == generate.MAX_QUOTE_CHARS


def test_few_shot_examples_are_synthetic():
    assert "QV7720" in generate.SYSTEM and "NE555" not in generate.SYSTEM


# --------------------------------------------------------------------------- answer() control flow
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


def test_second_look_when_a_real_row_was_quoted_but_found_false(fake):
    row = "TA | Operating free-air temperature | QV7720I | -40 | - | 85 | °C"
    calls = fake([_chunk(1, "table", EC_TEXT)], [
        {"evidence": [{"chunk": 1, "quote": row}], "found": False, "answer": ""},
        {"evidence": [{"chunk": 1, "quote": row}], "found": True,
         "answer": "The QV7720I operating free-air temperature range is -40 °C to 85 °C."},
    ])
    r = generate.answer("What is the operating free-air temperature range of the QV7720I?")
    assert len(calls) == 2
    assert "You copied this text from the chunks" in calls[1][-1]["content"] and row in calls[1][-1]["content"]
    assert r["status"] == "verified", r.get("debug")


def test_second_look_after_a_failed_check_when_the_retry_quotes_a_real_row(fake):
    row = "TA | Operating free-air temperature | QV7720I | -40 | - | 85 | °C"
    calls = fake([_chunk(1, "table", EC_TEXT)], [
        {"evidence": [{"chunk": 1, "quote": "Thermal shutdown 150"}], "found": True,
         "answer": "The QV7720I operating free-air temperature range is up to 150 °C."},
        {"evidence": [{"chunk": 1, "quote": row}], "found": False, "answer": ""},
        {"evidence": [{"chunk": 1, "quote": row}], "found": True,
         "answer": "The QV7720I operating free-air temperature range is -40 °C to 85 °C."},
    ])
    r = generate.answer("What is the operating free-air temperature range of the QV7720I?")
    assert len(calls) == 3 and "You copied this text from the chunks" in calls[2][-1]["content"]
    assert r["status"] == "verified", r.get("debug")


def test_no_second_look_without_a_real_quote(fake):
    calls = fake([_chunk(1, "table", EC_TEXT)], [
        {"evidence": [{"chunk": 1, "quote": "Thermal shutdown temperature 150 °C"}], "found": False, "answer": ""},
    ])
    r = generate.answer("What is the thermal shutdown temperature of the QV7720?")
    assert r["status"] == "refused" and r["stage"] == "llm-not-found" and len(calls) == 1


def test_second_look_that_stays_not_found_refuses(fake):
    row = "VIL | Low-level input voltage | - | - | - | 0.8 | V"
    calls = fake([_chunk(1, "table", EC_TEXT)], [
        {"evidence": [{"chunk": 1, "quote": row}], "found": False, "answer": ""},
        {"evidence": [], "found": False, "answer": ""},
    ])
    r = generate.answer("What is the input hysteresis of the QV7720?")
    assert r["status"] == "refused" and r["stage"] == "llm-not-found" and len(calls) == 2


def test_invalid_json_retry_uses_a_changed_prompt_without_the_garbage(fake):
    row = "TA | Operating free-air temperature | QV7720I | -40 | - | 85 | °C"
    calls = fake([_chunk(1, "table", EC_TEXT)], [
        '{"evidence":[{"chunk":1,"quote":"TA | - | - | - | - | - | - | - | - | - |',
        {"evidence": [{"chunk": 1, "quote": row}], "found": True,
         "answer": "The QV7720I operating free-air temperature range is -40 °C to 85 °C."},
    ])
    r = generate.answer("What is the operating free-air temperature range of the QV7720I?")
    assert r["status"] == "verified", r.get("debug")
    retry = calls[1]
    assert len(retry) == 2                                   # system + user: the cut-off reply is not replayed
    assert "was cut off" in retry[1]["content"] and retry[1]["content"].endswith("Output:")


def test_yes_no_no_answer_from_a_list(fake):
    calls = fake([_chunk(1, "prose", PROSE_TEXT, 1)], [
        {"evidence": [{"chunk": 1, "quote": "Fixed output voltages: 1.2 V, 1.8 V and 3.3 V"}], "found": True,
         "answer": "No. The fixed output voltages are 1.2 V, 1.8 V and 3.3 V."},
    ])
    r = generate.answer("Is a 3.0 V fixed output version of the QV7720 available?")
    assert len(calls) == 1
    assert r["status"] in ("verified", "refused")            # the verifier owns the yes/no evidence rule


def test_a_shortened_quote_of_a_reading_is_mapped_back():
    shown = generate.present([_chunk(1, "table", EC_TEXT)])
    rows = generate.readings("What is the operating free-air temperature range of the QV7720I?", shown)
    ev = generate._remap_quotes([{"chunk": 1, "quote": "Operating free-air temperature; QV7720I; MAX: 85; UNIT: °C"}],
                                rows, shown)
    assert ev[0]["quote"] == "TA | Operating free-air temperature | QV7720I | -40 | - | 85 | °C"


def test_value_question_answered_without_a_number_is_retried(fake):
    row = "TA | Operating free-air temperature | QV7720I | -40 | - | 85 | °C"
    calls = fake([_chunk(1, "table", EC_TEXT)], [
        {"evidence": [{"chunk": 1, "quote": row}], "found": True, "answer": "It is specified over the temperature range."},
        {"evidence": [{"chunk": 1, "quote": row}], "found": True, "answer": "The maximum is MAX 85 °C."},
    ])
    r = generate.answer("What is the maximum operating free-air temperature of the QV7720I?")
    assert len(calls) == 2 and "gives no number" in calls[1][-1]["content"]
    assert r["status"] == "verified", r.get("debug")


def test_no_value_guard_leaves_other_questions_alone():
    assert generate._no_value("Does the QV7720 have an enable pin?", "Yes, EN.") is None
    assert generate._no_value("How many channels does the QV7720 have?", "It has four channels.") is None
    assert generate._no_value("What does the EN pin of the QV7720 do?", "Enable input.") is None
    assert generate._no_value("What value of pull-up does the QV7720 need?", "A pull-up is required.") is not None


def test_an_answer_that_says_not_stated_is_a_refusal(fake):
    calls = fake([_chunk(1, "prose", PROSE_TEXT, 1)], [
        {"evidence": [], "found": True, "answer": "The shutdown temperature is not specified in the provided context."},
    ])
    r = generate.answer("What is the thermal shutdown temperature of the QV7720?")
    assert r["status"] == "refused" and r["stage"] == "llm-not-found" and len(calls) == 1


def test_chunk_numbers_are_removed_from_the_answer(fake):
    row = "TA | Operating free-air temperature | QV7720I | -40 | - | 85 | °C"
    fake([_chunk(1, "table", EC_TEXT)], [
        {"evidence": [{"chunk": 1, "quote": row}], "found": True,
         "answer": "The QV7720I operating free-air temperature range is -40 °C to 85 °C (C1)."}])
    r = generate.answer("What is the operating free-air temperature range of the QV7720I?")
    assert "(C1)" not in r["answer"] and r["answer"].endswith("85 °C.")


def test_yes_that_says_not_is_a_failed_check():
    assert generate._self_contradiction("Yes, the QV7720 does not have a PGA.") is not None
    assert generate._self_contradiction("Yes, the QV7720 can't do it.") is not None
    assert generate._self_contradiction("No, the QV7720 does not have a PGA.") is None
    assert generate._self_contradiction("Yes, the QV7720 has an enable pin. It is not 5 V tolerant.") is None



def test_formula_question_needs_an_equation():
    q = "What is the output voltage formula for the adjustable LD1117?"
    assert generate._no_value(q, "The adjustable LD1117 is pin to pin compatible with the other standard.")["ok"] is False
    assert generate._no_value(q, "VOUT = 1.25 V x (1 + R2/R1).") is None
    assert generate._no_value(q, "VOUT is 1.25 * (1 + R2/R1).") is None
    assert generate._no_value("What is the typical supply current?", "It is 5 mA.") is None


def test_pin_number_must_come_from_the_asked_pins_row():
    from core import verify as V
    chunks = [{"chunk_id": 1, "doc_id": 1, "type": "table", "page_start": 8, "page_end": 8, "doc_title": "QV7720",
               "section": "Pin Functions", "text": "[QV7720] Table: Pin Functions\n| PIN NAME | PIN NO. | TYPE |\n"
               "|---|---|---|\n| 1OUT | 1 | Output |\n| 2OUT | 7 | Output |"}]
    q = "Which pin number is 2OUT on the QV7720?"
    bad = V.verify(q, "Pin 1 is 2OUT.", [{"chunk": 1, "quote": "1OUT | 1 | Output"}], chunks)
    good = V.verify(q, "2OUT is pin 7.", [{"chunk": 1, "quote": "2OUT | 7 | Output"}], chunks)
    assert not bad["ok"] and good["ok"], (bad["issues"], good["issues"])


def _vchunk(text, typ="table", doc=1, cid=1):
    return {"chunk_id": cid, "doc_id": doc, "type": typ, "page_start": 3, "page_end": 3, "doc_title": "QV7720",
            "section": "", "text": text}


def test_a_package_named_elsewhere_in_the_part_text_is_enough():
    from core import verify as V
    chunks = [_vchunk("[QV7720] Table: Pin Functions\n| NAME | PIN | TYPE | DESCRIPTION |\n|---|---|---|---|\n| VDD | 5 | P | Supply Voltage |\n| GND | 3 | G | Ground |"),
              _vchunk("[QV7720] Section: Description\nThe QV7720 comes in a 6-pin PWSON package.", "prose", cid=2)]
    v = V.verify("Which pin of the QV7720 (6-pin PWSON) is VDD?", "VDD is pin 5.",
                 [{"chunk": 1, "quote": "VDD | 5 | P | Supply Voltage"}], chunks)
    assert v["ok"], v["issues"]


def test_this_refers_to_the_sentence_before():
    from core import verify as V
    chunks = [_vchunk("[QV7720] Section: Power\nThe VDD_SDIO pin is powered by an internal 1.8 V LDO. "
                      "The maximum current this LDO can offer is 40 mA.", "prose")]
    v = V.verify("What is the maximum current the QV7720 LDO can supply on VDD_SDIO?",
                 "The LDO can supply at most 40 mA on VDD_SDIO.",
                 [{"chunk": 1, "quote": "The maximum current this LDO can offer is 40 mA."}], chunks)
    assert v["ok"], v["issues"]


def test_a_near_verbatim_copy_of_a_sentence_is_read_as_that_sentence():
    from core import verify as V
    chunks = [_vchunk("[QV7720] Section: Ordering\nCode indicators: H = NiPdAu lead finish, U/N = matte tin, "
                      "R = tape & reel.", "prose")]
    v = V.verify("In the QV7720 ordering code, what does the 'U' code indicator mean?", "U means matte tin.",
                 [{"chunk": 1, "quote": "Code indicators: U/N = matte tin, R = tape & reel"}], chunks)
    assert v["ok"], v["issues"]


def test_every_max_column_of_a_speed_grade_table_counts():
    from core import verify as V
    chunks = [_vchunk("[QV7720] Table: AC characteristics\n| Symbol | Parameter | 40 MHz Min | 40 MHz Max | "
                      "104 MHz Min | 104 MHz Max | Units |\n|---|---|---|---|---|---|---|\n"
                      "| FCLK | Serial Clock Frequency | - | 40 | - | 104 | MHz |")]
    v = V.verify("What is the maximum serial clock frequency of the QV7720?", "The maximum is 104 MHz (FCLK).",
                 [{"chunk": 1, "quote": "FCLK | Serial Clock Frequency | - | 40 | - | 104 | MHz"}], chunks)
    assert v["ok"], v["issues"]


def test_lowercase_units_in_a_question_are_read_as_units():
    from core import verify as V
    assert V.question_units("delay at 4.5v, 50pf, 1khz?") == "delay at 4.5 V, 50 pF, 1 kHz?"
    assert V.question_units("UART1 at 115200 baud") == "UART1 at 115200 baud"


def test_a_limit_relative_to_the_asked_supply_is_not_its_value():
    from core import verify as V
    assert V._circular_issues("What is the absolute maximum supply voltage VDD of the QV7720?",
                              "The absolute maximum supply voltage VDD is VDD+0.3 V.")
    assert not V._circular_issues("What is the absolute maximum voltage on the input pins of the QV7720?",
                                  "The input pins may go to VDD+0.3 V.")
