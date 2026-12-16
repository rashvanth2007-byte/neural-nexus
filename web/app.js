/* OffGrid AI - offline datasheet assistant UI. No framework, no network beyond this laptop's own server. */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

/** Build DOM safely: text is always text, never parsed as HTML (answers come from a model). */
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "html") el.innerHTML = v; // only ever used with static strings written here
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const svgIcon = (d, cls = "") => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 16 16"); s.setAttribute("aria-hidden", "true"); if (cls) s.setAttribute("class", cls);
  s.innerHTML = d; return s;
};
const ICON_ARROW = '<path d="M3 8h9M8.5 4.5 12 8l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>';
const tick = () => h("i", { class: "tick", "aria-hidden": "true" });
const minus = (s) => String(s).replace(/(^|[\s(])-(?=\d)/g, "$1−");
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
const secs = (ms) => (ms == null ? "–" : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`);

/* ------------------------------------------------------------------ state */
const S = {
  view: "ask", mode: "hybrid", busy: false, docs: [], status: null, result: null, turnEl: null, viewTurn: null,
  cite: 0, viewer: { doc: null, page: 1, pages: 1, zoom: 1, marks: null, label: "", seq: 0 },
  pageInfo: new Map(), tables: [], tableCur: null,
  reqId: 0, pendingQ: null,
};
const ZMIN = 0.5, ZMAX = 2.5;   // zoom is a multiple of the pane width: 1 = fit

/** "phi4-mini:latest" + Ollama details -> "Phi-4-mini · 3.8B · Q4_K_M". */
function modelLabel(name, info) {
  if (!name) return "";
  const base = name.replace(/:latest$/, "").replace(/^phi(\d)/i, "Phi-$1");
  return [base, info?.parameters, info?.quantization].filter(Boolean).join(" · ");
}
const LOGO = '<path d="M61.9 58.5 A19 19 0 1 1 47.3 46.3"/><circle cx="64" cy="44" r="3.5"/><path d="M101.4 51.6 A19 19 0 1 0 107 65 L91 65"/>';

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  let body = null;
  try { body = await res.json(); } catch { /* non-JSON */ }
  if (!res.ok) throw new Error((body && body.detail) || `The local server answered ${res.status}.`);
  return body;
}

/* ------------------------------------------------------------------ routing */
function route() {
  const v = (location.hash || "#ask").slice(1).split("?")[0];
  S.view = ["ask", "library", "tables", "evidence"].includes(v) ? v : "ask";
  for (const m of $$("main.view")) m.hidden = m.dataset.view !== S.view;
  $$(".tabs a").forEach((a) => (a.dataset.view === S.view ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  if (S.view === "library") renderLibrary();
  if (S.view === "tables") loadTables();
  if (S.view === "evidence") loadEvidence();
  if (S.view === "ask") setTimeout(() => $("#q").focus({ preventScroll: true }), 0);
}

/* ------------------------------------------------------------------ status + docs */
async function loadStatus() {
  try {
    S.status = await api("/api/status");
  } catch {
    S.status = null;
  }
  renderStatus();
}

function renderStatus() {
  const st = S.status;
  const shield = $("#shield");
  shield.replaceChildren();
  if (!st) {
    shield.append(h("span", { class: "dot dot-bad", "aria-hidden": "true" }), h("span", { class: "shield-label" }, "Server not running"));
    $("#s-llm").textContent = "–"; $("#s-emb").textContent = "–"; $("#s-net").textContent = "Server not running";
    $("#s-net-dot").className = "dot dot-bad";
    return;
  }
  const sh = st.shield || {};
  const ext = sh.external_calls || 0;
  shield.append(
    h("span", { class: `dot ${sh.installed && !ext ? "dot-ok" : "dot-bad"}`, "aria-hidden": "true" }),
    h("span", { class: "shield-label" }, sh.installed ? "Offline" : "Network guard off"),
    h("span", { class: "shield-text" }, plural(ext, "external call"), sh.blocked_attempts ? ` · ${plural(sh.blocked_attempts, "blocked")}` : ""),
  );
  const llm = st.models?.llm, emb = st.models?.embed;
  const sLlm = $("#s-llm");
  sLlm.textContent = llm ? modelLabel(llm, st.models.llm_info) : (st.ollama?.ok ? "no chat model pulled" : "offline: answers show sources only");
  sLlm.classList.toggle("warn", !llm);
  $("#s-emb").textContent = emb ? modelLabel(emb, st.models.embed_info) : "offline: keyword search only";
  $("#s-emb").classList.toggle("warn", !emb);
  $("#s-gpu-wrap").hidden = !st.gpu;
  $("#s-gpu").textContent = st.gpu || "";
  $("#s-vec").textContent = st.vector_index || "–";
  const L = st.library || {};
  const safe = sh.installed && !ext;
  $("#s-net-dot").className = `dot ${safe ? "dot-ok" : "dot-bad"}`;
  $("#s-net").textContent = safe ? "Wi-Fi not needed · all data stays on this laptop" : `${plural(ext, "external call")} this session`;
  $("#cab-count").textContent = L.docs ? String(L.docs) : "";
  if (!S.result && !S.busy && S.view === "ask" && !$("#answer").firstChild) renderWelcome();
}

async function loadDocs() {
  try {
    S.docs = await api("/api/docs");
  } catch {
    S.docs = [];
  }
  renderCabinet();
  if (S.view === "library") renderLibrary();
  fillDocSelect();
}
const docById = (id) => S.docs.find((d) => d.doc_id === id);

/* ------------------------------------------------------------------ cabinet */
function slipFor(d) {
  return h("span", { class: "slip" },
    h("b", {}, d.title),
    h("span", { title: d.subtitle || d.filename }, d.subtitle || d.filename),
    h("em", {}, `${plural(d.pages || 0, "page")} · ${plural(d.n_tables || 0, "table")}`));
}

function renderCabinet() {
  const ol = $("#drawers");
  ol.replaceChildren();
  if (!S.docs.length) {
    ol.append(h("li", { class: "slot slot-empty" }, "No datasheets loaded."));
    return;
  }
  for (const d of S.docs) {
    const tray = h("div", { class: "tray" }, h("span", { class: "cap" }, "Cited pages"), h("div", { class: "cards" }));
    const dr = h("div", { class: "drawer", id: `drawer-${d.doc_id}`, "data-doc": d.doc_id },
      h("button", { class: "front", type: "button", title: `Open ${d.title} page 1`, onclick: () => openPage(d.doc_id, 1, null, "") },
        slipFor(d),
        h("span", { class: "rank", "aria-hidden": "true" }, h("big", {}, "–"))),
      h("div", { class: "tray-wrap" }, h("div", {}, tray)));
    ol.append(h("li", { class: "slot" }, dr));
  }
  if (S.result) applyDrawers(S.result, true);
}

function resetDrawers() {
  for (const dr of $$(".drawer")) {
    dr.classList.remove("open", "dim", "searched");
    dr.style.setProperty("--pull", "0px");
    dr.style.removeProperty("--delay");
    $(".rank big", dr).textContent = "–";
  }
}

/** Signature move: searched drawers slide out by rank; cited drawers open to their page tabs; the rest dim. */
function slideDrawers(ranked) {
  const pulls = [28, 15, 7, 4];
  (ranked || []).forEach((r, i) => {
    const dr = $(`#drawer-${r.doc_id}`);
    if (!dr) return;
    dr.classList.add("searched");
    dr.style.setProperty("--delay", `${i * 45}ms`);
    dr.style.setProperty("--pull", `${pulls[Math.min(i, pulls.length - 1)]}px`);
    $(".rank big", dr).textContent = String(i + 1);
  });
}

/** Drawers a refusal was scoped to: the top-ranked one, else the part(s) the question named. */
function scopedDocs(r) {
  const ranked = r.docs_ranked || [];
  if (ranked.length) return [ranked[0].doc_id];
  const ids = r.scope_ids || [];
  if (ids.length && ids.length < S.docs.length) return ids;
  const m = (r.retrieval?.scope || "").match(/^scoped to (.+)$/i);
  if (m) return m[1].split(", ").map(docIdByTitle).filter((x) => x != null);
  return [];
}

/** Part names a refusal was scoped to, for the slip cap. */
function scopedLabel(r) {
  const m = (r.retrieval?.scope || "").match(/^scoped to (.+)$/i);
  if (m) return m[1];
  const ids = r.scope_ids || [];
  if (ids.length && ids.length < S.docs.length) return ids.map((id) => docById(id)?.title).filter(Boolean).join(", ") || null;
  return null;
}

