"""Part-number handling: question-side extraction, part_match(), and datasheet-side part registration.

The realworld checks use only train-split material (realworld/split.json "train" docs and
realworld/questions_train.json) and skip when those files are absent.
"""
import json
from pathlib import Path

import pytest

from core.tokenizer import content_terms, extract_entities, find_parts, part_match

ROOT = Path(__file__).resolve().parents[2]                  # neural-nexus/
RW = ROOT / "realworld"


# --------------------------------------------------------------------------- extraction: positives
@pytest.mark.parametrize("text, part", [
    # digit-first names
    ("What is the page size of the 24LC256?", "24LC256"),
    ("td(on) of the 2N7002L?", "2N7002L"),
    ("74HC595 max clock?", "74HC595"),
    # one-letter prefixes
    ("A4988 microstep table", "A4988"),
    ("max current of the L298?", "L298"),
    ("M24C64 page size", "M24C64"),
    # family wildcard names as printed
    ("I2C address of the SHT3x-DIS", "SHT3x-DIS"),
    ("MSP430G2x53 flash size", "MSP430G2x53"),
    ("TL07x slew rate", "TL07x"),
    ("ADS111x data rate", "ADS111x"),
    ("SNx4HC595 tpd", "SNx4HC595"),
    # suffix and ordering variants
    ("ST3485EBDR package", "ST3485EBDR"),
    ("what is MCP1700T-3302E/TT?", "MCP1700T-3302E/TT"),
    ("ESP32-C3 flash", "ESP32-C3"),
    ("ESP8266EX current", "ESP8266EX"),
    ("supply range of the M24C64-R?", "M24C64-R"),
    ("dropout of the LD1117#33?", "LD1117#33"),
    ("Which package is the LD1117S33TR?", "LD1117S33TR"),
    ("ordering code ATtiny85-20SU", "ATTINY85-20SU"),
    ("ordering code MCP6002-E/MC", "MCP6002-E/MC"),
    ("the ACS712ELCTR-05B-T sensitivity", "ACS712ELCTR-05B-T"),
    # lowercase and loose typing
    ("ne555 operating temp range?", "NE555"),
    ("lm317 min load current", "LM317"),
    ("bme 280 humidity accuracy", "BME280"),
    ("24lc256 write time", "24LC256"),
    ("m24c64-w standby current", "M24C64-W"),
    ("uln2003ai operating temp range?", "ULN2003AI"),
    ("lis3dh odr", "LIS3DH"),
    ("sht31 crc polynomial?", "SHT31"),
    ("What is the pinout of the stm32h743 PA5 pin?", "STM32H743"),
    # the trap parts must be detected so the scope gate can refuse them
    ("What is the I2C address of the DS3231 real-time clock?", "DS3231"),
    ("What I2C addresses does the MCP4728 quad DAC support?", "MCP4728"),
    ("What I2C addresses can the INA260 be configured to?", "INA260"),
])
def test_find_parts_positive(text, part):
    assert part in find_parts(text), find_parts(text)


def test_slash_lists_and_pairs():
    assert find_parts("MCP6001/1R/1U/2/4 GBW") == ["MCP6001", "MCP6001R", "MCP6001U", "MCP6002", "MCP6004"]
    assert find_parts("MCP3004/3008 inputs") == ["MCP3004", "MCP3008"]
    assert find_parts("HDC1080/SHT31 compare") == ["HDC1080", "SHT31"]
    assert find_parts("an ESP32-based board") == ["ESP32"], "a hyphenated English word is not part of the name"


# --------------------------------------------------------------------------- extraction: negatives
@pytest.mark.parametrize("text", [
    "PA5, PA15, GPIO12, GPIO34, IO12, P0.3, PF2-NRST",                    # pins
    "SOT-23, TO-220, SOIC-8, LQFP48, QFN32, DIP8, MSOP, TSSOP20, Multiwatt15, SOT23-5, 2x3 DFN-8",  # packages
    "CTRL_REG1, TIM1_CCMR1, OC1M, TCCR1B, ADC10SSELx, UCA0RXD, VDD3P3_CPU, CONV[2:0], MUX[2:0]",  # registers
    "I2C, SPI, UART, CAN2.0, USB2.0, I2S, RS-485, RS485",                 # interfaces
    "3V3, 100kHz, 5V, 4.5v, 50pf, 1.8V, 4K7, 0x40, 0xAB12, 128x64",       # units and values
    "VCC, VDD, VIN, T_A, VDDA, ADD0, AIN2, x20A, 2OUT, V+",               # conditions and signal names
    "AEC-Q100 qualified, ISO 11898, ISO7816, JESD22, IEEE 802.11",        # standards
    "What is the maximum supply voltage of the device at 125 C and max 1000 mA?",  # common words
    "Who won the 2018 FIFA World Cup?",
    "Tensilica L106 core, RISC-V RV32IMC",                                # CPU cores
])
def test_find_parts_negative(text):
    assert find_parts(text) == []


