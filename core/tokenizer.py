"""Datasheet-aware text normalisation, tokenisation and entity extraction.

Keeps hardware identifiers whole:  PA5 · 0x4002_0000 · GPIOA_MODER · STM32F407 · TIM2_CH1_ETR
and canonicalises the many ways datasheets write the same thing:
    0x4002 0400 / 0x4002_0400 / 0X40020400   -> 0x40020400
    −0.3 (unicode minus) / –0.3 (en dash)     -> -0.3
    µA / μA                                   -> uA
    I/O                                       -> io   (token form)
"""
from __future__ import annotations

import bisect
import re
import unicodedata
from decimal import Decimal, InvalidOperation

_CHAR_MAP = str.maketrans({
    "−": "-", "–": "-", "—": "-", "‐": "-", "‑": "-", "‒": "-",
    "µ": "u", "μ": "u",
    " ": " ", " ": " ", " ": " ", " ": " ",
    "Ω": "ohm", "Ω": "ohm",
    "®": "", "™": "", "©": "",
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "≤": "<=", "≥": ">=", "→": "->", "×": "x", "•": "-", "·": "-",
})

# "0x4002 0400" / "0x4002_0400" are one address; "0x2000 1024 bytes" is a hex value followed by a size
_HEX_RE = re.compile(r"\b0[xX]((?:[0-9A-Fa-f]{4}_)+[0-9A-Fa-f]{4}|[0-9A-Fa-f]{4} [0-9A-Fa-f]{4}(?!\s*(?:bytes?|bits?|[kKM]B|words?|Kbytes?)\b)|[0-9A-Fa-f]+)\b")
_TOKEN_RE = re.compile(r"0x[0-9a-f]+|[a-z][a-z0-9_]*|\d+(?:\.\d+)?")
_NUM_RE = re.compile(r"(?<![0-9a-zA-Z_.])\d+(?:\.\d+)?(?![0-9])")

PIN_RE = re.compile(r"\b(P[A-Z]\d{1,2}|GPIO\d{1,2}|IO\d{1,2})\b", re.I)
HEXTOK_RE = re.compile(r"\b0x[0-9A-F]+\b")
REG_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+\b")
PART_RE = re.compile(r"\b[A-Z]{2,}[A-Z0-9]*?\d{2,}[A-Z0-9]*\b")
ACRONYM_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,6}\b")

_NOT_PART_PREFIX = ("TIM", "ADC", "USART", "UART", "SPI", "I2C", "CAN", "GPIO", "DMA", "LPTIM", "OTG", "DAC",
                    "PWM", "LQFP", "TQFP", "QFN", "UFQFPN", "TSSOP", "SOIC", "BGA", "WLCSP", "LGA", "DIP", "IIO",
                    "VDD", "VSS", "OSC", "MCO", "RTC", "EXTI", "CC", "OC", "CH")
_UNIT_WORDS = {"MHZ", "KHZ", "HZ", "MA", "UA", "NA", "KB", "MB", "MV", "KV", "PF", "NF", "HPA", "PA", "KOHM",
               "MS", "US", "NS", "DB", "DBM", "RH", "MW", "UW"}
_GENERIC_ACRONYMS = {"IC", "MCU", "IO", "PIN", "MAX", "MIN", "TYP", "NOT", "AND", "THE", "WHAT", "IS", "OF"}

