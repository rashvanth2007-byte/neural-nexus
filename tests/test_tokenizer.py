from decimal import Decimal

import pytest

from core.tokenizer import (Vocab, canon_hex, content_terms, extract_entities, hexes, normalize, numbers,
                            specific_entities, tokenize)


# --------------------------------------------------------------------------- normalize / canon_hex
@pytest.mark.parametrize("raw, want", [
    ("0x4002 0400", "0x40020400"),
    ("0x4002_0000", "0x40020000"),
    ("0XA800_0000", "0xA8000000"),
    ("0x0000 0000", "0x00000000"),
    ("0x18", "0x18"),
    ("0xd0", "0xD0"),
])
def test_canon_hex(raw, want):
    assert canon_hex(raw) == want
    assert normalize(raw) == want


def test_canon_hex_in_context_and_ranges():
    assert normalize("GPIOB at 0x4002 0400 - 0x4002 07FF") == "GPIOB at 0x40020400 - 0x400207FF"
    assert normalize("reset value 0xA800_0000 for port A") == "reset value 0xA8000000 for port A"


def test_unicode_minus_and_dashes():
    assert normalize("−0.3 V") == "-0.3 V"           # U+2212 minus
    assert normalize("–40 to 85") == "-40 to 85"     # en dash
    assert normalize("—1") == "-1"                   # em dash


def test_unicode_micro_ohm_superscript():
    assert normalize("1.8 µA") == "1.8 uA"           # U+00B5 micro sign
    assert normalize("1.8 μA") == "1.8 uA"           # U+03BC greek mu
    assert normalize("40 kΩ") == "40 kohm"           # U+03A9 greek omega
    assert normalize("40 kΩ") == "40 kohm"           # U+2126 ohm sign
    assert normalize("I²C") == "I2C"                 # superscript two (NFKC)
    assert normalize("a  \t b") == "a b"


# --------------------------------------------------------------------------- tokenize
def test_tokenize_keeps_pin_whole():
    toks = tokenize("PA5")
    assert toks == ["pa5"], "pins must not be split into a letter root ('pa')"
    assert "pa" not in tokenize("PA15 and PB9")


def test_tokenize_register_and_parts():
    toks = tokenize("GPIOA_MODER")
    assert toks[0] == "gpioa_moder"
    assert {"gpioa", "moder"} <= set(toks)


def test_tokenize_alt_function_name():
    toks = tokenize("TIM2_CH1_ETR")
    assert "tim2_ch1_etr" in toks
    assert {"tim2", "ch1", "etr"} <= set(toks)


def test_tokenize_hex_is_one_token():
    assert tokenize("0x4002_0000") == ["0x40020000"]
    assert tokenize("0x4002 0400") == ["0x40020400"]
    assert tokenize("0XA800_0000") == ["0xa8000000"]


def test_tokenize_peripheral_root():
    toks = tokenize("SPI1")
    assert "spi1" in toks and "spi" in toks
    assert "usart" in tokenize("USART2")


def test_tokenize_io_and_stopwords():
    assert "io" in tokenize("any I/O pin")
    assert "the" not in tokenize("the pin")
    assert "the" in tokenize("the pin", drop_stopwords=False)
    assert "i2c" in tokenize("I²C interface")
    assert "ua" in tokenize("0.3 µA")


# --------------------------------------------------------------------------- numbers / hexes
def test_numbers_decimal_equality():
    assert numbers("4") == numbers("4.0") == {Decimal("4")}
    assert numbers("VDD max 4.0 V") == {Decimal("4")}


def test_numbers_ignore_identifiers():
    assert numbers("PA5 TIM1 OC1M SPI1_SCK ADC1_IN5 I2C1") == set()
    assert numbers("PA5 sinks 25 mA") == {Decimal("25")}


def test_numbers_ignore_hex():
    assert numbers("0x40020400") == set()
    assert numbers("0x4002 0400") == set()
    assert numbers("offset 0x18, 16 bits") == {Decimal("16")}


