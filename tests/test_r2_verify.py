"""Round 2 (agent A): verifier rules for real datasheets. All parts and values are synthetic (NX / QV parts).

Unicode folding and tolerant quote matching (false refusals), header-aware column binding, test-condition and
section binding (hallucinations), and the yes/no evidence rules.
"""
from core.textnorm import fold, match_form
from core.verify import quote_in, verify


def _tbl(part, caption, section, header, rows, doc_id=1):
    hdr = "| " + " | ".join(header) + " |"
    sep = "|" + "---|" * len(header)
    body = "\n".join("| " + " | ".join(r) + " |" for r in rows)
    return {"type": "table", "doc_id": doc_id,
            "text": f"[{part}] Table: {caption}\nSection: {section}\n{hdr}\n{sep}\n{body}"}


def _prose(part, section, text, doc_id=1):
    return {"type": "prose", "doc_id": doc_id, "text": f"[{part}] Section: {section}\n{text}"}


def _ev(*quotes, chunk=1):
    return [{"chunk": chunk, "quote": q} for q in quotes]


EC = _tbl("QV7720", "Table 6. Electrical characteristics", "6.5 Electrical Characteristics",
          ["Symbol", "Parameter", "Conditions", "Min", "Typ", "Max", "Unit"], [
              ["IQ", "Quiescent current", "IOUT = 0 mA", "-", "1.8", "4.5", "µA"],
              ["VTH", "Threshold voltage", "VCC = 15 V", "4.5", "5", "5.6", "V"],
              ["VTH", "Threshold voltage", "VCC = 5 V", "1.1", "1.67", "2.2", "V"],
              ["VOS", "Input offset voltage", "VCM = VSS", "−4.5", "-", "+4.5", "mV"]])
ABS = _tbl("QV7720", "Table 3. Absolute maximum ratings", "6.1 Absolute Maximum Ratings",
           ["Symbol", "Parameter", "Min", "Max", "Unit"], [["VIN", "Input voltage", "-0.3", "6.5", "V"]])
REC = _tbl("QV7720", "Table 4. Recommended operating conditions", "6.3 Recommended Operating Conditions",
           ["Symbol", "Parameter", "Min", "Max", "Unit"], [["VIN", "Input voltage", "1.6", "6.0", "V"]])
PINS = _tbl("NX32F030", "Table 12. Pin assignment", "4 Pinouts",
            ["Pin SO8N", "Pin TSSOP20", "Pin UFQFPN20", "Pin name", "Pin type"], [
                ["4", "6", "4", "PF2-NRST", "I/O"],
                ["-", "9", "7", "PA3", "I/O"]])
CODES = _tbl("QV1015", "Config register", "8.1 Config register", ["Bit", "Field", "Description"], [
    ["14:12", "MUX[2:0]", "000b : AINP = AIN0 and AINN = AIN1 001b : AINP = AIN0 and AINN = AIN3 "
                          "011b : AINP = AIN2 and AINN = AIN3 110b : AINP = AIN2 and AINN = GND"]])


# --------------------------------------------------------------------------- normalisation and quote matching
def test_fold_unifies_micro_ohm_dashes_spaces_and_degree():
    assert fold("1.8 µA") == fold("1.8 μA") == "1.8 uA"
    assert fold("10 kΩ") == fold("10 kΩ")
    assert fold("−0.3") == fold("–0.3") == "-0.3"
    assert fold("25 ºC") == fold("25 °C")
    assert match_form("Iﬁne ") == "ifine"


def test_quote_with_unmappable_glyph_matches():
    """The PDF lost the '≤' glyph (a control character); the model typed '^' in its place."""
    text = "| ID | Drain current | VDD = 25 V, ID \x02 500 mA | - | 20 | ns |"
    assert quote_in("VDD = 25 V, ID ^ 500 mA | - | 20 | ns", text)


def test_quote_with_reordered_condition_parts_matches_one_line():
    text = "| VCE(sat) | Saturation voltage | IC = 200 mA, II = 350 µA | - | 1.1 | V |"
    assert quote_in("II = 350 uA, IC = 200 mA", text)
    assert not quote_in("II = 350 uA, IC = 300 mA", text)


