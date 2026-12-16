<img src="web/logo.svg" alt="OffGrid AI logo" width="72">

# OffGrid AI - offline datasheet & pinout assistant

Ask questions about IC datasheets on a laptop with Wi-Fi **off**. Answers come only from the PDFs you load, with
`[PDF file | Page X | Table/Section]` citations and the exact source row highlighted on the page. Register tables become
ready-to-paste **C `#define`** or **Verilog `localparam`** blocks, and anything not in the datasheet gets
`NOT FOUND IN PROVIDED DATASHEET`. Built for VELTRAXX 2.0, challenge VTX-T3-04.

- **Hybrid retrieval:** BM25 (exact names / hex / part codes) + dense embeddings in a **FAISS** index, fused by RRF.
- **Exact search:** type a bare `0x40013000`, `LM358` or `TIM1_CR1` to get the matching rows verbatim, cited.
- **Two or more PDFs:** a question that names no part is answered per datasheet, each value citing its own file.
- **Pin voltage check:** "Can I connect a 5 V signal to PA5?" reads the pin's I/O structure and the absolute-maximum
  input row, cites both, and flags a 3.3 V / 5 V conflict (no LLM).

## Install (Windows 10/11)
1. **Download the setup:** [OffGridAI-Setup.zip](https://github.com/rashvanth2007-byte/neural-nexus/releases/latest/download/OffGridAI-Setup.zip)
2. Unzip it anywhere (for example into `Documents`); it creates an `OffGridAI` folder.
3. Double-click **`Setup.bat`**. It needs internet once (about 4 GB: Python packages, PDF-parsing models, the
   local `phi4-mini` model via Ollama) and installs Python 3.11 / Ollama with winget if they are missing.
4. Open **OffGrid AI** from the Start menu or the desktop. From now on everything runs offline.

Web version instead of the app window: double-click `Start OffGrid AI.bat` (opens http://127.0.0.1:8765 in Chrome).

Or from PowerShell:
```powershell
irm https://github.com/rashvanth2007-byte/neural-nexus/releases/latest/download/OffGridAI-Setup.zip -OutFile OffGridAI-Setup.zip
Expand-Archive OffGridAI-Setup.zip -DestinationPath .; cd OffGridAI; .\Setup.bat
```

**Needs:** Windows 10/11, 16 GB RAM recommended (8 GB works with `-Model qwen2.5:1.5b`), ~6 GB disk.

---

## Developing (VS Code)
Open **this folder** in VS Code (`code .`). `Setup.bat` creates `.venv\` and `models\` here; `.vscode\` already
points at them.

| Where | What |
|---|---|
| `server.py` | FastAPI server: API + serves `web/` |
| `core/` | pipeline: ingest (tables + diagram text), retrieve (BM25 + FAISS vectors), generate, verify, cite, export (C / Verilog), codegen, pincheck (3.3 V / 5 V) |
| `web/` | the UI (`index.html`, `app.js`, `app.css`) |
| `desktop/` | desktop app: `OffGridAI.pyw` (own Chrome window), `install.ps1` (Start menu + desktop shortcut) |
| `scripts/start_app.ps1` | start Ollama + server, open Chrome |
| `tests/` | pytest suite |
| `data/` | local library (SQLite + uploaded PDFs) |

## Run (Wi-Fi can be off)
In VS Code: **Run and Debug** -> "Web server" or "Desktop app"; **Terminal -> Run Task** -> "Start app", "Run tests".
From a terminal in this folder:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_app.ps1      # Ollama + server on http://127.0.0.1:8765, opens Chrome
powershell -ExecutionPolicy Bypass -File desktop\install.ps1        # install the desktop app (-Uninstall removes it)
.venv\Scripts\python -m core.ingest testdata\synthetic           # ingest PDFs (Docling, PyMuPDF fallback; add --pymupdf to force it)
.venv\Scripts\python -m core.generate "What is the max current on GPIO pin PA5 of the NX32F401?"
.venv\Scripts\python -m pytest -q
```

## What runs where
| Piece | File(s) | Address |
|---|---|---|
| Web server (FastAPI + uvicorn) | `server.py` | `127.0.0.1:8765` |
| Web UI (plain HTML/CSS/JS, no CDN, no web fonts) | `web/index.html`, `web/app.css`, `web/app.js` | served by the server at `/` |
| Pipeline | `core/` (ingest, tokenizer, store, index, retrieve, generate, verify, cite, export, llm, netguard) | in-process |
| LLM + embeddings | Ollama: `phi4-mini` (fallback `qwen2.5:1.5b`), `nomic-embed-text` | `127.0.0.1:11434` |
| Data | `data/chunks.db` (SQLite: docs, chunks, tables, vectors), `data/pdfs/` | local files |

Importing `core` sets the offline environment variables and installs `core/netguard.py`, which patches
`socket.connect`, `connect_ex`, `getaddrinfo`, `sendto` and `sendmsg`: anything that is not loopback is refused
and counted. The UI's shield badge shows "0 external calls" (and the number of blocked attempts, if any).

## The four views
- **Ask** — the left "cabinet" holds one drawer per loaded datasheet (drawers pull out by search rank, open when
  cited, dim when searched but not cited). The middle shows the answer card: **Verified** (value checked against the
  quoted row), **Refused** ("Not found in the provided datasheets." plus the gate or verifier reason), or
  **Sources** (retrieval-only, when the LLM is offline). The right pane renders the cited PDF page with the
  quoted row highlighted. Search method: Hybrid / Keyword / Vector.
- **Library** — upload PDFs (parsed on this laptop, progress log shown) and delete datasheets.
- **Table explorer** — original page beside the extracted grid, with JSON and C-header export.
- **Evidence** — architecture diagram (`docs/architecture.svg`), offline shield, model bench
  (`eval/bench.json`), evaluation (`eval/results.json`).

Keys: `/` focus the question box · `[` `]` previous/next citation · `P` projector mode (larger type).

## API (all on 127.0.0.1:8765)
`GET /api/status` · `GET /api/docs` · `DELETE /api/docs/{id}` · `POST /api/upload` + `GET /api/jobs/{id}` ·
`POST /api/ask` (server-sent events: `stage` …, then `result`) · `GET /api/page/{doc}/{page}.png` ·
`GET /api/tables`, `/api/tables/{id}` · `GET /api/evidence` · `GET /api/architecture.svg` · OpenAPI UI at `/api/docs-ui`.

The earlier prototype UI is archived in `legacy_*/` (not used, not maintained).
