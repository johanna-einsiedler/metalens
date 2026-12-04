// /workflow?id=<curated workflow> — the public card: introduction · steps · review policy ·
// checks · versions and citation · used by · related work. The prose comes from the workflow's
// card markdown (level-2 sections); everything else is generated from the declaration and the
// live database. A click on a step of the diagram explains it underneath: what it does, how it
// works, its prompt and its Python. Releases and DOIs are cut by moderators from this page.
import { api } from "/static/api.js";
import { flowSvg, flowWidth } from "/static/flow.js";
import { esc, renderMarkdown } from "/static/grammar.js";
import { stepIcon } from "/static/step_icons.js";

const $ = (s) => document.querySelector(s);
const body = $("#wc-body");
let ID = null, CARD = null, ME = null;
let STEP = null;                    // the step explained under the diagram
const DOCS = {};                    // what the server said about each step, by id
const day = (iso) => (iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "");
const n = (k, w) => `${k} ${w}${k === 1 ? "" : "s"}`;
const pct = (x) => (x == null ? "—" : `${Math.round(x * 100)}%`);
const name = (a) => [a.given, a.family].filter(Boolean).join(" ");
const slug = (t) => String(t).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
const testDoi = (d) => /^10\.5072\//.test(d || "");
const md = (text) => (text && text.trim() ? `<div class="md">${renderMarkdown(text)}</div>` : "");
const KIND = { crosscheck: "cross-check" };                  // the word beside a step's icon, where it is not the kind itself

export async function init(id) {
  ID = id;
  let card = null;
  try { card = await api.workflowCard(id); }
  catch (e) { body.innerHTML = `<p class="muted">Couldn’t load this workflow: ${esc(e.message)}</p>`; return; }
  try { ME = await api.me(); } catch { ME = null; }
  CARD = card;
  render();
}

