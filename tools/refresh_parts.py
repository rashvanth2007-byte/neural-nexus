"""Recompute the registered part numbers (docs.parts_json, and the title) of an existing store without re-ingesting.

Stores built before the part-number rework registered few family members and sometimes the wrong name
(ESP32-C3_espressif.pdf registered ['ESP32']; SHT3x-DIS_sensirion.pdf was titled 'SHT35'). This reruns
core.ingest.detect_parts() on each stored PDF (first pages only, PyMuPDF; no LLM, no embeddings, chunks untouched).

    # dry run: print old -> new for every doc, write nothing
    NN_DATA_DIR=../realworld/store python tools/refresh_parts.py
    # write the new lists (and titles) into that store
    NN_DATA_DIR=../realworld/store python tools/refresh_parts.py --apply
    # keep the stored titles, only replace the parts lists
    NN_DATA_DIR=../realworld/store python tools/refresh_parts.py --apply --keep-title

The store is chosen by NN_DATA_DIR exactly as for the app (default: practice-build-next/data). Chunk texts keep their
old '[title]' labels; only the docs table changes, which is what retrieval's scope gate reads.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import core  # noqa: E402,F401  (installs the offline shield)
from core import config, store  # noqa: E402
from core.ingest import detect_parts  # noqa: E402


def _pdf_for(doc: dict, pdf_dirs: list[Path]) -> Path | None:
    cands = [Path(doc["path"])] if doc.get("path") else []
    cands += [d / doc["filename"] for d in pdf_dirs]
    return next((p for p in cands if p.exists()), None)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the new parts lists (default: dry run)")
    ap.add_argument("--keep-title", action="store_true", help="do not change docs.title")
    ap.add_argument("--pdf-dir", action="append", default=[], help="extra folder to look for PDFs in")
    args = ap.parse_args(argv)

    pdf_dirs = [config.PDF_DIR, *map(Path, args.pdf_dir)]
    print(f"store: {config.DB_PATH}  ({'APPLY' if args.apply else 'dry run'})")
    changed = 0
    for d in store.list_docs():
        pdf = _pdf_for(d, pdf_dirs)
        if pdf is None:
            print(f"! {d['filename']}: PDF not found, skipped")
            continue
        parts = detect_parts(pdf, [])
        title = d["title"] if args.keep_title else parts[0]
        if parts == d["parts"] and title == d["title"]:
            print(f"= {d['filename']}: {parts}")
            continue
        changed += 1
        print(f"~ {d['filename']}:\n    old title={d['title']!r} parts={d['parts']}\n    new title={title!r} parts={parts}")
        if args.apply:
            store.update_doc(d["doc_id"], parts_json=json.dumps(parts), title=title)
    if args.apply and changed:
        c = store.conn()
        store._bump(c)                                          # invalidate cached indexes of running processes
        c.commit()
    print(f"{changed} doc(s) {'updated' if args.apply else 'would change'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