def test_numbers_unsigned_and_units():
    assert numbers("−0.3 to 4.0 V") == {Decimal("0.3"), Decimal("4.0")}
    assert numbers("1.7 V ≤ VDD ≤ 3.6 V") == {Decimal("1.7"), Decimal("3.6")}
    assert numbers("40 kΩ, 0.3 µA") == {Decimal("40"), Decimal("0.3")}


def test_hexes():
    assert hexes("base 0x4002 0400 and 0x40020400") == {"0x40020400"}
    assert hexes("chip id 0x60 at 0xd0") == {"0x60", "0xD0"}


# --------------------------------------------------------------------------- entities
def test_extract_pins():
    e = extract_entities("Compare PA5, PA15, PZ9 and PA51")
    assert e["pins"] == ["PA15", "PA5", "PA51", "PZ9"]
    assert e["parts"] == [], "pins must never be treated as part numbers"


def test_extract_parts():
    e = extract_entities("Is the NX32F401 like the STM32H743 in LQFP48? What about TIM10?")
    assert "NX32F401" in e["parts"]
    assert "STM32H743" in e["parts"]
    assert "LQFP48" not in e["parts"], "package names are not part numbers"
    assert "TIM10" not in e["parts"], "peripheral instances are not part numbers"


def test_extract_parts_short_names():
    assert extract_entities("PA5 on the NX16L0")["parts"] == ["NX16L0"]
    assert extract_entities("chip ID of the NXS280")["parts"] == ["NXS280"]


def test_extract_regs_and_acronyms():
    e = extract_entities("Which bit of TIM1_CR1 enables the counter? Set GPIOA_MODER for SPI on GPIO.")
    assert e["regs"] == ["GPIOA_MODER", "TIM1_CR1"]
    assert "SPI" in e["acronyms"] and "GPIO" in e["acronyms"]
    assert "PIN" not in e["acronyms"]


def test_extract_hex_and_specific_entities():
    e = extract_entities("What is at 0x4002 0400 on pin PA5 (GPIOA_MODER)?")
    assert e["hex"] == ["0x40020400"]
    assert specific_entities(e) == ["PA5", "0x40020400", "GPIOA_MODER"]


def test_extract_ignores_units_and_generic():
    e = extract_entities("What is the MAX current in MHz or mA for the MCU?")
    assert e["acronyms"] == []


# --------------------------------------------------------------------------- content_terms / Vocab
def test_content_terms():
    terms = content_terms("What is the maximum SPI clock frequency of the NX16L0?")
    assert terms == ["spi", "clock", "frequency"]
    assert "nx16l0" not in terms and "maximum" not in terms


def test_content_terms_drop_numbers_and_dupes():
    terms = content_terms("Is pin 5 SDO the SDO pin at 3.3 V?")
    assert "sdo" in terms and terms.count("sdo") == 1
    assert "5" not in terms and "3.3" not in terms and "pin" not in terms


def test_vocab_prefix_and_synonyms():
    v = Vocab(["frequency", "io", "spi1", "spi", "ft"])
    assert v.has("frequency") and v.has("FREQUENCY")
    assert v.has("freq"), "3+ char prefix should match"
    assert not v.has("fr"), "prefixes shorter than 3 chars must not match"
    assert v.has("gpio"), "gpio -> io synonym"
    assert v.has("tolerant"), "tolerant -> ft synonym"
    assert not v.has("bluetooth")
    assert v.has_exact("spi1") and not v.has_exact("freq")


def test_io_plural_is_one_token():
    assert tokenize("up to 30 fast I/Os") == ["up", "30", "fast", "io"]
    assert "io" in tokenize("any I/O pin")


def test_resistance_is_a_synonym_of_the_datasheet_word_resistor():
    from core.tokenizer import Vocab
    v = Vocab(["weak", "pull", "up", "equivalent", "resistor", "rpu"])
    assert v.has("resistance"), "'pull-up resistance' must not be refused when the datasheet says 'resistor'"