function applyDrawers(r, instant) {
  resetDrawers();
  slideDrawers(r.docs_ranked);
  const cites = r.citations || [];
  const cited = new Set(cites.map((c) => c.doc_id));
  // drawers that stay full blue once a result exists; everything else dims
  let keep = cited;
  if (r.status === "refused") {
    // a "which part?" refusal keeps the datasheets that could answer it lit
    keep = new Set(r.stage === "clarify" ? r.retrieval?.gate?.candidate_ids || [] : scopedDocs(r));
    for (const id of keep) { const dr = $(`#drawer-${id}`); if (dr) dr.style.setProperty("--pull", "28px"); }
  } else if (!cites.length) {
    keep = new Set((r.closest || []).map((n) => docIdByTitle(n.doc)).filter((x) => x != null));
  }
  for (const dr of $$(".drawer")) {
    const id = Number(dr.dataset.doc);
    const cards = $(".cards", dr);
    cards.replaceChildren();
    if (cited.has(id)) {
      cites.forEach((c, i) => {
        if (c.doc_id !== id) return;
        const label = c.table ? c.table.replace(/^(Table\s*\d+).*$/i, "$1") : (c.section || "Text").replace(/^(\d+(\.\d+)*)\s.*/, "§ $1");
        const small = c.table ? c.table.replace(/^Table\s*\d+\s*[.:]?\s*/i, "") : c.section || "";
        cards.append(h("button", { class: "card", type: "button", "aria-pressed": String(i === S.cite), "data-cite": i, onclick: () => selectCite(i), title: `Show citation [${i + 1}]` },
          h("span", { class: "t" }, `p.${c.page}`),
          h("span", { class: "b" }, h("strong", {}, label), h("small", {}, `${small} · [${i + 1}]`))));
      });
      const nPages = new Set(cites.filter((c) => c.doc_id === id).map((c) => c.page)).size;
      $(".tray .cap", dr).textContent = `Cited · ${plural(nPages, "page")}`;
      dr.classList.add("open");
    } else if (!keep.has(id)) {
      dr.classList.add("dim");
    }
  }
  if (instant) for (const dr of $$(".drawer")) dr.style.setProperty("--delay", "0ms");
}

/* ------------------------------------------------------------------ ask */
const STAGES = [["retrieve", "Retrieve"], ["gate", "Gate"], ["generate", "Generate"], ["verify", "Verify"]];
const STAGE_NAMES = {
  scope: "Part check", entity: "Entity check", evidence: "Key-term check", confidence: "Retrieval confidence",
  empty: "Library", vector: "Vector index", "llm-not-found": "Model: not stated", verifier: "Verifier",
  clarify: "Which part?",
};

function stampRow(run) {
  return h("div", { class: "stamps", "aria-label": "Pipeline" }, STAGES.map(([k, label]) => {
    const st = run.stages[k] || {};
    return h("span", { class: `stamp ${st.state || ""}`.trim(), "data-stage": k },
      st.label || label, st.ms != null ? h("small", {}, secs(st.ms)) : null);
  }));
}

/** Chat layout: the question as the user's bubble, the card as the assistant's reply beside the logo. */
/** Each question opens a new turn at the end of the conversation; earlier turns stay above it. */
function newTurn(q) {
  const area = $("#answer");
  let thread = $(".thread", area);
  if (!thread) { thread = h("div", { class: "thread" }); area.replaceChildren(thread); }
  const av = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  av.setAttribute("viewBox", "18 38 96 54"); av.setAttribute("aria-hidden", "true"); av.innerHTML = LOGO;
  const turn = h("div", { class: "turn" }, h("div", { class: "msg-u" }, h("p", {}, q)), h("div", { class: "msg-a" }, h("span", { class: "av" }, av)));
  thread.append(turn);
  S.turnEl = turn;
  return turn;
}

/** Put the assistant's card into the current turn and bring the turn into view. */
function put(card, q) {
  const turn = S.turnEl && S.turnEl.isConnected ? S.turnEl : newTurn(q);
  const msg = $(".msg-a", turn);
  msg.replaceChildren(msg.firstChild, card);
  const area = $("#answer");
  area.scrollTo({ top: Math.max(0, turn.offsetTop - 12), behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

/** Make an earlier turn's answer the one the sources, drawers and viewer follow. */
function focusTurn(turn) {
  if (!turn || !turn._r || turn === S.viewTurn) return;
  S.viewTurn = turn;
  S.result = turn._r;
  applyDrawers(turn._r, true);
}

function renderWorking(run) {
  put(h("article", { class: "slip-card", "aria-busy": "true" },
    h("div", { class: "slip-h" }, h("span", { class: "cap" }, "Working"), h("span", { class: "tag tag-pending" }, "Checking")),
    stampRow(run),
    h("p", { class: "sent", style: { marginTop: "1rem", color: "var(--ink2)" } }, "Searching the datasheets and checking the answer…")), run.q);
}

/** Pipeline and checks folded away: the answer and its source come first. */
function howChecked(run, grid) {
  const n = $$(".chk", grid).filter((c) => !c.classList.contains("bad") && !c.classList.contains("neutral")).length;
  const total = run ? performance.now() - run.t0 : null;
  return h("details", { class: "how-chk" },
    h("summary", {}, `How this was checked · ${plural(n, "check")} passed${total ? ` · ${secs(total)}` : ""}`),
    run ? stampRow(run) : null, grid);
}

function answerActs(r) {
  const copy = h("button", { class: "act", type: "button" }, "Copy answer");
  copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(r.answer || ""); copy.textContent = "Copied"; } catch { copy.textContent = "Copy failed"; }
    setTimeout(() => { copy.textContent = "Copy answer"; }, 1500);
  });
  return h("div", { class: "ans-acts" }, copy, h("button", { class: "act", type: "button", onclick: () => ask(r.question) }, "Ask again"));
}

function updateStamps(run) {
  const row = S.turnEl && $(".stamps", S.turnEl);
  if (row) row.replaceWith(stampRow(run));
}

async function ask(question) {
  const q = (question || "").trim();
  if (!q) { $("#q").focus(); return; }
  if (S.busy) return;
  S.busy = true;
  $("#ask-btn").disabled = true;
  $("#q").value = "";
  S.result = null;
  S.pendingQ = q;
  resetDrawers();
  if (!S.viewer.doc) showViewerEmpty();
  newTurn(q);
  const run = { id: ++S.reqId, q, t0: performance.now(), stages: { retrieve: { state: "active" } } };
  renderWorking(run);
  let result = null;
  try {
    const res = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: q, mode: S.mode }) });
    if (!res.ok) {
      let msg = `The local server answered ${res.status}.`;
      try { msg = (await res.json()).detail || msg; } catch { /* keep */ }
      throw new Error(msg);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const raw = buf.slice(0, i);
        buf = buf.slice(i + 2);
        const ev = onEvent(raw, run);
        if (ev && ev.type === "result") result = ev.data;
        if (ev && ev.type === "error") throw new Error(ev.data.message);
      }
    }
    if (!result) throw new Error("The answer stream ended early.");
    if (run.id !== S.reqId) return; // a newer question owns the screen
    finishStamps(run, result);
    $("#s-last").textContent = [secs(performance.now() - run.t0), result.tokens_per_s ? `${Math.round(result.tokens_per_s)} tok/s` : ""].filter(Boolean).join(" · ");
    showResult(result, run, true);
  } catch (e) {
    renderError(q, e.message || String(e));
  } finally {
    S.busy = false;
    S.pendingQ = null;
    $("#ask-btn").disabled = false;
    loadStatus();
  }
}

function onEvent(raw, run) {
  let type = "message", data = "";
  for (const line of raw.split("\n")) {
    if (line.startsWith("event:")) type = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }
  let d = {};
  try { d = JSON.parse(data || "{}"); } catch { return null; }
  if (type === "stage") {
    const st = run.stages;
    // The gate event's own `stage` field is overwritten server-side by the gate outcome
    // ("passed", "scope", "confidence"...), so recognise it by its payload instead.
    const isGate = d.stage === "gate" || (typeof d.ok === "boolean" && Array.isArray(d.docs_ranked));
    if (isGate) {
      st.retrieve = { state: "done", ms: d.t_ms };
      st.gate = d.ok ? { state: "done", ms: 0 } : { state: "fail", label: STAGE_NAMES[d.stage] || "Gate" };
      if (d.ok) st.generate = { state: "active" };
      // drawers move while the model is still generating; a stale stream must not move them
      if (run.id === S.reqId && S.busy && !S.result) slideDrawers(d.docs_ranked);
      run.gateAt = d.t_ms;
    } else if (d.stage === "generate") {
      st.generate = { state: "active", label: d.attempt > 1 ? "Generate · retry" : "Generate" };
      if (d.attempt > 1) st.verify = { state: "fail", label: "Verify · 1st draft rejected" };
    } else if (d.stage === "verify") {
      st.generate = { state: "done", ms: d.t_ms - (run.gateAt || 0), label: st.generate?.label };
      st.verify = { state: "active" };
    }
    updateStamps(run);
  }
  return { type, data: d };
}

