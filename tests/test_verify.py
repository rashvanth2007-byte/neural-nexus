"""Verifier policy (core/verify.py):
values are checked against the quoted row/sentence (+ its table header/caption/section), numbers keep their
sign and unit, question numbers are not free (except in a denial "not 5 V"), identifiers match whole words,
rows about other pins are ignored, subjects (SPI, I2C, registers...) must be mentioned by the value's row, and
yes/no answers are polarity-checked against the pin's row with legend codes expanded.
"""
import pytest

from core.verify import identifiers, quote_in, strip_page_refs, verify


def _tbl(part, caption, section, header, rows, doc_id=1):
    hdr = "| " + " | ".join(header) + " |"
    sep = "|" + "---|" * len(header)
    body = "\n".join("| " + " | ".join(r) + " |" for r in rows)
    return {"type": "table", "doc_id": doc_id,
            "text": f"[{part}] Table: {caption}\nSection: {section}\n{hdr}\n{sep}\n{body}"}


def _prose(part, section, text, doc_id=1):
    return {"type": "prose", "doc_id": doc_id, "text": f"[{part}] Section: {section}\n{text}"}


PIN_HDR = ["LQFP48 pin", "Pin name", "Pin type", "I/O structure", "Notes", "Alternate functions"]
PIN_CHUNK = _tbl("NX32F401", "Table 8. NX32F401 pin definitions (LQFP48)", "4 Pinouts and pin description", PIN_HDR, [
    ["14", "PA4", "I/O", "TTa", "-", "SPI1_NSS, SPI3_NSS, USART2_CK, ADC1_IN4"],
    ["15", "PA5", "I/O", "TTa", "-", "SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5"],
    ["16", "PA6", "I/O", "TTa", "-", "SPI1_MISO, TIM1_BKIN, TIM3_CH1, ADC1_IN6"],
])
PA15_ONLY_CHUNK = _tbl("NX32F401", "Table 8. NX32F401 pin definitions (LQFP48)", "4 Pinouts and pin description",
                       PIN_HDR, [["38", "PA15", "I/O", "FT", "(2)", "JTDI, SPI3_NSS"]])
PIN_MIXED_CHUNK = _tbl("NX32F401", "Table 8. NX32F401 pin definitions (LQFP48)", "4 Pinouts and pin description",
                       PIN_HDR, [["38", "PA15", "I/O", "FT", "(2)", "JTDI, SPI3_NSS"],
                                 ["15", "PA5", "I/O", "TTa", "-", "SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5"]])
LEGEND_CHUNK = _prose("NX32F401", "4 Pinouts and pin description",
                      "Table 8 lists the pin definitions for the LQFP48 package. Legend: S = supply pin, I = input only, "
                      "I/O = input/output pin. I/O structure: FT = 5 V tolerant I/O; TTa = 3.3 V tolerant I/O directly "
                      "connected to ADC; TC = standard 3.3 V I/O; B = dedicated BOOT0 pin.")
CURRENT_CHUNK = _tbl("NX32F401", "Table 12. Current characteristics", "6.2 Absolute maximum ratings",
                     ["Symbol", "Ratings", "Max", "Unit"], [
                         ["IIO", "Output current sunk by any I/O and control pin", "25", "mA"],
                         ["IIO", "Output current sourced by any I/O and control pin", "-25", "mA"]])
VDD_CHUNK = _tbl("NX32F401", "Table 11. Voltage characteristics", "6.2 Absolute maximum ratings",
                 ["Symbol", "Ratings", "Min", "Max", "Unit"],
                 [["VDD - VSS", "External main supply voltage", "-0.3", "4.0", "V"]])
SPI_CHUNK = _tbl("NXS280", "Table 1: Electrical parameter specification", "2 Specification",
                 ["Parameter", "Symbol", "Condition", "Min", "Typ", "Max", "Unit"],
                 [["SPI clock frequency", "fSPI", "-", "-", "-", "10", "MHz"]], doc_id=3)
# NX16L0 (doc 2) has no SPI clock spec: the Q31 traps
NX16_SYSCLK_CHUNK = _tbl("NX16L0", "Table 10. General operating conditions", "6 Electrical characteristics",
                         ["Symbol", "Parameter", "Min", "Max", "Unit"],
                         [["fSYSCLK", "System clock frequency", "0", "16", "MHz"],
                          ["VDD", "Standard operating voltage", "1.65", "3.6", "V"]], doc_id=2)
NX16_PIN_CHUNK = _tbl("NX16L0", "Table 4. NX16L0 pin definitions (TSSOP20)", "3 Pin description",
                      ["Pin", "Pin name", "Type", "I/O structure", "Alternate functions"],
                      [["11", "PA5", "I/O", "FT", "SPI1_SCK, LPTIM_IN1, ADC_IN5"],
                       ["16", "VDD", "S", "-", "-"]], doc_id=2)


def _ev(quote, chunk=1):
    return [{"chunk": chunk, "quote": quote}]


# --------------------------------------------------------------------------- quote_in
def test_quote_in_tolerates_pipes_whitespace_case():
    text = CURRENT_CHUNK["text"]
    assert quote_in("IIO | Output current sunk by any I/O and control pin | 25 | mA", text)
    assert quote_in("| IIO | Output current sunk by any I/O and control pin | 25 | mA |", text)
    assert quote_in("iio   output current SUNK by any i/o and control pin 25 ma", text)
    assert quote_in("Output current sunk by any I/O and control pin | 25 | mA.", text)


def test_quote_in_unicode_and_ellipsis():
    assert quote_in("VDD − VSS | External main supply voltage | −0.3 | 4.0 | V", VDD_CHUNK["text"])
    assert quote_in("IIO | Output current sunk ... 25 | mA", CURRENT_CHUNK["text"])


def test_quote_in_rejects_paraphrase():
    text = CURRENT_CHUNK["text"]
    assert not quote_in("IIO maximum sink current is 25 mA", text)
    assert not quote_in("Output current sunk by any I/O pin | 30 | mA", text)


def test_quote_in_minimum_length_and_words():
    text = CURRENT_CHUNK["text"]
    assert not quote_in("", text)
    assert not quote_in("mA", text)
    assert not quote_in("25 | mA", text), "shorter than 8 characters"
    assert not quote_in("Ratings", text), "a single word is not evidence"
    assert quote_in("25 | mA |\n| IIO", text)


