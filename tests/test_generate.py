"""generate.answer() with a scripted fake LLM: retry budget and the focus lines given to the model.
No Ollama is needed: retrieval, health and chat_json are monkeypatched."""
import json

import pytest

from core import generate

PIN_TEXT = ("[NX32F401] Table: Table 8. NX32F401 pin definitions (LQFP48)\nSection: 4 Pinouts and pin description\n"
            "| LQFP48 pin | Pin name | Pin type | I/O structure | Notes | Alternate functions |\n|---|---|---|---|---|---|\n"
            "| 14 | PA4 | I/O | TTa | - | SPI1_NSS, SPI3_NSS, USART2_CK, ADC1_IN4 |\n"
            "| 15 | PA5 | I/O | TTa | - | SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5 |")
FEATURES_TEXT = ("[NX32F401] Section: 1 Features\nPower supply: 1.7 V to 3.6 V application supply and I/Os\n"
                 "Up to 36 I/O ports with interrupt capability; up to 30 fast I/Os up to 42 MHz")
ORDER_TEXT = ("[NX32F401] Table: Table 90. Ordering information scheme\nSection: 8 Ordering information\n"
              "| Field | Code | Meaning |\n|---|---|---|\n| Pin count | C | 48 pins |")


def _chunk(cid, typ, text, page):
    return {"chunk_id": cid, "doc_id": 2, "type": typ, "text": text, "page_start": page, "page_end": page,
            "section": "", "doc_title": "NX32F401", "doc_path": "NX32F401_datasheet.pdf", "rank": cid,
            "bbox_json": None, "table_id": None}


@pytest.fixture
def fake(monkeypatch):
    calls = []
    script = []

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


def test_invalid_json_does_not_use_up_the_verifier_retry(fake):
    """Baseline Q03: the first reply degenerated into invalid JSON, so the verifier's hint never got a retry."""
    chunks = [_chunk(1, "table", PIN_TEXT, 2)]
    row = "15 | PA5 | I/O | TTa | - | SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5"
    calls = fake(chunks, [
        '{"evidence":[{"chunk":1,"quote":"PA5 | I/O | FT | - | - | - | - | -',                       # cut off
        {"evidence": [{"chunk": 1, "quote": row}], "found": True, "answer": "PA5: TIM2_CH1_ETR, ADC1_IN5."},   # list incomplete
        {"evidence": [{"chunk": 1, "quote": row}], "found": True, "answer": "PA5: SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5."},
    ])
    r = generate.answer("What are the alternate functions of pin PA5 on the NX32F401?")
    assert r["status"] == "verified", r.get("debug")
    assert len(calls) == 3
    assert "omits SPI1_SCK" in calls[2][-1]["content"]


def test_at_most_two_verified_attempts(fake):
    chunks = [_chunk(1, "table", PIN_TEXT, 2)]
    bad = {"evidence": [{"chunk": 1, "quote": "15 | PA5 | I/O | TTa"}], "found": True, "answer": "PA5 is pin 99."}
    calls = fake(chunks, [bad, bad, bad])
    r = generate.answer("Which LQFP48 pin number is PA5 on the NX32F401?")
    assert r["status"] == "refused" and r["stage"] == "verifier"
    assert len(calls) == 2


def test_prompt_repeats_the_pin_row_and_count_lines(fake):
    chunks = [_chunk(1, "table", ORDER_TEXT, 9), _chunk(2, "prose", FEATURES_TEXT, 1)]
    wrong = {"evidence": [{"chunk": 1, "quote": "Pin count | C | 48 pins"}], "found": True,
             "answer": "The NX32F401 has 48 GPIO pins."}
    right = {"evidence": [{"chunk": 2, "quote": "Up to 36 I/O ports with interrupt capability"}], "found": True,
             "answer": "The NX32F401 has up to 36 GPIO (I/O ports)."}
    calls = fake(chunks, [wrong, right])
    r = generate.answer("How many GPIO pins does the NX32F401 have?")
    assert r["status"] == "verified" and "36" in r["answer"], r.get("debug")
    first_user = calls[0][1]["content"]
    assert "[C2] Up to 36 I/O ports with interrupt capability;" in first_user
    assert "48 pins" not in first_user.split("Question:")[0].split("Lines in the chunks above")[1]
    retry = calls[1][-1]["content"]
    assert "48 comes from a passage that does not mention GPIO" in retry and "Up to 36 I/O ports" in retry


def test_pin_question_prompt_has_the_pin_row(fake):
    chunks = [_chunk(1, "table", PIN_TEXT, 2)]
    calls = fake(chunks, [{"evidence": [], "found": False, "answer": ""}])
    generate.answer("Which LQFP48 pin number is PA5 on the NX32F401?")
    focus = calls[0][1]["content"].split("Lines in the chunks above that state PA5:")[1]
    assert "| 15 | PA5 |" in focus and "PA4" not in focus
    json.dumps(calls)                                   # messages stay serialisable