function finishStamps(run, r) {
  const st = run.stages;
  st.retrieve = st.retrieve?.state === "done" ? st.retrieve : { state: "done", ms: r.retrieval?.timings?.retrieval_ms };
  const gateStage = ["scope", "entity", "evidence", "confidence", "empty", "vector", "clarify"];
  if (r.status === "refused" && gateStage.includes(r.stage)) {
    st.gate = { state: "fail", label: STAGE_NAMES[r.stage] || "Gate" };
    st.generate = { state: "skip", label: "Generate · skipped" };
    st.verify = { state: "skip", label: "Verify · skipped" };
  } else if (r.status === "retrieval-only") {
    st.gate = { state: "done" };
    st.generate = { state: "fail", label: "Model offline" };
    st.verify = { state: "skip" };
  } else {
    st.gate = { state: "done" };
    st.generate = { state: r.stage === "llm-not-found" ? "fail" : "done", ms: r.llm_ms, label: r.stage === "llm-not-found" ? "Model: not stated" : st.generate?.label };
    if (r.stage === "pincheck") { st.generate = { state: "done", label: "Pin check · no LLM" }; st.verify = { state: "done", label: "Two rows cited" }; }
    else if (r.stage === "search") { st.generate = { state: "done", label: "Exact match · no LLM" }; st.verify = { state: "done", label: "Copied verbatim" }; }
    else if (r.status === "code") { st.generate = { state: "done", label: "Table → code" }; st.verify = { state: "done", label: "Copied verbatim" }; }
    else if (r.status === "verified") st.verify = { state: "done", label: "Verify" };
    else if (r.stage === "verifier") st.verify = { state: "fail", label: "Verify · withheld" };
    else st.verify = { state: "skip" };
  }
}

/* ------------------------------------------------------------------ results */
function headerLabel(r) {
  const docs = [...new Set((r.citations || []).map((c) => c.doc))];
  const ents = r.retrieval?.entities || {};
  const bits = [...docs, ...(ents.pins || []), ...(ents.regs || []), ...(ents.hex || [])];
  return ["Answer", ...bits.slice(0, 4)].join(" · ");
}

/** Regex source for a checked number as the answer may print it: 4096 also matches 4,096 and 4 096. */
function numPattern(num) {
  const [int, frac] = num.split(".");
  const digits = int.replace(/^[+-]/, "");
  let grouped = digits;
  if (digits.length > 3) {
    const parts = [];
    for (let i = digits.length; i > 0; i -= 3) parts.unshift(digits.slice(Math.max(0, i - 3), i));
    grouped = parts.join("[,\\u202f ]?");
  }
  const sign = int.startsWith("-") ? "[-−–]" : "";
  return sign + grouped + (frac ? "\\." + frac : "");
}

function bigValue(r) {
  const ch = r.checked || [];
  const pol = ch.find((c) => c.kind === "polarity" && c.ok);
  if (pol) return h("div", { class: "big yesno" }, pol.value);
  const withUnit = ch.find((c) => c.kind === "value" && c.ok && /\s\S+$/.test(c.value));
  if (withUnit) {
    const m = withUnit.value.match(/^(\S+)\s+(.+)$/);
    const shown = (r.answer || "").match(new RegExp(`(?<![\\w.,])${numPattern(m[1].replace(/^\+/, ""))}(?![\\d])`));
    return h("div", { class: "big" }, minus(shown ? shown[0] : m[1]), h("small", {}, m[2]));
  }
  const hx = ch.find((c) => c.kind === "hex" && c.ok);
  if (hx) return h("div", { class: "big hexv" }, hx.value);
  return null;
}

function paramsFor(c) {
  if (!c) return null;
  const dl = h("dl", { class: "params" });
  if (c.row && c.row.header && c.row.cells) {
    let n = 0;
    c.row.header.forEach((head, i) => {
      const v = (c.row.cells[i] || "").trim();
      if (!v || v === "-" || n >= 6 || !head) return;
      n++;
      dl.append(h("div", {}, h("dt", {}, head), h("dd", {}, minus(v))));
    });
    if (n) return dl;
  }
  dl.append(h("div", {}, h("dt", {}, "Section"), h("dd", {}, c.section || "–")), h("div", {}, h("dt", {}, "Page"), h("dd", {}, `${c.doc} p.${c.page}`)));
  return dl;
}

/** Answer sentence with every checked value and name set in bold. */
function sentence(text, checked) {
  const p = h("p", { class: "sent" });
  const keys = [];
  for (const c of checked || []) {
    if (!c.ok || c.kind === "polarity") continue;
    if (c.kind === "value") {
      const [num, unit] = c.value.split(/\s+/);
      const n = numPattern(num.replace(/^[+]/, ""));
      keys.push(unit ? `${n}\\s?${unit.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}${/^(bit|byte)$/i.test(unit) ? "s?" : ""}` : `(?<![\\w.])${n}(?![\\w.])`);
    } else {
      keys.push(`(?<![\\w])${c.value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\w])`);
    }
  }
  if (!keys.length) { p.textContent = minus(text); return p; }
  const re = new RegExp(`(${keys.sort((a, b) => b.length - a.length).join("|")})`, "gi");
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (m.index > last) p.append(minus(text.slice(last, m.index)));
    p.append(h("b", {}, minus(m[0])));
    last = m.index + m[0].length;
  }
  if (last < text.length) p.append(minus(text.slice(last)));
  return p;
}

function chk(label, value, state = "ok") {
  return h("div", { class: `chk ${state === "ok" ? "" : state}`.trim() },
    h("i", { class: "box", "aria-hidden": "true" }, state === "ok" ? tick() : null),
    h("span", {}, h("b", {}, label), value));
}

function checksFor(r) {
  const ch = r.checked || [];
  const last = (r.attempts || [])[r.attempts.length - 1] || {};
  const located = (last.notes || []).some((n) => /located/.test(n));
  const vals = [...new Set(ch.filter((c) => (c.kind === "value" || c.kind === "hex") && c.ok).map((c) => minus(c.value)))];
  const names = ch.filter((c) => c.kind === "name" && c.ok).map((c) => c.value);
  const pol = ch.find((c) => c.kind === "polarity");
  const grid = h("div", { class: "checks", "aria-label": "Checks" });
  grid.append(chk("Retrieval gate", (r.retrieval?.scope || "passed").replace(/^scoped to /, "Scoped to ")));
  grid.append(chk("Quote", located ? "Source row matched" : `${plural(last.quotes_ok || (r.citations || []).length, "quote")} found verbatim`));
  grid.append(chk("Values in source", vals.length ? vals.join(" · ") : "no numeric values", vals.length ? "ok" : "neutral"));
  if (names.length) grid.append(chk("Names in source", names.slice(0, 6).join(" · ")));
  if (pol) grid.append(chk("Yes / no", `“${pol.value}” matches the row`));
  grid.append(chk("Local model", `${r.model ? modelLabel(r.model, r.model === S.status?.models?.llm ? S.status.models.llm_info : null) : "–"} · ${secs(r.llm_ms)}${r.tokens_per_s ? ` · ${Math.round(r.tokens_per_s)} tok/s` : ""}`));
  grid.append(chk("Network", plural(r.shield?.external_calls || 0, "external call")));
  return grid;
}

function citeList(r) {
  const wrap = h("div", { class: "cites" });
  wrap.append(h("div", { class: "cites-h" }, h("span", { class: "cap" }, "Sources")));
  (r.citations || []).forEach((c, i) => {
    const where = [c.section, c.table].filter(Boolean).join(" · ");
    const quote = c.row && c.row.cells ? c.row.cells.map((x) => x || "-").join(" | ") : c.quote;
    wrap.append(h("button", { class: "cite", type: "button", "aria-pressed": String(i === S.cite), "data-cite": i, onclick: (e) => { focusTurn(e.currentTarget.closest(".turn")); selectCite(i); } },
      h("span", { class: "n" }, String(i + 1)),
      h("span", {},
        h("span", { class: "cite-meta" }, h("span", { class: "cite-label", title: `${c.doc} datasheet` }, "[", h("b", {}, c.file || c.doc), ` | Page ${c.page} | ${c.table || c.section || "Text"}]`)),
        h("q", {}, minus(quote)))));
  });
  return wrap;
}

function renderVerified(r, run) {
  const top = r.citations?.[S.cite] || r.citations?.[0];
  const big = r.note ? null : bigValue(r); // one big value would mix datasheets in a per-datasheet answer
  const card = h("article", { class: "slip-card" },
    h("div", { class: "slip-h" }, h("span", { class: "cap" }, headerLabel(r)), h("span", { class: "tag tag-ok tag-lg" }, tick(), "Verified")),
    sentence(r.answer, r.checked),
    r.note ? h("p", { class: "ref-why" }, r.note) : null,
    !r.note && (big || (top && top.row)) ? h("div", { class: "val" }, big, paramsFor(top)) : null,
    citeList(r),
    howChecked(run, checksFor(r)),
    answerActs(r));
  put(card, r.question);
}