STOPWORDS = {
    "a", "an", "the", "of", "on", "in", "for", "to", "is", "are", "was", "be", "does", "do", "and", "or", "with",
    "by", "at", "it", "its", "this", "that", "what", "which", "who", "how", "when", "where", "there", "any", "as",
    "from", "into", "can", "will", "should", "me", "tell", "give", "please", "i", "you", "has", "have", "if",
}
# words that describe *how* to ask rather than *what* is asked; never treated as missing evidence
GENERIC = STOPWORDS | {
    "value", "values", "max", "maximum", "min", "minimum", "typical", "typ", "pin", "pins", "number", "many",
    "much", "connected", "between", "datasheet", "device", "chip", "part", "rating", "ratings", "absolute",
    "specification", "spec", "range", "level", "supported", "support", "used", "use", "set", "select",
    "selects", "selected", "data", "information", "about", "list", "each", "per", "all", "same", "rated",
    "allowed", "nx", "mcu", "ic", "sensor",
}
SYNONYMS = {
    "gpio": ["io", "port"], "io": ["gpio"], "i2c": ["iic", "twi"], "maximum": ["max"], "max": ["maximum"],
    "address": ["addr", "offset"], "frequency": ["freq", "clock", "mhz"], "clock": ["frequency", "sck", "scl"],
    "tolerant": ["ft"], "current": ["iio", "idd", "ma", "ua"], "voltage": ["vdd", "vin", "supply"],
    "temperature": ["ta", "tj"], "id": ["identification"], "enable": ["enables", "enabled"],
    "enables": ["enable"], "pullup": ["pull"], "resistor": ["rpu", "rpd"],
    "resistance": ["resistor", "rpu", "rpd"], "resistances": ["resistor"], "resistors": ["resistor"],
    "capacitance": ["capacitor"], "capacitor": ["capacitance"],
}
# Datasheet vocabulary: different words for the same thing across vendors (TI, Microchip, ST, Espressif, Bosch,
# Sensirion, Allegro, onsemi, Infineon). Question word -> words a datasheet may use instead. Single tokens only
# (tokenize splits 'free-air' into 'free' 'air'); context-limited pairs (sleep vs deep sleep, gain vs sensitivity,
# vdd vs vcc on one chip) are left out on purpose.
_DATASHEET_SYNONYMS = {
    # pins / signals
    # (MOSI/SDI/DIN and MISO/SDO/DOUT are left out: on I2C sensors SDO/SDI select the address, not SPI data)
    "sclk": ["sck"], "sck": ["sclk"], "cs": ["ss", "nss"], "ss": ["cs", "nss"], "nss": ["cs", "ss"],
    "reset": ["rst", "nrst", "mclr"], "rst": ["reset", "nrst"], "nrst": ["reset", "rst"], "mclr": ["reset"],
    "interrupt": ["irq", "int"], "irq": ["interrupt"], "twi": ["i2c"], "iic": ["i2c"],
    # power
    "supply": ["vdd", "vcc", "vs"],
    "quiescent": ["iq", "ignd"], "iq": ["quiescent"], "ignd": ["quiescent", "ground"],
    "dropout": ["headroom", "vdo"], "headroom": ["dropout"], "psrr": ["ripple"], "ripple": ["psrr"],
    "uvlo": ["undervoltage"], "undervoltage": ["uvlo"], "consumption": ["idd", "icc"],
    # temperature
    "ambient": ["free", "ta"], "junction": ["tj"], "tj": ["junction"], "storage": ["tstg"], "tstg": ["storage"],
    # timing
    "propagation": ["tpd", "tphl", "tplh"], "tpd": ["propagation"], "setup": ["tsu"], "tsu": ["setup"],
    # protection
    "overtemperature": ["thermal", "tsd"], "tsd": ["thermal", "overtemperature"],
    "overcurrent": ["ilim"], "ilim": ["overcurrent"], "esd": ["electrostatic", "hbm"], "electrostatic": ["esd"],
    # states / modes
    "impedance": ["tri"], "tri": ["impedance"], "tristate": ["tri", "impedance"],
    "standby": ["shutdown"], "shutdown": ["standby"], "pulldown": ["pull"], "collector": ["drain"],
    # packages (TI package codes)
    "dbv": ["sot"], "pw": ["tssop"],
    # parameter words
    "minimum": ["min"], "min": ["minimum"], "typical": ["typ"], "typ": ["typical"], "nominal": ["nom"],
    "nom": ["nominal"],
}
for _k, _vs in _DATASHEET_SYNONYMS.items():
    SYNONYMS[_k] = list(dict.fromkeys(SYNONYMS.get(_k, []) + _vs))