def test_quote_cell_with_repeated_symbol_in_parentheses_matches():
    text = "| Gain Bandwidth Product | GBWP | - | 1.0 | - | MHz |"
    assert quote_in("Gain Bandwidth Product (GBWP) | GBWP | - | 1.0 | - | MHz", text)
    assert not quote_in("Gain Bandwidth Product (SR) | GBWP | - | 1.0 | - | MHz", text)


def test_digit_led_part_numbers_are_not_values():
    chunk = _tbl("2N9001K", "Switching", "5 Characteristics", ["Symbol", "Min", "Max", "Unit"], [["td(on)", "-", "20", "ns"]])
    v = verify("What is the maximum turn-on delay td(on) of the 2N9001K?", "The maximum td(on) of the 2N9001K is 20 ns.",
               _ev("td(on) | - | 20 | ns"), [chunk])
    assert v["ok"], v["issues"]


def test_plus_minus_answer_for_symmetric_min_max():
    v = verify("What is the maximum input offset voltage of the QV7720 at VCM = VSS?", "The maximum is ±4.5 mV.",
               _ev("VOS | Input offset voltage | VCM = VSS | −4.5 | - | +4.5 | mV"), [EC])
    assert v["ok"], v["issues"]


# --------------------------------------------------------------------------- header-aware column binding
def test_typical_question_needs_the_typ_column():
    q = "What is the typical threshold voltage of the QV7720 at VCC = 5 V?"
    quote = _ev("VTH | Threshold voltage | VCC = 5 V | 1.1 | 1.67 | 2.2 | V")
    bad = verify(q, "The threshold voltage is between 1.1 V and 2.2 V.", quote, [EC])
    assert not bad["ok"] and any("Typ column reads 1.67" in i for i in bad["issues"])
    assert verify(q, "The typical threshold voltage is 1.67 V (Typ).", quote, [EC])["ok"]


def test_maximum_question_rejects_the_typ_value_even_when_labelled():
    q = "What is the maximum quiescent current of the QV7720 at IOUT = 0 mA?"
    quote = _ev("IQ | Quiescent current | IOUT = 0 mA | - | 1.8 | 4.5 | µA")
    assert not verify(q, "Typ 1.8 µA", quote, [EC])["ok"]
    assert verify(q, "The maximum quiescent current is 4.5 µA.", quote, [EC])["ok"]


def test_value_labelled_with_another_bound_in_prose():
    chunk = _prose("QV7720", "Features", "Operating current: 200 µA (typical)")
    v = verify("What is the maximum operating current of the QV7720?", "The maximum operating current is 200 µA (typical).",
               _ev("Operating current: 200 µA (typical)"), [chunk])
    assert not v["ok"]


def test_value_from_a_row_with_another_condition_is_rejected():
    q = "What is the typical threshold voltage of the QV7720 at VCC = 5 V?"
    v = verify(q, "The typical threshold voltage is 5 V.", _ev("VTH | Threshold voltage | VCC = 15 V | 4.5 | 5 | 5.6 | V"), [EC])
    assert not v["ok"] and any("different VCC" in i for i in v["issues"])


def test_column_named_by_the_question():
    q = "Which pin number is PF2-NRST on the NX32F030 in the TSSOP20 package?"
    quote = _ev("4 | 6 | 4 | PF2-NRST | I/O")
    bad = verify(q, "PF2-NRST is pin 4 in the TSSOP20 package.", quote, [PINS])
    assert not bad["ok"] and any("TSSOP20" in i for i in bad["issues"])
    assert verify(q, "PF2-NRST is pin 6 in the TSSOP20 package.", quote, [PINS])["ok"]


def test_code_must_match_the_conditions_of_its_own_clause():
    q = "Which MUX[2:0] setting of the QV1015 measures AIN2 single-ended (AINP = AIN2, AINN = GND)?"
    quote = _ev("011b : AINP = AIN2 and AINN = AIN3", "110b : AINP = AIN2 and AINN = GND")
    assert not verify(q, "MUX[2:0] = 011b selects AINP = AIN2, AINN = GND.", quote, [CODES])["ok"]
    assert verify(q, "MUX[2:0] = 110b selects AINP = AIN2 and AINN = GND.", quote, [CODES])["ok"]