function renderCode(r, run) {
  const c = r.code || {};
  let lang = c.lang === "verilog" ? "verilog" : "c";
  const pre = h("pre", { class: "code code-gen" });
  const tabs = h("div", { class: "seg", role: "tablist" });
  const acts = h("div", { class: "acts" });
  const slug = (c.caption || "registers").replace(/[^A-Za-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 40) || "registers";
  const show = (k) => {
    lang = k;
    pre.textContent = k === "verilog" ? c.verilog : c.c;
    for (const b of tabs.children) b.setAttribute("aria-selected", String(b.dataset.k === k));
    acts.replaceChildren(copyBtn(() => pre.textContent, "Copy"),
      dlBtn(() => pre.textContent, k === "verilog" ? `${slug}.vh` : `${slug}.h`, "text/plain"));
  };
  [["c", "C #define"], ["verilog", "Verilog localparam"]].forEach(([k, label]) =>
    tabs.append(h("button", { type: "button", role: "tab", "data-k": k, "aria-selected": "false", onclick: () => show(k) }, label)));
  const card = h("article", { class: "slip-card" },
    h("div", { class: "slip-h" }, h("span", { class: "cap" }, headerLabel(r)), h("span", { class: "tag tag-ok tag-lg" }, tick(), "From table")),
    run ? stampRow(run) : null,
    h("p", { class: "sent", style: { marginTop: "1rem" } }, r.answer),
    r.note ? h("p", { class: "ref-why" }, r.note) : null,
    h("div", { class: "t-tools" }, tabs, acts), pre,
    h("div", { class: "checks", style: { marginTop: "0.6rem" } },
      chk("Values", "copied from the extracted table", "ok"),
      chk("Network", plural(r.shield?.external_calls || 0, "external call"))),
    citeList(r));
  show(lang);
  put(card, r.question);
}

function nearList(items, title) {
  if (!items || !items.length) return null;
  return h("div", {},
    h("p", { class: "cap closest-h" }, title),
    items.map((n) => h("button", { class: "near", type: "button", onclick: () => openPage(docIdByTitle(n.doc), n.page, null, "Closest passage") },
      h("span", { class: "cite-meta" }, h("span", {}, "[", h("b", {}, n.file || n.doc), ` | Page ${n.page} | ${n.section || "Text"}]`), svgIcon(ICON_ARROW, "")),
      h("p", {}, cleanSnippet(n.snippet)))));
}
const docIdByTitle = (t) => (S.docs.find((d) => d.title === t) || {}).doc_id;
const cleanSnippet = (s) => (s || "").replace(/^\[[^\]]+\]\s*(Table:[^\n]*\n)?Section:[^\n]*\n/, "").replace(/\|---[|-]*\|/g, "").replace(/\s+/g, " ").trim();

function renderRefused(r, run) {
  const stageName = STAGE_NAMES[r.stage] || "Check";
  const last = (r.attempts || []).filter((a) => a.answer).pop();
  const draft = r.stage === "verifier" && last ? h("div", { class: "draft" },
    h("p", {}, h("span", { class: "cap" }, "Withheld draft "), h("span", { class: "struck" }, last.answer)),
    h("ul", {}, (last.issues || []).slice(0, 4).map((i) => h("li", {}, i)))) : null;
  const card = h("article", { class: "slip-card" },
    h("div", { class: "slip-h" }, h("span", { class: "cap" }, `Answer · ${scopedLabel(r) || (r.stage === "clarify" ? "no part named" : "no part matched")}`), h("span", { class: "tag tag-refused tag-lg" }, "Refused")),
    run ? stampRow(run) : null,
    h("p", { class: "ref-big" }, r.answer || "NOT FOUND IN PROVIDED DATASHEET"),
    h("p", { class: "ref-why" }, h("b", {}, `${stageName}: `), r.reason || "The datasheets do not state this explicitly."),
    draft,
    nearList(r.closest, "Closest passages"),
    h("div", { class: "checks", style: { marginTop: "0.6rem" } },
      chk("Model output", r.stage === "verifier" ? "withheld: failed verification" : "none", "ok"),
      chk("Network", plural(r.shield?.external_calls || 0, "external call"))));
  put(card, r.question);
}

function renderSources(r, run) {
  const card = h("article", { class: "slip-card" },
    h("div", { class: "slip-h" }, h("span", { class: "cap" }, "Sources only"), h("span", { class: "tag tag-sources tag-lg" }, "No answer drafted")),
    run ? stampRow(run) : null,
    h("p", { class: "ref-big" }, "The local model is not responding."),
    h("p", { class: "ref-why" }, "Search results are shown below. Start Ollama to get verified answers."),
    nearList(r.closest, "Best matching passages"));
  put(card, r.question);
}

function renderError(q, msg) {
  put(h("div", { class: "err", role: "alert" },
    h("h2", {}, "Request failed"),
    h("p", {}, msg),
    h("button", { class: "btn", type: "button", onclick: () => ask(q) }, "Retry")), q);
}

function showResult(r, run, fresh) {
  S.result = r;
  S.cite = 0;
  if (S.turnEl) { S.turnEl._r = r; S.viewTurn = S.turnEl; }
  if (r.status === "verified") renderVerified(r, run);
  else if (r.status === "refused") renderRefused(r, run);
  else if (r.status === "code") renderCode(r, run);
  else renderSources(r, run);
  applyDrawers(r, !fresh);
  if (r.citations && r.citations.length) selectCite(0);
  else if (r.closest && r.closest.length) openPage(docIdByTitle(r.closest[0].doc), r.closest[0].page, null, "Closest passage");
  else if (r.stage === "clarify") showViewerEmpty("Nothing cited", "No part number in the question.", "none cited");
  else if (r.status === "refused") showViewerEmpty("Nothing cited", "No loaded datasheet states this.", "none cited");
  else showViewerEmpty("Nothing cited", "No matching passage.", "none cited");
}

const VIEWER_WELCOME = ["No page open", "The cited page appears here.", "No page open"];

/** Empty viewer: welcome copy by default, refusal copy when a result cites nothing. */
function showViewerEmpty(head = VIEWER_WELCOME[0], text = VIEWER_WELCOME[1], title = VIEWER_WELCOME[2]) {
  const V = S.viewer;
  V.seq++; // drop any page still loading
  Object.assign(V, { doc: null, marks: null, zoom: 1, label: "" });
  $("#v-title").replaceChildren(h("span", { class: "cap" }, "Source"), title === VIEWER_WELCOME[2] ? " " : " · ", h("span", {}, title));
  $("#v-page").textContent = "/ –";
  $("#v-pgn").value = "–";
  $("#v-pgn").disabled = true;
  $("#v-prev").disabled = true;
  $("#v-next").disabled = true;
  const frame = $("#v-frame");
  frame.classList.remove("loading");
  setZoomUI();
  frame.replaceChildren(h("div", { class: "page-empty", id: "v-empty" }, h("p", { class: "page-empty-h" }, head), h("p", {}, text)));
}

function selectCite(i) {
  const r = S.result;
  if (!r || !r.citations || !r.citations[i]) return;
  S.cite = i;
  const turn = S.viewTurn && S.viewTurn.isConnected ? S.viewTurn : $("#answer");
  $$("#answer .cite").forEach((b) => b.setAttribute("aria-pressed", String(turn.contains(b) && Number(b.dataset.cite) === i)));
  $$(".drawer .card").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.cite) === i)));
  const c = r.citations[i];
  openPage(c.doc_id, c.page, { rects: c.rects, region: c.region, row: c.row, size: c.page_size, n: i + 1 }, `Source [${i + 1}]`);
  const vals = $(".val", turn);
  if (vals && c.row) { const p = paramsFor(c); const old = $(".params", vals); if (old && p) old.replaceWith(p); }
}

function renderWelcome() {
  const st = S.status;
  if (!S.viewer.doc) showViewerEmpty();
  if (!S.docs.length) {
    $("#answer").replaceChildren(h("section", { class: "welcome" },
      h("h1", {}, "No datasheets loaded"),
      h("a", { class: "btn", href: "#library" }, "Add datasheets")));
    return;
  }
  const ex = (st && st.examples) || [];
  $("#answer").replaceChildren(h("section", { class: "welcome" },
    ex.length ? h("p", { class: "cap" }, "Examples") : null,
    h("div", { class: "examples" }, ex.map((q) => h("button", { class: "ex", type: "button", onclick: () => ask(q) }, h("span", {}, q), svgIcon(ICON_ARROW))))));
}

/* ------------------------------------------------------------------ page viewer */
async function pageInfo(doc, page) {
  const key = `${doc}/${page}`;
  if (!S.pageInfo.has(key)) S.pageInfo.set(key, api(`/api/page/${doc}/${page}`).catch(() => null));
  return S.pageInfo.get(key);
}

