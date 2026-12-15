"""Replay the CURRENT verifier on captured model outputs, offline (no LLM, no GPU).

A capture file (JSONL, one record per question) is written by `python -m eval.run_eval ... --capture <file>`:
the exact context chunks given to the model, the compare groups, and every attempt's raw model output, parsed
JSON, answer, evidence and the verifier verdict of that run. This tool feeds each attempt back through
core.verify.verify(), re-plays the answer loop of core.generate (an invalid-JSON reply is skipped, found=false
ends the question, at most 2 verified attempts, the first accepted attempt is the answer) and scores the outcome
with the same gold rule as eval.run_eval (missing_expected):

    accepted-correct      verified and every expected item is in the answer
    accepted-wrong        verified but an expected item is missing (a hallucination), or an unanswerable question
                          answered
    rejected-correct      refused by the verifier although an attempt's answer was right (a false refusal)
    rejected-wrong        refused by the verifier and no attempt was right (a good refusal)
    not-found             the model said found=false (the verifier never saw an answer)
    gate                  refused before generation (no attempts)
    would-retry           the captured run accepted an attempt that the current verifier rejects, and no later
                          attempt was captured: the live pipeline would retry (counted as refused here)

    # replay a capture with the current verifier (the store gives the legend lines of whole datasheets)
    NN_DATA_DIR=../realworld/store_r2 python tools/replay_verify.py ../realworld/r2/captures/x.jsonl
    # list every question whose outcome changed against the captured verdicts, with the new issues
    ... tools/replay_verify.py x.jsonl --changes
    # only some question types / ids
    ... tools/replay_verify.py x.jsonl --qtypes min_typ_max,elec_char --ids R008,R010

    # rebuild a capture from an older results file whose attempts were logged but whose chunks were not:
    # re-runs retrieval (query embeddings only, no LLM) and keeps a question only when the retrieved chunks
    # match the logged ones (same doc, pages, type, rank and score)
    NN_DATA_DIR=../realworld/store_r2 python tools/replay_verify.py --from-results baseline_train.json \
        --questions ../realworld/r2/questions_train.json --write captures/baseline.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import core  # noqa: E402,F401  (installs the offline shield)
from core.verify import verify  # noqa: E402
from eval.run_eval import missing_expected  # noqa: E402

OUTCOMES = ("accepted-correct", "accepted-wrong", "rejected-correct", "rejected-wrong", "not-found", "gate",
            "would-retry")
MAX_VERIFIED = 2                     # core.generate: at most 2 verified attempts per question


def is_correct(rec: dict, answer: str) -> bool:
    return bool(rec.get("answerable")) and not missing_expected(answer or "", rec.get("expected") or [])


def _present(chunks: list[dict]) -> list[dict]:
    """Old captures hold the stored chunk text; the live pipeline verifies against the text the model is shown
    (core.generate.present, when it exists), so replay does the same."""
    try:
        from core.generate import present
    except ImportError:
        return chunks
    return present(chunks)


def replay(rec: dict, verify_fn=verify, present: bool = True) -> dict:
    """Re-run the verifier on every captured attempt of one question, as core.generate would."""
    chunks = rec.get("chunks") or []
    if present and not rec.get("presented"):
        chunks = _present(chunks)
    groups = rec.get("groups") or []
    attempts = rec.get("attempts") or []
    if not attempts:
        return {"outcome": "gate", "answer": "", "issues": [], "attempt": None}
    n_verified, last_issues, any_right = 0, [], False
    for k, a in enumerate(attempts):
        if a.get("error"):                                   # invalid JSON: the pipeline re-asks, not a verified attempt
            continue
        ans = a.get("answer") or ""
        if a.get("found") is False or not ans:
            return {"outcome": "not-found", "answer": "", "issues": [], "attempt": k}
        v = verify_fn(rec["question"], ans, a.get("evidence") or [], chunks,
                      groups=groups if len(groups) >= 2 else None)
        n_verified += 1
        any_right |= is_correct(rec, ans)
        if v["ok"]:
            ok = is_correct(rec, ans)
            return {"outcome": "accepted-correct" if ok else "accepted-wrong", "answer": ans, "issues": [],
                    "attempt": k, "verdict": v}
        last_issues = v["issues"]
        if n_verified >= MAX_VERIFIED:
            break
    else:
        # ran out of captured attempts with a retry still allowed: the captured run stopped because it accepted
        # the last attempt (or the model crashed); the live pipeline would now retry with this feedback
        if n_verified < MAX_VERIFIED and attempts and attempts[-1].get("ok") is True:
            return {"outcome": "would-retry", "answer": "", "issues": last_issues, "attempt": len(attempts) - 1}
    return {"outcome": "rejected-correct" if any_right else "rejected-wrong", "answer": "", "issues": last_issues,
            "attempt": None}


def captured_outcome(rec: dict) -> str:
    """The outcome of the captured run itself (its own verifier verdicts)."""
    st = rec.get("status")
    if not rec.get("attempts"):
        return "gate"
    if st == "verified":
        return "accepted-correct" if is_correct(rec, rec.get("answer") or "") else "accepted-wrong"
    if rec.get("stage") == "llm-not-found":
        return "not-found"
    right = any(is_correct(rec, a.get("answer") or "") for a in rec.get("attempts") or [] if not a.get("error"))
    return "rejected-correct" if right else "rejected-wrong"


def load(path: Path) -> list[dict]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:                      # a record cut off when a run was stopped
                continue
            out[(r.get("mode"), r["id"])] = r                 # a re-run question replaces its older record
    return list(out.values())


def summarise(counts: Counter, n_ans: int) -> str:
    acc = counts["accepted-correct"] / n_ans if n_ans else 0.0
    return (f"accuracy {counts['accepted-correct']}/{n_ans} ({acc:.1%})  hallucinations {counts['accepted-wrong']}  "
            f"false refusals by verifier {counts['rejected-correct']}  good verifier refusals {counts['rejected-wrong']}  "
            f"not-found {counts['not-found']}  gate {counts['gate']}  would-retry {counts['would-retry']}")


# --------------------------------------------------------------------------- rebuilding a capture from old results
def _chunk_record(c: dict) -> dict:
    return {"chunk_id": c.get("chunk_id"), "doc_id": c.get("doc_id"), "doc_title": c.get("doc_title"),
            "doc": Path(c.get("doc_path") or "").name, "page_start": c.get("page_start"), "page_end": c.get("page_end"),
            "type": c.get("type"), "section": c.get("section"), "rank": c.get("rank"), "score": c.get("score"),
            "text": c.get("text")}


def from_results(results: Path, questions: Path | None) -> list[dict]:
    from core.retrieve import retrieve

    res = json.loads(results.read_text(encoding="utf-8"))
    qmeta = {q["id"]: q for q in json.loads(questions.read_text(encoding="utf-8"))} if questions else {}
    out, mismatched = [], []
    for r in res["per_question"]:
        if not r.get("attempts"):
            chunks, groups = [], []
        else:
            ret = retrieve(r["question"], mode=r.get("mode") or "hybrid")
            chunks = ret.get("chunks") or []
            got = [(Path(c.get("doc_path") or "").name, [c["page_start"], c["page_end"]], c.get("type"), c.get("rank"),
                    c.get("score")) for c in chunks]
            want = [(x["doc"], list(x["pages"]), x.get("type"), x.get("rank"), x.get("score")) for x in r.get("retrieved") or []]
            if got != want:
                mismatched.append(r["id"])
                continue
            groups = ret.get("compare") or []
        q = qmeta.get(r["id"], {})
        out.append({"mode": r.get("mode"), "id": r["id"], "question": r["question"], "qtype": r.get("qtype"),
                    "answerable": r["answerable"], "expected": r["expected"], "doc": r.get("doc"), "docs": r.get("docs"),
                    "expected_pages": r.get("expected_pages"), "gold_evidence": q.get("evidence"),
                    "status": r["status"], "stage": r.get("stage"), "answer": r.get("answer"),
                    "chunks": [_chunk_record(c) for c in chunks], "groups": groups,
                    "attempts": [dict(a, raw=None) for a in r.get("attempts") or []], "rebuilt": True})
    if mismatched:
        print(f"! retrieval differs from the logged run for {len(mismatched)} question(s), skipped: "
              + ", ".join(mismatched[:30]), file=sys.stderr)
    return out


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture", nargs="*", help="capture file(s) (JSONL) written by eval.run_eval --capture")
    ap.add_argument("--ids", default=None, help="comma list of question ids")
    ap.add_argument("--qtypes", default=None, help="comma list of qtypes")
    ap.add_argument("--changes", action="store_true", help="list questions whose outcome differs from the capture")
    ap.add_argument("--show", default=None, help="comma list of outcomes to list in full (e.g. accepted-wrong)")
    ap.add_argument("--no-present", action="store_true",
                    help="verify old captures against the stored chunk text, not the text core.generate shows")
    ap.add_argument("--json", default=None, help="write per-question replay results to this JSON file")
    ap.add_argument("--from-results", default=None, help="rebuild a capture from an eval results JSON (see above)")
    ap.add_argument("--questions", default=None, help="question file (adds the gold evidence line to rebuilt records)")
    ap.add_argument("--write", default=None, help="with --from-results: write the rebuilt capture here")
    args = ap.parse_args(argv)

    if args.from_results:
        recs = from_results(Path(args.from_results), Path(args.questions) if args.questions else None)
        if args.write:
            Path(args.write).parent.mkdir(parents=True, exist_ok=True)
            with open(args.write, "w", encoding="utf-8") as f:
                for r in recs:
                    f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
            print(f"wrote {len(recs)} records to {args.write}")
            return 0
    else:
        recs = [r for p in args.capture for r in load(Path(p))]
    if args.ids:
        ids = {i.strip().upper() for i in args.ids.split(",")}
        recs = [r for r in recs if r["id"].upper() in ids]
    if args.qtypes:
        keep = {t.strip() for t in args.qtypes.split(",")}
        recs = [r for r in recs if r.get("qtype") in keep]
    if not recs:
        print("no records")
        return 1

    before, after = Counter(), Counter()
    rows = []
    for r in recs:
        b = captured_outcome(r)
        a = replay(r, present=not args.no_present)
        before[b] += 1
        after[a["outcome"]] += 1
        rows.append({"id": r["id"], "qtype": r.get("qtype"), "before": b, "after": a["outcome"], "answer": a["answer"],
                     "issues": a["issues"], "expected": r.get("expected"), "question": r["question"],
                     "attempt_answers": [x.get("answer") for x in r.get("attempts") or [] if x.get("answer")]})
    n_ans = sum(1 for r in recs if r.get("answerable"))
    print(f"{len(recs)} questions ({n_ans} answerable)")
    print("captured: " + summarise(before, n_ans))
    print("replayed: " + summarise(after, n_ans))
    trans = Counter((x["before"], x["after"]) for x in rows if x["before"] != x["after"])
    for (b, a), n in sorted(trans.items(), key=lambda t: -t[1]):
        print(f"  {b:>17} -> {a:<17} {n}")
    show = {s.strip() for s in args.show.split(",")} if args.show else set()
    for x in rows:
        if (args.changes and x["before"] != x["after"]) or x["after"] in show:
            print(f"\n- {x['id']} ({x['qtype']}) {x['before']} -> {x['after']}\n  Q: {x['question']}\n  expected: {x['expected']}")
            for ans in x["attempt_answers"]:
                print(f"  attempt: {ans[:240]}")
            for i in x["issues"][:4]:
                print(f"  issue: {i[:240]}")
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