def canon_hex(text: str) -> str:
    return _HEX_RE.sub(lambda m: "0x" + re.sub(r"[ _]", "", m.group(1)).upper(), text)


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")
    t = t.translate(_CHAR_MAP)
    t = re.sub(r"\b[Ww]i[-\s]?[Ff]i\b", "WiFi", t)          # "Wi-Fi" is one interface, not "wi" + "fi"
    t = re.sub(r"\bI ?2 ?([CS])\b", r"I2\1", t)              # PDF text often splits I²C / I²S into "I 2 C"
    t = canon_hex(t)
    return re.sub(r"[ \t]+", " ", t)


def _expand(tok: str, out: list[str]) -> None:
    out.append(tok)
    if "_" in tok:
        out.extend(p for p in tok.split("_") if p)
    m = re.fullmatch(r"([a-z]{2,})(\d+)", tok)
    if m and not re.fullmatch(r"p[a-z]\d{1,2}", tok):
        out.append(m.group(1))                     # spi1 -> spi, tim1 -> tim, usart2 -> usart


def tokenize(text: str, drop_stopwords: bool = True) -> list[str]:
    t = normalize(text).lower()
    t = re.sub(r"\bi/os?\b", "io", t)                      # I/O and I/Os are one token
    out: list[str] = []
    for tok in _TOKEN_RE.findall(t):
        if drop_stopwords and tok in STOPWORDS:
            continue
        _expand(tok, out)
    return out


def stem(tok: str) -> str:
    """Light, symmetric suffix folding for ranking and term lookup: packages / package -> packag, operating /
    operate -> operat, rates / rated -> rat, addresses -> address. Only plain words of 5+ letters;
    identifiers (spi1, gpioa_moder, 0x40) are never changed. Not a linguistic stemmer: both the question and the
    datasheet go through it, so only consistency matters."""
    if len(tok) < 5 or not tok.isalpha():
        return tok
    t = tok
    if t.endswith("ies") and len(t) > 5:
        t = t[:-3] + "y"
    elif t.endswith("s") and not t.endswith(("ss", "us", "is")):
        t = t[:-1]
    for suf in ("ing", "ed"):
        if t.endswith(suf) and len(t) - len(suf) >= 3:
            t = t[:-len(suf)]
            break
    if t.endswith("e") and len(t) > 3:
        t = t[:-1]
    return t


def numbers(text: str) -> set[Decimal]:
    """Unsigned numeric literals in text, as Decimals (so 4 == 4.0). Hex is excluded."""
    t = normalize(text)
    t = HEXTOK_RE.sub(" ", t)
    t = re.sub(r"\b[A-Za-z_]+\d+[A-Za-z0-9_]*", " ", t)     # identifiers like PA5, TIM1, OC1M are not numbers
    vals = set()
    for m in _NUM_RE.findall(t):
        try:
            vals.add(Decimal(m))
        except InvalidOperation:
            pass
    return vals


def hexes(text: str) -> set[str]:
    return {h.upper().replace("0X", "0x") for h in HEXTOK_RE.findall(normalize(text).replace("0X", "0x"))}


def _is_part(tok: str) -> bool:
    """Legacy filter for PART_RE matches (kept for callers of the old API); see is_part_name()."""
    if PIN_RE.fullmatch(tok) or tok.upper() in _UNIT_WORDS:
        return False
    return not tok.upper().startswith(_NOT_PART_PREFIX)