/** PDF-space box the highlight covers: the quoted lines, else the table region. */
function focusBox(m) {
  if (!m) return null;
  const rects = m.rects && m.rects.length ? m.rects : m.row && m.row.bbox ? [m.row.bbox] : m.region ? [m.region] : [];
  if (!rects.length) return null;
  return [Math.min(...rects.map((r) => r[0])), Math.min(...rects.map((r) => r[1])), Math.max(...rects.map((r) => r[2])), Math.max(...rects.map((r) => r[3]))];
}

/** Zoom at which the highlight plus a margin each side fills the pane width (fit up to 2x, in 10% steps). */
function zoomFor(box, size) {
  const W = (size && size[0]) || 595;
  const margin = Math.max(18, W * 0.04);
  const want = Math.min(Math.max(W / Math.max(1, box[2] - box[0] + 2 * margin), 1), 2);
  return Math.round(want * 10) / 10;
}

function setZoomUI() {
  const V = S.viewer;
  const on = !!V.doc, fit = Math.abs(V.zoom - 1) < 0.001;
  const zb = $("#v-zoom");
  zb.textContent = fit ? "Fit" : `${Math.round(V.zoom * 100)}%`;
  zb.disabled = !on;
  zb.title = fit ? "Fit: whole page width (0)" : "Back to fit: whole page width (0)";
  $("#v-in").disabled = !on || V.zoom >= ZMAX;
  $("#v-out").disabled = !on || V.zoom <= ZMIN;
  const rg = $("#v-range");
  rg.disabled = !on;
  rg.value = String(Math.round(V.zoom * 100));
  $("#v-frame").style.width = `${V.zoom * 100}%`;
}