def test_extract_entities_parts_and_acronyms():
    e = extract_entities("What is the I2C address of the SHT3x-DIS when the ADDR pin is high?")
    assert e["parts"] == ["SHT3x-DIS"]
    assert "DIS" not in e["acronyms"], "pieces of a part name are not interface acronyms"
    assert "I2C" in e["acronyms"]
    e = extract_entities("Does the ESP32-C3 support CAN?")
    assert e["parts"] == ["ESP32-C3"] and "C3" not in e["acronyms"] and "ESP32" not in e["acronyms"]


def test_content_terms_drop_part_pieces():
    assert "dis" not in content_terms("What is the supply voltage range of the SHT3x-DIS?")
    assert "bme" not in content_terms("bme 280 humidity accuracy?")
    assert "humidity" in content_terms("bme 280 humidity accuracy?")


# --------------------------------------------------------------------------- part_match
@pytest.mark.parametrize("query, doc", [
    ("NE555", "NE555"), ("ne555", "NE555"), ("esp32-c3", "ESP32-C3"), ("ESP32C3", "ESP32-C3"), ("BME 280", "BME280"),
    # family wildcards printed on datasheets
    ("MSP430G2553", "MSP430G2x53"), ("MSP430G2513", "MSP430G2x13"), ("SN74HC595", "SNx4HC595"),
    ("TL072", "TL07x"), ("SHT31", "SHT3x-DIS"), ("ADS1115", "ADS111x"), ("TL07x", "TL072"),
    # slash lists
    ("MCP6002", "MCP6001/1R/1U/2/4"), ("MCP6001U", "MCP6001/1R/1U/2/4"), ("MCP3008", "MCP3004/3008"),
    # ordering codes and variants of the same base part
    ("ST3485EBDR", "ST3485EB"), ("MCP1700T-3302E/TT", "MCP1700"), ("MCP1700T-3302E", "MCP1700"),
    ("LD1117V33", "LD1117"), ("LD1117", "LD1117V33"), ("LD1117#33", "LD1117"), ("LD1117S33TR", "LD1117"),
    ("M24C64-R", "M24C64"), ("ATTINY85-20SU", "ATtiny85"), ("MCP6002-E/MC", "MCP6002"),
    ("ACS712ELCTR-05B-T", "ACS712"), ("STM32C011F4P7", "STM32C011F4"), ("ESP32-D0WD", "ESP32"),
    ("ESP32-C3FH4", "ESP32-C3"), ("ULN2003AI", "ULN2003A"), ("MAX3232I", "MAX3232"), ("L298N", "L298"),
    ("TL072C", "TL072"),
    # a less specific query name
    ("ULN2003", "ULN2003A"), ("PCM5102", "PCM5102A"), ("ESP8266", "ESP8266EX"), ("STM32C011", "STM32C011F4"),
    ("2N7002", "2N7002L"),
    # a part typed without its maker prefix
    ("74HC595", "SN74HC595"), ("74HC595", "SNx4HC595"),
])
def test_part_match_true(query, doc):
    assert part_match(query, doc)


@pytest.mark.parametrize("query, doc", [
    ("LM35", "LM358"), ("LM358", "LM35"),                       # a different number
    ("24LC256", "24AA256"), ("24LC256", "24FC256"),             # another grade, a separate device
    ("INA219", "INA226"), ("MCP4725", "MCP4728"), ("BME280", "BMP280"), ("NE555", "NA555"),
    ("ESP32", "ESP32-C3"), ("ESP32-C3", "ESP32"), ("ESP32C3", "ESP32"), ("ESP32-C3FH4", "ESP32"),  # another chip
    ("LM317A", "LM317"),          # the TI LM317 datasheet never prints LM317A: a different grade
    ("LM358LV", "LM358"),         # a separate low-voltage device
    ("TL072H", "TL072"), ("ATTINY85V", "ATtiny85"), ("INA219B", "INA219"),   # grades: matched only if registered
    ("2N7002L", "2N7002"), ("MCP7940M", "MCP7940N"), ("MCP6003", "MCP6001/1R/1U/2/4"),
    ("MSP430G2553", "MSP430G2x13"), ("ADS1118", "ADS1113"), ("TL070", "TL071"),
])
def test_part_match_false(query, doc):
    assert not part_match(query, doc)


def test_retrieve_part_match_uses_tokenizer():
    from core import retrieve

    assert retrieve._part_match("SN74HC595", "SNx4HC595")
    assert not retrieve._part_match("LM35", "LM358")
    assert not retrieve._part_match("ESP32-C3", "ESP32")