# --------------------------------------------------------------------------- part numbers
# A part name is a "core" (letters+digits, e.g. STM32F407, 24LC256, A4988, SHT3x) optionally followed by
# ordering / variant segments joined with - / # (M24C64-R, MCP1700T-3302E/TT, LD1117#33, ESP32-C3).
_WORD_RE = re.compile(r"(?<![A-Za-z0-9_.])[A-Za-z0-9]+(?:[-/#][A-Za-z0-9]+)*(?![A-Za-z0-9_]|\.\d)")
# 'bme 280', 'LM 317': a known vendor prefix, a space, then the number. Only these prefixes: 'at 125' / 'max 1000'
# are ordinary words followed by a value.
_SPACED_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(ADS|ADXL|BME|BMP|BMI|BQ|DRV|HDC|INA|LIS|LM|LMV|LTC|MCP|MPU|NE|OPA|PCA|PCF|PCM|SHT|"
    r"TL|TLV|TMP|TPS|TXS|ULN|ACS|BSS|SST)\s(\d{3,5}[A-Za-z]{0,2})(?![A-Za-z0-9_]|\.\d)", re.I)
_SPACED_NEXT_UNIT = re.compile(r"\s*(?:%|°|(?:[munpkKMG]?(?:V|A|W|Hz|s|F|ohm|bytes?|bits?|B|C)|mA|uA)\b)", re.I)

_PERIPH_RE = re.compile(r"(?:TIM|LPTIM|ADC|DAC|USART|UART|LPUART|SPI|I2C|I2S|CAN|FDCAN|GPIO|DMA|OTG|PWM|EXTI|CC|OC|"
                        r"CH|OSC|MCO|RTC|IIO|USB|SDIO|SDMMC|QSPI|COMP|OPAMP|LPTMR|TC|TCC|SERCOM|USCI|EUSCI|"
                        r"WDT|IWDG|WWDG|AIN|AN|OUT|IN|SENSE|VBB|EN)\d{1,2}[A-Z]*")
_PACKAGE_RE = re.compile(r"(?:LQFP|TQFP|QFP|QFN|VQFN|WQFN|UQFN|XQFN|X2QFN|VFQFPN|UFQFPN|TSSOP|HTSSOP|MSOP|VSSOP|SSOP|"
                         r"SOIC|SOP|SO|SOT|SC|TO|DIP|PDIP|SPDIP|CDIP|BGA|UFBGA|LFBGA|TFBGA|FBGA|WLCSP|CSP|LGA|DFN|"
                         r"TDFN|UDFN|UFDFPN|WSON|VSON|SON|USON|MULTIWATT|POWERSO|PENTAWATT|SOD|SMD|PLCC|ECOPACK|"
                         r"DPAK|D2PAK|DSBGA|LFCSP|MLF|MLP)\d+[A-Z]?")
_STANDARD_RE = re.compile(r"(?:RS|EIA|TIA|ISO|IEC|EN|JESD|IEEE|UL|CISPR|SESIP|ANSI|ASTM|MIL|ITU)\d+[A-Z]*|Q\d{3}|J\d{4}"
                          r"|PT\d{2,4}|RV(?:32|64)[A-Z]*|L106|LX\d+|ARMV\d+[A-Z]*|DDR\d+|LPDDR\d+")
_DOCNUM_RE = re.compile(r"S[LBNCGPW][A-Z]{2,3}\d{2,3}[A-Z]{0,2}|DS\d{5,}[A-Z]?|DOCID\d+|AN\d{3,}|BRD\d+|UM\d{3,}|RM\d{3,}")
_SUPPLY_RE = re.compile(r"(?:VDD|VSS|VCC|VEE|VIN|VOUT|VBAT|VREF|VBUS|AVDD|DVDD|VDDA|VDDIO|IDD|ICC)[A-Z0-9]*")
_PIN2_RE = re.compile(r"P[A-Z]{1,2}\d{1,2}|GPIO\d{1,3}|IO\d{1,2}|[A-Z]\d")
# words that may follow a part after a hyphen ('ESP32-based') but are not part of its name
_SUFFIX_STOP = {"TO", "AND", "OR", "VS", "IN", "ON", "OF", "FOR", "THE", "PIN", "PINS", "BIT", "BITS", "LIKE", "STYLE",
                "BASED", "TYPE", "SERIES", "FAMILY", "COMPATIBLE", "EQUIVALENT", "ONLY", "SPECIFIC", "MODULE", "BOARD",
                "DEVICE", "DEVICES", "CHIP", "SENSOR", "DATASHEET", "CLONE", "VERSION", "VERSIONS", "PACKAGE", "LEAD",
                "CHANNEL", "SIDE", "LEVEL", "WIDE", "MODE", "INPUT", "OUTPUT", "A", "AN", "IS", "AT"}
