# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Custom local web app (user choice, 2026-12-08): Python FastAPI server on `localhost` serving a hand-built HTML/CSS/JS front end. No CDN, no web fonts from the internet, no external requests of any kind: every asset ships in the repo. Served by uvicorn on `http://127.0.0.1:8765` (`setup\start_app.ps1`); views: Ask, Library, Table explorer, Evidence. Replaces the earlier prototype UI (archived, unused). PRACTICE BUILD: rehearsal only, the competition build happens onsite.

## Users

- **Primary:** an electronics engineer or student at a lab bench, mid-task (wiring a board, writing firmware), who needs one exact fact from a datasheet (a pin's alternate functions, a current limit, a register bit-field) and needs to trust it without re-reading 100 pages.
- **Equally important during the hackathon:** the VELTRAXX 2.0 jury watching a 5-minute live demo on a projector, who must see that the tool is offline, cites exact pages, and refuses instead of guessing.

## Product Purpose

OffGrid AI is a 100% offline assistant for IC datasheets. Engineers drop in PDF datasheets and ask pinout, electrical-spec and register questions; the tool answers only from the documents, shows the exact page with the source text highlighted, and says "Not found in the provided datasheets" when the data is absent. Success: every shown answer is correct and traceable; no answer is ever invented.

## Positioning

Unlike general chat assistants, it never answers from memory and never needs the internet: answers are checked by code against the datasheet text before they are shown, citations (page, section, table) are attached by code rather than written by the model, and it passes a live Wi-Fi-off audit.

## Operating Context

- Runs on a single Windows laptop (i7-13620H, RTX 3050 6 GB @ 35 W, 16 GB RAM) with Wi-Fi off; local LLM (phi4-mini via Ollama) and embeddings run on the same machine.
- Used beside hardware work: quick question → exact value → glance at the highlighted page → back to the bench.
- Demo setting: projector, judges asking follow-up questions, airplane-mode audit performed live.
- Challenge: VELTRAXX 2.0, VTX-T3-04, Tier A (Junior). Team: Neural Nexus (3 members).

## Capabilities and Constraints

- Ingest multi-page PDF datasheets (tables preserved, multi-page tables merged, headers repeated).
- Ask: hybrid retrieval (BM25 + vector), refusal gates, grounded generation, verifier; answer states: verified, not found (refused, with reason), retrieval-only (LLM offline).
- Citations: document, page, section, table caption, verbatim quote, highlighted page image.
- Table explorer: original page vs extracted structured table; JSON and C header export.
- Evidence for the jury: architecture diagram, model quantization specs and tokens/sec, evaluation results (BM25 vs vector vs hybrid), offline audit counter.
- Hard constraint: zero network access other than loopback. The LLM never writes page numbers or citations.
- Answers take roughly 2–10 s locally; the UI must show progress honestly during that time.

## Brand Commitments

- Name: **OffGrid AI** (renamed from Neural Nexus, user, 2026-12-15; the team keeps the name Neural Nexus). Logo: the OG "broken ring" monogram, `web/logo.svg` (chosen by the user, 2026-12-15). Colors and typography are otherwise delegated (user, 2026-12-08).

## Evidence on Hand

- Synthetic test datasheets: `../testdata/synthetic/` (fictional parts NX32F401, NXS280, NX16L0).
- Gold eval set: `../eval/questions.json` (34 questions, 7 unanswerable); results in `../eval/results.json`; model benchmark in `../eval/bench.json` once measured.
- No customers, testimonials or accuracy claims exist beyond what the eval measures; never invent them.

## Product Principles

1. Trust is the product: show how each answer was checked, and make refusals as clear and respectable as answers.
2. The source is one glance away: every value links to its highlighted page.
3. Bench speed: the common path is type → answer → glance, with no setup screens in the way.
4. Honest state: offline status, model status and progress are always truthful and visible.
5. Demo-legible without a demo mode that lies: the same screens must read on a projector.

## Accessibility & Inclusion

Readable on a projector at distance (large type option), keyboard-operable (ask, navigate citations), WCAG AA contrast.