# --------------------------------------------------------------------------- datasheet-side registration
def test_doc_parts_from_text_family_and_mentions():
    from core.ingest import doc_parts_from_text

    text = ("ADS111x Ultra-Small, Low-Power, I2C-Compatible ADCs\n"
            "The ADS1113, ADS1114, and ADS1115 devices (ADS111x) are precision ADCs.\n"
            "Not recommended for new designs. Please use ADS1219\n")
    parts = doc_parts_from_text(text, "ADS1115_ti")
    assert parts[0] == "ADS1115"
    assert set(parts) == {"ADS1113", "ADS1114", "ADS1115"}, parts
    assert not any(part_match("ADS1118", p) for p in parts), "listed members replace the wildcard family name"

    # a family name whose members are NOT listed stays registered as the wildcard
    parts = doc_parts_from_text("XYZ12x family datasheet. The XYZ12x is a sensor.", "XYZ123_vendor")
    assert parts == ["XYZ123", "XYZ12x"]

    # a slash list in the title and an ordering-code suffix
    parts = doc_parts_from_text("MCP6001/1R/1U/2/4\n1 MHz op amp. MCP6002-E/SN ordering", "MCP6002_microchip")
    assert {"MCP6001", "MCP6001R", "MCP6001U", "MCP6002", "MCP6004"} <= set(parts)


def test_doc_parts_fallback_to_stem():
    from core.ingest import doc_parts_from_text

    assert doc_parts_from_text("no part numbers here", "NX16L0_datasheet") == ["NX16L0"]
    assert doc_parts_from_text("", "datasheet") == ["datasheet"]


def _train_docs():
    split = RW / "split.json"
    if not split.exists():
        pytest.skip("realworld/split.json not found")
    docs = json.loads(split.read_text(encoding="utf-8"))["train"]
    if not (RW / "downloads").exists():
        pytest.skip("realworld/downloads not found")
    return docs


@pytest.fixture(scope="module")
def train_registry():
    from core.ingest import detect_parts

    docs = _train_docs()
    return {f: detect_parts(RW / "downloads" / f, []) for f in docs if (RW / "downloads" / f).exists()}


# file -> (first part, must include, must exclude); None for include means "exactly [first]"
EXPECTED = {
    "2N7002L_onsemi.pdf": ("2N7002L", {"2V7002L"}, {"2N7002L/D"}),
    "ACS712_allegro.pdf": ("ACS712", {"ACS712ELCTR-05B-T"}, {"ACS712-DS"}),
    "ADS1115_ti.pdf": ("ADS1115", {"ADS1113", "ADS1114"}, {"ADS111x"}),
    "ATtiny85_microchip.pdf": ("ATtiny85", {"ATtiny25", "ATtiny45", "ATtiny25V", "ATtiny45V", "ATtiny85V"}, set()),
    "ESP32_espressif.pdf": ("ESP32", {"ESP32-D0WD", "ESP32-U4WDH", "ESP32-S0WD"}, {"ESP32-C3"}),
    "FM24CL64B_infineon.pdf": ("FM24CL64B", None, set()),
    "HDC1080_ti.pdf": ("HDC1080", None, set()),
    "L298_st.pdf": ("L298", None, set()),
    "LD1117_st.pdf": ("LD1117", None, set()),
    "LM317_ti.pdf": ("LM317", None, set()),
    "LM393_ti.pdf": ("LM393", {"LM393B", "LM393A", "LM2903", "LM2903B", "LM2903V", "LM193", "LM293"}, set()),
    "M24C64_st.pdf": ("M24C64", {"M24C64-R", "M24C64-W", "M24C64-F", "M24C64-D", "M24C64-DF"}, set()),
    "MAX3232_ti.pdf": ("MAX3232", None, set()),                       # not SN65C3232 / SN75C3232 (alternatives)
    "MCP1700_microchip.pdf": ("MCP1700", None, set()),
    "MCP2551_microchip.pdf": ("MCP2551", None, set()),                # not MCP2561 ('Please use MCP2561')
    "MCP4725_microchip.pdf": ("MCP4725", None, set()),
    "MCP4921_microchip.pdf": ("MCP4921", {"MCP4922"}, {"MCP492X"}),
    "MCP6002_microchip.pdf": ("MCP6002", {"MCP6001", "MCP6001R", "MCP6001U", "MCP6004"}, set()),
    "MCP9808_microchip.pdf": ("MCP9808", None, set()),
    "MSP430G2553_ti.pdf": ("MSP430G2553", {"MSP430G2153", "MSP430G2253", "MSP430G2353", "MSP430G2453",
                                           "MSP430G2213", "MSP430G2313", "MSP430G2413", "MSP430G2513"},
                           {"MSP430", "MSP430G2x53", "MSP430G2x13"}),
    "NE555_ti.pdf": ("NE555", {"NA555", "SA555", "SE555"}, {"xx555", "Nx555", "Sx555"}),
    "SHT3x-DIS_sensirion.pdf": ("SHT3x-DIS", {"SHT30", "SHT31", "SHT35"}, set()),
    "SN74HC595_ti.pdf": ("SN74HC595", {"SN54HC595"}, {"SNx4HC595"}),
    "SST26VF064B_microchip.pdf": ("SST26VF064B", {"SST26VF064BA"}, set()),
    "STM32C011F4_st.pdf": ("STM32C011F4", {"STM32C011F6", "STM32C011J4", "STM32C011J6", "STM32C011D6"},
                           {"STM32C011x4", "STM32C011x6"}),
    "TL072_ti.pdf": ("TL072", {"TL071", "TL074", "TL072H", "TL072M", "TL072C", "TL072I"}, {"TL07x", "TL07xC", "TL07xH"}),
    "TMP117_ti.pdf": ("TMP117", None, set()),                         # not PT100 / PT1000 (RTDs it replaces)
    "TPS7A20_ti.pdf": ("TPS7A20", None, set()),
    "TXS0108E_ti.pdf": ("TXS0108E", None, set()),
    "ULN2003A_ti.pdf": ("ULN2003A", {"ULN2002A", "ULN2003AI", "ULN2004A", "ULQ2003A", "ULQ2004A"},
                        {"SN75468", "SN75469", "ULN200x"}),
}


