"""Hand-labelled part names in realworld/questions_train.json (train split only).

Every question names the part of its `doc` (or of each of its `docs`) unless it is listed in OVERRIDES.
Questions with no doc (off-topic, clarify, absent-part traps) name nothing unless overridden.
Labels are the canonical forms tokenizer.find_parts() returns (upper case; a mixed-case wildcard x kept).
"""
DOC_PART = {
    "2N7002L_onsemi.pdf": "2N7002L", "NE555_ti.pdf": "NE555", "ULN2003A_ti.pdf": "ULN2003A",
    "TXS0108E_ti.pdf": "TXS0108E", "MSP430G2553_ti.pdf": "MSP430G2553", "SST26VF064B_microchip.pdf": "SST26VF064B",
    "MCP1700_microchip.pdf": "MCP1700", "HDC1080_ti.pdf": "HDC1080", "SHT3x-DIS_sensirion.pdf": "SHT3x-DIS",
    "LM393_ti.pdf": "LM393", "MCP4725_microchip.pdf": "MCP4725", "SN74HC595_ti.pdf": "SN74HC595",
    "MAX3232_ti.pdf": "MAX3232", "ATtiny85_microchip.pdf": "ATTINY85", "STM32C011F4_st.pdf": "STM32C011F4",
    "TMP117_ti.pdf": "TMP117", "MCP6002_microchip.pdf": "MCP6002", "MCP4921_microchip.pdf": "MCP4921",
    "MCP2551_microchip.pdf": "MCP2551", "LD1117_st.pdf": "LD1117", "TPS7A20_ti.pdf": "TPS7A20",
    "TL072_ti.pdf": "TL072", "ESP32_espressif.pdf": "ESP32", "FM24CL64B_infineon.pdf": "FM24CL64B",
    "ACS712_allegro.pdf": "ACS712", "ADS1115_ti.pdf": "ADS1115", "L298_st.pdf": "L298", "M24C64_st.pdf": "M24C64",
    "LM317_ti.pdf": "LM317", "MCP9808_microchip.pdf": "MCP9808",
}
OVERRIDES = {
    "G1-031": ["ULN2003AI"],                 # 'uln2003ai operating temp range?'
    "G1-046": ["MSP430G2513"],               # a G2x13 family member, same datasheet
    "G1-083": ["SHT31"],                     # 'sht31 crc polynomial?'
    "G2-001": ["LM393B"], "G2-003": ["LM393B"],
    "G2-021": ["74HC595"],                   # '74hc595 max propagation delay ...'
    "G2-023": ["MAX3232I"],
    "G2-029": ["ATTINY85V"],
    "G2-033": ["ATTINY85", "ATTINY85-20SU"],
    "G2-039": ["STM32C011", "STM32C011F4P7"],
    "G2-076": ["MCP4728"],                   # trap: part not in corpus
    "G3-006": ["MCP6002-E/MC"],
    "G3-058": ["LD1117#33"], "G3-059": ["LD1117#33"],
    "G3-064": ["LD1117S33TR"],
    "G3-091": ["INA260"],                    # trap
    "G4-001": ["TL072H"], "G4-004": ["TL072H"], "G4-005": ["TL072H"],
    "G4-002": ["TL072M"],
    "G4-007": ["TL072C"],                    # 'tl072c'
    "G4-057": ["ACS712ELCTR-05B-T"],
    "G5-007": ["ADS1113"],
    "G5-040": ["M24C64-R"], "G5-041": ["M24C64-F"], "G5-046": ["M24C64-D"], "G5-047": ["M24C64-W"],
    "G5-075": ["DS3231"],                    # trap
}


def gold_parts(q: dict) -> list[str]:
    if q["id"] in OVERRIDES:
        return OVERRIDES[q["id"]]
    docs = [q["doc"]] if q.get("doc") else list(q.get("docs") or [])
    return [DOC_PART[d] for d in docs]