_STANDARD_CONTEXT = {"ASTM", "ISO", "IEC", "IEEE", "JESD", "JESD22", "EIA", "TIA", "AEC", "ANSI", "MIL", "UL", "EN",
                     "SAE", "DIN", "ITU", "JEDEC", "CISPR"}
_DIGIT_START_BAD_LETTERS = {"X", "V", "A", "W", "K", "M", "S", "B", "KB", "MB", "GB", "KHZ", "MHZ", "GHZ", "HZ", "MA",
                            "UA", "MV", "UV", "NS", "US", "MS", "DB", "PF", "NF", "UF", "KV", "MW", "UW", "C", "F", "R",
                            "VDC", "VAC", "KOHM", "OHM", "BIT", "BITS"}


def _core_ok(core: str) -> bool:
    """Is an upper-cased alphanumeric core shaped like a part number (not a pin, package, unit, register...)?"""
    if not re.search(r"\d", core) or not re.fullmatch(r"[A-Z0-9]+", core):
        return False
    if core[0].isdigit():
        # 24LC256, 2N7002L, 74HC595, 74LVC1G14; not 3V3, 2x3, 128x64, 100kHz, 4K7, 0x40, 2OUT
        # a unit-like middle (2V7002L, 24C256) needs 3+ more digits, so 5V10 / 1A10 / 12V24 are not parts
        m = re.fullmatch(r"[1-9]\d{0,2}([A-Z]{1,5})(\d[A-Z0-9]*)", core)
        if not m or set(m.group(1)) == {"X"}:
            return False
        tail_digits = len(re.findall(r"\d", m.group(2)))
        return tail_digits >= (3 if m.group(1) in _DIGIT_START_BAD_LETTERS else 2)
    for rx in (_PIN2_RE, _PERIPH_RE, _PACKAGE_RE, _STANDARD_RE, _DOCNUM_RE, _SUPPLY_RE):
        if rx.fullmatch(core):
            return False
    if core in _UNIT_WORDS:
        return False
    lead = len(re.match(r"[A-Z]*", core).group(0))
    digits = len(re.findall(r"\d", core))
    if lead >= 2 and digits >= 2:
        return True                                            # STM32F407, NE555, NX16L0, ADS111X
    if lead == 1:
        run = len(re.match(r"\d*", core[1:]).group(0))
        return run >= 3 or (digits >= 4 and run >= 2)          # A4988, L298, M24C64; not N20, X20A, U1
    # one digit: LIS3DH, SHT3X; not OC1M, UCA0RXD, AIN2, TCCR1B, LPDDR4
    return bool(re.fullmatch(r"[A-Z]{3,}[1-9](?:[A-Z]{2,3}|X)", core))


def _canon(word: str) -> str:
    """Upper-case a part name, keeping a lowercase wildcard x when the writer used mixed case (SNx4HC595)."""
    if not re.search(r"[A-Z]", word):
        return word.upper()
    return "".join(c if c == "x" else c.upper() for c in word)


def _slash_expand(name: str) -> list[str] | None:
    """'MCP6001/1R/1U/2/4' -> MCP6001, MCP6001R, MCP6001U, MCP6002, MCP6004; 'ATtiny25V/45V/85V'; 'MCP3004/3008';
    'SST26VF064B/064BA'; 'STM32C011x4/x6'. None when the slash is not a list ('MCP6002-E/MC', 'ATtiny45/V')."""
    items = name.split("/")
    base, out = items[0], [items[0]]
    m = re.fullmatch(r"(.*?)(\d+)([A-Za-z]*)", base)
    for it in items[1:]:
        if is_part_name(it) and len(it) >= 4 and not it[0].isdigit():
            out.append(it)                                     # 24AA256/24LC256: full names
        elif it[0].isdigit() and m and re.fullmatch(r"\d+[A-Za-z]{0,2}", it):
            d = re.match(r"\d+", it).group(0)
            digits = m.group(2)
            if len(d) > len(digits):
                return None
            out.append(m.group(1) + digits[: len(digits) - len(d)] + it)
        elif len(it) <= 3 and len(it) < len(base) and re.search(r"\d", it) and all(
                (a.isdigit() == b.isdigit()) and a.isalnum() for a, b in zip(it, base[-len(it):])):
            out.append(base[: -len(it)] + it)                  # STM32C011x4/x6
        else:
            return None
    return out