# --------------------------------------------------------------------------- verify: pass cases
def test_verify_passes_grounded_answer():
    quote = "15 | PA5 | I/O | TTa | - | SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5"
    v = verify("What are the alternate functions of pin PA5 on the NX32F401?",
               "PA5 alternate functions: SPI1_SCK, TIM2_CH1_ETR and ADC1_IN5.", _ev(quote), [PIN_CHUNK])
    assert v["ok"], v
    assert v["valid_quotes"] == [{"chunk_index": 0, "quote": quote}]
    assert {"checked", "notes", "issues", "unsupported", "cited_chunks"} <= set(v)
    assert all(c["ok"] for c in v["checked"])
    assert {c["value"] for c in v["checked"] if c["kind"] == "name"} >= {"SPI1_SCK", "TIM2_CH1_ETR", "ADC1_IN5"}


def test_verify_tolerates_wrong_chunk_number():
    v = verify("Which LQFP48 pin is PA5?", "PA5 is pin 15.", _ev("15 | PA5 | I/O | TTa"), [CURRENT_CHUNK, PIN_CHUNK])
    assert v["ok"], v
    assert v["cited_chunks"] == [1]


def test_verify_decimal_equivalence():
    v = verify("What is the absolute maximum VDD?", "The absolute maximum VDD is 4 V.",
               _ev("External main supply voltage | -0.3 | 4.0 | V"), [VDD_CHUNK])
    assert v["ok"], v


def test_verify_gpio_current_from_io_row_passes():
    """GPIO question answered from an 'I/O' row: GPIO is generic, any I/O pin row applies."""
    v = verify("What is the max current on GPIO pin PA5 of the NX32F401?",
               "PA5 can sink at most 25 mA (IIO, any I/O pin).",
               _ev("IIO | Output current sunk by any I/O and control pin | 25 | mA"), [CURRENT_CHUNK])
    assert v["ok"], v


def test_verify_spi_clock_from_spi_row_passes():
    v = verify("What is the maximum SPI clock frequency of the NXS280?", "The maximum SPI clock frequency is 10 MHz.",
               _ev("SPI clock frequency | fSPI | - | - | - | 10 | MHz"), [SPI_CHUNK])
    assert v["ok"], v


def test_verify_pin_question_with_mixed_rows_uses_own_row():
    v = verify("What are the alternate functions of PA15 on the NX32F401?", "PA15: JTDI and SPI3_NSS.",
               _ev("38 | PA15 | I/O | FT | (2) | JTDI, SPI3_NSS"), [PIN_MIXED_CHUNK])
    assert v["ok"], v


def test_verify_denial_may_repeat_question_number():
    v = verify("Is the absolute maximum VDD of the NX32F401 5 V?",
               "No, not 5 V; the absolute maximum VDD is 4.0 V.",
               _ev("VDD - VSS | External main supply voltage | -0.3 | 4.0 | V"), [VDD_CHUNK])
    assert v["ok"], v


# --------------------------------------------------------------------------- verify: value checks
def test_verify_no_evidence_fails():
    assert not verify("What is IIO?", "25 mA", [], [CURRENT_CHUNK])["ok"]
    # a sloppy copy of a real row is replaced by that row (and the citation shows the real row) ...
    v = verify("What is IIO?", "25 mA", _ev("IIO sink current is 25 mA"), [CURRENT_CHUNK])
    assert v["ok"] and v["located"], v
    assert "Output current sunk" in v["valid_quotes"][0]["quote"]
    # ... but a quote that resembles no row is not evidence
    v = verify("What is IIO?", "25 mA", _ev("the datasheet says the answer is 25 mA"), [CURRENT_CHUNK])
    assert not v["ok"], "a quote that resembles no row is not evidence"


def test_verify_blocks_number_not_in_cited_row():
    v = verify("What is the maximum output current sunk by any I/O pin on the NX32F401?",
               "Any I/O pin can sink at most 20 mA.",
               _ev("IIO | Output current sunk by any I/O and control pin | 25 | mA"), [CURRENT_CHUNK])
    assert not v["ok"]
    assert any(u.startswith("20") for u in v["unsupported"]), v["unsupported"]
    assert any(c["kind"] == "value" and not c["ok"] for c in v["checked"])


def test_verify_number_must_be_in_cited_not_other_chunk():
    # 16 exists in chunk 2 but the only valid quote is from chunk 1
    v = verify("What is the maximum output current sunk by any I/O pin?", "Any I/O pin can sink 16 mA.",
               _ev("IIO | Output current sunk by any I/O and control pin | 25 | mA"), [CURRENT_CHUNK, NX16_SYSCLK_CHUNK])
    assert not v["ok"]


def test_verify_value_from_neighbouring_row_not_quoted():
    """Values are checked against the quoted row only: -25 (sourced row) is not in the quoted 'sunk' row."""
    v = verify("What is the maximum output current sunk by any I/O pin?", "Any I/O pin can sink -25 mA.",
               _ev("IIO | Output current sunk by any I/O and control pin | 25 | mA"), [CURRENT_CHUNK])
    assert not v["ok"]


@pytest.mark.parametrize("bad", ["-120 mA", "25 A", "25 uA", "250 mA"])
def test_verify_blocks_wrong_value_or_unit(bad):
    v = verify("What is the maximum output current sunk by any I/O pin on the NX32F401?",
               f"Any I/O pin can sink at most {bad}.",
               _ev("IIO | Output current sunk by any I/O and control pin | 25 | mA"), [CURRENT_CHUNK])
    assert not v["ok"], f"{bad} must not verify against the 25 mA row"


def test_verify_sign_matters():
    v = verify("What is the minimum VDD rating?", "The minimum VDD rating is 0.3 V.",
               _ev("VDD - VSS | External main supply voltage | -0.3 | 4.0 | V"), [VDD_CHUNK])
    assert not v["ok"], "-0.3 is not 0.3"
    v = verify("What is the minimum VDD rating?", "The minimum VDD rating is -0.3 V.",
               _ev("VDD - VSS | External main supply voltage | -0.3 | 4.0 | V"), [VDD_CHUNK])
    assert v["ok"], v