/** Centre an element inside the page pane only (never scrolls the whole page). */
function centreInPane(target) {
  const sc = $("#v-scroll");
  const a = sc.getBoundingClientRect(), b = target.getBoundingClientRect();
  const top = sc.scrollTop + (b.top - a.top) - (sc.clientHeight - b.height) / 2;
  const left = b.width + 32 > sc.clientWidth
    ? sc.scrollLeft + (b.left - a.left) - 16
    : sc.scrollLeft + (b.left - a.left) - (sc.clientWidth - b.width) / 2;
  sc.scrollTo({ top: Math.max(0, top), left: Math.max(0, left), behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

async function openPage(doc, page, marks, label) {
  if (!doc) return;
  const V = S.viewer;
  const seq = ++V.seq;
  const sameDoc = V.doc === doc;
  Object.assign(V, { doc, page, marks: marks || null, label: label || "" });
  if (!sameDoc) V.zoom = 1;
  const d = docById(doc);
  const info = await pageInfo(doc, page);
  if (seq !== V.seq) return; // a newer page request won
  V.pages = info?.pages || d?.pages || 1;
  V.size = (marks && marks.size) || info?.size || [595, 842];
  const fb = focusBox(V.marks);
  if (fb) V.zoom = zoomFor(fb, V.size);
  $("#v-title").replaceChildren(h("span", { class: "cap" }, V.label || "Page"), " ", h("b", {}, d ? d.title : ""), ` · p.${page}`);
  $("#v-page").textContent = `/ ${V.pages}`;
  $("#v-pgn").value = String(page);
  $("#v-pgn").disabled = false;
  $("#v-prev").disabled = page <= 1;
  $("#v-next").disabled = page >= V.pages;
  const frame = $("#v-frame");
  frame.style.transition = "none"; // land at the new zoom at once so the highlight can be measured on load
  setZoomUI();
  void frame.offsetWidth;
  frame.style.transition = "";
  frame.classList.add("loading");
  const img = h("img", { src: `/api/page/${doc}/${page}.png?zoom=2`, alt: `${d ? d.title : "Datasheet"} page ${page}`, decoding: "async" });
  const marksEl = drawMarks(V.marks, V.size);
  img.addEventListener("load", () => {
    if (seq !== V.seq) return;
    frame.classList.remove("loading");
    const target = $(".hl-quote, .hl-near, .hl-region", frame);
    if (target) centreInPane(target);
  }, { once: true });
  img.addEventListener("error", () => { frame.classList.remove("loading"); frame.replaceChildren(h("div", { class: "page-empty" }, h("p", { class: "page-empty-h" }, "This page could not be drawn"), h("p", {}, "The PDF file may have been moved or deleted."))); }, { once: true });
  frame.replaceChildren(img, ...marksEl);
}

function drawMarks(m, size) {
  if (!m) return [];
  const [W, H] = size || [595, 842];
  const box = (r, cls) => {
    const [x0, y0, x1, y1] = r;
    return h("div", { class: `hl ${cls}`, style: { left: `${(x0 / W) * 100}%`, top: `${(y0 / H) * 100}%`, width: `${((x1 - x0) / W) * 100}%`, height: `${((y1 - y0) / H) * 100}%` } });
  };
  const out = [];
  if (m.region) out.push(box(pad(m.region, 4), "hl-region"));
  const rects = (m.rects && m.rects.length ? m.rects : m.row && m.row.bbox ? [m.row.bbox] : []);
  // merge the quote's rectangles into one band per line so the row reads as one highlight
  const lines = [];
  for (const r of rects) {
    const l = lines.find((L) => Math.abs((L[1] + L[3]) / 2 - (r[1] + r[3]) / 2) < Math.max(4, (r[3] - r[1]) * 0.6));
    if (l) { l[0] = Math.min(l[0], r[0]); l[1] = Math.min(l[1], r[1]); l[2] = Math.max(l[2], r[2]); l[3] = Math.max(l[3], r[3]); } else lines.push([...r]);
  }
  lines.forEach((l, i) => {
    const el = box(pad(l, 2), m.near ? "hl-near" : "hl-quote");
    // the first quoted line carries a solid citation marker in the page's left margin, so it never covers datasheet text
    if (i === 0 && !m.near && m.n) {
      const inMargin = l[0] / W > 0.05;
      el.append(h("span", { class: `tag tag-ok hl-tag${inMargin ? " hl-tag-margin" : l[1] / H < 0.04 ? " hl-tag-below" : ""}`,
        title: `Quoted source [${m.n}]`, "aria-label": `Quoted source ${m.n}` }, inMargin ? `${m.n}` : `[${m.n}] Quoted`));
    }
    out.push(el);
  });
  return out;
}
const pad = (r, p) => [r[0] - p, r[1] - p, r[2] + p, r[3] + p];

function stepPage(delta) {
  const V = S.viewer;
  if (!V.doc) return;
  const p = Math.min(Math.max(1, V.page + delta), V.pages);
  if (p === V.page) return;
  const r = S.result;
  const c = r && r.citations ? r.citations.find((x) => x.doc_id === V.doc && x.page === p) : null;
  const n = c ? r.citations.indexOf(c) + 1 : 0;
  openPage(V.doc, p, c ? { rects: c.rects, region: c.region, row: c.row, size: c.page_size, n } : null, c ? `Source [${n}]` : "Page");
}
/** delta: change in zoom (0.1 = 10%), null = fit; at = set an exact zoom. Keeps the centre of the view in place. */
function zoom(delta, at) {
  const V = S.viewer;
  if (!V.doc) return;
  const sc = $("#v-scroll");
  const cx = (sc.scrollLeft + sc.clientWidth / 2) / Math.max(1, sc.scrollWidth);
  const cy = (sc.scrollTop + sc.clientHeight / 2) / Math.max(1, sc.scrollHeight);
  const next = at != null ? at : delta === null ? 1 : V.zoom + delta;
  V.zoom = Math.round(Math.min(Math.max(next, ZMIN), ZMAX) * 100) / 100;
  const frame = $("#v-frame");
  frame.style.transition = "none";
  setZoomUI();
  void frame.offsetWidth;
  frame.style.transition = "";
  sc.scrollLeft = cx * sc.scrollWidth - sc.clientWidth / 2;
  sc.scrollTop = cy * sc.scrollHeight - sc.clientHeight / 2;
}

/** Arrow keys move around the page (and turn it at the edge), PgUp/PgDn turn pages, + − 0 zoom. */
function viewerKey(e) {
  const sc = $("#v-scroll"), step = 70;
  const atRight = sc.scrollLeft + sc.clientWidth >= sc.scrollWidth - 1;
  switch (e.key) {
    case "ArrowDown": sc.scrollBy(0, step); return true;
    case "ArrowUp": sc.scrollBy(0, -step); return true;
    case "ArrowRight": if (atRight) stepPage(1); else sc.scrollBy(step, 0); return true;
    case "ArrowLeft": if (sc.scrollLeft <= 1) stepPage(-1); else sc.scrollBy(-step, 0); return true;
    case "PageDown": stepPage(1); return true;
    case "PageUp": stepPage(-1); return true;
    case "+": case "=": zoom(0.1); return true;
    case "-": case "_": zoom(-0.1); return true;
    case "0": zoom(null); return true;
    default: return false;
  }
}

/* ------------------------------------------------------------------ library */
function renderLibrary() {
  const ul = $("#lib-grid");
  ul.replaceChildren();
  if (!S.docs.length) {
    ul.append(h("li", { class: "lib-empty" }, "No datasheets loaded."));
    return;
  }
  for (const d of S.docs) {
    const actions = h("div", { class: "lib-actions" });
    const normal = () => {
      actions.replaceChildren(
        h("button", { class: "btn", type: "button", onclick: () => { location.hash = "#ask"; const q = $("#q"); q.value = `${d.title} `; q.focus(); } }, "Ask about it"),
        h("a", { class: "btn btn-quiet", href: `#tables`, onclick: () => { S.tableDoc = d.doc_id; } }, "Browse tables"),
        h("button", { class: "btn btn-quiet", type: "button", onclick: () => { location.hash = "#ask"; openPage(d.doc_id, 1, null, "Page"); } }, "Open PDF"),
        h("button", { class: "btn btn-quiet", type: "button", style: { marginLeft: "auto" }, onclick: confirmDel }, "Delete"));
    };
    const confirmDel = () => {
      actions.replaceChildren(
        h("span", { class: "confirm-text" }, `Remove ${d.title} and its index?`),
        h("button", { class: "btn btn-danger", type: "button", onclick: async (e) => {
          e.currentTarget.disabled = true;
          try { await api(`/api/docs/${d.doc_id}`, { method: "DELETE" }); } catch (err) { alert(err.message); }
          if (S.viewer.doc === d.doc_id) showViewerEmpty();
          S.result = null; await loadDocs(); loadStatus();
        } }, "Delete"),
        h("button", { class: "btn btn-quiet", type: "button", onclick: normal }, "Cancel"));
      $(".btn-quiet", actions).focus();
    };
    normal();
    ul.append(h("li", { class: "lib-card" },
      h("div", { class: "front" }, slipFor(d), h("i", { class: "pull", "aria-hidden": "true" })),
      h("div", { class: "lib-stats" },
        h("div", {}, h("b", {}, d.pages ?? "–"), h("span", {}, "pages")),
        h("div", {}, h("b", {}, d.n_tables ?? "–"), h("span", {}, "tables")),
        h("div", {}, h("b", {}, d.n_chunks ?? "–"), h("span", {}, "chunks")),
        h("div", {}, h("b", {}, d.ingest_seconds != null ? `${Math.round(d.ingest_seconds)} s` : "–"), h("span", {}, "parse time"))),
      h("p", { class: "lib-meta" }, `${d.filename} · parsed by ${d.parser === "docling" ? "Docling (layout + TableFormer)" : "PyMuPDF"} · ${d.ingested_at || ""}`),
      actions));
  }
}

function setupUpload() {
  const drop = $("#drop"), file = $("#file");
  const pick = () => file.click();
  drop.addEventListener("click", pick);
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
  $("#cab-add").addEventListener("click", () => { location.hash = "#library"; setTimeout(pick, 50); });
  file.addEventListener("change", () => { if (file.files.length) upload([...file.files]); file.value = ""; });
  ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => { const f = [...(e.dataTransfer?.files || [])]; if (f.length) upload(f); });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => e.preventDefault());
}

async function upload(files) {
  const pdfs = files.filter((f) => /\.pdf$/i.test(f.name));
  const jobs = $("#jobs");
  const card = h("div", { class: "job" });
  jobs.prepend(card);
  const head = (label, tag) => h("div", { class: "job-h" }, h("span", {}, h("b", {}, label), ` · ${pdfs.map((f) => f.name).join(", ")}`), tag);
  if (!pdfs.length) {
    card.replaceChildren(head("Not a PDF", h("span", { class: "tag tag-refused" }, "Skipped")), h("p", {}, "Only PDF datasheets can be added."));
    return;
  }
  card.replaceChildren(head("Uploading", h("span", { class: "tag tag-pending" }, "Queued")), h("div", { class: "bar" }, h("i")));
  const fd = new FormData();
  pdfs.forEach((f) => fd.append("files", f, f.name));
  let job;
  try {
    job = await api("/api/upload", { method: "POST", body: fd });
  } catch (e) {
    card.replaceChildren(head("Upload failed", h("span", { class: "tag tag-refused" }, "Failed")), h("p", {}, e.message));
    return;
  }
  const log = h("pre", {});
  for (;;) {
    let j;
    try { j = await api(`/api/jobs/${job.id}`); } catch { await sleep(1500); continue; }
    log.textContent = (j.log || []).join("\n");
    if (j.status === "done") {
      card.replaceChildren(head("Added", h("span", { class: "tag tag-ok" }, tick(), "Parsed")), log);
      await loadDocs(); loadStatus();
      return;
    }
    if (j.status === "error") {
      card.replaceChildren(head("Parsing failed", h("span", { class: "tag tag-refused" }, "Failed")), log);
      await loadDocs();
      return;
    }
    card.replaceChildren(head(j.status === "running" ? "Parsing" : "Waiting", h("span", { class: "tag tag-pending" }, j.status === "running" ? "Parsing" : "Queued")), h("div", { class: "bar" }, h("i")), log);
    await sleep(1200);
  }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/* ------------------------------------------------------------------ table explorer */
function fillDocSelect() {
  const sel = $("#t-doc");
  const cur = sel.value;
  sel.replaceChildren(h("option", { value: "" }, "All datasheets"), ...S.docs.map((d) => h("option", { value: d.doc_id }, d.title)));
  sel.value = S.tableDoc ? String(S.tableDoc) : cur;
}

async function loadTables() {
  fillDocSelect();
  const docId = $("#t-doc").value;
  let list = [];
  try { list = await api(`/api/tables${docId ? `?doc_id=${docId}` : ""}`); } catch { list = []; }
  S.tables = list;
  const ul = $("#t-items");
  ul.replaceChildren();
  if (!list.length) { ul.append(h("li", { class: "slot-empty" }, "No tables extracted yet.")); return; }
  for (const t of list) {
    const d = docById(t.doc_id);
    ul.append(h("li", {}, h("button", { class: "t-item", type: "button", "aria-current": String(S.tableCur === t.table_id), onclick: () => openTable(t.table_id) },
      h("b", {}, t.caption || `Table on page ${t.page_start}`),
      h("span", { class: "t-sub" }, h("span", {}, `${d ? d.title : ""} · p.${t.page_start}${t.page_end !== t.page_start ? "–" + t.page_end : ""} · ${t.n_rows}×${t.n_cols}`), h("span", { class: "kind" }, t.kind)))));
  }
  if (!S.tableCur && list.length) openTable(list[0].table_id);
}

async function openTable(id) {
  S.tableCur = id;
  $$(".t-item").forEach((b, i) => b.setAttribute("aria-current", String(S.tables[i] && S.tables[i].table_id === id)));
  const box = $("#t-detail");
  let t;
  try { t = await api(`/api/tables/${id}`); } catch (e) { box.replaceChildren(h("div", { class: "err" }, h("h2", {}, "Could not load this table"), h("p", {}, e.message))); return; }
  const pages = [];
  for (let p = t.page_start; p <= t.page_end; p++) pages.push(p);
  let page = t.page_start;
  const pageBox = h("div", { class: "page-frame" });
  const pager = h("span", { class: "vbar-page" });
  const prev = h("button", { class: "ib", type: "button", "aria-label": "Previous page of this table" }, svgIcon('<path d="M10 3 5 8l5 5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'));
  const next = h("button", { class: "ib", type: "button", "aria-label": "Next page of this table" }, svgIcon('<path d="m6 3 5 5-5 5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'));
  const size = (p) => (t.page_sizes && (t.page_sizes[p] || t.page_sizes[String(p)])) || [595, 842];
  const rowsOn = (p) => (t.row_locs || []).map((l, i) => ({ ...l, i })).filter((l) => l && l.page === p && l.bbox);
  const drawPage = (hoverRow) => {
    const [W, H] = size(page);
    const marks = rowsOn(page);
    const all = marks.map((l) => l.bbox);
    const region = all.length ? [Math.min(...all.map((b) => b[0])), Math.min(...all.map((b) => b[1])), Math.max(...all.map((b) => b[2])), Math.max(...all.map((b) => b[3]))] : null;
    const pct = (r, cls) => h("div", { class: `hl ${cls}`, style: { left: `${(r[0] / W) * 100}%`, top: `${(r[1] / H) * 100}%`, width: `${((r[2] - r[0]) / W) * 100}%`, height: `${((r[3] - r[1]) / H) * 100}%` } });
    const kids = [h("img", { src: `/api/page/${t.doc_id}/${page}.png?zoom=2`, alt: `${t.doc_title} page ${page}` })];
    if (region) kids.push(pct(pad(region, 4), "hl-region"));
    const hr = marks.find((l) => l.i === hoverRow);
    if (hr) kids.push(pct(pad(hr.bbox, 1), "hl-row"));
    pageBox.replaceChildren(...kids);
    pager.textContent = pages.length > 1 ? `Page ${page} (${pages.indexOf(page) + 1} of ${pages.length})` : `Page ${page}`;
    prev.disabled = page <= t.page_start; next.disabled = page >= t.page_end;
  };
  prev.onclick = () => { page--; drawPage(); };
  next.onclick = () => { page++; drawPage(); };

  const out = h("div", { class: "t-out" });
  const tabs = h("div", { class: "seg", role: "tablist", "aria-label": "Output format" });
  const acts = h("div", { class: "acts" });
  const body = h("div", {});
  const jsonText = typeof t.json === "string" ? t.json : JSON.stringify(t.json, null, 2);
  const slug = `${t.doc_title}_${(t.caption || "table").replace(/[^A-Za-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 40)}`;
  const show = (which) => {
    $$("button", tabs).forEach((b) => b.setAttribute("aria-selected", String(b.dataset.k === which)));
    acts.replaceChildren();
    if (which === "grid") {
      const table = h("table", { class: "grid" },
        h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "#"), t.header.map((x) => h("th", { scope: "col" }, x || "–")))),
        h("tbody", {}, t.rows.map((r, i) => {
          const tr = h("tr", {}, h("td", { class: "rn" }, String(i + 1)), r.map((c) => h("td", {}, minus(c))));
          tr.addEventListener("mouseenter", () => {
            const l = (t.row_locs || [])[i];
            if (l && l.page !== page && pages.includes(l.page)) page = l.page;
            drawPage(i);
          });
          return tr;
        })));
      body.replaceChildren(h("div", { class: "grid-scroll" }, table));
      acts.append(copyBtn(() => [t.header, ...t.rows].map((r) => r.join("\t")).join("\n"), "Copy as TSV"));
    } else if (which === "json") {
      body.replaceChildren(h("pre", { class: "code" }, jsonText));
      acts.append(copyBtn(() => jsonText, "Copy"), dlBtn(() => jsonText, `${slug}.json`, "application/json"));
    } else if (which === "v") {
      body.replaceChildren(h("pre", { class: "code" }, t.verilog));
      acts.append(copyBtn(() => t.verilog, "Copy"), dlBtn(() => t.verilog, `${slug}.vh`, "text/plain"));
    } else {
      body.replaceChildren(h("pre", { class: "code" }, t.c_header));
      acts.append(copyBtn(() => t.c_header, "Copy"), dlBtn(() => t.c_header, `${slug}.h`, "text/x-c"));
    }
  };
  [["grid", "Extracted grid"], ["json", "JSON"], ["c", "C header"], ["v", "Verilog"]].forEach(([k, label]) =>
    tabs.append(h("button", { type: "button", role: "tab", "data-k": k, "aria-selected": "false", onclick: () => show(k) }, label)));
  out.append(h("div", { class: "t-tools" }, tabs, acts), body);

  box.replaceChildren(
    h("div", { class: "t-head" },
      h("div", {}, h("h2", {}, t.caption || "Table"), h("p", {}, `${t.doc_title} · ${t.section || ""} · pages ${t.page_start}${t.page_end !== t.page_start ? "–" + t.page_end + " (merged across pages)" : ""} · ${t.rows.length} rows × ${t.header.length} columns`)),
      h("span", { class: "tag tag-sources" }, t.kind)),
    h("div", { class: "t-split" },
      h("div", { class: "t-page" }, h("div", { class: "vbar" }, h("p", { class: "vbar-title" }, h("span", { class: "cap" }, "Original page")), h("div", { class: "vbar-ctl" }, prev, pager, next)), pageBox),
      out));
  drawPage();
  show(t.kind === "register" || t.kind === "memory-map" ? "c" : "grid");
}