def is_part_name(word: str) -> bool:
    """True if `word` (one name, as printed) is shaped like a part number."""
    core = re.split(r"[-/#]", word, 1)[0].upper()
    return _core_ok(core)


def _scan_parts(text: str) -> list[tuple[str, int, int]]:
    """(name as printed, start, end) for every part name in text; slash lists are expanded."""
    t = normalize(text)
    out: list[tuple[str, int, int]] = []
    for m in _WORD_RE.finditer(t):
        word = m.group(0)
        segs = re.split(r"([-/#])", word)
        core = segs[0]
        if not _core_ok(core.upper()):
            continue
        prev = re.findall(r"[A-Za-z0-9]+", t[max(0, m.start() - 12):m.start()])
        if prev and prev[-1].upper() in _STANDARD_CONTEXT and not t[max(0, m.start() - 2):m.start()].strip(" -"):
            continue                                           # 'ASTM E1112', 'AEC Q100'
        name = core
        i = 1
        while i < len(segs) - 1:
            sep, seg = segs[i], segs[i + 1]
            up = seg.upper()
            if sep == "/" and is_part_name(seg) and len(seg) >= 4 and not seg[0].isdigit():
                break                                          # 'HDC1080/SHT31' is two parts (split below)
            if not re.search(r"\d", seg) and (up in _SUFFIX_STOP or (len(seg) > 5 and not seg.isupper())):
                break                                          # 'ESP32-based', 'NE555-compatible'
            name += sep + seg
            i += 2
        rest = word[len(name):]
        names = [name]
        if "/" in name:
            names = _slash_expand(name) or [name]
        for n in names:
            out.append((n, m.start(), m.end()))
        for extra in re.split(r"/", rest)[1:]:
            if is_part_name(extra) and len(extra) >= 4:
                out.append((extra, m.start(), m.end()))
    for m in _SPACED_RE.finditer(t):
        if _SPACED_NEXT_UNIT.match(t, m.end()):
            continue                                           # 'lm 317 V'? a value, not a part
        name = m.group(1) + m.group(2)
        if _core_ok(name.upper()):
            out.append((name, m.start(), m.end()))
    return out


def find_parts(text: str) -> list[str]:
    """Part numbers named in a question, canonical (upper case; a mixed-case wildcard x is kept):
    'ne555' -> NE555, 'bme 280' -> BME280, 'M24C64-R', 'SHT3x-DIS', 'MCP6002-E/MC', 'LD1117#33'."""
    return sorted({_canon(n) for n, _s, _e in _scan_parts(text)})


# ---- matching
_DISTINCT_LINE_RE = re.compile(r"[A-Z]\d(?:[A-Z]{1,2}\d+[A-Z0-9]*)?")    # ESP32 + C3 / C3FH4 / S3R8: another chip
_DISTINCT_SUFFIX = {"LV", "HV"}                                          # LM358LV, LM317HV: separate devices
_GRADE_LETTERS = set("CIENPDT")                                          # temp grade / package / tape-and-reel letters


