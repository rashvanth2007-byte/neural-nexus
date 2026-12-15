"""Run ONCE while online: cache Docling's layout + TableFormer models on disk.

    .venv\\Scripts\\python.exe scripts\\download_models.py

After this the app never needs the internet for PDF parsing:
  * models land in  <app>\\models\\docling  (passed to Docling as artifacts_path)
  * only the layout model and TableFormer are fetched (no OCR / picture / code-formula /
    form-field models: datasheets are digital PDFs and OCR is off)
  * then HF_HUB_OFFLINE=1 is set and a test datasheet is converted to prove the
    pipeline works from the local folder alone.

The Ollama models are pulled separately (instructions printed at the end).
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]                     # the app folder
ART_DIR = ROOT / "models" / "docling"
TEST_PDF = ROOT / "testdata" / "synthetic" / "NX16L0_datasheet.pdf"
OLLAMA_MODELS = ["phi4-mini", "qwen3:4b", "qwen2.5:1.5b", "nomic-embed-text"]


def folder_size_mb(p: Path) -> float:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1e6


def download() -> None:
    from docling.utils.model_downloader import download_models

    print(f"[1/2] Downloading Docling layout + TableFormer models into\n      {ART_DIR}")
    t0 = time.time()
    download_models(
        output_dir=ART_DIR,
        progress=True,
        with_layout=True,
        with_tableformer=True,
        # everything else off: OCR, picture classifier, code/formula, form fields, VLMs
        with_tableformer_v2=False,
        with_form_field_classifier=False,
        with_code_formula=False,
        with_picture_classifier=False,
        with_rapidocr=False,
        with_easyocr=False,
    )
    print(f"      done in {time.time() - t0:.0f} s, {folder_size_mb(ART_DIR):.0f} MB on disk")
    for sub in sorted(p.name for p in ART_DIR.iterdir() if p.is_dir()):
        print(f"      - {sub}")


def verify() -> bool:
    # From here on Hugging Face must not be contacted: everything comes from ART_DIR.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    os.environ["DO_NOT_TRACK"] = "1"

    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption

    print(f"\n[2/2] Offline check: converting {TEST_PDF.name} with HF_HUB_OFFLINE=1")
    if not TEST_PDF.exists():
        print(f"      ! test PDF not found: {TEST_PDF}")
        return False
    opts = PdfPipelineOptions(artifacts_path=str(ART_DIR), do_ocr=False)
    opts.do_table_structure = True
    opts.table_structure_options.mode = TableFormerMode.ACCURATE
    opts.table_structure_options.do_cell_matching = True
    conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
    t0 = time.time()
    res = conv.convert(str(TEST_PDF))
    doc = res.document
    n_tables = len(doc.tables)
    n_pages = len(doc.pages)
    print(f"      status={res.status.name}  pages={n_pages}  tables={n_tables}  "
          f"time={time.time() - t0:.1f} s")
    for i, t in enumerate(doc.tables, 1):
        pages = sorted({p.page_no for p in t.prov})
        data = t.data
        print(f"      table {i}: page(s) {pages}, {data.num_rows} rows x {data.num_cols} cols")
    return n_tables > 0


def main() -> int:
    ART_DIR.mkdir(parents=True, exist_ok=True)
    if "--verify-only" not in sys.argv:
        download()
    ok = verify()
    print("\nRESULT:", "OK - Docling works fully offline from models\\docling" if ok
          else "FAILED - no tables extracted, see messages above")

    print("\nNext, pull the Ollama models (online, once):")
    for m in OLLAMA_MODELS:
        print(f"    ollama pull {m}")
    print("Then check with:  ollama list   and   powershell -File setup\\check_env.ps1")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
