// Workspace — PDF pages + highlight overlays alongside the extracted records,
// with click-to-source, verify/flag, and edit-in-place (corrections route to
// the verification layer). Uses the shared grammar + pdfview modules.
//
// The review layout is DECLARED by the preset (DATA.spec, via spec.js): paper-level fields,
// entries, sub-entries, tabs, and which confidence group each field belongs to. Documents
// extracted before the declarative format arrive with a spec the server inferred from
// their old grammar + data (VM.legacy) and keep the data-driven behaviours that existed
// only because presets could not declare them (constant hoisting, shape-driven layout).
import { api } from "/static/api.js";
import { addPapersMenu } from "/static/addpapers.js";
import { renderValue, renderFields, renderChild, renderConfBadge, renderConfDot, renderMarkdown, esc, formatKey, stripRowIds, freeChip, selectTitle, blankRow, parseTableMarkdown, captionNames } from "/static/grammar.js";
import { renderPages, jumpToEvidence, showEvidence, hideEvidence, flashRects, clearSelection, setContextEvidence, paintMarks, markRects, searchWords } from "/static/pdfview.js";
import { saveToWorkspace } from "/static/save.js";
import { renderGrid } from "/static/gridview.js";
import { viewModel, indexEvidence, evidenceFor, entryTitle, childTitle, worstLevel, isLow, entryNeeds,
         undeclared, seedEntry, orderedEntries, gridColumns, gridRows, relPath, parseRel } from "/static/spec.js";
import { blockHtml, unitKind, unitFields, unitLabel, unitRows, completeness as taskCompleteness, itemRows, gridIds, blockUnits, confirmItems, partFlagItems } from "/static/template.js";

const $ = (s, el = document) => el.querySelector(s);
let DATA = null, DOCS = [], DOCID = null, RAW = false, GRID = false, PROJECT = null, PROJECT_TITLE = "", PROJECT_MODE = null, FOCUS_REC = null;
let PROJECT_MEMBERS = null;   // a workflow dataset holds no papers itself: the ids of its linked datasets, whose papers it reviews
let ASKS = {};                // a joint workflow's review: per linked dataset, the entry fields it asks to verify (workflow `asks`)
let CHAIN_OFF = false;                                   // a preset with a review layout (chain, evidence, stages), but the reviewer wants the field view
let STAGE = 0;                                           // the staged layout: which stage is open (kept across papers)
let STAGE_CUR = 0, STAGE_KEY = "", STAGE_ITEMS = [], STAGE_SHOWN = "", STAGE_GO = 0;   // its cursor over the stage's items, per paper and stage
let MARKING = false;                                     // the coder's highlighter: a click on a page marks the sentence under it
const CHAIN_EDIT = new Set();                            // single claims flipped to the editable field card
let AUX = { dataset: null, cross: null, concepts: null, companion: null };   // per dataset: cross-check verdicts, concept ids, the companion dataset (chain layout)
let PAPER = null;                                        // this paper's documents across presets (the strip above the panel) — /paper-documents
let JOINT = null;                                        // a joint workflow: the open paper's other side (its claims), reviewed on the same page —
                                                         // {doc, data, vm, ev, off (its evidence ids follow the open document's), cross}
let CITED = null;                                        // {record id → cross-check rows}: the claims citing this document's regression columns
let REFOCUS = null;                                      // a deep-linked record to pulse again after an async re-render
let PANEL_SEL = null;   // multi-entry panel nav: null(default→"paper") | "paper" | record index
let JOBS = {};   // job_id -> {status:'pending'|'complete'|'failed', document_id?, error?} — this-round tracking
let JOBS_POLLED = false;   // suppress "extracting…" placeholders until we've checked real status once
let ACCOUNT = false;  // logged in? (exports need no account; kept for owner-only actions)
let VM = null, EV = null;   // the preset's view model + the evidence index for the loaded document
let TRIAGE = "order";       // entry nav order: order | low_conf | unverified | flagged | checks | contested
let RO = false;             // a run of a pipeline: read, never edited (its final carries the review)
let CHAIN_RUNS = null;      // the drill-down payload of the open document's pipeline, fetched once
let AUTOADV = true;         // after ✓ / ⚑ jump to the next unreviewed entry
let SHEET_LIST = (() => { try { return localStorage.getItem("metalens_sheet") === "list"; } catch { return false; } })();   // display.sheet: the generic typed table instead of the printed layout
let QUEUE = null;                                        // ?queue=<run>:<step>: a review gate's worklist — the drawn records, in draw order
let PREFETCH = null;                                     // a queue paper's view fetched ahead (the first while the sidebar's lists load, then the next one): {docId, task, as, p, at}
let QUEUE_ALL = false;                                   // show every entry of the open paper, not only the drawn ones
let CODER = false;                                       // the viewer codes this dataset (paperlens/coders.py): what they see and change is their own coding
let VISITOR = false;                                     // the dataset in view is someone else's public one: its papers read-only and without pages, unless the reader brings a paper's PDF
let READER = false;                                      // the open document is for reading only: a public dataset's paper, or the reader's own copy of one with their PDF
let VIEW_AS = null;                                      // the owner looking at one coder's coding (?coder=<user id>), read-only
try { TRIAGE = localStorage.getItem("metalens_triage") || TRIAGE; AUTOADV = localStorage.getItem("metalens_autoadvance") !== "0"; } catch { /* */ }
let TRIAGE_FROM_URL = false;                             // ?triage=checks from the Workflow panel: this visit's order, over the preset's default
try { const t = new URLSearchParams(location.search).get("triage"); if (t) { TRIAGE = t; TRIAGE_FROM_URL = true; } } catch { /* */ }

// Drag the splitter to resize the entries panel; width persists across sessions — one width
// for the generic view, one for a stages preset, whose default gives the right column (the
// evidence over the PDF) half the window and the stage panel the rest.
function panelWidthKey() { return stagesOpen() ? "metalens_panel_w_split" : "metalens_panel_w"; }
let PANEL_MODE = null;
function applyPanelWidth() {
  const panel = $("#panel"); if (!panel) return;
  const mode = panelWidthKey();
  if (mode === PANEL_MODE) return;
  PANEL_MODE = mode;
  const saved = parseInt(localStorage.getItem(mode) || "", 10);
  if (saved) { panel.style.width = saved + "px"; return; }
  if (!stagesOpen()) { panel.style.width = ""; return; }           // the stylesheet's default
  const main = panel.parentElement, side = $("#doctabs");
  if (side) side.classList.toggle("slim", !!stagesSpec());   // measured as the strip will be drawn
  const pdf = Math.round(window.innerWidth * 0.5);
  const w = main.getBoundingClientRect().width - (side && side.offsetParent ? side.getBoundingClientRect().width : 0) - 6 - pdf;
  panel.style.width = Math.max(300, Math.round(w)) + "px";
}
function mountSplitter() {
  const sp = $("#splitter"), panel = $("#panel");
  if (!sp || !panel) return;
  applyPanelWidth();
  let dragging = false;
  sp.addEventListener("mousedown", (e) => {
    dragging = true; sp.classList.add("drag"); document.body.style.userSelect = "none"; e.preventDefault();
  });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    // as wide as the window allows, keeping a grabbable strip of the PDF pane
    const maxW = window.innerWidth - panel.getBoundingClientRect().left - 140;
    const w = Math.max(300, Math.min(maxW, e.clientX - panel.getBoundingClientRect().left));
    panel.style.width = w + "px";
  });
  window.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false; sp.classList.remove("drag"); document.body.style.userSelect = "";
    localStorage.setItem(panelWidthKey(), String(parseInt(panel.style.width, 10) || 480));
  });
}

// Drag the bar between the evidence pane and the PDF pane of a stages preset; the evidence
// pane's height persists across sessions (default: half the column).
function mountHSplitter() {
  const sp = $("#hsplitter"), col = $("#pagespane");
  if (!sp || !col) return;
  const saved = parseInt(localStorage.getItem("metalens_evpane_h") || "", 10);
  if (saved) col.style.setProperty("--evpane-h", saved + "px");
  let dragging = false;
  sp.addEventListener("mousedown", (e) => { dragging = true; sp.classList.add("drag"); document.body.style.userSelect = "none"; e.preventDefault(); });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const cb = col.getBoundingClientRect();
    const h = Math.max(60, Math.min(cb.height - 120, e.clientY - cb.top));   // a readable strip of the PDF stays
    col.style.setProperty("--evpane-h", h + "px");
  });
  window.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false; sp.classList.remove("drag"); document.body.style.userSelect = "";
    localStorage.setItem("metalens_evpane_h", String(parseInt(col.style.getPropertyValue("--evpane-h"), 10) || 400));
  });
}

// Zoom the PDF pages: − / + / fit buttons and Ctrl/⌘ + wheel over the pages. A factor
// above 1 makes a page wider than the pane (it scrolls sideways) — the way to read a page
// when the review panel takes most of the window. Persists across sessions.
function paneZoom(z) {                                   // the pages' scale, not remembered
  const pages = $("#pages"), val = $("#pdfzoomval");
  if (pages) pages.style.setProperty("--pdf-zoom", String(z));
  if (val) val.textContent = z === 1 ? "fit" : `${Math.round(z * 100)}%`;
}
function storedZoom() { return parseFloat(localStorage.getItem("metalens_pdf_zoom") || "1") || 1; }
function mountPdfZoom() {
  const pages = $("#pages"), box = $("#pdfzoom");
  if (!pages || !box) return;
  let z = storedZoom();
  const apply = () => {
    z = Math.min(4, Math.max(0.5, Math.round(z * 100) / 100));
    paneZoom(z);
    localStorage.setItem("metalens_pdf_zoom", String(z));
  };
  box.querySelectorAll("button[data-z]").forEach((b) => (b.onclick = () => {
    z = b.dataset.z === "in" ? z * 1.25 : b.dataset.z === "out" ? z / 1.25 : 1; apply();
  }));
  pages.addEventListener("wheel", (e) => {
    if (!(e.ctrlKey || e.metaKey)) return;
    e.preventDefault(); z = e.deltaY < 0 ? z * 1.1 : z / 1.1; apply();
  }, { passive: false });
  apply();
}

// ── the PDF pane's search box ──────────────────────────────────────────────────
// The text typed is looked up in the PDF's text layer (every page, case-insensitive); the list
// under the box names the pages found with their match counts, a click goes to the first match
// on that page; Enter / Shift+Enter (or › ‹) walk the matches; the current match is painted as a
// located value — it stays until the next pick (a cell, an item, a search) clears it; Esc clears.
// The text layer is fetched once per paper (when the box is first focused) and searched in the browser
// (pdfview.searchWords), so a look-up waits for no request; the server's search answers when it cannot be had.
let SEARCH = { q: "", doc: null, hits: [], flat: [], cur: -1, truncated: false };
let PDFTEXT = { doc: null, p: null, ready: false };
function pdfText(doc) {
  if (PDFTEXT.doc !== doc || !PDFTEXT.p) {
    const slot = { doc, ready: false, p: null };
    slot.p = api.pdfText(doc).then((r) => { slot.ready = true; return r.pages || []; });
    slot.p.catch(() => { if (PDFTEXT === slot) PDFTEXT = { doc: null, p: null, ready: false }; });   // asked again next time
    PDFTEXT = slot;
  }
  return PDFTEXT.p;
}
function mountPdfSearch() {
  const form = $("#pdfsearch"), input = $("#pdfsearch-q"), k = $("#pdfsearch-k"), list = $("#pdfsearch-list");
  if (!form || !input) return;
  let timer = null, seq = 0;
  const show = () => {
    const n = SEARCH.flat.length, cur = SEARCH.flat[SEARCH.cur];
    k.textContent = !SEARCH.q ? "" : n ? `${SEARCH.cur + 1} / ${n}${SEARCH.truncated ? "+" : ""}` : "none";
    k.title = SEARCH.truncated ? "more matches than are listed — type more of the text" : "";
    form.querySelectorAll("button[data-d]").forEach((b) => (b.disabled = n < 2));
    list.hidden = !SEARCH.hits.length;
    list.innerHTML = SEARCH.hits.map((h, i) => `<li data-i="${i}"${cur && cur.page === h.page ? ' class="cur"' : ""}><span>p. ${h.page}</span><span class="muted">${h.rects.length} match${h.rects.length === 1 ? "" : "es"}</span></li>`).join("");
  };
  const paint = (m) => {
    flashRects(m.page, [m.rect]);
    const img = document.querySelector(`#page-${m.page} img.pageimg`);   // a page not drawn yet: paint again when it is
    if (img && !img.complete) img.addEventListener("load", () => { if (SEARCH.flat[SEARCH.cur] === m) flashRects(m.page, [m.rect]); }, { once: true });
  };
  const go = (i) => {
    if (!SEARCH.flat.length) return;
    SEARCH.cur = (i + SEARCH.flat.length) % SEARCH.flat.length;
    if (stagesSpec() && !stagePdfOpen()) togglePdf(true, false);          // the staged layout's collapsed column opens on the match
    paint(SEARCH.flat[SEARCH.cur]);
    show();
  };
  const clear = () => { SEARCH = { q: "", doc: DOCID, hits: [], flat: [], cur: -1, truncated: false }; clearSelection(); show(); };
  const run = async () => {
    const q = input.value.trim();
    if (!q) { clear(); return; }
    if (q.length < 2 || !DOCID || (q === SEARCH.q && SEARCH.doc === DOCID)) return;
    const my = ++seq, doc = DOCID; form.classList.add("busy");
    try {
      let r;
      try { r = searchWords(await pdfText(doc), q); }
      catch { r = await api.searchPdf(doc, q); }                 // no text layer to be had: the server looks it up
      if (my !== seq || doc !== DOCID) return;
      const hits = r.hits || [];
      SEARCH = { q, doc, hits, truncated: !!r.truncated, cur: -1, flat: hits.flatMap((h) => h.rects.map((rect) => ({ page: h.page, rect }))) };
      if (SEARCH.flat.length) go(0); else { clearSelection(); show(); }
    } catch (e) {
      if (my !== seq || doc !== DOCID) return;
      SEARCH = { q, doc, hits: [], flat: [], cur: -1, truncated: false }; show(); k.textContent = "failed"; k.title = e.message || "";
    } finally { if (my === seq) form.classList.remove("busy"); }
  };
  // the text layer is asked for as the box is entered, so it is usually there by the time a word is typed
  input.addEventListener("focus", () => { if (DOCID && !form.hidden) pdfText(DOCID).catch(() => {}); });
  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(run, PDFTEXT.doc === DOCID && PDFTEXT.ready ? 80 : 350); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault(); clearTimeout(timer);
      if (input.value.trim() !== SEARCH.q || SEARCH.doc !== DOCID) run(); else go(SEARCH.cur + (e.shiftKey ? -1 : 1));
    } else if (e.key === "Escape") { e.preventDefault(); clearTimeout(timer); input.value = ""; clear(); input.blur(); }
  });
  form.addEventListener("submit", (e) => e.preventDefault());
  form.querySelectorAll("button[data-d]").forEach((b) => (b.onclick = () => go(SEARCH.cur + Number(b.dataset.d))));
  list.addEventListener("click", (e) => {
    const li = e.target.closest("li[data-i]"); if (!li) return;
    const page = SEARCH.hits[Number(li.dataset.i)].page;
    go(SEARCH.flat.findIndex((m) => m.page === page));
    input.focus();
  });
}
// A new document: the matches belonged to the old pages; the box keeps its text (Enter looks it
// up again) and hides when the paper has no PDF.
function resetPdfSearch() {
  SEARCH = { q: "", doc: null, hits: [], flat: [], cur: -1, truncated: false };
  const form = $("#pdfsearch"); if (!form) return;
  form.hidden = !(DATA && DATA.pages && DATA.pages.length);
  $("#pdfsearch-k").textContent = ""; $("#pdfsearch-list").hidden = true; $("#pdfsearch-list").innerHTML = "";
  form.querySelectorAll("button[data-d]").forEach((b) => (b.disabled = true));
}

// ── the coder's highlighter ────────────────────────────────────────────────────
// "Mark only, no cell link": in marking mode (the ✎ control, or h) a click on a page sends its
// point to the server, which answers with the sentence under it; the mark is painted apart from
// the model's evidence, listed under "Your marks" in the stage panel, kept with the paper and
// exported. A click on a mark in marking mode removes it. Outside marking mode clicks do what
// they always did.
function setMarking(on) {
  MARKING = !!on;
  document.body.classList.toggle("stg-marking", MARKING);
  document.querySelectorAll(".stg-pane-nav .stg-mark, #pdfmark").forEach((b) => { b.classList.toggle("on", MARKING); b.title = MARKING ? "marking: click a sentence to keep it, drag over words to keep just those, click a mark to remove it (h stops)" : "mark: click a sentence in the PDF, or drag over the words you want, to keep it with the paper (h)"; });
}

// the highlighter's button in the PDF pane's tool bar (every layout; the staged review has its own in the pane nav)
function mountMarkButton() {
  const mark = $("#pdfmark");
  if (mark) mark.onclick = () => setMarking(!MARKING);
}
// A click keeps the sentence under it; a drag (more than a few pixels) keeps the words from
// its start to its end, in reading order — the server resolves both from the page's text
// layer. The page's image is the drag surface: the pointer is pressed on it, moves anywhere,
// and the band is drawn on the page's overlay in image pixels.
function mountMarking() {
  const pages = $("#pages"); if (!pages) return;
  let drag = null, dragged = false;                       // the press in progress; the last press was a drag (its click is ignored)
  const natural = (img, e) => { const r = img.getBoundingClientRect(); return [(e.clientX - r.left) / r.width * img.naturalWidth, (e.clientY - r.top) / r.height * img.naturalHeight]; };
  pages.addEventListener("dragstart", (e) => { if (MARKING && e.target.closest && e.target.closest("img.pageimg")) e.preventDefault(); });
  pages.addEventListener("pointerdown", (e) => {
    if (!MARKING || !DATA || e.button !== 0) return;
    const img = e.target.closest ? e.target.closest("img.pageimg") : null;
    if (!img || !img.naturalWidth) return;
    e.preventDefault();
    const wrap = img.closest(".page"), page = Number(String(wrap && wrap.id).replace("page-", ""));
    const [x, y] = natural(img, e);
    drag = { page, img, x, y, x2: x, y2: y, moved: false, rect: null, id: e.pointerId, startX: e.clientX, startY: e.clientY };
  });
  document.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    if (!drag.moved && Math.hypot(e.clientX - drag.startX, e.clientY - drag.startY) < 4) return;
    drag.moved = true;
    const [x2, y2] = natural(drag.img, e);
    drag.x2 = Math.max(0, Math.min(drag.img.naturalWidth, x2)); drag.y2 = Math.max(0, Math.min(drag.img.naturalHeight, y2));
    if (!drag.rect) {
      const svg = drag.img.closest(".page").querySelector("svg.overlay"); if (!svg) return;
      drag.rect = document.createElementNS("http://www.w3.org/2000/svg", "rect"); drag.rect.setAttribute("class", "cm-drag"); svg.appendChild(drag.rect);
    }
    const r = drag.rect;
    r.setAttribute("x", Math.min(drag.x, drag.x2)); r.setAttribute("y", Math.min(drag.y, drag.y2));
    r.setAttribute("width", Math.abs(drag.x2 - drag.x)); r.setAttribute("height", Math.abs(drag.y2 - drag.y));
  });
  const end = (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const d = drag; drag = null;
    if (d.rect) d.rect.remove();
    if (d.moved) { dragged = true; addMark(d.page, d.x, d.y, d.x2, d.y2); }
  };
  document.addEventListener("pointerup", end);
  document.addEventListener("pointercancel", end);
  pages.addEventListener("click", (e) => {
    if (!MARKING || !DATA) return;
    if (dragged) { dragged = false; return; }               // the press was a drag, handled on pointerup
    const cm = e.target.closest ? e.target.closest("rect.cm") : null;
    if (cm) { e.preventDefault(); removeMark(cm.dataset.mid); return; }
    const img = e.target.closest ? e.target.closest("img.pageimg") : null;
    if (!img || !img.naturalWidth) return;
    const wrap = img.closest(".page"), page = Number(String(wrap && wrap.id).replace("page-", ""));
    const [x, y] = natural(img, e);
    addMark(page, x, y);
  });
}
async function addMark(page, x, y, x2, y2) {
  const px = (v) => Math.round(v * 100) / 100;
  const body = { page, x: px(x), y: px(y) };
  if (x2 !== undefined && y2 !== undefined) { body.x2 = px(x2); body.y2 = px(y2); }
  try {
    const { highlight } = await api.addHighlight(DATA.document_id, body);
    if (!highlight) return;
    DATA.highlights = [...(DATA.highlights || []), highlight];
    paintMarks(DATA.highlights); markRects(highlight.id).forEach((el) => el.classList.add("sel"));
    renderMarksBlock();
  } catch (e) { if (!/No text/.test(e.message)) alert("mark failed: " + e.message); }
}
async function removeMark(id) {
  try {
    await api.deleteHighlight(id);
    DATA.highlights = (DATA.highlights || []).filter((h) => h.id !== id);
    (DATA.records || []).forEach((r) => {                     // the server drops a removed mark from every verdict that pointed at it
      if (!(r.marks || []).some((m) => m.id === id)) return;
      r.marks = r.marks.filter((m) => m.id !== id);
      const card = document.querySelector(`.record[data-rid="${r.id}"]`); if (card) syncMarkChips(card, r);
    });
    paintMarks(DATA.highlights); renderMarksBlock();
  } catch (e) { alert("remove failed: " + e.message); }
}

// ── a mark on an entry: "see here" ───────────────────────────────────────────────
// A flag says something is wrong; a mark attached to it says where in the paper. The entry a
// mark can be attached to is the card open in the panel; the attachment travels with the
// verdict (highlight_ids on the verification event), shows as chips under the verdict buttons
// (click: the mark in the PDF; ✕: detach) and in the history. Attaching flags an entry that is
// not verified; a verified one only gains the pointer (a note-like event), its verdict stands.
function marksTarget() {
  const card = document.querySelector("#panelbody .record[data-rid]"); if (!card) return null;
  const rec = (DATA.records || []).find((r) => r.id === card.dataset.rid);
  return rec ? { card, rec } : null;
}
async function setAttachedMarks(rec, ids) {
  const detaching = ids.length < (rec.marks || []).length;
  const status = rec.verification_status === "verified" || detaching ? "noted" : "flagged";
  try {
    await api.verify(rec.id, { status, highlight_ids: ids });
    rec.marks = ids.map((id) => (DATA.highlights || []).find((h) => h.id === id)).filter(Boolean)
      .map((h) => ({ id: h.id, page: h.page, text: h.text }));
    if (status === "flagged") rec.verification_status = "flagged";
    const card = document.querySelector(`.record[data-rid="${rec.id}"]`);
    if (card) { if (status === "flagged") setStatus(card, "flagged"); syncMarkChips(card, rec); }
    refreshNavState(); renderMarksBlock(); maybeOfferRepublish();
  } catch (e) { alert("attach failed: " + e.message); }
}
function markChipsHtml(rec) {
  const ms = rec.marks || [];
  if (!ms.length) return "";
  const short = (t) => { t = String(t || ""); return t.length > 60 ? t.slice(0, 57).trimEnd() + "…" : t; };
  return `<div class="verify-marks"><span class="muted" title="the marks this entry's verdict points at">see</span>`
    + ms.map((m) => `<button type="button" class="mark-chip" data-mid="${esc(m.id)}" title="${esc(m.text || "")} — click: show in the PDF">p.${m.page} “${esc(short(m.text))}”</button>`
      + `<button type="button" class="mark-chip-x" data-mid="${esc(m.id)}" title="detach this mark from the entry">✕</button>`).join("") + `</div>`;
}
function wireMarkChips(card, rec) {
  card.querySelectorAll(".mark-chip").forEach((b) => (b.onclick = () => jumpToMark(b.dataset.mid)));
  card.querySelectorAll(".mark-chip-x").forEach((b) => (b.onclick = () => setAttachedMarks(rec, (rec.marks || []).map((m) => m.id).filter((id) => id !== b.dataset.mid))));
}
function syncMarkChips(card, rec) {
  const old = card.querySelector(".verify-marks"), html = markChipsHtml(rec);
  if (old) old.remove();
  if (!html) return;
  const foot = card.querySelector(".verify-foot"); if (!foot) return;
  foot.insertAdjacentHTML("afterend", html); wireMarkChips(card, rec);
}
function marksBlockHtml() {
  const ms = (DATA.highlights || []).slice().sort((a, b) => (a.page - b.page) || String(a.created_at || "").localeCompare(String(b.created_at || "")));
  const t = marksTarget();
  const title = t ? entryTitle(VM, t.rec, t.rec.entry_index) : "";
  const verified = t && t.rec.verification_status === "verified";
  const attach = (m) => {
    if (!t) return "";
    if ((t.rec.marks || []).some((x) => x.id === m.id)) return `<span class="stg-mark-att muted" title="this entry's verdict points at the mark">⚑ on ${esc(title)}</span>`;
    return `<button type="button" class="stg-mark-flag" data-mid="${esc(m.id)}" title="${verified ? `attach to ${esc(title)} — it stays verified, the mark says where to look` : `flag ${esc(title)} and point at this mark: "see here"`}">⚑ ${verified ? "attach to" : "flag"} ${esc(title)}</button>`;
  };
  return `<div class="evi-sub stg-head">Your marks · ${ms.length}</div>`
    + (ms.length ? ms.map((m) => `<div class="stg-mark evi-item evi-bare evi-passage" data-mid="${esc(m.id)}" title="click: show in the PDF">`
        + `<div class="evi-head"><button type="button" class="ev-cite" data-page="${m.page}">p. ${m.page}</button></div><div class="evi-body">“${esc(m.text)}”</div>${attach(m)}`
        + `<button type="button" class="stg-mark-del" title="remove this mark">✕</button></div>`).join("")
      : `<p class="muted stg-nomarks">None yet — press <b>✎ mark</b> (or <kbd>h</kbd>), then click a sentence in the PDF or drag over the words you want.</p>`);
}
function renderMarksBlock() {
  const box = document.querySelector(".stg-marks"); if (!box) return;
  box.innerHTML = marksBlockHtml(); wireMarksBlock(box);
}
function wireMarksBlock(box) {
  box.querySelectorAll(".stg-mark[data-mid]").forEach((el) => {
    const id = el.dataset.mid;
    el.addEventListener("click", (e) => { if (e.target.closest(".stg-mark-del, .stg-mark-flag")) return; jumpToMark(id); });
    el.querySelector(".stg-mark-del").onclick = (e) => { e.stopPropagation(); removeMark(id); };
    const fl = el.querySelector(".stg-mark-flag");
    if (fl) fl.onclick = (e) => { e.stopPropagation(); const t = marksTarget(); if (t) setAttachedMarks(t.rec, [...(t.rec.marks || []).map((m) => m.id), id]); };
    el.addEventListener("mouseenter", () => markRects(id).forEach((r) => r.classList.add("hot")));
    el.addEventListener("mouseleave", () => markRects(id).forEach((r) => r.classList.remove("hot")));
  });
}
function jumpToMark(id) {
  const m = (DATA.highlights || []).find((h) => h.id === id); if (!m) return;
  if (stagesOpen() && !stagePdfOpen()) togglePdf(true, false);
  const pages = $("#pages"); if (!pages) return;
  requestAnimationFrame(() => {
    document.querySelectorAll("rect.cm.sel").forEach((x) => x.classList.remove("sel"));
    const rs = markRects(id); rs.forEach((x) => x.classList.add("sel"));
    const pb = pages.getBoundingClientRect();
    const r = rs.slice().sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top)[0];
    if (!r) { const wrap = document.getElementById(`page-${m.page}`); if (wrap) pages.scrollTo({ top: Math.max(0, pages.scrollTop + (wrap.getBoundingClientRect().top - pb.top) - 8), behavior: "smooth" }); return; }
    const rb = r.getBoundingClientRect();
    pages.scrollTo({ top: Math.max(0, pages.scrollTop + (rb.top - pb.top) - 24), left: Math.max(0, pages.scrollLeft + (rb.left - pb.left) - pages.clientWidth / 2 + rb.width / 2), behavior: "smooth" });
  });
}

// ── help on hover, at once ───────────────────────────────────────────────────────
// One tooltip element for every [data-tip]: shown on mouseover or focus with no delay, below
// the element (above when there is no room), within the viewport, hidden on mouseout, blur or
// Escape. The browser's own title bubble would repeat the text a second later, so the title of
// the element and of its ancestors is held back while the tip is up and put back when it goes.
function mountTips() {
  const tip = document.createElement("div"); tip.className = "tip"; tip.hidden = true; tip.setAttribute("role", "tooltip");
  document.body.appendChild(tip);
  let cur = null, held = [];
  const release = () => { for (const [n, t] of held) n.setAttribute("title", t); held = []; };
  const show = (el) => {
    const text = el.dataset.tip; if (!text) return;
    release();
    for (let n = el; n && n !== document.body; n = n.parentElement) if (n.hasAttribute("title")) { held.push([n, n.getAttribute("title")]); n.removeAttribute("title"); }
    cur = el; tip.textContent = text; tip.hidden = false;
    const r = el.getBoundingClientRect(), vw = window.innerWidth, vh = window.innerHeight;
    tip.style.left = "0px"; tip.style.top = "0px";
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    let left = Math.max(6, Math.min(r.left, vw - tw - 6));
    let top = r.bottom + 6;
    if (top + th > vh - 6) top = Math.max(6, r.top - th - 6);
    tip.style.left = `${Math.round(left)}px`; tip.style.top = `${Math.round(top)}px`;
  };
  const hide = () => { cur = null; tip.hidden = true; release(); };
  document.addEventListener("mouseover", (e) => { const el = e.target.closest && e.target.closest("[data-tip]"); if (el && el !== cur) show(el); else if (!el && cur) hide(); });
  document.addEventListener("mouseout", (e) => { const el = e.target.closest && e.target.closest("[data-tip]"); if (el && el === cur && !(e.relatedTarget && el.contains(e.relatedTarget))) hide(); });
  document.addEventListener("focusin", (e) => { const el = e.target.closest && e.target.closest("[data-tip]"); if (el) show(el); });
  document.addEventListener("focusout", (e) => { const el = e.target.closest && e.target.closest("[data-tip]"); if (el && el === cur) hide(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });
  document.addEventListener("scroll", () => { if (cur) hide(); }, true);
}

async function init() {
  mountSplitter();
  mountHSplitter();
  mountMarking();
  mountMarkButton();
  mountTips();
  mountPdfZoom();
  mountPdfSearch();
  mountKeys();
  mountReaderLock();
  window.addEventListener("popstate", onPopState);
  try { ACCOUNT = !!(await api.me()); } catch { ACCOUNT = false; }
  const q = new URLSearchParams(location.search);
  PROJECT = q.get("dataset") || q.get("project") || null;   // the dataset in view (the old key, project, is read too)
  const docsParam = q.get("docs");    // comma list → scope to one extraction round
  const sinceParam = q.get("since");  // ISO time → docs from this extraction round (live)
  const jobsParam = q.get("jobs");    // comma list of this round's job ids → track pending/errors
  FOCUS_REC = q.get("rec") || null;   // focus + flash a specific record (from a chart)
  let wantDoc = q.get("doc");
  VIEW_AS = q.get("coder") || null;
  // a review gate's worklist: the dataset's papers that carry drawn records, the first pending one open
  const queueParam = q.get("queue");
  if (queueParam && queueParam.includes(":")) {
    const [qr, qs] = queueParam.split(":");
    queueWaiting("Opening the review queue…");             // the queue, the dataset and the paper take a while: say so, not a blank page
    try {
      QUEUE = await api.workflowQueue(qr, qs, VIEW_AS);
      QUEUE.byDoc = new Map();
      for (const it of QUEUE.items || []) { if (!QUEUE.byDoc.has(it.document_id)) QUEUE.byDoc.set(it.document_id, []); QUEUE.byDoc.get(it.document_id).push(it); }
      QUEUE.ids = new Set((QUEUE.items || []).map((it) => it.record_id));
      if (!PROJECT) PROJECT = QUEUE.dataset_id;
    } catch (e) { $("#pages").innerHTML = `<p class="muted">could not load the review queue: ${esc(e.message)}</p>`; queueWaiting(""); return; }
    // the paper to open is known now (the one asked for, else the first with drawn entries still to check): fetch it while
    // the dataset's paper lists load, instead of after them; load() takes this request when it opens that paper
    const first = wantDoc || ((QUEUE.documents || []).find((d) => d.n_checked < d.n_items) || {}).document_id;
    if (first) {
      PREFETCH = { docId: first, task: QUEUE.task || null, as: VIEW_AS, p: api.documentView(first, VIEW_AS, QUEUE.task || null), at: Date.now() };
      PREFETCH.p.catch(() => {});                          // a failure surfaces when load() awaits it
      const qd = (QUEUE.documents || []).find((d) => d.document_id === first);
      queueWaiting(`Opening ${qd ? (qd.title || qd.filename || "the paper") : "the paper"}…`);
    }
  }
  // ?rec without ?doc (a chart deep-link) → resolve the record's document first
  if (FOCUS_REC && !wantDoc && !PROJECT && !docsParam && !sinceParam) {
    try { const rd = await api.record(FOCUS_REC); wantDoc = rd.record && rd.record.document_id; } catch { /* */ }
  }
  // Data-review landing (no dataset, round, or specific doc): fall through to load
  // ALL of the user's documents — the most recent (last run) is auto-selected below,
  // and if there are none the empty-state shows a "Turn a paper into data" button.
  try {
    if (QUEUE && (QUEUE.datasets || []).length > 1) {
      // a joint review stage: the worklist spans the group's datasets (a paper's tables, then its claims)
      const lists = await Promise.all(QUEUE.datasets.map((ds) => api.documents({ dataset: ds }).then((r) => (r.documents || []).map((d) => ({ ...d, _ds: ds }))).catch(() => [])));
      DOCS = lists.flat();
      try {
        const ov = await api.datasetOverview(PROJECT); PROJECT_TITLE = ov.title || ""; PROJECT_MODE = (ov.recipe || {}).mode || null;
        ASKS = ov.review_asks || {};
        if (ov.kind === "workflow") PROJECT_MEMBERS = QUEUE.datasets.slice();     // a run of a workflow dataset: its papers come through runs
      } catch { /* */ }
    } else if (PROJECT) {
      let ov = null;
      try { ov = await api.datasetOverview(PROJECT); PROJECT_TITLE = ov.title || ""; PROJECT_MODE = (ov.recipe || {}).mode || null; ASKS = ov.review_asks || {}; } catch { /* */ }
      if (ov && ov.kind === "workflow") {
        PROJECT_MEMBERS = (ov.members || []).filter((m) => m.dataset).map((m) => m.dataset.id);
        DOCS = await workflowDocs();
      } else if (ov && ov.visibility === "public" && !ov.viewer_is_owner && !ov.viewer_is_coder) {
        VISITOR = true;                                    // someone else's public dataset: its papers, to read
        DOCS = (ov.documents || []).slice();
      } else {
        DOCS = (await api.documents({ dataset: PROJECT })).documents || [];
      }
    } else if (docsParam) {
      const want = new Set(docsParam.split(",").filter(Boolean));
      DOCS = ((await api.documents({})).documents || []).filter((d) => want.has(d.document_id));
      PROJECT_TITLE = "This extraction";
    } else if (sinceParam) {
      DOCS = ((await api.documents({})).documents || [])
        .filter((d) => d.created_at && new Date(d.created_at) >= new Date(sinceParam));
      PROJECT_TITLE = "This extraction";
    } else {
      DOCS = (await api.documents({})).documents || [];
    }
  } catch (e) { $("#pages").innerHTML = `<p class="muted">error: ${esc(e.message)}</p>`; return; }
  // track this round's jobs (shows each still-running paper + any failures); ?jobs comes
  // with ?since, so we reload the round's documents as jobs complete.
  if (jobsParam) startJobTracking(jobsParam.split(",").filter(Boolean), sinceParam);
  else if (sinceParam) startRoundPoll(sinceParam);
  if (QUEUE) {
    queueOrder();
    const firstPending = DOCS.find((d) => { const q = queuePaper(d); return q && q.n_checked < q.n_items; });
    if (!wantDoc && firstPending) wantDoc = firstPending.document_id;
    renderQueueBar();
  }
  // a document asked for by id but absent from the list. A paper of someone else's PUBLIC dataset
  // (a link from its dataset page, a chart, the catalogue) opens among that dataset's papers,
  // read-only; a RUN of a pipeline, opened from its final's trace or runs tab, gets a tab of its
  // own (read-only, see load()).
  if (wantDoc && !DOCS.some((d) => d.document_id === wantDoc)) {
    try {
      const v = await api.documentView(wantDoc);
      if (v && v.public_view) {
        VISITOR = true; PROJECT = v.public_view.dataset_id; PROJECT_TITLE = v.public_view.dataset_title || ""; PROJECT_MODE = null; PROJECT_MEMBERS = null;
        let list = [];
        try { list = (await api.datasetOverview(PROJECT)).documents || []; } catch { /* the one paper, then */ }
        DOCS = list.some((d) => d.document_id === wantDoc) ? list
          : [{ document_id: wantDoc, n_records: (v.records || []).filter((r) => !r.screened_empty).length, filename: v.filename, title: v.paper && v.paper.title, screened: false }];
        PREFETCH = { docId: wantDoc, task: null, as: VIEW_AS, p: Promise.resolve(v), at: Date.now() };   // load() takes this answer, it does not ask again
      } else if (v && v.read_only && !v.view_of) {
        DOCS.unshift({ document_id: wantDoc, n_records: (v.records || []).filter((r) => !r.screened_empty).length,
                       filename: `${v.filename || (v.paper && v.paper.title) || "document"} · run ${(v.pass_index ?? 0) + 1}`,
                       title: v.paper && v.paper.title, screened: false });
      } else if (v && v.view_of) {                         // the reader's own copy, older than the list shows
        DOCS.unshift({ document_id: wantDoc, n_records: (v.records || []).filter((r) => !r.screened_empty).length, filename: v.filename, title: v.paper && v.paper.title, screened: false });
      }
    } catch { /* not ours or gone: the list's first document opens */ }
  }
  if (!DOCS.length) {
    renderDocTabs();
    $("#pages").innerHTML = `<div class="empty-state">
        <h3>${PROJECT ? "This dataset has no papers yet" : "No extractions yet"}</h3>
        <p class="muted">Turn a paper into structured data — pull out the values you care about, then verify each one against its highlighted source.</p>
        <a class="btn btn-primary" href="/extract">Turn a paper into data →</a>
      </div>`;
    $("#panelbody").innerHTML = "";
    return;
  }
  DOCID = (wantDoc && DOCS.some((d) => d.document_id === wantDoc)) ? wantDoc : DOCS[0].document_id;
  renderDocTabs();
  load(DOCID);
}

// A joint workflow reviews a paper on one page: one sidebar entry per paper — its first side (the
// regression tables) — with the paper's documents in the other linked datasets (its claims) as
// partners, shown under the tables they cite and counted with it. Papers match by DOI, else title.
function jointDocs(all) {
  const out = [], byKey = new Map();
  for (const d of all) {
    const k = (d.doi || d.title || d.document_id || "").toLowerCase();
    const lead = byKey.get(k);
    if (lead && d._ds && d._ds !== lead._ds && !lead.partners.some((x) => x._ds === d._ds)) { lead.partners.push(d); continue; }
    const l = { ...d, partners: [] };
    if (!lead) byKey.set(k, l);
    out.push(l);
  }
  return out;
}
function docCounts(d) {                                    // a sidebar entry's records: its own and its partners'
  const all = [d, ...(d.partners || [])];
  const sum = (k) => all.reduce((a, x) => a + (x[k] || 0), 0);
  return { n_records: sum("n_records"), n_verified: sum("n_verified"), n_flagged: sum("n_flagged") };
}

function selectDoc(docId) { DOCID = docId; renderDocTabs(); load(docId); }

// A sidebar tab is the open paper's when it is the open document — or, the open document being
// one of the paper's siblings from another dataset (the strip above the panel), when it is that
// paper's document in this list.
function tabActive(d) {
  if (d.document_id === DOCID) return true;
  if (DOCS.some((x) => x.document_id === DOCID)) return false;
  return ((PAPER && PAPER.documents) || []).some((x) => x.document_id === d.document_id);
}

// ── the paper's documents across presets: its tables, its claims … ───────────────────────────
// Switch to another document of the SAME paper (a sibling): the sidebar keeps the dataset the
// reviewer is walking through, the URL follows so Back returns, `rec` focuses one record there.
function openSibling(id, rec = null) {
  if (!id || id === DOCID) { if (rec) focusRecord(rec); return; }
  const q = new URLSearchParams(location.search);
  q.set("doc", id); if (rec) q.set("rec", rec); else q.delete("rec");
  history.pushState({ doc: id, rec }, "", `${location.pathname}?${q}`);
  FOCUS_REC = rec; DOCID = id; renderDocBar(); renderDocTabs(); load(id);   // the pill flips at once; the strip reloads with the document
}
function onPopState() {
  const q = new URLSearchParams(location.search);
  const d = q.get("doc") || (DOCS[0] || {}).document_id;     // the landing URL names no document: its first
  if (!d || d === DOCID) return;
  FOCUS_REC = q.get("rec") || null; DOCID = d; renderDocBar(); renderDocTabs(); load(d);
}

// The documents of this paper the reviewer owns, one per preset → the strip above the panel.
async function loadPaperDocs(docId) {
  let p = null;
  try { p = await api.paperDocuments(docId); } catch { p = null; }
  if (DOCID !== docId) return;
  PAPER = p; renderDocBar(); renderDocTabs();
}

// One pill per document of the paper (the preset's title, verified / total), the open one active;
// green once every entry of a document is verified, orange while any is flagged. Hidden for a
// paper with one document only.
function renderDocBar() {
  const bar = $("#docbar"); if (!bar) return;
  const docs = (PAPER && PAPER.documents) || [];
  if (docs.length < 2 || JOINT) { bar.hidden = true; bar.innerHTML = ""; return; }
  bar.hidden = false;
  bar.innerHTML = `<span class="docbar-label" title="the documents of this paper you own, one per preset — finish the paper on every side before moving on">This paper</span>`
    + docs.map((d) => {
      const cur = d.document_id === DOCID, shade = docShade(d);
      const sets = (d.datasets || []).map((x) => x.title).filter(Boolean).join(", ");
      const tip = `${d.preset_title || d.preset_id}${sets ? ` · ${sets}` : ""} · ${d.n_verified} of ${d.n_records} verified${d.n_flagged ? `, ${d.n_flagged} flagged` : ""}${cur ? "" : " — click to switch"}`;
      return `<button type="button" class="docbar-doc${cur ? " active" : ""}${shade ? " " + shade : ""}" data-id="${esc(d.document_id)}" title="${esc(tip)}"${cur ? ' aria-current="page"' : ""}>`
        + `<span class="dbd-name">${esc(d.preset_title || d.preset_id)}</span><span class="dt-n">${d.n_verified}/${d.n_records}</span></button>`;
    }).join("")
    + (PAPER.n_hidden ? `<span class="docbar-hidden muted" title="documents of this paper by another account — not yours to open">· ${PAPER.n_hidden} more by another account</span>` : "");
  bar.querySelectorAll(".docbar-doc[data-id]").forEach((b) => (b.onclick = () => openSibling(b.dataset.id)));
}

// The paper's document (not this one) whose records sit in `datasetId` — the companion side.
function siblingDoc(datasetId) {
  if (!datasetId) return null;
  return ((PAPER && PAPER.documents) || []).find((d) => d.document_id !== DOCID && (d.datasets || []).some((x) => x.id === datasetId)) || null;
}
function currentDatasetIds() {
  const me = ((PAPER && PAPER.documents) || []).find((d) => d.document_id === DOCID);
  return me ? (me.datasets || []).map((x) => x.id) : (PROJECT ? [PROJECT] : []);
}

// The claims citing this document's regression columns: from every claims dataset whose
// companion is one of this document's datasets, the cross-check rows that resolved to a record
// here — drawn under each column's title as links into the claims document of this paper.
async function loadCitedBy(docId) {
  CITED = null;
  const mine = new Set(currentDatasetIds());
  const pairs = ((PAPER && PAPER.companions) || []).filter((p) => mine.has(p.companion_dataset_id));
  if (!pairs.length) return;
  const here = new Set((DATA.records || []).map((r) => r.id));
  const out = {};
  for (const p of pairs) {
    const sib = siblingDoc(p.dataset_id); if (!sib) continue;
    let cross = null;
    try { cross = await api.crosscheck(p.dataset_id); } catch { continue; }
    if (DOCID !== docId) return;
    for (const r of (cross && cross.rows) || []) {
      if (!r.companion_record_id || !here.has(r.companion_record_id)) continue;
      (out[r.companion_record_id] = out[r.companion_record_id] || []).push({ ...r, document_id: sib.document_id, preset_title: sib.preset_title });
    }
  }
  if (DOCID !== docId || !Object.keys(out).length) return;
  CITED = out;
  if (!RAW) renderPanel();
  if (REFOCUS) { focusRecord(REFOCUS); REFOCUS = null; }
}
const CC_GLYPH = { exact: "✓", mismatch: "✗", no_estimate: "?" };
function citedByHtml(rec, rows = CITED && CITED[rec.id]) {
  if (!rows || !rows.length) return "";
  return `<div class="cited-by"><span class="k">cited by</span>` + rows.map((r) =>
    `<a class="cited-link cc-${esc(r.status)}" href="/workspace?doc=${esc(r.document_id)}&rec=${esc(r.record_id)}" data-doc="${esc(r.document_id)}" data-rec="${esc(r.record_id)}"`
    + ` title="${esc(r.detail || r.status)} — open claim ${esc(r.claim_id || "")} in ${esc(r.preset_title || "the claims document")}">${esc(r.claim_id || "?")}${r.result_id ? ` · ${esc(r.result_id)}` : ""} ${CC_GLYPH[r.status] || ""}</a>`).join("") + `</div>`;
}
// Links into a sibling document switch in place (Back returns); a modifier click opens a tab.
function wireSiblingLinks(root) {
  root.querySelectorAll("a[data-doc][data-rec]").forEach((a) => (a.onclick = (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button === 1) return;
    e.preventDefault(); e.stopPropagation();
    openSibling(a.dataset.doc, a.dataset.rec);
  }));
}

// While a parallel extraction round finishes, poll for siblings still processing and
// slot them into the sidebar as they land. Stops once things go quiet (~40s idle).
function startRoundPoll(since) {
  let idle = 0;
  const timer = setInterval(async () => {
    let docs = [];
    try {
      docs = ((await api.documents({})).documents || [])
        .filter((d) => d.created_at && new Date(d.created_at) >= new Date(since));
    } catch { return; }
    if (docs.length > DOCS.length) { DOCS = docs; renderDocTabs(); idle = 0; }
    else if (++idle >= 5) clearInterval(timer);    // ~40s with no new papers
  }, 8000);                                        // 8s poll (was 4s) — fewer document-list queries
}

// The papers of a workflow dataset: every linked dataset's documents, the sides of one paper
// next to each other (by DOI, else title) in the order of the workflow's roles.
async function workflowDocs() {
  const lists = await Promise.all((PROJECT_MEMBERS || []).map((ds) => api.documents({ dataset: ds }).then((r) => (r.documents || []).map((d) => ({ ...d, _ds: ds }))).catch(() => [])));
  const all = lists.flat(), first = new Map();
  all.forEach((d, i) => { const k = (d.doi || d.title || d.document_id || "").toLowerCase(); if (!first.has(k)) first.set(k, i); });
  const key = (d) => first.get((d.doi || d.title || d.document_id || "").toLowerCase());
  return jointDocs(all.map((d, i) => [key(d), i, d]).sort((a, b) => a[0] - b[0] || a[1] - b[1]).map((x) => x[2]));
}

async function reloadRoundDocs(since) {
  try {
    // In a dataset view (add-papers), the server attaches each finished paper to the
    // dataset, so a dataset-scoped refetch naturally grows to include the new ones.
    if (PROJECT && PROJECT_MEMBERS) { DOCS = await workflowDocs(); return; }
    if (PROJECT) { DOCS = (await api.documents({ dataset: PROJECT })).documents || []; return; }
    const all = (await api.documents({})).documents || [];
    // a completed job's document belongs to this round even if a clock skew would push
    // its created_at just under `since` — include it by id as well as by the time filter.
    const jobDocs = new Set(Object.values(JOBS)
      .filter((j) => j.status === "complete" && j.document_id).map((j) => j.document_id));
    DOCS = all.filter((d) => jobDocs.has(d.document_id)
      || !since || (d.created_at && new Date(d.created_at) >= new Date(since)));
  } catch { /* keep current */ }
}

// Track this round's jobs: show each still-running paper as "extracting…", each failure
// as an error, and pull in each document as its job completes. Survives navigation
// because the jobs run on the worker, not the page.
//
// CRUCIAL for refresh: ?jobs stays in the URL, so a reload re-tracks the SAME ids. If we
// blindly stamped them "pending" and rendered, jobs that already FINISHED before the
// reload would flash as "extracting…" beside their real doc tabs — looking like a re-run.
// So the first status check runs immediately (in parallel), and placeholders stay hidden
// until it classifies each job; finished ones become real tabs, only truly-running ones
// show a spinner. Once nothing is pending, ?jobs is dropped from the URL so later reloads
// are clean.
function startJobTracking(jobIds, since) {
  jobIds.forEach((id) => (JOBS[id] = { status: "pending" }));
  renderDocTabs();                                     // DOCS now; placeholders hidden (JOBS_POLLED=false)
  let ticks = 0;
  const tick = async () => {
    const seen = await Promise.all(jobIds.map(async (id) => {
      const j = JOBS[id];
      if (!j || j.status === "complete" || j.status === "failed") return "settled";
      try {
        const st = await api.job(id);
        if (st.success === true) { j.status = "complete"; j.document_id = st.result && st.result.document_id; return "new"; }
        if (st.success === false) { j.status = "failed"; j.error = st.error || "extraction failed"; return "settled"; }
      } catch { /* transient — treat as still pending */ }
      return "pending";
    }));
    JOBS_POLLED = true;
    if (seen.includes("new")) await reloadRoundDocs(since);
    renderDocTabs();
    // Nothing extracted yet and a paper failed → surface the reason instead of a blank panel.
    if (!DOCID && !DOCS.length) {
      const failed = Object.entries(JOBS).find(([, j]) => j.status === "failed");
      if (failed) showJobError(failed[0]);
    }
    return seen.includes("pending");
  };
  const loop = (pending) => {
    if (!pending) {                                    // all settled → drop ?jobs so a reload is clean
      const u = new URL(location.href); u.searchParams.delete("jobs");
      history.replaceState(null, "", u);
      return;
    }
    const timer = setInterval(async () => {
      if (!(await tick()) || ++ticks > 45) {           // done, or ~6 min safety cap
        clearInterval(timer);
        const u = new URL(location.href); u.searchParams.delete("jobs"); history.replaceState(null, "", u);
      }
    }, 8000);                                          // 8s poll — halves Upstash job-status polling
  };
  tick().then(loop);                                   // first check immediately, not after 8s
}

// While papers of this round are still extracting, "Save" would bundle an incomplete
// set: show a waiting indicator with the progress in its place until every job has settled.
function syncJobWait() {
  const wait = $("#jobwait"), save = $("#dlsave"); if (!wait || !save) return;
  const jobs = Object.values(JOBS);
  const pending = jobs.filter((j) => j.status === "pending").length;
  wait.hidden = !pending; save.hidden = !!pending;
  if (pending) $("#jobwait-txt").textContent = `Extracting… ${jobs.length - pending} of ${jobs.length} paper${jobs.length === 1 ? "" : "s"} done`;
}

// paper switcher — a tab per document, above the records
function renderDocTabs() {
  const strip = $("#doctabs"); if (!strip) return;
  // the dataset these papers belong to — a link, so an import (which always lands in a
  // dataset) is one click from its dataset page
  const label = !PROJECT_TITLE ? ""
    : PROJECT ? `<a class="doctabs-label" href="/dataset?id=${esc(PROJECT)}" title="open this dataset">${esc(PROJECT_TITLE)} ↗</a>`
    : `<span class="doctabs-label">${esc(PROJECT_TITLE)}</span>`;
  // Add-papers entry point: from a dataset's review, jump back to the extract page in
  // add-papers mode (drag-drop first, this dataset's recipe reused) to add more.
  const importOnly = PROJECT_MODE === "import" || !!(DATA && DATA.spec && DATA.spec.meta && DATA.spec.meta.mode === "import");
  const addBtn = PROJECT && !PROJECT_MEMBERS && !VISITOR ? addPapersMenu(PROJECT, importOnly, "doctab doctab-add") : "";   // a workflow dataset gets its papers through a run
  const docTabs = DOCS.map((d) => {
    const nm = d.filename || d.title || "untitled";
    const shade = docShade(d);
    const active = tabActive(d);
    return `<button class="doctab${active ? " active" : ""}${shade ? " " + shade : ""}" data-id="${d.document_id}" title="${esc(nm)}${shade === "reviewed" ? " · reviewed" : shade === "flagged" ? " · flagged" : ""}">`
      + `<span class="dt-ico">${PDF_ICON}</span><span class="dt-name">${esc(nm.slice(0, 30))}</span><span class="dt-n">${queuePaper(d) ? `${queuePaper(d).n_checked}/${queuePaper(d).n_items}` : docCounts(d).n_records}</span></button>`
      + (active ? docSubList() : "");                      // the open paper's parts, one line each
  }).join("");
  // still-running or failed papers from this round that aren't yet a visible document.
  // Hidden until the first status check (JOBS_POLLED) so a refresh of already-finished
  // jobs doesn't flash "extracting…"; and never a placeholder for a doc already shown.
  const shown = new Set(DOCS.map((d) => d.document_id));
  const jobTabs = (JOBS_POLLED ? Object.entries(JOBS) : []).filter(([, j]) =>
    !(j.document_id && shown.has(j.document_id))
    && (j.status === "pending" || j.status === "failed" || (j.status === "complete" && j.document_id))
  ).map(([id, j]) => j.status === "failed"
    ? `<button class="doctab jobfail" data-jobid="${esc(id)}" title="click to see why">✗ failed</button>`
    : `<span class="doctab jobpend">⏳ extracting…`
      + `<button class="jobstop" data-jobid="${esc(id)}" title="stop this extraction">✕</button></span>`).join("");
  strip.innerHTML = label + docTabs + jobTabs + addBtn;
  strip.classList.toggle("slim", !!stagesSpec());          // a staged preset: a narrow strip of PDF icons, the name on hover
  syncJobWait();
  strip.querySelectorAll(".doctab[data-id]").forEach((b) => (b.onclick = () => selectDoc(b.dataset.id)));
  strip.querySelectorAll(".docsub-item").forEach((b) => (b.onclick = () => selectEntry(selOf(b.dataset.sel))));
  strip.querySelectorAll(".jobfail[data-jobid]").forEach((b) => (b.onclick = () => showJobError(b.dataset.jobid)));
  strip.querySelectorAll(".jobstop[data-jobid]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); cancelJob(b.dataset.jobid, b); }));
}

// ── the review queue: a gate's drawn records as a worklist ────────────────────────────────────
// while a queue opens: one line in the panel and the PDF pane, so the page reads as loading, not broken ("" clears the panel)
function queueWaiting(text) {
  const pb = $("#panelbody"); if (pb) pb.innerHTML = text ? `<p class="muted">${esc(text)}</p>` : "";
  if (text) $("#pages").innerHTML = `<p class="muted">${esc(text)}</p>`;
}
// the prefetched view of a queue paper, once, when load() opens that same paper through the same task as the same reader
// while its page addresses still work (they are signed for ten minutes)
const PREFETCH_FRESH_MS = 8 * 60 * 1000;
function takePrefetch(docId, task) {
  const hit = PREFETCH && PREFETCH.docId === docId && PREFETCH.task === task && PREFETCH.as === VIEW_AS
    && Date.now() - PREFETCH.at < PREFETCH_FRESH_MS ? PREFETCH : null;
  PREFETCH = null;
  return hit;
}
// While a queue paper is worked on, the one "done" opens next (queueAdvance's pick) is fetched: its view, then its page
// images, three at a time at low priority once this paper's pages are in — so the next paper opens without a wait.
function prefetchNext(docId) {
  if (!QUEUE || DOCID !== docId) return;
  const next = DOCS.find((d) => { const q = queuePaper(d); return q && q.n_checked < q.n_items && d.document_id !== docId; });
  if (!next) return;
  const task = QUEUE.task || null;
  if (PREFETCH && PREFETCH.docId === next.document_id && PREFETCH.task === task && PREFETCH.as === VIEW_AS
      && Date.now() - PREFETCH.at < PREFETCH_FRESH_MS) return;
  const slot = { docId: next.document_id, task, as: VIEW_AS, p: api.documentView(next.document_id, VIEW_AS, task), at: Date.now(), imgs: new Map() };
  PREFETCH = slot;
  slot.p.then(async (view) => {
    await pagesSettled(6000);
    let first = null;
    try { first = openingPage(view, viewModel(view)); } catch { /* the pages in order */ }
    const pages = (view.pages || []).filter((pg) => pg.url);
    const urls = [...pages.filter((pg) => first && (pg.page === first || pg.page === first + 1)),
                  ...pages.filter((pg) => !(first && (pg.page === first || pg.page === first + 1)))].map((pg) => pg.url);
    let i = 0;
    const warm = () => {
      if (PREFETCH !== slot || i >= urls.length) return;      // opened (renderPages asks for the rest) or replaced
      const img = new Image(); img.fetchPriority = "low"; img.decoding = "async";
      img.onload = img.onerror = warm; img.src = urls[i]; slot.imgs.set(urls[i++], img);   // renderPages puts these very images in place
    };
    for (let k = 0; k < 3; k++) warm();
  }).catch(() => {});                                       // a failure surfaces when load() asks again
}
// the open paper's page images all loaded (or failed), or `ms` passed
function pagesSettled(ms) {
  const imgs = [...document.querySelectorAll("#pages img.pageimg")].filter((img) => !img.complete);
  return Promise.race([Promise.all(imgs.map((img) => new Promise((r) => { img.addEventListener("load", r, { once: true }); img.addEventListener("error", r, { once: true }); }))),
                       new Promise((r) => setTimeout(r, ms))]);
}
function queueDoc(docId) { return QUEUE && (QUEUE.documents || []).find((d) => d.document_id === docId); }
// a sidebar entry's share of the queue: its own document's and, in a joint review, its partners'
function queuePaper(d) {
  const qs = [d.document_id, ...(d.partners || []).map((x) => x.document_id)].map(queueDoc).filter(Boolean);
  return qs.length ? { n_items: qs.reduce((a, q) => a + q.n_items, 0), n_checked: qs.reduce((a, q) => a + q.n_checked, 0) } : null;
}
function renderQueueBar() {
  const bar = $("#queuebar"); if (!bar) return;
  if (!QUEUE) { bar.hidden = true; return; }
  const p = QUEUE.progress || {};
  const done = p.pending === 0;
  const exit = `/workspace?dataset=${encodeURIComponent(QUEUE.dataset_id)}`;
  const what = (QUEUE.joint && p.papers ? `${p.papers_done || 0} of ${p.papers} paper${p.papers === 1 ? "" : "s"} done · ` : "")
    + (QUEUE.mode === "sample" ? `${p.drawn} drawn at random${QUEUE.draw && QUEUE.draw.exhaustive ? " (every new one)" : ""}` : `${p.drawn} to review`)
    + (QUEUE.needs_coders ? ` · waits for ${QUEUE.needs_coders} coders` : QUEUE.viewer_coder ? " · your share" : "")
    + (!QUEUE.viewer_coder && (QUEUE.by_coder || []).length ? ` · ${QUEUE.by_coder.map((b) => `${b.label} ${b.checked}/${b.total}`).join(", ")}` : "");
  bar.hidden = false;
  bar.innerHTML = `<span class="qb-label">Review queue · <b>${esc(QUEUE.step)}</b></span>
    <span class="qb-count"><b>${p.checked}</b> of ${p.drawn} checked${p.disagreed ? ` · ${p.disagreed} disagreed` : ""} <span class="muted">· ${esc(what)}</span></span>
    <progress class="qb-progress" max="${p.drawn || 1}" value="${p.checked || 0}"></progress>
    ${(QUEUE.more || []).length && !(QUEUE.viewer_coder ? ((QUEUE.by_coder || []).find((b) => b.user_id === QUEUE.viewer_coder) || {}).pending : p.pending)
      ? `<a class="btn btn-primary btn-sm" href="/workspace?queue=${encodeURIComponent(QUEUE.more[0].queue)}" title="the same task's papers of another run: ${QUEUE.more[0].pending} still to check">Next papers of this task →</a>` : ""}
    ${done ? (QUEUE.next && QUEUE.next.action === "resume"
        ? `<button type="button" class="btn btn-primary btn-sm" id="qb-resume">Resume run</button>`
        : `<a class="btn btn-primary btn-sm" href="/dataset?id=${encodeURIComponent(QUEUE.dataset_id)}#workflow">Done — release →</a>`) : ""}
    <label class="qb-all muted"><input type="checkbox" id="qb-all"${QUEUE_ALL ? " checked" : ""}/> every entry of the paper</label>
    <a class="qb-exit muted" href="${exit}" title="leave the queue">exit queue</a>`;
  const rs = $("#qb-resume");
  if (rs) rs.onclick = async () => {
    rs.disabled = true;
    try { await api.workflowResume(QUEUE.run_id, {}); location.href = `/dataset?id=${encodeURIComponent(QUEUE.dataset_id)}#workflow`; }
    catch (e) { alert(e.message); rs.disabled = false; }
  };
  $("#qb-all").onchange = (e) => { QUEUE_ALL = e.target.checked; load(DOCID); };
}
function queueVerdict(rec, status) { queueMark(rec, status); queueAdvance(); }
function queueMark(rec, status) {
  const it = (QUEUE.items || []).find((x) => x.record_id === rec.id);
  if (it && !it.checked) {
    it.checked = status === "verified" || status === "flagged"; it.status = status;
    if (it.checked) { QUEUE.progress.checked += 1; QUEUE.progress.pending -= 1; if (status === "flagged") QUEUE.progress.disagreed += 1; }
    const d = queueDoc(rec.document_id || DOCID); if (d && it.checked) d.n_checked += 1;
  }
}
// the next pending entry of this paper, else the next paper with one; true when it moved
function queueAdvance() {
  renderQueueBar();
  renderDocTabs();
  const pendingHere = (DATA.records || []).some((r) => QUEUE.ids.has(r.id) && !isReviewed(r));
  if (pendingHere) return AUTOADV ? nextEntry(true) : false;
  if (jointRecs().some((r) => QUEUE.ids.has(r.id) && !isReviewed(r))) return false;      // the claims of this paper still wait
  const next = DOCS.find((d) => { const q = queuePaper(d); return q && q.n_checked < q.n_items && d.document_id !== DOCID; });
  if (next) { selectDoc(next.document_id); return true; }
  return false;
}
function isReviewed(r) { return r.verification_status === "verified" || r.verification_status === "flagged"; }

// The sidebar's colour for a paper: green once every entry is verified, orange while any is flagged.
function docShade(d) {
  const qd = queuePaper(d);
  if (qd) return qd.n_checked >= qd.n_items ? "reviewed" : "";
  const c = docCounts(d);
  if (c.n_flagged > 0) return "flagged";
  return c.n_records > 0 && c.n_verified >= c.n_records ? "reviewed" : "";
}

// Under the open paper in the sidebar: "Paper" + one line per entry (an experiment, a
// sample …) in the panel's triage order, each with its review status. Clicking one shows
// that part in the panel — the same navigation as the tabs above the cards.
function docSubList() {
  if (!DATA || !VM || !Array.isArray(DATA.records) || DATA.document_id !== DOCID || !DATA.records.length) return "";
  const ordered = orderedEntries(VM, EV, DATA.records, TRIAGE, DATA.issues, DATA.findings);
  const many = DATA.records.length > 1;
  const cur = !many ? null : PANEL_SEL === null ? (TRIAGE === "order" ? "paper" : ordered[0].i) : PANEL_SEL;
  const item = (sel, label, status, active = cur === sel, short = shortTitle(label)) =>
    `<button class="docsub-item${active ? " active" : ""}" data-sel="${sel}" title="${esc(label)}${status ? " · " + esc(status) : ""}">`
    + `<span class="docsub-title">${esc(short)}</span>${status ? `<span class="st-dot ${esc(status)}"></span>` : ""}</button>`;
  const groups = sheetGroups(ordered);          // display.sheet: one item per table, its columns are side by side in the sheet
  return `<div class="docsub">` + (paperPanelHasContent() ? item("paper", "📄 Paper", "") : "")
    + (groups ? groups.map((g) => item(g.open, `${g.label} · ${g.done} of ${g.n} verified`, g.status, g.active, `${g.label} ${g.done}/${g.n}`)).join("")
             : ordered.map(({ rec, i }) => item(i, entryTitle(VM, rec, i), rec.verification_status)).join(""))
    + (JOINT && looseClaims().length ? item("claims", "Claims without a table", looseClaims().every(isReviewed) ? "verified" : "", PANEL_SEL === "claims") : "") + `</div>`;
}

// "Experiment PRISMA · Appraise systematic reviews …" → "Experiment PRISMA" for the narrow sidebar
function shortTitle(title) {
  const head = String(title || "").split(" · ")[0].trim();
  return head || title;
}

// Stop a queued/running extraction and drop its tab.
async function cancelJob(jobId, btn) {
  if (btn) { btn.disabled = true; btn.textContent = "…"; }
  try { await api.cancelJob(jobId); } catch { /* best-effort — the poll will settle it anyway */ }
  delete JOBS[jobId];
  renderDocTabs();
}

// Show a failed job's cleaned error in the main area (there's no document to open for it),
// with a one-click Retry that re-runs the same paper from its stored args (no re-upload).
function showJobError(jobId) {
  const job = JOBS[jobId]; if (!job) return;
  DOCID = null; renderDocTabs();
  $("#panelbody").innerHTML = "";
  $("#pages").innerHTML = `<div class="empty-state">`
    + `<h3>Extraction failed</h3>`
    + `<p class="muted" style="white-space:pre-wrap">${esc(job.error || "The extraction failed.")}</p>`
    + `<div class="empty-actions" style="justify-content:center">`
    + `<button class="btn btn-primary" id="job-retry">🔁 Retry</button>`
    + `<a class="btn btn-ghost" href="/extract${PROJECT ? `?dataset=${esc(PROJECT)}` : ""}">Re-upload instead</a>`
    + `</div><p class="muted" style="margin-top:10px">Often an API key, model, or quota issue.</p></div>`;
  const rb = $("#job-retry"); if (rb) rb.onclick = () => retryJob(jobId, rb);
}

// Re-run a failed extraction from its original args; track the fresh attempt in place.
async function retryJob(jobId, btn) {
  if (btn) { btn.disabled = true; btn.textContent = "Retrying…"; }
  try {
    const r = await api.retryJob(jobId);
    delete JOBS[jobId];                                 // replace the failed attempt
    $("#pages").innerHTML = `<div class="empty-state"><h3>Retrying…</h3>`
      + `<p class="muted">Re-running the extraction — watch the tab above.</p></div>`;
    startJobTracking([r.job_id], null);                 // seed + poll the new job
  } catch (e) {
    if (btn) { btn.disabled = false; btn.textContent = "🔁 Retry"; }
    alert("Couldn't retry: " + e.message);
  }
}

async function load(docId) {
  DOCID = docId;
  PANEL_SEL = null;                 // reset the entry nav when switching papers
  $("#pages").innerHTML = '<p class="muted">Loading…</p>';
  await pendingSaves();             // an edit made a moment ago is on the server before we re-read
  if (DOCID !== docId) return;      // the coder moved on again meanwhile
  const partner = ((DOCS.find((d) => d.document_id === docId) || {}).partners || [])[0] || null;   // only a joint review groups partners
  const task = QUEUE && QUEUE.task ? QUEUE.task : null;      // a task's queue: the document through its template
  const pre = takePrefetch(docId, task);
  const [view, pview] = await Promise.all([pre ? pre.p : api.documentView(docId, VIEW_AS, task), partner ? api.documentView(partner.document_id, VIEW_AS, task).catch(() => null) : null]);
  if (DOCID !== docId) return;
  DATA = view;
  // "Screened — no records" sentinels aren't data rows: drop them so the review shows the
  // screened empty-state (not an empty card), but keep the sentinel so the reviewer can
  // CONFIRM "no records" (verify it) — remember whether the doc was screened.
  DATA._sentinel = (DATA.records || []).find((r) => r.screened_empty) || null;
  DATA._screened = !!DATA._sentinel;
  DATA.records = (DATA.records || []).filter((r) => !r.screened_empty);
  if (QUEUE) {
    DATA._all = DATA.records;
    const ord = new Map((QUEUE.byDoc.get(docId) || []).map((it) => [it.record_id, it.ord]));
    const drawn = DATA.records.filter((r) => ord.has(r.id)).sort((a, b) => ord.get(a.id) - ord.get(b.id));
    DATA.records = QUEUE_ALL ? [...drawn, ...DATA.records.filter((r) => !ord.has(r.id))] : drawn;
    TRIAGE = "order";
  }
  VM = viewModel(DATA);
  EV = indexEvidence(DATA, VM);
  JOINT = pview ? jointOf(pview, partner) : null;
  CODER = !!(DATA.coding && !DATA.coding.read_only);
  RO = !!DATA.read_only || !!(DATA.coding && DATA.coding.read_only); CHAIN_RUNS = null;
  READER = !!(DATA.public_view || DATA.view_of);
  document.body.classList.toggle("ro", RO);
  document.body.classList.toggle("coder", CODER);
  document.body.classList.toggle("reader", READER);
  document.body.classList.toggle("reader-public", !!DATA.public_view);   // no pages: the PDF tools go
  document.body.classList.toggle("reader-own", !!DATA.view_of);          // their own copy: read-only, but theirs to delete
  const stored = (() => { try { return localStorage.getItem("metalens_triage"); } catch { return null; } })();
  if (!TRIAGE_FROM_URL && !stored && VM.triage === "low_confidence_first") TRIAGE = "low_conf";
  if (!TRIAGE_FROM_URL && !stored && VM.triage === "contested_first" && hasChain()) TRIAGE = "contested";
  if (TRIAGE === "contested" && !hasChain()) TRIAGE = "low_conf";
  if (!TRIAGE_FROM_URL && !stored && VM.triage === "checks_first" && (DATA.findings || []).length) TRIAGE = "checks";
  if (TRIAGE === "checks" && !(DATA.findings || []).length) TRIAGE = "low_conf";   // nothing found here: the next best order
  renderPages($("#pages"), DATA.pages, JOINT ? [...DATA.evidence, ...JOINT.data.evidence] : DATA.evidence, { first: openingPage(), ready: pre && pre.imgs });
  if (DATA.public_view) mountOwnPdf(docId);                // no pages of ours to show: the reader can bring the paper's PDF
  resetPdfSearch();
  paintMarks(DATA.highlights || []);
  renderPanel();
  if (FOCUS_REC) { REFOCUS = FOCUS_REC; focusRecord(FOCUS_REC); FOCUS_REC = null; }   // one-shot deep-link focus
  if (DATA.public_view) { PAPER = null; renderDocBar(); renderDocTabs(); return; }    // the paper's other documents, its chain and its cross-links are its owner's
  await loadPaperDocs(docId);
  if (DOCID !== docId) return;
  if (chainSpec()) loadChainAux(docId);
  if (JOINT) loadJointCross(docId); else loadCitedBy(docId);
  prefetchNext(docId);
}

// The partner document of a joint review: its records (the drawn ones in a queue), its view model,
// its evidence index — the evidence ids offset past the open document's, as the pages hold both.
function jointOf(view, doc) {
  view.records = (view.records || []).filter((r) => !r.screened_empty);
  if (QUEUE) {
    const ord = new Map((QUEUE.byDoc.get(doc.document_id) || []).map((it) => [it.record_id, it.ord]));
    const drawn = view.records.filter((r) => ord.has(r.id)).sort((a, b) => ord.get(a.id) - ord.get(b.id));
    view.records = QUEUE_ALL ? [...drawn, ...view.records.filter((r) => !ord.has(r.id))] : drawn;
  }
  const vm = viewModel(view);
  return { doc, data: view, vm, ev: indexEvidence(view, vm), off: (DATA.evidence || []).length, cross: null };
}
function jointRecs() { return JOINT ? JOINT.data.records || [] : []; }
// the claims' results against the transcribed tables: which column each resolves to, and whether
// the estimate matches (the claims dataset's cross-check against its companion, the tables)
async function loadJointCross(docId) {
  if (!JOINT || !JOINT.doc._ds) return;
  let cross = null;
  try { cross = await api.crosscheck(JOINT.doc._ds); } catch { return; }
  if (DOCID !== docId || !JOINT) return;
  const mine = new Set(jointRecs().map((r) => r.id));
  JOINT.cross = new Map(((cross && cross.rows) || []).filter((r) => mine.has(r.record_id)).map((r) => [`${r.record_id}|${r.path}`, r]));
  JOINT.crossObj = Object.fromEntries(JOINT.cross);
  if (!RAW) renderPanel();
}

// Scroll to a specific record's card, pulse it, and flash its first evidence (from a
// chart deep-link, /workspace?doc=&rec=).
function focusRecord(rec) {
  const idx = (DATA.records || []).findIndex((x) => x.id === rec);
  if (idx >= 0 && DATA.records.length > 1) { PANEL_SEL = idx; renderPanel(); }
  const card = document.querySelector(`.record[data-rid="${rec}"]`);
  if (card) {
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.classList.add("focus");
    setTimeout(() => card.classList.remove("focus"), 2400);
  }
  const r = (DATA.records || []).find((x) => x.id === rec);
  if (r) {
    const evs = recordEvidence(r);
    if (evs.length) setTimeout(() => jumpToEvidence(evs[0].ev.page, evs[0].i), 500);
  }
}

function recordEvidence(rec) {
  return DATA.evidence
    .map((ev, i) => ({ ev, i }))
    .filter(({ ev }) => ev.record_id === rec.id || (ev.record_id == null && ev.entry_index === rec.entry_index));
}

// Evidence the model never tied to a specific record (no record_id, no entry_index —
// e.g. a masem `field:"records"` with no samples[i] prefix). Listed under "Uncited
// sources"; never attached to cells (it used to make every cell look sourced).
function orphanEvidence() {
  return (EV ? EV.orphans : []).map((i) => ({ ev: DATA.evidence[i], i }));
}

// ── legacy documents: the data-driven layout that predates declared presets ─────────
// Fields whose value is IDENTICAL across every record → shown once in the paper panel
// (with >1 record only; a single record keeps everything in the entry). Recomputed per
// document load. CONSTANT maps key → shared value; entry views drop these keys.
let CONSTANT = {};
function computeConstant() {
  CONSTANT = {};
  if (!VM || !VM.legacy) return;
  const recs = DATA.records || [];
  if (recs.length <= 1) return;
  const skip = new Set(["evidence", "extraction_confidence", "confidence"]);
  const keys = new Set();
  recs.forEach((r) => Object.keys(r.field_values || {}).forEach((k) => { if (!skip.has(k)) keys.add(k); }));
  for (const k of keys) {
    const first = JSON.stringify((recs[0].field_values || {})[k]);
    if (recs.every((r) => JSON.stringify((r.field_values || {})[k]) === first)) {
      const v = (recs[0].field_values || {})[k];
      if (v !== null && v !== undefined && v !== "") CONSTANT[k] = v;
    }
  }
}
const _isConstant = (k) => Object.prototype.hasOwnProperty.call(CONSTANT, k);

function _subViews() {
  const sv = DATA.field_defs && DATA.field_defs.sub_views;
  return Array.isArray(sv) && sv.length > 1 ? sv : null;
}
function entryFields(fv) {
  const out = {};
  for (const [k, v] of Object.entries(fv || {})) {
    if (k === "evidence" || k === "extraction_confidence" || k === "confidence" || _isConstant(k)) continue;
    out[k] = v;
  }
  return out;
}
function _fieldsForView(fv, view) {
  const skip = new Set(["evidence", "extraction_confidence", "confidence"]);
  const inc = Array.isArray(view.include_keys) && view.include_keys.length ? new Set(view.include_keys) : null;
  const exc = new Set(view.exclude_keys || []);
  const out = {};
  for (const [k, v] of Object.entries(fv || {})) {
    if (skip.has(k) || _isConstant(k)) continue;   // constant → paper panel, not the entry
    if (inc ? inc.has(k) : !exc.has(k)) out[k] = v;
  }
  return out;
}
function fieldTypes() { return (DATA.field_defs && DATA.field_defs.field_types) || {}; }
function renderHints() { return (DATA.field_defs && DATA.field_defs.render_hints) || {}; }

function renderLegacyBody(rec) {
  const eopts = { editable: true, fieldTypes: fieldTypes(), renderHints: renderHints() };
  const views = _subViews();
  if (!views) return renderValue(entryFields(rec.field_values), eopts);
  const present = views.filter((v) => Object.keys(_fieldsForView(rec.field_values, v)).length);
  if (present.length < 2) return renderValue(entryFields(rec.field_values), eopts);
  const tabs = present.map((v, i) =>
    `<button class="subtab${i === 0 ? " active" : ""}" data-vi="${i}">${esc(v.label || v.id)}</button>`).join("");
  const panels = present.map((v, i) =>
    `<div class="subpanel${i === 0 ? "" : " hidden"}" data-vi="${i}">${renderValue(_fieldsForView(rec.field_values, v), eopts)}</div>`).join("");
  return `<div class="subtabs">${tabs}</div><div class="subpanels">${panels}</div>`;
}

// ── the paper panel ────────────────────────────────────────────────────────────
// Shown ONCE above the entries: (a) paper identity (editable → the paper record),
// (b) the preset's declared paper-level fields (editable → paper_metadata, audited),
// (c) legacy: any field identical across all entries (editable → propagates to every entry),
// (d) evidence the model never tied to an entry ("Uncited sources").
// Is there anything to put in the Paper card? A preset may declare no paper-level fields at all
// (both MASEMiner presets do), and an import may carry no paper metadata — then the card, and the
// sidebar row that opens it, are an empty box promising something that never arrives.
function paperPanelHasContent() {
  const p = DATA.paper || {}, pm = DATA.paper_metadata || {};
  const hasIdent = p.title || (Array.isArray(p.authors) ? p.authors.length : p.authors) || p.year || p.journal || p.doi;
  const extraKeys = VM.legacy ? [] : undeclared(VM, "paper", pm).filter((k) => typeof pm[k] !== "object" || pm[k] === null);
  return !!(hasIdent || Object.keys(CONSTANT).length || VM.paper.fields.length || extraKeys.length || orphanEvidence().length);
}

function renderPaperPanel(panel) {
  const p = DATA.paper || {};
  const pm = DATA.paper_metadata || {};
  const paperFields = VM.paper.fields;
  const extraKeys = VM.legacy ? [] : undeclared(VM, "paper", pm).filter((k) => typeof pm[k] !== "object" || pm[k] === null);
  const hasConst = Object.keys(CONSTANT).length > 0;
  const orphans = orphanEvidence();
  if (!paperPanelHasContent()) return;
  const box = document.createElement("details");
  box.className = "study-block"; box.open = VM.paperPanel !== "collapsed";
  const identRows = [
    identRow("Title", "title", p.title, false),
    identRow("Authors", "authors", Array.isArray(p.authors) ? p.authors.join("; ") : (p.authors || ""), false),
    identRow("Year", "year", p.year, true),
    identRow("Venue", "journal", p.journal, false),
    p.doi ? `<div class="rv-row"><div class="rv-key">DOI</div><div class="rv-val"><span class="rv-cell">${esc(p.doi)}</span></div></div>` : "",
  ].join("");
  let body = `<div class="rv-root"><div class="rv-obj">${identRows}</div></div>`;
  if (paperFields.length) {
    const pgroups = Object.values(VM.groups).filter((g) => g.scope === "paper");
    const badges = pgroups.map((g) => renderConfBadge(g.id, g, (DATA.paper_confidence || {})[g.id], VM.levels)).join("");
    body += `<div class="paper-fields">${badges ? `<div class="group-head">${badges}</div>` : ""}`
      + `<div class="rv-root">${renderFields(paperFields, pm, "", { editable: true })}</div></div>`;
  }
  if (extraKeys.length) {
    const extra = {}; extraKeys.forEach((k) => (extra[k] = pm[k]));
    body += `<div class="study-shared"><div class="study-sub">Other paper-level values</div>`
      + `${renderValue(extra, { editable: false })}</div>`;
  }
  if (hasConst) {
    body += `<div class="study-shared"><div class="study-sub">Shared across all ${(DATA.records || []).length} entries</div>`
      + `${renderValue(CONSTANT, { editable: true, fieldTypes: fieldTypes() })}</div>`;
  }
  if (orphans.length) {
    body += `<div class="study-shared"><div class="study-sub">Uncited sources — ${orphans.length}</div><div class="uncited-list">`
      + orphans.map(({ ev, i }) => `<button type="button" class="ev-cite" data-eid="${i}" data-page="${ev.page || 1}" title="${esc(ev.snippet || "")}">`
        + `p.${ev.page || "?"}${ev.source ? ` · ${esc(ev.source)}` : ""} · ${esc(String(ev.snippet || "").slice(0, 40))}${(ev.snippet || "").length > 40 ? "…" : ""}</button>`).join("")
      + `</div></div>`;
  }
  box.innerHTML = `<summary>📄 Paper</summary><div class="study-body">${body}</div>`;
  panel.appendChild(box);
  wireStudyIdentity(box);
  const pf = box.querySelector(".paper-fields");
  if (pf) {
    wireControls(pf, savePaperPath, true);
    wirePaperTableRows(pf, () => renderPanel());
    wireConfBadges(pf);
    linkPaperCells(pf);
  }
  const shared = box.querySelector(".study-shared .rv-root");
  if (shared && hasConst) wireControls(shared.closest(".study-shared"), saveStudyField, true);   // a constant edit → every entry
  if (VM.legacy) linkValueCells(box, DATA.evidence.map((ev, i) => ({ ev, i })));   // legacy: constant fields share evidence
  box.querySelectorAll(".uncited-list .ev-cite").forEach((b) => {
    b.onclick = () => jumpToEvidence(+b.dataset.page, +b.dataset.eid);
    b.onmouseenter = () => showEvidence(+b.dataset.eid);
    b.onmouseleave = () => hideEvidence(+b.dataset.eid);
  });
}

// one editable paper-identity row (persists to the paper record on blur)
function identRow(label, field, value, isNum) {
  const v = value == null ? "" : String(value);
  return `<div class="rv-row"><div class="rv-key">${esc(label)}</div>`
    + `<div class="rv-val"><span class="rv-editable study-ident${isNum ? " rv-num" : ""}"`
    + ` contenteditable="${CODER || RO ? "false" : "plaintext-only"}" data-field="${esc(field)}">${esc(v)}</span></div></div>`;
}

function wireStudyIdentity(box) {
  if (CODER || RO) return;                                         // the paper's identity is the owner's
  box.querySelectorAll(".study-ident").forEach((cell) => {
    cell.dataset.orig = cell.textContent;
    cell.addEventListener("blur", () => {
      const now = cell.textContent.trim();
      if (now === (cell.dataset.orig || "").trim()) return;
      const field = cell.dataset.field;
      let val = now;
      if (field === "year") val = now === "" ? null : (isNaN(Number(now)) ? now : Number(now));
      else if (field === "authors") val = now ? now.split(";").map((s) => s.trim()).filter(Boolean) : [];
      cell.classList.add("rv-edited");
      api.updatePaper(DATA.document_id, { [field]: val })
        .then((r) => { cell.dataset.orig = cell.textContent; if (r && r.paper) DATA.paper = r.paper; })
        .catch((e) => alert("save failed: " + e.message));
    });
  });
}

// A declared paper-level field edit → paper_metadata.<name> on THIS document (audited): a field's
// value ("inventory_note") or one cell of a paper-level TABLE ("table_inventory[2].page").
//
// As with a record's cell (saveFieldEdit): the page's copy changes AT ONCE and only the edited
// cell travels (`patch`); the server sets it on the metadata as stored, so the saves of different
// cells may cross on the wire and all land. Two edits of the SAME cell go out in order; a row
// added or removed (savePaperRows) waits for every save before it and holds every save after it.
// (Before, a cell save sent the WHOLE table as the page knew it, and the page's copy changed only
// once the server had answered: a cell typed just before "＋ row", or two cells typed one after
// the other, were overwritten by the save that followed — the row came back empty.)
const paperKey = (data) => `paper:${data.document_id}`;      // the paper's saves, in PENDING and LAST beside the records'
function savePaperPath(path, value) {
  const data = DATA;                                         // the paper the edit was made on, whatever is open when the answer comes
  if (!data.paper_metadata) data.paper_metadata = {};
  const was = getByPath(data.paper_metadata, path);
  setByPath(data.paper_metadata, path, value);               // now — later saves and renders see it
  return queueSave(paperKey(data), path, () => api.updatePaper(data.document_id, { patch: [{ field_path: path, value }] }, { keepalive: true }))
    .catch((e) => {
      if (getByPath(data.paper_metadata, path) === value) setByPath(data.paper_metadata, path, was);
      alert("save failed: " + e.message);
    });
}
// A row added to or removed from a paper-level table: the page's copy changes and is redrawn at
// once, then the table travels whole — taken from the page's copy when its turn in the queue
// comes, so it carries every cell edit made before it.
function savePaperRows(name, change, rerender) {
  const data = DATA, key = paperKey(data);
  if (!data.paper_metadata) data.paper_metadata = {};
  const before = Array.isArray(data.paper_metadata[name]) ? data.paper_metadata[name] : [];
  const after = change(before);
  data.paper_metadata[name] = after;
  rerender();
  const first = [...(PENDING.get(key) || [])];
  return track(key, `${key}|*`, Promise.allSettled(first).then(() => api.updatePaper(data.document_id,
    { fields: { [name]: JSON.parse(JSON.stringify(data.paper_metadata[name] || [])) } })))
    .catch((e) => {
      if (data.paper_metadata[name] === after) { data.paper_metadata[name] = before; if (data === DATA) rerender(); }
      alert("save failed: " + e.message);
    });
}
// a row made on the page carries its permanent id from the start (the server keeps an id a row
// arrives with, contract.ensure_row_ids), so the page's copy never has to wait for the answer
function newRowId() {
  const b = new Uint8Array(4); crypto.getRandomValues(b);
  return "n" + [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
}
// ＋ row / ✕ on a paper-level table
function wirePaperTableRows(box, rerender) {
  box.querySelectorAll(".rv-addrow").forEach((b) => (b.onclick = () => {
    const row = { ...JSON.parse(b.dataset.blank || "{}"), _rid: newRowId() };
    return savePaperRows(b.dataset.path, (rows) => [...rows, row], rerender);
  }));
  box.querySelectorAll(".rv-rowdel").forEach((b) => (b.onclick = () => {
    const name = b.dataset.path, i = Number(b.dataset.row);
    const pm = DATA.paper_metadata || {};
    if (!Array.isArray(pm[name]) || !(i in pm[name])) return;
    if (!confirm("Remove this row? The change is logged.")) return;
    return savePaperRows(name, (rows) => rows.filter((_, k) => k !== i), rerender);
  }));
}

// A study-constant edit writes to EVERY record (one call) + syncs in-memory records/CONSTANT.
function saveStudyField(key, value) {
  const orig = Object.fromEntries((DATA.records || []).map((r) => [r.id, r.field_values ? r.field_values[key] : undefined]));
  (DATA.records || []).forEach((r) => { if (r.field_values) r.field_values[key] = value; });
  CONSTANT[key] = value;
  if (CODER)                                                       // a coder's coding: the cell set on each record, one correction each
    return Promise.all((DATA.records || []).map((r) => api.verify(r.id, { status: "corrected", patch: [{ field_path: key, value }],
                                                                           diff: [{ field_path: key, original_value: orig[r.id] ?? null, final_value: value }] })))
      .catch((e) => alert("save failed: " + e.message));
  return api.setDocumentField(DATA.document_id, key, value)
    .catch((e) => alert("save failed: " + e.message));
}

// paper-level cells link to paper_metadata.<field> evidence
function linkPaperCells(box) {
  box.querySelectorAll("[data-path]").forEach((cell) => {
    const p = cell.dataset.path;
    const ids = (DATA.evidence || []).map((ev, i) => ({ ev, i }))
      .filter(({ ev }) => ev.field_path === `paper_metadata.${p}`).map(({ i }) => i);
    const def = (VM.fieldIndex.get(p) || {}).field;
    if (ids.length) {
      cell.classList.add(cell.classList.contains("rv-editable") ? "rv-cited" : "rv-linked");
      cell.addEventListener("mouseenter", () => showEvidence(ids));
      cell.addEventListener("mouseleave", () => hideEvidence(ids));
      cell.addEventListener("click", () => verifyAndJump(cell, { ids, page: DATA.evidence[ids[0]].page, exact: true }));
    } else if (def && def.evidence === "value" && (DATA.paper_metadata || {})[p] != null && cell.classList.contains("rv-editable")) {
      cell.classList.add("rv-uncited");
    }
  });
}

// ── the panel ──────────────────────────────────────────────────────────────────
function docProgress() {
  const recs = [...(DATA.records || []), ...jointRecs()];
  const reviewed = recs.filter((r) => r.verification_status === "verified" || r.verification_status === "flagged").length;
  const flagged = recs.filter((r) => r.verification_status === "flagged").length;
  return { reviewed, total: recs.length, flagged, done: recs.length > 0 && reviewed === recs.length };
}
// "2/12 tables reviewed · 3/6 claims" — a table is reviewed once every column of it has a verdict
function progressText(pr) {
  if (pr.done) return JOINT ? "✓ Paper reviewed" : "✓ Document reviewed";
  const S = sheetSpec(), recs = DATA.records || [];
  let t = `${recs.filter(isReviewed).length}/${recs.length} reviewed`;
  if (S && !VM.legacy) {
    const tables = new Map();
    for (const r of recs) { const k = sheetKey(r, S), g = tables.get(k) || { n: 0, done: 0 }; g.n += 1; if (isReviewed(r)) g.done += 1; tables.set(k, g); }
    const n = tables.size;
    t = `${[...tables.values()].filter((g) => g.done === g.n).length}/${n} table${n === 1 ? "" : "s"} reviewed`;
  }
  if (JOINT) { const cs = jointRecs(); t += ` · ${cs.filter(isReviewed).length}/${cs.length} claim${cs.length === 1 ? "" : "s"}`; }
  return t + (pr.flagged ? ` · ${pr.flagged} flagged` : "");
}

function renderPanel() {
  computeConstant();
  setStageControl(stagesOpen());
  applyPanelWidth();
  const panel = $("#panelbody");
  const pr = docProgress();
  const label = (DATA.field_defs && DATA.field_defs.label) || DATA.schema_id || "—";
  const triage = (DATA.records || []).length > 1
    ? `<select class="triage" id="triage" title="order of the entries">`
      + [["order", "document order"], ["low_conf", "needs attention first"], ["unverified", "unverified first"], ["flagged", "flagged first"],
         ...((DATA.findings || []).length ? [["checks", "check findings first"]] : []),
         ...(hasChain() ? [["contested", "contested first"]] : [])]
        .map(([v, t]) => `<option value="${v}"${TRIAGE === v ? " selected" : ""}>${t}</option>`).join("") + `</select>` : "";
  panel.innerHTML = `<div class="panelhead"><span><span class="progress${pr.done ? " done" : ""}" title="${esc(label)}">`
    + `${esc(progressText(pr))}</span>`
    + ` <code title="${esc(DATA.schema_id || "")}">${esc(label)}</code>`
    // the preset file has moved to another contract since this paper was imported: say so
    + (DATA.field_defs && DATA.field_defs.live_schema_id && DATA.schema_id && DATA.field_defs.live_schema_id !== DATA.schema_id
        ? ` <span class="muted schema-live" title="this paper was imported under ${esc(DATA.schema_id)}; the preset file is now ${esc(DATA.field_defs.live_schema_id)} — another contract, so its fields and layout do not reach this paper until it is imported again">preset file now ${esc(DATA.field_defs.live_label || DATA.field_defs.live_schema_id)}</span>` : "")
    + ` ${triage}</span>`
    + codingHead()
    + `<span class="dlbtns">`
    // a staged preset keeps its head short: no view toggles, no grid, no ＋ entry (the stage adds), no CSV
    + (reviewSpec() && !GRID && !RAW && !stagesSpec() ? `<button class="btn btn-ghost" id="chaintoggle" title="${CHAIN_OFF ? reviewToggleTitle() : "every field, editable"}">${CHAIN_OFF ? reviewToggleLabel() : "▤ Fields"}</button>` : "")
    + (stagesSpec() ? "" : `<button class="btn btn-ghost" id="gridtoggle" title="spreadsheet view of all records">${GRID ? "▤ Cards" : "▦ Grid"}</button>`)
    + (taskMode() ? "" : `<button class="btn btn-ghost" id="rawtoggle">${RAW ? "◫ Rendered" : "{ } Raw"}</button>`)
    + `<span class="jobwait" id="jobwait" hidden><span class="spin"></span> <span id="jobwait-txt">Extracting…</span></span>`
    + (PROJECT   // already a dataset: nothing to save, so this simply opens its overview (audit report, dashboards, export, publishing)
        ? `<a class="btn btn-ghost" id="dlsave" href="/dataset?id=${encodeURIComponent(PROJECT)}" title="the dataset overview: audit report, dashboards, export, publishing — and finalising">Open dataset ↗</a>`
        : `<button class="btn btn-primary" id="dlsave" title="keep these papers as a dataset in your workspace; you can carry on reviewing afterwards">💾 Save</button>`)
    // every download behind one button: this paper, and the whole dataset from here, so a coder never has to leave the review to take the work away
    + `<details class="addmenu addmenu-end" id="dlmenu"><summary class="btn btn-ghost" title="this paper, or every paper of the dataset, as a file">⬇ Download ▾</summary>`
      + `<div class="addmenu-pop"><a href="#" id="dljson">This paper · JSON</a>`
      + (stagesSpec() ? "" : `<a href="#" id="dlcsv">This paper · CSV</a>`)
      + (PROJECT && !PROJECT_MEMBERS ? `<div id="dsdl"><a href="#" data-dl="json-all">All papers · JSON</a><a href="#" data-dl="csv-all">All papers · CSV</a>`
        + `<a href="#" data-dl="json-reviewed">Reviewed records only · JSON</a><a href="#" data-dl="csv-reviewed">Reviewed records only · CSV</a></div>` : "")
      + `</div></details>`
    + (stagesSpec() || CODER ? "" : `<button class="btn btn-ghost" id="addfinding" title="add a manual ${esc(VM.entries.label.toLowerCase())}">＋ ${esc(VM.entries.label)}</button>`)
    + (CODER ? "" : `<button class="btn btn-ghost" id="deldoc" title="delete this document + its PDF/pages">🗑</button>`) + `</span></div>`
    + readerBanner();
  if (RAW) {                            // Raw: ONE consolidated response, not a block per entry
    const raw = {
      paper_metadata: DATA.paper_metadata || DATA.paper || null,
      [VM.entries.key]: (DATA.records || []).map((r) => ({ ...stripRowIds(r.field_values), ...(Object.keys(r.confidence || {}).length ? { confidence: r.confidence } : {}) })),
      evidence: DATA.evidence || [],
    };
    const box = document.createElement("div");
    box.className = "record";
    box.innerHTML = `<div class="rectitle">stored extraction <span class="muted" style="font-weight:400">(rebuilt from the stored records and evidence)</span>`
      + `<button class="btn btn-ghost" id="dlrawresp" title="the model's verbatim response, exactly as stored at extraction time">⬇ model response</button></div>`
      + `<pre class="rawjson">${esc(JSON.stringify(raw, null, 2))}</pre>`;
    panel.appendChild(box);
    $("#dlrawresp").onclick = async (e) => {
      const b = e.currentTarget;
      const t = await api.rawResponse(DATA.document_id);
      if (t == null) { b.textContent = "no stored response (extracted before responses were kept)"; b.disabled = true; return; }
      download(`${baseName()}-model-response.txt`, t, "text/plain");
    };
    wirePanelHead();
    return;
  }
  // the staged layout draws a paper with no entries too: a blind coding starts from the evidence
  if (stagesSpec() && !CHAIN_OFF && !GRID) { renderStagesPanel(panel, stagesSpec()); wirePanelHead(); renderDocTabs(); return; }
  if (!DATA.records.length) {           // 0-record doc: clear empty state + hand-entry button
    renderPaperPanel(panel);            // paper info above the empty state
    const box = document.createElement("div");
    box.className = "empty-records";
    const confirmed = DATA._sentinel && DATA._sentinel.verification_status === "verified";
    const screened = DATA._screened
      ? `<p class="muted" style="padding:0 2px 8px">✓ Recorded in the dataset as <b>screened — no applicable records</b>.</p>` : "";
    // For a screened paper the reviewer can CONFIRM there are genuinely no entries (verify
    // the sentinel) — distinct from the AI just not finding any.
    const confirmBtn = DATA._sentinel
      ? (confirmed
          ? `<span class="status verified" id="noconfirm" title="a reviewer confirmed this paper has no applicable records">✓ Confirmed — no records</span>`
          : `<button class="btn btn-ghost" id="noconfirm">✓ Confirm — no records here</button>`)
      : "";
    box.innerHTML = screened
      + `<p class="muted" style="padding:8px 2px 12px">No ${esc(VM.entries.label.toLowerCase())} records were extracted from this document — nothing matched the `
      + `<code>${esc(label)}</code> preset (this paper may not contain the kind of data it targets). `
      + `You can still enter the data by hand, or re-process with a different preset.</p>`
      + `<div class="empty-actions"><button class="btn btn-primary" id="empty-add">＋ Add a ${esc(VM.entries.label.toLowerCase())} manually</button>`
      + confirmBtn + `</div>`;
    panel.appendChild(box);
    if (JOINT && looseClaims().length) renderLooseClaims(panel);     // a paper with no tables still has its claims to review
    wirePanelHead();
    const ea = $("#empty-add"); if (ea) ea.onclick = doAddFinding;   // seed a blank editable entry
    const nc = $("#noconfirm");
    if (nc && DATA._sentinel && !confirmed) nc.onclick = () => confirmNoRecords(nc);
    return;
  }
  if (GRID) { renderPaperPanel(panel); renderGridInto(panel); wirePanelHead(); return; }
  if (chainSpec() && !CHAIN_OFF) { renderChainPanel(panel, chainSpec()); wirePanelHead(); renderDocTabs(); return; }
  if (evidenceSpec() && !CHAIN_OFF) { renderEvidencePanel(panel, evidenceSpec()); wirePanelHead(); renderDocTabs(); return; }
  const recs = DATA.records;
  if (recs.length > 1) {                // many entries (e.g. one per table) → view one at a time
    const paperTab = paperPanelHasContent();
    if (PANEL_SEL === null) PANEL_SEL = TRIAGE === "order" && paperTab ? "paper" : orderedEntries(VM, EV, recs, TRIAGE, DATA.issues, DATA.findings)[0].i;
    if (PANEL_SEL === "paper" && !paperTab) PANEL_SEL = orderedEntries(VM, EV, recs, TRIAGE, DATA.issues, DATA.findings)[0].i;
    renderEntryNav(panel, recs);
    if (PANEL_SEL === "claims" && JOINT) { renderLooseClaims(panel); setContextEvidence(null); }
    else if (PANEL_SEL === "paper" || !recs[PANEL_SEL]) { renderPaperPanel(panel); setContextEvidence(null); }
    else { renderEntryCard(panel, recs[PANEL_SEL]); setContextEvidence(EV.byRecord.get(recs[PANEL_SEL].id) || []); }
  } else {
    renderPaperPanel(panel);
    recs.forEach((rec) => renderEntryCard(panel, rec));
    if (JOINT && looseClaims().length) renderLooseClaims(panel);
    setContextEvidence(EV.byRecord.get(recs[0].id) || []);
  }
  // the coder's own marks on this paper, with "flag <entry> with this" for the open entry
  if ((DATA.pages || []).length || (DATA.highlights || []).length) {
    const marks = document.createElement("div"); marks.className = "stg-marks marks-panel";
    marks.innerHTML = marksBlockHtml(); wireMarksBlock(marks); panel.appendChild(marks);
  }
  wirePanelHead();
  renderDocTabs();                       // the sidebar's sub-list follows the selection / statuses
}

// A sub-navigation above the entries: "Paper" + one entry per record, titled by the
// preset's template, in triage order, each with its review status and worst confidence.
function renderEntryNav(panel, recs) {
  const nav = document.createElement("div");
  nav.className = "rnav";
  const ordered = orderedEntries(VM, EV, recs, TRIAGE, DATA.issues, DATA.findings);
  const groups = sheetGroups(ordered);
  nav.innerHTML = (paperPanelHasContent()
      ? `<button class="rnav-tab${PANEL_SEL === "paper" ? " active" : ""}" data-sel="paper">📄 Paper</button>` : "")
    + (groups ? groups.map((g) => {
      const nc = JOINT ? claimsForTable(g.items.map(({ rec }) => rec)).length : 0;
      return `<button class="rnav-tab rnav-group${g.active ? " active" : ""}" data-sel="${g.open}" title="${esc(`${g.label} · ${g.done} of ${g.n} column${g.n === 1 ? "" : "s"} verified${g.needs ? ` · ${g.needs} to check` : ""}${nc ? ` · ${nc} claim${nc === 1 ? "" : "s"} cite it` : ""}`)}">`
        + `${esc(g.label)}<span class="dt-n">${g.done}/${g.n}</span><span class="st-dot ${esc(g.status)}"></span>`
        + (g.worst ? renderConfDot(g.worst, VM.levels, `lowest confidence: ${g.worst}`) : "")
        + (g.needs && g.status !== "verified" ? `<span class="needs">${g.needs}</span>` : "")
        + (nc ? `<span class="jc-n">${nc} claim${nc === 1 ? "" : "s"}</span>` : "") + `</button>`;
    }).join("")
      + (JOINT && looseClaims().length ? `<button class="rnav-tab${PANEL_SEL === "claims" ? " active" : ""}" data-sel="claims" title="claims of this paper whose results cite no table of it (a figure, the text)">`
        + `Claims without a table<span class="dt-n">${looseClaims().filter(isReviewed).length}/${looseClaims().length}</span></button>` : "")
    : ordered.map(({ rec, i }) => {
      const worst = worstLevel(VM, { ...(rec.confidence || {}), ...Object.assign({}, ...Object.values(rec.child_confidence || {})) });
      const needs = entryNeeds(VM, EV, rec, DATA.issues, DATA.findings);
      return `<button class="rnav-tab${PANEL_SEL === i ? " active" : ""}" data-sel="${i}" title="${esc(rec.verification_status)}${needs ? ` · ${needs} to check` : ""}">`
        + `${esc(entryTitle(VM, rec, i))}<span class="st-dot ${esc(rec.verification_status)}"></span>`
        + (worst ? renderConfDot(worst, VM.levels, `lowest confidence: ${worst}`) : "")
        + (needs && rec.verification_status !== "verified" ? `<span class="needs">${needs}</span>` : "") + `</button>`;
    }).join(""));
  panel.appendChild(nav);
  nav.querySelectorAll(".rnav-tab").forEach((b) => (b.onclick = () => selectEntry(selOf(b.dataset.sel))));
}
function selOf(v) { return v === "paper" || v === "claims" ? v : +v; }

function selectEntry(sel) {
  PANEL_SEL = sel;
  renderPanel();
  const rec = typeof sel === "number" ? (DATA.records || [])[sel] : null;
  // a single-entry paper shows paper + card together: scroll to the part that was picked
  const target = rec ? document.querySelector(`.record[data-rid="${rec.id}"]`) : document.querySelector("#panel .study-block");
  if (target && target.scrollIntoView) target.scrollIntoView({ block: "start", behavior: "smooth" });
  if (rec) jumpToEntry(rec);
}

// Selecting an entry jumps to it in the PDF: its own identifying citation (field "key[i]")
// when the model gave one, else its first evidence.
function jumpToEntry(rec) {
  const ids = EV.entryCites.get(rec.id) || EV.byRecord.get(rec.id) || [];
  if (!ids.length) return;
  jumpToEvidence(DATA.evidence[ids[0]].page, ids[0]);
}

// an entry's card — or, with a declared sheet, the card of the table the entry is a column of
function renderEntryCard(panel, rec) {
  if (sheetSpec() && !VM.legacy) renderTableCard(panel, rec);
  else renderRecordCard(panel, rec);
}

function renderRecordCard(panel, rec) {
  const card = document.createElement("div");
  card.className = "record"; card.dataset.rid = rec.id;
  const worst = worstLevel(VM, { ...(rec.confidence || {}), ...Object.assign({}, ...Object.values(rec.child_confidence || {})) });
  const myIssues = recIssues(rec);
  const ch = rec.chain || null;
  const nCont = ch ? Object.values(ch.candidates || {}).filter((c) => Array.isArray(c) && c.length > 1).length : 0;
  const chainSum = ch && ch.support && ch.support.k
    ? `<span class="chain-sum ${supportClass(ch.support)}" title="how many of the pipeline's runs produced this ${esc(VM.entries.label.toLowerCase())}">${ch.support.n} of ${ch.support.k} runs${nCont ? ` · ${nCont} field${nCont === 1 ? "" : "s"} contested` : ""}</span>`
      + (ch.flags || []).filter((f) => !/^contested:/.test(f)).map((f) => `<span class="chain-flag" title="flagged by the pipeline">${esc(f)}</span>`).join("")
    : "";
  card.innerHTML =
    `<div class="rectitle">${esc(entryTitle(VM, rec, rec.entry_index))}`
    + `<span class="status ${rec.verification_status}">${rec.verification_status}</span>`
    + codingChips(rec)
    + (worst ? renderConfDot(worst, VM.levels, `lowest confidence: ${worst}`) : "")
    + chainSum
    + (ch && (ch.trace || (ch.runs || []).length) ? `<button class="histbtn tracebtn" title="where every value comes from: the run and the quote">⛓ trace</button>` : "")
    + `<button class="histbtn" title="change history">↻ history</button>`
    + `<button class="recdel" title="delete this ${esc(VM.entries.label.toLowerCase())}">🗑</button></div>`
    + roBanner()
    + citedByHtml(rec)
    + (myIssues.length ? `<div class="issue-note" title="${esc(myIssues.map((i) => `${i.path}: ${i.message}`).join("\n"))}">⚠ ${myIssues.length} structural issue${myIssues.length === 1 ? "" : "s"} in the model output — hover for details</div>` : "")
    + checkNoteHtml(rec)
    + (VM.legacy ? renderLegacyConf(rec) + renderLegacyBody(rec) : renderEntryBody(rec))
    // the verdict comes last: a coder reaches it after every field, not before
    + `<div class="verify verify-foot"><span class="verify-lead muted">Checked every field?</span>`
    + `<button class="vbtn ok${rec.verification_status === "verified" ? " on" : ""}" data-status="verified" title="every field checked and right — click again to withdraw">✓ verify</button>`
    + `<button class="vbtn flag${rec.verification_status === "flagged" ? " on" : ""}" data-status="flagged" title="something here needs a second look — click again to unflag">⚑ flag</button></div>`
    + markChipsHtml(rec)
    + `<div class="histbody" hidden></div><div class="tracebody" hidden></div>`;
  wireCard(card, rec);
  panel.appendChild(card);
}

// ── a public dataset's paper, for a reader who brings its PDF ─────────────────────────────────
// Metalens shows no page of a paper to the public. A reader who has the PDF adds it here: the
// server makes a copy of the paper's published records for them alone, with the pages rendered
// and every quotation located (POST /api/documents/{id}/with-pdf), and the screen opens it.
function mountOwnPdf(docId) {
  const pane = $("#pages"); if (!pane) return;
  const paper = DATA.paper || {};
  const doi = paper.doi ? String(paper.doi).replace(/^https?:\/\/(dx\.)?doi\.org\//i, "") : "";
  pane.innerHTML = `<div class="ownpdf" id="ownpdf">
      <h3>See the source in the paper</h3>
      <p>Each value comes with the passage it was read from. Metalens does not publish the papers themselves, so there are no pages to show here.</p>
      <p><b>Have this paper’s PDF?</b> Add it and the pages open here, with every quoted passage highlighted where it stands.</p>
      ${paper.title ? `<p class="ownpdf-paper">${esc(paper.title)}${doi ? ` · <a href="https://doi.org/${esc(doi)}" target="_blank" rel="noopener">doi.org/${esc(doi)} ↗</a>` : ""}</p>` : ""}
      ${DATA.public_view.own_copy ? `<p class="ownpdf-again">You added this paper’s PDF before: <a class="btn btn-primary" id="ownpdf-open" href="/workspace?doc=${encodeURIComponent(DATA.public_view.own_copy)}">Open your view</a></p>` : ""}
      <label class="ownpdf-legal"><input type="checkbox" id="ownpdf-legal"/><span>I confirm that I have lawful access to this PDF and may store it here. No manuscripts under peer review or confidential documents. <a href="/faq#legal" target="_blank">Why?</a></span></label>
      <label class="btn ${DATA.public_view.own_copy ? "btn-ghost" : "btn-primary"} ownpdf-pick"><input type="file" id="ownpdf-file" accept="application/pdf,.pdf" hidden/>${DATA.public_view.own_copy ? "Choose another PDF" : "Choose the PDF"}</label>
      <span class="muted ownpdf-or">or drop it here</span>
      <p class="muted" id="ownpdf-msg"></p>
      <p class="muted ownpdf-fine">The PDF is used for your own view only: it is not added to the dataset and nobody else sees it${ACCOUNT ? "" : `. Logged out, it is deleted after you leave (see the <a href="/faq">FAQ</a>)`}. You can look, not edit.</p>
    </div>`;
  const box = $("#ownpdf"), msg = $("#ownpdf-msg"), input = $("#ownpdf-file"), legal = $("#ownpdf-legal");
  // lawful access is confirmed before any upload, as on the extract and import pages (one answer per browser session)
  try { legal.checked = sessionStorage.getItem("metalens_legal_ok") === "1"; } catch { /* no storage */ }
  legal.onchange = () => {
    try { if (legal.checked) sessionStorage.setItem("metalens_legal_ok", "1"); else sessionStorage.removeItem("metalens_legal_ok"); } catch { /* */ }
    if (legal.checked && /lawful access/.test(msg.textContent)) msg.textContent = "";
  };
  const send = async (file) => {
    if (!file) return;
    if (!legal.checked) { msg.textContent = "Please confirm lawful access to the PDF first."; input.value = ""; return; }
    if (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") { msg.textContent = "That file is not a PDF."; return; }
    box.classList.add("busy"); input.disabled = true;
    msg.textContent = "Reading the PDF and finding the quoted passages in it… a long paper takes up to a minute.";
    try {
      const fd = new FormData(); fd.append("pdf", file, file.name);
      const r = await api.documentWithPdf(docId, fd);
      const made = r.queued ? await api.waitJob(r.job_id, { every: 1500, tries: 400 }) : r;
      if (!made || !made.document_id) throw new Error("no document came back");
      location.href = `/workspace?doc=${encodeURIComponent(made.document_id)}`;
    } catch (e) {
      box.classList.remove("busy"); input.disabled = false; input.value = "";
      msg.textContent = `That did not work: ${e.message}`;
    }
  };
  input.onchange = () => send(input.files[0]);
  box.ondragover = (e) => { e.preventDefault(); box.classList.add("over"); };
  box.ondragleave = () => box.classList.remove("over");
  box.ondrop = (e) => { e.preventDefault(); box.classList.remove("over"); if (!box.classList.contains("busy")) send(e.dataTransfer.files[0]); };
}

// ── coders (paperlens/coders.py): a coder's own coding; the owner's view of every coding ──
// Who is coding: a coder is told whose coding the screen holds; the owner picks one coder's
// coding to look at (read-only) or the record as stored.
function codingHead() {
  if (DATA.coding && !DATA.coding.read_only) return `<span class="coding-head" title="your verdicts and edits are your own coding; the owner sees every coder's, no coder sees another's">coding as <b>${esc(DATA.coding.label)}</b></span>`;
  const cs = (DATA.codings && DATA.codings.coders) || [];
  if (!cs.length && !VIEW_AS) return "";
  return `<span class="coding-head">view <select id="viewas" title="the record as stored, or one coder's coding (read-only)"><option value="">as stored</option>`
    + cs.map((c) => `<option value="${esc(c.user_id)}"${VIEW_AS === c.user_id ? " selected" : ""}>${esc(c.label)}${c.email ? ` · ${esc(c.email)}` : ""}</option>`).join("") + `</select></span>`;
}
// the owner's chips: one per coder who touched this record — their verdict, whether they changed a value, their note on hover
function codingChips(rec) {
  const cs = DATA.codings && DATA.codings.records && DATA.codings.records[rec.id];
  if (!cs || !cs.length) return "";
  return cs.map((c) => `<span class="status ${esc(c.status)} coding-chip" title="${esc(`${c.coder}: ${c.status}${c.changed ? " · changed a value" : ""}${c.note ? "\n" + c.note : ""}`)}">${esc(c.coder)} ${c.status === "verified" ? "✓" : c.status === "flagged" ? "⚑" : "·"}${c.changed ? "✎" : ""}</span>`).join("");
}
// A reader's document says what it is under the panel's head, whatever the layout.
function readerBanner() {
  if (DATA.public_view) {
    return `<div class="ro-banner reader-banner">A paper of the public dataset <a href="/dataset?id=${encodeURIComponent(DATA.public_view.dataset_id)}">${esc(DATA.public_view.dataset_title || "this dataset")} ↗</a> — read-only. Its owner and coders review and edit it.</div>`;
  }
  if (DATA.view_of) {
    const n = (DATA.evidence || []).length, found = (DATA.evidence || []).filter((e) => (e.rect || []).length).length;
    const few = n > 0 && found < n / 2;                     // most passages missing: another paper's PDF, or another version of this one
    return `<div class="ro-banner reader-banner">Your own view of this paper, with the PDF you added — read-only. ${found} of ${n} quoted passage${n === 1 ? "" : "s"} found in it.`
      + (few ? ` <b>That is few: this PDF is probably another paper, or another version of this one.</b> Delete this view (the bin above) to add another PDF.` : "")
      + (DATA.view_of.dataset_id ? ` <a href="/dataset?id=${encodeURIComponent(DATA.view_of.dataset_id)}">${esc(DATA.view_of.dataset_title || "the dataset")} ↗</a>` : "") + `</div>`;
  }
  return "";
}
// Every field control of a reader's document is switched off as the panel is drawn — whatever
// layout drew it — and stays off through redraws: reading is all there is to do here. The
// controls that move through the paper (stage tabs, next and previous, the order of the
// entries, raw view, the downloads) stay as they are.
function lockForReader(root) {
  if (!READER || !root) return;
  root.querySelectorAll("input:not([type=search]):not([type=file]), select:not(#triage), textarea").forEach((el) => { if (!el.disabled) el.disabled = true; });
  root.querySelectorAll("[contenteditable]:not([contenteditable=false])").forEach((el) => el.setAttribute("contenteditable", "false"));
}
function mountReaderLock() {
  for (const sel of ["#panel", "#evpane"]) {
    const root = $(sel); if (!root) continue;
    new MutationObserver(() => lockForReader(root)).observe(root, { childList: true, subtree: true });
  }
}
function roBanner() {
  if (!RO || READER) return "";
  if (DATA.coding && DATA.coding.read_only) {
    const u = new URL(location.href); u.searchParams.delete("coder");
    return `<div class="ro-banner">${esc(DATA.coding.label)}'s coding — read-only. <a href="${esc(u.pathname + u.search)}">the record as stored ↗</a></div>`;
  }
  return `<div class="ro-banner">Run ${(DATA.pass_index ?? 0) + 1} of a pipeline — read-only. `
    + (DATA.pages_document_id && DATA.pages_document_id !== DATA.document_id
        ? `<a href="/workspace?doc=${encodeURIComponent(DATA.pages_document_id)}">the reviewed document ↗</a>` : "") + `</div>`;
}

function hasChain() { return (DATA.records || []).some((r) => r.chain && r.chain.support); }
function recIssues(rec) {
  return (DATA.issues || []).filter((i) => typeof i.path === "string" && i.path.startsWith(`${VM.entries.key}[${rec.entry_index}]`)
    && i.code !== "uncited_value" && i.code !== "uncited_row" && i.code !== "missing_confidence");
}

// green / yellow / red for how many runs stand behind an entry
function supportClass(sup) {
  if (!sup || !sup.k) return "";
  return sup.n >= sup.k ? "s-all" : 2 * sup.n > sup.k ? "s-majority" : "s-minority";
}

// Where every value of a pipelined entry comes from: the follow-up's reference, the run it
// names, the quote behind it. Hop chips open the run (read-only, at that entry).
function toggleTrace(card, rec) {
  const body = card.querySelector(".tracebody");
  if (!body) return;
  if (!body.hidden) { body.hidden = true; return; }
  body.hidden = false;
  const ch = rec.chain || {};
  const rows = [];
  const runLink = (r, label) => r && r.document_id
    ? `<a class="trace-hop" href="/workspace?doc=${encodeURIComponent(r.document_id)}" title="open this run (read-only)">${esc(label)}</a>`
    : `<span class="trace-hop">${esc(label)}</span>`;
  const byLabel = Object.fromEntries((ch.runs || []).map((r) => [r.label, r]));
  for (const t of ch.trace || []) {
    const src = t.source || {};
    const field = String(t.field || "").replace(/^[^.]*\[\d+\]\.?/, "") || VM.entries.label.toLowerCase();
    rows.push(`<div class="trace-row"><b>${esc(field)}</b> ← ${t.ref ? `<code>${esc(t.ref)}</code>` : "<i>same identity</i>"}`
      + ` ← ${runLink(byLabel[src.label] || src, src.label || "?")}`
      + (t.kind ? ` <span class="muted">(${esc(t.kind)}${t.n_quotes != null ? `, ${t.n_quotes} quote${t.n_quotes === 1 ? "" : "s"}` : ""}${(t.pages || []).length ? `, p.${t.pages.join(", ")}` : ""})</span>` : "") + `</div>`);
  }
  if (!rows.length) {
    for (const r of ch.runs || []) rows.push(`<div class="trace-row">${runLink(r, r.label)} <span class="muted">has this ${esc(VM.entries.label.toLowerCase())}${r.entry_index != null ? ` as #${r.entry_index + 1}` : ""}</span></div>`);
  }
  body.innerHTML = rows.length ? rows.join("") : '<span class="muted">no trace recorded</span>';
}

// Each run's version of this entry, side by side: identity fields, then the fields the runs
// disagreed on (highlighted), with links to the run itself and its verbatim model response.
async function loadRuns(host, rec) {
  host.dataset.loaded = "1";
  host.innerHTML = '<span class="muted">loading…</span>';
  try {
    if (!CHAIN_RUNS) CHAIN_RUNS = await api.documentChain(DATA.document_id);
  } catch (e) { host.innerHTML = `<span class="muted">${esc(e.message)}</span>`; return; }
  const ch = rec.chain || {};
  const contested = Object.keys(ch.candidates || {});
  const identity = ((DATA.chain || {}).identity) || [];
  const cols = [...new Set([...identity, ...contested])].filter((n) => VM.fieldIndex.has(n));
  const rows = (ch.runs || []).map((r) => {
    const run = (CHAIN_RUNS.runs || []).find((x) => x.document_id === r.document_id) || {};
    const entry = (run.records || []).find((x) => x.entry_index === r.entry_index) || null;
    const cells = cols.map((n) => {
      const v = entry ? entry.field_values[n] : undefined;
      const differs = contested.includes(n) && v !== undefined && JSON.stringify(v) !== JSON.stringify((rec.field_values || {})[n]);
      return `<td class="${differs ? "differs" : ""}">${v === undefined || v === null ? "—" : esc(typeof v === "object" ? JSON.stringify(v) : String(v))}</td>`;
    }).join("");
    return `<tr><td><b>${esc(r.label)}</b>${run.model ? `<br><span class="muted">${esc(run.model)}</span>` : ""}</td>${cells}`
      + `<td><a href="/workspace?doc=${encodeURIComponent(r.document_id)}${entry ? `&rec=${encodeURIComponent(entry.id)}` : ""}" title="open the run (read-only)">open ↗</a>`
      + ` · <a href="/api/documents/${encodeURIComponent(r.document_id)}/raw" target="_blank" rel="noopener" title="the run's verbatim model response">response</a></td></tr>`;
  });
  host.innerHTML = `<table><tr><th>run</th>${cols.map((n) => `<th>${esc((VM.fieldIndex.get(n).field || {}).label || formatKey(n))}</th>`).join("")}<th></th></tr>${rows.join("")}</table>`
    + (ch.support && ch.support.k && ch.support.n < ch.support.k ? `<p class="muted" style="font-size:12px">${ch.support.k - ch.support.n} run${ch.support.k - ch.support.n === 1 ? "" : "s"} did not produce this ${esc(VM.entries.label.toLowerCase())}.</p>` : "");
}

// Legacy documents: whatever ratings the old per-sample block carried, as badges.
function renderLegacyConf(rec) {
  const entries = Object.entries(rec.confidence || {});
  if (!entries.length) return "";
  return `<div class="group-head">${entries.map(([gid, r]) => renderConfBadge(gid, VM.groups[gid] || { label: formatKey(gid) }, r, VM.levels)).join("")}</div>`;
}

// display.inline_evidence: under a field, the note of its confidence group (once per group) and the
// quotes that cite it exactly — each with its source label ("supporting", "questioning", a table…)
// and page, a button that jumps to the highlight — so a call is judged next to the model's reading.
function inlineEvidence(rec, f, shown) {
  let note = "";
  const gid = f.confidence;
  if (gid && !shown.has(gid)) {
    shown.add(gid);
    const r = (rec.confidence || {})[gid];
    if (r && (r.level || r.notes))
      note = `<div class="rv-inote">${r.level ? `${renderConfDot(r.level, VM.levels, r.level)} <b>${esc(String(r.level))}</b>` : ""}${r.notes ? `${r.level ? " · " : ""}${esc(r.notes)}` : ""}</div>`;
  }
  const ids = EV.exact.get(`${rec.id}|${f.name}`) || [];
  const quotes = ids.map((i) => {
    const ev = DATA.evidence[i] || {};
    const src = String(ev.source || "quote");
    return `<li><button type="button" class="ev-cite rv-iq" data-eids="${i}" data-page="${ev.page || 1}" title="show in the PDF">`
      + `<span class="rv-stance" data-src="${esc(src.toLowerCase())}">${esc(src)}</span> p. ${ev.page || "?"}</button> <span class="rv-qt">“${esc(ev.snippet || "")}”</span></li>`;
  }).join("");
  return note || quotes ? `<div class="rv-inline">${note}${quotes ? `<ul class="rv-iquotes">${quotes}</ul>` : ""}</div>` : "";
}

// The declared layout: tabs → (group badges → fields → sub-entries) per tab, an "Other"
// tab for anything undeclared the model returned. Every declared field appears, a missing
// one visibly so. `skip` leaves fields out (a table card draws the sheet itself); `extrasInto`
// puts the undeclared under the last tab instead of a tab of their own.
function renderEntryBody(rec, { skip = null, extrasInto = false } = {}) {
  const crit = criteriaSpec();
  if (crit) return renderCriteriaBody(rec, crit);
  const fv = rec.field_values || {};
  const eopts = { editable: !RO, candidates: (rec.chain || {}).candidates || null };
  const vtabs = skip ? VM.tabs.map((t) => ({ ...t, fields: t.fields.filter((n) => !skip.has(n)) })).filter((t) => t.fields.length) : VM.tabs;
  const tabs = vtabs.map((t) => {
    const defs = t.fields.map((n) => VM.fieldIndex.get(n)).filter((x) => x && x.scope === "entry").map((x) => x.field);
    const children = t.fields.map((n) => VM.fieldIndex.get(n)).filter((x) => x && x.scope === "child_key").map((x) => x.child);
    // child-scope groups are rated per sub-entry and shown on each card, not on the tab
    const badges = (t.groups || []).filter((gid) => (VM.groups[gid] || {}).scope !== "child")
      .map((gid) => renderConfBadge(gid, VM.groups[gid], (rec.confidence || {})[gid], VM.levels)).join("");
    let html = badges && !VM.inlineEvidence ? `<div class="group-head">${badges}</div>` : "";
    if (defs.length && VM.inlineEvidence) {             // each field, then its note and its quotes
      const shown = new Set();
      html += `<div class="rv-root">${defs.map((f) => renderFields([f], fv, "", eopts) + inlineEvidence(rec, f, shown)).join("")}</div>`;
    } else if (defs.length) {
      // display.sheet: the declared table field drawn as the printed table (the other fields of the
      // tab above it); the generic typed table one click away, for the columns the sheet folds into tooltips
      const S = sheetSpec(), sdef = S ? defs.find((f) => f.name === S.field) : null;
      if (sdef && !SHEET_LIST) html += `<div class="rv-root">${renderFields(defs.filter((f) => f !== sdef), fv, "", eopts)}</div>${renderSheet(rec, sdef)}`;
      else html += `<div class="rv-root">${renderFields(defs, fv, "", eopts)}</div>${sdef ? sheetToggle(true) : ""}`;
    }
    for (const ch of children) {
      const cites = EV.tableCites.get(`${rec.id}|${ch.key}`);
      html += `<div class="rv-row rv-row-block rv-decl" data-field="${esc(ch.key)}"><div class="rv-key" data-path="${esc(ch.key)}" title="${esc(ch.help || "")}">`
        + `${esc(ch.label || formatKey(ch.key))}${Array.isArray(fv[ch.key]) ? ` <span class="muted">(${fv[ch.key].length})</span>` : ""}`
        + (cites ? ` <button type="button" class="ev-cite" data-eids="${cites.join(",")}" data-page="${DATA.evidence[cites[0]].page || 1}">p.${DATA.evidence[cites[0]].page || "?"}</button>` : "")
        + `</div><div class="rv-val rv-nested">${renderChild(ch, fv[ch.key], eopts)}</div></div>`;
    }
    return { t, html };
  });
  const other = undeclared(VM, "entry", fv);
  if (other.length) {
    const extra = {}; other.forEach((k) => (extra[k] = fv[k]));
    const html = `<p class="muted" style="font-size:12px;margin:0 0 6px">Returned by the model but not declared by the preset.</p>${renderValue(extra, eopts)}`;
    if (extrasInto && tabs.length) tabs[tabs.length - 1].html += `<div class="rv-extra">${html}</div>`;
    else tabs.push({ t: { id: "_extra", label: "Other" }, html });
  }
  // a pipeline: each run's version of this entry, loaded when the tab is opened
  const runs = (rec.chain || {}).runs || [];
  if (runs.length && runs[0].document_id) {
    tabs.push({ t: { id: "_runs", label: `Runs (${runs.length}${rec.chain.support && rec.chain.support.k ? `/${rec.chain.support.k}` : ""})` },
                html: `<div class="runsbody" data-rid="${esc(rec.id)}"><span class="muted">open the tab to load the runs…</span></div>` });
  }
  if (!tabs.length) return "";
  if (tabs.length === 1) return `<div class="subpanels"><div class="subpanel" data-vi="0">${tabs[0].html}</div></div>`;
  const strip = tabs.map(({ t }, i) => {
    const worst = worstLevel(VM, Object.fromEntries((t.groups || []).map((g) => [g, (rec.confidence || {})[g]]).filter(([, v]) => v)));
    return `<button class="subtab${i === 0 ? " active" : ""}" data-vi="${i}">${esc(t.label)}${worst && isLow(VM, worst) ? renderConfDot(worst, VM.levels, "low confidence here") : ""}</button>`;
  }).join("");
  const panels = tabs.map(({ html }, i) => `<div class="subpanel${i === 0 ? "" : " hidden"}" data-vi="${i}">${html}</div>`).join("");
  return `<div class="subtabs">${strip}</div><div class="subpanels">${panels}</div>`;
}

// ── display.sheet: a table field as the printed table ──────────────────────────
// One row per printed row, one column per entry of the same table (the entries whose `group`
// fields agree: the table number), the cell's printed text in each; with `panel`, the table's
// panels stacked as printed — Panel A above Panel B, the columns aligned by their label. Every
// cell is editable, and an edit goes to the entry (the column) it belongs to; the open entry's
// column is tinted, and its other fields sit under the table (see renderTableCard). A
// standard-error (t, p, CI) row sits under its coefficient (`refers_to`), whatever its own label
// says; statistics rows sit under a rule, as printed.
const SHEET_SUB = new Map([["se", "se"], ["t_stat", "t"], ["p_value", "p"], ["ci", "CI"]]);
function sheetSpec() {
  const S = VM && VM.sheet;
  const info = S && VM.fieldIndex.get(S.field);
  return info && info.scope === "entry" && info.field.type === "table" ? S : null;
}
function sheetNorm(v) { return String(v == null ? "" : v).trim().toLowerCase().replace(/\s+/g, " "); }
function sheetKey(rec, S) { return (S.group || []).map((f) => sheetNorm((rec.field_values || {})[f])).join("|"); }
function sheetCells(rec, S) { const v = (rec.field_values || {})[S.field]; return Array.isArray(v) ? v : []; }
// the entries of this entry's table, in printed order: col_index when the cells carry it, else as extracted
function sheetCols(rec, S) {
  const key = sheetKey(rec, S);
  const pos = (r) => { const c = S.col_index ? (sheetCells(r, S)[0] || {})[S.col_index] : null; return c == null || c === "" || !Number.isFinite(+c) ? null : +c; };
  return (DATA.records || []).filter((r) => sheetKey(r, S) === key)
    .map((r, k) => ({ r, p: pos(r), e: r.entry_index == null ? k : r.entry_index }))
    .sort((a, b) => (a.p != null && b.p != null && a.p !== b.p) ? a.p - b.p : a.e - b.e).map((x) => x.r);
}
// the printed rows across the columns: this column's rows first, a sibling's rows folded in where
// they fall — a row the sheet lacks goes right before the sibling's next row the sheet has (a table
// adds rows at the end of a block more often than at its start), else after its last one. Two cells
// are the same row when label and type agree (for an se row: its coefficient's row and its type).
function sheetRows(cols, S) {
  const rows = [], index = new Map();
  const posOf = (c, i) => { const v = S.row_index && c ? c[S.row_index] : null; return v == null || !Number.isFinite(+v) ? i : +v; };
  for (const r of cols) {
    const cells = sheetCells(r, S);
    const order = cells.map((_, i) => i).sort((a, b) => posOf(cells[a], a) - posOf(cells[b], b));
    const seen = new Map(), keyAt = new Map();
    const coefLabels = new Set(cells.filter((c) => c && typeof c === "object" && (!S.row_type || sheetNorm(c[S.row_type]) === "coefficient")).map((c) => sheetNorm(c[S.row_label])));
    let last = -1, pending = [];
    const flush = (at) => { for (const row of pending) rows.splice(at++, 0, row); pending = []; return at; };
    for (const i of order) {
      const c = cells[i] && typeof cells[i] === "object" ? cells[i] : {};
      const type = S.row_type ? sheetNorm(c[S.row_type]) : "";
      let base = null;
      if (S.refers_to && S.row_index && c[S.refers_to] != null) {
        const j = cells.findIndex((x) => x && typeof x === "object" && x[S.row_index] != null && +x[S.row_index] === +c[S.refers_to]);
        if (j >= 0 && keyAt.has(j)) base = `${keyAt.get(j)}>${type}`;
      }
      const lab = sheetNorm(c[S.row_label]);
      const own = base === null && SHEET_SUB.has(type) && lab !== "" && !coefLabels.has(lab);   // a test's p-value: a row of its own
      if (base === null) base = `${lab}|${type}`;
      const n = seen.get(base) || 0; seen.set(base, n + 1);
      const key = `${base}#${n}`;
      keyAt.set(i, key);
      let row = index.get(key);
      if (row) { last = flush(rows.indexOf(row)); row.at.set(r.id, i); }
      else { row = { key, label: c[S.row_label], type: S.row_type ? c[S.row_type] : null, own, at: new Map([[r.id, i]]) }; index.set(key, row); pending.push(row); }
    }
    flush(last + 1);
  }
  return rows;
}
// what the sheet folds into a cell's tooltip: its type, parsed value, stars, the row it belongs to, and
// every other column of the cell that carries something
function sheetTip(c, S, def) {
  const byName = new Map((def.columns || []).map((x) => [x.name, x]));
  const lab = (n) => ((byName.get(n) || {}).label || formatKey(n)).toLowerCase();
  const parts = [];
  if (S.row_type && c[S.row_type] != null) parts.push(String(c[S.row_type]).replace(/_/g, " "));
  if (S.numeric && c[S.numeric] != null) parts.push(`${lab(S.numeric)} ${c[S.numeric]}`);
  if (S.stars && c[S.stars]) parts.push(`${c[S.stars]} star${+c[S.stars] === 1 ? "" : "s"}`);
  if (S.refers_to && c[S.refers_to] != null) parts.push(`belongs to row ${c[S.refers_to]}`);
  if (S.row_index && c[S.row_index] != null) parts.push(`row ${c[S.row_index]}`);
  const shown = new Set([S.value, S.row_label, S.row_type, S.numeric, S.stars, S.refers_to, S.row_index, S.col_index, S.column_label, "_rid"]);
  for (const k of Object.keys(c)) {
    const v = c[k];
    if (shown.has(k) || v == null || v === "" || v === false || v === 0) continue;
    parts.push(`${lab(k)}: ${typeof v === "object" ? JSON.stringify(v) : v}`);
  }
  return parts.join(" · ");
}
// The strip and the sidebar list one TABLE per pill when a sheet is declared, not every column —
// the columns stand side by side in the sheet and a sibling's heading opens it. A table's pill
// carries its verified-over-total count and the state of its columns (verified when all are,
// flagged when one is); a click opens its first column still to review, else its first.
function sheetGroups(ordered) {
  const S = sheetSpec(); if (!S) return null;
  const groups = new Map();
  for (const it of ordered) {
    const key = sheetKey(it.rec, S);
    if (!groups.has(key)) groups.set(key, { key, label: sheetLabel(it.rec, S), items: [] });
    groups.get(key).items.push(it);
  }
  const rank = (l) => VM.levels.indexOf(String(l));
  return [...groups.values()].map((g) => {
    const sts = g.items.map(({ rec }) => rec.verification_status);
    g.n = g.items.length; g.done = sts.filter((s) => s === "verified").length;
    g.status = sts.some((s) => s === "flagged") ? "flagged" : g.done === g.n ? "verified" : "unverified";
    g.needs = g.items.reduce((a, { rec }) => a + (rec.verification_status === "verified" ? 0 : entryNeeds(VM, EV, rec, DATA.issues, DATA.findings)), 0);
    g.worst = g.items.map(({ rec }) => worstLevel(VM, { ...(rec.confidence || {}), ...Object.assign({}, ...Object.values(rec.child_confidence || {})) }))
      .filter(Boolean).sort((a, b) => rank(b) - rank(a))[0] || null;
    g.open = (g.items.find(({ rec }) => rec.verification_status !== "verified" && rec.verification_status !== "flagged") || g.items[0]).i;
    g.active = g.items.some(({ i }) => i === PANEL_SEL);
    return g;
  });
}
function sheetLabel(rec, S) {
  const fv = rec.field_values || {};
  return (S.group || []).map((f) => fv[f]).filter((v) => v != null && String(v).trim() !== "").map(String).join(" · ")
    || entryTitle(VM, rec, rec.entry_index);
}
function sheetToggle(list) {
  return `<div class="sh-foot">${!list && !RO ? `<button type="button" class="sh-addrow" title="a printed row the extraction missed: added to every column of this table, at the bottom">＋ row</button> ` : ""}`
    + `<button type="button" class="sh-toggle" title="${list ? "the cells laid out as the printed table" : "every cell with all its fields: row type, parsed value, the coefficient it belongs to"}">${list ? "▦ as printed" : "▤ every field"}</button></div>`;
}
// row indexes contiguous from 0 after a row left; an se row's refers_to follows its coefficient
function renumberCells(cells, S) {
  if (!S.row_index) return;
  const was = new Map(cells.map((c, k) => [c && typeof c === "object" ? c[S.row_index] : null, k]));
  cells.forEach((c, k) => {
    if (!c || typeof c !== "object") return;
    const ref = S.refers_to ? c[S.refers_to] : null;
    c[S.row_index] = k;
    if (S.refers_to && ref != null) c[S.refers_to] = was.has(ref) ? was.get(ref) : null;
  });
}
// ── a joint workflow: the paper's claims under the tables their results cite ────────────────
// A claim belongs under a table when one of its results resolves to a column of it (the claims'
// cross-check against the tables) or names it ("Table 4", "Table IV"). Each claim keeps its own
// verdict; "edit ↗" opens it in the claims document, where every field is editable.
const ROMAN = { I: 1, V: 5, X: 10 };
function romanValue(s) { let t = 0, prev = 0; for (const ch of [...s].reverse()) { const v = ROMAN[ch]; if (v < prev) t -= v; else { t += v; prev = v; } } return t; }
function tableToken(tok) {                                 // "Table IV" → "4", "Table A.1" → "A1" (as crosscheck.table_token)
  if (tok == null) return null;
  const s = String(tok).toUpperCase().trim().replace(/^\s*TABLES?\s*/, "").replace(/[()[\]]/g, "").trim();
  let m = /^([IVX]{1,6})$/.exec(s); if (m) return String(romanValue(m[1]));
  m = /^([A-Z]?)[.\s-]*(\d{1,3})$/.exec(s); if (m) return `${m[1]}${parseInt(m[2], 10)}`;
  m = /^([A-Z])[.\s-]*([IVX]{1,6})$/.exec(s); if (m) return `${m[1]}${romanValue(m[2])}`;
  return null;
}
function jointRev() {
  const rv = JOINT && JOINT.data.spec && JOINT.data.spec.display && JOINT.data.spec.display.review;
  return rv && rv.layout === "chain" ? rv : null;
}
// a claim's results, each with the table it names and the column its estimate resolved to
function claimLinks(c) {
  const rs = (jointRev() || {}).results || {}, child = rs.child || "results", ex = rs.exhibit || ["source_table", "panel", "column"];
  return ((c.field_values || {})[child] || []).map((row, j) => {
    const x = (JOINT.cross && JOINT.cross.get(`${c.id}|${child}[${j}]`)) || {};
    return { j, row, tok: tableToken(row[ex[0]]), rid: x.companion_record_id || null, status: x.status || null, detail: x.detail || "",
             where: ex.map((f) => row[f]).filter((v) => v != null && String(v).trim() !== "").map(String).join(" · "),
             label: rs.row ? row[rs.row] : null, value: rs.value ? row[rs.value] : null, se: rs.se ? row[rs.se] : null };
  });
}
function linksToTable(c, recs) {
  const S = sheetSpec(), tok = tableToken((recs[0].field_values || {})[(S.group || [])[0]]), ids = new Set(recs.map((r) => r.id));
  return claimLinks(c).filter((l) => (l.rid && ids.has(l.rid)) || (tok && l.tok === tok));
}
function claimsForTable(recs) { return recs.length ? jointRecs().filter((c) => linksToTable(c, recs).length) : []; }
function looseClaims() {
  const S = sheetSpec(), all = DATA._all || DATA.records || [];
  if (!S) return jointRecs();
  const toks = new Set(all.map((r) => tableToken((r.field_values || {})[(S.group || [])[0]])).filter(Boolean)), ids = new Set(all.map((r) => r.id));
  return jointRecs().filter((c) => !claimLinks(c).some((l) => (l.rid && ids.has(l.rid)) || (l.tok && toks.has(l.tok))));
}
const CC_WORD = { exact: "matches the table", mismatch: "differs from the table", no_estimate: "no estimate in the table", stated: "stated in the text",
                  unlinked: "no column of the table found", figure: "from a figure" };
function jointEv(id) { return id < JOINT.off ? DATA.evidence[id] : JOINT.data.evidence[id - JOINT.off]; }
// the fields the joint review asks of a claim: the workflow's `asks` for the claims side, else
// what the chain layout shows — the edge, the statement, the quotes, the results
function claimAsk() {
  const f = JOINT && JOINT.doc._ds ? ASKS[JOINT.doc._ds] : null;
  if (Array.isArray(f) && f.length) return f;
  const rv = jointRev() || {}, e = rv.edge || {};
  return [...new Set([e.from, e.to, e.sign, rv.statement, ...(rv.quotes || []).map((q) => q.field), (rv.results || {}).child].filter(Boolean))];
}
// the columns of a claim's results shown under a table: where the result is, its row, value, se, role
function resultCols() {
  const rs = (jointRev() || {}).results || {};
  return new Set([rs.role, ...(rs.exhibit || []), rs.row, rs.value, rs.se].filter(Boolean));
}
// A claim as a card under the table it cites: its title line (id, cause → effect, verdict), then
// the fields the review asks, editable in place — an edit is a correction of the claim's record,
// as in the claims document — and its results as an editable table, the rows citing THIS table
// marked, each row's estimate checked against the table in its first cell.
// A claim under a table is drawn as the claims document draws it (the chain layout: the edge,
// the scope, the quotes, the results with their verdicts against the table, ✕ and ＋ result), and
// flips to the editable field view on ▤ edit — the same card with the review's globals swapped
// to the partner document while it renders. Without a chain layout, the field view only.
function jointClaimHtml(c, links) {
  const rv = jointRev() || {}, fv = c.field_values || {}, e = rv.edge || {}, st = c.verification_status || "unverified";
  const vm = JOINT.vm, eopts = { editable: !RO };
  const sign = e.sign && fv[e.sign] != null ? ((e.signs || {})[fv[e.sign]] || String(fv[e.sign])) : "";
  const edge = e.from ? `${esc(String(fv[e.from] ?? "?"))} <span class="jc-arrow">→</span> ${esc(String(fv[e.to] ?? "?"))}${sign ? ` <span class="jc-sign">${esc(sign)}</span>` : ""}` : "";
  const ask = claimAsk();
  const defs = ask.map((n) => vm.fieldIndex.get(n)).filter((x) => x && x.scope === "entry").map((x) => x.field);
  const children = ask.map((n) => vm.fieldIndex.get(n)).filter((x) => x && x.scope === "child_key").map((x) => x.child);
  const fields = defs.length ? `<div class="rv-root jc-fields">${renderFields(defs, fv, "", eopts)}</div>` : "";
  const tables = children.map((ch) => {
    const show = ch.key === (rv.results || {}).child ? resultCols() : null;
    return `<div class="jc-restab" data-child="${esc(ch.key)}"><div class="jc-ql">${esc(ch.label || formatKey(ch.key))}</div>${renderChild(ch, fv[ch.key], show ? { ...eopts, show } : eopts)}</div>`;
  }).join("");
  return `<div class="jc-claim" data-rid="${esc(c.id)}" data-here="${esc(links.map((l) => l.j).join(","))}"><div class="jc-head"><b class="jc-id">${esc(shortTitle(entryTitle(vm, c, c.entry_index)))}</b>`
    + (edge ? ` <span class="jc-edge">${edge}</span>` : "") + ` <span class="status ${esc(st)}">${esc(st)}</span>`
    + `<span class="jc-acts">${jointRev() ? `<button type="button" class="histbtn jc-done" title="back to the claim as drawn">▣ done</button>` : ""}`
    + `<button class="vbtn ok jc-v${st === "verified" ? " on" : ""}" data-status="verified" title="this claim is right">✓</button>`
    + `<button class="vbtn flag jc-v${st === "flagged" ? " on" : ""}" data-status="flagged" title="something in this claim is wrong">⚑</button>`
    + `<a class="jc-open" href="/workspace?doc=${esc(JOINT.doc.document_id)}&rec=${esc(c.id)}" data-doc="${esc(JOINT.doc.document_id)}" data-rec="${esc(c.id)}" title="every field of this claim, in the claims document">open ↗</a></span></div>`
    + fields + tables + `</div>`;
}
// the links of a claim as drawn: under a table, the results citing that table; else all its results
function claimLinksFor(el, c) {
  const card = el.closest(".tcard");
  if (card) { const r = (DATA.records || []).find((x) => x.id === card.dataset.rid); if (r) return linksToTable(c, sheetCols(r, sheetSpec())); }
  return claimLinks(c);
}
function rerenderClaim(el, c) {
  const slot = (el && el.closest(".jc-slot")) || document.querySelector(`.jc-slot[data-rid="${c.id}"]`);
  if (!slot) return;
  slot.dataset.here = claimLinksFor(slot, c).map((l) => l.j).join(",");
  slot.innerHTML = "";
  fillClaimSlot(slot, c);
}
// the review's globals point at the partner document while the chain card renders
function withJoint(fn) {
  const saved = { VM, EV, DATA, cross: AUX.cross, concepts: AUX.concepts };
  VM = JOINT.vm; EV = JOINT.ev; DATA = JOINT.data; AUX.cross = JOINT.crossObj || null; AUX.concepts = null;
  try { return fn(); } finally { VM = saved.VM; EV = saved.EV; DATA = saved.DATA; AUX.cross = saved.cross; AUX.concepts = saved.concepts; }
}
function fillClaimSlot(slot, c) {
  const links = (slot.dataset.here || "").split(",").filter(Boolean).map(Number);
  if (!jointRev() || CHAIN_EDIT.has(c.id)) {
    slot.innerHTML = jointClaimHtml(c, links.map((j) => ({ j })));
    wireSiblingLinks(slot); wireJointClaim(slot.firstElementChild, c);
    return;
  }
  withJoint(() => renderChainCard(slot, c, jointRev()));
  postChainCard(slot.lastElementChild, c, new Set(links));
}
// the chain card, drawn for the partner document, made to live under a table of this one
function postChainCard(card, c, here) {
  card.classList.add("jc-claim"); card.dataset.rid = c.id;
  // the evidence ids follow the open document's on the pages
  card.querySelectorAll(".ev-cite[data-eids]").forEach((b) => {
    const ids = b.dataset.eids.split(",").map((i) => +i + JOINT.off);
    b.dataset.eids = ids.join(",");
    b.onclick = (ev) => { ev.stopPropagation(); jumpToEvidence(+b.dataset.page, ids); };
    b.onmouseenter = () => showEvidence(ids); b.onmouseleave = () => hideEvidence(ids);
  });
  // the results: the rows citing this table marked; a row's column opened in the table above
  card.querySelectorAll(".chain-res[data-path]").forEach((row) => {
    const m = /\[(\d+)\]$/.exec(row.dataset.path);
    if (m && here.has(+m[1])) row.classList.add("jc-here");
    const x = JOINT.cross && JOINT.cross.get(`${c.id}|${row.dataset.path}`);
    const idx = x && x.companion_record_id ? (DATA.records || []).findIndex((r) => r.id === x.companion_record_id) : -1;
    if (idx < 0) return;
    const line = row.querySelector(".chain-line"); if (!line) return;
    const a = document.createElement("a"); a.href = "#"; a.className = "jc-col"; a.textContent = "column ↗"; a.title = "open this column in the table";
    a.onclick = (ev) => {
      ev.preventDefault();
      const r = DATA.records[idx], S = sheetSpec(), tc = card.closest(".tcard"), mine = tc && (DATA.records || []).find((y) => y.id === tc.dataset.rid);
      if (mine && S && sheetKey(mine, S) === sheetKey(r, S)) { selectColumn(tc, r.id); tc.querySelector(".sh-t").scrollIntoView({ block: "start", behavior: "smooth" }); }
      else selectEntry(idx);
    };
    line.insertBefore(a, line.querySelector(".chain-resdel"));
  });
  // verdicts, edits, rows: the claim's, not the table's
  card.querySelectorAll(".chain-foot .vbtn[data-status]").forEach((b) => { b.classList.add("jc-v"); b.onclick = () => sendVerifyClaim(card, c, b.dataset.status, chainNoteText(card)); });
  const eb = card.querySelector(".chain-editbtn"); if (eb) eb.onclick = () => { CHAIN_EDIT.add(c.id); rerenderClaim(card, c); };
  const rd = card.querySelector(".recdel"); if (rd) rd.onclick = () => doDeleteClaim(c);
  const ed = card.querySelector(".chain-edge"); if (ed) ed.onclick = null;
  const R = (jointRev() || {}).results || null;
  if (R) {
    card.querySelectorAll(".chain-resdel").forEach((b) => (b.onclick = async () => {
      const j = Number(b.dataset.j), rows = (c.field_values || {})[R.child] || [], row = rows[j] || {};
      const label = [(R.exhibit || []).map((n) => row[n]).filter(Boolean).join(" "), row[R.value]].filter((x) => x !== null && x !== undefined && x !== "").join(" · ") || "this row";
      if (!confirm(`Remove ${label} from this claim? The change is logged and the claim stays.`)) return;
      rows.splice(j, 1);
      try { await saveWholeRecord(c, [{ field_path: `${R.child}[${j}]`, original_value: label, final_value: "(row removed)" }]); maybeOfferRepublish(); rerenderClaim(card, c); }
      catch (e) { rows.splice(j, 0, row); alert("remove failed: " + e.message); }
    }));
    const add = card.querySelector(".chain-addres");
    if (add) add.onclick = async () => {
      const ch = (JOINT.vm.fieldIndex.get(R.child) || {}).child;
      const blank = Object.fromEntries(((ch && ch.fields) || []).map((f) => [f.name, null]));
      if (!c.field_values) c.field_values = {};
      const rows = (c.field_values[R.child] = [...(c.field_values[R.child] || []), blank]);
      try { await saveWholeRecord(c, [{ field_path: `${R.child}[${rows.length - 1}]`, original_value: null, final_value: "(row added)" }]); maybeOfferRepublish(); CHAIN_EDIT.add(c.id); rerenderClaim(card, c); }
      catch (e) { rows.pop(); alert("add failed: " + e.message); }
    };
  }
}
async function doDeleteClaim(c) {
  if (!confirm(`Delete claim "${shortTitle(entryTitle(JOINT.vm, c, c.entry_index))}"? This cannot be undone.`)) return;
  try { await api.deleteRecord(c.id); await load(DOCID); }
  catch (e) { alert("delete failed: " + e.message); }
}
function claimSlots(claims) {
  return claims.map((c) => `<div class="jc-slot" data-rid="${esc(c.id)}"></div>`).join("");
}
function jointClaimsHtml(claims, recs) {
  if (!claims.length) return `<div class="jc-box jc-none muted">No claim of this paper cites this table.</div>`;
  const done = claims.filter(isReviewed).length;
  return `<div class="jc-box"><div class="jc-cap">Claims citing this table <span class="muted">· ${done} of ${claims.length} reviewed</span></div>${claimSlots(claims)}</div>`;
}
function renderLooseClaims(panel) {
  const box = document.createElement("div");
  box.className = "record jc-loose";
  const cs = looseClaims();
  box.innerHTML = `<div class="rectitle">Claims without a table <span class="muted" style="font-weight:400">· their results cite no table of this paper (a figure, the text)</span></div>`
    + (cs.length ? claimSlots(cs) : `<p class="muted">Every claim of this paper cites one of its tables.</p>`);
  panel.appendChild(box);
  wireJointClaims(box);
}
function wireJointClaims(root) {
  root.querySelectorAll(".jc-slot[data-rid]").forEach((slot) => {
    const c = jointRecs().find((x) => x.id === slot.dataset.rid); if (!c) return;
    slot.dataset.here = claimLinksFor(slot, c).map((l) => l.j).join(",");
    slot.innerHTML = "";
    fillClaimSlot(slot, c);
  });
}
function wireJointClaim(el, c) {
  const rv = jointRev() || {}, e = rv.edge || {};
  if (!RO) el.querySelectorAll(".jc-v").forEach((b) => (b.onclick = () => sendVerifyClaim(el, c, b.dataset.status)));
  const dn = el.querySelector(".jc-done"); if (dn) dn.onclick = () => { CHAIN_EDIT.delete(c.id); rerenderClaim(el, c); };
  // a quote's page button beside its label
  for (const q of rv.quotes || []) {
    const key = el.querySelector(`.rv-row[data-field="${q.field}"] .rv-key`); if (!key) continue;
    const ids = (JOINT.ev.exact.get(`${c.id}|${q.field}`) || []).map((i) => i + JOINT.off);
    if (!ids.length) continue;
    key.insertAdjacentHTML("beforeend", ` <button type="button" class="ev-cite" data-eids="${ids.join(",")}" data-page="${jointEv(ids[0]).page || 1}" title="show in the PDF">p.${jointEv(ids[0]).page || "?"}</button>`);
  }
  el.querySelectorAll(".ev-cite[data-eids]").forEach((b) => {
    const ids = b.dataset.eids.split(",").map(Number);
    b.onclick = (ev) => { ev.stopPropagation(); jumpToEvidence(+b.dataset.page, ids); };
    b.onmouseenter = () => showEvidence(ids);
    b.onmouseleave = () => hideEvidence(ids);
  });
  // the results: the rows citing this table marked, each row's estimate against the table
  const here = new Set((el.dataset.here || "").split(",").filter(Boolean).map(Number));
  el.querySelectorAll(".jc-restab tr.rv-childrow[data-rowpath]").forEach((tr) => {
    const m = /\[(\d+)\]$/.exec(tr.dataset.rowpath);
    if (m && here.has(+m[1])) tr.classList.add("jc-here");
    const x = JOINT.cross && JOINT.cross.get(`${c.id}|${tr.dataset.rowpath}`);
    const cite = tr.querySelector(".rv-rowcite");
    if (cite && x) cite.innerHTML = `<span class="jc-cc cc-${esc(x.status)}" title="${esc(`${CC_WORD[x.status] || x.status}${x.detail ? ` — ${x.detail}` : ""}`)}">${CC_GLYPH[x.status] || "·"}</span>`;
  });
  if (RO) return;
  // edits: a correction of the claim's record; the title line follows an edit of the edge
  const title = new Set([e.from, e.to, e.sign, "type"].filter(Boolean));
  wireControls(el, (path, val) => {
    const saved = saveFieldEdit(c, el, path, val, curVal(c, path));
    if (title.has(path)) saved.then(() => rerenderClaim(el, c));
    return saved;
  }, true);
  wireTableRows(el, c, () => rerenderClaim(el, c));
}
async function sendVerifyClaim(el, c, status, notes) {
  const btns = el.querySelectorAll(".jc-v");
  btns.forEach((b) => (b.disabled = true));
  try {
    await api.verify(c.id, notes === undefined ? { status } : { status, notes });
    if (notes !== undefined) c.note = notes ? { text: notes, status, by: "you", at: new Date().toISOString() } : null;
    c.verification_status = status;
    maybeOfferRepublish();
    const badge = el.querySelector(".status"); if (badge) { badge.textContent = status; badge.className = `status ${status}`; }
    btns.forEach((b) => b.classList.toggle("on", b.dataset.status === status));
    const rvw = el.querySelector(".chain-review"); if (rvw) rvw.hidden = status !== "flagged" && !c.note;
    const cap = el.closest(".jc-box") && el.closest(".jc-box").querySelector(".jc-cap .muted");
    if (cap) { const all = [...el.closest(".jc-box").querySelectorAll(".jc-claim[data-rid]")].map((x) => jointRecs().find((r) => r.id === x.dataset.rid)).filter(Boolean); cap.textContent = `· ${all.filter(isReviewed).length} of ${all.length} reviewed`; }
    refreshNavState();
    if (QUEUE) { queueMark(c, status); renderQueueBar(); renderDocTabs(); }
    // the table and every claim under it reviewed → on to the next table
    const card = el.closest(".tcard");
    if (card) {
      const recs = sheetCols((DATA.records || []).find((r) => r.id === card.dataset.rid) || {}, sheetSpec());
      if (recs.every(isReviewed) && claimsForTable(recs).every(isReviewed)) { if (QUEUE) queueAdvance(); else if (AUTOADV) nextEntry(true); }
    }
  } catch (e) { alert("verify failed: " + e.message); }
  finally { btns.forEach((b) => (b.disabled = false)); }
}

// the column an entry is, across the panels of its table: its printed label, else its position
function sheetColBase(r, S) {
  const v = S.column ? (r.field_values || {})[S.column] : null;
  if (v != null && String(v).trim() !== "") return sheetNorm(v);
  const c = S.col_index ? (sheetCells(r, S)[0] || {})[S.col_index] : null;
  return `#${c == null || c === "" ? r.entry_index : c}`;
}
// {entry id: its column's key} over a table's panels. Two columns of ONE panel under the same
// label (a table that prints "OLS" twice, or "Coefficient" over every column) are two columns:
// the label's second, third … in printed order, aligned with another panel's second, third.
// (Keyed by the label alone, every such column after the first was left out of the sheet.) The
// first keeps the bare label; a later one adds its rank after two spaces, which no label holds
// once normalised.
function sheetColKeys(blocks, S) {
  const keys = new Map();
  for (const b of blocks) {
    const nth = new Map();
    for (const r of b.recs) {
      const base = sheetColBase(r, S), n = (nth.get(base) || 0) + 1;
      nth.set(base, n);
      keys.set(r.id, n > 1 ? `${base}  ${n}` : base);
    }
  }
  return keys;
}
function sheetColKey(r, S) { return sheetColKeys(sheetBlocks(r, S), S).get(r.id) ?? sheetColBase(r, S); }
// the table's panels, in printed order (by label: "Panel A …" before "Panel B …"), each with its columns
function sheetBlocks(rec, S) {
  const blocks = new Map();
  for (const r of sheetCols(rec, S)) {
    const raw = S.panel ? (r.field_values || {})[S.panel] : null;
    const k = sheetNorm(raw);
    if (!blocks.has(k)) blocks.set(k, { key: k, label: raw == null ? "" : String(raw), recs: [] });
    blocks.get(k).recs.push(r);
  }
  return [...blocks.values()].sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
}
function renderSheet(rec, def, note = null) {
  const S = sheetSpec();
  const blocks = sheetBlocks(rec, S);
  const colLabel = (r) => {
    const own = S.column ? (r.field_values || {})[S.column] : null;
    if (own != null && String(own).trim() !== "") return String(own);
    const printed = S.column_label ? (sheetCells(r, S)[0] || {})[S.column_label] : null;
    return printed != null && String(printed).trim() !== "" ? String(printed) : entryTitle(VM, r, r.entry_index);
  };
  // the table's columns: every panel's, aligned by label, in printed order
  const keys = [], seen = new Set(), K = sheetColKeys(blocks, S);
  for (const b of blocks) for (const r of b.recs) { const k = K.get(r.id); if (!seen.has(k)) { seen.add(k); keys.push({ key: k, rec: r }); } }
  const at = (b, k) => b.recs.find((r) => K.get(r.id) === k) || null;
  const mine = K.get(rec.id);
  const colOf = (key, r0) => at(blocks[0], key) || r0;                                  // the column's record in the first panel
  const edit = (r, col, text, cls = "") => RO ? esc(text) : `<span class="rv-editable sh-colname${cls}" contenteditable="plaintext-only" data-rid="${esc(r.id)}" data-col="${esc(col)}" title="click to correct it">${esc(text)}</span>`;
  const heads = keys.map(({ key, rec: r0 }) => {
    const r = colOf(key, r0), own = S.column ? (r.field_values || {})[S.column] : null;
    return `<th class="sh-col${key === mine ? " sh-me" : ""}" data-key="${esc(key)}" title="${esc(`column ${colLabel(r)} — click to open it`)}">${S.column ? edit(r, "column", own == null ? "" : String(own)) : esc(colLabel(r))}</th>`;
  }).join("");
  // the printed heading over the number, when the paper prints one ("Microcredit" over "(2)")
  const printedOf = (r) => { const p = S.column_label ? (sheetCells(r, S)[0] || {})[S.column_label] : null; const t = p == null ? "" : String(p); return t && sheetNorm(t) !== sheetNorm((r.field_values || {})[S.column]) ? t : ""; };
  const printed = keys.map(({ key, rec: r0 }) => printedOf(colOf(key, r0)));
  const printedRow = printed.some(Boolean) ? `<tr class="sh-hdr sh-printed"><th></th>${keys.map(({ key, rec: r0 }, k) => `<th class="${key === mine ? "sh-me" : ""}" data-key="${esc(key)}" title="${esc(printed[k])}">${printed[k] ? edit(colOf(key, r0), "column_label", printed[k]) : ""}</th>`).join("")}</tr>` : "";
  const hdrOf = (r) => { const h = r && S.header ? (r.field_values || {})[S.header] : null; return h == null ? "" : String(h); };
  const hdrCells = (b) => keys.map(({ key, rec: r0 }) => {
    // a pipeline may write a sentence here (a balance table's rows): the heading shows two lines of it and
    // scrolls to the rest (.sh-hdrtxt), read-only too — whole, not cut, so the end can be reached
    const r = b ? at(b, key) : colOf(key, r0), h = hdrOf(r);
    return `<th class="${key === mine ? "sh-me" : ""}" data-key="${esc(key)}" title="${esc(h)}">${r && !RO && S.header ? edit(r, "header", h, " sh-hdrtxt") : h ? `<span class="sh-hdrtxt">${esc(h)}</span>` : ""}</th>`;
  }).join("");
  const top = keys.map(({ key, rec: r0 }) => hdrOf(colOf(key, r0)));
  const hdrRow = top.some((h) => h.trim() !== "") ? `<tr class="sh-hdr"><th></th>${hdrCells(null)}</tr>` : "";
  const finding = (r, i) => recFindings(r).filter((f) => typeof f.path === "string" && (f.path === `${S.field}[${i}]` || f.path.startsWith(`${S.field}[${i}].`)));
  const typeDef = S.row_type ? (def.columns || []).find((c) => (typeof c === "string" ? c : c.name) === S.row_type) : null;
  const typeOpts = typeDef && Array.isArray(typeDef.options) ? typeDef.options : null;
  const SEV = { error: 2, warn: 1, info: 0 };
  const body = blocks.map((b) => {
    const rows = sheetRows(b.recs, S);
    let out = "";
    const ownHeader = rows.length && rows[0].type != null && String(rows[0].type) === "panel_header";
    if ((blocks.length > 1 || b.label) && !ownHeader) out += `<tr class="sh-panel"><td colspan="${keys.length + 1}">${esc(b.label || "—")}</td></tr>`;
    if (b !== blocks[0] && keys.some(({ key }, k) => { const r = at(b, key); return r && hdrOf(r) !== top[k]; })) out += `<tr class="sh-hdr sh-bhdr"><th></th>${hdrCells(b)}</tr>`;
    let prevLabel = null, prevStat = false;
    out += rows.map((row) => {
      const type = row.type == null ? "" : String(row.type);
      const sub = SHEET_SUB.has(type) && !row.own, stat = type.startsWith("statistic"), rule = stat && !prevStat;
      prevStat = stat;
      const labelTxt = row.label == null ? "" : String(row.label);
      if (type === "panel_header") { prevLabel = null; return `<tr class="sh-panel"><td colspan="${keys.length + 1}">${esc(labelTxt)}</td></tr>`; }
      const hide = sub && (labelTxt.trim() === "" || sheetNorm(labelTxt) === prevLabel);    // as printed: the se row carries no label of its own
      if (!sub) prevLabel = sheetNorm(labelTxt);
      const atStr = [...row.at.entries()].map(([rid, i]) => `${rid}:${i}`).join(",");
      const tools = RO ? "" : `<span class="sh-rowtools">${S.row_type && typeOpts ? `<button type="button" class="sh-typebtn" data-type="${esc(type)}" title="the row's type (${esc(type ? type.replace(/_/g, " ") : "unset")}) — set on every column">type</button>` : ""}<button type="button" class="sh-rowdel" title="remove this row from every column of the table">✕</button></span>`;
      const cells = keys.map(({ key }) => {
        const r = at(b, key), i = r ? row.at.get(r.id) : null, me = r && r.id === rec.id;
        if (i == null) return `<td class="sh-cell sh-blank${me ? " sh-me" : ""}"${r ? ` data-rid="${esc(r.id)}"` : ""}></td>`;
        const c = sheetCells(r, S)[i] || {}, v = c[S.value], text = v == null ? "" : esc(String(v));
        const fs = finding(r, i).sort((x, y) => (SEV[y.severity] || 0) - (SEV[x.severity] || 0));
        const tg = S.target ? isTarget(r, c, S) : null;
        const tip = [tg ? `target regressor${tg.why ? ` — ${tg.why}` : ""}` : "", sheetTip(c, S, def), ...fs.map((f) => `${f.check}: ${f.message}`)].filter(Boolean).join(" · ");
        const cls = `${RO ? "" : "rv-editable "}sh-val${text === "" ? " rv-empty" : ""}${tg ? " sh-target" : ""}${fs.length ? ` cell-finding cf-${esc(fs[0].severity)}` : ""}`;
        return `<td class="sh-cell${me ? " sh-me" : ""}" data-rid="${esc(r.id)}"><span ${RO ? "" : 'contenteditable="plaintext-only" '}class="${cls}" data-rid="${esc(r.id)}"`
          + ` data-path="${esc(`${S.field}[${i}].${S.value}`)}" title="${esc(tip)}">${text}</span></td>`;
      }).join("");
      return `<tr class="sh-row${sub ? " sh-sub" : ""}${stat ? " sh-stat" : ""}${rule ? " sh-rule" : ""}">`
        + `<td class="sh-lab" data-at="${esc(atStr)}" title="${esc(labelTxt + (type ? ` · ${type.replace(/_/g, " ")}` : ""))}">${hide ? "" : (RO ? esc(labelTxt) : `<span class="rv-editable sh-labtxt" contenteditable="plaintext-only">${esc(labelTxt)}</span>`)}${sub ? `<span class="sh-type">${esc(SHEET_SUB.get(type))}</span>` : ""}${tools}</td>${cells}</tr>`;
    }).join("");
    return out;
  }).join("");
  const n = keys.length;
  return `<div class="sheet" data-field="${esc(S.field)}" data-types="${esc((typeOpts || []).join(","))}"><div class="sh-cap muted">${n} column${n === 1 ? "" : "s"}${blocks.length > 1 ? ` · ${blocks.length} panels` : ""}`
    + ` · ${esc(note || "every cell editable · the tinted column's specification is below")}</div>`
    + `<div class="rv-tablewrap"><table class="sh-t"><thead><tr><th class="sh-lab"></th>${heads}</tr>${printedRow}${hdrRow}</thead><tbody>${body}</tbody></table></div>`
    + sheetToggle(false) + `</div>`;
}
// The printed text is the value of record: when the coder corrects it, the parsed number and the
// star count follow — provided they still matched the old text (an independent correction stands).
function parsePrinted(v) {
  const s = v == null ? "" : String(v);
  const m = /-?\d[\d,]*(\.\d+)?/.exec(s.replace(/−/g, "-").replace(/[()[\]*†‡§]/g, " "));
  const num = m ? Number(m[0].replace(/,/g, "")) : NaN;
  return { num: Number.isFinite(num) ? num : null, stars: (s.match(/\*/g) || []).length };
}
function sheetFollow(rec, card, path, newVal, origVal) {
  const S = sheetSpec(); if (!S) return;
  const m = /^(\w+)\[(\d+)\]\.(\w+)$/.exec(path || "");
  if (!m || m[1] !== S.field || m[3] !== S.value) return;
  const base = `${S.field}[${m[2]}]`, was = parsePrinted(origVal), now = parsePrinted(newVal);
  const follow = (col, from, to) => {
    if (!col || from === to) return;
    const cur = curVal(rec, `${base}.${col}`);
    const matched = cur == null || cur === from || (typeof cur === "number" && typeof from === "number" && Math.abs(cur - from) < 1e-9);
    if (matched && cur !== to) saveFieldEdit(rec, card, `${base}.${col}`, to, cur);
  };
  follow(S.numeric, was.num, now.num);
  follow(S.stars, was.stars, now.stars);
}
function wireSheet(card, rec) {
  const S = sheetSpec(); if (!S) return;
  card.querySelectorAll(".sh-toggle").forEach((b) => (b.onclick = () => {
    SHEET_LIST = !SHEET_LIST;
    try { localStorage.setItem("metalens_sheet", SHEET_LIST ? "list" : "printed"); } catch { /* */ }
    renderPanel();
  }));
  const colRec = (rid) => (DATA.records || []).find((x) => x.id === rid);
  // the cells of a row, column by column: "<rid>:<i>,…" on its label cell
  const atOf = (el) => ((el.closest("td") || {}).dataset || {}).at ? el.closest("td").dataset.at.split(",").map((t) => { const [rid, i] = t.split(":"); return { r: colRec(rid), i: +i }; }).filter((x) => x.r) : [];
  // a column's name, printed heading or outcome: typed on its heading
  card.querySelectorAll(".sh-colname[data-rid]").forEach((el) => {
    const r = colRec(el.dataset.rid); if (!r) return;
    el.dataset.orig = el.textContent;
    el.addEventListener("blur", async () => {
      const now = el.textContent.trim(), was = (el.dataset.orig || "").trim(); if (now === was) return;
      try {
        if (el.dataset.col === "column") await saveFieldEdit(r, card, S.column, now || null, curVal(r, S.column));
        else if (el.dataset.col === "header") await saveFieldEdit(r, card, S.header, now || null, curVal(r, S.header));
        else { sheetCells(r, S).forEach((c) => { if (c && typeof c === "object") c[S.column_label] = now || null; }); await saveWholeRecord(r, [{ field_path: `${S.field}[*].${S.column_label}`, original_value: was, final_value: now }]); }
      } catch (e) { alert("save failed: " + e.message); }
      renderPanel();
    });
  });
  // a row's name: on every column's cell of the row
  card.querySelectorAll(".sh-labtxt").forEach((el) => {
    el.dataset.orig = el.textContent;
    el.addEventListener("blur", async () => {
      const now = el.textContent.trim(); if (now === (el.dataset.orig || "").trim()) return;
      for (const { r, i } of atOf(el)) {
        const c = sheetCells(r, S)[i]; if (!c || typeof c !== "object") continue;
        const was = c[S.row_label]; c[S.row_label] = now;
        try { await saveWholeRecord(r, [{ field_path: `${S.field}[${i}].${S.row_label}`, original_value: was, final_value: now }]); } catch (e) { alert("save failed: " + e.message); }
      }
      renderPanel();
    });
  });
  // "type" opens a menu in place of the button; a choice lands on every column's cell of the row
  card.querySelectorAll(".sh-typebtn").forEach((b) => (b.onclick = () => {
    const types = ((b.closest(".sheet") || {}).dataset || {}).types; if (!types) return;
    const sel = document.createElement("select"); sel.className = "sh-typesel"; sel.title = "the row's type, set on every column";
    sel.innerHTML = types.split(",").map((o) => `<option value="${esc(o)}"${o === b.dataset.type ? " selected" : ""}>${esc(o.replace(/_/g, " "))}</option>`).join("");
    b.replaceWith(sel); sel.focus();
    sel.onblur = () => { if (sel.isConnected) sel.replaceWith(b); };
    sel.onchange = async () => {
      sel.onblur = null;
      for (const { r, i } of atOf(sel)) {
        const c = sheetCells(r, S)[i]; if (!c || typeof c !== "object") continue;
        const was = c[S.row_type]; c[S.row_type] = sel.value;
        try { await saveWholeRecord(r, [{ field_path: `${S.field}[${i}].${S.row_type}`, original_value: was, final_value: sel.value }]); } catch (e) { alert("save failed: " + e.message); }
      }
      renderPanel();
    };
  }));
  card.querySelectorAll(".sh-rowdel").forEach((b) => (b.onclick = async () => {
    const items = atOf(b); if (!items.length) return;
    const first = sheetCells(items[0].r, S)[items[0].i] || {};
    if (!confirm(`Remove the row “${first[S.row_label] || "(no label)"}” from every column of this table? The change is logged.`)) return;
    for (const { r, i } of items) {
      const cells = sheetCells(r, S); if (!(i in cells)) continue;
      const [gone] = cells.splice(i, 1); renumberCells(cells, S);
      try { await saveWholeRecord(r, [{ field_path: `${S.field}[${i}]`, original_value: gone ? gone[S.value] : null, final_value: "(row removed)" }]); }
      catch (e) { cells.splice(i, 0, gone); renumberCells(cells, S); alert("remove failed: " + e.message); }
    }
    renderPanel();
  }));
  card.querySelectorAll(".sh-addrow").forEach((b) => (b.onclick = async () => {
    const cur = colRec(card.dataset.rid) || rec;
    const label = prompt("The row's label, as printed:"); if (label == null || !label.trim()) return;
    for (const r of sheetCols(cur, S)) {
      if (!r.field_values) r.field_values = {};
      if (!Array.isArray(r.field_values[S.field])) r.field_values[S.field] = [];
      const cells = r.field_values[S.field], first = cells[0] && typeof cells[0] === "object" ? cells[0] : {};
      const c = { [S.row_label]: label.trim(), [S.value]: null };
      if (S.row_index) c[S.row_index] = cells.length;
      if (S.row_type) c[S.row_type] = "coefficient";
      for (const k of [S.numeric, S.refers_to, S.stars]) if (k) c[k] = null;
      if (S.column_label) c[S.column_label] = first[S.column_label] ?? null;
      if (S.col_index) c[S.col_index] = first[S.col_index] ?? null;
      cells.push(c);
      try { await saveWholeRecord(r, [{ field_path: `${S.field}[${cells.length - 1}]`, original_value: null, final_value: "(row added)" }]); }
      catch (e) { cells.pop(); alert("add failed: " + e.message); }
    }
    renderPanel();
  }));
  // a heading opens that column — in the open column's panel, else the first panel that has it
  card.querySelectorAll("th.sh-col[data-key]").forEach((th) => (th.onclick = () => {
    const cur = (DATA.records || []).find((r) => r.id === card.dataset.rid) || rec;
    const blocks = sheetBlocks(cur, S), K = sheetColKeys(blocks, S), mine = blocks.find((b) => b.recs.some((r) => r.id === cur.id));
    const pick = [mine, ...blocks].filter(Boolean).map((b) => b.recs.find((r) => K.get(r.id) === th.dataset.key)).find(Boolean);
    if (pick) selectColumn(card, pick.id);
  }));
  card.querySelectorAll(".sh-val[data-rid]").forEach((cell) => {
    const r = (DATA.records || []).find((x) => x.id === cell.dataset.rid); if (!r) return;
    const p = cell.dataset.path;
    cell.addEventListener("focus", () => selectColumn(card, r.id));
    if (!RO) {
      cell.dataset.orig = cell.textContent;
      cell.addEventListener("blur", () => {
        const now = cell.textContent;
        if (now === cell.dataset.orig) return;
        cell.classList.add("rv-edited");
        cell.classList.toggle("rv-empty", now.trim() === "");
        const val = now.trim() === "" ? null : now, orig = curVal(r, p);
        saveFieldEdit(r, card, p, val, orig).then(() => { cell.dataset.orig = now; sheetFollow(r, card, p, val, orig); });
      });
    }
    // its own column's evidence (the table it was read from), the number pinpointed on its row
    const hit = evidenceFor(EV, VM, r.id, p);
    if (!hit) { cell.addEventListener("click", () => locateAndFlash(cell)); return; }
    cell.classList.add(hit.kind === "exact" ? "rv-cited" : "rv-covered");
    cell.addEventListener("mouseenter", () => showEvidence(hit.ids));
    cell.addEventListener("mouseleave", () => hideEvidence(hit.ids));
    cell.addEventListener("click", () => verifyAndJump(cell, { ids: hit.ids, page: DATA.evidence[citeFor(cell, hit.ids)].page, exact: hit.kind === "exact", kind: hit.kind, locate: tableLocate(r, p) }));
  });
}

// ── a table on one card: every column of it, its panels stacked, one verdict for the table ─────
// Under the table, the open column's own fields (outcome, specification, notes — the column is
// picked by its heading or any of its cells); in a joint workflow the claims citing the table.
function renderTableCard(panel, rec) {
  const S = sheetSpec(), recs = sheetCols(rec, S);
  const n = recs.length, done = recs.filter((r) => r.verification_status === "verified").length;
  const status = recs.some((r) => r.verification_status === "flagged") ? "flagged" : done === n ? "verified" : "unverified";
  const printed = S.caption ? (rec.field_values || {})[S.caption] : null;
  const sdef = VM.fieldIndex.get(S.field).field;
  const ask = asksFor();                               // a joint workflow asks only what its validation checks
  const card = document.createElement("div");
  card.className = "record tcard"; card.dataset.rid = rec.id;
  const fv = rec.field_values || {};
  const named = (S.group || []).some((f) => fv[f] != null && String(fv[f]).trim() !== "");
  const blank = recs.length === 1 && !sheetCells(rec, S).length;        // an entry added by hand: a table the pipeline missed
  const identDefs = (!named || blank) ? [...(S.group || []), S.panel, S.column].filter(Boolean).map((f) => (VM.fieldIndex.get(f) || {}).field).filter(Boolean) : [];
  card.innerHTML = `<div class="rectitle"${printed ? ` title="${esc(String(printed))}"` : ""}>${named ? esc(sheetLabel(rec, S)) : "New table"}`
    + `<span class="status ${status}">${status === "unverified" ? `${done} of ${n} column${n === 1 ? "" : "s"} verified` : status}</span>`
    + (RO ? "" : `<button class="recdel tc-del" title="delete this table — every column of it; for a table that is not a regression table">🗑</button>`) + `</div>`
    + roBanner()
    + (identDefs.length ? `<div class="tc-ident"><div class="muted" style="font-size:12.5px;margin-bottom:4px">A table the extraction missed: name it (as printed), then add its cells row by row below — one entry per column.</div>`
        + `<div class="rv-root">${renderFields(identDefs, fv, "", { editable: !RO })}</div></div>` : "")
    + tableNotesHtml(recs)
    + (JOINT ? "" : citedByHtml(rec, recs.flatMap((r) => (CITED && CITED[r.id]) || [])))
    + (SHEET_LIST || blank ? `<div class="rv-root tc-list">${renderFields([sdef], fv, "", { editable: !RO })}</div>${blank ? "" : sheetToggle(true)}`
        : renderSheet(rec, sdef, ask ? "every cell editable · the target regressor's cell underlined" : null))
    + (JOINT ? jointClaimsHtml(claimsForTable(recs), recs) : "")
    + (ask ? askedHtml(rec, ask) : columnSectionHtml(rec))
    + `<div class="verify verify-foot tc-foot"><span class="verify-lead muted">Checked the whole table?</span>`
    + `<button class="vbtn ok${status === "verified" ? " on" : ""}" data-status="verified">✓ verify table</button>`
    + `<button class="vbtn flag${status === "flagged" ? " on" : ""}" data-status="flagged">⚑ flag table</button>`
    + (RO ? "" : `<input class="tc-note" placeholder="note — why flagged, what is off, a table that is no regression table (optional)" value="${esc(((recs.find((r) => r.note && r.note.text) || {}).note || {}).text || "")}" title="saved as you leave the box (or press Enter), on every column of this table, with your name and the time; it does not change the verdict"/>`) + `</div>`;
  panel.appendChild(card);
  wireSiblingLinks(card);
  wireSheet(card, rec);
  const list = card.querySelector(".tc-list");
  if (list) {                                          // "every field": the open column's cells as the typed table
    linkCells(list, rec);
    wireControls(list, (path, val) => saveFieldEdit(rec, list, path, val, curVal(rec, path)), true);
    wireTableRows(list, rec, () => renderPanel());
  }
  const td = card.querySelector(".tc-del");
  if (td) td.onclick = async () => {
    if (!confirm(`Delete ${named ? sheetLabel(rec, S) : "this table"} — all ${n} column${n === 1 ? "" : "s"}? This cannot be undone.`)) return;
    try { for (const r of recs) await api.deleteRecord(r.id); await reloadDoc(); }
    catch (e) { alert("delete failed: " + e.message); }
  };
  const ident = card.querySelector(".tc-ident");
  if (ident && !RO) wireControls(ident, (path, val) => saveFieldEdit(rec, ident, path, val, curVal(rec, path)).then(() => renderPanel()), true);
  wireColumnSection(card.querySelector(".tc-col"), rec);
  wireAsked(card);
  if (!RO) card.querySelectorAll(".tc-foot .vbtn").forEach((b) => (b.onclick = () => sendVerifyTable(card, recs, b.dataset.status)));
  const tn = card.querySelector(".tc-note");
  if (tn && !RO) tn.onchange = () => saveTableNote(recs, tn.value.trim());
  if (JOINT) wireJointClaims(card);
}
// The note under a table, saved as its box is left (change: on blur or Enter), on every column of the table, as a
// note of its own ("noted": the verdict stays what the buttons last set). It used to go only with a press of
// "verify table" / "flag table", so a note written after the verdict was never sent and was gone on the next redraw.
function saveTableNote(recs, text) {
  if (recs.every((r) => (((r.note || {}).text) || "") === text)) return;
  const at = new Date().toISOString();
  recs.forEach((r) => { r.note = text ? { text, status: "noted", by: "you", at } : null; });   // a redraw shows it at once
  Promise.all(recs.map((r) => queueSave(r.id, "note", () => api.verify(r.id, { status: "noted", notes: text }))))
    .then(() => maybeOfferRepublish())
    .catch((e) => alert("Couldn't save the table's note: " + e.message));
}
// what the checks and the model's output say about the table, summed over its columns; the cells
// themselves carry the marks
function tableNotesHtml(recs) {
  let html = "";
  const iss = recs.flatMap(recIssues);
  if (iss.length) html += `<div class="issue-note" title="${esc(iss.map((i) => `${i.path}: ${i.message}`).join("\n"))}">⚠ ${iss.length} structural issue${iss.length === 1 ? "" : "s"} in the model output — hover for details</div>`;
  const fs = recs.flatMap(recFindings).filter((f) => f.severity !== "info");
  if (fs.length) {
    const errs = fs.filter((f) => f.severity === "error").length, byCode = new Map();
    for (const f of fs) { const k = `${f.check}|${f.code}`; if (!byCode.has(k)) byCode.set(k, { f, n: 0 }); byCode.get(k).n += 1; }
    const top = [...byCode.values()].sort((a, b) => b.n - a.n);
    html += `<div class="check-note ${errs ? "cf-error" : "cf-warn"}" title="${esc(fs.map((f) => `${f.path || ""} — ${f.check}: ${f.message}`).join("\n"))}">`
      + `✗ ${fs.length} check finding${fs.length === 1 ? "" : "s"} in this table${errs ? ` (${errs} error${errs === 1 ? "" : "s"})` : ""} — `
      + esc(top.slice(0, 2).map(({ f, n }) => `${n > 1 ? `${n}× ` : ""}${f.check}: ${f.message}`).join(" · ")) + `${top.length > 2 ? " · …" : ""} · marked on the cells</div>`;
  }
  return html;
}
// What a joint workflow's review asks of the open paper's entries — the fields its validation
// checks (workflow `asks`, per linked dataset) — else null: every field.
function asksFor() {
  const d = DOCS.find((x) => x.document_id === DOCID);
  const f = d && d._ds ? ASKS[d._ds] : null;
  return Array.isArray(f) ? f : null;
}
// display.sheet.target: the rows a column is about — a table's rows by row index, or row labels
function sheetTargets(r, S) {
  const v = S.target ? (r.field_values || {})[S.target] : null;
  if (!Array.isArray(v)) return [];
  const cols = (((VM.fieldIndex.get(S.target) || {}).field || {}).columns || []).map((c) => (typeof c === "string" ? c : c.name));
  const lab = cols.find((n) => n !== S.row_index && n !== "why") || "name";
  return v.map((t) => (t && typeof t === "object" ? { idx: t[S.row_index] ?? null, label: t[lab] ?? null, why: t.why || "" } : { idx: null, label: t, why: "" }));
}
function isTarget(r, c, S) {
  const type = S.row_type ? String(c[S.row_type] ?? "") : "";
  if (SHEET_SUB.has(type)) return null;
  return sheetTargets(r, S).find((t) => (t.idx != null && c[S.row_index] != null ? +t.idx === +c[S.row_index] : t.label != null && sheetNorm(t.label) === sheetNorm(c[S.row_label]))) || null;
}
// One line per column of the table for what the workflow asks besides the cells: the target
// regressor picked from the column's coefficient rows, each other asked field editable in place.
function askedHtml(rec, ask) {
  const S = sheetSpec(), eopts = { editable: !RO };
  const defs = ask.map((n) => VM.fieldIndex.get(n)).filter((x) => x && x.scope === "entry").map((x) => x.field);
  if (!defs.length) return "";
  const rows = sheetBlocks(rec, S).flatMap((b) => b.recs.map((r) => {
    const fv = r.field_values || {};
    const name = [S.column && fv[S.column], b.label].filter((x) => x != null && String(x).trim() !== "").map(String).join(" · ");
    return `<tr data-rid="${esc(r.id)}"${r.id === rec.id ? ' class="tc-me"' : ""}><th>${esc(name || entryTitle(VM, r, r.entry_index))}</th>`
      + defs.map((f) => `<td>${f.name === S.target ? targetPick(r, S) : renderFields([f], fv, "", eopts)}</td>`).join("")
      + (RO ? "" : `<td><button type="button" class="tc-coldel" title="delete this column — a column the extraction invented or doubled; it cannot be undone">✕</button></td>`) + `</tr>`;
  })).join("");
  return `<div class="tc-ask"><div class="tc-askcap">Per column <span class="muted">· what the review checks besides the cells</span></div>`
    + `<table class="tc-asktab"><thead><tr><th>Column</th>${defs.map((f) => `<th title="${esc(f.help || "")}">${esc(f.label || formatKey(f.name))}</th>`).join("")}${RO ? "" : "<th></th>"}</tr></thead>`
    + `<tbody>${rows}</tbody></table></div>`;
}
// A column may be about several coefficients (a treatment and its interaction): each target is a
// select of its own over the column's coefficient rows — another row replaces that target, the
// first option takes it out — and "＋ another…", the last option, opens one more select under them.
// A row that is a target already is offered by its own select only, so no row is named twice.
function targetPick(r, S) {
  const opts = sheetCells(r, S).map((c, i) => ({ c, i }))
    .filter(({ c }) => String(c[S.row_label] ?? "").trim() !== "" && (!S.row_type || sheetNorm(c[S.row_type]) === "coefficient"));
  const ts = sheetTargets(r, S);
  // the option each target sits on; -1: it names no coefficient row of this column
  const at = ts.map((cur) => opts.findIndex(({ c }) => { const t = isTarget(r, c, S); return t && t.idx === cur.idx && t.label === cur.label; }));
  // a select's rows: its own target's, and those no target sits on
  const rows = (k) => opts.map(({ c, i }, o) => (o !== at[k] && at.includes(o) ? ""
    : `<option value="${i}"${o === at[k] ? " selected" : ""}>${esc(String(c[S.row_label]))}</option>`)).join("");
  const free = rows(-1), more = !RO && ts.length > 0 && free !== "";
  const pick = (k) => {
    const cur = ts[k] || null;
    return `<div class="tc-tg"><select class="tc-target" data-k="${k}"${RO ? " disabled" : ""} title="${esc(cur && cur.why ? `why: ${cur.why}` : "the coefficient the column is about")}">`
      + `<option value="">${ts.length > 1 ? "— remove —" : "— none —"}</option>`
      + (cur && at[k] < 0 ? `<option selected disabled>${esc(String(cur.label ?? "?"))} (no such row)</option>` : "")
      + rows(k) + (more ? `<option value="__more__">＋ another…</option>` : "") + `</select></div>`;
  };
  return (ts.length ? ts : [null]).map((_, k) => pick(k)).join("")
    + (more ? `<div class="tc-tg" hidden><select class="tc-tgnew" data-k="${ts.length}" title="another target regressor: only when the column's claim rests on several jointly (a treatment and its interaction)">`
      + `<option value="">— which row? —</option>${free}</select></div>` : "");
}
function wireAsked(card) {
  card.querySelectorAll(".tc-asktab tr[data-rid]").forEach((tr) => {
    const r = (DATA.records || []).find((x) => x.id === tr.dataset.rid); if (!r) return;
    linkCells(tr, r);
    wireControls(tr, (path, val) => saveFieldEdit(r, tr, path, val, curVal(r, path)), true);
    const fresh = tr.querySelector(".tc-tgnew"), tgs = tr.querySelectorAll(".tc-target, .tc-tgnew");
    // a pick is saved, then the panel is redrawn: until then the line's selects stand still, since
    // each knows its target by its place in the list and a second pick would land on the wrong one
    const pickTarget = (sel) => { tgs.forEach((el) => (el.disabled = true)); setTarget(r, +sel.dataset.k, sel.value === "" ? null : +sel.value); };
    if (!RO) tr.querySelectorAll(".tc-target").forEach((sel) => (sel.onchange = () => {
      if (sel.value !== "__more__") { pickTarget(sel); return; }
      // "＋ another…" is no target: the select goes back to its own, and the rows not yet a target open under the last
      sel.selectedIndex = [...sel.options].findIndex((o) => o.defaultSelected);
      fresh.parentElement.hidden = false; fresh.focus();
    }));
    if (fresh) {
      fresh.onblur = () => { if (!fresh.disabled) fresh.parentElement.hidden = true; };   // left without a choice, it closes
      fresh.onchange = () => { if (fresh.value !== "") pickTarget(fresh); };
    }
    const del = tr.querySelector(".tc-coldel");
    if (del) del.onclick = async () => {
      if (!confirm(`Delete column ${tr.querySelector("th").textContent.trim()} of this table? Its cells go with it; this cannot be undone.`)) return;
      try { await api.deleteRecord(r.id); await reloadDoc(); }
      catch (e) { alert("delete failed: " + e.message); }
    };
  });
}
// a column's target regressors after a pick: target k replaced by the cell at i (a table row keeps
// its other columns but the reason, which named the old one), taken out when i is null, added when
// k is one past the last; the others kept, in their order. Then the marks are redrawn.
async function setTarget(r, k, i) {
  const S = sheetSpec(), fv = r.field_values || {};
  const old = Array.isArray(fv[S.target]) ? fv[S.target] : [];
  const c = i == null ? null : sheetCells(r, S)[i] || {};
  const def = (VM.fieldIndex.get(S.target) || {}).field || {};
  let row = null;
  if (c) {
    if (def.type === "table") {
      const cols = (def.columns || []).map((x) => (typeof x === "string" ? x : x.name));
      const lab = cols.find((n) => n !== S.row_index && n !== "why") || "name";
      row = { ...(old[k] && typeof old[k] === "object" ? old[k] : {}), [lab]: c[S.row_label], [S.row_index]: c[S.row_index] ?? i };
      if (cols.includes("why")) row.why = null;
    } else row = c[S.row_label];
  }
  const now = old.slice();
  if (row == null) now.splice(k, 1); else now.splice(k, 1, row);
  if (now.length !== old.length || row != null) await saveFieldEdit(r, null, S.target, now, old);
  renderPanel();
}
function columnSectionHtml(rec) {
  const S = sheetSpec(), fv = rec.field_values || {};
  const name = [S.column && fv[S.column], S.panel && fv[S.panel]].filter((x) => x != null && String(x).trim() !== "").map(String).join(" · ");
  const st = rec.verification_status || "unverified";
  return `<div class="tc-col" data-rid="${esc(rec.id)}"><div class="tc-colhead"><span><b>Column ${esc(name || entryTitle(VM, rec, rec.entry_index))}</b>`
    + ` <span class="status ${esc(st)}">${esc(st)}</span>${codingChips(rec)} <span class="muted">· the tinted column; a heading or a cell opens another</span></span>`
    + `<span><button class="histbtn" title="this column's change history">↻ history</button>`
    + (RO ? "" : `<button class="recdel" title="delete this column">🗑</button>`) + `</span></div>`
    + renderEntryBody(rec, { skip: new Set([S.field]), extrasInto: true })
    + `<div class="histbody" hidden></div></div>`;
}
function wireColumnSection(sec, rec) {
  if (!sec) return;
  const hb = sec.querySelector(".histbtn"); if (hb) hb.onclick = () => toggleHistory(sec, rec);
  const rd = sec.querySelector(".recdel"); if (rd) rd.onclick = () => doDeleteRecord(rec);
  sec.querySelectorAll(".subtab").forEach((b) => (b.onclick = () => {
    sec.querySelectorAll(".subtab").forEach((x) => x.classList.toggle("active", x === b));
    sec.querySelectorAll(".subpanel").forEach((p) => p.classList.toggle("hidden", p.dataset.vi !== b.dataset.vi));
  }));
  wireConfBadges(sec);
  linkCells(sec, rec);
  wireControls(sec, (path, val) => saveFieldEdit(rec, sec, path, val, curVal(rec, path)), true);
  wireTableRows(sec, rec, () => renderPanel());
}
// another column opened: the tint moves, the section under the table follows — the table stays,
// so a cell being edited keeps its caret
function selectColumn(card, rid) {
  if (!card || card.dataset.rid === rid) return;
  const idx = (DATA.records || []).findIndex((r) => r.id === rid); if (idx < 0) return;
  const r = DATA.records[idx], S = sheetSpec();
  PANEL_SEL = idx; card.dataset.rid = rid;
  card.querySelectorAll(".sh-me").forEach((el) => el.classList.remove("sh-me"));
  card.querySelectorAll(`td.sh-cell[data-rid="${rid}"]`).forEach((el) => el.classList.add("sh-me"));
  const key = sheetColKey(r, S);
  card.querySelectorAll(".sh-t th[data-key]").forEach((th) => th.classList.toggle("sh-me", th.dataset.key === key));
  card.querySelectorAll(".tc-asktab tr[data-rid]").forEach((tr) => tr.classList.toggle("tc-me", tr.dataset.rid === rid));
  const old = card.querySelector(".tc-col");
  if (old) {
    const tmp = document.createElement("div"); tmp.innerHTML = columnSectionHtml(r);
    const fresh = tmp.firstElementChild; old.replaceWith(fresh); wireColumnSection(fresh, r);
  }
  setContextEvidence(EV.byRecord.get(rid) || []);
}
// one verdict for the table: every column gets it
async function sendVerifyTable(card, recs, status) {
  const btns = card.querySelectorAll(".tc-foot .vbtn");
  btns.forEach((b) => (b.disabled = true));
  try {
    await pendingSaves();                                // an edit made a moment ago lands before the verdict
    const note = ((card.querySelector(".tc-note") || {}).value || "").trim();
    const todo = note ? recs : recs.filter((r) => r.verification_status !== status);   // a note goes on every column
    await Promise.all(todo.map((r) => api.verify(r.id, note ? { status, notes: note } : { status })));
    todo.forEach((r) => { r.verification_status = status; if (note) r.note = { text: note, status, by: "you", at: new Date().toISOString() }; });
    if (todo.length) maybeOfferRepublish();
    refreshNavState();
    if (QUEUE) todo.forEach((r) => queueMark(r, status));
    // on to the next table — unless claims under this one still wait for their verdicts
    const claimsWait = JOINT && claimsForTable(recs).some((c) => !isReviewed(c));
    const moved = !claimsWait && (QUEUE ? queueAdvance() : AUTOADV && nextEntry(true));
    if (!moved) { if (QUEUE) { renderQueueBar(); renderDocTabs(); } renderPanel(); }
  } catch (e) { alert("verify failed: " + e.message); btns.forEach((b) => (b.disabled = false)); }
}
// the text a cell is searched by in the PDF: a printed-table cell ("-1.292***", "(0.382)") by its bare number
function cellText(cell) {
  const t = (cell.textContent || "").trim();
  if (!cell.classList.contains("sh-val") && !cell.classList.contains("sh-sib")) return t;
  const m = /-?\d[\d,]*(\.\d+)?/.exec(t.replace(/−/g, "-").replace(/[()[\]*†‡§]/g, " "));
  return m ? m[0] : t;
}

function wirePanelHead() {
  const ct = $("#chaintoggle"); if (ct) ct.onclick = () => { CHAIN_OFF = !CHAIN_OFF; renderPanel(); };
  const dlPick = (fn) => (e) => { e.preventDefault(); $("#dlmenu").open = false; fn(); };   // the Download menu: close it, then save the file
  const dj = $("#dljson"); if (dj) dj.onclick = dlPick(downloadJSON);
  const dc = $("#dlcsv"); if (dc) dc.onclick = dlPick(downloadCSV);
  document.querySelectorAll("#dsdl [data-dl]").forEach((a) => (a.onclick = dlPick(() => downloadDataset(a.dataset.dl))));
  const save = $("#dlsave"); if (save && !PROJECT) save.onclick = doSave;
  syncJobWait();
  const af = $("#addfinding"); if (af) af.onclick = doAddFinding;
  const dd = $("#deldoc"); if (dd) dd.onclick = doDelete;
  const va = $("#viewas"); if (va) va.onchange = () => {            // the owner: one coder's coding, or the record as stored
    const u = new URL(location.href); if (va.value) u.searchParams.set("coder", va.value); else u.searchParams.delete("coder"); location.href = u.toString();
  };
  const rt = $("#rawtoggle"); if (rt) rt.onclick = () => { RAW = !RAW; renderPanel(); };   // absent in a task
  const g = $("#gridtoggle"); if (g) g.onclick = () => { GRID = !GRID; renderPanel(); };
  const tr = $("#triage"); if (tr) tr.onchange = () => {
    TRIAGE = tr.value; try { localStorage.setItem("metalens_triage", TRIAGE); } catch { /* */ }
    renderPanel();
  };
}

// Cross-record spreadsheet of the current document's records. Rendered in the
// records panel so the PDF stays on the left — clicking a linked cell still jumps
// to (and pinpoint-highlights) its source, exactly like a card value cell.
function renderGridInto(panel) {
  const host = document.createElement("div");
  panel.appendChild(host);
  const order = orderedEntries(VM, EV, DATA.records, TRIAGE, DATA.issues, DATA.findings).map(({ rec }) => rec);
  // a declared preset flattens to the unit display.grid_rows names (entry / sub-entry /
  // table row); a legacy document keeps its sub_views columns
  const specMode = !VM.legacy;
  renderGrid(host, {
    records: order,
    ...(specMode ? { columns: gridColumns(VM), rows: gridRows(VM, order) }
                 : { subViews: (DATA.field_defs && DATA.field_defs.sub_views) || [] }),
    evidenceFor: (rec) => recordEvidence(rec)
      .map(({ ev, i }) => ({ i, page: ev.page, path: stripCore(ev.field_path) })),
    confidenceFor: specMode ? (row) => worstLevel(VM, row.conf || {})
                            : (rec) => worstLevel(VM, rec.confidence || {}),
    levels: VM.levels,
    onCellClick: (rec, col, cov, e) => { if (cov) gridCellClick(e.currentTarget, cov); },
    // a grid edit is the same correction as a card edit: logged with original → final
    onCellEdit: specMode ? (rec, path, val) => saveFieldEdit(rec, null, path, val, curVal(rec, path)) : null,
  });
  host.querySelectorAll(".grid-linked[data-eid]").forEach((td) => {
    const eid = +td.dataset.eid;
    td.addEventListener("mouseenter", () => showEvidence(eid));
    td.addEventListener("mouseleave", () => hideEvidence(eid));
  });
}

// Grid cell → same click-to-source as a card value cell (jump + numeric pinpoint),
// minus the sibling "not found" note (which would break table layout → use a title).
async function gridCellClick(cell, cov) {
  jumpToEvidence(cov.page, cov.i);
  const txt = (cell.textContent || "").trim();
  if (!NUM_RE.test(txt)) return;
  try {
    const r = await api.locateValue(DATA.document_id, txt.replace(/%$/, ""), cov.page);
    if (r.no_pdf) return;
    if (r.found) flashRects(r.page || cov.page, r.rects);
    else cell.title = "This exact number isn't in the source PDF text — it may be rounded, transformed, or computed. Not necessarily wrong.";
  } catch { /* best-effort */ }
}

async function doDelete() {
  if (!confirm(DATA.view_of ? "Delete your view of this paper: the PDF you added and its page images? The paper stays in its dataset."
    : "Delete this document, its records, and its stored PDF + page images? This cannot be undone.")) return;
  // a reader's own copy: back to the paper in its dataset
  const back = DATA.view_of && DATA.view_of.document_id ? `/workspace?doc=${encodeURIComponent(DATA.view_of.document_id)}` : "/workspace";
  try { await api.deleteDocument(DATA.document_id); location.href = back; }
  catch (e) { alert("delete failed: " + e.message); }
}

// re-fetch the sidebar counts + the current document after a record add/delete
// the papers in view, fetched as init() fetches them: a joint queue's or a workflow dataset's
// sides tagged with their dataset (so a paper keeps its partners), else the dataset's documents
async function fetchDocs() {
  if (QUEUE && (QUEUE.datasets || []).length > 1) {
    const lists = await Promise.all(QUEUE.datasets.map((ds) => api.documents({ dataset: ds }).then((r) => (r.documents || []).map((d) => ({ ...d, _ds: ds }))).catch(() => [])));
    return lists.flat();
  }
  if (PROJECT_MEMBERS) return workflowDocs();
  return (await api.documents(PROJECT ? { dataset: PROJECT } : {})).documents || [];
}
// a queue: only its documents, in draw order; a joint stage's as one entry per paper
function queueOrder() {
  if (!QUEUE) return;
  const order = new Map((QUEUE.documents || []).map((d, k) => [d.document_id, k]));
  DOCS = DOCS.filter((d) => order.has(d.document_id)).sort((a, b) => order.get(a.document_id) - order.get(b.document_id));
  if ((PROJECT_MEMBERS || (QUEUE.datasets || []).length > 1) && !DOCS.some((d) => d.partners)) DOCS = jointDocs(DOCS);
}
async function reloadDoc() {
  try { DOCS = await fetchDocs(); queueOrder(); } catch { /* */ }
  renderDocTabs();
  await load(DOCID);
}

async function doDeleteRecord(rec) {
  if (!confirm(`Delete ${VM.entries.label.toLowerCase()} "${entryTitle(VM, rec, rec.entry_index)}"? This cannot be undone.`)) return;
  try { await api.deleteRecord(rec.id); await reloadDoc(); }
  catch (e) { alert("delete failed: " + e.message); }
}

// Copy an entry (the stages layout): a new entry with this one's cells and the rows of the children
// the stages show (arms, outcomes …), a deep copy; children no stage shows (result rows) start
// empty, since they belong to the original; the entry's auto id continues the series (T3 after
// T2). The same work given to another sample, or a task with the same arms, is then edited, not
// rebuilt.
async function doCopyRecord(rec) {
  const fv = JSON.parse(JSON.stringify(rec.field_values || {}));
  const stages = ((stagesSpec() || {}).stages || []);
  const shown = new Set(stages.flatMap((s) => (s.children || []).map((c) => c.key).concat(s.child ? [s.child] : [])));
  for (const ch of VM.entries.children || []) if (!shown.has(ch.key) && Array.isArray(fv[ch.key])) fv[ch.key] = [];
  const es = entryStage();
  const ai = es ? stageEntryAutoId(es.stage) : null;
  if (ai) Object.assign(fv, ai);
  try {
    await api.addRecord(DATA.document_id, { field_values: fv });
    if (es) STAGE = es.index;
    await reloadDoc();
  }
  catch (e) { alert("copy failed: " + e.message); }
}

// Add a manual entry: seed a COMPLETE blank form from the preset's declaration (typed
// blanks: [] for tables / sub-entries / multi, null for booleans) so its cells are
// immediately editable; edits route through the verify layer.
async function doAddFinding(extra) {
  const template = VM.legacy ? {} : seedEntry(VM);
  // in the staged layout the new entry shows on the entries stage: go there, and give it that
  // stage's auto id — whichever button added it (the head's "＋" is on every stage, where a
  // card added from the study-design stage was created but not seen)
  const es = stagesOpen() ? entryStage() : null;
  if (es && !(extra && extra.constructor === Object)) extra = stageEntryAutoId(es.stage);
  if (extra && extra.constructor === Object) Object.assign(template, extra);   // a stage's auto id; a click event is not one
  if (VM.legacy) {
    const views = (DATA.field_defs && DATA.field_defs.sub_views) || [];
    views.forEach((v) => (v.include_keys || []).forEach((k) => { if (!(k in template)) template[k] = ""; }));
    (DATA.records || []).forEach((r) => {
      for (const [k, v] of Object.entries(r.field_values || {})) {
        if (k === "evidence" || k === "extraction_confidence" || k === "confidence" || (k in template)) continue;
        template[k] = (v && typeof v === "object") ? (Array.isArray(v) ? [] : {}) : "";
      }
    });
  }
  try {
    await api.addRecord(DATA.document_id, { field_values: template });
    if (es) STAGE = es.index;
    await reloadDoc();
    // the new entry opens: the last one, in a panel that shows one entry at a time
    const recs = DATA.records || [];
    if (recs.length > 1 && !es && !GRID && !RAW) { PANEL_SEL = recs.length - 1; renderPanel(); selectEntry(PANEL_SEL); }
  }
  catch (e) { alert("add failed: " + e.message); }
}
// the stage that holds the entries' own fields (where a new entry appears as a card)
function entryStage() {
  const stages = ((stagesSpec() || {}).stages || []);
  const index = stages.findIndex((s) => Array.isArray(s.fields));
  return index < 0 ? null : { index, stage: stages[index] };
}

// Save ALL in-scope documents (the whole round), not just the highlighted one.
// Only offered outside a project (a project's docs are already in a dataset).
async function doSave() {
  const b = $("#dlsave");
  // Save EVERY paper in view — the loaded docs, PLUS any of this round's jobs that have
  // finished (their document may not have been pulled into DOCS yet), plus the one on
  // screen. Relying on the DOCS snapshot alone is why a just-finished sibling was missed.
  const nrecOf = new Map(DOCS.map((d) => [d.document_id, d.n_records || 0]));
  if (DATA && DATA.document_id) nrecOf.set(DATA.document_id, (DATA.records || []).length);
  const ids = [...new Set([
    ...DOCS.map((d) => d.document_id),
    ...Object.values(JOBS).filter((j) => j.status === "complete" && j.document_id).map((j) => j.document_id),
    ...(DATA && DATA.document_id ? [DATA.document_id] : []),
  ].filter(Boolean))];
  if (!ids.length) { alert("Nothing to save yet."); return; }
  const screened = ids.filter((id) => !((nrecOf.get(id) || 0) > 0)).length;
  if (screened && !confirm(`${screened} of ${ids.length} paper(s) have no extracted records.\n`
      + `They'll be kept as "screened — no records" so the dataset records that they were attempted. Continue?`)) return;
  b.disabled = true;
  try {
    // record the recipe (schema/preset + model + the exact prompt) so re-opening the
    // dataset can add papers with the same preset without re-choosing it.
    const model = (DATA.records || []).map((r) => r.extraction && r.extraction.model).find(Boolean) || null;
    const recipe = { schema_id: DATA.schema_id || null, model, prompt: DATA.prompt || null };
    // no dialog here: the papers are bundled and the overview opens; naming and keeping it happen there
    const base = ids.length > 1 ? `${ids.length} papers` : ((DATA.paper && DATA.paper.title) || (DATA.filename || "").replace(/\.pdf$/i, ""));
    const ds = await saveToWorkspace(ids, { defaultName: base, recipe, silent: true });
    if (ds) {
      if (ds.failed) alert(`${ds.failed} paper(s) could not be included; the rest are in the overview.`);
      location.href = `/dataset?id=${encodeURIComponent(ds.id)}&saved=1`;   // overview: name it, audit report, export, publish
    } else b.disabled = false;
  } catch (e) { alert("save failed: " + e.message); b.disabled = false; }
}

function wireCard(card, rec) {
  const hb = card.querySelector(".histbtn:not(.tracebtn)");
  if (hb) hb.onclick = () => toggleHistory(card, rec);
  const tb = card.querySelector(".tracebtn");
  if (tb) tb.onclick = () => toggleTrace(card, rec);
  const rd = card.querySelector(".recdel");
  if (rd) rd.onclick = () => doDeleteRecord(rec);
  card.querySelectorAll(".subtab").forEach((b) => (b.onclick = () => {
    const vi = b.dataset.vi;
    card.querySelectorAll(".subtab").forEach((x) => x.classList.toggle("active", x === b));
    card.querySelectorAll(".subpanel").forEach((p) => p.classList.toggle("hidden", p.dataset.vi !== vi));
    const rb = card.querySelector(`.subpanel[data-vi="${vi}"] .runsbody`);
    if (rb && !rb.dataset.loaded) loadRuns(rb, rec);
  }));
  wireConfBadges(card);
  wireSiblingLinks(card);
  if (VM.legacy) linkValueCells(card, recordEvidence(rec));
  else linkCells(card, rec);
  // a candidate chip: the value one or more runs produced instead — adopting it is a
  // correction like any edit (original = the merged value, final = the chip)
  if (!RO) card.querySelectorAll(".rv-cand:not([disabled])").forEach((b) => (b.onclick = async () => {
    let val; try { val = JSON.parse(b.dataset.value); } catch { val = b.dataset.value; }
    await saveFieldEdit(rec, card, b.dataset.path, val, curVal(rec, b.dataset.path));
    rerenderCard(card, rec);
  }));
  if (!RO) card.querySelectorAll(".vbtn").forEach((b) =>
    (b.onclick = () => sendVerify(card, rec, clickedVerdict(rec, b.dataset.status))));
  wireMarkChips(card, rec);
  // free-text/number cells + typed dropdown & multi-select controls → the verify layer
  const rv = criteriaSpec();
  const blindCalls = rv && rv.blind ? new Set((rv.criteria || []).map((c) => c.call)) : null;
  wireControls(card, (path, val) => {
    const orig = curVal(rec, path);
    const saved = saveFieldEdit(rec, card, path, val, orig);
    saved.then(() => sheetFollow(rec, card, path, val, orig));      // after the text itself, so the history reads in order
    if (blindCalls && blindCalls.has(path)) saved.then(() => rerenderCard(card, rec));   // the model's side appears once the call is made
    return saved;
  }, true);
  wireTableRows(card, rec);
  wireSheet(card, rec);
}

// Re-render one card in place after a structural edit (a table row added or removed),
// keeping whichever tab the coder had open.
function rerenderCard(card, rec) {
  if (card.classList.contains("tcard")) { renderPanel(); return document.querySelector(".tcard") || card; }
  const active = card.querySelector(".subtab.active");
  const tmp = document.createElement("div");
  renderRecordCard(tmp, rec);
  const fresh = tmp.firstElementChild;
  card.replaceWith(fresh);
  if (active) {
    const b = [...fresh.querySelectorAll(".subtab")].find((x) => x.dataset.vi === active.dataset.vi);
    if (b) b.click();
  }
  return fresh;
}

// ＋ row / ✕ on a typed table (factor loadings, correlations, …) and on a sub-entry list (an
// arm, a result): the paper may report a row the model missed — a whole factor, say — and a
// coder must be able to put it in. Both go through the verify layer as corrections, like every
// other edit. `rerender` redraws the view after the save: the card itself by default, the whole
// panel for a layout whose cells are not inside a record card.
function wireTableRows(card, rec, rerender = () => rerenderCard(card, rec), fill = null) {
  card.querySelectorAll(".rv-addrow").forEach((b) => (b.onclick = async () => {
    const path = b.dataset.path;
    if (!rec.field_values) rec.field_values = {};
    const cur = getByPath(rec.field_values, path);
    const rows = Array.isArray(cur) ? cur : [];
    const blank = JSON.parse(b.dataset.blank || "{}");
    if (fill) Object.assign(blank, fill(path, rows) || {});          // a stage's auto id, from the rows as they stand
    rows.push(blank);
    if (!Array.isArray(cur)) setByPath(rec.field_values, path, rows);
    try {
      await saveWholeRecord(rec, [{ field_path: `${path}[${rows.length - 1}]`, original_value: null, final_value: "(row added)" }]);
      maybeOfferRepublish();
      rerender();
      // inside a quoted attribute selector the brackets are literal — no escaping
      const first = document.querySelector(`#panelbody [data-rid="${rec.id}"] [data-path^="${path}[${rows.length - 1}]."]`);
      if (first && first.focus) first.focus();
    } catch (e) {
      // the row never reached the server: take it back, or it would sit on screen until the
      // next reload and look like a row that cannot be saved
      rows.pop(); if (!Array.isArray(cur)) setByPath(rec.field_values, path, cur);
      rerender();
      alert(saveProblem("add a row", e));
    }
  }));
  card.querySelectorAll(".rv-rowdel").forEach((b) => (b.onclick = async () => {
    const path = b.dataset.path, i = Number(b.dataset.row);
    const rows = getByPath(rec.field_values || {}, path);
    if (!Array.isArray(rows) || !(i in rows)) return;
    const row = rows[i];
    const label = row && typeof row === "object"
      ? Object.entries(row).filter(([k, x]) => !k.startsWith("_") && x !== null && x !== undefined && x !== "")
          .slice(0, 3).map(([, x]) => String(x)).join(" · ") || "this row"
      : String(row);
    if (!confirm(`Remove ${label}? The change is logged in the record's history.`)) return;
    const live = getByPath(rec.field_values, path);
    live.splice(i, 1);
    try {
      await saveWholeRecord(rec, [{ field_path: `${path}[${i}]`, original_value: label, final_value: "(row removed)" }]);
      maybeOfferRepublish(); rerender();
    } catch (e) { live.splice(i, 0, row); alert(saveProblem("remove the row", e)); }
  }));
}

// What to tell the coder when a change is refused. The server's 403 says who may change an entry's
// values — its owner — and that is worth more than a status code: a reviewer on someone else's
// dataset may verify, flag and note, but every value change is the owner's to make.
function saveProblem(what, e) {
  const msg = String(e && e.message || e);
  if (/^403\b/.test(msg)) return `Couldn't ${what}: only the owner of this dataset can change an entry's values. You can still verify, flag or note it.`;
  if (/^401\b/.test(msg)) return `Couldn't ${what}: sign in first.`;
  return `Couldn't ${what}: ${msg.replace(/^\d{3}\s+/, "")}`;
}

// A structural edit (a row added or removed) replaces the whole record — taken from the
// page's copy when its turn in the queue comes, so it carries every cell edit before it.
function saveWholeRecord(rec, diff) {
  const after = [...(PENDING.get(rec.id) || [])];
  return track(rec.id, `${rec.id}|*`, Promise.allSettled(after).then(() => api.verify(rec.id, {
    status: "corrected", diff, field_values: JSON.parse(JSON.stringify(rec.field_values || {})) })));
}

// A badge's notes open on click — the notes are what tell the coder what to check.
function wireConfBadges(root) {
  root.querySelectorAll("button.conf-badge").forEach((b) => (b.onclick = () => {
    const notes = b.nextElementSibling;
    if (!notes || !notes.classList.contains("conf-notes")) return;
    notes.hidden = !notes.hidden;
    b.setAttribute("aria-expanded", String(!notes.hidden));
  }));
}

// The verdict a click on a verdict button asks for: the button's own — or, when the record
// already carries that verdict, its withdrawal. A lit flag is unflagged, a lit verify unverified:
// the record returns to the unreviewed pool (the events stay, as history — the server's rule).
// Without this a flag could never be taken back except by marking the entry verified.
function clickedVerdict(rec, status) {
  return rec.verification_status === status ? "unverified" : status;
}

async function sendVerify(card, rec, status, notes) {
  card.querySelectorAll(".vbtn").forEach((b) => (b.disabled = true));
  try {
    await api.verify(rec.id, notes === undefined ? { status } : { status, notes });
    if (notes !== undefined) rec.note = notes ? { text: notes, status, by: "you", at: new Date().toISOString() } : null;
    maybeOfferRepublish();
    rec.verification_status = status;
    setStatus(card, status);
    refreshNavState(); renderMarksBlock();
    if (status === "unverified") return;       // a withdrawal is not a step forward: the queue does not move on, nor the entry
    if (QUEUE) { queueVerdict(rec, status); return; }
    if (AUTOADV && (DATA.records || []).length > 1) nextEntry(true);
  }
  catch (e) { alert("verify failed: " + e.message); }
  finally { card.querySelectorAll(".vbtn").forEach((b) => (b.disabled = false)); }
}

// keep the nav dots + progress in step without re-rendering the whole panel
function refreshNavState() {
  const pr = docProgress();
  const el = $(".progress");
  if (el) {
    el.classList.toggle("done", pr.done);
    el.textContent = progressText(pr);
  }
  document.querySelectorAll(".rnav-tab[data-sel]").forEach((b) => {
    if (b.dataset.sel === "paper") return;
    const rec = (DATA.records || [])[+b.dataset.sel]; if (!rec) return;
    const dot = b.querySelector(".st-dot"); if (dot) dot.className = `st-dot ${rec.verification_status}`;
  });
  const me = DOCS.find((d) => d.document_id === DOCID);
  if (me) {
    const recs = DATA.records || [];
    me.n_verified = recs.filter((r) => r.verification_status === "verified").length;
    me.n_flagged = recs.filter((r) => r.verification_status === "flagged").length;
    const pd = JOINT && (me.partners || []).find((x) => x.document_id === JOINT.doc.document_id);
    if (pd) {
      const cs = jointRecs();
      pd.n_verified = cs.filter((r) => r.verification_status === "verified").length;
      pd.n_flagged = cs.filter((r) => r.verification_status === "flagged").length;
    }
    const tab = document.querySelector(`#doctabs .doctab[data-id="${DOCID}"]`);
    if (tab) { tab.classList.remove("reviewed", "flagged"); const s = docShade(me); if (s) tab.classList.add(s); }
  }
  const pd = ((PAPER && PAPER.documents) || []).find((d) => d.document_id === DOCID);
  if (pd) {
    const recs = DATA.records || [];
    pd.n_verified = recs.filter((r) => r.verification_status === "verified").length;
    pd.n_flagged = recs.filter((r) => r.verification_status === "flagged").length;
    renderDocBar();
  }
}

// Move to the next entry in triage order (skipping reviewed ones when `unreviewedOnly`); with a
// sheet, to the next TABLE — the columns of the open one are on its card already. True when it moved.
function nextEntry(unreviewedOnly, dir = 1) {
  const recs = DATA.records || [];
  if (recs.length < 2) return false;
  const order = orderedEntries(VM, EV, recs, TRIAGE, DATA.issues, DATA.findings).map(({ i }) => i);
  const cur = typeof PANEL_SEL !== "number" ? -1 : order.indexOf(PANEL_SEL);
  const S = sheetSpec(), here = S && cur >= 0 ? sheetKey(recs[PANEL_SEL], S) : null;
  for (let step = 1; step <= order.length; step++) {
    const j = order[(cur + dir * step + order.length * step) % order.length];
    if (here !== null && sheetKey(recs[j], S) === here) continue;
    const st = recs[j].verification_status;
    if (!unreviewedOnly || (st !== "verified" && st !== "flagged")) { selectEntry(j); return true; }
  }
  return false;
}

// Keyboard flow: j/k next/prev entry, n next unreviewed, v verify, f flag, 1-9 tabs, ? help.
function mountKeys() {
  document.addEventListener("keydown", (e) => {
    if (!DATA || e.metaKey || e.ctrlKey || e.altKey) return;
    const t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|SELECT|TEXTAREA)$/.test(t.tagName))) return;
    if (READER && /^[vfh]$/.test(e.key)) return;             // a reader gives no verdict and makes no mark
    const chain = chainSpec() && !CHAIN_OFF && !GRID && !RAW;
    const staged = stagesSpec() && !CHAIN_OFF && !GRID && !RAW;
    const card = (chain && document.querySelector(".chain-card.cur[data-rid]")) || document.querySelector(".record[data-rid]");
    if (staged && (e.key === "]" || e.key === "[")) { stageStep(e.key === "]" ? 1 : -1); e.preventDefault(); }
    else if (staged && (e.key === "ArrowRight" || e.key === "ArrowLeft")) { stageCursor(STAGE_CUR + (e.key === "ArrowRight" ? 1 : -1)); e.preventDefault(); }
    else if (chain && (e.key === "j" || e.key === "]" || e.key === "k" || e.key === "[")) { chainStep(e.key === "j" || e.key === "]" ? 1 : -1); e.preventDefault(); }
    else if (e.key === "j" || e.key === "]") { nextEntry(false, 1); e.preventDefault(); }
    else if (e.key === "k" || e.key === "[") { nextEntry(false, -1); e.preventDefault(); }
    else if (e.key === "n") { nextEntry(true, 1); e.preventDefault(); }
    else if (e.key === "h") { setMarking(!MARKING); e.preventDefault(); }
    else if (e.key === "/" && $("#pdfsearch-q") && !$("#pdfsearch").hidden) { if (stagesSpec() && !stagePdfOpen()) togglePdf(true, false); $("#pdfsearch-q").focus(); $("#pdfsearch-q").select(); e.preventDefault(); }
    else if (e.key === "v" && card) { const b = card.querySelector('.verify-foot .vbtn[data-status="verified"]') || card.querySelector('.vbtn:not(.jc-v)[data-status="verified"]'); if (b) b.click(); }
    else if (e.key === "f" && card) { const b = card.querySelector('.verify-foot .vbtn[data-status="flagged"]') || card.querySelector('.vbtn:not(.jc-v)[data-status="flagged"]'); if (b) b.click(); }
    else if (/^[1-9]$/.test(e.key) && card) { const b = card.querySelectorAll(".subtab")[+e.key - 1]; if (b) b.click(); }
    else if (e.key === "?") {
      const old = $(".kbd-help"); if (old) { old.remove(); return; }
      const h = document.createElement("div"); h.className = "kbd-help";
      h.innerHTML = `<b>Keys</b> · <kbd>j</kbd>/<kbd>k</kbd> next/prev entry · <kbd>n</kbd> next unreviewed · <kbd>v</kbd> verify / unverify · <kbd>f</kbd> flag / unflag · <kbd>1</kbd>–<kbd>9</kbd> tab${staged ? " · <kbd>]</kbd>/<kbd>[</kbd> next/prev stage · <kbd>→</kbd>/<kbd>←</kbd> next/prev item" : ""} · <kbd>h</kbd> mark sentences · <kbd>/</kbd> search the PDF · <kbd>?</kbd> close`
        + `<br><label style="font-size:12px"><input type="checkbox" id="kbd-auto"${AUTOADV ? " checked" : ""}/> auto-advance after verify / flag</label>`;
      document.body.appendChild(h);
      $("#kbd-auto").onchange = (ev) => { AUTOADV = ev.target.checked; try { localStorage.setItem("metalens_autoadvance", AUTOADV ? "1" : "0"); } catch { /* */ } };
    }
  });
}

// Confirm a screened (0-record) paper genuinely has no entries — verify its sentinel.
function confirmNoRecords(btn) {
  if (!DATA._sentinel) return;
  btn.disabled = true;
  api.verify(DATA._sentinel.id, { status: "verified" })
    .then(() => { DATA._sentinel.verification_status = "verified"; renderPanel(); })
    .catch((e) => { btn.disabled = false; alert("save failed: " + e.message); });
}

function setStatus(card, status) {
  const badge = card.querySelector(".status");
  badge.textContent = status; badge.className = `status ${status}`;
  card.querySelectorAll(".verify-foot .vbtn").forEach((b) => b.classList.toggle("on", b.dataset.status === status));
}

// ── the chain layout: a preset-declared review of claims as cause → effect edges ────────────
// Declared by display.review (layout "chain"): which entry fields are the two ends and the sign,
// which fields hold the quotes (abstract, introduction), which child holds the results that carry
// the claim. Drawn per paper: a small graph of its claims, then one card per claim with the quotes
// (each a jump into the PDF), the results with the cross-check verdict, and OK / Flag.
function chainSpec() {
  const rv = VM && !VM.legacy && VM.spec && VM.spec.display ? VM.spec.display.review : null;
  return rv && rv.layout === "chain" ? rv : null;
}
function criteriaSpec() {
  const rv = VM && !VM.legacy && VM.spec && VM.spec.display ? VM.spec.display.review : null;
  return rv && rv.layout === "criteria" ? rv : null;
}
// "AI as the treatment: why changed" next to the "AI as the treatment" row reads "why changed"
const shortLabel = (f, call) => { const l = f.label || formatKey(f.name), c = call.label || formatKey(call.name); return l.startsWith(c + ":") ? l.slice(c.length + 1).trim() : l; };
const certaintyWord = (p) => { const c = Math.abs(p - 0.5) * 2; return c >= 0.8 ? "certain" : c >= 0.4 ? "fairly certain" : "uncertain"; };

// display.review.layout "criteria" (a screening): one row per criterion — its label, the call
// (editable, the model's prefill), the model's probability as a chip shaded from green (certain)
// to red (a coin toss) — then the model's reasoning and the quotes for and against the call, each a
// button that jumps to the highlight. The fields the layout names follow; everything else folds.
function renderCriteriaBody(rec, rv) {
  const fv = rec.field_values || {}, eopts = { editable: true };
  // the evidence source labels of each side: a string or a list; "questioning" is read as against
  const lower = (x) => (Array.isArray(x) ? x : [x]).map((s) => String(s).toLowerCase());
  const sides = { for: ["supporting"], against: ["contradictory", "questioning"], ...(rv.sides || {}) };
  const forL = lower(sides.for), agL = lower(sides.against);
  const blind = !!rv.blind;
  const mixed = rv.quotes === "mixed";          // no sides, no labels: the quotes alone, in a fixed random order
  // a small seeded shuffle, so the order is random but the same every time this record is drawn
  const shuffled = (list, seed) => { let x = 0; for (const ch of String(seed)) x = (x * 31 + ch.charCodeAt(0)) >>> 0;
    const out = list.slice(); for (let i = out.length - 1; i > 0; i--) { x = (x * 1664525 + 1013904223) >>> 0; const j = x % (i + 1); [out[i], out[j]] = [out[j], out[i]]; } return out; };
  const def = (n) => { const x = n && VM.fieldIndex.get(n); return x && x.scope === "entry" ? x.field : null; };
  const used = new Set();
  // both sides are always listed, so an empty one is read as "the model quoted nothing against it",
  // not as a list that failed to render
  const quoteList = (label, title, list, always) => list.length ? `<div class="cr-side cr-${label}"><b>${title}</b><ul class="rv-iquotes">`
    + list.map(({ i, ev }) => `<li><button type="button" class="ev-cite rv-iq" data-eids="${i}" data-page="${ev.page || 1}" title="show in the PDF">p. ${ev.page || "?"}</button> <span class="rv-qt">“${esc(ev.snippet || "")}”</span></li>`).join("") + `</ul></div>`
    : always ? `<div class="cr-side cr-${label} cr-empty"><b>${title}</b><span class="muted">none quoted</span></div>` : "";
  const rows = (rv.criteria || []).map((c) => {
    const f = def(c.call); if (!f) return "";
    [c.call, c.probability, c.reasoning, c.overturn, ...(c.hidden || [])].forEach((n) => n && used.add(n));
    const p = c.probability && fv[c.probability] != null && fv[c.probability] !== "" ? Number(fv[c.probability]) : NaN;
    // blind: the coder calls first; the model's probability, reasoning and the why-differ field appear after
    const called = fv[c.call] != null && fv[c.call] !== "";
    const veiled = blind && !called;
    const chip = veiled ? `<span class="cr-p cr-veiled" title="the model's probability appears once you have made your call">?</span>`
      : Number.isFinite(p) ? `<span class="cr-p" style="--cert:${Math.min(1, Math.abs(p - 0.5) * 2).toFixed(2)}" title="the model's probability that the criterion is met: ${p.toFixed(2)} — ${certaintyWord(p)}">${p.toFixed(2)}</span>` : "";
    const reason = veiled ? null : (c.reasoning ? fv[c.reasoning] : null);
    const ot = veiled ? null : def(c.overturn);
    const quotes = (EV.exact.get(`${rec.id}|${c.call}`) || []).map((i) => ({ i, ev: DATA.evidence[i] || {} }));
    const src = (q) => String(q.ev.source || "").toLowerCase();
    const ev = mixed ? quoteList("mixed", "Quotes", shuffled(quotes, `${rec.id}|${c.call}`), true)
      : quoteList("for", "Supports", quotes.filter((q) => forL.includes(src(q))), true) + quoteList("against", "Contradicts", quotes.filter((q) => agL.includes(src(q))), true)
      + quoteList("other", "Quotes", quotes.filter((q) => !forL.includes(src(q)) && !agL.includes(src(q))));
    return `<div class="cr" data-field="${esc(c.call)}"${f.confidence ? ` data-group="${esc(f.confidence)}"` : ""}>
      <div class="cr-head"><div class="cr-label" title="${esc(f.help || "")}">${esc(f.label || formatKey(f.name))}</div>
        <div class="cr-call">${renderFields([f], fv, "", eopts)}</div>${chip}
        ${ot ? `<div class="cr-ot" title="${esc(ot.help || "")}"><span class="muted">${esc(shortLabel(ot, f))}</span>${renderFields([ot], fv, "", eopts)}</div>` : ""}</div>
      ${veiled ? `<div class="cr-reason cr-veiled-note">Your call first: the model's probability and reasoning appear once you have chosen.</div>` : ""}
      ${reason != null && String(reason).trim() ? `<div class="cr-reason">${esc(String(reason))}</div>` : ""}
      <div class="cr-ev">${ev}</div></div>`;
  }).join("");
  const shown = new Set();
  const after = (rv.fields || []).map(def).filter(Boolean);
  after.forEach((f) => used.add(f.name));
  const rest = ((VM.entries && VM.entries.fields) || []).filter((f) => !used.has(f.name));
  return `<div class="subpanels"><div class="subpanel" data-vi="0"><div class="cr-list">${rows}</div>`
    + (after.length ? `<div class="rv-root cr-after">${after.map((f) => renderFields([f], fv, "", eopts) + inlineEvidence(rec, f, shown)).join("")}</div>` : "")
    + (rest.length ? `<details class="cr-more"><summary>More <span class="muted">(${rest.length} field${rest.length === 1 ? "" : "s"})</span></summary><div class="rv-root">${renderFields(rest, fv, "", eopts)}</div></details>` : "")
    + `</div></div>`;
}
const SIGN_CLASS = { "+": "cs-plus", "-": "cs-minus", "0": "cs-zero", "mixed": "cs-mixed" };
const SIGN_GLYPH = { "+": "+", "-": "−", "0": "0", "mixed": "±" };

async function loadChainAux(docId) {
  const ds = PROJECT || ((DATA.records || [])[0] || {}).dataset_id || null;
  if (!ds) { AUX = { dataset: null, cross: null, concepts: null, companion: null }; return; }
  if (AUX.dataset === ds && AUX.cross !== undefined) { /* refresh anyway: verdicts follow edits */ }
  const [cross, vocabs] = await Promise.all([api.crosscheck(ds).catch(() => null), api.vocabularies(ds).catch(() => ({ vocabularies: [] }))]);
  let concepts = null;
  if ((vocabs.vocabularies || []).some((v) => v.status === "committed")) {
    try {
      const t = await api.analysisTable(ds, "entries");
      const at = Object.fromEntries(t.columns.map((c, k) => [c.name, k]));
      concepts = {};
      for (const row of t.rows) {
        const rec = t.records[row.r]; const m = {};
        for (const c of t.columns) if (c.scope === "vocabulary" && c.name.endsWith("_concept")) m[c.name] = row.v[at[c.name]];
        concepts[rec.id] = m;
      }
    } catch { concepts = null; }
  }
  const byKey = {};
  for (const r of (cross && cross.rows) || []) byKey[`${r.record_id}|${r.path}`] = r;
  AUX = { dataset: ds, cross: cross && cross.companion ? byKey : null, concepts, companion: (cross && cross.companion) || null };
  if (DOCID === docId && chainSpec() && !CHAIN_OFF && !GRID && !RAW) {
    renderPanel();
    if (REFOCUS) { focusRecord(REFOCUS); REFOCUS = null; }
  }
}

function chainEdges(rv) {
  const F = rv.edge;
  return (DATA.records || []).filter((r) => (r.field_values || {})[F.from] && (r.field_values || {})[F.to]).map((r) => ({
    rid: r.id, from: String(r.field_values[F.from]).trim(), to: String(r.field_values[F.to]).trim(), sign: r.field_values[F.sign] || "0" }));
}

function renderChainPanel(panel, rv) {
  const pr = docProgress();
  const i = DOCS.findIndex((d) => d.document_id === DOCID);
  const pm = DATA.paper_metadata || DATA.paper || {};
  const title = pm.title || (DOCS[i] || {}).title || (DOCS[i] || {}).filename || "";
  const head = document.createElement("div"); head.className = "chain-head";
  head.innerHTML = `<button type="button" class="chain-nav" data-dir="-1" title="previous paper (←)"${DOCS.length > 1 ? "" : " disabled"}>‹</button>`
    + `<h3 class="chain-title" title="${esc(title)}">${esc(title)}</h3>`
    + `<span class="muted chain-prog">${pr.reviewed} / ${pr.total} reviewed${DOCS.length > 1 ? ` · paper ${i + 1} of ${DOCS.length}` : ""}</span>`
    + `<button type="button" class="chain-nav" data-dir="1" title="next paper (→)"${DOCS.length > 1 ? "" : " disabled"}>›</button>`;
  head.querySelectorAll(".chain-nav").forEach((b) => (b.onclick = () => { const n = DOCS.length; selectDoc(DOCS[(i + (+b.dataset.dir) + n) % n].document_id); }));
  panel.appendChild(head);
  renderChainDag(panel, rv);
  const recs = (DATA.records || []).slice().sort((a, b) => a.entry_index - b.entry_index);
  for (const rec of recs) {
    if (CHAIN_EDIT.has(rec.id)) {
      renderRecordCard(panel, rec);
      const t = panel.lastElementChild && panel.lastElementChild.querySelector(".rectitle");
      if (t) {
        const back = document.createElement("button");
        back.className = "histbtn"; back.textContent = "⛓ chain"; back.title = "back to the chain view of this claim";
        back.onclick = () => { CHAIN_EDIT.delete(rec.id); renderPanel(); };
        t.insertBefore(back, t.querySelector(".histbtn"));
      }
    } else renderChainCard(panel, rec, rv);
  }
  if (!recs.length) panel.insertAdjacentHTML("beforeend", `<p class="muted">No claims were extracted from this paper.</p>`);
  setContextEvidence(null);
}

// The paper's claims as a small graph: nodes are the distinct causes and effects, edges the
// claims, ranked left to right; click an edge to focus its cards.
function renderChainDag(panel, rv) {
  const edges = chainEdges(rv);
  const box = document.createElement("div"); box.className = "chain-dag";
  if (!edges.length) { box.innerHTML = `<p class="muted" style="margin:0">The abstract states no directional causal finding.</p>`; panel.appendChild(box); return; }
  const wrap = (t, n) => { const w = String(t).split(/\s+/), L = []; let c = ""; for (const x of w) { if ((c + " " + x).trim().length > n && c) { L.push(c); c = x; } else c = (c + " " + x).trim(); } if (c) L.push(c); if (L.length > 3) { L.length = 3; L[2] = L[2].replace(/.{0,2}$/, "…"); } return L; };
  const conceptOf = (rid, which) => AUX.concepts && AUX.concepts[rid] ? AUX.concepts[rid][`${rv.edge[which]}_concept`] : null;
  const nodes = new Map();
  for (const e of edges) {
    for (const [key, which] of [[e.from, "from"], [e.to, "to"]]) {
      const k = key.toLowerCase();
      if (!nodes.has(k)) nodes.set(k, { id: k, label: key, lines: wrap(key, 24), concept: conceptOf(e.rid, which) });
      else if (!nodes.get(k).concept) nodes.get(k).concept = conceptOf(e.rid, which);
    }
  }
  const N = [...nodes.values()], E = edges.map((e) => ({ ...e, from: e.from.toLowerCase(), to: e.to.toLowerCase() }));
  const rank = {}; N.forEach((n) => (rank[n.id] = 0));
  for (let it = 0; it < N.length + 1; it++) { let ch = false; for (const e of E) if (e.from !== e.to && rank[e.to] < rank[e.from] + 1 && rank[e.from] + 1 <= 3) { rank[e.to] = rank[e.from] + 1; ch = true; } if (!ch) break; }
  const cols = {}; N.forEach((n) => (cols[rank[n.id]] = cols[rank[n.id]] || []).push(n));
  const ks = Object.keys(cols).map(Number).sort((a, b) => a - b);
  const W = 150, GAPX = 96, GAPY = 12, pos = {};
  ks.forEach((k, ci) => {
    const col = cols[k];
    if (ci > 0) { col.forEach((n) => { const ys = E.filter((e) => e.to === n.id && pos[e.from]).map((e) => pos[e.from].cy); n.bc = ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : 1e6; }); col.sort((a, b) => a.bc - b.bc); }
    else col.sort((a, b) => a.label.localeCompare(b.label));
    let y = 8; col.forEach((n) => { const h = 14 * n.lines.length + 12; pos[n.id] = { x: 8 + ci * (W + GAPX), y, w: W, h, cy: y + h / 2 }; y += h + GAPY; }); cols[k].H = y;
  });
  const H = Math.max(...ks.map((k) => cols[k].H)) + 4, WW = 8 + ks.length * (W + GAPX) - GAPX + 16;
  ks.forEach((k) => { const off = (H - cols[k].H) / 2; cols[k].forEach((n) => { pos[n.id].y += off; pos[n.id].cy += off; }); });
  const pair = {}; E.forEach((e) => (pair[`${e.from}>${e.to}`] = pair[`${e.from}>${e.to}`] || []).push(e));
  const outN = {}, inN = {}; E.forEach((e) => { outN[e.from] = (outN[e.from] || 0) + 1; inN[e.to] = (inN[e.to] || 0) + 1; }); const slot = {};
  const bez = (t, a, b, c, d) => { const u = 1 - t; return u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * d; };
  let svg = `<svg class="chain-svg" viewBox="0 0 ${WW} ${H}" width="${WW}" height="${H}"><defs>`
    + Object.entries(SIGN_CLASS).map(([, cls]) => `<marker id="ah-${cls}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path class="${cls}" d="M0,0 L10,5 L0,10 z"/></marker>`).join("") + `</defs>`;
  for (const e of E) {
    const a = pos[e.from], b = pos[e.to]; if (!a || !b) continue;
    const cls = SIGN_CLASS[e.sign] || "cs-zero", sib = pair[`${e.from}>${e.to}`], off = (sib.indexOf(e) - (sib.length - 1) / 2) * 16;
    let d, mx, my;
    if (rank[e.to] > rank[e.from]) {
      const x1 = a.x + a.w, y1 = a.cy + off * .4, x2 = b.x - 2, y2 = b.cy + off * .4, c = (x2 - x1) * .5;
      d = `M${x1},${y1} C${x1 + c},${y1 + off} ${x2 - c},${y2 + off} ${x2},${y2}`;
      const nearTarget = (outN[e.from] || 0) >= (inN[e.to] || 0), sk = nearTarget ? `t:${e.to}` : `s:${e.from}`, k = slot[sk] = (slot[sk] || 0) + 1;
      const t = nearTarget ? Math.max(.5, .96 - .2 * k) : Math.min(.5, .04 + .2 * k);
      mx = bez(t, x1, x1 + c, x2 - c, x2); my = bez(t, y1, y1 + off, y2 + off, y2);
    } else {
      const x1 = a.x + a.w, y1 = a.cy, x2 = b.x + b.w + 2, y2 = b.cy + 6, r = 54 + Math.abs(off);
      d = `M${x1},${y1} C${x1 + r},${y1} ${x2 + r},${y2} ${x2},${y2}`; mx = Math.max(x1, x2) + r * .75; my = (y1 + y2) / 2;
    }
    svg += `<g class="chain-e" data-rid="${esc(e.rid)}" data-edge="${esc(`${e.from}|${e.to}|${e.sign}`)}"><title>click to focus this claim</title>`
      + `<path class="${cls} chain-line" d="${d}" marker-end="url(#ah-${cls})"/><path class="chain-hit" d="${d}"/>`
      + `<circle class="${cls} chain-dot" cx="${mx}" cy="${my}" r="8"/><text class="${cls} chain-sign" x="${mx}" y="${my + 4}" text-anchor="middle">${SIGN_GLYPH[e.sign] || "0"}</text></g>`;
  }
  for (const n of N) {
    const q = pos[n.id];
    svg += `<g class="chain-n${n.concept ? "" : " unplaced"}"><title>${esc(n.concept || "not placed in a vocabulary")}</title><rect x="${q.x}" y="${q.y}" width="${q.w}" height="${q.h}" rx="6"/>`
      + n.lines.map((ln, k) => `<text x="${q.x + q.w / 2}" y="${q.y + 16 + k * 14}" text-anchor="middle">${esc(ln)}</text>`).join("") + `</g>`;
  }
  svg += `</svg>`;
  box.innerHTML = `<div class="chain-dagscroll">${svg}</div><div class="chain-legend">`
    + Object.entries(rv.edge.signs || {}).map(([sg, word]) => `<span><i class="${SIGN_CLASS[sg] || "cs-zero"}"></i>${esc(word)}</span>`).join("") + `</div>`;
  box.querySelectorAll(".chain-e").forEach((g) => (g.onclick = (ev) => { ev.stopPropagation(); chainFocus(g.dataset.edge, true); }));
  box.querySelector("svg").onclick = () => chainFocus(null);
  panel.appendChild(box);
}
let CHAIN_FOCUS = null;
function chainFocus(edge, scroll) {
  CHAIN_FOCUS = edge;
  document.querySelectorAll(".chain-e").forEach((g) => { g.classList.toggle("on", edge !== null && g.dataset.edge === edge); g.classList.toggle("dim", edge !== null && g.dataset.edge !== edge); });
  let first = null;
  document.querySelectorAll(".chain-card").forEach((c) => { const on = edge === null || c.dataset.edge === edge; c.classList.toggle("dim", !on); if (on && edge !== null && !first) first = c; });
  if (scroll && first) first.scrollIntoView({ block: "start", behavior: "smooth" });
}
function chainStep(dir) {
  const cards = [...document.querySelectorAll(".chain-card:not(.dim)")]; if (!cards.length) return;
  const cur = cards.findIndex((c) => c.classList.contains("cur"));
  const next = cards[Math.max(0, Math.min(cards.length - 1, cur + dir))];
  document.querySelectorAll(".chain-card").forEach((c) => c.classList.remove("cur"));
  next.classList.add("cur"); next.scrollIntoView({ block: "center", behavior: "smooth" });
}

// a quote as the card shows it: verbatim, with the page it was found on as a jump into the PDF
function chainQuote(rec, field, text) {
  const hit = text ? evidenceFor(EV, VM, rec.id, field) : null;
  const ids = hit && hit.kind === "exact" ? hit.ids : null;
  const page = ids ? DATA.evidence[ids[0]].page : null;
  return `<div class="chain-q">“${esc(text)}”` + (ids ? ` <button type="button" class="ev-cite" data-eids="${ids.join(",")}" data-page="${page || 1}" title="${esc(DATA.evidence[ids[0]].snippet || "")}">p. ${page || "?"}</button>` : ` <span class="chain-pg muted">not located in the PDF</span>`) + `</div>`;
}

function renderChainCard(panel, rec, rv) {
  const fv = rec.field_values || {}, F = rv.edge, R = rv.results || null;
  const cause = fv[F.from], effect = fv[F.to], sign = fv[F.sign];
  const isEdge = !!(cause && effect);
  const edgeKey = isEdge ? `${String(cause).trim().toLowerCase()}|${String(effect).trim().toLowerCase()}|${sign || "0"}` : "";
  const concepts = AUX.concepts && AUX.concepts[rec.id] ? AUX.concepts[rec.id] : {};
  const cls = SIGN_CLASS[sign] || "cs-zero";
  const idField = VM.entries.id_field;
  const typeField = rv.qualifies && rv.qualifies.type;
  const kind = typeField ? fv[typeField] : null;
  const card = document.createElement("article");
  card.className = "record chain-card"; card.dataset.rid = rec.id; if (edgeKey) card.dataset.edge = edgeKey;
  const K = rv.constructs || {};
  const node = (text, concept, construct) => `<span class="chain-node">${esc(text)}`
    + (concept ? `<small>${esc(concept)}</small>` : construct ? `<small class="chain-construct" title="the construct this variable indicates">↳ ${esc(construct)}</small>` : "") + `</span>`;
  const edge = isEdge
    ? `<div class="chain-edge">${node(cause, concepts[`${F.from}_concept`], K.from ? fv[K.from] : null)}<span class="chain-arrow ${cls}"><span class="ln"></span><span class="sg ${cls}">${SIGN_GLYPH[sign] || "0"}</span><span class="ln"></span><span class="hd"></span></span>${node(effect, concepts[`${F.to}_concept`], K.to ? fv[K.to] : null)}</div>`
    : `<div class="chain-stmt">${esc(fv[rv.statement] || entryTitle(VM, rec, rec.entry_index))}${kind ? ` <span class="tag">${esc(kind)}</span>` : ""}</div>`;
  const scope = (rv.scope || []).map((n) => fv[n]).filter((v) => v !== null && v !== undefined && v !== "");
  // the quotes
  let dl = "";
  for (const q of rv.quotes || []) {
    const text = fv[q.field];
    dl += `<dt>${esc(q.label)}</dt><dd>${text ? chainQuote(rec, q.field, text) : `<span class="chain-none muted">${q.field === (rv.quotes[0] || {}).field ? "not stated in the abstract" : "no sentence recorded"}</span>`}</dd>`;
  }
  // the results that carry the claim
  if (R) {
    const rows = Array.isArray(fv[R.child]) ? fv[R.child] : [];
    let body = "";
    rows.forEach((row, j) => {
      const path = `${R.child}[${j}]`;
      const hit = evidenceFor(EV, VM, rec.id, `${path}.${R.value}`) || evidenceFor(EV, VM, rec.id, path);
      const ids = hit && hit.kind !== "entry" ? hit.ids : null;
      const page = ids ? DATA.evidence[ids[0]].page : null;
      const verdict = AUX.cross ? AUX.cross[`${rec.id}|${path}`] : null;
      const chk = !verdict ? (AUX.cross ? "" : `<span class="chain-chk unchecked">not cross-checked</span>`)
        : verdict.status === "exact" ? `<span class="chain-chk agrees" title="${esc(verdict.detail || "")}">✓ matches the table extraction</span>`
        : verdict.status === "mismatch" ? `<span class="chain-chk mismatch" title="${esc(verdict.detail || "")}">✗ DISAGREES with the table extraction</span>`
        : verdict.status === "figure" ? `<span class="chain-chk unchecked">a figure · nothing to transcribe against</span>`
        : `<span class="chain-chk unchecked" title="${esc(verdict.detail || "")}">${esc(verdict.status === "unlinked" ? "no matching table column" : verdict.status.replace("_", " "))}</span>`;
      const sib = verdict && verdict.companion_record_id && AUX.companion ? siblingDoc(AUX.companion.id) : null;
      const open = sib ? ` <a class="chain-open" href="/workspace?doc=${esc(sib.document_id)}&rec=${esc(verdict.companion_record_id)}" data-doc="${esc(sib.document_id)}" data-rec="${esc(verdict.companion_record_id)}"`
        + ` title="open this regression column in ${esc(sib.preset_title || "the tables document")} of this paper">column ↗</a>` : "";
      const ex = (R.exhibit || []).map((n) => row[n]).filter(Boolean).join(" ");
      const val = row[R.value], se = R.se ? row[R.se] : null;
      const rel = (which) => {
        const f = which === "cause" ? R.cause_relation : R.effect_relation; const v = f ? row[f] : null; if (!v) return "";
        if (v === "direct") return `<span class="tag" title="the regressor (outcome) measures the ${which} itself">direct measure</span>`;
        if (v === "assignment") return `<span class="tag warn" title="the regressor is not the cause itself but the assignment to it — a treatment-group, reform or instrument indicator — so the coefficient is an intention-to-treat kind of effect">treatment-group indicator, stands in for the cause</span>`;
        return `<span class="tag warn" title="a proxy: the regressor (outcome) measures the ${which} only indirectly">${esc(v)}</span>`;
      };
      const role = R.role && row[R.role] && row[R.role] !== "main" ? ` <span class="tag">${esc(row[R.role])}</span>` : "";
      const stratum = [R.subgroup ? row[R.subgroup] : null, R.horizon ? row[R.horizon] : null].filter(Boolean)
        .map((x) => `<span class="tag chain-stratum">${esc(x)}</span>`).join("")
        + (R.value_from && row[R.value_from] === "text" ? `<span class="tag warn" title="the exhibit does not print this number; the paper states it in prose">number from the text</span>` : "")
        + (R.value_from && row[R.value_from] === "absent" ? `<span class="tag warn">no number reported</span>` : "");
      const signOpp = R.sign_consistent && row[R.sign_consistent] === false ? ` <span class="chain-chk mismatch">sign opposes the claim</span>` : "";
      body += `<div class="chain-res" data-path="${esc(path)}"><div class="chain-line"><b>${esc(ex || "—")}</b>`
        + (ids ? ` <button type="button" class="ev-cite" data-eids="${ids.join(",")}" data-page="${page || 1}" title="${esc(DATA.evidence[ids[0]].snippet || "")}">p. ${page || "?"}</button>` : "")
        + ` <span class="chain-num"><span class="rv-editable rv-num rv-empty" data-path="${esc(path)}.${esc(R.value)}" contenteditable="plaintext-only" title="the point estimate — click to correct it">${val === null || val === undefined ? "" : esc(String(val))}</span>`
        + (R.se ? ` (<span class="rv-editable rv-num rv-empty" data-path="${esc(path)}.${esc(R.se)}" contenteditable="plaintext-only" title="the standard error — click to correct it">${se === null || se === undefined ? "" : esc(String(se))}</span>)` : "")
        + `</span> ${stratum}${chk}${open}${signOpp}${role}<button type="button" class="chain-resdel" data-j="${j}" title="remove this result row from the claim">✕</button></div>`
        + (R.row && row[R.row] ? `<div class="chain-rowlab muted">${esc(row[R.row])}</div>` : "")
        + (R.cause ? `<div class="chain-op"><span class="k">cause</span><span>${esc(row[R.cause] || "—")} ${rel("cause")}</span></div>` : "")
        + (R.effect ? `<div class="chain-op"><span class="k">effect</span><span>${esc(row[R.effect] || "—")} ${rel("effect")}</span></div>` : "")
        + (R.why && row[R.why] ? `<details class="chain-why"><summary class="muted">why this result</summary><div class="muted">${esc(row[R.why])}</div></details>` : "")
        + `</div>`;
    });
    if (!rows.length) body = `<span class="chain-none muted">${isEdge ? (fv[rv.notes] ? `no extracted result carries this claim — ${esc(fv[rv.notes])}` : "no result mapped") : "—"}</span>`;
    body += `<div><button type="button" class="chain-addres" title="add a table result to this claim">＋ result</button></div>`;
    dl += `<dt>${esc(R.label || "Results")}</dt><dd>${body}</dd>`;
  }
  // comparisons that qualify this claim
  if (rv.qualifies && idField) {
    const Q = rv.qualifies;
    const mine = String(fv[idField] || "");
    const quals = (DATA.records || []).filter((r) => r.id !== rec.id && Array.isArray((r.field_values || {})[Q.field]) && r.field_values[Q.field].map(String).includes(mine));
    if (quals.length) dl += `<dt>Qualified by</dt><dd>${quals.map((r) => `<div class="chain-lineq">${esc(r.field_values[rv.statement] || entryTitle(VM, r, r.entry_index))}${Q.moderator && r.field_values[Q.moderator] ? ` <span class="muted">(${esc(r.field_values[Q.moderator])})</span>` : ""}</div>`).join("")}</dd>`;
  }
  if (rv.notes && fv[rv.notes]) dl += `<dt>Note</dt><dd class="chain-modelnote">${esc(fv[rv.notes])}</dd>`;
  const support = rv.support ? fv[rv.support] : null;
  const label = (rv.support_labels || {})[support] || (rv.refined && fv[rv.refined] ? "abstract announces it · the introduction spells it out" : "");
  const worst = worstLevel(VM, { ...(rec.confidence || {}), ...Object.assign({}, ...Object.values(rec.child_confidence || {})) });
  card.innerHTML = `<div class="rectitle"><code class="chain-id">${esc(idField ? fv[idField] || "" : entryTitle(VM, rec, rec.entry_index))}</code>`
    + `<span class="status ${rec.verification_status}">${rec.verification_status}</span>` + codingChips(rec) + (worst ? renderConfDot(worst, VM.levels, `lowest confidence: ${worst}`) : "")
    + `<span style="margin-left:auto"></span><button class="histbtn chain-editbtn" title="every field of this claim, editable — corrections are logged">▤ edit</button><button class="histbtn" title="change history">↻ history</button><button class="recdel" title="delete this ${esc(VM.entries.label.toLowerCase())}">🗑</button></div>`
    + roBanner() + edge + (scope.length ? `<div class="chain-scope muted">${scope.map(esc).join(" · ")}</div>` : "")
    + `<dl class="chain-dl">${dl}</dl>`
    + `<div class="chain-foot"><button class="vbtn ok${rec.verification_status === "verified" ? " on" : ""}" data-status="verified" title="this claim holds — click again to withdraw">OK</button>`
    + `<button class="vbtn flag${rec.verification_status === "flagged" ? " on" : ""}" data-status="flagged" title="this claim needs a second look — click again to unflag">Flag</button>`
    + `<button class="vbtn notebtn" title="write a note on this claim — it is stored with your name and the time, and does not verify or flag anything">✎ Note</button>`
    + chainReviewNote(rec)
    + (label ? `<span class="tag chain-sup${support === "weak" ? " warn" : ""}">${esc(label)}</span>` : "") + `</div><div class="histbody" hidden></div>`;
  // wiring: history, delete, verify/flag, the quotes' jumps, the edge focus
  card.querySelector(".chain-editbtn").onclick = () => { CHAIN_EDIT.add(rec.id); renderPanel(); };
  // a corrected number is a correction, not a verification: same path as the field view
  wireControls(card, (p, v) => saveFieldEdit(rec, card, p, v, curVal(rec, p)), true);
  card.querySelectorAll(".chain-resdel").forEach((b) => (b.onclick = async () => {
    const j = Number(b.dataset.j);
    const rows2 = (rec.field_values || {})[R.child] || [];
    const row = rows2[j] || {};
    const label = [(R.exhibit || []).map((n) => row[n]).filter(Boolean).join(" "), row[R.value]].filter((x) => x !== null && x !== undefined && x !== "").join(" · ") || "this row";
    if (!confirm(`Remove ${label} from this claim? The change is logged and the claim stays.`)) return;
    rows2.splice(j, 1);
    try {
      await saveWholeRecord(rec, [{ field_path: `${R.child}[${j}]`, original_value: label, final_value: "(row removed)" }]);
      maybeOfferRepublish(); renderPanel();
    } catch (e) { rows2.splice(j, 0, row); alert(saveProblem("remove the row", e)); }
  }));
  const addres = card.querySelector(".chain-addres");
  if (addres) addres.onclick = async () => {
    const ch = (VM.fieldIndex.get(R.child) || {}).child;
    const blank = Object.fromEntries(((ch && ch.fields) || []).map((f) => [f.name, null]));
    if (!rec.field_values) rec.field_values = {};
    const rows = (rec.field_values[R.child] = [...(rec.field_values[R.child] || []), blank]);
    try {
      await saveWholeRecord(rec, [{ field_path: `${R.child}[${rows.length - 1}]`, original_value: null, final_value: "(row added)" }]);
      maybeOfferRepublish();
      CHAIN_EDIT.add(rec.id);                    // straight into the field view to fill it in
      renderPanel();
    } catch (e) { rows.pop(); alert(saveProblem("add a row", e)); }
  };
  card.querySelector(".histbtn:not(.chain-editbtn)").onclick = () => toggleHistory(card, rec);
  card.querySelector(".recdel").onclick = () => doDeleteRecord(rec);
  card.querySelectorAll(".vbtn[data-status]").forEach((b) => (b.onclick = async () => {
    await sendVerify(card, rec, clickedVerdict(rec, b.dataset.status), chainNoteText(card));
    card.querySelectorAll(".vbtn").forEach((x) => x.classList.toggle("on", x.dataset.status === rec.verification_status));
    card.querySelector(".chain-review").hidden = rec.verification_status !== "flagged" && !rec.note;
  }));
  wireChainNote(card, rec);
  card.querySelector(".notebtn").onclick = () => {
    const box = card.querySelector(".chain-review");
    box.hidden = false;
    box.querySelector(".chain-notein").focus();
  };
  card.querySelectorAll(".ev-cite[data-eids]").forEach((b) => {
    const ids = b.dataset.eids.split(",").map(Number);
    b.onclick = (e) => { e.stopPropagation(); jumpToEvidence(+b.dataset.page, ids); };
    b.onmouseenter = () => showEvidence(ids); b.onmouseleave = () => hideEvidence(ids);
  });
  wireSiblingLinks(card);
  const ed = card.querySelector(".chain-edge"); if (ed) ed.onclick = () => chainFocus(CHAIN_FOCUS === edgeKey ? null : edgeKey, false);
  card.addEventListener("click", () => { document.querySelectorAll(".chain-card").forEach((c) => c.classList.remove("cur")); card.classList.add("cur"); });
  panel.appendChild(card);
}

// The reviewer's verdict in the chain layout: OK / Flag write a verification event on the entry
// (who, when, status — the same record the audit report and the credibility badge read). A flag
// also carries WHY: a reason and a free note, stored as the event's notes and shown back here.
const CHAIN_REASONS = [["", "what is wrong…"], ["claim", "the claim itself (cause / effect / sign)"],
                       ["split", "should be split or merged"], ["evidence", "the evidence does not support it"],
                       ["table", "wrong table line / result"], ["measurement", "the operationalisation"], ["other", "other"]];
function chainSplitNote(text) {
  for (const [, label] of CHAIN_REASONS) {
    if (label && text && (text === label || text.startsWith(`${label} — `))) return [label, text.slice(label.length + 3)];
  }
  return ["", text || ""];
}
function chainReviewNote(rec) {
  const [reason, text] = chainSplitNote((rec.note || {}).text);
  const open = rec.verification_status === "flagged" || !!(rec.note || {}).text;
  const meta = (rec.note || {}).by
    ? `<span class="chain-noteby muted" title="who wrote the last note, and when">${esc(rec.note.by)}${rec.note.at ? ` · ${esc(new Date(rec.note.at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }))}` : ""}</span>` : "";
  return `<span class="chain-review"${open ? "" : " hidden"}>`
    + `<select class="chain-reason">${CHAIN_REASONS.map(([v, t]) => `<option value="${esc(t)}"${t === reason ? " selected" : ""}${v ? "" : ' data-empty="1"'}>${esc(t)}</option>`).join("")}</select>`
    + `<input class="chain-notein" placeholder="note — saved as you leave the field, with your name and the time" value="${esc(text)}"/>${meta}</span>`;
}
function chainNoteText(card) {
  const box = card.querySelector(".chain-review"); if (!box) return undefined;
  const sel = box.querySelector(".chain-reason"), inp = box.querySelector(".chain-notein");
  const reason = sel.selectedOptions[0] && !sel.selectedOptions[0].dataset.empty ? sel.value : "";
  const text = inp.value.trim();
  return reason && text ? `${reason} — ${text}` : reason || text;
}
function wireChainNote(card, rec) {
  const box = card.querySelector(".chain-review"); if (!box) return;
  // A note used to force the record to "flagged" when it was unverified — so there was no way
  // to write anything down WITHOUT passing judgement. A note is now its own event ("noted"):
  // stored with name and time, shown in the history, and the verdict stays whatever the
  // reviewer last decided with the buttons.
  const save = async () => {
    const text = chainNoteText(card);
    if (!text && !(rec.note || {}).text) return;              // nothing to record
    try {
      await api.verify(rec.id, { status: "noted", notes: text || "" });
      rec.note = text ? { text, status: "noted", by: "you", at: new Date().toISOString() } : null;
      const meta = box.querySelector(".chain-noteby");
      if (meta) meta.textContent = "you · just now"; else if (text) {
        const sp = document.createElement("span"); sp.className = "chain-noteby muted"; sp.textContent = "you · just now";
        box.appendChild(sp);
      }
      maybeOfferRepublish();
    } catch (e) { alert("note failed: " + e.message); }
  };
  box.querySelector(".chain-reason").onchange = save;
  box.querySelector(".chain-notein").onchange = save;
}

// ── the evidence layout: the reader's items first, the cells each bears on beneath ────────────
// Declared by display.review (layout "evidence"): `items` names the entry TABLE field that holds
// the reader's numbered items — one row each: n, page, kind (passage | table), text (the passage,
// or a table as markdown), note, bears_on (the fields it supports) — and every evidence row whose
// source starts "item N (kind)" belongs to item N. Drawn per paper: a status strip per entry
// (verify / flag, history), then the items in order — the quote or the table, a jump into the
// PDF, the study and entry cells the item bears on, the arm and result fields it names — then
// everything no item bears on, so nothing is hidden. The cells are the generic card's cells
// (same paths, same save and verification), arranged by evidence.
function evidenceSpec() {
  const rv = VM && !VM.legacy && VM.spec && VM.spec.display ? VM.spec.display.review : null;
  return rv && rv.layout === "evidence" ? rv : null;
}
function stagesSpec() {
  const rv = VM && !VM.legacy ? VM.review : null;             // a task's review template, else the preset's own review
  return rv && rv.layout === "stages" ? rv : null;
}
// the document was opened through a review task (?task=<run>:<step> on the view): its template
// draws the stages, the coder's answers are theirs, the paper is done when the required ones are in
function taskMode() { return !!(DATA && DATA.task && DATA.template && Array.isArray(DATA.template.stages)); }
function taskKey() { return taskMode() ? `${DATA.task.run_id}:${DATA.task.step_id}` : null; }
function taskOwed() { return taskMode() && CODER ? taskCompleteness(DATA.template, DATA, DATA.answers || {}, VM, DATA.task.sampled || null) : { required: 0, missing: [], complete: true }; }   // the owner answers nothing
function reviewSpec() { return chainSpec() || evidenceSpec() || stagesSpec(); }
function reviewToggleLabel() { return chainSpec() ? "⛓ Chain" : stagesSpec() ? "☰ Stages" : "❝ Evidence"; }
function reviewToggleTitle() {
  return chainSpec() ? "the claims as cause → effect chains with their quotes and results"
    : stagesSpec() ? "the paper coded stage by stage, the evidence of each stage first"
    : "the evidence items, each with the fields it bears on";
}

// The head of a review layout: previous / next paper, the title, the review progress, and the
// model's ratings of the paper-level groups (design, sample …).
function renderReviewHead(panel) {
  const pr = docProgress();
  const i = DOCS.findIndex((d) => tabActive(d));            // a sibling from another dataset: its paper's place here
  const pm = DATA.paper_metadata || {};
  const title = pm.title || (DATA.paper || {}).title || (DOCS[i] || {}).title || (DOCS[i] || {}).filename || "";
  const head = document.createElement("div"); head.className = "chain-head";
  const staged = stagesOpen();                             // the stages: the sidebar switches papers, the stage bar counts
  head.innerHTML = (staged ? "" : `<button type="button" class="chain-nav" data-dir="-1" title="previous paper"${DOCS.length > 1 ? "" : " disabled"}>‹</button>`)
    + `<h3 class="chain-title" title="${esc(title)}">${esc(title)}</h3>`
    + (staged ? "" : `<span class="muted chain-prog">${pr.reviewed} / ${pr.total} reviewed${DOCS.length > 1 ? ` · paper ${i + 1} of ${DOCS.length}` : ""}</span>`
      + `<button type="button" class="chain-nav" data-dir="1" title="next paper"${DOCS.length > 1 ? "" : " disabled"}>›</button>`);
  head.querySelectorAll(".chain-nav").forEach((b) => (b.onclick = () => { const n = DOCS.length; selectDoc(DOCS[(i + (+b.dataset.dir) + n) % n].document_id); }));
  panel.appendChild(head);
  const pgroups = Object.values(VM.groups).filter((g) => g.scope === "paper" && (DATA.paper_confidence || {})[g.id]);
  if (pgroups.length) {
    const gh = document.createElement("div"); gh.className = "group-head evi-pgroups";
    gh.innerHTML = pgroups.map((g) => renderConfBadge(g.id, g, DATA.paper_confidence[g.id], VM.levels)).join("");
    panel.appendChild(gh); wireConfBadges(gh);
  }
}

const EVI_SRC = /^item\s+(\d+)\s*\((\w+)[^)]*\)\s*(?:→\s*(.*))?$/;
// The evidence rows grouped by item, in item order: {n, kind, page, ids, snippet, paper: [field],
// entry: Map(record id → [field]), lower: [{level, name, recId}] (arm / result fields the item
// names — those have no cell on the entry, they live on the sub-entry tabs)}.
function evidenceGroups() {
  const groups = new Map();
  const key = VM.entries.key;
  const byIndex = new Map((DATA.records || []).map((r) => [r.entry_index, r]));
  (DATA.evidence || []).forEach((ev, i) => {
    const m = EVI_SRC.exec(String(ev.source || "").trim());
    if (!m) return;
    const n = +m[1];
    if (!groups.has(n)) groups.set(n, { n, kind: m[2], page: ev.page || null, ids: [], snippet: ev.snippet || "", paper: [], entry: new Map(), lower: [] });
    const g = groups.get(n);
    g.ids.push(i);
    if (!g.page && ev.page) g.page = ev.page;
    const fp = String(ev.field_path || "");
    const pm = /^paper_metadata\.([A-Za-z_][A-Za-z0-9_]*)$/.exec(fp);
    if (pm) { if (!g.paper.includes(pm[1])) g.paper.push(pm[1]); return; }
    const rp = relPath(VM, fp);
    let rec = ev.record_id ? (DATA.records || []).find((r) => r.id === ev.record_id) : null;
    if (!rec && rp && rp.key === key && byIndex.has(rp.entryIndex)) rec = byIndex.get(rp.entryIndex);
    if (!rec && ev.entry_index != null && byIndex.has(ev.entry_index)) rec = byIndex.get(ev.entry_index);
    if (!rec) return;
    const rel = rp ? rp.rel : "";
    if (rel && /^[A-Za-z_][A-Za-z0-9_]*$/.test(rel)) {
      if (!g.entry.has(rec.id)) g.entry.set(rec.id, []);
      if (!g.entry.get(rec.id).includes(rel)) g.entry.get(rec.id).push(rel);
    } else if (rel) {                      // "arms[1].n_arm": that row's cell, drawn under the item
      const p = parseRel(VM, rel);
      if (p.childKey && p.field && !g.lower.some((x) => x.name === p.field && x.recId === rec.id && x.childIndex === p.childIndex))
        g.lower.push({ level: p.childKey, name: p.field, recId: rec.id, childIndex: p.childIndex });
    }
    for (const part of (m[3] || "").split(/,\s*/)) {
      const lm = /^(\w+):\s*([A-Za-z_][A-Za-z0-9_]*)$/.exec(part.trim());
      if (lm && !g.lower.some((x) => x.level === lm[1] && x.name === lm[2] && x.recId === rec.id)) g.lower.push({ level: lm[1], name: lm[2], recId: rec.id });
    }
  });
  return [...groups.values()].sort((a, b) => a.n - b.n);
}

// The items table's rows as a map n → item; a table item's text is its markdown, kept as lines.
function itemsFromRows(rows) {
  const out = new Map();
  for (const r of Array.isArray(rows) ? rows : []) {
    if (!r || r.n === null || r.n === undefined || r.n === "") continue;
    const n = +r.n; if (!Number.isFinite(n)) continue;
    const kind = r.kind === "table" ? "table" : "passage";
    const text = r.text === null || r.text === undefined ? "" : String(r.text);
    out.set(n, { n, page: r.page === null || r.page === undefined ? "" : String(r.page), kind, note: r.note ? String(r.note) : "",
                 text: kind === "table" ? "" : text.trim().replace(/^[“"]/, "").replace(/[”"]$/, ""),
                 lines: kind === "table" ? text.split("\n") : [],
                 bearsOn: Array.isArray(r.bears_on) ? r.bears_on.map(String) : [] });
  }
  return out;
}

// A table item's markdown as an HTML table: the caption from its first bold line, each panel's
// label (a later bold line) as a row of its own above its header — before, the last panel's label
// stood in for the caption and the panels ran together.
function eviTableHtml(lines, fallbackCaption) {
  const t = parseTableMarkdown(lines.join("\n"));
  const cap = t.caption || fallbackCaption;
  const capHtml = cap ? `<div class="evi-cap">${esc(cap)}</div>` : "";
  const panels = t.panels.filter((p) => p.header || p.rows.length);
  if (!panels.length) return capHtml || `<span class="muted">table body not available</span>`;
  const row = (r, tag) => `<tr>${r.map((c) => `<${tag}>${esc(c)}</${tag}>`).join("")}</tr>`;
  if (panels.length === 1 && !(panels[0].label && panels[0].label !== t.caption)) {
    const p = panels[0];
    return capHtml + `<div class="evi-tablewrap"><table class="evi-table">` + (p.header ? `<thead>${row(p.header, "th")}</thead>` : "")
      + `<tbody>${p.rows.map((r) => row(r, "td")).join("")}</tbody></table></div>`;
  }
  const width = Math.max(...panels.map((p) => Math.max(p.header ? p.header.length : 0, ...p.rows.map((r) => r.length))));
  return capHtml + `<div class="evi-tablewrap"><table class="evi-table"><tbody>` + panels.map((p, i) =>
    `<tr class="evi-panel"><td colspan="${width}">${esc(p.label || `Panel ${i + 1}`)}</td></tr>` + (p.header ? row(p.header, "th") : "") + p.rows.map((r) => row(r, "td")).join("")).join("")
    + `</tbody></table></div>`;
}

function eviCite(g) {
  const page = g.page || (g.ids.length ? DATA.evidence[g.ids[0]].page : null);
  if (!g.ids.length) return `<span class="ev-cite ev-none" title="not located in the PDF">p. ${esc(String(page || "?"))}</span>`;
  return `<button type="button" class="ev-cite" data-eids="${g.ids.join(",")}" data-page="${page || 1}" title="${esc(g.snippet)}">p. ${esc(String(page || "?"))}</button>`;
}

// the arm / result fields an item names, by the sub-entry they belong to
function eviChildren(lower) {
  const out = new Map();
  for (const x of lower) {
    const ch = VM.entries.children.find((c) => (c.fields || []).some((f) => f.name === x.name));
    const k = ch ? ch.key : x.level;
    if (!out.has(k)) out.set(k, { child: ch || null, labels: [] });
    const f = ch ? ch.fields.find((y) => y.name === x.name) : null;
    const label = f ? f.label || formatKey(x.name) : x.name;
    if (!out.get(k).labels.includes(label)) out.get(k).labels.push(label);
  }
  return out;
}

function eviPaperBlock(names, st = null) {
  const defs = VM.paper.fields.filter((f) => names.includes(f.name));
  if (!defs.length) return "";
  return `<div class="evi-paper paper-fields"><div class="evi-sub">Study</div><div class="rv-root">${sectionedFields(st, defs, DATA.paper_metadata || {}, "", { editable: true })}</div></div>`;
}
// A stage's `sections`: the fields named by each section drawn as one labelled block (the label,
// the optional help, then the fields in the usual rows), the blocks stacked in order; a field of
// this level in no section follows them as today. Without sections: the plain field rows.
function sectionedFields(st, defs, values, basePath, opts) {
  const secs = st && Array.isArray(st.sections) ? st.sections : [];
  const byName = new Map(defs.map((f) => [f.name, f]));
  const placed = new Set();
  let html = "";
  for (const sc of secs) {
    const own = (Array.isArray(sc.fields) ? sc.fields : []).map((n) => byName.get(n)).filter((f) => f && !placed.has(f.name));
    if (!own.length) continue;
    own.forEach((f) => placed.add(f.name));
    html += `<div class="stg-section"><div class="stg-section-h">${esc(sc.label || "")}</div>`
      + (sc.help ? `<div class="stg-section-help muted">${renderMarkdown(sc.help)}</div>` : "")
      + renderFields(own, values, basePath, opts) + `</div>`;
  }
  const rest = defs.filter((f) => !placed.has(f.name));
  return html + (rest.length ? renderFields(rest, values, basePath, opts) : "");
}

function eviEntryBlock(rec, names, kids) {
  const defs = VM.entries.fields.filter((f) => names.includes(f.name));
  if (!defs.length && !kids.size) return "";
  let html = `<div class="evi-entry" data-rid="${esc(rec.id)}"><div class="evi-sub">${esc(entryTitle(VM, rec, rec.entry_index))}</div>`;
  if (defs.length) html += `<div class="rv-root">${renderFields(defs, rec.field_values || {}, "", { editable: true })}</div>`;
  for (const [k, { child, labels }] of kids) {
    const label = child ? child.label || k : k;
    const rows = child && Array.isArray((rec.field_values || {})[k]) ? rec.field_values[k].length : null;
    html += `<div class="evi-lower muted">` + (labels.length ? `bears on <b>${esc(label)}</b>: ${labels.map(esc).join(", ")}` : `<b>${esc(label)}</b>`)
      + (rows !== null ? ` <span class="tag">${rows} so far</span>` : "")
      + (child ? ` <button type="button" class="evi-go" data-child="${esc(k)}" title="${esc(label)} are added and edited on the fields view">open ${esc(label)} ↗</button>` : "")
      + `</div>`;
  }
  return html + `</div>`;
}

// The reader's items: the rows of the items table on each record (entry level) or on the paper.
// n → item; owner n → the record, or null for a paper-level item (it belongs to no entry).
function reviewItems(rv) {
  const parsed = new Map(), owner = new Map();
  const recs = (DATA.records || []).slice().sort((a, b) => a.entry_index - b.entry_index);
  for (const rec of recs) for (const [n, it] of itemsFromRows((rec.field_values || {})[rv.items])) if (!parsed.has(n)) { parsed.set(n, it); owner.set(n, rec); }
  for (const [n, it] of itemsFromRows((DATA.paper_metadata || {})[rv.items])) if (!parsed.has(n)) { parsed.set(n, it); owner.set(n, null); }
  return { parsed, owner, recs };
}

// The evidence groups and the items table joined: an item the table lists but no evidence row
// cites (its quote was not found, say) still shows, and the row's own bears_on places the item's
// cells even where no evidence row was located. A paper-level item bears on every record's entry
// and sub-entry fields. g.names holds everything the item bears on, whatever the level.
function mergedItems(rv) {
  const { parsed, owner, recs } = reviewItems(rv);
  const groups = evidenceGroups();
  for (const [n, it] of parsed) if (!groups.some((g) => g.n === n)) groups.push({ n, kind: it.kind, page: +it.page || null, ids: [], snippet: it.text || "", paper: [], entry: new Map(), lower: [] });
  const pnames = new Set(VM.paper.fields.map((f) => f.name)), enames = new Set(VM.entries.fields.map((f) => f.name));
  for (const g of groups) {
    g.names = new Set([...g.paper, ...[...g.entry.values()].flat(), ...g.lower.map((x) => x.name)]);
    const it = parsed.get(g.n); if (!it) continue;
    const rec = owner.get(g.n);
    const targets = rec ? [rec] : recs;
    for (const name of it.bearsOn) {
      g.names.add(name);
      if (pnames.has(name)) { if (!g.paper.includes(name)) g.paper.push(name); continue; }
      for (const r of targets) {
        if (enames.has(name)) { if (!g.entry.has(r.id)) g.entry.set(r.id, []); if (!g.entry.get(r.id).includes(name)) g.entry.get(r.id).push(name); }
        else if (!g.lower.some((x) => x.name === name && x.recId === r.id && x.childIndex == null)) g.lower.push({ level: "", name, recId: r.id, childIndex: null });
      }
    }
  }
  groups.sort((a, b) => a.n - b.n);
  return { groups, parsed, recs };
}

// One item: its head (number, kind, page jump, note), its body (the quote, or the table), and
// the cells it bears on — the default block, or the `cells` html a layout passes (null: none).
function renderEviItem(g, parsed, recs, cells, { bare = false } = {}) {
  const it = parsed || {};
  const kind = g.kind || it.kind || "passage";
  const sec = document.createElement("section");
  sec.className = `evi-item evi-${esc(kind)}${bare ? " evi-bare" : ""}`; sec.dataset.item = String(g.n);
  const body = kind === "table"
    ? `<div class="evi-body evi-tbl">${eviTableHtml(it.lines || [], g.snippet)}</div>`
    : `<div class="evi-body">“${esc(it.text || g.snippet)}”</div>`;
  if (cells === undefined) {
    cells = g.paper.length ? eviPaperBlock(g.paper) : "";
    for (const rec of recs) cells += eviEntryBlock(rec, g.entry.get(rec.id) || [], eviChildren(g.lower.filter((x) => x.recId === rec.id)));
  }
  // bare: the page tag and the quote only (the staged layout's list); else number, kind and note too
  const head = bare ? `<div class="evi-head">${eviCite(g)}</div>`
    : `<div class="evi-head"><span class="evi-id">item ${g.n}</span><span class="tag">${esc(kind)}</span>${eviCite(g)}`
      + (it.note ? `<span class="evi-note muted">${esc(it.note)}</span>` : "") + `</div>`;
  sec.innerHTML = head + body
    + (cells === null ? "" : cells ? `<div class="evi-cells">${cells}</div>` : `<div class="evi-cells muted evi-nothing">bears on no field in particular</div>`);
  return sec;
}

// What no item bears on: the remaining study fields (all of them, or the preset's
// paper_fields), each entry's remaining fields, and its sub-entries (arms, results …).
function renderEviRest(rv, groups, recs) {
  const seenPaper = new Set(groups.flatMap((g) => g.paper));
  const allowed = Array.isArray(rv.paper_fields) ? new Set(rv.paper_fields) : null;
  const paperRest = VM.paper.fields.filter((f) => f.name !== rv.items && !seenPaper.has(f.name) && (!allowed || allowed.has(f.name))).map((f) => f.name);
  let cells = paperRest.length ? eviPaperBlock(paperRest) : "";
  for (const rec of recs) {
    const seen = new Set(groups.flatMap((g) => g.entry.get(rec.id) || []));
    const rest = VM.entries.fields.filter((f) => f.name !== rv.items && !seen.has(f.name)).map((f) => f.name);
    const kids = new Map(VM.entries.children.map((c) => [c.key, { child: c, labels: [] }]));
    cells += eviEntryBlock(rec, rest, kids);
  }
  const sec = document.createElement("section");
  sec.className = "evi-item evi-rest";
  sec.innerHTML = `<div class="evi-head"><span class="evi-id">no item bears on these</span><span class="muted" style="font-size:12px">judge them from the PDF, or leave them empty</span></div>`
    + (cells ? `<div class="evi-cells">${cells}</div>` : "");
  return sec;
}

// One strip per entry: its title, review status, the model's ratings, verify / flag, history.
function renderEviStrip(panel, rec) { panel.appendChild(eviStripEl(rec)); }
function paperVerify() { return stagesOpen() && ((stagesSpec() || {}).verify || "entry") === "paper"; }
function eviStripEl(rec) {
  const card = document.createElement("div");
  card.className = "record evi-rec"; card.dataset.rid = rec.id;
  const own = paperVerify();                                // the coder built this entry: nothing to verify or flag
  const worst = own ? null : worstLevel(VM, { ...(rec.confidence || {}), ...Object.assign({}, ...Object.values(rec.child_confidence || {})) });
  const groups = own ? [] : Object.entries(rec.confidence || {}).filter(([g]) => VM.groups[g]);
  card.innerHTML = `<div class="rectitle">${esc(entryTitle(VM, rec, rec.entry_index))}`
    + (own ? "" : `<span class="status ${esc(rec.verification_status)}">${esc(rec.verification_status)}</span>`)
    + codingChips(rec)
    + (worst ? renderConfDot(worst, VM.levels, `lowest confidence: ${worst}`) : "")
    + `<button class="histbtn" title="change history">↻ history</button>`
    + (stagesOpen() ? `<button class="histbtn reccopy" title="a new ${esc(VM.entries.label.toLowerCase())} with this one's cells and rows copied; the id continues the series">⧉ copy</button>` : "")
    + `<button class="recdel" title="delete this ${esc(VM.entries.label.toLowerCase())}">🗑</button></div>`
    + (own ? "" : `<div class="verify"><button class="vbtn ok${rec.verification_status === "verified" ? " on" : ""}" data-status="verified" title="every field checked and right — click again to withdraw">✓ verify</button>`
      + `<button class="vbtn flag${rec.verification_status === "flagged" ? " on" : ""}" data-status="flagged" title="something here needs a second look — click again to unflag">⚑ flag</button></div>`)
    + (groups.length ? `<div class="group-head">${groups.map(([g, r]) => renderConfBadge(g, VM.groups[g], r, VM.levels)).join("")}</div>` : "")
    + `<div class="histbody" hidden></div>`;
  card.querySelector(".histbtn").onclick = () => toggleHistory(card, rec);
  const cp = card.querySelector(".reccopy"); if (cp) cp.onclick = () => doCopyRecord(rec);
  card.querySelector(".recdel").onclick = () => doDeleteRecord(rec);
  card.querySelectorAll(".vbtn").forEach((b) => (b.onclick = () => sendVerify(card, rec, clickedVerdict(rec, b.dataset.status))));
  wireConfBadges(card);
  return card;
}

function renderEvidencePanel(panel, rv) {
  renderReviewHead(panel);
  const { groups, parsed, recs } = mergedItems(rv);
  for (const rec of recs) renderEviStrip(panel, rec);
  for (const g of groups) panel.appendChild(renderEviItem(g, parsed.get(g.n), recs));
  if (!groups.length) panel.insertAdjacentHTML("beforeend", `<p class="muted">No evidence items on this paper.</p>`);
  panel.appendChild(renderEviRest(rv, groups, recs));
  wireEvidencePanel(panel, recs);
  setContextEvidence(null);
}

// A field several items bear on is drawn under each of them: after an edit the twins follow.
function eviSync(scope, path, val) {
  const sel = `#panelbody ${scope} [data-path="${CSS.escape(path)}"]`;
  document.querySelectorAll(sel).forEach((cell) => {
    if (cell.classList.contains("rv-editable")) {
      const txt = val === null || val === undefined ? "" : Array.isArray(val) ? val.map((x) => String(x)).join(", ") : String(val);
      if (cell.textContent !== txt) cell.textContent = txt;
      cell.dataset.orig = txt; cell.classList.toggle("rv-empty", txt.trim() === "");
    } else if (cell.classList.contains("rv-selwrap")) {
      const s = cell.querySelector("select"), other = cell.querySelector(".rv-other");
      const sv = val === null || val === undefined ? "" : String(val);
      if ([...s.options].some((o) => o.value === sv)) { s.value = sv; if (other) other.hidden = true; }
      else if (other) { s.value = "__other__"; other.hidden = false; other.value = sv; }
      s.dataset.tip = selectTitle(s); if (s.hasAttribute("title")) s.title = s.dataset.tip;
    } else if (cell.classList.contains("rv-multi")) {
      multiSetValues(cell, val);
    }
  });
}

function wireEvidencePanel(panel, recs) {
  const byId = new Map(recs.map((r) => [r.id, r]));
  panel.querySelectorAll(".evi-paper").forEach((box) => {
    wireControls(box, (p, v) => { eviSync(".evi-paper", p, v); return savePaperPath(p, v); }, true);
    wirePaperTableRows(box, rerenderKeep);
    linkPaperCells(box);
  });
  panel.querySelectorAll(".evi-entry[data-rid]").forEach((box) => {
    const rec = byId.get(box.dataset.rid); if (!rec) return;
    const scope = `.evi-entry[data-rid="${rec.id}"]`;
    wireControls(box, (p, v) => { const was = curVal(rec, p); eviSync(scope, p, v); return saveFieldEdit(rec, null, p, v, was); }, true);
    linkCells(box, rec);
    box.querySelectorAll(".evi-go").forEach((b) => (b.onclick = () => eviOpenFields(rec, b.dataset.child)));
  });
  panel.querySelectorAll(".evi-head .ev-cite[data-eids]").forEach((b) => {
    const ids = b.dataset.eids.split(",").map(Number);
    b.onclick = (e) => { e.stopPropagation(); jumpToEvidence(+b.dataset.page, ids); };
    b.onmouseenter = () => showEvidence(ids); b.onmouseleave = () => hideEvidence(ids);
  });
}

// ── the staged layout: the paper coded stage by stage, the evidence first, the PDF beside ───────
// Declared by display.review (layout "stages"): `items` names the reader's items table (on the
// entry or on the paper) and `stages` the ordered stages, each naming the fields of ONE level —
// paper fields, entry fields, or one child's fields. Three panes: the stage panel on the left
// holds what the coder fills in — the stage bar and its instruction, then FIELDS (the stage's
// cells, once: the study cells; every entry as a card with the stage's fields and "＋ add"; or
// each entry's sub-entries with "＋", "✕", "copy … from <entry>" and, where the stage declares
// copy_from_sibling, "same as <the reference row>") and the foot's next button; the right column
// shows EVIDENCE in its upper pane (one plain list of the items whose bears_on meets the stage's
// fields, the current one marked, the rest folded at the end, then the coder's marks) and the
// PDF in its lower pane, which follows the cursor: at the scale the coder set, scrolled so the
// current item's highlight starts just under the pane's top edge (an item with no located
// rectangle: the top of its page). ← → and the pane's "◀ item k of n ▶" move the cursor, which
// stops at the ends and starts on the first item when a stage opens. A stage's auto_id fills the
// id of an added entry or row (first, then next with the smallest unused number). Saves and
// verification are the generic card's; the Fields view is the generic card view.
function stagesOpen() { return !!(stagesSpec() && !CHAIN_OFF && !GRID && !RAW); }

// The item control at the top of the PDF pane while a stage is open; gone otherwise. The PDF
// pane sits under the evidence pane in the right column, open by default; "▸" at its top
// collapses it to a strip along the column's foot (the evidence takes the column), the icon on
// the strip opens it again; the choice is kept per browser. The cursor moves either way; the
// pane follows it only while open, and anchors the current item when it opens.
function stagePdfOpen() { try { return localStorage.getItem("metalens_stage_pdf") !== "closed"; } catch { return true; } }
function togglePdf(open, anchor = true) {
  try { localStorage.setItem("metalens_stage_pdf", open ? "open" : "closed"); } catch { /* */ }
  document.body.classList.toggle("stg-pdf-closed", stagesOpen() && !open);
  STAGE_SHOWN = "";
  if (open && anchor) stageShowItem();
}
const PDF_ICON = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M9 13h6M9 17h6"/></svg>`;
function setStageControl(on) {
  const pane = $("#pdfpane") || $("#pagespane"); if (!pane) return;
  document.body.classList.toggle("stg-split", on);          // the right column: evidence over the PDF
  let nav = pane.querySelector(".stg-pane-nav"), strip = pane.querySelector(".stg-pdf-strip");
  if (on) {
    if (!nav) {
      nav = document.createElement("div"); nav.className = "stg-pane-nav";
      nav.innerHTML = `<button type="button" data-d="-1" title="previous item (←)">◀</button><span class="stg-pane-k">—</span><button type="button" data-d="1" title="next item (→)">▶</button>`
        + `<button type="button" data-act="mark" class="stg-mark${MARKING ? " on" : ""}" title="mark sentences: click a sentence in the PDF to keep it with the paper (h)">✎ mark</button>`
        + `<button type="button" data-act="close" class="stg-pdf-close" title="collapse the PDF pane (← → still move the cursor)">▸</button>`;
      nav.querySelectorAll("button").forEach((b) => (b.onclick = () => (b.dataset.act === "close" ? togglePdf(false) : b.dataset.act === "mark" ? setMarking(!MARKING) : stageCursor(STAGE_CUR + Number(b.dataset.d)))));
      pane.appendChild(nav);
    }
    if (!strip) {
      strip = document.createElement("div"); strip.className = "stg-pdf-strip";
      strip.innerHTML = `<button type="button" class="stg-pdf-open" title="open the PDF pane on the current item">${PDF_ICON}</button><span class="stg-pdf-k">—</span>`;
      strip.querySelector("button").onclick = () => togglePdf(true);
      pane.appendChild(strip);
    }
    document.body.classList.toggle("stg-pdf-closed", !stagePdfOpen());
  } else {
    if (nav) nav.remove();
    if (strip) strip.remove();
    document.body.classList.remove("stg-pdf-closed", "stg-noev");
    const ev = $("#evpane"); if (ev) ev.innerHTML = "";
    STAGE_SHOWN = "";
  }
}

// The cursor over the stage's items: the marked item in the evidence list, the column's
// control, and the PDF column on that item's page.
function stageCursor(i) {
  if (!STAGE_ITEMS.length) return;
  STAGE_CUR = Math.max(0, Math.min(STAGE_ITEMS.length - 1, i));
  document.querySelectorAll(".stg-evidence > .evi-item[data-i]").forEach((el) => el.classList.toggle("cur", Number(el.dataset.i) === STAGE_CUR));
  const el = document.querySelector(`.stg-evidence > .evi-item[data-i="${STAGE_CUR}"]`);
  if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
  stageShowItem();
}
// The button at the foot of the stage panel: the next item while there is one, else the next
// stage, else "done" (the last stage, last item: it only scrolls back to the top).
// The buttons at the foot of the stage panel move through the stages (the items are moved by the
// PDF pane's control and ← →): "next ▸" to the next stage, and on the last stage "done" — which,
// where the preset verifies per paper, marks the paper done.
function stageFootState() {
  const last = ((stagesSpec() || {}).stages || []).length - 1;
  return STAGE < last ? "stage" : "done";
}
function updateStageFoot() {
  const b = document.querySelector(".stg-foot .stg-next"), p = document.querySelector(".stg-foot .stg-foot-prev");
  if (!b) return;
  const st = stageFootState(), finish = !READER && st === "done" && paperVerify() && docProgress().total && !docProgress().done;
  const owed = finish ? taskOwed() : null;
  b.textContent = st === "stage" ? "next ▸" : finish ? "✓ done with this paper" : "done";
  b.title = st === "stage" ? "the next stage (])" : finish ? (owed && owed.missing.length ? `${owed.missing.length} required answer${owed.missing.length === 1 ? "" : "s"} missing` : "mark this paper done") : "the last stage";
  b.disabled = !!(finish && owed && owed.missing.length);
  if (p) p.disabled = STAGE <= 0;
}
// what the coder still owes the task: the done buttons wait, the bar says how many
function updateTaskOwed() {
  const owe = $("#stg-owe"), va = $("#stg-verifyall");
  if (!taskMode() || !CODER) { if (owe) owe.textContent = ""; return; }
  const c = taskOwed();
  if (owe) owe.textContent = c.missing.length ? `${c.missing.length} of ${c.required} required answer${c.required === 1 ? "" : "s"} missing` : (c.required ? "every required answer in" : "");
  if (va) { va.disabled = !!c.missing.length; va.title = c.missing.length ? `${c.missing.length} required answer${c.missing.length === 1 ? "" : "s"} missing — see the stages` : va.title; }
  updateStageFoot();
}

// ── a template stage: its blocks over the document's units, the coder's answers under each ──────
function taskCellsBlock(st, recs) {
  const box = document.createElement("div"); box.className = "stg-cells tq-cells";
  box.innerHTML = `<div class="evi-sub stg-head">Fields</div>` + (st.blocks || []).map((bl) => blockHtml(bl, {
    data: DATA, vm: VM, answers: DATA.answers || {}, byCoder: DATA.answers_by_coder || null, editable: CODER && !RO, owner: !CODER,
    evidence: DATA.evidence || [], sampled: DATA.task.sampled || null,               // sampled: a row review's drawn rows of this paper
    items: itemRows(DATA, (DATA.template || {}).items),                             // a grid's transcriptions
    shown: DATA.task.shown || [], caught: DATA.task.caught || [], plants: DATA.plants || [] })).join("");   // attention checks (paperlens/plants.py)
  return box;
}
function keepAnswers(unitKey, recId, answers) {                  // the server's answers on one unit, into DATA
  if (!DATA.answers) DATA.answers = { paper: {}, records: {} };
  const home = recId ? ((DATA.answers.records = DATA.answers.records || {}), (DATA.answers.records[recId] = DATA.answers.records[recId] || {})) : (DATA.answers.paper = DATA.answers.paper || {});
  if (answers && Object.keys(answers).length) home[unitKey] = answers; else delete home[unitKey];
}
async function saveAnswer(unitKey, recId, values) {
  const r = await api.answers(DATA.document_id, { task: taskKey(), record_id: recId || null, unit: unitKey, answers: values });
  keepAnswers(unitKey, recId, r.answers);
  updateTaskOwed();
  if (r.caught && r.caught.length) noteCaught(r.caught);
  return r;
}
// An attention check just caught (paperlens/plants.py): the cell is shown as it truly is again,
// the transcription in the pane too, and the coder is told — nothing to correct there.
async function noteCaught(caught) {
  const units = new Set(caught.map((c) => c.unit));
  DATA.task.shown = (DATA.task.shown || []).filter((s) => !units.has(s.unit));
  DATA.task.caught = [...(DATA.task.caught || []).filter((c) => !units.has(c.unit)), ...caught];
  toast("✓ Well spotted — that was one of the planted checks. Nothing to correct there.");
  try {
    const fresh = await api.documentView(DOCID, VIEW_AS, QUEUE && QUEUE.task ? QUEUE.task : null);
    const items = (DATA.template || {}).items;
    if (items && fresh && fresh.paper_metadata && DATA.document_id === fresh.document_id) DATA.paper_metadata = { ...DATA.paper_metadata, [items]: fresh.paper_metadata[items] };
  } catch { /* the cell already shows truly; the pane follows on the next load */ }
  rerenderKeep();
}
function toast(text) {
  const t = document.createElement("div"); t.className = "tq-toast"; t.textContent = text;
  document.body.appendChild(t);
  setTimeout(() => t.classList.add("tq-toast-out"), 5200);
  setTimeout(() => t.remove(), 6000);
}
// several units in one request (all land or none); `via` names how ("confirm": the one-click "everything else correct")
async function saveAnswers(items, via = null) {
  const r = await api.answers(DATA.document_id, { task: taskKey(), items, ...(via ? { via } : {}) });
  for (const out of r.items || []) keepAnswers(out.unit, out.record_id, out.answers);
  updateTaskOwed();
  if (r.caught && r.caught.length) noteCaught(r.caught);
  return r;
}
function wireTaskPanel(panel, recs) {
  const byId = new Map(recs.map((r) => [r.id, r]));
  // the shown fields: the paper's, saved as paper fields; a record's, saved into the coding as any cell edit
  panel.querySelectorAll(".tq-shown[data-scope='paper']").forEach((box) => wireControls(box, (p, v) => savePaperPath(p, v), true));
  panel.querySelectorAll(".tq-shown[data-scope='record'][data-rid]").forEach((box) => {
    const rec = byId.get(box.dataset.rid); if (!rec) return;
    wireControls(box, (p, v) => { const was = curVal(rec, p); return saveFieldEdit(rec, null, p, v, was); }, true);
  });
  // the questions, and an added unit's own fields: answers, under the unit's key
  panel.querySelectorAll(".tq-unit").forEach((u) => {
    const key = u.dataset.unit, rid = u.dataset.rid || null;
    u.querySelectorAll(".tq-q, .tq-shown[data-scope='answers']").forEach((q) => wireControls(q, (p, v) => saveAnswer(key, rid, { [p]: v }).catch((e) => alert("could not save the answer: " + e.message)), true));
    const del = u.querySelector(".tq-del");
    if (del) del.onclick = async () => {
      if (!confirm("Remove this added unit and its answers?")) return;
      const vals = Object.fromEntries(Object.keys((rid ? (((DATA.answers || {}).records || {})[rid] || {}) : ((DATA.answers || {}).paper || {}))[key] || {}).map((k) => [k, null]));
      try { if (Object.keys(vals).length) await saveAnswer(key, rid, vals); rerenderKeep(); } catch (e) { alert("could not remove: " + e.message); }
    };
  });
  // "＋": a unit the paper has and the list lacks — its first field blank, answered from then on
  panel.querySelectorAll(".tq-add").forEach((b) => (b.onclick = async () => {
    const name = b.dataset.unit, st = (stagesSpec().stages || [])[STAGE], bl = (st.blocks || []).find((x) => (typeof x.unit === "object" ? String(x.unit.distinct || "").split(".").pop() : String(x.unit).replace("paper_metadata.", "")) === name);
    if (!bl) return;
    const uk = unitKind(bl.unit, VM), first = ((bl.add || {}).fields || [])[0];
    const perRecord = uk && (uk.kind === "child" || uk.kind === "entries");
    let rid = null;
    if (perRecord) {
      const recs2 = DATA.records || [];
      if (!recs2.length) { alert("Add an entry first."); return; }
      rid = recs2.length === 1 ? recs2[0].id : (prompt(`Under which ${VM.entries.label.toLowerCase()}? (1–${recs2.length})`, "1") || "");
      if (recs2.length > 1) { const k = Number(rid) - 1; if (!(k >= 0 && k < recs2.length)) return; rid = recs2[k].id; }
    }
    const key = `${name}#+c${Math.random().toString(36).slice(2, 10)}`;
    try { await saveAnswer(key, rid, { [first ? first.name : "note"]: "" }); rerenderKeep(); } catch (e) { alert("could not add: " + e.message); }
    const cell = document.querySelector(`.tq-unit[data-unit="${key}"] .rv-editable, .tq-unit[data-unit="${key}"] select`); if (cell && cell.focus) cell.focus();
  }));
  // a grid's marked cell goes to its row (and lights it); a row lights its cell in the grid
  const rowOf = (key) => [...panel.querySelectorAll("tr.tq-unit[data-unit]")].find((tr) => tr.dataset.unit === key);
  const cellsOf = (key) => [...panel.querySelectorAll(".tq-gc[data-unit]")].filter((td) => td.dataset.unit === key);
  const goTo = (tr) => { tr.scrollIntoView({ block: "center", behavior: "smooth" }); tr.classList.remove("tq-flash"); void tr.offsetWidth; tr.classList.add("tq-flash"); };
  panel.querySelectorAll(".tq-gc[data-unit]").forEach((td) => {
    td.onclick = () => { const tr = rowOf(td.dataset.unit); if (tr) goTo(tr); };
    td.onmouseenter = () => { const tr = rowOf(td.dataset.unit); if (tr) tr.classList.add("tq-hot"); cellsOf(td.dataset.unit).forEach((c) => c.classList.add("tq-hot")); };
    td.onmouseleave = () => { const tr = rowOf(td.dataset.unit); if (tr) tr.classList.remove("tq-hot"); cellsOf(td.dataset.unit).forEach((c) => c.classList.remove("tq-hot")); };
  });
  panel.querySelectorAll("tr.tq-unit[data-unit]").forEach((tr) => {
    tr.addEventListener("mouseenter", () => cellsOf(tr.dataset.unit).forEach((c) => c.classList.add("tq-hot")));
    tr.addEventListener("mouseleave", () => cellsOf(tr.dataset.unit).forEach((c) => c.classList.remove("tq-hot")));
  });
  // layout "flags": the coder works on the grid — flag a value, a mapping, add a missed cell, confirm the rest
  const blockOf = (el) => { const name = (el.closest(".tq-block") || {}).dataset?.unit; const st = (stagesSpec().stages || [])[STAGE] || {}; return (st.blocks || []).find((x) => unitLabel(x.unit) === name) || null; };
  const after = (key, sel) => {                                // redraw, then bring the unit's row into view with its field ready
    rerenderKeep();
    const tr = [...document.querySelectorAll("#panel tr.tq-unit[data-unit], tr.tq-unit[data-unit]")].find((x) => x.dataset.unit === key);
    if (!tr) return;
    goTo(tr);
    const f = (sel && tr.querySelector(sel)) || tr.querySelector(".rv-editable.rv-empty, .rv-editable, select");
    if (f && f.focus) setTimeout(() => f.focus(), 250);
  };
  const failed = (what) => (e) => alert(`could not ${what}: ${e.message}`);
  panel.querySelectorAll(".tq-gc[data-act='value']").forEach((td) => (td.onclick = () => {
    const bl = blockOf(td), g = (bl || {}).grid || {}, key = td.dataset.unit, tr = rowOf(key);
    if (tr) { goTo(tr); return; }                             // flagged already: its row
    if (!g.flag) return;
    saveAnswer(key, td.dataset.rid || null, { [g.flag.question]: g.flag.answer })
      .then(() => after(key, g.value ? `[data-path$=".${g.value}"]` : null)).catch(failed("flag the value"));
  }));
  panel.querySelectorAll(".tq-gc[data-act='missed']").forEach((td) => (td.onclick = () => {
    const bl = blockOf(td), g = (bl || {}).grid || {};
    if (!bl) return;
    const names = new Set(((bl.add || {}).fields || []).map((f) => f.name)), vals = {};
    for (const [field, v] of [[g.panel, td.dataset.panel], [g.row, td.dataset.row], [g.column, td.dataset.col], [g.value, td.dataset.val]])
      if (field && names.has(field) && v) vals[field] = v;
    if (!Object.keys(vals).length) return;
    const key = `${unitLabel(bl.unit)}#+c${Math.random().toString(36).slice(2, 10)}`;
    saveAnswer(key, null, vals).then(() => after(key, ".rv-editable.rv-empty")).catch(failed("add the cell"));
  }));
  panel.querySelectorAll(".tq-part[data-units]").forEach((b) => (b.onclick = (e) => {
    e.stopPropagation();
    const bl = blockOf(b), m = ((bl || {}).grid || {}).mapping;
    if (!m) return;
    const off = b.classList.contains("tq-part-bad");
    const items = partFlagItems(bl, JSON.parse(b.dataset.units), DATA.answers || {}, b.dataset.part || "", off);
    saveAnswers(items).then(() => rerenderKeep()).catch(failed(off ? "take the flag back" : "flag the mapping"));
  }));
  panel.querySelectorAll(".tq-unflag").forEach((b) => (b.onclick = () => {
    const bl = blockOf(b), g = (bl || {}).grid || {}, tr = b.closest("tr.tq-unit");
    const vals = Object.fromEntries([g.flag, g.mapping].filter(Boolean).map((x) => [x.question, null]));
    if (!tr || !Object.keys(vals).length) return;
    saveAnswer(tr.dataset.unit, tr.dataset.rid || null, vals).then(() => rerenderKeep()).catch(failed("take the flags back"));
  }));
  panel.querySelectorAll(".tq-confirm").forEach((b) => (b.onclick = () => {
    const bl = blockOf(b); if (!bl) return;
    const sampled = DATA.task.sampled || null;
    const items = confirmItems(bl, blockUnits(bl, DATA, VM, DATA.answers || {}, sampled), DATA.answers || {}, DATA, sampled);
    if (!items.length) return;
    b.disabled = true;
    saveAnswers(items, "confirm").then(() => rerenderKeep()).catch((e) => { b.disabled = false; failed("confirm")(e); });
  }));
  // a unit's page tag opens its passage (and a legend line's, under a mapping grid; and a mapping part's, beside the part)
  panel.querySelectorAll(".tq-title .ev-cite[data-eids], .tq-row .tq-n .ev-cite[data-eids], .tq-legend .ev-cite[data-eids], .tq-grid .tq-part-cite[data-eids]").forEach((b) => {
    const ids = b.dataset.eids.split(",").map(Number);
    b.onclick = (e) => { e.stopPropagation(); if (!stagePdfOpen()) togglePdf(true, false); jumpToEvidence(+b.dataset.page, ids); };
    b.onmouseenter = () => showEvidence(ids); b.onmouseleave = () => hideEvidence(ids);
  });
}
// The first drawn unit of a stage (a block with only_sampled) that has a located passage: {page, ids}
// shaped as an evidence group, for stageShowItem to move the PDF there.
// The page the PDF pane opens at, when it is known before the panel is drawn (renderPages asks for it first; a queue's
// next paper warms it first): a task stage without evidence opens at its drawn exhibit. Null otherwise — the pages
// load in order. `data`/`vm`: the open paper's, or a view fetched ahead and its view model.
function openingPage(data = DATA, vm = VM) {
  const rv = vm && !vm.legacy && vm.review && vm.review.layout === "stages" ? vm.review : null;
  if (!rv || !(data && data.task && data.template && Array.isArray(data.template.stages))) return null;
  const stages = rv.stages || [];
  const st = stages[Math.max(0, Math.min(STAGE, stages.length - 1))] || {};
  if (st.evidence !== "none" || !Array.isArray(st.blocks)) return null;
  const a = drawnAnchor(st, data, vm);
  return (a && a.page) || null;
}
function drawnAnchor(st, data = DATA, vm = VM) {           // the open paper's, unless a view fetched ahead is named
  const sampled = (data.task || {}).sampled || null;
  if (!sampled) return null;
  for (const bl of st.blocks || []) {
    if (!bl || !bl.only_sampled) continue;
    for (const u of unitRows(bl, data, vm, sampled)) {
      if (!u.path) continue;
      const ids = (data.evidence || []).map((ev, i) => [ev, i]).filter(([ev]) => ev.field_path === u.path).map(([, i]) => i);
      const page = ids.length ? (data.evidence[ids[0]] || {}).page : (u.row || {}).page;
      if (ids.length || page) return { n: 0, kind: "anchor", page: page || null, ids, snippet: "", paper: [], entry: new Map(), lower: [], names: new Set() };
    }
  }
  return null;
}
function stageShowItem() {
  const where = STAGE_ITEMS.length ? `item ${STAGE_CUR + 1} of ${STAGE_ITEMS.length}` : "no items";
  document.querySelectorAll(".stg-pane-nav .stg-pane-k, .stg-pdf-strip .stg-pdf-k").forEach((k) => (k.textContent = where));
  document.querySelectorAll(".stg-pane-nav button[data-d]").forEach((b) => (b.disabled = !STAGE_ITEMS.length || (b.dataset.d === "-1" ? STAGE_CUR <= 0 : STAGE_CUR >= STAGE_ITEMS.length - 1)));
  updateStageFoot();
  if (!stagePdfOpen()) { STAGE_SHOWN = ""; return; }      // collapsed: the cursor moved, the column will anchor when opened
  STAGE_SHOWN = `${STAGE_KEY}|${STAGE_CUR}`;
  const g = STAGE_ITEMS[STAGE_CUR]; if (!g) return;
  const page = g.page || (g.ids.length ? (DATA.evidence[g.ids[0]] || {}).page : null);
  const located = g.ids.some((i) => EV.hasRect[i]);
  const pages = $("#pages"); if (!pages) return;
  // the page at whatever scale the coder set (no automatic zoom); the highlight's TOP a small
  // margin under the column's top edge, centred sideways; an unlocated item: the top of its page
  const token = ++STAGE_GO;                                // a later move cancels the retries of this one
  const go = () => {
    if (token !== STAGE_GO) return;
    const pb = pages.getBoundingClientRect();
    if (located) {
      const rects = jumpToEvidence(page, g.ids, { flash: false, scroll: false });
      const r = rects.slice().sort((x, y) => x.getBoundingClientRect().top - y.getBoundingClientRect().top)[0];
      if (!r) return;
      const rb = r.getBoundingClientRect();
      pages.scrollTo({ top: Math.max(0, pages.scrollTop + (rb.top - pb.top) - 24),
                       left: Math.max(0, pages.scrollLeft + (rb.left - pb.left) - pages.clientWidth / 2 + rb.width / 2), behavior: "smooth" });
    } else if (page) {
      const wrap = document.getElementById(`page-${page}`); if (!wrap) return;
      pages.scrollTo({ top: Math.max(0, pages.scrollTop + (wrap.getBoundingClientRect().top - pb.top) - 8), left: 0, behavior: "smooth" });
    }
  };
  requestAnimationFrame(go);
  if (located) {
    setTimeout(go, 500);                                   // the rects appear once the page image has loaded
    // a page image that lands later shifts everything below it: anchor again as each one arrives
    pages.querySelectorAll("img.pageimg").forEach((img) => { if (!img.complete) img.addEventListener("load", () => setTimeout(go, 60), { once: true }); });
  }
}
// What a stage shows, in order: the paper's fields; each entry's fields; one child's rows under
// each entry — any of them, alone or together. `names` is every field the stage shows (what the
// items' bears_on is matched against); `scope` is where "add" acts: the entry when it has entry
// fields, else the child, else the paper. `accept` is the stage's accept_rows rule.
// What a stage shows, in order: the paper's fields; each entry's fields; the rows of each child
// it names under each entry — any of them, alone or together. `names` is every field the stage
// shows (what the items' bears_on is matched against); `scope` is where "add" acts: the entry
// when it has entry fields, else a child, else the paper. `accept` and `match` are the stage's
// rules; `kidOf(key)` finds a child block by its key.
function stageLevel(st) {
  if (Array.isArray(st.blocks)) {                            // a template stage: no level of its own, the blocks' shown fields
    const names = new Set();
    for (const bl of st.blocks) {
      const uk = unitKind(bl.unit, VM);
      for (const n of bl.show || []) names.add(n);
      if (uk && uk.key) names.add(uk.key);
      if (uk && uk.field) names.add(uk.field);
    }
    return { scope: "task", names, kids: [], child: null, paper: null, entry: null, accept: null, match: null, kidOf: () => null };
  }
  const specs = st.children || (st.child ? [{ key: st.child, fields: st.child_fields || [] }] : []);
  const kids = specs.map((k) => ({ child: VM.entries.children.find((c) => c.key === k.key) || null, names: new Set(k.fields || []) })).filter((k) => k.child);
  const paper = st.paper_fields || null, entry = st.fields || null;
  const names = new Set([...(paper || []), ...(entry || []), ...kids.flatMap((k) => [...k.names])]);
  const accept = st.accept_rows || null;
  const kidOf = (key) => kids.find((k) => k.child.key === key) || null;
  const main = (accept && kidOf(accept.child)) || kids[0] || null;
  return { scope: entry ? "entry" : kids.length ? "child" : "paper", names, kids, child: main ? main.child : null, paper, entry, accept, match: st.match || null, kidOf };
}
function fieldLabel(name) {
  const info = VM.fieldIndex.get(name);
  return info && info.field ? info.field.label || formatKey(name) : name;
}
const stageLetter = (i) => String.fromCharCode(97 + (i % 26));

// A stage's auto_id for a new entry or row: `first` when no sibling has a value in the field,
// else `next` with the smallest number no sibling uses ({first: "C", next: "T{n}"}: C, T1, T2 …).
function autoIdValue(ai, siblings) {
  const used = new Set(siblings.map((v) => (v === null || v === undefined ? "" : String(v).trim())).filter(Boolean));
  if (ai.first !== undefined && ai.first !== null && !used.size) return String(ai.first);
  for (let n = 1; n < 10000; n++) {
    const v = String(ai.next).replace("{n}", String(n));
    if (!used.has(v)) return v;
  }
  return null;
}
// A stage's auto ids: one object, or a list of them (one per level) on a stage with the entry's
// fields and a child's; each is matched to its level by the field it names.
function stageAutoIds(st) { return (Array.isArray(st.auto_id) ? st.auto_id : st.auto_id ? [st.auto_id] : []).filter((a) => a && a.field); }
function stageEntryAutoId(st) {
  const ai = stageAutoIds(st).find((a) => VM.entries.fields.some((f) => f.name === a.field)); if (!ai) return null;
  const v = autoIdValue(ai, (DATA.records || []).map((r) => (r.field_values || {})[ai.field]));
  return v === null ? null : { [ai.field]: v };
}

function addEntryButton() {
  const b = document.createElement("button");
  b.type = "button"; b.className = "stg-addtask chain-addres";
  b.textContent = `＋ add ${VM.entries.label.toLowerCase()}`;
  b.title = `a new ${VM.entries.label.toLowerCase()}, blank, every cell editable`;
  return b;
}

// The copy actions of a child stage: "copy <children> from <another entry>" and, where the stage
// declares copy_from_sibling, one "same as <reference>" button per row that is not the reference.
// The copy actions of a child block: "copy <children> from <another entry>" and, where the stage's
// copy_from_sibling names this child, one "same as <reference>" button per row that is not the reference.
function stageCopyControls(st, L, rec, recs, kid) {
  const child = kid.child, key = child.key, label = (child.label || key).toLowerCase();
  const rows = (rec.field_values || {})[key];
  const others = recs.filter((r) => r !== rec && Array.isArray((r.field_values || {})[key]) && r.field_values[key].length);
  let html = "";
  if (others.length) html += `<label class="muted">copy ${esc(label)}s from <select class="stg-copyfrom" data-rid="${esc(rec.id)}" data-child="${esc(key)}" title="a deep copy of that ${esc(VM.entries.label.toLowerCase())}'s ${esc(label)}s, replacing these">`
    + `<option value="">…</option>${others.map((r) => `<option value="${esc(r.id)}">${esc(entryTitle(VM, r, r.entry_index))} (${r.field_values[key].length})</option>`).join("")}</select></label>`;
  const cs = st.copy_from_sibling;
  const csKey = cs ? (cs.child || (L.kids.length === 1 ? L.kids[0].child.key : null)) : null;
  if (cs && csKey === key && Array.isArray(rows)) {
    const ref = rows.findIndex((r) => r && r[cs.when] === true);
    if (ref >= 0) {
      const refTitle = childTitle(child, rows[ref], ref);
      html += rows.map((r, j) => j === ref || !r ? "" : `<button type="button" class="stg-same" data-rid="${esc(rec.id)}" data-child="${esc(key)}" data-row="${j}" title="copy ${esc(cs.fields.map(fieldLabel).join(", "))} from ${esc(refTitle)}">${esc(childTitle(child, r, j))}: same as ${esc(refTitle)}</button>`).join("");
    }
  }
  return html ? `<div class="stg-copy">${html}</div>` : "";
}

// The stage's own cells: the paper fields; or, per entry, a strip (title, status, verify / flag,
// history, delete) with the stage's entry fields, or with the child's rows and the copy actions.
// A stage's `inline` groups: the rows of those fields side by side on one line (a period's year
// and month), each row kept as rendered — its key, value and wiring — inside a flex wrapper.
function inlineRows(root, st) {
  for (const grp of Array.isArray(st.inline) ? st.inline : []) {
    const rows = (Array.isArray(grp) ? grp : []).map((n) => root.querySelector(`.rv-row[data-field="${CSS.escape(String(n))}"]`)).filter(Boolean);
    if (rows.length < 2) continue;
    const wrap = document.createElement("div"); wrap.className = "rv-inline";
    rows[0].parentNode.insertBefore(wrap, rows[0]);
    rows.forEach((r) => wrap.appendChild(r));
  }
}
function stageCellsBlock(st, L, recs) {
  const box = document.createElement("div"); box.className = "stg-cells";
  box.innerHTML = `<div class="evi-sub stg-head">Fields</div>`;
  const unit = VM.entries.label.toLowerCase();
  if (L.paper) {                                           // the paper's cells first
    box.insertAdjacentHTML("beforeend", eviPaperBlock(L.paper, st));
    inlineRows(box, st);
    if (L.match) matchBlocks(box, L, recs);
    if (L.accept && L.kidOf(L.accept.child)) acceptButtons(box, L);
  }
  if (!L.entry && !L.kids.length) return box;
  if (!recs.length) {
    box.insertAdjacentHTML("beforeend", `<div class="stg-empty muted">${L.entry ? `No ${esc(unit)} yet — add one for each the paper reports.` : `Add a ${esc(unit)} first.`}</div>`);
    if (L.entry) box.appendChild(addEntryButton());
    return box;
  }
  for (const rec of recs) {
    const card = eviStripEl(rec); card.classList.add("evi-entry", "stg-entry");
    const fv = rec.field_values || {};
    if (L.entry) {
      const defs = VM.entries.fields.filter((f) => L.names.has(f.name));
      card.insertAdjacentHTML("beforeend", `<div class="rv-root stg-fields">${sectionedFields(st, defs, fv, "", { editable: true })}</div>`);
      inlineRows(card, st);
    }
    for (const kid of L.kids) {                              // each child's rows under the entry's cells
      const rows = fv[kid.child.key];
      // the rows carry their title ("C · control") when none of the title's fields is a cell of this stage
      const tf = [...(kid.child.title || "").matchAll(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g)].map((m) => m[1]);
      const rowTitle = tf.length > 0 && !tf.some((n) => kid.names.has(n));
      card.insertAdjacentHTML("beforeend", `<div class="rv-root stg-fields"><div class="rv-row rv-row-block rv-decl" data-field="${esc(kid.child.key)}">`
        + `<div class="rv-key" data-path="${esc(kid.child.key)}" title="${esc(kid.child.help || "")}">${esc(kid.child.label || formatKey(kid.child.key))}${Array.isArray(rows) ? ` <span class="muted">(${rows.length})</span>` : ""}</div>`
        + `<div class="rv-val rv-nested">${renderChild(kid.child, rows, { editable: true, show: kid.names, rowTitle })}</div></div></div>`
        + stageCopyControls(st, L, rec, recs, kid));
    }
    linkSelects(card, st, rec);
    box.appendChild(card);
  }
  if (L.entry) box.appendChild(addEntryButton());
  return box;
}

// match: the coder's units (the entries and the children the rule names) listed over the model's
// table, each matching column turned into a select fed by those units (saved like any enum cell),
// and under the table the units no row points to — the model's misses.
function unitOptions(recs, spec) {
  const out = [];
  for (const r of recs) {
    const fv = r.field_values || {};
    if (spec.from === "entry") {
      if (fv[spec.value] != null && fv[spec.value] !== "") out.push({ value: String(fv[spec.value]), label: `${fv[spec.value]} · ${fv[spec.label] ?? ""}`.trim() });
    } else {
      for (const x of (Array.isArray(fv[spec.from]) ? fv[spec.from] : [])) {
        if (!x || x[spec.value] == null || x[spec.value] === "") continue;
        if (spec.skip_when && x[spec.skip_when] === true) continue;          // the reference arm is nobody's match
        out.push({ value: String(x[spec.value]), label: `${x[spec.value]} · ${x[spec.label] ?? ""}`.trim() });
      }
    }
  }
  return out;
}
function matchBlocks(box, L, recs) {
  const mt = L.match, pm = DATA.paper_metadata || {}, rows = Array.isArray(pm[mt.table]) ? pm[mt.table] : [];
  const decl = box.querySelector(`.evi-paper .rv-decl[data-field="${mt.table}"]`); if (!decl) return;
  const kidSpecs = Object.values(mt.columns).filter((sp) => sp.from !== "entry");
  const lines = recs.map((r) => {
    const fv = r.field_values || {};
    const parts = kidSpecs.map((sp) => {
      const ch = VM.entries.children.find((c) => c.key === sp.from) || {}, xs = (Array.isArray(fv[sp.from]) ? fv[sp.from] : []).filter(Boolean);
      return `${esc((ch.label || sp.from).toLowerCase())}s: ${xs.length ? xs.map((x) => `<b>${esc(String(x[sp.value] ?? "?"))}</b> ${esc(String(x[sp.label] ?? ""))}`).join("; ") : "<i>none yet</i>"}`;
    });
    return `<li><b>${esc(entryTitle(VM, r, r.entry_index))}</b> — ${parts.join(" — ")}</li>`;
  });
  decl.insertAdjacentHTML("beforebegin", `<div class="stg-units"><div class="evi-sub">Your units</div>${lines.length ? `<ul>${lines.join("")}</ul>` : `<p class="muted">None yet — define them first.</p>`}</div>`);
  for (const [col, sp] of Object.entries(mt.columns)) {
    const opts = unitOptions(recs, sp);
    decl.querySelectorAll("table.rv-typed tbody tr[data-row]").forEach((tr) => {
      const i = Number(tr.dataset.row), path = `${mt.table}[${i}].${col}`;
      const cell = tr.querySelector(`[data-path="${path}"]`); if (!cell) return;
      const cur = rows[i] ? rows[i][col] : null;
      cell.outerHTML = `<span class="rv-selwrap stg-match" data-path="${esc(path)}" data-col="${esc(col)}"><select class="rv-select"><option value=""${cur == null || cur === "" ? " selected" : ""}>—</option>`
        + opts.map((o) => `<option value="${esc(o.value)}"${String(cur) === o.value ? " selected" : ""}>${esc(o.label)}</option>`).join("") + `</select></span>`;
    });
  }
  const miss = document.createElement("div"); miss.className = "stg-misses";
  decl.insertAdjacentElement("afterend", miss);
  const render = () => {
    const out = [];
    for (const [col, sp] of Object.entries(mt.columns)) {
      if (sp.from === "entry") continue;
      const used = new Set([...decl.querySelectorAll(`.stg-match[data-col="${col}"] select`)].map((x) => x.value).filter(Boolean));
      const ch = VM.entries.children.find((c) => c.key === sp.from) || {};
      const left = unitOptions(recs, sp).filter((o) => !used.has(o.value));
      if (left.length) out.push(`<li>${esc((ch.label || sp.from).toLowerCase())}s no row points to: ${left.map((o) => esc(o.label)).join("; ")}</li>`);
    }
    miss.innerHTML = `<div class="evi-sub">Not matched by the model</div>` + (out.length ? `<ul>${out.join("")}</ul>` : `<p class="muted">every unit of yours has a row</p>`);
  };
  render();
  decl.addEventListener("change", (e) => { if (e.target.closest(".stg-match")) render(); });
}

// accept_rows: a "＋ row" on every row of the model's table — accepted rows show "✓ row".
// link: a child field that names a sibling row (the reference arm a treatment arm is compared
// with) becomes a select of the sibling rows whose `when` field is true; on a row whose
// `skip_when` field is true (the reference arm itself) the cell is a dash.
function linkSelects(card, st, rec) {
  for (const lk of st.link || []) {
    const rows = ((rec.field_values || {})[lk.child] || []);
    const opts = rows.map((r, j) => [r, j]).filter(([r]) => r && (!lk.when || r[lk.when] === true) && r[lk.value] != null && r[lk.value] !== "")
      .map(([r]) => ({ value: String(r[lk.value]), label: `${r[lk.value]} · ${r[lk.label] ?? ""}`.trim() }));
    rows.forEach((r, j) => {
      const path = `${lk.child}[${j}].${lk.field}`;
      const cell = card.querySelector(`[data-path="${path}"]`); if (!cell || !r) return;
      if (lk.skip_when && r[lk.skip_when] === true) { cell.outerHTML = `<span class="rv-null" title="the reference arm: nothing to compare it with">—</span>`; return; }
      const cur = r[lk.field] == null ? "" : String(r[lk.field]);
      cell.outerHTML = `<span class="rv-selwrap stg-link" data-path="${esc(path)}"><select class="rv-select" title="the reference arm this arm is compared with; blank: the task's single one">`
        + `<option value=""${cur === "" ? " selected" : ""}>—</option>` + opts.filter((o) => o.value !== String(r[lk.value] ?? ""))
          .map((o) => `<option value="${esc(o.value)}"${cur === o.value ? " selected" : ""}>${esc(o.label)}</option>`).join("") + `</select></span>`;
    });
  }
}

// A paper table's rows that have evidence of their own (paper_metadata.<table>[i]) get a page
// tag in their citation cell, and the row opens the passage on a click: on its text — the head
// of a stacked block, a cell of a table row — as much as on the tag. The text is editable, so
// the click also places the caret; a further click inside the cell being edited only moves it.
// Controls (buttons, selects, ticks) and cells with a citation of their own keep their own job.
function wirePaperRowCites(panel) {
  panel.querySelectorAll(".evi-paper .rv-decl[data-field] table.rv-typed, .evi-paper .rv-decl[data-field] .rv-stack").forEach((table) => {
    const field = table.closest(".rv-decl").dataset.field;
    table.querySelectorAll("tbody tr[data-row], :scope > .rv-stackrow[data-row]").forEach((tr) => {
      const want = `paper_metadata.${field}[${tr.dataset.row}]`;
      const ids = (DATA.evidence || []).map((ev, i) => ({ ev, i })).filter(({ ev }) => ev.field_path === want).map(({ i }) => i);
      if (!ids.length) return;
      const page = DATA.evidence[ids[0]].page || 1, cite = tr.querySelector("td.rv-rowcite, .rv-stacklead > .rv-rowcite");
      const snippet = DATA.evidence[ids[0]].snippet || "";
      if (cite && !cite.children.length) cite.innerHTML = `<button type="button" class="ev-cite" data-eids="${ids.join(",")}" data-page="${page}" title="${esc(`open the passage, p. ${page}${snippet ? "\n" + snippet : ""}`)}">p.${page}</button>`;
      tr.classList.add("stg-cited");
      let editing = false;   // the click landed in the cell that already had the caret
      tr.addEventListener("mousedown", (e) => { const ed = e.target.closest("[contenteditable]"); editing = !!ed && document.activeElement === ed; });
      tr.addEventListener("click", (e) => {
        if (e.target.closest("button, a, select, input, label, .rv-selwrap, .rv-multi")) return;
        if (e.target.closest(".rv-cited, .rv-cited-nofix, .rv-linked, .rv-covered")) return;   // its own citation jumps by itself
        if (editing) return;
        jumpToEvidence(page, ids);
      });
      tr.addEventListener("mouseenter", () => showEvidence(ids)); tr.addEventListener("mouseleave", () => hideEvidence(ids));
      const b = cite && cite.querySelector(".ev-cite[data-eids]");
      if (b) { b.onclick = (e) => { e.stopPropagation(); jumpToEvidence(page, ids); }; }
    });
  });
}

// accept_rows: a "＋ row" on every row of the model's table — accepted rows show "✓ row". With
// group_by, a header opens each group (an estimand) naming the unit of the coder's it was matched
// to, from the lookup table; a group whose match says drop is struck through.
function acceptButtons(box, L) {
  const ar = L.accept, rows = (DATA.paper_metadata || {})[ar.from], kid = L.kidOf(ar.child);
  const table = box.querySelector(`.evi-paper .rv-decl[data-field="${ar.from}"] table.rv-typed`);
  if (!table || !Array.isArray(rows) || !kid) return;
  const head = table.querySelector("thead tr th");                // the button sits at the row's start, next to the citation cell
  if (head) head.insertAdjacentHTML("afterend", `<th class="stg-accept-h"></th>`);
  const label = (kid.child.label || kid.child.key).toLowerCase();
  const ncols = table.querySelectorAll("thead th").length;
  const lks = Array.isArray(ar.lookup) ? ar.lookup : ar.lookup ? [ar.lookup] : [];
  const ltab = lks.length ? (DATA.paper_metadata || {})[lks[0].table] : null;
  let last = null;
  table.querySelectorAll("tbody tr[data-row]").forEach((tr) => {
    const i = Number(tr.dataset.row), row = rows[i] || {}, done = row[ar.verdict_column] === ar.accepted;
    if (ar.group_by && row[ar.group_by] != null && String(row[ar.group_by]) !== last) {
      last = String(row[ar.group_by]);
      const m = Array.isArray(ltab) ? ltab.find((r) => r && String(r[lks[0].key_column]) === last) : null;
      const unit = m ? lks.map((l) => m[l.take_column]).filter((v) => v != null && v !== "") : [];
      const verdict = m && m.match != null && m.match !== "" ? String(m.match) : "";
      tr.insertAdjacentHTML("beforebegin", `<tr class="stg-group${/drop/.test(verdict) ? " dropped" : ""}"><td colspan="${ncols}"><b>${esc(last)}</b>`
        + (unit.length ? ` → yours: ${esc(unit.join(" · "))}` : ` → not matched to a unit of yours yet`) + (verdict ? ` <span class="muted">(${esc(verdict)})</span>` : "") + `</td></tr>`);
    }
    const cite = tr.querySelector("td"); if (!cite) return;
    cite.insertAdjacentHTML("afterend", `<td class="stg-accept-c"><button type="button" class="stg-accept${done ? " done" : ""}" data-row="${i}"${done ? " disabled" : ""}`
      + ` title="${done ? "accepted into a row" : esc(`accept: a new ${label} row with these values, this row marked ${ar.accepted}`)}">${done ? "✓ row" : "＋ row"}</button></td>`);
  });
}

// The model's table row becomes a child row of the entry its task column names (the only
// entry, or one the coder picks): same-named columns copied, the row's id written into the
// child's id field, the table row's verdict set — logged like any added row.
// The model's table row becomes a child row of the entry its task column (or a $entry lookup)
// names — the only entry, or one the coder picks: same-named columns copied, the lookups' values
// added, the row's id written into the child's id field, the table row's verdict set.
async function acceptRow(L, recs, i) {
  const ar = L.accept, kid = L.kidOf(ar.child), pm = DATA.paper_metadata || {};
  const rows = Array.isArray(pm[ar.from]) ? pm[ar.from] : [], src = rows[i];
  if (!src || !kid) return;
  const child = kid.child, unit = VM.entries.label.toLowerCase();
  const lks = Array.isArray(ar.lookup) ? ar.lookup : ar.lookup ? [ar.lookup] : [];
  const extra = {}; let entryWant = null;
  for (const lk of lks) {
    const hit = (Array.isArray(pm[lk.table]) ? pm[lk.table] : []).find((r) => r && r[lk.key_column] != null && String(r[lk.key_column]) === String(src[lk.key_column]));
    const v = hit ? hit[lk.take_column] : null;
    if (v == null || v === "") continue;
    if (lk.into_field === "$entry") entryWant = v; else extra[lk.into_field] = v;
  }
  const want = entryWant != null ? entryWant : ar.task_column ? src[ar.task_column] : null;
  let rec = want != null && VM.entries.id_field
    ? recs.find((r) => String(((r.field_values || {})[VM.entries.id_field]) ?? "") === String(want)) || null : null;
  if (!rec && recs.length === 1) rec = recs[0];
  if (!rec) {
    if (!recs.length) { alert(`Add a ${unit} first: the row needs one to go under.`); return; }
    const pick = prompt(`Which ${unit} does this row belong to?\n${recs.map((r, k) => `${k + 1} = ${entryTitle(VM, r, r.entry_index)}`).join("\n")}`, "1");
    rec = recs[Number(pick) - 1] || null;
    if (!rec) return;
  }
  const row = blankRow(child.fields);
  const skip = new Set(ar.skip_fields || []);
  for (const f of child.fields) {
    if (f.name !== ar.id_field && !skip.has(f.name) && src[f.name] !== undefined && src[f.name] !== null) row[f.name] = JSON.parse(JSON.stringify(src[f.name]));
  }
  Object.assign(row, extra);
  row[ar.id_field] = src[ar.id_column] == null ? null : String(src[ar.id_column]);
  if (!rec.field_values) rec.field_values = {};
  if (!Array.isArray(rec.field_values[child.key])) rec.field_values[child.key] = [];
  const list = rec.field_values[child.key];
  list.push(row);
  try {
    await saveWholeRecord(rec, [{ field_path: `${child.key}[${list.length - 1}]`, original_value: null,
                                 final_value: `(row accepted from ${ar.from}[${i}]${src[ar.id_column] ? " " + src[ar.id_column] : ""})` }]);
    await savePaperPath(`${ar.from}[${i}].${ar.verdict_column}`, ar.accepted);
    maybeOfferRepublish(); rerenderKeep();
  } catch (e) { list.pop(); alert(saveProblem("accept the row", e)); }
}

function renderStagesPanel(panel, rv) {
  const stages = rv.stages || [];
  STAGE = Math.max(0, Math.min(STAGE, stages.length - 1));
  const st = stages[STAGE] || {}, L = stageLevel(st);
  const unit = VM.entries.label.toLowerCase();
  const units = unit.endsWith("s") ? unit : `${unit}s`;      // a label given in the plural ("Tasks") stays as it is
  renderReviewHead(panel);
  const pr = docProgress();
  const confirmed = DATA._sentinel && DATA._sentinel.verification_status === "verified";
  const bar = document.createElement("div"); bar.className = "stg-bar";
  bar.innerHTML = `<button type="button" class="chain-nav stg-prev" title="previous stage ([)"${STAGE > 0 ? "" : " disabled"}>‹</button>`
    + stages.map((s, i) => `<button type="button" class="stg-tab${i === STAGE ? " active" : ""}" data-i="${i}" title="${esc(s.help || "")}"><span class="stg-k">${stageLetter(i)}</span> ${esc(s.label || s.id)}</button>`).join("")
    + `<button type="button" class="chain-nav stg-next" title="next stage (])"${STAGE < stages.length - 1 ? "" : " disabled"}>›</button>`
    + `<span class="stg-prog muted">${pr.total ? (pr.done ? (paperVerify() ? "✓ paper done" : `✓ every ${esc(unit)} verified`) : paperVerify() ? "" : `${pr.reviewed} / ${pr.total} ${esc(units)} verified`) : `no ${esc(units)} yet`}</span>`
    + (pr.total && !pr.done ? `<button type="button" class="btn btn-ghost" id="stg-verifyall" title="${paperVerify() ? "mark this paper done (every task recorded as reviewed)" : `mark every unreviewed ${esc(unit)} verified — the paper is done when all are`}">${paperVerify() ? "✓ done with this paper" : `✓ verify all ${esc(units)}`}</button><span class="stg-owe" id="stg-owe"></span>` : "")
    + (!pr.total && DATA._sentinel ? (confirmed ? `<span class="status verified" id="noconfirm">✓ Confirmed — no ${esc(units)}</span>` : `<button type="button" class="btn btn-ghost" id="noconfirm" title="this paper genuinely reports no ${esc(unit)}">✓ Confirm — no ${esc(units)} here</button>`) : "");
  panel.appendChild(bar);
  if (st.help) { const help = document.createElement("div"); help.className = "stg-help"; help.innerHTML = renderMarkdown(st.help); panel.appendChild(help); }
  // evidence "none": the coder judges from the paper — no item list, no fold, no highlights of
  // the items in the PDF; the page tags of a paper table's rows still open the page
  const noEv = st.evidence === "none";
  document.body.classList.toggle("stg-noev", noEv);
  const { groups, parsed, recs } = mergedItems(rv);
  let inStage = noEv ? [] : groups.filter((g) => [...g.names].some((n) => L.names.has(n)));
  let rest = noEv ? [] : groups.filter((g) => !inStage.includes(g));
  // a stage whose block draws an exhibit's grid (the check task's drawn table): the pane opens on
  // that exhibit's transcription, the paper's other items folded under "other evidence"
  const drawn = noEv || !Array.isArray(st.blocks) || !taskMode() ? [] : gridIds(st, DATA, VM, DATA.task.sampled || null);
  if (drawn.length) {
    const own = inStage.filter((g) => { const it = parsed.get(g.n); return it && it.kind === "table" && drawn.some((id) => captionNames((it.lines || []).join("\n"), id)); });
    if (own.length) { rest = [...inStage.filter((g) => !own.includes(g)), ...rest]; inStage = own; }
  }
  // the cursor: on the first item when a stage opens (or the paper changes), else where it was
  const key = `${DOCID}|${STAGE}`;
  if (STAGE_KEY !== key) { STAGE_KEY = key; STAGE_CUR = 0; }
  STAGE_ITEMS = inStage;
  // a template stage without evidence items: the PDF still opens at what the task drew (the drawn
  // exhibit's own passage — its caption as the extraction located it), not at the paper's first page
  if (noEv && Array.isArray(st.blocks) && taskMode()) { const a = drawnAnchor(st); if (a) STAGE_ITEMS = [a]; }
  STAGE_CUR = Math.max(0, Math.min(inStage.length - 1, STAGE_CUR));
  // EVIDENCE in the right column's upper pane, FIELDS in the panel
  const evbox = document.createElement("div"); evbox.className = "stg-evidence";
  evbox.innerHTML = noEv ? "" : `<div class="evi-sub stg-head">Evidence${inStage.length ? ` · ${inStage.length} item${inStage.length === 1 ? "" : "s"}` : ""}</div>`;
  inStage.forEach((g, i) => {
    const el = renderEviItem(g, parsed.get(g.n), recs, null, { bare: true });
    el.dataset.i = String(i); if (i === STAGE_CUR) el.classList.add("cur");
    el.title = "click: show in the PDF (→ / ← move on)";
    evbox.appendChild(el);
  });
  if (!inStage.length && !noEv) evbox.insertAdjacentHTML("beforeend", `<p class="muted stg-noitems">No item bears on this stage's fields; judge them from the PDF.</p>`);
  if (rest.length) {
    const det = document.createElement("details"); det.className = "stg-other";
    det.innerHTML = `<summary>other evidence (${rest.length})</summary>`;
    for (const g of rest) det.appendChild(renderEviItem(g, parsed.get(g.n), recs, null, { bare: true }));
    evbox.appendChild(det);
  }
  const marks = document.createElement("div"); marks.className = "stg-marks";   // the coder's own marks, per paper
  marks.innerHTML = marksBlockHtml(); wireMarksBlock(marks);
  evbox.appendChild(marks);
  const evhost = $("#evpane") || panel;                     // the panel itself on a page without the pane
  if (evhost !== panel) evhost.innerHTML = "";
  evhost.appendChild(evbox);
  panel.appendChild(Array.isArray(st.blocks) ? taskCellsBlock(st, recs) : stageCellsBlock(st, L, recs));
  const foot = document.createElement("div"); foot.className = "stg-foot";
  foot.innerHTML = `<button type="button" class="chain-nav stg-foot-prev" title="previous stage ([)">◂</button><button type="button" class="btn btn-ghost stg-next"></button>`;
  panel.appendChild(foot);
  wireEvidencePanel(panel, recs);
  if (evhost !== panel) wireEvidencePanel(evbox, recs);
  wireStagePanel(panel, recs, st, L, evbox);
  if (Array.isArray(st.blocks)) wireTaskPanel(panel, recs);
  updateTaskOwed();
  evbox.querySelectorAll(":scope > .evi-item[data-i]").forEach((el) => {
    const g = inStage[Number(el.dataset.i)];
    el.addEventListener("click", (e) => { if (e.target.closest("button, a, select, input, [contenteditable]")) return; stageCursor(Number(el.dataset.i)); });
    if (g.ids.length) { el.addEventListener("mouseenter", () => showEvidence(g.ids)); el.addEventListener("mouseleave", () => hideEvidence(g.ids)); }
  });
  setContextEvidence(noEv ? null : inStage.flatMap((g) => g.ids));
  if (noEv) clearSelection();                              // the item lit on the previous stage goes dark
  if (STAGE_SHOWN !== `${key}|${STAGE_CUR}`) stageShowItem();     // a new stage or paper: the PDF moves; an edit's redraw leaves it
}

// Redraw the panel after a structural edit, keeping the scroll position.
function rerenderKeep() {
  const tops = ["#panel", "#panelbody", "#evpane"].map((s) => [$(s), $(s) ? $(s).scrollTop : 0]);
  renderPanel();
  for (const [el, top] of tops) if (el) el.scrollTop = top;
}
function stageStep(dir) {
  const n = ((stagesSpec() || {}).stages || []).length;
  STAGE = Math.max(0, Math.min(n - 1, STAGE + dir));
  renderPanel();
  for (const s of ["#panel", "#panelbody"]) if ($(s)) $(s).scrollTop = 0;
}

async function verifyAll(btn) {
  btn.disabled = true;
  const task = taskKey();
  if (task) { const c = taskOwed(); if (c.missing.length) { alert(`${c.missing.length} required answer${c.missing.length === 1 ? "" : "s"} still missing: ${c.missing.slice(0, 5).map((m) => m.label).join(", ")}${c.missing.length > 5 ? "…" : ""}`); updateTaskOwed(); return; } }
  try {
    for (const rec of DATA.records || []) {
      if (rec.verification_status === "verified" || rec.verification_status === "flagged") continue;
      await api.verify(rec.id, task ? { status: "verified", task } : { status: "verified" });
      rec.verification_status = "verified";
      if (QUEUE) queueMark(rec, "verified");                  // the queue bar and the sidebar count the paper
    }
    maybeOfferRepublish(); refreshNavState(); rerenderKeep();
    if (QUEUE) { renderQueueBar(); renderDocTabs(); }
  } catch (e) { btn.disabled = false; alert("verify failed: " + e.message); }
}

function wireStagePanel(panel, recs, st, L, evbox = panel) {
  const byId = new Map(recs.map((r) => [r.id, r]));
  panel.querySelectorAll(".stg-tab").forEach((b) => (b.onclick = () => stageStep(+b.dataset.i - STAGE)));
  const prev = panel.querySelector(".stg-prev"), next = panel.querySelector(".stg-next");
  if (prev) prev.onclick = () => stageStep(-1);
  if (next) next.onclick = () => stageStep(1);
  panel.querySelectorAll(".stg-addtask").forEach((b) => (b.onclick = () => doAddFinding(stageEntryAutoId(st))));
  const nx = panel.querySelector(".stg-foot .stg-next"), pv = panel.querySelector(".stg-foot .stg-foot-prev");
  if (nx) nx.onclick = () => {
    if (stageFootState() === "stage") stageStep(1);
    else if (paperVerify() && docProgress().total && !docProgress().done) verifyAll(nx);
    else for (const sel of ["#panel", "#panelbody"]) if ($(sel)) $(sel).scrollTo({ top: 0, behavior: "smooth" });
  };
  if (pv) pv.onclick = () => stageStep(-1);
  // a page tag in the list: that item becomes current and the column opens on it if collapsed;
  // a tag in the "other evidence" fold opens the column and jumps as the generic tag does
  evbox.querySelectorAll(".stg-evidence > .evi-item[data-i] .ev-cite[data-eids]").forEach((b) => (b.onclick = (e) => {
    e.stopPropagation();
    if (!stagePdfOpen()) togglePdf(true, false);
    STAGE_SHOWN = ""; stageCursor(Number(b.closest(".evi-item").dataset.i));
  }));
  evbox.querySelectorAll(".stg-evidence .stg-other .ev-cite[data-eids]").forEach((b) => {
    const jump = b.onclick;
    b.onclick = (e) => { if (!stagePdfOpen()) togglePdf(true, false); if (jump) jump(e); };
  });
  updateStageFoot();
  const va = panel.querySelector("#stg-verifyall"); if (va) va.onclick = () => verifyAll(va);
  const nc = panel.querySelector("button#noconfirm"); if (nc) nc.onclick = () => confirmNoRecords(nc);
  const fill = L.kids.length ? (path, rows) => {                   // the stage's auto id for the child the row is added to
    const kid = L.kidOf(path), ai = kid ? stageAutoIds(st).find((a) => (kid.child.fields || []).some((f) => f.name === a.field)) : null;
    if (!ai) return null;
    const v = autoIdValue(ai, rows.map((r) => (r || {})[ai.field]));
    return { [ai.field]: v, ...(ai.first_values && ai.first != null && v === String(ai.first) ? ai.first_values : {}) };
  } : null;
  panel.querySelectorAll(".stg-cells .evi-entry[data-rid]").forEach((box) => {
    const rec = byId.get(box.dataset.rid); if (rec) wireTableRows(box, rec, rerenderKeep, fill);
  });
  panel.querySelectorAll(".stg-copyfrom").forEach((sel) => (sel.onchange = async () => {
    const rec = byId.get(sel.dataset.rid), src = byId.get(sel.value), kid = L.kidOf(sel.dataset.child); sel.value = "";
    if (!rec || !src || !kid) return;
    const key = kid.child.key, label = (kid.child.label || key).toLowerCase();
    const have = Array.isArray((rec.field_values || {})[key]) ? rec.field_values[key].length : 0;
    if (have && !confirm(`Replace the ${have} ${label}${have === 1 ? "" : "s"} of ${entryTitle(VM, rec, rec.entry_index)} with a copy of those of ${entryTitle(VM, src, src.entry_index)}? The change is logged.`)) return;
    const was = JSON.parse(JSON.stringify((rec.field_values || {})[key] || []));
    const copy = stripRowIds(JSON.parse(JSON.stringify(src.field_values[key])));
    if (!rec.field_values) rec.field_values = {};
    rec.field_values[key] = copy;
    try {
      await saveWholeRecord(rec, [{ field_path: key, original_value: `(${have} ${label}${have === 1 ? "" : "s"})`, final_value: `(${copy.length} ${label}${copy.length === 1 ? "" : "s"} copied from ${entryTitle(VM, src, src.entry_index)})` }]);
      maybeOfferRepublish(); rerenderKeep();
    } catch (e) { rec.field_values[key] = was; alert("copy failed: " + e.message); }
  }));
  panel.querySelectorAll(".stg-same").forEach((b) => (b.onclick = async () => {
    const rec = byId.get(b.dataset.rid), j = Number(b.dataset.row), cs = st.copy_from_sibling, kid = L.kidOf(b.dataset.child);
    if (!rec || !cs || !kid) return;
    const rows = (rec.field_values || {})[kid.child.key] || [];
    const ref = rows.find((r) => r && r[cs.when] === true), row = rows[j];
    if (!ref || !row) return;
    const diff = [], was = {};
    for (const f of cs.fields) {
      const from = ref[f] === undefined ? null : ref[f], to = row[f] === undefined ? null : row[f];
      if (JSON.stringify(from) === JSON.stringify(to)) continue;
      was[f] = row[f];
      diff.push({ field_path: `${kid.child.key}[${j}].${f}`, original_value: to, final_value: from });
      row[f] = JSON.parse(JSON.stringify(from));
    }
    if (!diff.length) return;
    try { await saveWholeRecord(rec, diff); maybeOfferRepublish(); rerenderKeep(); }
    catch (e) { for (const [f, v] of Object.entries(was)) row[f] = v; alert(saveProblem("copy the values", e)); }
  }));
  if (L.accept) panel.querySelectorAll(".stg-accept[data-row]").forEach((b) => (b.onclick = () => acceptRow(L, recs, Number(b.dataset.row))));
  wirePaperRowCites(panel);
  // an entry's child table whose rows cite nothing (the coder's own) drops its empty citation column
  panel.querySelectorAll(".stg-entry table.rv-typed").forEach((t) => {
    if (![...t.querySelectorAll("td.rv-rowcite")].some((c) => c.querySelector(".ev-cite:not(.ev-none)"))) t.classList.add("rv-nocite");
  });
}

// The sub-entries (arms, results …) are added and edited on the generic tabs: switch to the
// fields view of this entry and open the tab that holds the sub-entry.
function eviOpenFields(rec, childKey) {
  CHAIN_OFF = true;
  const idx = (DATA.records || []).indexOf(rec);
  if ((DATA.records || []).length > 1 && idx >= 0) PANEL_SEL = idx;
  renderPanel();
  const card = document.querySelector(`.record[data-rid="${rec.id}"]`); if (!card) return;
  const ti = VM.tabs.findIndex((t) => t.fields.includes(childKey));
  const tabs = card.querySelectorAll(".subtab");
  if (ti >= 0 && tabs[ti]) tabs[ti].click();
  card.scrollIntoView({ block: "start", behavior: "smooth" });
}

// ── change history (verification events, across sessions) ────────────────────
async function toggleHistory(card, rec) {
  const body = card.querySelector(".histbody");
  if (!body.hidden) { body.hidden = true; return; }
  body.hidden = false; body.innerHTML = '<span class="muted">loading…</span>';
  try {
    const { events } = await api.recordEvents(rec.id);
    body.innerHTML = events.length ? events.map(fmtEvent).join("")
      : '<span class="muted">no changes recorded yet</span>';
  } catch (e) { body.innerHTML = `<span class="muted">${esc(e.message)}</span>`; }
}
function fmtEvent(e) {
  const who = e.verifier_email || e.verifier_kind || "someone";
  const when = (e.created_at || "").replace("T", " ").slice(0, 16);
  const changes = Array.isArray(e.diff)
    ? e.diff.filter((d) => d.original_value !== d.final_value).map((d) =>
        `<div class="hist-diff"><code>${esc(d.field_path)}</code>: `
        + `${esc(String(d.original_value))} → <b>${esc(String(d.final_value))}</b></div>`).join("")
    : "";
  const note = e.notes ? `<div class="hist-note">${esc(e.notes)}</div>` : "";
  const marks = (e.highlights || []).map((h) => `<div class="hist-note hist-mark">⚑ p.${h.page} “${esc(h.text)}”</div>`).join("");
  return `<div class="hist-row"><span class="hist-meta">${esc(e.status)} · ${esc(who)} · ${esc(when)}</span>${note}${marks}${changes}</div>`;
}

// ── value ↔ evidence linking ────────────────────────────────────────────────
// evidence.field_path is full ("records[0].estimates._table[0].coefficient");
// grammar value cells carry a record-relative data-path. Strip the core prefix.
function stripCore(fp) {
  if (!fp) return "";
  return fp.replace(/^[a-zA-Z_][a-zA-Z0-9_]*(?:\._table)?\[\d+\]\.?/, "").replace(/\._table\[/g, "[");
}

// Tokenise a record-relative data-path — "a", "a.b", "a[0].b", "a._table[0].c" — into keys
// and indices. Declared field names never contain "." or "[", so this is exact for them.
function pathTokens(path) {
  const toks = [];
  String(path).replace(/[^.[\]]+|\[(\d+)\]/g, (m, idx) => (toks.push(idx !== undefined ? Number(idx) : m), ""));
  return toks;
}
function setByPath(obj, path, value) {
  const toks = pathTokens(path);
  if (!toks.length) return;
  let cur = obj;
  for (let k = 0; k < toks.length - 1; k++) {
    const key = toks[k];
    if (cur[key] == null || typeof cur[key] !== "object") cur[key] = typeof toks[k + 1] === "number" ? [] : {};
    cur = cur[key];
  }
  cur[toks[toks.length - 1]] = value;
}
function getByPath(obj, path) {
  let cur = obj;
  for (const t of pathTokens(path)) { if (cur == null || typeof cur !== "object") return undefined; cur = cur[t]; }
  return cur;
}

// Persist ONE field correction through the verify layer — so the change lands in the record
// (→ export + reload) and the audit trail, not just the UI. Shared by text cells + typed
// controls. Returns the save promise.
//
// The page's copy of the record changes AT ONCE, and only the edited cell travels: the
// server sets it on the record as stored, so saves of different cells may cross on the wire
// and all land. Two edits of the SAME cell go out in order; a structural edit (the whole
// record) waits for everything before it and holds everything after it. (Before, each save
// sent the whole record as the page knew it, updated only when the server had answered — so
// two quick edits raced, the later one carrying the earlier cell's old value, and the server
// kept that: edits "came back" on the next reload.)
const PENDING = new Map();           // record id → the saves of it still in flight
const LAST = new Map();              // "record|cell" or "record|*" → the save a next one of it waits for
function track(recId, key, p) {
  const set = PENDING.get(recId) || new Set(); PENDING.set(recId, set); set.add(p);
  LAST.set(key, p);
  p.catch(() => {}).then(() => { set.delete(p); if (!set.size) PENDING.delete(recId); if (LAST.get(key) === p) LAST.delete(key); });
  return p;
}
function queueSave(recId, path, fn) {
  const after = [LAST.get(`${recId}|${path}`), LAST.get(`${recId}|*`)].filter(Boolean);
  return track(recId, `${recId}|${path}`, Promise.allSettled(after).then(fn));
}
// what is still on its way to the server — a paper switch waits for it before re-reading
function pendingSaves() { return Promise.allSettled([...PENDING.values()].flatMap((set) => [...set])); }
// leaving the page with a save still out would lose it: ask first
window.addEventListener("beforeunload", (e) => { if (PENDING.size) { e.preventDefault(); e.returnValue = ""; } });
// After the first review action in a published dataset, offer once to push the changes as a
// new version — the GitHub copy is what people cite, so it should not silently drift.
let REPUBLISH_OFFERED = false;
async function maybeOfferRepublish() {
  if (CODER) return;                                               // a coding changes no published dataset
  if (!PROJECT || REPUBLISH_OFFERED) return;
  REPUBLISH_OFFERED = true;
  try {
    const ov = await api.datasetOverview(PROJECT);
    if (ov.publish_status !== "published") return;
    const v = (ov.version || 1) + 1;
    if (!confirm(`This dataset is published on GitHub. Publish your changes as version ${v} when you are done?\n\nOK opens the pull request now; Cancel leaves the published copy as it is (you can publish the update from the dataset page later).`)) return;
    await api.publishDataset(PROJECT, { target: ov.catalogue === false ? "github" : "github+metalens" });
    alert(`Pull request opened for version ${v}. The catalogue switches to it once merged.`);
  } catch { /* offer only; never block the save */ }
}

function saveFieldEdit(rec, card, path, newVal, origVal) {
  if (!rec.field_values) rec.field_values = {};
  setByPath(rec.field_values, path, newVal);        // now — later saves and renders see it
  // A value edit is a CORRECTION (logged for provenance/audit), NOT a verification —
  // it must not mark the record "verified"; that stays the explicit ✓ button's job.
  return queueSave(rec.id, path, () => api.verify(rec.id, {
    status: "corrected",
    diff: [{ field_path: path, original_value: origVal, final_value: newVal }],
    patch: [{ field_path: path, value: newVal }],
  }, { keepalive: true })).then(() => maybeOfferRepublish())
    .catch((e) => { setByPath(rec.field_values, path, origVal); alert("save failed: " + e.message); });
}
// current stored value at a record-relative path (nested paths included) — the diff's original_value
function curVal(rec, path) { return getByPath(rec.field_values || {}, path); }

// Wire the typed controls (+ free-text cells when textToo) inside a container to
// onSave(path, value). Shared by record cards (per-record save), the paper panel and the
// legacy constant block. Handles select, allow_other, boolean selects, and multi-select.
function wireControls(container, onSave, textToo) {
  if (textToo) container.querySelectorAll(".rv-editable").forEach((cell) => {
    if (cell.classList.contains("study-ident")) return;   // identity has its own handler
    cell.dataset.orig = cell.textContent;
    cell.addEventListener("blur", () => {
      const now = cell.textContent;
      if (now === cell.dataset.orig) return;
      cell.classList.add("rv-edited");
      cell.classList.toggle("rv-empty", now.trim() === "");
      // cleared → null (not ""); a number typed into a numeric cell → number; a list cell → its
      // comma-separated items ([] when cleared); else text
      const val = cell.classList.contains("rv-listed") ? now.split(",").map((x) => x.trim()).filter(Boolean)
        : now.trim() === "" ? null
        : cell.classList.contains("rv-num") && !isNaN(Number(now)) ? Number(now) : now;
      Promise.resolve(onSave(cell.dataset.path, val)).then(() => (cell.dataset.orig = now));
    });
  });
  container.querySelectorAll(".rv-selwrap").forEach((wrap) => {
    const path = wrap.dataset.path, sel = wrap.querySelector(".rv-select"), other = wrap.querySelector(".rv-other");
    const isBool = wrap.classList.contains("rv-bool");
    const commit = (val) => { wrap.classList.add("rv-edited"); onSave(path, val); };
    sel.onchange = () => {
      sel.dataset.tip = selectTitle(sel); if (sel.hasAttribute("title")) sel.title = sel.dataset.tip;   // the chosen option's definition on hover
      if (sel.value === "__other__") { if (other) { other.hidden = false; other.focus(); } return; }
      if (other) other.hidden = true;
      if (isBool) { commit(sel.value === "" ? null : sel.value === "true"); return; }
      // keep the declared option's own type (1 stays a number, "rct" a string)
      const raw = sel.value || null;
      commit(raw !== null && /^-?\d+(\.\d+)?$/.test(raw) && [...sel.options].some((o) => o.value === raw && !isNaN(Number(raw))) ? Number(raw) : raw);
    };
    if (other) other.addEventListener("blur", () => { if (sel.value === "__other__") commit(other.value.trim() || null); });
  });
  container.querySelectorAll(".rv-multi").forEach((mbox) => {
    const path = mbox.dataset.path;
    const commit = () => { mbox.classList.add("rv-edited"); onSave(path, multiValues(mbox)); };
    // one listener on the box: a chip added later (a typed term, a synced twin) is covered too
    mbox.addEventListener("change", (e) => {
      const cb = e.target;
      if (!cb || cb.type !== "checkbox") return;
      if (cb.dataset.free && !cb.checked) cb.closest(".rv-chk").remove();   // an unticked term leaves the list
      commit();
    });
    const other = mbox.querySelector(".rv-multi-other");
    if (other) {
      const add = () => {
        const term = other.value.trim(); other.value = "";
        if (!term) return;
        const box = [...mbox.querySelectorAll('input[type="checkbox"]')].find((cb) => cb.value === term);
        if (box) { if (!box.checked) { box.checked = true; commit(); } return; }   // a declared code typed out: tick it
        other.insertAdjacentHTML("beforebegin", freeChip(term));
        commit();
      };
      other.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } });
      other.addEventListener("blur", add);
    }
  });
}

// A multi control's value: the ticked boxes in order — declared codes and the paper's own terms
// in one list. Setting a value ticks the declared boxes, drops the chips of terms no longer
// listed and adds a chip for every term that has no box, so twins of one cell agree.
function multiValues(mbox) {
  return [...mbox.querySelectorAll('input[type="checkbox"]:checked')].map((x) => x.value);
}
function multiSetValues(mbox, val) {
  const vals = (Array.isArray(val) ? val : []).map(String);
  mbox.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
    if (cb.dataset.free) { if (vals.includes(cb.value)) cb.checked = true; else cb.closest(".rv-chk").remove(); }
    else cb.checked = vals.includes(cb.value);
  });
  const have = new Set([...mbox.querySelectorAll('input[type="checkbox"]')].map((cb) => cb.value));
  const anchor = mbox.querySelector(".rv-multi-other");
  for (const x of vals) {
    if (have.has(x)) continue;
    if (anchor) anchor.insertAdjacentHTML("beforebegin", freeChip(x)); else mbox.insertAdjacentHTML("beforeend", freeChip(x));
    have.add(x);
  }
}

// A page-REFERENCE field (page / evidence_page / *_page) holds a page number, not a value
// that lives in the PDF — clicking it must never hunt that number (it would light up every
// matching digit). It still jumps to its covering (e.g. table-caption) evidence.
function isPageRef(path) {
  const leaf = (path || "").split(".").pop().replace(/\[\d+\]$/, "");
  return leaf === "page" || leaf === "evidence_page" || leaf.endsWith("_page");
}

// Declared documents: bind every cell to the most specific evidence that supports it —
// its own citation, else its row's, its table's, its entry's — and mark its citation
// state. A declared "value" field with nothing is visibly uncited. Orphans never attach.
// What the dataset's workflow checks found on this record: a note on the card (errors and
// warnings, with the check's name and message) and a mark on each cell a finding names.
function recFindings(rec) { return (DATA.findings || []).filter((f) => f.record_id === rec.id); }
function checkNoteHtml(rec) {
  const fs = recFindings(rec).filter((f) => f.severity !== "info");
  if (!fs.length) return "";
  const errs = fs.filter((f) => f.severity === "error").length;
  const shown = fs.slice(0, 2).map((f) => `${f.check}: ${f.message}`).join(" · ");
  return `<div class="check-note ${errs ? "cf-error" : "cf-warn"}" title="${esc(fs.map((f) => `${f.path || ""} — ${f.check}: ${f.message}`).join("\n"))}">`
    + `✗ ${fs.length} check finding${fs.length === 1 ? "" : "s"}${errs ? ` (${errs} error${errs === 1 ? "" : "s"})` : ""} — ${esc(shown)}${fs.length > 2 ? " · …" : ""}</div>`;
}
function markFindings(card, rec) {
  const byPath = new Map();
  for (const f of recFindings(rec)) if (f.path) byPath.set(f.path, f);
  card.querySelectorAll("[data-path]").forEach((cell) => {
    const f = byPath.get(cell.dataset.path);
    if (!f) return;
    cell.classList.add("cell-finding", `cf-${f.severity}`);
    cell.title = `${f.check}: ${f.message}`;
  });
}

function linkCells(card, rec) {
  markFindings(card, rec);
  card.querySelectorAll("[data-path]").forEach((cell) => {
    const p = cell.dataset.path;
    const leaf = p.split(".").pop().replace(/\[\d+\]$/, "");
    const info = VM.fieldIndex.get(leaf);
    const def = info && info.field ? info.field : null;
    const hit = evidenceFor(EV, VM, rec.id, p);
    const isControl = cell.classList.contains("rv-selwrap") || cell.classList.contains("rv-multi");
    const editable = cell.classList.contains("rv-editable") || isControl;
    const isKey = cell.classList.contains("rv-key");
    const hasValue = !isKey && (cell.classList.contains("rv-editable") || cell.classList.contains("rv-cell") || isControl)
      && !cell.classList.contains("rv-missing") && (isControl || cell.textContent.trim() !== "");
    // A field declared `evidence: value` must carry its OWN citation; the entry's or row's
    // identifying snippet covers `row` fields, not a number the coder has to check.
    const wantsOwn = def && def.evidence === "value";
    if (hit) {
      const exact = hit.kind === "exact";
      const anyRect = hit.ids.some((i) => EV.hasRect[i]);
      if (isKey) cell.classList.add("rv-linked");
      else if (exact) cell.classList.add(anyRect ? "rv-cited" : "rv-cited-nofix");
      else if (wantsOwn && hasValue) cell.classList.add("rv-uncited", "rv-covered");
      else cell.classList.add("rv-covered");
      cell.addEventListener("mouseenter", () => showEvidence(hit.ids));
      cell.addEventListener("mouseleave", () => hideEvidence(hit.ids));
      cell.addEventListener("click", () => verifyAndJump(cell, { ids: hit.ids, page: DATA.evidence[citeFor(cell, hit.ids)].page, exact, kind: hit.kind, locate: tableLocate(rec, p) }));
      return;
    }
    if (wantsOwn && hasValue) cell.classList.add("rv-uncited");
    // No cited evidence. Verbatim value-search is NUMERIC-only, so only numbers stay
    // clickable-to-locate; a text value with no cited snippet has nothing to jump to.
    if (cell.classList.contains("rv-num") && !isPageRef(p) && (!def || def.evidence !== "none")) {
      if (!editable) cell.classList.add("rv-probe");
      cell.addEventListener("click", () => locateAndFlash(cell));
    }
  });
  // row / table citation chips
  card.querySelectorAll(".rv-rowcite[data-rowpath]").forEach((slot) => {
    const rp = slot.dataset.rowpath;
    const ids = EV.rowCites.get(`${rec.id}|${rp}`);
    const cconf = (rec.child_confidence || {})[rp];
    let html = "";
    if (ids) html += `<button type="button" class="ev-cite" data-eids="${ids.join(",")}" data-page="${DATA.evidence[ids[0]].page || 1}" title="${esc(DATA.evidence[ids[0]].snippet || "")}">p.${DATA.evidence[ids[0]].page || "?"}</button>`;
    else html += `<span class="ev-cite ev-none" title="no citation for this row">–</span>`;
    if (cconf) {
      const worst = worstLevel(VM, cconf);
      html += renderConfDot(worst, VM.levels, Object.entries(cconf).map(([g, r]) => `${(VM.groups[g] || {}).label || g}: ${r.level}${r.notes ? ` — ${r.notes}` : ""}`).join("\n"));
    }
    slot.innerHTML = html;
  });
  card.querySelectorAll(".rc-conf[data-rowpath]").forEach((slot) => {
    const cconf = (rec.child_confidence || {})[slot.dataset.rowpath];
    if (!cconf) return;
    slot.innerHTML = Object.entries(cconf).map(([g, r]) => renderConfBadge(g, VM.groups[g], r, VM.levels)).join("");
  });
  wireConfBadges(card);
  card.querySelectorAll(".ev-cite[data-eids]").forEach((b) => {
    const ids = b.dataset.eids.split(",").map(Number);
    b.onclick = (e) => { e.stopPropagation(); jumpToEvidence(+b.dataset.page, ids); };
    b.onmouseenter = () => showEvidence(ids);
    b.onmouseleave = () => hideEvidence(ids);
  });
  // low-confidence fields: the coder looks there first
  card.querySelectorAll("[data-group]").forEach((el) => {
    const r = (rec.confidence || {})[el.dataset.group];
    if (!r || r.level == null) return;
    if (isLow(VM, r.level)) el.classList.add("rv-low");
    else if (VM.levels.indexOf(String(r.level)) > 0) el.classList.add("rv-medium");
  });
  // per sub-entry card (a condition …): what has NO evidence, summarised where the coder
  // looks — not only as markers on the individual cells
  card.querySelectorAll(".rv-card.rv-childrow[data-rowpath]").forEach((cc) => {
    const rp = cc.dataset.rowpath;
    const pre = `${rec.id}|${rp}`;
    const has = (m) => [...m.keys()].some((k) => k === pre || k.startsWith(pre + ".") || k.startsWith(pre + "["));
    const wrap = cc.closest("[data-child]");
    const info = wrap ? VM.fieldIndex.get(wrap.dataset.child) : null;
    const what = ((info && info.child && info.child.label) || "sub-entry").toLowerCase();
    const uv = cc.querySelectorAll(".rv-uncited").length;
    const ur = [...cc.querySelectorAll(".rv-rowcite[data-rowpath] .ev-none")].filter((e) => e.closest(".rv-rowcite").dataset.rowpath !== rp).length;
    cc.querySelectorAll(".rc-evsum").forEach((e) => e.remove());
    let msg = "";
    if (!has(EV.exact) && !has(EV.rowCites) && !has(EV.tableCites)) msg = `no evidence cited for this ${what}`;
    else if (uv || ur) msg = [uv ? `${uv} value${uv === 1 ? "" : "s"}` : "", ur ? `${ur} row${ur === 1 ? "" : "s"}` : ""].filter(Boolean).join(" and ") + " without evidence";
    if (msg) cc.querySelector(".rc-head").insertAdjacentHTML("afterend", `<div class="rc-evsum" title="cells marked “no evidence” have no citation of their own">⚠ ${esc(msg)}</div>`);
  });
}

// Legacy documents: the longest-prefix path match that predates declared evidence policy.
function linkValueCells(card, evs) {
  const linkable = evs.map(({ ev, i }) => ({ i, page: ev.page, path: stripCore(ev.field_path) }));
  card.querySelectorAll("[data-path]").forEach((cell) => {
    const p = cell.dataset.path;
    let best = null;                                   // most specific covering evidence
    for (const x of linkable) {
      const covers = x.path === "" || x.path === p || p.startsWith(x.path + ".") || p.startsWith(x.path + "[");
      if (covers && (!best || x.path.length > best.path.length)) best = x;
    }
    const isControl = cell.classList.contains("rv-selwrap") || cell.classList.contains("rv-multi");
    const editable = cell.classList.contains("rv-editable") || isControl;
    if (best) {
      cell.addEventListener("mouseenter", () => showEvidence(best.i));
      cell.addEventListener("mouseleave", () => hideEvidence(best.i));
      if (!editable) cell.classList.add("rv-linked");
      cell.addEventListener("click", () => verifyAndJump(cell, { ids: [best.i], page: best.page, exact: best.path === p }));
      return;
    }
    if (cell.classList.contains("rv-num") && !isPageRef(p)) {
      if (!editable) cell.classList.add("rv-probe");
      cell.addEventListener("click", () => locateAndFlash(cell));
    }
  });
}

// A NUMERIC value with no model-cited evidence → best-effort: find that exact number in
// the PDF and flash it. Verbatim search is numeric-only (text values jump to their cited
// snippet instead, never a verbatim value hunt). Silent when the number isn't found.
async function locateAndFlash(cell) {
  const txt = cellText(cell);
  if (!NUM_RE.test(txt)) return;               // numeric-only
  try {
    const r = await api.locateValue(DATA.document_id, txt.replace(/%$/, ""), 1);
    if (r && r.found) flashRects(r.page, r.rects);
  } catch { /* best-effort */ }
}

// Click a value with cited evidence. The universal rule (applies to every preset):
//   (a) TEXT value    → jump to the cited evidence snippet and flash it.
//   (b) NUMERIC value → search the exact number on the evidence page and highlight IT
//       (numbers are what readers verify); fall back to the snippet if it isn't there
//       verbatim (rounded / transformed / computed — a soft note, not an error).
const NUM_RE = /^-?\d[\d,]*(\.\d+)?%?$/;
// A row cited several times (the results table, a descriptives table, a methods sentence):
// a click on a NUMBER lands on the citation whose snippet carries that number, so the
// band-limited chase below finds it; otherwise the first citation.
function citeFor(cell, ids) {
  const txt = cellText(cell).replace(/%$/, "");
  if (!NUM_RE.test(txt) || ids.length < 2) return ids[0];
  const bare = txt.replace(/,/g, "");
  const hit = ids.find((i) => {
    const sn = String(DATA.evidence[i].snippet || "").replace(/,/g, "");
    return new RegExp(`(^|[^0-9.])${bare.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![0-9])`).test(sn);
  });
  return hit == null ? ids[0] : hit;
}

// A cell of a table field the preset lists under display.locate (numbers that are always
// printed in a table): {anchor} = the text that identifies the cell's printed row, e.g. the
// wording of its item, taken from the run's parameters. null for every other cell.
function tableLocate(rec, path) {
  const m = /(?:^|\.)(\w+)\[(\d+)\]\.(\w+)$/.exec(path || "");
  const rule = m && VM && VM.locate ? VM.locate[m[1]] : null;
  if (!rule) return null;
  let anchor = null;
  try {
    const row = ((rec.field_values || {})[m[1]] || [])[+m[2]] || {};
    const list = rule.anchor_param ? (DATA.params || {})[rule.anchor_param] : null;
    const k = rule.anchor_column ? row[rule.anchor_column] : null;
    if (Array.isArray(list) && Number.isInteger(+k) && list[+k - 1]) anchor = String(list[+k - 1]);
    // or the row's own text (how the paper names the two variables of an effect size)
    const own = (rule.anchor_fields || []).map((f) => row[f]).filter((v) => typeof v === "string" && v.trim());
    if (!anchor && own.length) anchor = own;
  } catch { /* no anchor */ }
  return { anchor };
}

async function verifyAndJump(cell, hit) {
  if (cell.nextElementSibling && cell.nextElementSibling.classList.contains("val-check"))
    cell.nextElementSibling.remove();
  // Jump to the cited snippet IMMEDIATELY — the rects are already in the DOM, so this is
  // instant. For a number we then refine to its exact location once the server search
  // returns; the user never waits on that round-trip to see the evidence.
  const txt = cellText(cell);
  const chased = NUM_RE.test(txt) && !isPageRef(cell.dataset.path);
  // presets with display.citation_flash:false (MASEMiner): the cited table/row is shown
  // steadily and only the number found inside it blinks
  jumpToEvidence(hit.page, hit.ids, { flash: !(chased && ((VM && VM.citationFlash === false) || cell.classList.contains("sh-val"))) });
  if (!chased) return;
  const num = txt.replace(/%$/, "");                 // keep commas; server tries both forms
  if (!hit.exact) {
    // A row citation: pinpoint the number INSIDE the cited row band(s) only — never the
    // whole page, which in a dense table would light up every matching digit. The row
    // stays lit; the number is marked on top of it. A table/entry-level citation just
    // lands on its snippet.
    if (hit.kind !== "row") {
      if (!hit.locate) return;
      // declared table numbers: on the row of the item's wording when known, else every
      // whole-number match on the cited page (candidates; the table citation stays lit)
      try {
        const r = await api.locateValue(DATA.document_id, num, hit.page, null, { anchor: hit.locate.anchor, pageOnly: true });
        if (r && r.found) flashRects(hit.page, r.rects, { keep: true });
      } catch { /* the table highlight stands */ }
      return;
    }
    const bands = hit.ids.flatMap((i) => (DATA.evidence[i].page === hit.page ? (DATA.evidence[i].rect || []) : []))
      .map(([, y, , h]) => `${Math.round(y)}:${Math.round(y + h)}`);
    if (!bands.length) return;
    try {
      const r = await api.locateValue(DATA.document_id, num, hit.page, bands.join(","));
      if (r && r.found) flashRects(hit.page, r.rects, { keep: true });
    } catch { /* the row highlight stands */ }
    return;
  }
  try {
    const r = await api.locateValue(DATA.document_id, num, hit.page);    // (b) refine to the number
    if (r && r.found) { flashRects(r.page || hit.page, r.rects); return; }   // highlight where it actually is
    if (r && r.no_pdf) return;                        // no PDF to search — the snippet jump stands
  } catch { return; }                                // network hiccup — the snippet jump stands
  // number isn't in the source verbatim → keep the snippet jump + a soft note
  cell.insertAdjacentHTML("afterend",
    `<span class="val-check" title="This exact number isn't in the source PDF text — it may be rounded, transformed, or computed from other values. Not necessarily wrong.">⚠ not found verbatim</span>`);
}

// ── download results (JSON / CSV) ───────────────────────────────────────────
function download(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function baseName() { return (DATA.schema_id || "records").replace(/[^a-z0-9]+/gi, "_"); }
function downloadJSON() {
  const ex = (DATA.records || []).map((r) => r.extraction).find(Boolean) || {};
  const out = {
    exported_at: new Date().toISOString(), document_id: DATA.document_id, filename: DATA.filename,
    schema_id: DATA.schema_id,
    // what produced it: the model, the exact prompt (its hash identifies it; the text is what a
    // reader needs — null for imported documents) and the preset parameters it was rendered with
    recipe: { model: ex.model || null, resolved_model: ex.resolved_model || null,
              prompt_sha256: DATA.prompt_sha256 || ex.prompt_sha256 || null, prompt_edited: ex.prompt_edited ?? null,
              params: DATA.params || null, prompt: DATA.prompt || null },
    paper: DATA.paper, paper_metadata: DATA.paper_metadata,
    records: DATA.records.map((r) => stripRowIds(r.field_values)),
    // the model's self-assessment per entry, and provenance parallel to records[]: review
    // status + any human corrections (original→final, who, when) so a consumer can tell
    // model-extracted values from human-corrected ones.
    confidence: DATA.records.map((r) => ({ entry_index: r.entry_index, ...(r.confidence || {}), ...(Object.keys(r.child_confidence || {}).length ? { children: r.child_confidence } : {}) })),
    provenance: DATA.records.map((r) => ({
      entry_index: r.entry_index,
      verification_status: r.verification_status,
      corrections: r.corrections || [],
    })),
    evidence: DATA.evidence,
    highlights: DATA.highlights || [],                 // the coder's own marks: page, sentence, rectangles
  };
  download(`${baseName()}.json`, JSON.stringify(out, null, 2), "application/json");
}
function flattenRecord(fv) {
  const out = {};
  (function walk(obj, prefix) {
    Object.entries(obj || {}).forEach(([k, v]) => {
      if (k === "evidence" || k === "extraction_confidence" || k === "confidence") return;
      const key = prefix ? `${prefix}.${k}` : k;
      if (v && typeof v === "object" && !Array.isArray(v) && !("_table" in v)) walk(v, key);
      else out[key] = v && typeof v === "object" ? JSON.stringify(v) : v;
    });
  })(fv, "");
  return out;
}
const csvCell = (v) => Array.isArray(v) ? v.map((x) => (x && typeof x === "object" ? JSON.stringify(x) : x)).join("; ")
  : (v && typeof v === "object" ? JSON.stringify(v) : v);
function downloadCSV() {
  const pm = DATA.paper_metadata || {};
  const paperCols = VM.paper.fields.map((f) => f.name);
  // the same rows as the grid: one per entry / sub-entry / table row (display.grid_rows),
  // parent values repeated, so the file is the flat table a meta-analysis consumes
  const rows = !VM.legacy ? gridRows(VM, DATA.records).map((row) => {
    const flat = {};
    paperCols.forEach((k) => (flat[`paper.${k}`] = pm[k]));            // paper-level fields on every row
    flat.entry = row.idx;                                             // "0", "0.1", "0.1.2"
    gridColumns(VM).forEach((c) => (flat[c.key] = csvCell(row.values[c.key])));
    Object.entries(row.conf || {}).forEach(([g, v]) => (flat[`confidence.${g}`] = v && v.level));
    flat.verification_status = row.rec.verification_status || "";    // provenance columns, appended last
    flat.corrected_fields = (row.rec.corrections || []).map((c) => c.field_path).join("; ");
    return flat;
  }) : DATA.records.map((r) => {
    const flat = {};
    paperCols.forEach((k) => (flat[`paper.${k}`] = pm[k]));
    Object.assign(flat, flattenRecord(r.field_values));
    Object.entries(r.confidence || {}).forEach(([g, v]) => (flat[`confidence.${g}`] = v && v.level));
    flat.verification_status = r.verification_status || "";
    flat.corrected_fields = (r.corrections || []).map((c) => c.field_path).join("; ");
    return flat;
  });
  download(`${baseName()}.csv`, toCSV(rows), "text/csv");
}
function toCSV(rows) {
  const cols = [...new Set(rows.flatMap((r) => Object.keys(r)))];
  const q = (v) => { if (v == null) return ""; const s = String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
  return [cols.join(","), ...rows.map((r) => cols.map((c) => q(r[c])).join(","))].join("\n");
}

// The whole dataset as one file: the dataset export (every paper with its records and their
// review status), optionally cut to the records a person has reviewed (verified or flagged).
// The CSV has the same rows as the per-paper CSV — one per entry / sub-entry / table row with the
// paper's metadata repeated — when the dataset is on this paper's schema; otherwise one row per record.
const REVIEWED = new Set(["verified", "flagged"]);
async function downloadDataset(kind) {
  let out;
  try { out = await api.datasetExport(PROJECT); }
  catch (e) { alert("export failed: " + e.message); return; }
  const reviewed = kind.endsWith("reviewed");
  const papers = (out.papers || []).map((p) => ({ ...p, records: (p.records || []).filter((r) => !reviewed || REVIEWED.has(r.verification_status)) }))
    .filter((p) => !reviewed || p.records.length);
  const name = `${(out.slug || "dataset").replace(/[^a-z0-9-]+/gi, "_")}${reviewed ? "-reviewed" : ""}`;
  if (kind.startsWith("json")) {
    download(`${name}.json`, JSON.stringify({ ...out, ...(reviewed ? { filter: "reviewed records only (verified or flagged)" } : {}), papers }, null, 2), "application/json");
    return;
  }
  const sameSchema = !VM.legacy && out.recipe && out.recipe.schema_id === DATA.schema_id;
  const rows = [];
  for (const p of papers) {
    const pm = p.paper || {};
    const head = { "paper.title": pm.title, "paper.doi": pm.doi, "paper.year": pm.year, "paper.journal": pm.journal,
                   "paper.authors": Array.isArray(pm.authors) ? pm.authors.join("; ") : pm.authors, filename: p.filename };
    const recs = p.records.map((r) => ({ id: r.record_id, entry_index: r.entry_index, field_values: r.values || {},
                                          verification_status: r.verification_status, corrections: [] }));
    if (sameSchema) {
      for (const row of gridRows(VM, recs)) {
        const flat = { ...head, record_id: row.rec.id, entry: row.idx };
        gridColumns(VM).forEach((c) => (flat[c.key] = csvCell(row.values[c.key])));
        flat.verification_status = row.rec.verification_status || "";
        rows.push(flat);
      }
    } else {
      for (const r of recs) rows.push({ ...head, record_id: r.id, entry: String(r.entry_index), ...flattenRecord(r.field_values), verification_status: r.verification_status || "" });
    }
  }
  download(`${name}.csv`, toCSV(rows), "text/csv");
}

init();
