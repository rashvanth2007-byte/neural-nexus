"""Gold-set evaluation: BM25-only vs vector-only vs hybrid.

    python -m eval.run_eval                              # full run (needs the LLM in Ollama)
    python -m eval.run_eval --retrieval-only             # fast: retrieval + gates only, no LLM / GPU
    python -m eval.run_eval --modes hybrid --limit 5
    python -m eval.run_eval --ids Q01,Q18 --modes hybrid,bm25
    python -m eval.run_eval --modes hybrid --model qwen3:4b --out ../eval/results_qwen3-4b.json
    NN_DATA_DIR=../realworld/store python -m eval.run_eval --modes hybrid \
        --questions ../realworld/questions_all.json --pdf-dir ../realworld/downloads --split train \
        --max-temp 75 --resume-temp 65 --out ../realworld/results_train.json --resume

Question format: "expected" items are strings, or lists of alternatives (any one must appear); "docs" and
"expected_pages" as {file: [pages]} mark a multi-document question (every doc must be retrieved and cited).

Metrics per mode
  answer_accuracy        answerable Qs with status "verified" AND every expected string in the answer
                         (normalised + lowercased; numbers compared as Decimals, hex compared canonically)
  citation_page_accuracy answerable Qs with a citation on an expected page of the right PDF
  retrieval_hit_at_5     answerable Qs where a retrieved chunk of the right PDF covers an expected page
  correct_refusal_rate   unanswerable Qs refused
  false_refusal_rate     answerable Qs refused
  hallucinations         verified answers missing an expected string (answerable) or any verified answer
                         to an unanswerable question; target 0
  latency p50 / p95      end-to-end per question

Writes core.config.RESULTS_FILE (or --out) and prints a markdown table plus every failure.

--capture <file.jsonl> also appends, per question, everything needed to replay the verifier offline
(tools/replay_verify.py): the exact context chunks given to the model (id, doc, pages, type, text), the compare
groups, and for every attempt the raw model output text, the parsed answer and evidence, and the verdict.
Calls are strictly sequential to keep GPU load modest.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

if __package__ in (None, ""):                                    # allow `python eval/run_eval.py`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import core  # noqa: E402,F401  (installs the offline shield)
from core import config, llm, store  # noqa: E402
from core.tokenizer import hexes, normalize, numbers  # noqa: E402

SYNTHETIC_DIR = config.PROJECT_ROOT / "testdata" / "synthetic"
MODES = ("hybrid", "bm25", "vector")


# --------------------------------------------------------------------------- scoring helpers
def _fname(chunk_or_cite: dict) -> str:
    p = chunk_or_cite.get("doc_path") or ""
    return Path(p).name if p else ""


def expected_in(answer: str, exp: str) -> bool:
    """True if the expected gold string occurs in the answer (normalised, case-insensitive)."""
    e = normalize(str(exp)).strip()
    if re.fullmatch(r"0x[0-9A-Fa-f]+", e):
        want = int(e, 16)
        return any(int(h, 16) == want for h in hexes(answer))
    if re.fullmatch(r"\d+(?:\.\d+)?", e):
        try:
            if Decimal(e) in numbers(answer):
                return True
        except InvalidOperation:
            pass
    a = normalize(answer).lower()
    pat = r"(?<![a-z_])" + re.escape(e.lower()) + r"(?![a-z0-9_])"
    return re.search(pat, a) is not None


def missing_expected(answer: str, expected: list) -> list:
    """Expected items not in the answer; an item that is a list is a set of alternatives (any one)."""
    return [e for e in expected
            if not any(expected_in(answer or "", a) for a in (e if isinstance(e, list) else [e]))]


def expected_pages_by_doc(q: dict) -> dict[str, set]:
    """{file: {pages}}; "expected_pages" is a list for one doc or a {file: [pages]} dict for several."""
    pages = q.get("expected_pages") or []
    if isinstance(pages, dict):
        return {d: set(ps) for d, ps in pages.items()}
    return {q.get("doc"): set(pages)} if q.get("doc") else {}


def citation_ok(citations: list[dict], q: dict) -> bool:
    want = expected_pages_by_doc(q)
    return bool(want) and all(any(c.get("page") in ps and _fname(c) == d for c in citations or [])
                              for d, ps in want.items())


def hit_at_k(chunks: list[dict], q: dict, k: int = 5) -> bool:
    want = expected_pages_by_doc(q)
    top = (chunks or [])[:k]
    return bool(want) and all(any(_fname(c) == d and any(c["page_start"] <= p <= c["page_end"] for p in ps)
                                  for c in top) for d, ps in want.items())


def pct(values: list[float], p: float):
    if not values:
        return None
    v = sorted(values)
    return v[max(0, min(len(v) - 1, math.ceil(p / 100 * len(v)) - 1))]


def _rate(num: int, den: int):
    return round(num / den, 3) if den else None


def _retrieved_summary(chunks: list[dict]) -> list[dict]:
    return [{"rank": c.get("rank"), "doc": _fname(c), "pages": [c["page_start"], c["page_end"]], "type": c.get("type"),
             "score": c.get("score"), "bm25_rank": c.get("bm25_rank"), "vec_rank": c.get("vec_rank"),
             "cosine": c.get("cosine"), "coverage": c.get("coverage")} for c in chunks or []]


def _verify_issues(res: dict) -> list[str]:
    out = []
    for a in (res.get("debug") or {}).get("attempts") or []:
        v = a.get("verify") if isinstance(a, dict) else None
        if v and v.get("issues"):
            out += v["issues"]
        elif isinstance(a, dict) and a.get("error"):
            out.append(a["error"])
    return out


# --------------------------------------------------------------------------- thermal guard
def gpu_temp() -> int | None:
    """GPU temperature in deg C from nvidia-smi, or None when it is unavailable."""
    import subprocess
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=10).stdout
        return max(int(x) for x in out.split() if x.strip().isdigit())
    except Exception:  # noqa: BLE001
        return None


def wait_cool(hot: int, cool: int, log=print) -> None:
    """At `hot` deg C or more, pause until the GPU is below `cool` (laptop GPU at 35 W)."""
    t = gpu_temp()
    if t is None or t < hot:
        return
    log(f"\n! GPU {t} C >= {hot} C: pausing until below {cool} C")
    while t is not None and t >= cool:
        time.sleep(2)   # short poll: resume as soon as the GPU is cool (was 10 s)
        t = gpu_temp()
    log(f"! GPU {t} C: resuming")


# --------------------------------------------------------------------------- corpus
def ensure_ingested(questions: list[dict], parser: str, embed: bool, pdf_dir: Path = SYNTHETIC_DIR) -> None:
    from core.ingest import embed_missing, ingest_pdf

    names = sorted({d for q in questions for d in ([q["doc"]] if q.get("doc") else []) + list(q.get("docs") or [])})
    for name in names:
        path = pdf_dir / name
        if not path.exists():
            print(f"! gold PDF missing: {path}")
            continue
        ingest_pdf(path, parser=parser, embed=False)
    if embed:
        try:
            embed_missing()
        except Exception as e:  # noqa: BLE001
            print(f"! embedding failed ({type(e).__name__}: {e}); vector mode will be gated")
    docs = store.list_docs()
    print("corpus: " + ", ".join(f"{d['filename']} ({d['parser']}, {d['n_chunks']} chunks)" for d in docs))
    missing = len(store.chunks_without_vectors())
    if missing:
        print(f"! {missing} chunks have no embedding; vector/hybrid retrieval is BM25-only for them")


# --------------------------------------------------------------------------- runners
def run_retrieval(q: dict, mode: str) -> dict:
    from core.retrieve import retrieve

    t0 = time.perf_counter()
    ret = retrieve(q["question"], mode=mode)
    ms = int((time.perf_counter() - t0) * 1000)
    gate = ret["gate"]
    refused = not gate.get("ok")
    rec = {"status": "refused" if refused else "retrieved", "answer": "", "reason": gate.get("reason"),
           "stage": gate.get("stage"), "latency_ms": ms, "citations": [],
           "retrieved": _retrieved_summary(ret["chunks"]), "hit5": hit_at_k(ret["chunks"], q) if q["answerable"] else None,
           "gate": {k: gate.get(k) for k in ("max_cosine", "max_coverage", "missing_terms", "missing") if k in gate}}
    if q["answerable"]:
        rec["failed"] = refused or not rec["hit5"]
    else:
        rec["failed"] = not refused
    return rec


# --------------------------------------------------------------------------- capture (replayable failures)
_RAW_CALLS: list | None = None          # raw model output texts of the current question, when capturing


def _install_raw_tap() -> None:
    """Record the raw text of every llm.chat call (core.llm.chat_json calls it too) while _RAW_CALLS is a list."""
    orig = llm.chat
    if getattr(orig, "_nn_raw_tap", False):
        return

    def tapped(*a, **k):
        text, stats = orig(*a, **k)
        if _RAW_CALLS is not None:
            _RAW_CALLS.append(text)
        return text, stats

    tapped._nn_raw_tap = True
    llm.chat = tapped


def _capture_chunk(c: dict) -> dict:
    return {"chunk_id": c.get("chunk_id"), "doc_id": c.get("doc_id"), "doc_title": c.get("doc_title"), "doc": _fname(c),
            "page_start": c.get("page_start"), "page_end": c.get("page_end"), "type": c.get("type"),
            "section": c.get("section"), "rank": c.get("rank"), "score": c.get("score"), "text": c.get("text")}


def _capture_attempt(a: dict, raw: str | None) -> dict:
    out = {k: a.get(k) for k in ("answer", "evidence", "found", "error", "raw") if a.get(k) is not None}
    v = a.get("verify")
    if isinstance(v, dict):
        out.update(ok=v.get("ok"), issues=v.get("issues"), notes=v.get("notes"), located=v.get("located"),
                   valid_quotes=v.get("valid_quotes"))
    out["text"] = raw
    return out


def _presented(chunks: list[dict]) -> tuple[list[dict], bool]:
    """The chunk texts the model was shown and the verifier checked (core.generate.present, when it exists)."""
    try:
        from core.generate import present
    except ImportError:
        return chunks, False
    try:
        return present(chunks), True
    except Exception:  # noqa: BLE001
        return chunks, False


def capture_record(q: dict, res: dict, rec: dict, raw_calls: list) -> dict:
    ret = res.get("retrieval") or {}
    atts = [a for a in (res.get("debug") or {}).get("attempts") or [] if isinstance(a, dict)]
    stored = ret.get("chunks") or []
    shown, presented = _presented(stored)
    paired = len(raw_calls) == len(atts)                  # one model call per attempt (else keep the texts apart)
    return {"mode": rec.get("mode"), "id": q["id"], "question": q["question"], "qtype": q.get("qtype"),
            "answerable": q["answerable"], "expected": q["expected"], "doc": q.get("doc"), "docs": q.get("docs"),
            "expected_pages": q.get("expected_pages"), "gold_evidence": q.get("evidence"),
            "status": rec.get("status"), "stage": rec.get("stage"), "answer": rec.get("answer"),
            "correct": rec.get("correct"), "hallucination": rec.get("hallucination"),
            "false_refusal": rec.get("false_refusal"), "hit5": rec.get("hit5"),
            "chunks": [_capture_chunk(c) | {"stored_text": o.get("text")} for c, o in zip(shown, stored)],
            "presented": presented, "groups": ret.get("compare") or [],
            "attempts": [_capture_attempt(a, raw_calls[i] if paired else None) for i, a in enumerate(atts)],
            "raw_calls": None if paired else list(raw_calls)}


def run_full(q: dict, mode: str, capture: list | None = None) -> dict:
    global _RAW_CALLS
    from core.generate import answer

    if capture is not None:
        _install_raw_tap()
        _RAW_CALLS = []
    try:
        res = answer(q["question"], mode=mode)
    finally:
        raw_calls, _RAW_CALLS = _RAW_CALLS or [], None
    ret = res.get("retrieval") or {}
    chunks = ret.get("chunks") or []
    status = res["status"]
    cites = [{"doc": _fname(c), "page": c.get("page"), "quote": c.get("quote")} for c in res.get("citations") or []]
    dbg = res.get("debug") or {}
    attempts = [{k: a.get(k) for k in ("answer", "evidence", "found", "error", "raw") if a.get(k) is not None}
                | ({"issues": a["verify"].get("issues"), "ok": a["verify"].get("ok")} if a.get("verify") else {})
                for a in dbg.get("attempts") or [] if isinstance(a, dict)]
    gen = [{k: g.get(k) for k in ("wall_ms", "prompt_tokens", "output_tokens", "tokens_per_s")}
           for g in dbg.get("gen") or [] if isinstance(g, dict)]
    rec = {"status": status, "answer": res.get("answer"), "reason": res.get("reason"), "stage": res.get("stage"),
           "latency_ms": res.get("latency_ms"), "citations": cites, "retrieved": _retrieved_summary(chunks),
           "verify_issues": _verify_issues(res), "attempts": attempts, "gen": gen, "n_llm_calls": len(gen)}
    if q["answerable"]:
        miss = missing_expected(res.get("answer") or "", q["expected"]) if status == "verified" else list(q["expected"])
        rec.update(hit5=hit_at_k(chunks, q), missing_expected=miss,
                   correct=status == "verified" and not miss,
                   cite_ok=status == "verified" and citation_ok(res.get("citations"), q),
                   hallucination=status == "verified" and bool(miss),
                   false_refusal=status == "refused")
        rec["failed"] = not (rec["correct"] and rec["cite_ok"])
    else:
        rec.update(hit5=None, correct=status == "refused", cite_ok=None,
                   hallucination=status == "verified", false_refusal=False)
        rec["failed"] = status != "refused"
    if capture is not None:
        capture.append(capture_record(q, res, dict(rec, mode=mode), raw_calls))
    return rec


def summarise(mode: str, recs: list[dict], retrieval_only: bool) -> dict:
    ans = [r for r in recs if r["answerable"]]
    una = [r for r in recs if not r["answerable"]]
    lat = [r["latency_ms"] for r in recs if r.get("latency_ms") is not None]
    s = {"mode": mode, "n": len(recs), "n_answerable": len(ans), "n_unanswerable": len(una),
         "retrieval_hit_at_5": _rate(sum(1 for r in ans if r["hit5"]), len(ans))}
    if retrieval_only:
        s.update(gate_correct_refusal_rate=_rate(sum(1 for r in una if r["status"] == "refused"), len(una)),
                 gate_false_refusal_rate=_rate(sum(1 for r in ans if r["status"] == "refused"), len(ans)),
                 gate_refusals_by_stage={})
        for r in recs:
            if r["status"] == "refused":
                s["gate_refusals_by_stage"][r["stage"]] = s["gate_refusals_by_stage"].get(r["stage"], 0) + 1
    else:
        s.update(answer_accuracy=_rate(sum(1 for r in ans if r["correct"]), len(ans)),
                 citation_page_accuracy=_rate(sum(1 for r in ans if r["cite_ok"]), len(ans)),
                 correct_refusal_rate=_rate(sum(1 for r in una if r["status"] == "refused"), len(una)),
                 false_refusal_rate=_rate(sum(1 for r in ans if r["status"] == "refused"), len(ans)),
                 hallucinations=sum(1 for r in recs if r["hallucination"]),
                 n_correct=sum(1 for r in ans if r["correct"]),
                 n_false_refusals=sum(1 for r in ans if r["status"] == "refused"),
                 n_correct_refusals=sum(1 for r in una if r["status"] == "refused"),
                 n_retrieval_only_status=sum(1 for r in recs if r["status"] == "retrieval-only"),
                 n_llm_calls=sum(r.get("n_llm_calls") or 0 for r in recs),
                 tokens_per_s_p50=pct([g["tokens_per_s"] for r in recs for g in r.get("gen") or []
                                       if g.get("tokens_per_s")], 50),
                 latency_p50_ms_llm=pct([r["latency_ms"] for r in recs
                                         if r.get("n_llm_calls") and r.get("latency_ms") is not None], 50))
    s.update(latency_p50_ms=pct(lat, 50), latency_p95_ms=pct(lat, 95))
    if not retrieval_only and any(r.get("qtype") for r in recs):
        by = {}
        for r in recs:
            b = by.setdefault(r.get("qtype") or "-", {"n": 0, "ok": 0, "refused": 0, "hallucinations": 0})
            b["n"] += 1
            b["ok"] += int(bool(r["correct"]))
            b["refused"] += int(r["status"] == "refused")
            b["hallucinations"] += int(bool(r["hallucination"]))
        s["by_qtype"] = dict(sorted(by.items()))
    return s


# --------------------------------------------------------------------------- reporting
def _fmt(v):
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.0%}" if v <= 1 else f"{v:.0f}"
    return str(v)


def markdown_table(summary: list[dict], retrieval_only: bool) -> str:
    if retrieval_only:
        cols = [("mode", "Mode"), ("retrieval_hit_at_5", "Hit@5"), ("gate_correct_refusal_rate", "Gate refusal (unans.)"),
                ("gate_false_refusal_rate", "Gate false refusal"), ("latency_p50_ms", "p50 ms"), ("latency_p95_ms", "p95 ms")]
    else:
        cols = [("mode", "Mode"), ("answer_accuracy", "Answer acc."), ("citation_page_accuracy", "Citation page acc."),
                ("retrieval_hit_at_5", "Hit@5"), ("correct_refusal_rate", "Correct refusal"),
                ("false_refusal_rate", "False refusal"), ("hallucinations", "Hallucinations"),
                ("latency_p50_ms", "p50 ms"), ("latency_p95_ms", "p95 ms"), ("tokens_per_s_p50", "tok/s")]
    lines = ["| " + " | ".join(h for _, h in cols) + " |", "|" + "---|" * len(cols)]
    for s in summary:
        lines.append("| " + " | ".join(_fmt(s.get(k)) if k != "latency_p50_ms" and k != "latency_p95_ms"
                                       else ("-" if s.get(k) is None else str(s.get(k))) for k, _ in cols) + " |")
    return "\n".join(lines)


def print_failures(per_q: list[dict], retrieval_only: bool) -> None:
    fails = [r for r in per_q if r["failed"]]
    print(f"\n## Failures ({len(fails)})")
    for r in fails:
        tag = ("UNANSWERABLE" if not r["answerable"] else r["category"]) + (f"/{r['qtype']}" if r.get("qtype") else "")
        flags = []
        if r.get("hallucination"):
            flags.append("HALLUCINATION")
        if r["answerable"] and r.get("hit5") is False:
            flags.append("retrieval-miss")
        print(f"\n- [{r['mode']}] {r['id']} ({tag}) {' '.join(flags)}\n  Q: {r['question']}")
        print(f"  status={r['status']} stage={r.get('stage')} latency={r.get('latency_ms')}ms")
        if r["answerable"]:
            print(f"  expected={r['expected']} on {r['doc'] or r.get('docs')} p.{r['expected_pages']}"
                  + (f"  missing={r.get('missing_expected')}" if not retrieval_only else ""))
        if r.get("answer"):
            print(f"  answer: {r['answer'][:300]}")
        if r.get("reason"):
            print(f"  reason: {r['reason']}")
        for i in (r.get("verify_issues") or [])[:4]:
            print(f"  verify: {i[:200]}")
        if r.get("citations"):
            print("  cited: " + ", ".join(f"{c['doc']} p.{c['page']}" for c in r["citations"]))
        if r.get("retrieved"):
            print("  top5: " + ", ".join(f"{c['doc'].split('_')[0]} p.{c['pages'][0]}"
                                         + (f"-{c['pages'][1]}" if c['pages'][1] != c['pages'][0] else "")
                                         + f"({c['type'][0]})" for c in r["retrieved"][:5]))
        if r.get("gate", {}).get("missing_terms"):
            print(f"  gate missing_terms={r['gate']['missing_terms']} max_cos={r['gate'].get('max_cosine')} "
                  f"max_cov={r['gate'].get('max_coverage')}")


# --------------------------------------------------------------------------- main
def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--modes", default=",".join(MODES), help="comma list of hybrid,bm25,vector")
    ap.add_argument("--limit", type=int, default=None, help="only the first N questions")
    ap.add_argument("--ids", default=None, help="comma list of question ids, e.g. Q01,Q18")
    ap.add_argument("--retrieval-only", action="store_true", help="skip the LLM: report hit@5 and gate refusals")
    ap.add_argument("--parser", default="auto", choices=["auto", "docling", "pymupdf"],
                    help="parser for PDFs not yet ingested")
    ap.add_argument("--no-embed", action="store_true", help="do not embed missing chunks")
    ap.add_argument("--out", default=str(config.RESULTS_FILE))
    ap.add_argument("--model", default=None, help="Ollama model to evaluate (default: core.config.LLM_MODEL)")
    ap.add_argument("--max-temp", type=int, default=80, help="pause between questions at this GPU temperature (C)")
    ap.add_argument("--resume-temp", type=int, default=70, help="resume once the GPU is below this temperature (C)")
    ap.add_argument("--questions", default=str(config.EVAL_FILE), help="gold question file")
    ap.add_argument("--pdf-dir", default=str(SYNTHETIC_DIR), help="folder holding the gold PDFs")
    ap.add_argument("--split", default=None, help="only questions with this split (train/test)")
    ap.add_argument("--qtypes", default=None, help="comma list of qtypes to keep")
    ap.add_argument("--resume", action="store_true",
                    help="reuse finished questions from <out>.partial.jsonl (same mode and question text)")
    ap.add_argument("--capture", default=None,
                    help="append replayable records (chunks, raw model outputs, verdicts) to this JSONL file; "
                         "see tools/replay_verify.py")
    args = ap.parse_args(argv)
    if args.model:
        config.LLM_MODEL = args.model                 # llm.health() resolves the model from config at call time
        config.LLM_FALLBACK = args.model              # never silently evaluate a different model

    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    bad = [m for m in modes if m not in MODES]
    if bad:
        ap.error(f"unknown mode(s) {bad}; choose from {MODES}")

    all_questions = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    questions = list(all_questions)
    if args.split:
        questions = [q for q in questions if q.get("split") == args.split]
    if args.qtypes:
        keep = {t.strip() for t in args.qtypes.split(",")}
        questions = [q for q in questions if q.get("qtype") in keep]
    if args.ids:
        ids = {i.strip().upper() for i in args.ids.split(",")}
        questions = [q for q in questions if q["id"].upper() in ids]
    if args.limit:
        questions = questions[:args.limit]
    if not questions:
        print("no questions selected")
        return 1

    health = llm.health()
    print(f"ollama: ok={health['ok']} llm={health.get('llm')} embed={health.get('embed')}")
    if not args.retrieval_only and not health.get("llm"):
        print("! No LLM available in Ollama (models: %s). Pull it or run with --retrieval-only." % health.get("models"))
        return 2

    ensure_ingested(all_questions, args.parser, embed=not args.no_embed, pdf_dir=Path(args.pdf_dir))

    partial = Path(str(args.out) + ".partial.jsonl")
    done: dict = {}
    if args.resume and partial.exists():
        for line in partial.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:  # a record cut off when the thermal watchdog stopped the run
                    continue
                done[(r["mode"], r["id"], r["question"])] = r
        print(f"resume: {len(done)} finished records in {partial.name}")
    elif partial.exists():
        partial.unlink()
    capture_path = Path(args.capture) if args.capture and not args.retrieval_only else None
    if capture_path is not None:
        capture_path.parent.mkdir(parents=True, exist_ok=True)
        if not args.resume and capture_path.exists():
            capture_path.unlink()

    per_q, summary = [], []
    for mode in modes:
        recs = []
        t_mode = time.perf_counter()
        for q in questions:
            prev = done.get((mode, q["id"], q["question"]))
            if prev is not None:
                recs.append(prev)
                print("x" if prev["failed"] else ".", end="", flush=True)
                continue
            if not args.retrieval_only:
                wait_cool(args.max_temp, args.resume_temp)
            cap: list | None = [] if capture_path is not None else None
            try:
                r = run_retrieval(q, mode) if args.retrieval_only else run_full(q, mode, capture=cap)
            except Exception as e:  # noqa: BLE001  (one crash must not kill the whole eval)
                r = {"status": "error", "answer": "", "reason": f"{type(e).__name__}: {e}", "stage": "exception",
                     "latency_ms": None, "citations": [], "retrieved": [], "hit5": False if q["answerable"] else None,
                     "correct": False, "cite_ok": False, "hallucination": False, "false_refusal": False,
                     "failed": True}
            r = {"mode": mode, "id": q["id"], "category": q["category"], "answerable": q["answerable"],
                 "qtype": q.get("qtype"), "split": q.get("split"), "behavior": q.get("behavior"),
                 "doc": q.get("doc"), "docs": q.get("docs"), "question": q["question"], "expected": q["expected"],
                 "expected_pages": q["expected_pages"], **r}
            recs.append(r)
            with open(partial, "a", encoding="utf-8") as f:
                f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
            if cap:
                with open(capture_path, "a", encoding="utf-8") as f:
                    for c in cap:
                        f.write(json.dumps(c, ensure_ascii=False, default=str) + "\n")
            mark = "x" if r["failed"] else "."
            print(mark, end="", flush=True)
        print(f"  {mode}: {len(recs)} questions in {time.perf_counter() - t_mode:.1f}s")
        per_q += recs
        summary.append(summarise(mode, recs, args.retrieval_only))

    out = {"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "n_questions": len(questions),
           "n_unanswerable": sum(1 for q in questions if not q["answerable"]),
           "retrieval_only": args.retrieval_only, "llm": None if args.retrieval_only else health.get("llm"),
           "embed_model": health.get("embed"), "modes": modes,
           "corpus": [{"file": d["filename"], "parser": d["parser"], "chunks": d["n_chunks"]} for d in store.list_docs()],
           "summary": summary, "per_question": per_q}
    Path(args.out).write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    print(f"\n## Eval ({'retrieval only' if args.retrieval_only else health.get('llm')}, "
          f"{out['n_questions']} questions, {out['n_unanswerable']} unanswerable)\n")
    print(markdown_table(summary, args.retrieval_only))
    for sm in summary:
        if sm.get("by_qtype"):
            print(f"\n### {sm['mode']} by question type\n\n| qtype | n | correct | refused | hallucinations |\n|---|---|---|---|---|")
            for t, b in sm["by_qtype"].items():
                print(f"| {t} | {b['n']} | {b['ok']} | {b['refused']} | {b['hallucinations']} |")
    print_failures(per_q, args.retrieval_only)
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