def _pkey(name: str) -> tuple[str, set]:
    """Matching key: upper case, separators removed, wildcard x -> '?'. Also the key positions that followed a
    separator ('M24C64-R' -> {6}). '#' is kept (LD1117#33 means LD1117 + voltage code 33)."""
    s = unicodedata.normalize("NFKC", name or "").strip()
    if not re.search(r"[A-Z]", s):
        s = s.upper()                                          # all-lowercase typing: no case-coded wildcards
    chars, seps, pend = [], set(), False
    for ch in s:
        if ch == "#":
            chars.append("#")
            pend = False
        elif ch.isalnum() and ch.isascii():
            if pend and chars:
                seps.add(len(chars))
            chars.append(ch)
            pend = False
        else:
            pend = True
    key = []
    for i, ch in enumerate(chars):
        wild = ch == "x" or (ch == "X" and i > 0 and (chars[i - 1].isdigit() or key[i - 1] == "?"))
        key.append("?" if wild else ch.upper())
    return "".join(key), seps


def _wm(a: str, b: str) -> bool:
    return len(a) == len(b) and all(x == y or x == "?" or y == "?" for x, y in zip(a, b))


def _rest_ok(base: str, rest: str, after_sep: bool, longer_is_query: bool, lenient: bool = False) -> bool:
    if not rest:
        return True
    if rest[0] == "#":
        return True                                            # LD1117#33
    if rest[0] == "?" or (rest[0].isdigit() and not after_sep):
        return False                                           # LM35 vs LM358, TL07 vs TL07x (ATtiny85-20SU is fine)
    if re.fullmatch(r"[A-Z]+\d+", base) and _DISTINCT_LINE_RE.fullmatch(rest):
        return False                                           # ESP32 vs ESP32-C3 (a different chip)
    if rest in _DISTINCT_SUFFIX:
        return False
    if len(rest) == 1 and longer_is_query and not after_sep and not lenient and rest not in _GRADE_LETTERS:
        return False                                           # LM317A is a separate grade of LM317
    return True


def _pm(a: str, b: str, lenient: bool = False) -> bool:
    A, sa = _pkey(a)
    B, sb = _pkey(b)
    if not A or not B:
        return False
    if _wm(A, B):
        return True
    if min(len(A), len(B)) < 4:
        return False
    if len(A) > len(B) and _wm(A[:len(B)], B):
        return _rest_ok(B, A[len(B):], len(B) in sa, True, lenient)
    if len(B) > len(A) and _wm(B[:len(A)], A):
        return _rest_ok(A, B[len(A):], len(A) in sb, False, lenient)
    return False


def _strip_maker(key_name: str) -> str | None:
    """'SN74HC595' -> '74HC595', 'SNx4HC595' -> 'x4HC595' (1-3 letter maker prefix before a digit/wildcard)."""
    m = re.match(r"[A-Za-z]{1,3}?(?=\d|x)", key_name.replace("-", ""))
    return key_name.replace("-", "")[m.end():] if m else None


def part_match(query_part: str, doc_part: str) -> bool:
    """Does a part named in a question refer to (a device covered by) a part a datasheet registers?

    Exact after normalising case / spaces / hyphens; 'x' wildcards (MSP430G2x53, SNx4HC595, TL07x, SHT3x);
    slash lists (MCP6001/1R/1U/2/4); ordering-code and variant suffixes of the same base (ST3485EBDR -> ST3485EB,
    MCP1700T-3302E/TT -> MCP1700, LD1117#33 / LD1117V33 -> LD1117, M24C64-R -> M24C64); a less specific query
    name matches the more specific doc name (ULN2003 -> ULN2003A). Never: a different number (LM35 / LM358,
    MCP4725 / MCP4728, INA219 / INA226), another letter grade (24LC256 / 24AA256, LM317A / LM317) or another
    chip line (ESP32 / ESP32-C3)."""
    return _part_match(query_part, doc_part, lenient=False)


