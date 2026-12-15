"""Retrieval-side evaluation: part detection, gates, clarify, hybrid BM25 + vector, RRF. No LLM, CPU only.

    cd practice-build-r2
    ../.venv/Scripts/python.exe -m tools.retrieval_eval                       # 276 train questions, store_r2
    ../.venv/Scripts/python.exe -m tools.retrieval_eval --misses              # also list every miss / false stop
    ../.venv/Scripts/python.exe -m tools.retrieval_eval --qtypes clarify,trap --out ../realworld/r2/results/x.json

It calls core.retrieve.retrieve() exactly as core.generate.answer() does (mode "hybrid", default k), and scores
hit@k with eval.run_eval.hit_at_k on the chunks retrieve() returns, so its hit@5 is the number eval.run_eval
reports for the same code. The only difference: query embeddings (nomic-embed-text, the raw question text with
the "search_query: " prefix, exactly what llm.embed sends) are cached in a file, so a re-run needs no Ollama at
all. A question not in the cache is embedded once through llm.embed and added. The LLM is never called.

Metrics (answerable = behavior "answer"):
  hit@1 / hit@5      expected doc AND an expected page among the top 1 / 5 chunks (eval.run_eval.hit_at_k)
  passed+hit@5       hit@5 and the gates let the question through to the model
  gate refusals      answerable questions stopped before the model, by gate stage
  trap stops         unanswerable 'refuse' questions stopped by a gate
  clarify stops      'clarify' questions stopped at the clarify stage (asking which part); any other gate stop
                     is counted separately (no hallucination, but not the wanted behaviour)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
NN = APP.parent
R2 = NN / "realworld" / "r2"
os.environ.setdefault("NN_DATA_DIR", str(NN / "realworld" / "store_r2"))
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import core  # noqa: E402,F401  (offline shield)
from core import config, llm  # noqa: E402
from eval.run_eval import hit_at_k  # noqa: E402

DEFAULT_CACHE = R2 / "results" / "qemb_cache.json"


class EmbedCache:
    """Wraps llm.embed: query embeddings come from a JSON file keyed by the exact text sent to the model."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, list[float]] = {}
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))
        self.dirty = False
        self.misses = 0
        self._orig = llm.embed

    def embed(self, texts, kind="document", batch=32):
        key = lambda t: f"{config.EMBED_MODEL}|{kind}|{t}"  # noqa: E731
        need = [t for t in texts if key(t) not in self.data]
        if need:
            self.misses += len(need)
            for t, v in zip(need, self._orig(need, kind=kind, batch=batch)):
                self.data[key(t)] = [round(float(x), 7) for x in v]
            self.dirty = True
        return [self.data[key(t)] for t in texts]

    def save(self):
        if self.dirty:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data), encoding="utf-8")
            self.dirty = False


def _fname(c: dict) -> str:
    return Path(c.get("doc_path") or "").name


def run(questions: list[dict], k: int = config.TOP_K, mode: str = "hybrid") -> list[dict]:
    from core.retrieve import retrieve
    out = []
    for q in questions:
        t0 = time.perf_counter()
        ret = retrieve(q["question"], mode=mode)
        gate = ret["gate"]
        chunks = ret["chunks"]
        ans = bool(q["answerable"])
        rec = {"id": q["id"], "qtype": q.get("qtype"), "behavior": q.get("behavior"), "answerable": ans,
               "question": q["question"], "doc": q.get("doc"), "expected_pages": q.get("expected_pages"),
               "passed": bool(gate.get("ok")), "stage": gate.get("stage"), "reason": gate.get("reason"),
               "parts": ret["entities"]["parts"], "scope_note": ret.get("scope_note"),
               "ms": int((time.perf_counter() - t0) * 1000), "vector_error": ret.get("vector_error"),
               "top": [{"doc": _fname(c), "pages": [c["page_start"], c["page_end"]], "type": c.get("type"),
                        "bm25_rank": c.get("bm25_rank"), "vec_rank": c.get("vec_rank"), "cov": c.get("coverage")}
                       for c in chunks[:k]]}
        if ans:
            rec["hit1"] = hit_at_k(chunks, q, 1)
            rec["hit5"] = hit_at_k(chunks, q, k)
            # where the first expected-page chunk sits in the full ranking (diagnostics only)
            rec["first_hit_rank"] = next((c["rank"] for c in chunks if hit_at_k([c], q, 1)), None)
        out.append(rec)
    return out


def summarise(recs: list[dict]) -> dict:
    def block(rs):
        a = [r for r in rs if r["answerable"]]
        trap = [r for r in rs if r["behavior"] == "refuse"]
        cl = [r for r in rs if r["behavior"] == "clarify"]
        s = {"n": len(rs)}
        if a:
            s.update(n_answerable=len(a), hit1=sum(r["hit1"] for r in a), hit5=sum(r["hit5"] for r in a),
                     passed_hit5=sum(r["hit5"] and r["passed"] for r in a),
                     gate_refused=sum(not r["passed"] for r in a),
                     gate_refused_by_stage=dict(Counter(r["stage"] for r in a if not r["passed"])))
        if trap:
            s.update(n_trap=len(trap), trap_stopped=sum(not r["passed"] for r in trap))
        if cl:
            s.update(n_clarify=len(cl), clarify_asked=sum(r["stage"] == "clarify" for r in cl),
                     clarify_other_stop=sum((not r["passed"]) and r["stage"] != "clarify" for r in cl))
        return s

    by = defaultdict(list)
    for r in recs:
        by[r["qtype"] or "-"].append(r)
    return {"overall": block(recs), "by_qtype": {t: block(rs) for t, rs in sorted(by.items())}}