def test_absolute_maximum_question_needs_the_absolute_maximum_table():
    q = "What is the absolute maximum input voltage VIN of the QV7720?"
    assert not verify(q, "The absolute maximum VIN is 6.0 V.", _ev("VIN | Input voltage | 1.6 | 6.0 | V"), [REC])["ok"]
    assert verify(q, "The absolute maximum VIN is 6.5 V.", _ev("VIN | Input voltage | -0.3 | 6.5 | V"), [ABS])["ok"]


def test_which_pin_answer_must_name_the_pin():
    v = verify("Which pin is PA3 on the NX32F030 in the TSSOP20 package?", "PA3 pin", _ev("- | 9 | 7 | PA3 | I/O"), [PINS])
    assert not v["ok"]


# --------------------------------------------------------------------------- binding relaxations
def test_condition_symbol_and_restated_question_values_need_no_subject_binding():
    chunk = _prose("NX26F064", "8.0 AC characteristics", "Maximum operating frequency for 2.7-3.6V is 104 MHz and for "
                                                         "2.3-3.6V is 80 MHz.")
    v = verify("What is the maximum serial clock frequency of the NX26F064 at VDD = 2.7-3.6 V?",
               "At VDD = 2.7-3.6 V the maximum serial clock frequency is 104 MHz.",
               _ev("Maximum operating frequency for 2.7-3.6V is 104 MHz"), [chunk])
    assert v["ok"], v["issues"]


def test_condition_value_must_be_in_the_same_row_as_the_answer():
    chunk = _tbl("QV393", "Switching characteristics", "6.6 Switching Characteristics",
                 ["Parameter", "Conditions", "Typ", "Unit"],
                 [["Response time", "RL = 5.1 kΩ, CL = 15 pF", "1.3", "µs"],
                  ["Propagation delay", "Input overdrive = 5 mV", "1000", "ns"]])
    v = verify("What is the typical response time of the QV393 with RL = 5.1 kΩ?",
               "With RL = 5.1 kΩ the typical response time is 1000 ns.", _ev("Propagation delay | Input overdrive = 5 mV | 1000 | ns"),
               [chunk])
    assert not v["ok"]


def test_symbol_prefix_names_the_subject():
    chunk = _tbl("QV7720", "Timing", "6.6 Timing", ["Symbol", "Parameter", "Conditions", "Typ", "Max", "Unit"],
                 [["tSTR", "Start-up time", "From VEN > VEN(HI) to VOUT = 95%", "750", "1150", "µs"]])
    v = verify("What is the typical start-up time of the QV7720 from EN high to VOUT at 95%?", "Typ 750 µs.",
               _ev("tSTR | Start-up time | From VEN > VEN(HI) to VOUT = 95% | 750 | 1150 | µs"), [chunk])
    assert v["ok"], v["issues"]


def test_multi_sentence_quote_binds_its_subject():
    chunk = _prose("QV2551", "1.4 Permanent dominant detection",
                   "If the QV2551 detects a low state on TXD, it disables the CANH and CANL drivers. "
                   "The drivers are disabled if the input is low for more than 1.25 ms.")
    v = verify("How long must TXD be low before the QV2551 disables the CANH and CANL drivers?",
               "The CANH and CANL drivers are disabled after TXD is low for more than 1.25 ms.",
               _ev("If the QV2551 detects a low state on TXD, it disables the CANH and CANL drivers. The drivers are "
                   "disabled if the input is low for more than 1.25 ms."), [chunk])
    assert v["ok"], v["issues"]


# --------------------------------------------------------------------------- yes / no
def test_no_backed_by_a_negated_statement_in_its_words():
    """A negated sentence supports 'no' when the answer reports what the datasheet says instead."""
    chunk = _prose("QV3X", "3.4 ADDR pin", "The ADDR pin must not be left floating; connect it to logic high or low.")
    q = "Can the ADDR pin of the QV3X be left floating?"
    ev = _ev("The ADDR pin must not be left floating; connect it to logic high or low.")
    v = verify(q, "No. The ADDR pin must not be left floating; connect it to logic high or low.", ev, [chunk])
    assert v["ok"], v["issues"]
    assert not verify(q, "No, the ADDR pin cannot be left floating.", ev, [chunk])["ok"]


