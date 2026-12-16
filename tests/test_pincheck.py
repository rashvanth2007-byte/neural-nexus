"""Tier B cross-pin voltage check (core/pincheck.py): verdicts come from two table rows, never from the LLM."""
from core import pincheck

PIN = {"table_id": 1, "doc_id": 7, "caption": "Table 8. Pin definitions (LQFP48)", "section": "",
       "header": ["LQFP48 pin", "Pin name", "Pin type", "I/O structure", "Alternate functions"],
       "rows": [["14", "PA4", "I/O", "FT", "SPI1_NSS"], ["15", "PA5", "I/O", "TTa", "SPI1_SCK"],
                ["16", "PA6", "I/O", "FT", "SPI1_MISO"]]}
ABS = {"table_id": 2, "doc_id": 7, "caption": "Table 11. Voltage characteristics", "section": "Absolute maximum ratings",
       "header": ["Symbol", "Ratings", "Min", "Max", "Unit"],
       "rows": [["VDD - VSS", "External main supply voltage", "-0.3", "4.0", "V"],
                ["VIN", "Input voltage on FT pins", "VSS - 0.3", "VDD + 4.0", "V"],
                ["VIN", "Input voltage on any other pin", "VSS - 0.3", "4.0", "V"]]}


def _store(monkeypatch):
    tabs = {1: PIN, 2: ABS}
    monkeypatch.setattr(pincheck.store, "list_tables", lambda doc_id=None: [{"table_id": i, "doc_id": 7} for i in tabs])
    monkeypatch.setattr(pincheck.store, "get_table", lambda i: tabs[i])
    monkeypatch.setattr(pincheck.store, "get_doc", lambda i: {"title": "NX32F401"})


def test_limits():
    assert pincheck._limit("5.5", 3.3) == 5.5
    assert pincheck._limit("VDD + 4.0", 3.3) == 7.3
    assert pincheck._limit("VDDIO + 0.3", 1.8) == 2.1
    assert pincheck._limit("see note", 3.3) is None


def test_only_pin_voltage_questions_are_checked():
    assert pincheck.wants_check("Can I connect a 5V signal to PA5?") == 5.0
    assert pincheck.wants_check("Is pin 12 5 V tolerant?") == 5.0
    assert pincheck.wants_check("What are the alternate functions of PA5?") is None
    assert pincheck.wants_check("What is the maximum supply voltage?") is None


def test_ft_pin_takes_5v_but_other_pins_conflict(monkeypatch):
    _store(monkeypatch)
    ok = pincheck.check("Can I connect a 5V signal to PA6?", [7])
    assert ok["pincheck"]["ok"] and ok["pincheck"]["limit_v"] == 7.3 and ok["answer"].startswith("OK")
    bad = pincheck.check("Is PA5 5V tolerant?", [7])
    assert not bad["pincheck"]["ok"] and bad["answer"].startswith("No. CONFLICT") and "TTa" in bad["answer"]
    assert "4.0 V" in bad["answer"]


def test_supply_in_question_changes_the_limit(monkeypatch):
    _store(monkeypatch)
    r = pincheck.check("Can I drive PA4 with 5 V when VDD = 1.8 V?", [7])
    assert r["pincheck"]["supply_v"] == 1.8 and r["pincheck"]["limit_v"] == 5.8 and r["pincheck"]["applied_v"] == 5.0


def test_unknown_pin_falls_back_to_the_normal_pipeline(monkeypatch):
    _store(monkeypatch)
    assert pincheck.check("Can I connect 5V to PZ9?", [7]) is None