def _part_match(query_part: str, doc_part: str, lenient: bool = False) -> bool:
    qs = (_slash_expand(query_part) if "/" in query_part else None) or [query_part]
    ds = (_slash_expand(doc_part) if "/" in doc_part else None) or [doc_part]
    for q in qs:
        for d in ds:
            if _pm(q, d, lenient):
                return True
            # a part typed without its maker prefix: 74HC595 ~ SN74HC595 / SNx4HC595, 24C64 ~ M24C64
            if q[:1].isdigit() and not d[:1].isdigit():
                sd = _strip_maker(d)
                if sd and _pm(q, sd, lenient):
                    return True
            elif d[:1].isdigit() and not q[:1].isdigit():
                sq = _strip_maker(q)
                if sq and _pm(sq, d, lenient):
                    return True
    return False


def _part_pieces(parts) -> set[str]:
    out = set()
    for p in parts:
        out.add(p.upper())
        out |= {s.upper() for s in re.split(r"[-/#\s]", p) if s}
    return out


def extract_entities(question: str) -> dict:
    q = normalize(question)
    pins = sorted({p.upper() for p in PIN_RE.findall(q)})
    hx = sorted(hexes(q))
    regs = sorted({r for r in REG_RE.findall(q)})
    parts = find_parts(q)                                      # 'stm32h743', 'ne555', '24LC256', 'SHT3x-DIS'
    pieces = _part_pieces(parts)
    acr = sorted({a for a in ACRONYM_RE.findall(q)
                  if a not in _GENERIC_ACRONYMS and a.upper() not in _UNIT_WORDS
                  and not PIN_RE.fullmatch(a) and a.upper() not in pieces and not a.isdigit()})
    return {"pins": pins, "hex": hx, "regs": regs, "parts": parts, "acronyms": acr}


def specific_entities(ents: dict) -> list[str]:
    """Entities that MUST exist in the datasheet for the question to be answerable."""
    return [*ents["pins"], *ents["hex"], *ents["regs"]]


def content_terms(question: str) -> list[str]:
    ents = extract_entities(question)
    parts = {p.lower() for p in ents["parts"]}
    for p in ents["parts"]:                                    # 'SHT3x-DIS' -> sht3x, dis; 'bme 280' -> bme
        parts |= set(tokenize(p, drop_stopwords=False))
    q = normalize(question)
    for m in _SPACED_RE.finditer(q):
        if (m.group(1) + m.group(2)).upper() in ents["parts"]:
            parts.add(m.group(1).lower())
    seen, out = set(), []
    for tok in tokenize(question):
        if tok in GENERIC or tok in parts or tok.isdigit() or len(tok) < 2 or tok in seen:
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?", tok):
            continue
        seen.add(tok)
        out.append(tok)
    return out


class Vocab:
    """Token set with prefix lookup, used for 'does this term exist in the corpus' checks."""

    def __init__(self, tokens):
        self.set = set(tokens)
        self.sorted = sorted(self.set)
        self._stems: set | None = None

    def has(self, term: str) -> bool:
        term = term.lower()
        if term in self.set:
            return True
        if len(term) >= 3:
            i = bisect.bisect_left(self.sorted, term)
            if i < len(self.sorted) and self.sorted[i].startswith(term):
                return True
        return any(s in self.set for s in SYNONYMS.get(term, []))

    def has_word(self, term: str) -> bool:
        """has(), or the same word in another inflection ('packages' ~ 'package', 'pulling' ~ 'pull')."""
        if self.has(term):
            return True
        st = stem(term.lower())
        if self._stems is None:
            self._stems = {stem(t) for t in self.set}
        return st in self._stems

    def has_exact(self, term: str) -> bool:
        return term.lower() in self.set

    def has_ident(self, term: str) -> bool:
        """Exact token, or an identifier built on it: spi -> spi1 / spi1_sck, gpio -> gpioa_moder.
        Unlike has(), 'can' does not match 'cannot'."""
        term = term.lower()
        if term in self.set or any(s in self.set for s in SYNONYMS.get(term, [])):
            return True
        pat = re.compile(rf"{re.escape(term)}[a-z]?(?:\d|_|$)")
        i = bisect.bisect_left(self.sorted, term)
        while i < len(self.sorted) and self.sorted[i].startswith(term):
            if pat.match(self.sorted[i]):
                return True
            i += 1
        return False