def test_yes_contradicted_by_a_negated_statement():
    chunk = _prose("QV712", "Description", "The device is not intended for automotive applications.")
    v = verify("Is the QV712 intended for automotive applications?", "Yes, it is intended for automotive applications.",
               _ev("The device is not intended for automotive applications."), [chunk])
    assert not v["ok"]


def test_yes_paraphrase_needs_the_datasheets_words():
    chunk = _prose("QV317", "Features", "Overload protection remains functional even if the ADJUST pin is disconnected.")
    q = "Does the QV317 overload protection keep working if the ADJUST pin is disconnected?"
    ev = _ev("Overload protection remains functional even if the ADJUST pin is disconnected.")
    assert verify(q, "Yes, overload protection remains functional even if the ADJUST pin is disconnected.", ev, [chunk])["ok"]
    assert not verify(q, "Yes, the overload protection keeps working if the ADJUST pin is disconnected.", ev, [chunk])["ok"]


def test_yes_no_answer_must_say_yes_or_no():
    chunk = _prose("QV7720", "Application", "A minimum 1.0 µF input capacitor is recommended.")
    v = verify("Is an input capacitor required for QV7720 stability?", "An input capacitor is recommended.",
               _ev("A minimum 1.0 µF input capacitor is recommended."), [chunk])
    assert not v["ok"]


def test_blank_cell_in_the_named_column_does_not_support_yes():
    chunk = _tbl("QV4921", "Pin function table", "3.0 Pin descriptions",
                 ["QV4921 Pin No.", "QV4922 Pin No.", "Symbol", "Function"],
                 [["5", "8", "LDAC", "Latch input"], ["-", "9", "SHDN", "Hardware Shutdown Input"]])
    v = verify("Does the QV4921 have a hardware SHDN shutdown pin?", "Yes, the QV4921 has a hardware SHDN shutdown pin.",
               _ev("- | 9 | SHDN | Hardware Shutdown Input"), [chunk])
    assert not v["ok"]


def test_no_with_the_stated_limit_is_accepted():
    chunk = _tbl("QV1080", "I2C interface timing", "7.7 I2C Interface Timing Requirements",
                 ["Symbol", "Parameter", "Min", "Max", "Unit"], [["fSCL", "Clock frequency", "10", "400", "kHz"]])
    v = verify("Does the QV1080 support a 1 MHz I2C clock (SCL)?", "No, the maximum I2C clock frequency fSCL is 400 kHz.",
               _ev("fSCL | Clock frequency | 10 | 400 | kHz"), [chunk])
    assert v["ok"], v["issues"]


MODES = _tbl("NX32F401", "TIMx_CCMR1 register", "17.4.7 TIMx capture/compare mode register 1", ["Bit", "Field", "Access", "Description"],
             [["6:4", "OC1M[2:0]", "rw", "Output compare 1 mode. 000: frozen; 001: active level on match; 010: inactive level "
                                         "on match; 011: toggle; 110: PWM mode 1; 111: PWM mode 2"]])


def test_enum_codes_paired_with_respectively():
    q = "Which OC1M values select PWM mode 1 and PWM mode 2 in TIMx_CCMR1?"
    ev = _ev("110: PWM mode 1; 111: PWM mode 2")
    assert verify(q, "OC1M values 110 and 111 select PWM mode 1 and PWM mode 2, respectively.", ev, [MODES])["ok"]
    assert not verify(q, "OC1M values 110 and 111 select PWM mode 2 and PWM mode 1, respectively.", ev, [MODES])["ok"]


def test_enum_question_naming_two_meanings_needs_both_codes():
    q = "Which OC1M values select PWM mode 1 and PWM mode 2 in TIMx_CCMR1?"
    v = verify(q, "110: PWM mode 1", _ev("110: PWM mode 1"), [MODES])
    assert not v["ok"] and any("PWM mode 2" in i for i in v["issues"])
    assert verify("Which OC1M value selects PWM mode 1?", "110: PWM mode 1", _ev("110: PWM mode 1"), [MODES])["ok"]
