"""Round 2 (agent A): run_eval --capture records and tools/replay_verify (offline re-verification). Synthetic data."""
import json
import sys
from pathlib import Path

from eval import run_eval

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import replay_verify as R  # noqa: E402

CHUNK = {"type": "table", "doc_id": 1, "doc": "qv7720.pdf", "pages": [5], "chunk_id": 7,
         "text": "[QV7720] Table: Electrical characteristics\nSection: 6.5 Electrical Characteristics\n"
                 "| Symbol | Parameter | Min | Typ | Max | Unit |\n|---|---|---|---|---|---|\n"
                 "| IQ | Quiescent current | - | 1.8 | 4.5 | µA |"}
Q = {"id": "S-001", "question": "What is the maximum quiescent current of the QV7720?", "qtype": "min_typ_max",
     "answerable": True, "expected": ["4.5", "uA"], "doc": "qv7720.pdf"}


def _rec(*answers, ok_last=True):
    atts = [{"answer": a, "found": True, "error": None, "ok": ok_last if k == len(answers) - 1 else False,
             "evidence": [{"chunk": 1, "quote": "IQ | Quiescent current | - | 1.8 | 4.5 | µA"}]}
            for k, a in enumerate(answers)]
    return Q | {"chunks": [CHUNK], "presented": True, "groups": [], "attempts": atts}


def test_capture_record_pairs_raw_text_with_attempts():
    res = {"retrieval": {"chunks": [CHUNK]},
           "debug": {"attempts": [{"answer": "4.5 µA", "evidence": [], "found": True, "verify": {"ok": True}}]}}
    rec = run_eval.capture_record(Q, res, {"mode": "hybrid", "status": "answered", "correct": True}, ['{"answer": "4.5 µA"}'])
    assert rec["attempts"][0]["text"] == '{"answer": "4.5 µA"}' and rec["raw_calls"] is None
    assert rec["chunks"][0]["text"] and rec["chunks"][0]["stored_text"] == CHUNK["text"]
    json.dumps(rec)                                         # one JSON line per question


def test_replay_uses_the_gold_rule_and_current_verifier():
    assert R.replay(_rec("The maximum quiescent current is 4.5 µA."))["outcome"] == "accepted-correct"
    # the captured run accepted a typical value for a max question; the current verifier would retry
    assert R.replay(_rec("The quiescent current is 1.8 µA (Typ)."))["outcome"] == "would-retry"
    # the first rejected, the second accepted
    assert R.replay(_rec("1.8 µA", "The maximum quiescent current is 4.5 µA."))["outcome"] == "accepted-correct"


def test_replay_counts_false_refusals():
    rec = _rec("The maximum quiescent current is 4.5 µA.")
    out = R.replay(rec, verify_fn=lambda *a, **k: {"ok": False, "issues": ["x"]})
    assert out["outcome"] == "would-retry"
    rec["attempts"] = rec["attempts"] * 2
    out = R.replay(rec, verify_fn=lambda *a, **k: {"ok": False, "issues": ["x"]})
    assert out["outcome"] == "rejected-correct"


def test_replay_not_found_and_invalid_json():
    rec = _rec("x")
    rec["attempts"] = [{"error": "invalid JSON", "answer": ""}, {"answer": "", "found": False}]
    assert R.replay(rec)["outcome"] == "not-found"