function copyBtn(get, label) {
  const b = h("button", { class: "btn btn-quiet", type: "button" }, label);
  b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(get()); b.textContent = "Copied"; } catch { b.textContent = "Copy failed"; }
    setTimeout(() => (b.textContent = label), 1400);
  });
  return b;
}
function dlBtn(get, name, type) {
  return h("button", { class: "btn", type: "button", onclick: () => {
    const url = URL.createObjectURL(new Blob([get()], { type }));
    const a = h("a", { href: url, download: name });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } }, "Download");
}

/* ------------------------------------------------------------------ evidence */
async function loadEvidence() {
  const box = $("#ev");
  box.replaceChildren(h("h1", {}, "Evidence"), h("p", { class: "ev-lead" }, "Loading…"));
  let ev;
  try { ev = await api("/api/evidence"); } catch (e) { box.append(h("div", { class: "err" }, h("h2", {}, "Could not load evidence"), h("p", {}, e.message))); return; }
  const fmtPct = (v) => (v == null ? "–" : `${Math.round(v * 100)}%`);
  const cards = h("div", { class: "ev-grid" });

  // architecture
  cards.append(h("section", { class: "ev-card wide" },
    h("h2", {}, "Architecture"),
    h("p", {}, "Everything runs on this laptop: parsing, search, the language model and the verifier. The only network traffic is the browser talking to the local server on 127.0.0.1."),
    ev.has_architecture ? h("img", { src: "/api/architecture.svg", alt: "Architecture: PDF parsing into a SQLite store, hybrid search with refusal gates, a local model, a deterministic verifier and code-built citations" })
      : h("p", { class: "note" }, "Diagram not generated yet (docs/architecture.svg).")));

  // shield
  const sh = ev.shield || {};
  cards.append(h("section", { class: "ev-card" },
    h("h2", {}, "Offline shield"),
    h("p", {}, "Every socket the app opens is checked. Anything that is not loopback is refused and counted, including DNS lookups and UDP."),
    h("div", { class: "shield-big" }, h("div", { class: "big" }, String(sh.external_calls || 0), h("small", {}, "external calls")), h("span", { class: "tag tag-ok tag-lg" }, h("i", { class: "sh", "aria-hidden": "true" }), sh.installed ? "Shield on" : "Shield off")),
    h("table", { class: "kv" }, h("tbody", {},
      h("tr", {}, h("th", {}, "Blocked attempts"), h("td", { class: "num" }, String(sh.blocked_attempts || 0))),
      h("tr", {}, h("th", {}, "Local connections"), h("td", { class: "num" }, String(sh.local_connections || 0))))),
    h("p", { class: "note", style: { marginTop: "0.8rem" } }, "To prove it live: turn Wi-Fi off, ask a question, then run ", h("code", {}, "setup\\offline_audit.ps1"), ". It lists every open connection of the app and model server: all on 127.0.0.1.")));

  // models
  const bench = ev.bench || {};
  const bm = new Map((bench.models || []).map((m) => [m.model, m]));
  const names = [...new Set([...(ev.models || []).map((m) => m.model), ...bm.keys()])];
  const mtable = h("table", { class: "kv" }, h("thead", {}, h("tr", {}, ["Model", "Params", "Quant", "RAM (CPU)", "VRAM", "tok/s GPU", "tok/s CPU"].map((x) => h("th", {}, x)))),
    h("tbody", {}, names.map((n) => {
      const a = (ev.models || []).find((m) => m.model === n) || {};
      const b = bm.get(n) || {};
      const role = n.startsWith("nomic") ? "embeddings" : n === (S.status?.models?.llm || "") ? "answers" : "";
      return h("tr", {}, h("td", {}, h("b", {}, n), role ? h("div", { class: "cap" }, role) : null), h("td", {}, a.parameters || b.parameters || "–"), h("td", {}, a.quantization || b.quantization || "–"),
        h("td", { class: "num" }, b.ram_gb != null ? `${b.ram_gb} GB` : "–"), h("td", { class: "num" }, b.vram_gb != null ? `${b.vram_gb} GB` : "–"),
        h("td", { class: "num" }, b.tok_s_gpu != null ? Math.round(b.tok_s_gpu) : "–"), h("td", { class: "num" }, b.tok_s_cpu != null ? Math.round(b.tok_s_cpu) : "–"));
    })));
  const mach = bench.machine;
  cards.append(h("section", { class: "ev-card" },
    h("h2", {}, "Models on this laptop"),
    h("p", {}, "Served by Ollama on 127.0.0.1, quantised GGUF. tok/s measured with a fixed prompt at temperature 0."),
    mtable,
    mach ? h("p", { class: "note", style: { marginTop: "0.8rem" } }, `${mach.cpu || "CPU"} · ${mach.ram_gb || "?"} GB RAM · ${mach.gpu || "no GPU"}${mach.gpu_vram_gb ? ` (${mach.gpu_vram_gb} GB)` : ""} · Ollama ${mach.ollama_version || ""}`)
      : h("p", { class: "note", style: { marginTop: "0.8rem" } }, "No benchmark yet. Run ", h("code", {}, "python setup\\bench_llm.py"), " to fill in RAM and tokens per second.")));

  // eval
  const E = ev.eval;
  if (E && E.summary && E.summary.length) {
    const s = E.summary.find((x) => x.mode === "hybrid") || E.summary[0];
    const ro = E.retrieval_only;
    const metrics = ro
      ? [["Retrieval hit@5", fmtPct(s.retrieval_hit_at_5), "good"], ["Gate refusal (unanswerable)", fmtPct(s.gate_correct_refusal_rate), "good"], ["Gate false refusal", fmtPct(s.gate_false_refusal_rate), s.gate_false_refusal_rate ? "bad" : "good"], ["Latency p50", secs(s.latency_p50_ms), ""]]
      : [["Answer accuracy", fmtPct(s.answer_accuracy), "good"], ["Citation page accuracy", fmtPct(s.citation_page_accuracy), "good"], ["Correct refusals", fmtPct(s.correct_refusal_rate), "good"], ["False refusals", fmtPct(s.false_refusal_rate), s.false_refusal_rate > 0.2 ? "bad" : ""], ["Hallucinations shown", String(s.hallucinations ?? "–"), s.hallucinations ? "bad" : "good"], ["Latency p50", secs(s.latency_p50_ms), ""]];
    const cols = ro ? [["mode", "Mode"], ["retrieval_hit_at_5", "Hit@5"], ["gate_correct_refusal_rate", "Gate refusal"], ["gate_false_refusal_rate", "False refusal"], ["latency_p50_ms", "p50"]]
      : [["mode", "Mode"], ["answer_accuracy", "Accuracy"], ["citation_page_accuracy", "Citation page"], ["retrieval_hit_at_5", "Hit@5"], ["correct_refusal_rate", "Correct refusal"], ["false_refusal_rate", "False refusal"], ["hallucinations", "Hallucinations"], ["latency_p50_ms", "p50"]];
    const fmt = (k, v) => (k === "mode" ? ({ hybrid: "Hybrid", bm25: "Keyword (BM25)", vector: "Vector" }[v] || v) : k.includes("latency") ? secs(v) : typeof v === "number" && v <= 1 && k !== "hallucinations" ? fmtPct(v) : v ?? "–");
    cards.append(h("section", { class: "ev-card wide" },
      h("h2", {}, "Evaluation"),
      h("p", {}, `${E.n_questions} gold questions on the loaded datasheets, ${E.n_unanswerable} of them unanswerable on purpose. ${ro ? "Retrieval only." : `Model: ${E.llm}.`} Run ${E.when ? E.when.replace("T", " ") : ""}.`),
      h("div", { class: "metric-row" }, metrics.map(([l, v, cls]) => h("div", { class: `metric ${cls}`.trim() }, h("b", {}, v), h("span", {}, l)))),
      h("table", { class: "kv" }, h("thead", {}, h("tr", {}, cols.map(([, l]) => h("th", {}, l)))),
        h("tbody", {}, E.summary.map((row) => h("tr", {}, cols.map(([k]) => h("td", { class: k === "mode" ? "" : "num" }, String(fmt(k, row[k]))))))))));
  } else {
    cards.append(h("section", { class: "ev-card wide" }, h("h2", {}, "Evaluation"),
      h("p", { class: "note" }, "No evaluation run yet. Run ", h("code", {}, "python -m eval.run_eval"), " from practice-build to measure accuracy, citation pages, refusals and latency.")));
  }

  cards.append(h("section", { class: "ev-card wide" }, h("h2", {}, "Sample table vs extracted output"),
    h("p", {}, "Open any table to see the original page beside the extracted grid, the JSON, and the generated C header."),
    h("a", { class: "btn", href: "#tables" }, "Open the table explorer")));

  box.replaceChildren(h("h1", {}, "Evidence"), h("p", { class: "ev-lead" }, "Measured on this laptop, offline."), cards);
}