def test_verify_numbers_from_question_not_allowed():
    """Policy change: a number repeated from the question must also be in the quoted evidence unit."""
    v = verify("Can NX32F401 VDD be 3.3 V?", "Yes, 3.3 V is below the 4.0 V absolute maximum of VDD.",
               _ev("VDD - VSS | External main supply voltage | -0.3 | 4.0 | V"), [VDD_CHUNK])
    assert v["ok"] is False
    assert any("3.3" in u for u in v["unsupported"]), v


def test_verify_rejects_spelled_out_numbers():
    v = verify("What is the maximum output current sunk by any I/O pin?", "Any I/O pin can sink twenty-five milliamps.",
               _ev("IIO | Output current sunk by any I/O and control pin | 25 | mA"), [CURRENT_CHUNK])
    assert not v["ok"]


def test_verify_blocks_invented_hex():
    v = verify("What is the base address of GPIOB?", "GPIOB is at 0x40020800.",
               _ev("15 | PA5 | I/O | TTa"), [PIN_CHUNK])
    assert not v["ok"]
    assert "0x40020800" in v["unsupported"]


# --------------------------------------------------------------------------- verify: names / pins
def test_verify_blocks_invented_register_name():
    v = verify("What are the alternate functions of PA5?", "PA5 alternate functions: SPI1_SCK and TIM5_CH9.",
               _ev("15 | PA5 | I/O | TTa | - | SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5"), [PIN_CHUNK])
    assert not v["ok"]
    assert "TIM5_CH9" in v["unsupported"]


def test_verify_blocks_invented_pin_name():
    v = verify("Which pin carries SPI1_SCK?", "SPI1_SCK is on PB3.",
               _ev("15 | PA5 | I/O | TTa | - | SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5"), [PIN_CHUNK])
    assert not v["ok"]
    assert "PB3" in v["unsupported"]


def test_verify_identifiers_match_whole_words():
    """'PA1' / 'TIM2_CH1' are NOT in the source just because 'PA15' / 'TIM2_CH1_ETR' are."""
    v = verify("Which pin has JTDI?", "JTDI is on PA1.",
               _ev("38 | PA15 | I/O | FT | (2) | JTDI, SPI3_NSS"), [PIN_MIXED_CHUNK])
    assert not v["ok"] and "PA1" in v["unsupported"]
    v = verify("What are the functions of PA5?", "PA5 provides SPI1_SCK and TIM2_CH1.",
               _ev("15 | PA5 | I/O | TTa | - | SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5"), [PIN_MIXED_CHUNK])
    assert not v["ok"] and "TIM2_CH1" in v["unsupported"]


def test_verify_blocks_answer_from_wrong_pin_row():
    """Near-miss: question about PA5, evidence row is PA15's. Must not verify."""
    v = verify("What are the alternate functions of PA5 on the NX32F401?",
               "PA5 alternate functions are JTDI and SPI3_NSS.",
               _ev("38 | PA15 | I/O | FT | (2) | JTDI, SPI3_NSS"), [PA15_ONLY_CHUNK])
    assert not v["ok"]
    assert any("PA15" in n for n in v["notes"]), v["notes"]
    v = verify("Which LQFP48 pin number is PA5 on the NX32F401?", "PA5 is pin 38.",
               _ev("38 | PA15 | I/O | FT | (2) | JTDI, SPI3_NSS"), [PIN_MIXED_CHUNK])
    assert not v["ok"]


# --------------------------------------------------------------------------- verify: subject binding (Q31 traps)
def test_verify_subject_binding_spi_vs_system_clock():
    v = verify("What is the maximum SPI clock frequency of the NX16L0?", "The maximum SPI clock frequency is 16 MHz.",
               _ev("fSYSCLK | System clock frequency | 0 | 16 | MHz"), [NX16_SYSCLK_CHUNK])
    assert not v["ok"]
    assert any("16" in u for u in v["unsupported"])
    assert any("SPI" in i for i in v["issues"]), v["issues"]


def test_verify_q31_spi_clock_from_pin_16_row():
    v = verify("What is the maximum SPI clock frequency of the NX16L0?", "The maximum SPI clock frequency is 16 MHz.",
               _ev("16 | VDD | S | - | -"), [NX16_PIN_CHUNK])
    assert not v["ok"], "pin number 16 is not a frequency"


def test_verify_q31_spi_clock_from_spi_pin_row():
    """The PA5 row mentions SPI1_SCK and 11/5 but carries no MHz value."""
    v = verify("What is the maximum SPI clock frequency of the NX16L0?", "The maximum SPI clock frequency is 11 MHz.",
               _ev("11 | PA5 | I/O | FT | SPI1_SCK, LPTIM_IN1, ADC_IN5"), [NX16_PIN_CHUNK])
    assert not v["ok"]


def test_verify_lowercase_interface_subject():
    v = verify("what is the max spi clock of the nx16l0?", "The max spi clock is 16 MHz.",
               _ev("fSYSCLK | System clock frequency | 0 | 16 | MHz"), [NX16_SYSCLK_CHUNK])
    assert not v["ok"]
    assert any("SPI" in i.upper() for i in v["issues"]), v["issues"]


def test_verify_yes_to_unsupported_value():
    v = verify("Is SPI 20 MHz?", "Yes, 20 MHz.", _ev("SPI clock frequency | fSPI | - | - | - | 10 | MHz"), [SPI_CHUNK])
    assert not v["ok"]


# --------------------------------------------------------------------------- verify: yes/no polarity (Q03 / Q09)
Q03 = "Is PA5 on the NX32F401 5 V tolerant?"
PA5_ROW = "15 | PA5 | I/O | TTa | - | SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5"
LEGEND_Q = "FT = 5 V tolerant I/O; TTa = 3.3 V tolerant I/O directly connected to ADC"


@pytest.mark.parametrize("ans", ["Yes, PA5 is 5 V tolerant.", "Yes, PA5 is TTa.", "Yes."])
def test_verify_q03_yes_is_wrong(ans):
    v = verify(Q03, ans, [{"chunk": 1, "quote": PA5_ROW}, {"chunk": 2, "quote": LEGEND_Q}], [PIN_CHUNK, LEGEND_CHUNK])
    assert not v["ok"], f"{ans!r}: PA5 is TTa (3.3 V tolerant), not 5 V tolerant"


