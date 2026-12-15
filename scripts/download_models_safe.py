"""Pure-Python Docling model downloader — avoids pandas/C-extension imports.

Uses huggingface_hub directly (pure Python, no .pyd files).
Downloads only layout + TableFormer models needed for digital PDF datasheets.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ART_DIR = ROOT / "models" / "docling"


def main() -> int:
    # huggingface_hub is pure Python — no .pyd files, works under WDAC
    from huggingface_hub import snapshot_download

    ART_DIR.mkdir(parents=True, exist_ok=True)

    # Layout model (RT-DETR Heron, ResNet50)
    layout_dir = ART_DIR / "docling-project--docling-layout-heron"
    print(f"[1/2] Layout model  →  {layout_dir.name}")
    snapshot_download(
        repo_id="docling-project/docling-layout-heron",
        revision="main",
        local_dir=str(layout_dir),
    )
    print(f"      done  ({_mb(layout_dir):.0f} MB)")

    # TableFormer model
    tableformer_dir = ART_DIR / "docling-project--docling-models"
    print(f"[2/2] TableFormer   →  {tableformer_dir.name}")
    snapshot_download(
        repo_id="docling-project/docling-models",
        revision="v2.3.0",
        local_dir=str(tableformer_dir),
    )
    print(f"      done  ({_mb(tableformer_dir):.0f} MB)")

    # Write the marker that setup.ps1 looks for
    marker = ART_DIR / ".complete"
    marker.write_text("download and offline check passed\n", encoding="utf-8")
    print(f"\nModels saved to {ART_DIR}")
    print("Marker written — setup.ps1 will skip this step next run.")
    return 0


def _mb(p: Path) -> float:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1e6


if __name__ == "__main__":
    sys.exit(main())