def test_train_docs_register_their_family(train_registry):
    bad = []
    for f, parts in train_registry.items():
        if f not in EXPECTED:
            continue
        first, inc, exc = EXPECTED[f]
        if parts[0] != first:
            bad.append(f"{f}: first {parts[0]!r} != {first!r}")
        if inc is None and parts != [first]:
            bad.append(f"{f}: expected only [{first!r}], got {parts}")
        if inc and not inc <= set(parts):
            bad.append(f"{f}: missing {sorted(inc - set(parts))}")
        if exc & set(parts):
            bad.append(f"{f}: must not register {sorted(exc & set(parts))}")
    assert not bad, "\n".join(bad)


def test_registered_parts_never_overlap_across_train_docs(train_registry):
    """No registered name of one train doc may match a registered name of another one."""
    items = list(train_registry.items())
    clashes = []
    for i, (fa, pa) in enumerate(items):
        for fb, pb in items[i + 1:]:
            clashes += [(fa, a, fb, b) for a in pa for b in pb if part_match(a, b) or part_match(b, a)]
    assert not clashes, clashes[:10]


# --------------------------------------------------------------------------- training-question regression
def _train_questions():
    f = RW / "questions_train.json"
    if not f.exists():
        pytest.skip("realworld/questions_train.json not found")
    return [q for q in json.loads(f.read_text(encoding="utf-8")) if q.get("split", "train") == "train"]


def test_training_questions_detect_exactly_the_named_parts():
    from tests.data.parts_train_gold import gold_parts

    qs = _train_questions()
    missed, extra = [], []
    for q in qs:
        gold = {p.upper() for p in gold_parts(q)}
        got = {p.upper() for p in find_parts(q["question"])}
        missed += [(q["id"], p) for p in gold - got]
        extra += [(q["id"], p) for p in got - gold]
    assert not missed and not extra, f"missed={missed[:10]} false_positives={extra[:10]}"


def test_training_question_parts_resolve_to_their_doc_only(train_registry):
    """Every part a training question names resolves to its own datasheet and to no other train doc; the trap
    parts (absent from the corpus) resolve to none."""
    def hits(p):
        return {f for f, parts in train_registry.items() if any(part_match(p, dp) for dp in parts)}

    bad = []
    for q in _train_questions():
        docs = {q["doc"]} if q.get("doc") else set(q.get("docs") or [])
        for p in find_parts(q["question"]):
            h = hits(p)
            if docs:
                if not h or not h <= docs:
                    bad.append((q["id"], p, sorted(h), sorted(docs)))
            elif h:                                             # MCP4728, INA260, DS3231
                bad.append((q["id"], p, sorted(h), "absent part"))
    assert not bad, bad[:10]


def test_normalize_joins_split_i2c_and_i2s():
    from core.tokenizer import normalize, tokenize
    assert "i2c" in tokenize("Fast-mode I 2 C interface")
    assert "i2c" in tokenize("I²C-compatible serial bus")
    assert "i2s" in tokenize("I 2 S audio input")
    assert normalize("the I 2 C address") == "the I2C address"
    assert "i2c" not in tokenize("pin I 2 3 is unused")