def test_verify_q03_no_with_legend_passes():
    v = verify(Q03, "No, PA5 is TTa (3.3 V tolerant I/O).",
               [{"chunk": 1, "quote": PA5_ROW}, {"chunk": 2, "quote": LEGEND_Q}], [PIN_CHUNK, LEGEND_CHUNK])
    assert v["ok"], v
    assert any(c["kind"] == "polarity" and c["ok"] for c in v["checked"]), v["checked"]


def test_verify_q03_no_without_reason_fails():
    v = verify(Q03, "No.", [{"chunk": 1, "quote": PA5_ROW}], [PIN_CHUNK, LEGEND_CHUNK])
    assert not v["ok"], "'no' must be backed by what the datasheet does state"


def test_verify_ft_pin_yes_passes_and_no_fails():
    legend = _prose("NX16L0", "3 Pin description", "I/O structure: FT = 5 V tolerant I/O; RST = reset pin.", doc_id=2)
    q = "Is PA5 5 V tolerant on the NX16L0?"
    ev = [{"chunk": 1, "quote": "11 | PA5 | I/O | FT | SPI1_SCK, LPTIM_IN1, ADC_IN5"},
          {"chunk": 2, "quote": "FT = 5 V tolerant I/O"}]
    v = verify(q, "Yes, PA5 is FT (5 V tolerant I/O).", ev, [NX16_PIN_CHUNK, legend])
    assert v["ok"], v
    v = verify(q, "No, PA5 is FT.", ev, [NX16_PIN_CHUNK, legend])
    assert not v["ok"], "'no' contradicts the FT row"


# --------------------------------------------------------------------------- page references
@pytest.mark.parametrize("raw, want", [
    ("PA5 is pin 15 (page 2).", "PA5 is pin 15."),
    ("PA5 is pin 15 on page 2.", "PA5 is pin 15."),
    ("PA5 is pin 15 (p. 2)", "PA5 is pin 15"),
    ("Any I/O pin sinks 25 mA, see pg 5.", "Any I/O pin sinks 25 mA, see."),
])
def test_strip_page_refs(raw, want):
    assert strip_page_refs(raw) == want


def test_page_reference_number_is_not_verified_after_strip():
    q = "Which LQFP48 pin number is PA5 on the NX32F401?"
    ev = _ev("15 | PA5 | I/O | TTa")
    raw = "PA5 is LQFP48 pin 15 (page 7)."
    assert not verify(q, raw, ev, [PIN_CHUNK])["ok"], "unstripped page number 7 is not in the row"
    assert verify(q, strip_page_refs(raw), ev, [PIN_CHUNK])["ok"]


def test_identifiers_ignores_units_and_hex():
    ids = identifiers("PA5 sinks 25 mA at 3.6 V via SPI1_SCK; base 0x40020400, 84 MHz, MAX rating")
    assert ids == {"pa5", "spi1_sck"}


# --------------------------------------------------------------------------- verify: counts and pin-row citations
FEATURES_CHUNK = _prose("NX32F401", "1 Features",
                        "Up to 36 I/O ports with interrupt capability; up to 30 fast I/Os up to 42 MHz")
ORDERING_CHUNK = _tbl("NX32F401", "Table 90. Ordering information scheme", "8 Ordering information",
                      ["Item", "Code", "Value"], [["Pin count", "C", "48 pins"]])


def test_verify_count_must_come_from_a_row_that_names_what_is_counted():
    q = "How many GPIO pins does the NX32F401 have?"
    v = verify(q, "The NX32F401 has 48 GPIO pins.", _ev("Pin count | C | 48 pins"), [ORDERING_CHUNK, FEATURES_CHUNK])
    assert not v["ok"], "a package pin count is not a GPIO count"
    v = verify(q, "The NX32F401 has up to 36 GPIO pins.", _ev("Up to 36 I/O ports with interrupt capability", 2),
               [ORDERING_CHUNK, FEATURES_CHUNK])
    assert v["ok"], v


def test_verify_yes_no_cites_the_pin_row_next_to_the_legend():
    v = verify(Q03, "No, PA5 is TTa (3.3 V tolerant I/O).", _ev(LEGEND_Q, 2), [PIN_CHUNK, LEGEND_CHUNK])
    assert v["ok"], v
    quotes = [q["quote"] for q in v["valid_quotes"]]
    assert any("PA5" in q and "TTa" in q for q in quotes), quotes


def test_verify_rejected_yes_shows_the_model_the_pin_row():
    v = verify(Q03, "Yes, PA5 is 5 V tolerant.", _ev(LEGEND_Q, 2), [PIN_CHUNK, LEGEND_CHUNK])
    assert not v["ok"]
    assert any("PA5 row reads" in i and "TTa" in i for i in v["issues"]), v["issues"]


# --------------------------------------------------------------------------- verify: the row must match the question
CR1_CHUNK = _tbl("NX32F401", "Table 70. TIM1_CR1 bit fields", "13.4.1 TIM1 control register 1 (TIM1_CR1)",
                 ["Bits", "Name", "Access", "Description"], [
                     ["7", "ARPE", "rw", "Auto-reload preload enable. 0: TIM1_ARR is not buffered; 1: TIM1_ARR is buffered"],
                     ["4", "DIR", "rw", "Direction. 0: counter used as upcounter; 1: counter used as downcounter"],
                     ["3", "OPM", "rw", "One-pulse mode. 1: counter stops counting at the next update event (clearing the CEN bit)"],
                     ["0", "CEN", "rw", "Counter enable. 0: counter disabled; 1: counter enabled"]])
Q27 = "Which bit of TIM1_CR1 enables the counter?"


@pytest.mark.parametrize("ans, row", [
    ("DIR bit enables the counter.", "4 | DIR | rw | Direction. 0: counter used as upcounter; 1: counter used as downcounter"),
    ("The OPM bit enables the counter.",
     "3 | OPM | rw | One-pulse mode. 1: counter stops counting at the next update event (clearing the CEN bit)"),
    ("The CEN bit enables the counter.",
     "3 | OPM | rw | One-pulse mode. 1: counter stops counting at the next update event (clearing the CEN bit)"),
])
def test_verify_q27_answer_from_a_row_that_does_not_match_the_question_fails(ans, row):
    """Baseline phi4-mini hallucination: 'DIR bit enables the counter' passed because the DIR row is real."""
    v = verify(Q27, ans, _ev(row), [CR1_CHUNK])
    assert not v["ok"], v
    assert any("CEN | rw | Counter enable" in i for i in v["issues"]), v["issues"]