def _pct(a, b):
    return f"{a}/{b} ({a / b:.1%})" if b else "-"


def print_summary(s: dict) -> None:
    o = s["overall"]
    n = o.get("n_answerable", 0)
    print(f"answerable {n}: hit@1 {_pct(o.get('hit1', 0), n)}  hit@5 {_pct(o.get('hit5', 0), n)}  "
          f"passed+hit@5 {_pct(o.get('passed_hit5', 0), n)}")
    print(f"gate refusals of answerable: {o.get('gate_refused', 0)} {o.get('gate_refused_by_stage', {})}")
    print(f"trap stopped: {_pct(o.get('trap_stopped', 0), o.get('n_trap', 0))}   clarify asked: "
          f"{_pct(o.get('clarify_asked', 0), o.get('n_clarify', 0))} (other stop {o.get('clarify_other_stop', 0)})")
    print("\n| qtype | n | hit@1 | hit@5 | passed+hit@5 | gate-refused | stops |\n|---|---|---|---|---|---|---|")
    for t, b in s["by_qtype"].items():
        stops = ""
        if "n_trap" in b:
            stops = f"trap {b['trap_stopped']}/{b['n_trap']}"
        if "n_clarify" in b:
            stops = f"clarify {b['clarify_asked']}/{b['n_clarify']} (+{b['clarify_other_stop']} other)"
        if "n_answerable" in b:
            print(f"| {t} | {b['n']} | {b['hit1']} | {b['hit5']} | {b['passed_hit5']} | {b['gate_refused']} | {stops} |")
        else:
            print(f"| {t} | {b['n']} | - | - | - | - | {stops} |")


def print_misses(recs: list[dict], train_docs: set[str]) -> None:
    print("\n## Misses and wrong stops")
    for r in recs:
        bad = ((r["answerable"] and (not r["hit5"] or not r["passed"]))
               or (r["behavior"] == "refuse" and r["passed"])
               or (r["behavior"] == "clarify" and r["stage"] != "clarify"))
        if not bad:
            continue
        print(f"\n- {r['id']} [{r['qtype']}] {r['question']}")
        print(f"  stage={r['stage']} parts={r['parts']} {r.get('scope_note') or ''}")
        if not r["passed"]:
            print(f"  reason: {r['reason']}")
        if r["answerable"]:
            print(f"  want {r['doc']} p.{r['expected_pages']}  first hit rank={r['first_hit_rank']}")
        print("  top: " + ", ".join(
            f"{(t['doc'].split('_')[0] if t['doc'] in train_docs else 'TEST')} p.{t['pages'][0]}({(t['type'] or '?')[0]})"
            for t in r["top"]))


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--questions", default=str(R2 / "questions_train.json"))
    ap.add_argument("--qtypes", default=None)
    ap.add_argument("--ids", default=None)
    ap.add_argument("--cache", default=str(DEFAULT_CACHE))
    ap.add_argument("--no-embed", action="store_true", help="fail instead of calling Ollama for an uncached query")
    ap.add_argument("--mode", default="hybrid", help="hybrid (what the app uses), bm25 or vector: diagnostics")
    ap.add_argument("--misses", action="store_true")
    ap.add_argument("--out", default=None, help="write per-question records + summary as JSON")
    args = ap.parse_args(argv)

    qs = [q for q in json.loads(Path(args.questions).read_text(encoding="utf-8")) if q.get("split", "train") == "train"]
    if args.qtypes:
        keep = {t.strip() for t in args.qtypes.split(",")}
        qs = [q for q in qs if q.get("qtype") in keep]
    if args.ids:
        ids = {i.strip().upper() for i in args.ids.split(",")}
        qs = [q for q in qs if q["id"].upper() in ids]

    cache = EmbedCache(Path(args.cache))
    if args.no_embed:
        def _fail(*_a, **_k):
            raise RuntimeError("query not in the embedding cache")
        cache._orig = _fail
    if not args.no_embed:
        cache.embed([q["question"] for q in qs], kind="query")   # embed every question once, gated or not
    llm.embed = cache.embed                       # retrieve() calls llm.embed(...) through the module attribute
    t0 = time.perf_counter()
    try:
        recs = run(qs, mode=args.mode)
    finally:
        cache.save()
    s = summarise(recs)
    print(f"store: {config.DB_PATH}   questions: {len(qs)}   {time.perf_counter() - t0:.1f}s   "
          f"new embeddings: {cache.misses}")
    vec_err = sum(1 for r in recs if r.get("vector_error"))
    if vec_err:
        print(f"! {vec_err} vector errors")
    print_summary(s)
    if args.misses:
        train_docs = set(json.loads((R2 / "train_docs.json").read_text(encoding="utf-8")))
        print_misses(recs, train_docs)
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": s, "per_question": recs}, indent=1, ensure_ascii=False),
                                  encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