function sectionsOf(mdText) {
  const out = {}; const order = []; let cur = null; let fence = 0;
  for (const line of String(mdText || "").split("\n")) {
    const f = line.match(/^\s*(`{3,})/);
    if (f) { if (!fence) fence = f[1].length; else if (f[1].length >= fence) fence = 0; if (cur) out[cur].body += line + "\n"; continue; }
    const m = !fence && line.match(/^##\s+(.+?)\s*$/);
    if (m) { cur = slug(m[1]); out[cur] = { title: m[1], body: "" }; order.push(cur); }
    else if (cur) out[cur].body += line + "\n";
  }
  return { sections: out, order };
}

// a fold: a line to click that opens what is under it (a prompt, a script, a check's description)
const fold = (summary, inner) => `<details class="wc-fold"><summary>${summary}</summary>${inner}</details>`;

// one step explained (GET /api/workflows/<id>/steps/<step>): what it does, how it works, the
// preset it runs, then its prompts and its Python, each folded
function stepDocHtml(d) {
  const prompts = (d.prompts || []).map((p) => fold(`${esc(p.title)}${p.note ? ` <span class="muted">· ${esc(p.note)}</span>` : ""}`, `<pre class="wc-pre">${esc(p.text)}</pre>`)).join("");
  const code = (d.code || []).map((c) => fold(`${esc(c.title)}${c.note ? ` <span class="muted">· ${esc(c.note)}</span>` : ""}`,
    `<pre class="wc-pre wc-code">${esc(c.source)}</pre><p class="wc-from muted">From ${c.url ? `<a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.file)}</a>` : `<code>${esc(c.file || "")}</code>`}, where the whole file is.</p>`)).join("");
  const rules = (d.rules || []).length ? fold("The rules", `<pre class="wc-pre wc-code">${esc(JSON.stringify(d.rules, null, 2))}</pre>`) : "";
  return `<div class="ds-card wc-doc-box"><div class="wc-doc-head">${stepIcon(d.kind)} <b>${esc(d.label)}</b> <span class="wc-doc-kind">${esc(KIND[d.kind] || d.kind)}</span>
      <button type="button" class="wc-doc-x" id="wc-doc-x" title="close" aria-label="close">✕</button></div>
    ${d.what ? `<h4>What it does</h4><p>${esc(d.what)}</p>` : ""}
    ${(d.contains || []).length ? `<h4>What it checks</h4><ul class="wc-how">${d.contains.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    ${(d.how || []).length ? `<h4>How it works</h4><ul class="wc-how">${d.how.map((h) => `<li>${esc(h)}</li>`).join("")}</ul>` : ""}
    ${d.preset ? `<p class="wc-doc-preset">Preset: <a href="${esc(d.preset.url)}">${esc(d.preset.title)}</a></p>` : ""}
    ${prompts}${code}${rules}</div>`;
}

const HINT = `<p class="muted wc-doc-hint">Click a step to read what it does and how it works.</p>`;

async function showStep(sid) {
  const box = $("#wc-doc"); if (!box) return;
  STEP = sid;
  body.querySelectorAll(".wf-flow .flow-box").forEach((r) => r.classList.remove("flow-selected"));
  const st = sid && (CARD.steps || []).find((x) => x.id === sid);
  if (!st) { STEP = null; box.innerHTML = HINT; return; }
  const node = body.querySelector(`.wf-flow [data-step="${CSS.escape(sid)}"] .flow-box`);
  if (node) node.classList.add("flow-selected");
  const paint = (inner) => {
    if (STEP !== sid) return;                                   // another step was chosen meanwhile
    box.innerHTML = inner;
    const x = $("#wc-doc-x"); if (x) x.onclick = () => showStep(null);
  };
  if (!DOCS[sid]) {
    paint(`<div class="ds-card wc-doc-box"><div class="wc-doc-head">${stepIcon(st.kind)} <b>${esc(st.label || st.id)}</b></div><p class="muted">Loading…</p></div>`);
    try { DOCS[sid] = await api.workflowStepDoc(ID, sid); }
    catch (e) { paint(`<div class="ds-card wc-doc-box"><p class="muted">Couldn’t load this step: ${esc(e.message)}</p></div>`); return; }
  }
  paint(stepDocHtml(DOCS[sid]));
  // under a tall diagram the panel opens out of sight: bring its start into the window
  const top = box.getBoundingClientRect().top;
  if (STEP === sid && top > window.innerHeight * 0.75) window.scrollBy({ top: top - window.innerHeight * 0.45, behavior: "smooth" });
}

// the checks, one line each; a click opens what the check does, in two sentences, and under them
// what it looks at, one bullet each
function checksHtml(c) {
  const rows = (c.steps || []).filter((s) => s.kind === "check" && s.check_info);
  if (!rows.length) return `<p class="muted">This workflow declares no deterministic check.</p>`;
  return rows.map((s) => {
    const list = s.check_info.contains || [];
    return fold(`<b>${esc(s.label || s.id)}</b>`, `<p class="wc-check-p">${esc(s.check_info.description || s.check_info.label || "")}</p>${list.length ? `<ul class="wc-check-list">${list.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}`);
  }).join("");
}

function badge(cr) { cr = cr || {}; return `<span class="badge tier-${esc(cr.tier || "ai_only")}" title="${esc(cr.label_long || "")}">${esc(cr.label || "")}</span>`; }

// the stamp: what the reviews with a purpose recorded when their gates closed (validation rows), at the newest preset version
function stampHtml(st, title) {
  if (!st) return "";
  const models = (st.models || []).length ? ` · ${st.models.map(esc).join(", ")}` : "";
  return `<p class="pc-stamp${st.lapsed ? " lapsed" : ""}" title="${st.lapsed ? "recorded at an earlier version of the preset; an audit at the current version renews it" : "recorded at the current version"}">` +
    `<b>${esc(title || "Stamp")}:</b> ${esc(st.label || "")}${models}${st.coders ? ` · ${st.coders} coders per paper` : ""}</p>`;
}
function verificationLive(c) {
  const v = c.verification || {};
  if (!v.n_datasets) return `<p class="muted">No public dataset declares this workflow yet.</p>`;
  const stat = (num, lbl) => `<div class="stat"><div class="stat-num">${esc(String(num))}</div><div class="stat-lbl">${lbl}</div></div>`;
  const smp = v.sample;
  return `<div class="ds-stats">${stat(v.n_datasets, "public datasets")}${stat(v.n_papers, "papers")}${stat(v.n_records, "records")}${stat(v.audited, "checked by a person")}${stat(pct(v.agreement), "agreed with the extraction")}
      ${smp ? stat(`${smp.drawn}/${smp.frame}`, "drawn at random") : ""}<div class="stat"><div class="stat-num small">${badge(v)}</div><div class="stat-lbl">${v.agreement_ci ? `95% CI ${pct(v.agreement_ci[0])}–${pct(v.agreement_ci[1])}` : "under the dataset badge rule"}</div></div></div>
    ${v.label_long ? `<p class="muted" style="font-size:12.5px;margin:4px 0 8px">${esc(v.label_long)}</p>` : ""}
    <table class="ds-cc"><thead><tr><th>Dataset</th><th>Papers</th><th>Records</th><th>Badge</th><th>Last run</th><th>Latest release</th></tr></thead><tbody>
    ${(c.datasets || []).map((d) => { const rel = (d.releases || [])[0]; const lr = d.last_run;
      return `<tr><td><a href="/dataset?id=${encodeURIComponent(d.id)}">${esc(d.title || d.slug || "dataset")}</a><div class="muted" style="font-size:11.5px"><code>${esc(d.contract || "")}</code></div></td><td>${d.n_papers}</td><td>${d.n_records}</td><td>${badge(d.credibility)}</td>
        <td>${lr ? `${esc(lr.status)}${lr.finished_at ? ` · ${esc(day(lr.finished_at))}` : ""}${lr.release ? ` · v${lr.release}` : ""}` : "<span class=\"muted\">none</span>"}${d.n_runs ? ` <span class="muted">· ${n(d.n_runs, "run")}</span>` : ""}</td>
        <td>${rel ? `v${rel.number}${rel.doi ? ` · <a href="https://doi.org/${encodeURIComponent(rel.doi)}" target="_blank" rel="noopener">DOI</a>` : ""}` : "<span class=\"muted\">none</span>"}</td></tr>`; }).join("")}</tbody></table>
    <p class="muted" style="font-size:12.5px;margin:6px 0 0">Live figures from the public datasets that declare this workflow on this server.</p>`;
}

function doiBadge(x) {
  if (!x.doi) return "";
  return ` <a class="badge" href="${esc(x.zenodo_url || "https://doi.org/" + encodeURIComponent(x.doi))}" target="_blank" rel="noopener" title="${testDoi(x.doi) ? "a sandbox DOI from testing: it resolves nowhere" : "the DOI of this version"}">${testDoi(x.doi) ? "test " : ""}DOI ${esc(x.doi)}</a>`;
}
function citeTop(c) {
  if (c.personal) return "";                                   // a user workflow: no citation of its own yet
  const latest = c.latest || {};
  const doi = c.concept_doi || latest.doi;
  const zen = doi
    ? `<a class="badge pc-zenodo" href="${esc(c.concept_doi ? "https://doi.org/" + c.concept_doi : (latest.zenodo_url || "https://doi.org/" + latest.doi))}" target="_blank" rel="noopener">${testDoi(doi) ? "test " : ""}Zenodo · DOI ${esc(doi)}</a>`
    : `<span class="muted pc-nodoi">No DOI yet</span>`;
  return `<div class="ds-cite pc-citetop"><span class="rk">How to cite</span><blockquote id="wc-cite-text">${esc(c.cite_as || "")}</blockquote>
    <div class="pc-cite-actions"><button class="btn btn-ghost btn-sm" id="wc-cite-copy" type="button">Copy</button> ${zen}</div></div>`;
}
function versions(c) {
  if (c.personal) return `<p class="muted">A user workflow has no numbered release yet: a project pins its contract <code>${esc(c.contract)}</code>, and every run keeps the document it ran.</p>`;
  const admin = c.viewer && c.viewer.is_admin;
  const rows = (c.releases || []).map((x) => `<div class="ds-dashrow"><b>v${x.number}</b> <span class="muted">· ${esc(day(x.created_at))}</span>${doiBadge(x) || (admin && c.zenodo && c.zenodo.allowed ? ` <button type="button" class="btn btn-ghost btn-sm" data-wfdoi="${x.number}" title="mint a permanent DOI for this release on Zenodo${c.zenodo.sandbox ? " (sandbox: a test DOI)" : ""}">◎ DOI</button>` : ` <span class="muted">no DOI</span>`)}
      <span class="muted"> · contract <code>${esc(x.contract)}</code> · ${(x.presets || []).map((p) => `${esc(p.step)}: ${p.preset_release ? `preset v${p.preset_release}` : "unreleased preset"}`).join(", ")} · <a href="${esc(x.bundle_url)}" title="workflow.json, steps.md, card.md, CITATION.cff, README — a loadable workflow folder">⬇ files</a></span>
      ${x.notes ? `<div class="md" style="margin:2px 0 0">${renderMarkdown(x.notes)}</div>` : ""}</div>`).join("");
  const none = `<p class="muted">No numbered release yet. The contract is still identified: cite <code>${esc(c.contract)}</code> and the engine version of your run.</p>`;
  const form = admin ? `<div class="ds-relform" style="margin-top:8px"><b>Release v${((c.latest || {}).number || 0) + 1}</b>
      <p class="muted" style="font-size:12.5px;margin:4px 0">Freezes the declaration, the card and the preset releases the pins match into a bundle.${c.changed_since_release === false ? " Nothing changed since the latest release." : ""}</p>
      <textarea id="wc-rel-notes" rows="2" maxlength="4000" placeholder="Release notes (optional)"></textarea>
      <div style="display:flex;gap:8px;margin-top:6px"><button type="button" class="btn btn-primary btn-sm" id="wc-rel-go"${c.changed_since_release === false ? " disabled" : ""}>Release</button><span class="muted" id="wc-rel-msg" style="font-size:12.5px"></span></div></div>` : "";
  const cite = `<p class="muted" style="font-size:12.5px;margin:6px 0 0">The citation is at the top of this page${c.concept_doi ? "; its DOI always opens the newest version" : ""}.${c.cite_this_version && c.cite_this_version !== c.cite_as ? ` This version only: ${esc(c.cite_this_version)}` : ""}
    In a methods section, name the workflow contract and the run (the export carries both): <code>${esc(c.contract)}</code>. See <a href="https://github.com/johanna-einsiedler/metalens/blob/main/docs/WORKFLOWS.md" target="_blank" rel="noopener">WORKFLOWS.md</a>.</p>`;
  return `${rows || none}${cite}${form}`;
}

function render() {
  const c = CARD;
  const { sections, order } = sectionsOf(c.card_md);
  const known = new Set(["introduction", "steps", "review", "verification", "limitations", "versions", "changelog", "related-work"]);
  const extra = order.filter((k) => !known.has(k));
  const latest = c.latest;
  const badges = [
    latest ? `<span class="badge tier-human_verified">v${latest.number}${latest.doi ? ` · ${testDoi(latest.doi) ? "test " : ""}DOI ${esc(latest.doi)}` : ""}</span>` : `<span class="badge">unreleased</span>`,
    `<code title="the content-addressed contract of the current declaration: its steps, pins and review declarations">${esc(c.contract)}</code>`,
    c.license ? `<span class="muted">${esc(c.license)}</span>` : "",
    (c.later || []).length ? `<span class="badge" title="${esc(c.later.join("\n"))}">needs a later release</span>` : "",
  ].filter(Boolean).join(" ");
  const authors = (c.authors || []).map((a) => `<span class="pc-author">${esc(name(a))}${a.orcid ? ` <a class="pc-orcid" href="https://orcid.org/${esc(a.orcid)}" target="_blank" rel="noopener" title="ORCID ${esc(a.orcid)}">iD</a>` : ""}${a.affiliation ? ` <span class="muted">· ${esc(a.affiliation)}</span>` : ""}</span>`).join("");
  const kws = (c.keywords || []).length ? `<div class="ds-kws">${c.keywords.map((k) => `<span class="kw">${esc(k)}</span>`).join("")}</div>` : "";
  const relatedMd = (sections["related-work"] || {}).body || "";
  const toc = [["introduction", "Introduction"], ["steps", "Steps"], ["review", "Review policy"], ["checks", "Checks"], ["verification", "Verification"], ["versions", "Versions and citation"], ["used-by", "Used by"], ...(relatedMd ? [["related", "Related work"]] : [])]
    .map(([a, t]) => `<a href="#${a}">${t}</a>`).join("");
  const reviewRows = (c.steps || []).filter((s) => s.review && s.review.mode !== "none").map((s) => `<tr><td>${esc(s.label || s.id)}</td><td>${esc(s.review.mode)}</td><td>${s.review.mode === "sample" ? (s.review.n != null ? s.review.n : `${Math.round((s.review.share || 0) * 100)}%`) : "—"}</td><td>${esc(s.review.unit || "entry")}</td><td>${(s.review.stratify || []).join(", ") || "—"}</td><td>${s.review.coders ? `${s.review.coders} per paper` : "—"}</td><td>${s.review.blocks === "next" ? "the next step" : "the release"}</td></tr>`).join("");
  body.innerHTML = `
    <div class="ds-head"><div><h1>${esc(c.title)}</h1>${c.tagline ? `<p class="lede">${esc(c.tagline)}</p>` : ""}
      ${authors ? `<p class="pc-authors">${authors}</p>` : ""}${kws}<div class="pc-badges">${badges}</div></div>
      <div class="pc-actions"><a class="btn btn-ghost btn-sm" href="/workflows">All workflows</a>${c.personal
        ? `${c.owned ? `<a class="btn btn-ghost btn-sm" href="/workflow-editor?id=${encodeURIComponent(c.id)}">Edit</a>` : `<a class="btn btn-ghost btn-sm ml-only" href="/workflow-editor?id=${encodeURIComponent(c.id)}">Copy</a>`}<button type="button" class="btn btn-primary btn-sm" id="wc-project">New project with it</button>`
        : `<a class="btn btn-ghost btn-sm ml-only" href="/workflow-editor?id=${encodeURIComponent(c.id)}" title="a workflow of your own with these steps">Copy to edit</a>`}</div></div>
    ${c.personal ? `<p class="muted" style="font-size:12.5px;margin:0 0 10px">${c.owned ? "Your workflow" : "A workflow someone shared"} · <code>${esc(c.contract)}</code> · v${esc(String(c.version || 1))} · ${esc(c.visibility || "private")}${c.updated_at ? ` · saved ${esc(day(c.updated_at))}` : ""}. A project pins this contract; a run keeps the document it ran.</p>` : ""}
    ${citeTop(c)}
    <nav class="pc-toc">${toc}</nav>
    <section id="introduction"><h2>Introduction</h2>${md((sections.introduction || {}).body) || `<p class="md">${esc(c.description || "")}</p>`}</section>
    <section id="steps"><h2>Steps</h2><div class="wf-flow">${flowSvg(c.steps, { width: flowWidth(body), selected: STEP })}</div><div id="wc-doc" class="wc-doc">${HINT}</div>${md((sections.steps || {}).body)}</section>
    <section id="review"><h2>Review policy</h2>${md((sections.review || {}).body)}${reviewRows ? `<table class="ds-cc"><thead><tr><th>Step</th><th>Mode</th><th>Size</th><th>Unit</th><th>Strata</th><th>Coders</th><th>Holds</th></tr></thead><tbody>${reviewRows}</tbody></table>` : `<p class="muted">No step declares a review.</p>`}</section>
    <section id="checks"><h2>Checks</h2>${checksHtml(c)}</section>
    <section id="verification"><h2>Verification</h2>${Object.entries(((c.stamps || {}).steps) || {}).map(([sid, st]) => stampHtml(st, `Stamp · ${sid}`)).join("")}${md((sections.verification || {}).body)}${verificationLive(c)}${sections.limitations ? `<h3 class="pc-section-h">Limitations</h3>${md(sections.limitations.body)}` : ""}</section>
    <section id="versions"><h2>Versions and citation</h2>${md((sections.versions || {}).body)}${versions(c)}${sections.changelog ? `<h3 class="pc-section-h">Changelog</h3>${md(sections.changelog.body)}` : ""}</section>
    <section id="used-by"><h2>Used by</h2>${(c.datasets || []).length ? (c.datasets || []).map((d) => `<div class="ds-dashrow"><a href="/dataset?id=${encodeURIComponent(d.id)}"><b>${esc(d.title || d.slug || "dataset")}</b></a> <span class="muted">· ${n(d.n_papers, "paper")} · ${n(d.n_records, "record")}</span> ${badge(d.credibility)}${(d.releases || []).filter((r) => r.doi).map((r) => ` <a class="badge" href="https://doi.org/${encodeURIComponent(r.doi)}" target="_blank" rel="noopener">v${r.number} DOI</a>`).join("")}</div>`).join("") : `<p class="muted">No public dataset declares this workflow yet.</p>`}</section>
    ${relatedMd ? `<section id="related"><h2>Related work</h2>${md(relatedMd)}</section>` : ""}
    ${extra.map((k) => `<section id="${esc(k)}"><h2>${esc(sections[k].title)}</h2>${md(sections[k].body)}</section>`).join("")}`;
  // the diagram's boxes: a click (or Enter) explains the step under it; the same step again closes it
  body.querySelectorAll(".wf-flow [data-step]").forEach((g) => {
    const open = () => showStep(STEP === g.dataset.step ? null : g.dataset.step);
    g.addEventListener("click", open);
    g.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
  });
  if (STEP) showStep(STEP);
  const mk = $("#wc-project");
  if (mk) mk.onclick = async () => {
    mk.disabled = true;
    try { const made = await api.createProject({ workflow: c.id, title: null }); location.href = made.kind === "workflow" ? `/project?id=${encodeURIComponent(made.id)}` : `/dataset?id=${encodeURIComponent(made.id)}#workflow`; }
    catch (e) { alert(`Could not create it: ${e.message}`); mk.disabled = false; }
  };
  const copy = $("#wc-cite-copy");
  if (copy) copy.onclick = async () => { try { await navigator.clipboard.writeText($("#wc-cite-text").textContent); copy.textContent = "Copied"; } catch { /* clipboard blocked */ } };
  const go = $("#wc-rel-go");
  if (go) go.onclick = async () => {
    go.disabled = true; const msg = $("#wc-rel-msg"); msg.textContent = "Cutting the release…";
    try { const out = await api.createWorkflowRelease(ID, { notes: $("#wc-rel-notes").value }); if ((out.problems || []).length) alert(out.problems.join("\n")); await init(ID); }
    catch (e) { msg.textContent = e.message; go.disabled = false; }
  };
  body.querySelectorAll("[data-wfdoi]").forEach((b) => (b.onclick = async () => {
    if (!confirm("A DOI is permanent: it is minted under the server's Zenodo account and cannot be withdrawn. Mint it for this release?")) return;
    b.disabled = true;
    try { await api.workflowReleaseDoi(ID, +b.dataset.wfdoi); await init(ID); } catch (e) { alert(e.message); b.disabled = false; }
  }));
}

init(new URLSearchParams(location.search).get("id"));
