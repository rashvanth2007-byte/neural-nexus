"""eval/run_eval.py helpers that run without Ollama: scoring and the thermal guard."""
from eval import run_eval


def test_wait_cool_pauses_at_hot_and_resumes_below_cool(monkeypatch):
    temps = iter([82, 79, 74, 69])
    slept = []
    monkeypatch.setattr(run_eval, "gpu_temp", lambda: next(temps))
    monkeypatch.setattr(run_eval.time, "sleep", lambda s: slept.append(s))
    run_eval.wait_cool(80, 70, log=lambda *_: None)
    assert len(slept) == 3, "kept waiting at 79 and 74 C, resumed at 69 C"


def test_wait_cool_does_nothing_below_threshold_or_without_nvidia_smi(monkeypatch):
    monkeypatch.setattr(run_eval.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("slept")))
    for t in (None, 79):
        monkeypatch.setattr(run_eval, "gpu_temp", lambda t=t: t)
        run_eval.wait_cool(80, 70, log=lambda *_: None)


def test_expected_in_scoring():
    assert run_eval.expected_in("GPIOB base address is 0x4002 0400.", "0x40020400")
    assert run_eval.expected_in("up to 36 GPIO", "36") and not run_eval.expected_in("up to 30 fast I/Os", "36")
    assert run_eval.expected_in("40 kΩ typ", "kΩ")


def test_expected_alternatives_and_multi_doc_scoring():
    assert run_eval.missing_expected("You can put 8 devices on one bus.", [["8", "eight"]]) == []
    assert run_eval.missing_expected("Up to eight devices.", [["8", "eight"], "bus"]) == ["bus"]
    q = {"doc": None, "docs": ["A.pdf", "B.pdf"], "expected_pages": {"A.pdf": [3], "B.pdf": [5, 6]}}
    both = [{"doc_path": "x/A.pdf", "page": 3}, {"doc_path": "x/B.pdf", "page": 6}]
    assert run_eval.citation_ok(both, q)
    assert not run_eval.citation_ok(both[:1], q), "a comparison must cite both parts"
    chunks = [{"doc_path": "x/A.pdf", "page_start": 2, "page_end": 3}, {"doc_path": "x/B.pdf", "page_start": 5, "page_end": 5}]
    assert run_eval.hit_at_k(chunks, q) and not run_eval.hit_at_k(chunks[:1], q)
    single = {"doc": "A.pdf", "expected_pages": [3]}
    assert run_eval.citation_ok(both, single) and run_eval.hit_at_k(chunks, single)