def test_verify_q27_cen_from_its_own_row_passes():
    v = verify(Q27, "The CEN bit (bit 0) enables the counter.",
               _ev("0 | CEN | rw | Counter enable. 0: counter disabled; 1: counter enabled"), [CR1_CHUNK])
    assert v["ok"], v


def test_verify_pull_up_question_not_answered_from_pull_down_row():
    chunk = _tbl("NX32F401", "Table 50. I/O static characteristics", "6.3.14 I/O port characteristics",
                 ["Symbol", "Parameter", "Conditions", "Min", "Typ", "Max", "Unit"], [
                     ["RPU", "Weak pull-up equivalent resistor", "VIN = VSS", "30", "40", "50", "kΩ"],
                     ["RPD", "Weak pull-down equivalent resistor", "VIN = VDD", "30", "40", "50", "kΩ"]])
    q = "What is the weak pull-up resistor value on NX32F401 I/O pins?"
    ans = "The weak pull-up resistor is 30 kΩ min, 40 kΩ typ, 50 kΩ max."
    assert not verify(q, ans, _ev("RPD | Weak pull-down equivalent resistor | VIN = VDD | 30 | 40 | 50 | kΩ"), [chunk])["ok"]
    assert verify(q, ans, _ev("RPU | Weak pull-up equivalent resistor | VIN = VSS | 30 | 40 | 50 | kΩ"), [chunk])["ok"]


def test_verify_sunk_question_not_answered_from_sourced_row():
    q = "What is the maximum output current sunk by any I/O pin on the NX32F401?"
    v = verify(q, "Any I/O pin can source -25 mA.",
               _ev("IIO | Output current sourced by any I/O and control pin | -25 | mA"), [CURRENT_CHUNK])
    assert not v["ok"], v
    v = verify(q, "Any I/O pin can sink at most 25 mA.",
               _ev("IIO | Output current sunk by any I/O and control pin | 25 | mA"), [CURRENT_CHUNK])
    assert v["ok"], v


def test_verify_row_choice_ties_are_allowed():
    """GPIO current on PA5: the sunk and sourced rows match the question equally; either is fine."""
    v = verify("What is the max current on GPIO pin PA5 of the NX32F401?", "PA5 can sink at most 25 mA (IIO).",
               _ev("IIO | Output current sunk by any I/O and control pin | 25 | mA"), [CURRENT_CHUNK])
    assert v["ok"], v


# --------------------------------------------------------------------------- verify: list cells are reported whole
def test_verify_incomplete_alternate_function_list_fails():
    """Baseline Q01 / Q06: phi4-mini dropped SPI1_SCK (TIM10_CH1) from the list and it was scored a hallucination."""
    q = "What are the alternate functions of pin PA5 on the NX32F401?"
    v = verify(q, "Alternate functions of pin PA5 include TIM2_CH1_ETR and ADC1_IN5.", _ev(PA5_ROW), [PIN_CHUNK])
    assert not v["ok"]
    assert any("omits SPI1_SCK" in i for i in v["issues"]), v["issues"]
    v = verify(q, "PA5: SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5.", _ev(PA5_ROW), [PIN_CHUNK])
    assert v["ok"], v


def test_verify_list_rule_exempts_questions_that_name_an_item():
    v = verify("Which pin of the NX32F401 has SPI1_SCK?", "SPI1_SCK is on PA5 (pin 15).", _ev(PA5_ROW), [PIN_CHUNK])
    assert v["ok"], v


# --------------------------------------------------------------------------- verify: 'yes' about a pin names the code
def test_verify_bare_yes_about_a_pin_must_name_the_deciding_code():
    """Baseline Q09: 'Yes, PA5 is 5 V tolerant.' was true but unauditable; the row's code (FT) must be stated."""
    legend = _prose("NX16L0", "3 Pin description", "I/O structure: FT = 5 V tolerant I/O; RST = reset pin.", doc_id=2)
    q = "Is PA5 5 V tolerant on the NX16L0?"
    ev = [{"chunk": 1, "quote": "11 | PA5 | I/O | FT | SPI1_SCK, LPTIM_IN1, ADC_IN5"},
          {"chunk": 2, "quote": "FT = 5 V tolerant I/O"}]
    v = verify(q, "Yes, PA5 is 5 V tolerant.", ev, [NX16_PIN_CHUNK, legend])
    assert not v["ok"]
    assert any("name the code" in i and "FT" in i for i in v["issues"]), v["issues"]
    assert verify(q, "Yes, PA5 is FT (5 V tolerant I/O).", ev, [NX16_PIN_CHUNK, legend])["ok"]


# --------------------------------------------------------------------------- focus lines (prompt aid, not a rule)
def test_focus_lines_pin_row_and_counts():
    from core.verify import focus_lines

    f = dict(focus_lines("What alternate functions does PA5 have on the NX32F401?", [LEGEND_CHUNK, PIN_CHUNK]))
    assert list(f)[0] == "PA5" and len(f["PA5"]) == 1 and f["PA5"][0].startswith("[C2] | LQFP48 pin")
    assert "| 15 | PA5 |" in f["PA5"][0]
    # the legend line for the row's code (TTa) is offered too, so 'TTa = 3.3 V tolerant' can be quoted
    assert any("TTa = 3.3 V tolerant" in ln for ln in f["the meaning of TTa"]), f
    f = dict(focus_lines("How many GPIO pins does the NX32F401 have?", [ORDERING_CHUNK, FEATURES_CHUNK, LEGEND_CHUNK]))
    lines = [ln for v in f.values() for ln in v]
    assert any("[C2] Up to 36 I/O ports" in ln for ln in lines), f
    assert not any("48 pins" in ln or "5 V tolerant" in ln for ln in lines), f