/* ------------------------------------------------------------------ wiring */
function setupKeys() {
  document.addEventListener("keydown", (e) => {
    const typing = e.target.closest?.("input, textarea, select, [contenteditable]");
    if (e.key === "Escape" && typing) { e.target.blur(); return; }
    if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
    if (S.view === "ask" && S.viewer.doc && viewerKey(e)) { e.preventDefault(); return; }
    if (e.key === "/") { e.preventDefault(); if (S.view !== "ask") location.hash = "#ask"; $("#q").focus(); $("#q").select(); }
    else if ((e.key === "[" || e.key === "]") && S.result && S.result.citations && S.result.citations.length) {
      const n = S.result.citations.length;
      selectCite((S.cite + (e.key === "]" ? 1 : n - 1)) % n);
    } else if (e.key === "p" || e.key === "P") toggleProjector();
  });
}
function toggleProjector(force) {
  const on = force ?? !document.documentElement.classList.contains("projector");
  document.documentElement.classList.toggle("projector", on);
  $("#projector").setAttribute("aria-pressed", String(on));
  try { localStorage.setItem("nn-projector", on ? "1" : "0"); } catch { /* private mode */ }
}

function init() {
  $("#ask-form").addEventListener("submit", (e) => { e.preventDefault(); ask($("#q").value); });
  const modeBox = $("#modes"), modeBtn = $("#mode-toggle");
  const setModeOpen = (open) => {
    modeBox.style.left = `${modeBtn.offsetLeft}px`;                 // the menu hangs under the box, not the label
    modeBox.hidden = !open; modeBtn.setAttribute("aria-expanded", String(open));
  };
  modeBtn.addEventListener("click", () => setModeOpen(modeBox.hidden));
  modeBox.addEventListener("keydown", (e) => { if (e.key === "Escape") { setModeOpen(false); modeBtn.focus(); } });
  document.addEventListener("click", (e) => { if (!modeBox.hidden && !e.target.closest(".mode-wrap")) setModeOpen(false); });
  $$(".modes button").forEach((b) => b.addEventListener("click", () => {
    $("#mode-now").textContent = b.textContent;
    setModeOpen(false);
    S.mode = b.dataset.mode;
    $$(".modes button").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
  }));
  $("#v-prev").addEventListener("click", () => stepPage(-1));
  $("#v-next").addEventListener("click", () => stepPage(1));
  $("#v-in").addEventListener("click", () => zoom(0.1));
  $("#v-out").addEventListener("click", () => zoom(-0.1));
  $("#v-zoom").addEventListener("click", () => zoom(null)); // Fit is always one click away
  $("#v-range").addEventListener("input", (e) => zoom(0, Number(e.target.value) / 100));
  // Trackpad pinch arrives as many small ctrl+wheel events: zoom in proportion to the movement, once per frame.
  let pinch = 0, pinchFrame = 0;
  $("#v-scroll").addEventListener("wheel", (e) => {
    if (!e.ctrlKey || !S.viewer.doc) return;
    e.preventDefault();
    pinch += Math.max(-60, Math.min(60, e.deltaMode === 1 ? e.deltaY * 20 : e.deltaY));
    if (pinchFrame) return;
    pinchFrame = requestAnimationFrame(() => {
      zoom(0, S.viewer.zoom * Math.exp(-pinch * 0.0025));
      pinch = 0; pinchFrame = 0;
    });
  }, { passive: false });
  $("#v-pgn").addEventListener("change", (e) => {
    const p = parseInt(e.target.value, 10);
    if (p) stepPage(p - S.viewer.page);
    e.target.value = String(Math.min(Math.max(1, p || S.viewer.page), S.viewer.pages));
    e.target.blur();
  });
  $("#v-pgn").addEventListener("focus", (e) => e.target.select());
  $("#projector").addEventListener("click", () => toggleProjector());
  $("#theme").addEventListener("click", () => toggleTheme());
  let light = false;
  try { light = localStorage.getItem("nn-theme") === "light"; } catch { /* ignore */ }
  toggleTheme(light);
  $("#t-doc").addEventListener("change", () => { S.tableDoc = Number($("#t-doc").value) || null; S.tableCur = null; loadTables(); });
  let proj = false;
  try { proj = localStorage.getItem("nn-projector") === "1"; } catch { /* ignore */ }
  toggleProjector(proj);
  setupUpload();
  setupKeys();
  window.addEventListener("hashchange", route);
  route();
  Promise.all([loadDocs(), loadStatus()]).then(() => { if (!S.result) renderWelcome(); });
  setInterval(loadStatus, 15000);
}
init();

function toggleTheme(force) {
  const on = force ?? !document.documentElement.classList.contains("light");
  document.documentElement.classList.toggle("light", on);
  const b = $("#theme");
  b.textContent = on ? "Dark" : "Light";
  b.setAttribute("aria-pressed", String(on));
  try { localStorage.setItem("nn-theme", on ? "light" : "dark"); } catch { /* private mode */ }
}
