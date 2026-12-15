"""Yes/no false-refusal fixes: retry hints, and 'No' answered from the datasheet's own negated sentence."""
from core.generate import _denial, _rescue_no, _yesno_hint

NO_WORDS = "'no' must say what the datasheet states, in its words: \"...\""


def test_denial_keeps_the_sentence_a_pronoun_refers_to():
    row = ("| 2 | GPIO pins 34-39 are input-only. These pins do not feature an output driver or internal "
           "pull-up/pull-down circuitry. |")
    assert _denial(row) == ("No. GPIO pins 34-39 are input-only. These pins do not feature an output driver or "
                            "internal pull-up/pull-down circuitry.")


def test_denial_needs_a_negation_in_the_row():
    assert _denial("| VCC | Supply voltage | 4.5 | 16 | V |") is None


def test_yesno_hints_only_for_yesno_questions():
    v = {"issues": [NO_WORDS]}
    assert "Keep the answer 'No'" in _yesno_hint("Can GPIO34 drive an output?", v)
    assert _yesno_hint("What is the supply range?", v) == ""
    assert "start with Yes or No" in _yesno_hint("Is it rated for 100 V?", {"issues": ["other"]})


def _attempt(answer, issues, row=None):
    return {"answer": answer, "verify": {"ok": False, "issues": issues, "no_row": row}}


def test_rescue_only_for_a_no_rejected_solely_for_its_wording():
    row = {"chunk_index": 0, "text": "| 2 | These pins do not feature an output driver. |"}
    # a 'Yes' answer, or a 'No' with any other problem, is never rescued
    assert _rescue_no("Can it?", [_attempt("Yes, it can.", [NO_WORDS], row)], []) is None
    assert _rescue_no("Can it?", [_attempt("No, it cannot.", [NO_WORDS, "5 is not in the quoted source text"], row)],
                      []) is None
    assert _rescue_no("Can it?", [_attempt("No, it cannot.", [NO_WORDS], None)], []) is None