@pytest.mark.parametrize("text, quals, want", [
    ("Up to 36 I/O ports with interrupt capability;", ["gpio"], True),
    ("up to 30 fast I/Os up to 42 MHz", ["gpio"], True),
    ("1 x 12-bit, 2.4 MSPS ADC: up to 10 channels", ["adc", "channel"], True),
    ("Up to 6 timers: one 16-bit advanced-control timer (TIM1)", ["timer"], True),
    ("FT = 5 V tolerant I/O", ["gpio"], False),
    ("| 37 | PA14 | I/O | FT | (2) | JTCK-SWCLK |", ["gpio"], False),
    ("| Pin count | C | 48 pins |", ["gpio"], False),
    ("CMOS port, IIO = +8 mA I/O", ["gpio"], False),
])
def test_counts_number_of_the_counted_thing(text, quals, want):
    from core.verify import _counts

    assert _counts(text, quals) is want


# --------------------------------------------------------------------------- verify: Min / Typ / Max must be labelled
RPU_CHUNK = _tbl("NX32F401", "Table 50. I/O static characteristics", "6.3.14 I/O port characteristics",
                 ["Symbol", "Parameter", "Conditions", "Min", "Typ", "Max", "Unit"],
                 [["RPU", "Weak pull-up equivalent resistor", "VIN = VSS", "30", "40", "50", "kΩ"]])
RPU_ROW = "RPU | Weak pull-up equivalent resistor | VIN = VSS | 30 | 40 | 50 | kΩ"
Q15 = "What is the weak pull-up resistor value on NX32F401 I/O pins?"


@pytest.mark.parametrize("ans, ok", [
    ("The weak pull-up resistor value on NX32F401 I/O pins is 30 kΩ.", False),   # phi4-mini run 1: min passed off as THE value
    ("The weak pull-up resistor is between 30 kΩ and 50 kΩ (RPU).", False),      # baseline: typ 40 dropped
    ("RPU is 50 kΩ.", False),
    ("The weak pull-up resistor value is 30 kΩ (min value).", False),           # phi4-mini run 2: labelled, but THE value is Typ
    ("RPU is typically 40 kΩ.", True),
    ("RPU is 30 kΩ min, 40 kΩ typ, 50 kΩ max.", True),
    ("RPU is 30 to 50 kΩ, 40 kΩ typical.", True),
])
def test_verify_min_typ_max_value_must_say_which(ans, ok):
    v = verify(Q15, ans, _ev(RPU_ROW), [RPU_CHUNK])
    assert v["ok"] is ok, v
    if not ok:
        assert any("Min 30, Typ 40, Max 50" in i for i in v["issues"]), v["issues"]


def test_verify_typ_and_max_are_not_a_range():
    """Held-out probe (phi4-mini): 'typical sleep current is between 0.1 uA and 0.3 uA' passed Typ + Max off as a range."""
    chunk = _tbl("NXS280", "Table 1", "2 Specification", ["Parameter", "Symbol", "Condition", "Min", "Typ", "Max", "Unit"],
                 [["Sleep current", "IDDSL", "-", "-", "0.1", "0.3", "µA"]], doc_id=3)
    row = "Sleep current | IDDSL | - | - | 0.1 | 0.3 | µA"
    q = "What is the typical sleep current of the NXS280?"
    assert not verify(q, "The typical sleep current is between 0.1 µA and 0.3 µA (IDDSL).", _ev(row), [chunk])["ok"]
    assert verify(q, "The typical sleep current is 0.1 µA (IDDSL).", _ev(row), [chunk])["ok"]
    assert verify(q, "The sleep current is 0.1 µA typical, 0.3 µA max.", _ev(row), [chunk])["ok"]


def test_verify_value_question_without_typ_needs_min_and_max():
    chunk = _tbl("NX", "T", "S", ["Symbol", "Parameter", "Min", "Max", "Unit"], [["RPU", "Pull-up resistor", "30", "50", "kΩ"]])
    q = "What is the pull-up resistor value?"
    assert not verify(q, "The pull-up resistor is 30 kΩ minimum.", _ev("RPU | Pull-up resistor | 30 | 50 | kΩ"), [chunk])["ok"]
    assert verify(q, "The pull-up resistor is 30 kΩ min to 50 kΩ max.", _ev("RPU | Pull-up resistor | 30 | 50 | kΩ"),
                  [chunk])["ok"]


def test_verify_bound_named_by_the_question_or_a_range_question():
    v = verify("What is the maximum weak pull-up resistance?", "The weak pull-up resistance is at most 50 kΩ.",
               _ev(RPU_ROW), [RPU_CHUNK])
    assert v["ok"], v
    v = verify("What is the maximum weak pull-up resistance?", "The weak pull-up resistance is 30 kΩ.",
               _ev(RPU_ROW), [RPU_CHUNK])
    assert not v["ok"], "the minimum is not the maximum"
    v = verify("What is the operating supply voltage range of the NXS280 VDD?", "VDD is 1.71 V to 3.6 V.",
               _ev("Supply voltage internal domains | VDD | ripple max. 50 mVpp | 1.71 | 1.8 | 3.6 | V", 1),
               [_tbl("NXS280", "Table 1", "2 Specification",
                     ["Parameter", "Symbol", "Condition", "Min", "Typ", "Max", "Unit"],
                     [["Supply voltage internal domains", "VDD", "ripple max. 50 mVpp", "1.71", "1.8", "3.6", "V"]])])
    assert v["ok"], v


def test_verify_rejected_bare_yes_suggests_the_code_and_its_meaning():
    """phi4-mini run 1 (Q09) repeated 'Yes, PA5 is 5 V tolerant.' twice; the retry now shows code + meaning."""
    legend = _prose("NX16L0", "3 Pin description", "All GPIO pins are 5 V tolerant (FT).", doc_id=2)
    q = "Is PA5 5V tolerant on the NX16L0?"
    v = verify(q, "Yes, PA5 is 5 V tolerant.", _ev("All GPIO pins are 5 V tolerant (FT)", 2), [NX16_PIN_CHUNK, legend])
    assert not v["ok"]
    assert any('"Yes, PA5 is FT (5 V tolerant)."' in i for i in v["issues"]), v["issues"]
    v = verify(q, "Yes, PA5 is FT (5 V tolerant).", _ev("All GPIO pins are 5 V tolerant (FT)", 2), [NX16_PIN_CHUNK, legend])
    assert v["ok"], v
    assert any("| PA5 |" in c["quote"] or c["quote"].startswith("11 | PA5") for c in v["valid_quotes"]), v["valid_quotes"]


def test_focus_lines_pin_named_by_signal_only_in_pin_tables():
    from core.verify import focus_lines

    pins = _tbl("NXS280", "Table 9. Pin description", "6 Pin-out", ["Pin", "Name", "I/O type", "Description"],
                [["5", "SDO", "In/Out", "Serial data output"], ["8", "VDD", "Supply", "Analog supply"]], doc_id=3)
    spec = _tbl("NXS280", "Table 1", "2 Specification", ["Parameter", "Symbol", "Min", "Max", "Unit"],
                [["Supply voltage", "VDD", "1.71", "3.6", "V"]], doc_id=3)
    f = dict(focus_lines("What does pin 5 SDO do on the NXS280?", [spec, pins]))
    assert list(f) == ["SDO"] and "| 5 | SDO |" in f["SDO"][0]
    f = dict(focus_lines("What is the absolute maximum voltage on the VDD pin of the NXS280?", [spec, pins]))
    assert all("1.71" not in ln for v in f.values() for ln in v), "an operating-conditions row is not the pin's row"
    assert focus_lines("What is the absolute maximum supply voltage VDD of the NXS280?", [spec, pins]) == []


# --------------------------------------------------------------------------- verify: per-pin codes need the pin's own row
PB9_CHUNK = _tbl("NX32F401", "Table 8. NX32F401 pin definitions (LQFP48) (continued)", "4 Pinouts and pin description",
                 PIN_HDR, [["46", "PB9", "I/O", "FT", "-", "TIM4_CH4, TIM11_CH1, I2C1_SDA, SPI2_NSS"]])
Q05 = "What is the I/O structure of pin PB9 on NX32F401?"


def test_verify_pin_code_from_legend_alone_must_match_the_pins_row():
    """phi4-mini run 3 (Q05) verified 'PB9 is 5 V tolerant I/O (FT)' from the legend line only; the PB9 row was
    never checked. A wrong code quoted from its own legend line must fail, the right one gets the row cited."""
    chunks = [PB9_CHUNK, LEGEND_CHUNK]
    v = verify(Q05, "PB9 is TTa (3.3 V tolerant I/O directly connected to ADC).",
               _ev("TTa = 3.3 V tolerant I/O directly connected to ADC", 2), chunks)
    assert not v["ok"]
    assert any("PB9 row reads" in i and "does not show TTa" in i for i in v["issues"]), v["issues"]
    v = verify(Q05, "PB9 has I/O structure FT (5 V tolerant I/O).", _ev("FT = 5 V tolerant I/O", 2), chunks)
    assert v["ok"], v
    assert any("| PB9 |" in q["quote"] for q in v["valid_quotes"]), v["valid_quotes"]


def test_verify_pin_code_rule_ignores_names_that_are_not_pin_codes():
    """Q12: 'IIO' is a symbol of the current table, not a per-pin code; PA5's row need not contain it."""
    v = verify("What is the max current on GPIO pin PA5 of the NX32F401?", "PA5 can sink at most 25 mA (IIO, any I/O pin).",
               _ev("IIO | Output current sunk by any I/O and control pin | 25 | mA"), [CURRENT_CHUNK, PIN_CHUNK, LEGEND_CHUNK])
    assert v["ok"], v


# --------------------------------------------------------------------------- verify: 'what does X do' uses the row's words
SENSOR_PINS = _tbl("NXS280", "Table 3: Pin description", "6 Pin-out and connection diagram",
                   ["Pin", "Name", "I/O type", "Description", "Connect to (SPI 4W)", "Connect to (I²C)"],
                   [["5", "SDO", "In/Out", "Serial data output", "SDO", "GND for default address"]], doc_id=3)


@pytest.mark.parametrize("ans, ok", [
    ("Pin 5 SDO outputs the serial data for the I²C interface, with GND for default address.", False),  # run 2 / 3
    ("Pin 5 (SDO) is the serial data output; for I²C connect it to GND for the default address.", True),
    ("SDO: Serial data output.", True),
])
def test_verify_what_does_pin_do_needs_the_rows_description(ans, ok):
    v = verify("What does pin 5 SDO do on the NXS280?", ans,
               _ev("| 5 | SDO | In/Out | Serial data output | SDO | GND for default address |"), [SENSOR_PINS])
    assert v["ok"] is ok, v


def test_verify_misquote_feedback_shows_the_real_row_and_the_better_row():
    """phi4-mini run 4 (Q27): 'ARPE bit enables the counter' with a garbled quote ('7:0 ARPE | ...') was refused
    (correct), but the retry only heard 'no usable evidence quote' and gave up. It still fails; the feedback now
    shows the real ARPE row and that the CEN row matches the question better."""
    v = verify(Q27, "ARPE bit enables the counter (TIM1_CR1, auto-reload preload enable).",
               _ev("7:0 ARPE | rw | Auto-reload preload enable. 0: TIM1_ARR is not buffered; 1: TIM1_ARR is buffered"),
               [CR1_CHUNK])
    assert not v["ok"]
    assert any("resembles reads" in i and "| 7 | ARPE |" in i for i in v["issues"]), v["issues"]
    assert any("CEN | rw | Counter enable" in i for i in v["issues"]), v["issues"]


def test_verify_sloppy_quote_is_located_on_the_row_it_copies():
    """Held-out probe (CSB): a correct answer with a sloppy quote was refused because the fallback located another
    row that also holds the number 2. Ties now go to the row the quote resembles; all checks still apply."""
    pins = _tbl("NXS280", "Table 3: Pin description", "6 Pin-out and connection diagram",
                ["Pin", "Name", "I/O type", "Description", "Connect to (SPI 4W)", "Connect to (I²C)"],
                [["1", "GND", "Supply", "Ground", "GND", "GND"], ["2", "CSB", "In", "Chip select", "CSB", "VDDIO"],
                 ["3", "SDI", "In/Out", "Serial data input", "SDI", "SDA"]], doc_id=3)
    other = _tbl("NXS280", "Table 2", "2.1 Absolute maximum ratings", ["Parameter", "Min", "Max", "Unit"],
                 [["Voltage at any interface pin", "-0.3", "2", "V"]], doc_id=3)
    q = "What does pin 2 CSB do on the NXS280?"
    ev = _ev("Pin 2 CSB | In | Chip select | CSB | CSB | VDDIO")
    v = verify(q, "Pin 2 CSB functions as a Chip select.", ev, [other, pins])
    assert v["ok"], v
    assert v["valid_quotes"][0]["quote"].startswith("| 2 | CSB |")
    assert not verify(q, "Pin 2 CSB selects the I²C interface when connected to VDDIO.", ev, [other, pins])["ok"]


@pytest.mark.parametrize("ans, ok", [
    ("The NX32F401 has up to 30 fast I/O pins.", False),    # qwen3:4b, final-code eval (Q35)
    ("The NX32F401 has up to 36 GPIO (I/O ports).", True),
    ("Up to 36 I/O ports, of which up to 30 are fast I/Os.", True),
])
def test_verify_count_of_a_subset_is_not_the_count_asked(ans, ok):
    features = _prose("NX32F401", "1 Features",
                      "Up to 36 I/O ports with interrupt capability; up to 30 fast I/Os up to 42 MHz")
    quote = "Up to 36 I/O ports with interrupt capability; up to 30 fast I/Os up to 42 MHz"
    v = verify("How many GPIO pins does the NX32F401 have?", ans, _ev(quote), [features])
    assert v["ok"] is ok, v
    if not ok:
        assert any("counts only the 'fast' ones" in i and "Up to 36 I/O ports" in i for i in v["issues"]), v["issues"]


def test_verify_subset_count_is_fine_when_the_question_names_the_subset():
    features = _prose("NX32F401", "1 Features",
                      "Up to 36 I/O ports with interrupt capability; up to 30 fast I/Os up to 42 MHz")
    v = verify("How many fast I/Os does the NX32F401 have?", "Up to 30 fast I/Os.",
               _ev("up to 30 fast I/Os up to 42 MHz"), [features])
    assert v["ok"], v


# --------------------------------------------------------------------------- verify: enumerated codes, totals, registers
CCMR1_CHUNK = _tbl("NX32F401", "Table 75. TIM1_CCMR1 bit fields (output compare mode)",
                   "13.4.7 TIM1 capture/compare mode register 1 (TIM1_CCMR1)", ["Bits", "Name", "Access", "Description"],
                   [["6:4", "OC1M[2:0]", "rw", "Output compare 1 mode. 000: frozen; 001: active level on match; "
                     "010: inactive level on match; 011: toggle; 100: force inactive level; 101: force active level; "
                     "110: PWM mode 1; 111: PWM mode 2"]])
CCMR1_ROW = ("6:4 | OC1M[2:0] | rw | Output compare 1 mode. 000: frozen; 001: active level on match; 010: inactive "
             "level on match; 011: toggle; 100: force inactive level; 101: force active level; 110: PWM mode 1; "
             "111: PWM mode 2")
Q25 = "Which OC1M bit values select PWM mode 1 and PWM mode 2 in TIM1_CCMR1?"


@pytest.mark.parametrize("ans, ok", [
    ("The OC1M[2:0] bits select PWM mode 1 (000) and PWM mode 2 (100) in TIM1_CCMR1.", False),  # qwen2.5:1.5b, verified
    ("OC1M = 111 selects PWM mode 1 and OC1M = 110 selects PWM mode 2.", False),                # swapped codes
    ("OC1M = 110 selects PWM mode 1 and OC1M = 111 selects PWM mode 2.", True),
    ("110: PWM mode 1; 111: PWM mode 2.", True),
])
def test_verify_enumerated_code_must_stand_next_to_its_meaning(ans, ok):
    v = verify(Q25, ans, _ev(CCMR1_ROW), [CCMR1_CHUNK])
    assert v["ok"] is ok, v


def test_verify_any_pin_question_not_answered_from_a_total_row():
    """qwen2.5:1.5b (held-out probe) verified '-120 mA (sum of all I/Os)' for 'sourced by any I/O pin'."""
    chunk = _tbl("NX32F401", "Table 12. Current characteristics", "6.2 Absolute maximum ratings",
                 ["Symbol", "Ratings", "Max", "Unit"], [
                     ["IIO", "Output current sourced by any I/O and control pin", "-25", "mA"],
                     ["ΣIIO", "Total output current sourced by sum of all I/Os and control pins", "-120", "mA"]])
    q = "What is the maximum output current sourced by any I/O pin on the NX32F401?"
    v = verify(q, "-120 mA (ΣIIO, absolute maximum rating).",
               _ev("ΣIIO | Total output current sourced by sum of all I/Os and control pins | -120 | mA"), [chunk])
    assert not v["ok"] and any("total / sum" in i for i in v["issues"]), v
    assert verify(q, "Any I/O pin can source at most -25 mA (IIO).",
                  _ev("IIO | Output current sourced by any I/O and control pin | -25 | mA"), [chunk])["ok"]
    q = "What is the total output current sourced by all I/O pins of the NX32F401?"
    assert verify(q, "The total output current sourced by all I/Os is -120 mA (ΣIIO).",
                  _ev("ΣIIO | Total output current sourced by sum of all I/Os and control pins | -120 | mA"), [chunk])["ok"]


def test_verify_which_register_needs_its_address():
    """qwen2.5:1.5b (Q24): 'held in the register id' without its address 0xD0."""
    chunk = _tbl("NXS280", "Table 18: Memory map", "7 Global memory map and register description",
                 ["Register name", "Address", "Reset state", "Description"],
                 [["id", "0xD0", "0x60", "chip_id[7:0]: the chip identification number is 0x60"]], doc_id=3)
    q = "What is the chip ID value of the NXS280 and which register holds it?"
    row = "id | 0xD0 | 0x60 | chip_id[7:0]: the chip identification number is 0x60"
    assert not verify(q, "The chip ID value is 0x60. It is held in the register 'id'.", _ev(row), [chunk])["ok"]
    assert verify(q, "The chip ID is 0x60, held in the 'id' register at address 0xD0.", _ev(row), [chunk])["ok"]
