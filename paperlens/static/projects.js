// My Workspace — the signed-in hub. Two sections: Datasets (extracted records,
// each opening its overview) and Analyses (saved views/dashboards over ≥1 dataset).
import { api } from "/static/api.js";
import { esc, renderMarkdown } from "/static/grammar.js";
import { mountPresetFile } from "/static/preset_file.js";
import { stepIcon } from "/static/step_icons.js";

async function init() {
  const dsGrid = document.querySelector("#datasets");
  const anGrid = document.querySelector("#analyses");
  const preGrid = document.querySelector("#presets");
  const papGrid = document.querySelector("#papers");
  const sub = document.querySelector("#psub");
  const me = await api.me();
  if (!me || !me.email) {
    sub.textContent = "Sign in to see your workspace.";
    dsGrid.innerHTML = '<p class="muted">Use “Sign in” in the top-right, then your saved '
      + 'datasets, presets and analyses appear here. Save a dataset from the extraction results.</p>';
    anGrid.innerHTML = ""; if (preGrid) preGrid.innerHTML = ""; if (papGrid) papGrid.innerHTML = "";
    const wfs = document.querySelector("#wf-section"); if (wfs) wfs.hidden = true;
    return;
  }
  renderDatasets(dsGrid, me);
  renderWorkflows(document.querySelector("#workflows"));
  renderMyWorkflows();
  renderTasks(document.querySelector("#tasks"));
  renderCoded(document.querySelector("#coded"));
  renderPresets(preGrid, me);
  const load = document.querySelector("#pj-load");
  if (load && preGrid) {                          // a preset someone sent as a file → one of mine
    load.hidden = false;
    mountPresetFile({ button: load, input: document.querySelector("#pj-file"), panel: document.querySelector("#pj-loaded"),
                      signedIn: true, onSaved: () => renderPresets(preGrid, me) });
  }
  renderAnalyses(anGrid, me);
  renderPapers(papGrid, me);
  if (me.is_admin) renderCurated(document.querySelector("#curated"));
}

// ── curated presets: the release and DOI controls, for the accounts named in PAPERLENS_ADMINS ──
// A curated preset is public by nature (its card is a page of the inventory), so it is managed
// from here and its card only presents: a reader never meets a button that is not for them.
const relDay = (iso) => (iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "");
const isTestDoi = (d) => /^10\.5072\//.test(d || "");
const doiBadge = (x) => `<a class="badge" href="${esc(x.zenodo_url || "https://doi.org/" + encodeURIComponent(x.doi))}" target="_blank" rel="noopener" title="${isTestDoi(x.doi) ? "a sandbox DOI from testing: it resolves nowhere" : "the DOI of this version"}">${isTestDoi(x.doi) ? "test " : ""}DOI ${esc(x.doi)}</a>`;

async function renderCurated(sec) {
  if (!sec) return;
  let r;
  try { r = await api.presetCards(); } catch { return; }
  if (!r.viewer || !r.viewer.is_admin) return;
  sec.hidden = false;
  const list = sec.querySelector("#curated-list");
  const zen = r.zenodo || {};
  // why this account may not mint here: no Zenodo token, the allow-list, the daily cap
  const cannot = !zen.configured ? "Zenodo is not configured on this server" : (!zen.allowed ? (zen.why_not || "this account may not mint DOIs here").replace(/\.$/, "") : "");
  list.innerHTML = (r.cards || []).map((c) => curatedCard(c, zen, cannot)).join("") || `<p class="muted">No curated preset on this server.</p>`;
  list.querySelectorAll("[data-release]").forEach((b) => (b.onclick = async () => {
    const form = b.closest("[data-relform]"), msg = form.querySelector("[data-msg]"), tick = form.querySelector("[data-doi]");
    b.disabled = true; msg.textContent = "Releasing…";
    try {
      const made = await api.createPresetRelease(b.dataset.release, { notes: form.querySelector("textarea").value, doi: !!(tick && tick.checked) });
      if ((made.problems || []).length) alert(made.problems.join("\n"));
      renderCurated(sec);
    } catch (e) { msg.textContent = "✗ " + e.message; b.disabled = false; }
  }));
  list.querySelectorAll("[data-reldoi]").forEach((b) => (b.onclick = async () => {
    if (!confirm(`Mint a DOI for version v${b.dataset.reldoi} of this preset on Zenodo${zen.sandbox ? " (sandbox: a test DOI that resolves nowhere)" : ""}? A DOI is permanent: the version's files are deposited under it and cannot be withdrawn.`)) return;
    b.disabled = true; b.textContent = "Minting…";
    try { await api.presetReleaseDoi(b.dataset.pid, +b.dataset.reldoi); } catch (e) { alert(`Minting the DOI failed: ${e.message}`); }
    renderCurated(sec);
  }));
}

function curatedCard(c, zen, cannot) {
  const latest = c.latest, next = ((latest || {}).number || 0) + 1;
  const state = latest ? `<span class="badge tier-human_verified">v${latest.number}${latest.doi ? ` · ${isTestDoi(latest.doi) ? "test " : ""}DOI ${esc(latest.doi)}` : ""}</span>` : `<span class="badge">unreleased</span>`;
  const rels = (c.releases || []).map((x) => `<div class="ds-dashrow"><b>v${x.number}</b> <span class="muted">· ${esc(relDay(x.created_at))}</span>
      ${x.doi ? doiBadge(x) : (zen.allowed ? `<button type="button" class="btn btn-ghost btn-sm" data-reldoi="${x.number}" data-pid="${esc(c.id)}" title="mint a permanent DOI for this version on Zenodo${zen.sandbox ? " (sandbox: a test DOI)" : ""}">◎ DOI</button>` : `<span class="muted">· no DOI${cannot ? ` · ${esc(cannot)}` : ""}</span>`)}
      <span class="muted">· schema <code>${esc(x.schema_id)}</code> · <a href="${esc(x.bundle_url)}" title="preset.json, prompt.md, card.md, fields.md, CITATION.cff, README — a loadable preset folder">⬇ files</a></span>
      ${x.notes ? `<div class="md" style="margin:2px 0 0">${renderMarkdown(x.notes)}</div>` : ""}</div>`).join("");
  const form = latest && c.changed_since_release === false
    ? `<p class="muted pj-relnote">Nothing changed since v${latest.number}.${!latest.doi && cannot ? ` A DOI cannot be minted here: ${esc(cannot)}.` : ""}</p>`
    : `<div class="ds-relform" data-relform="${esc(c.id)}"><b>Release v${next}</b> <span class="muted">— freezes the current declaration, prompt and card text into a numbered, downloadable bundle${zen.configured ? ", which can then get a DOI" : ""}.</span>
      <textarea rows="2" placeholder="release notes (markdown): what changed and why"></textarea>
      <div class="pj-relrow"><button type="button" class="btn btn-primary btn-sm" data-release="${esc(c.id)}">Release v${next}</button>${zen.allowed ? `<label class="muted"><input type="checkbox" data-doi/> and mint its DOI${zen.sandbox ? " (sandbox)" : ""}</label>` : (cannot ? `<span class="muted">${esc(cannot)}</span>` : "")}<span class="muted" data-msg></span></div></div>`;
  return `<div class="ds-card pj-cur"><div class="ds-card-h"><a href="/preset?id=${encodeURIComponent(c.id)}">${esc(c.title)}</a> ${state} <code>${esc(c.schema_id)}</code>${c.hidden ? ` <span class="badge" title="selected inside the MASEMiner builder, not from the extract picker">builder-only</span>` : ""}${c.mode === "import" ? ` <span class="badge">import schema</span>` : ""}</div>
    ${rels}${form}</div>`;
}

// ── workflows: my workflow datasets and my datasets that run a declared workflow ──
// Each tile names the workflow, the datasets it links (one per preset) and what its latest run
// is doing now; ＋ New workflow makes the dataset a workflow runs on.
function runState(run) {
  if (!run) return "no run yet";
  const n = run.now;
  if (n && n.waiting_for_you) return `${esc((n.phase || "").replace(/^waiting for (an )?/, "waiting for your "))} · ${esc(n.label || n.step)}`;
  if (n) return `${esc(n.label || n.step)} · ${esc(n.phase || run.status)}${n.total != null && n.done != null ? ` (${n.done} of ${n.total})` : ""}`;
  const day = String(run.finished_at || run.created_at || "").slice(0, 10);
  return `last run ${esc(run.status)}${day ? ` · ${esc(day)}` : ""}`;
}

// The workflows this account composed in the editor (and the ones others shared with it): plain
// tiles — name, the one sentence it was given, contract — with an Edit link on the owned ones.
async function renderMyWorkflows() {
  const sec = document.querySelector("#wf-mine-section"), grid = document.querySelector("#wf-mine");
  if (!sec || !grid) return;
  let list = [];
  try { list = ((await api.workflows()).workflows || []).filter((w) => w.personal); } catch { return; }
  if (!list.length) return;
  sec.hidden = false;
  grid.innerHTML = list.map((w) => `<div class="proj-tile-wrap"><a class="proj-tile" href="/workflow?id=${encodeURIComponent(w.id)}">
      <div class="pt-title">${esc(w.title || w.id)}</div>
      ${w.tagline ? `<div class="pt-meta">${esc(w.tagline)}</div>` : ""}
      <div class="pt-meta"><code>${esc(w.contract || "")}</code> · v${esc(String(w.version || 1))} · <span class="pt-vis ${esc(w.visibility || "private")}">${esc(w.visibility || "private")}</span>${w.owned ? "" : " · shared with you"}</div></a>
      ${w.owned ? `<a class="pt-del" href="/workflow-editor?id=${encodeURIComponent(w.id)}" title="edit">✎</a>` : ""}</div>`).join("");
}

async function renderWorkflows(grid) {
  if (!grid) return;
  let list = [];
  try { list = (await api.myWorkflows()).workflows || []; }
  catch (e) { grid.innerHTML = `<p class="muted">error: ${esc(e.message)}</p>`; return; }
  grid.innerHTML = list.length ? list.map((w) => {
    const sides = w.kind === "workflow"
      ? w.datasets.map((d) => `${esc(d.label || d.role)}: ${d.id ? esc(d.title || "dataset") : "<i>not linked</i>"}`).join(" · ")
      : "runs on this dataset";
    return `<div class="proj-tile-wrap"><a class="proj-tile" href="${w.kind === "workflow" ? `/project?id=${esc(w.id)}` : `/dataset?id=${esc(w.id)}#workflow`}">`
      + `<div class="pt-title">⛓ ${esc(w.title || "Untitled project")}</div>`
      + `<div class="pt-meta">${esc(w.workflow.title || w.workflow.id || "")}${w.workflow.version ? ` v${esc(String(w.workflow.version))}` : ""} · ${sides}</div>`
      + `<div class="pt-meta">${runState(w.run)}</div></a>`
      + `<button type="button" class="pt-del" data-del="${esc(w.id)}" data-kind="${esc(w.kind)}" title="${w.kind === "workflow" ? "delete this project — its datasets stay, with their papers" : "take this dataset out of its workflow — the dataset stays"}">✕</button></div>`;
  }).join("") : '<p class="muted">No projects yet. <b>＋ New project</b> makes one from a workflow; a dataset page offers <b>Add to a workflow</b> too.</p>';
  grid.querySelectorAll(".pt-del").forEach((b) => (b.onclick = async () => {
    const w = list.find((x) => x.id === b.dataset.del); if (!w) return;
    const ask = w.kind === "workflow"
      ? `Delete the project “${w.title || "Untitled project"}”? Its datasets stay, with their papers and verdicts; only the project, its runs and its releases go.`
      : `Take “${w.title || "this dataset"}” out of its workflow? The dataset and its papers stay.`;
    if (!confirm(ask)) return;
    try { if (w.kind === "workflow") await api.deleteDataset(w.id); else await api.updateDatasetMeta(w.id, { workflow: null }); }
    catch (e) { alert(e.message); return; }
    renderWorkflows(grid);
  }));
  const btn = document.querySelector("#wf-new"), form = document.querySelector("#wf-newform");
  if (!btn || !form) return;
  btn.onclick = async () => {
    if (!form.hidden) { form.hidden = true; return; }
    let avail = [];
    try { avail = (await api.workflows()).workflows || []; } catch (e) { alert(e.message); return; }
    const linked = (w) => { const rs = [...new Set((w.steps || []).filter((s) => s.kind === "extract" && s.dataset).map((s) => s.dataset))]; return rs; };
    form.hidden = false;
    form.innerHTML = `<div class="ds-card-h">New project</div>
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:13px">
        <select id="wf-new-pick">${avail.map((w, i) => `<option value="${i}">${esc(w.title || w.id)}${w.personal ? (w.owned ? " (mine)" : " (shared)") : ""}</option>`).join("")}</select>
        <input id="wf-new-title" placeholder="name (optional)" style="min-width:220px"/>
        <button class="btn btn-primary btn-sm" id="wf-new-go" type="button">Create</button></div>
      <p class="muted" id="wf-new-help" style="font-size:12.5px;margin:6px 0 0"></p>`;
    const pick = form.querySelector("#wf-new-pick"), help = form.querySelector("#wf-new-help");
    const say = () => {
      const w = avail[+pick.value] || {}, roles = linked(w);
      help.textContent = `${w.tagline || ""} ${roles.length > 1 ? `Makes a project with one dataset per preset (${roles.join(", ")}), ready for a run; a dataset you already have can be linked into its role on the page.` : "Makes a new dataset of its preset that runs this workflow."}`.trim();
    };
    pick.onchange = say; say();
    form.querySelector("#wf-new-go").onclick = async () => {
      const w = avail[+pick.value]; if (!w) return;
      try {
        const made = await api.createProject({ workflow: w.id, title: form.querySelector("#wf-new-title").value.trim() || null });
        location.href = made.kind === "workflow" ? `/project?id=${encodeURIComponent(made.id)}` : `/dataset?id=${encodeURIComponent(made.id)}#workflow`;
      } catch (e) { alert(`Could not create it: ${e.message}`); }
    };
  };
}

async function renderPresets(grid, _me) {
  if (!grid) return;
  let presets = [];
  try { presets = (await api.myPresets()).presets || []; }
  catch (e) { grid.innerHTML = `<p class="muted">error: ${esc(e.message)}</p>`; return; }
  if (!presets.length) {
    grid.innerHTML = '<p class="muted">No personal presets yet. Click '
      + '<a href="/preset">＋ New preset</a> to define your own extraction (prompt + review tabs), '
      + 'or <b>Load preset file</b> to add one someone sent you.</p>';
    return;
  }
  grid.innerHTML = presets.map((p) =>
    `<div class="proj-tile-wrap">`
    + `<a class="proj-tile" href="/preset?id=${encodeURIComponent(p.id)}&edit=1">`
    + `<div class="pt-title">${esc(p.title)}</div>`
    + `<div class="pt-meta">${esc(p.tagline || p.mode || "preset")} · `
    + `<span class="pt-vis ${esc(p.visibility)}">${esc(p.visibility)}</span></div></a>`
    + `<button class="pt-del" data-id="${esc(p.id)}" title="delete preset">🗑</button></div>`).join("");
  grid.querySelectorAll(".pt-del").forEach((b) => (b.onclick = async (e) => {
    e.preventDefault();
    if (!confirm("Delete this preset? Datasets already built with it keep working.")) return;
    try { await api.deletePreset(b.dataset.id); b.closest(".proj-tile-wrap").remove(); }
    catch (ex) { alert("delete failed: " + ex.message); }
  }));
}

async function renderDatasets(grid, me) {
  let datasets = [];
  try { datasets = (await api.myDatasets()).datasets || []; }
  catch (e) { grid.innerHTML = `<p class="muted">error: ${esc(e.message)}</p>`; return; }
  const mine = datasets.filter((d) => d.owner_user_id && d.owner_user_id === me.id);
  if (!mine.length) {
    grid.innerHTML = '<p class="muted">No datasets yet. Extract a paper, then click '
      + '“💾 Save to my workspace” to create one.</p>';
    return;
  }
  grid.innerHTML = mine.map((d) =>
    `<div class="proj-tile-wrap">`
    + `<a class="proj-tile" href="/dataset?id=${esc(d.id)}">`
    + `<div class="pt-title">${esc(d.title)}</div>`
    + `<div class="pt-meta">${d.n_records} record${d.n_records === 1 ? "" : "s"} · `
    + `<span class="pt-vis ${esc(d.visibility)}">${esc(d.visibility)}</span>`
    + `${d.group_role ? ` · <span title="one side of a workflow dataset">⛓ ${esc(d.group_role)} side</span>` : ""}</div></a>`
    + `<button class="pt-rename" data-id="${esc(d.id)}" title="rename dataset">✎</button>`
    + `<button class="pt-del" data-id="${esc(d.id)}" title="delete dataset">🗑</button></div>`).join("");
  grid.querySelectorAll(".pt-del").forEach((b) => (b.onclick = async (e) => {
    e.preventDefault();
    if (!confirm("Delete this dataset? Its extracted records are discarded, but each paper stays in “All my papers” so you can re-extract it into another dataset.")) return;
    try { await api.deleteDataset(b.dataset.id); b.closest(".proj-tile-wrap").remove(); }
    catch (ex) { alert("delete failed: " + ex.message); }
  }));
  // The tile is a link, so the button has to stop the click from navigating away.
  grid.querySelectorAll(".pt-rename").forEach((b) => (b.onclick = async (e) => {
    e.preventDefault();
    const cell = b.closest(".proj-tile-wrap").querySelector(".pt-title");
    const next = prompt("Rename this dataset:", cell.textContent);
    if (next === null) return;
    const title = next.trim();
    if (!title || title === cell.textContent) return;
    try { const r = await api.renameDataset(b.dataset.id, title); cell.textContent = r.title; }
    catch (ex) { alert("rename failed: " + ex.message); }
  }));
}

// "My review tasks" — the papers a project's owner assigned this account, task by task (paperlens/projects.py)
async function renderTasks(grid) {
  const sec = document.querySelector("#tasks-section");
  if (!grid || !sec) return;
  let list = [];
  try { list = (await api.myTasks()).tasks || []; } catch { return; }
  if (!list.length) { sec.hidden = true; return; }
  sec.hidden = false;
  grid.innerHTML = list.map((t) => `<div class="proj-tile-wrap"><a class="proj-tile" href="${esc(t.queue)}" title="code your papers of this task">`
    + `<div class="pt-title">${stepIcon("review")} ${esc(t.label)} <span class="muted" style="font-weight:400">· ${esc(t.project.title || "project")}</span></div>`
    + `<div class="pt-meta">${t.pending ? `<b>${t.pending}</b> of ${t.total} still to check` : `✓ your ${t.total} checked`} · ${t.papers} paper${t.papers === 1 ? "" : "s"}${(t.runs || []).length > 1 ? ` · over ${t.runs.length} runs` : ""}${t.template ? ` · ${esc(t.template)}` : ""}</div></a>`
    + `<a class="pt-link" href="${t.project.kind === "workflow" ? `/project?id=${esc(t.project.id)}` : `/dataset?id=${esc(t.project.id)}`}" title="the project">project ↗</a></div>`).join("");
}

// "Coding for" — the datasets other owners let this account code (paperlens/coders.py): what the
// coder enters there is their own coding; the owner sees every coder's.
async function renderCoded(grid) {
  const sec = document.querySelector("#coded-section");
  if (!grid || !sec) return;
  let list = [];
  try { list = (await api.codedDatasets()).datasets || []; } catch { return; }
  if (!list.length) { sec.hidden = true; return; }
  sec.hidden = false;
  grid.innerHTML = list.map((d) => `<div class="proj-tile-wrap"><a class="proj-tile" href="/workspace?dataset=${esc(d.id)}" title="code these papers">`
    + `<div class="pt-title">${esc(d.workflow_title ? `${d.workflow_title} · ${d.group_role || d.title}` : d.title || "untitled")}</div>`
    + `<div class="pt-meta">${d.n_records} record${d.n_records === 1 ? "" : "s"} · <span class="pt-vis">coding</span></div></a>`
    + (d.workflow_dataset_id ? `<a class="pt-link" href="/project?id=${esc(d.workflow_dataset_id)}" title="the project">project ↗</a>` : `<a class="pt-link" href="/dataset?id=${esc(d.id)}">dataset ↗</a>`) + `</div>`).join("");
}

// Analyses/dashboards are disabled in the beta — show a "coming soon" note
// instead of the saved-view grid (the underlying data stays under Data review).
async function renderAnalyses(grid, _me) {
  let list = [];
  try { list = (await api.dashboards()).dashboards || []; }
  catch (e) { grid.innerHTML = `<p class="muted">error: ${esc(e.message)}</p>`; return; }
  grid.innerHTML = list.length
    ? list.map((d) => `<div class="proj-tile-wrap"><a class="proj-tile" href="/dashboard?id=${encodeURIComponent(d.id)}"><div class="pt-title">📊 ${esc(d.title || "Untitled dashboard")}</div>`
        + `<div class="pt-meta"><span class="pt-vis ${esc(d.visibility)}">${d.visibility === "public" ? "published" : "private draft"}</span> · updated ${esc(String(d.updated_at || "").slice(0, 10))}</div></a>`
        + `<button class="pt-del" data-dash="${esc(d.id)}" data-pub="${d.visibility === "public" ? 1 : ""}" title="delete dashboard">🗑</button></div>`).join("")
    : '<p class="muted">No dashboards yet. Open a dataset and choose “Build a dashboard”.</p>';
  grid.querySelectorAll(".pt-del[data-dash]").forEach((b) => (b.onclick = async (e) => {
    e.preventDefault(); e.stopPropagation();
    if (!confirm(b.dataset.pub ? "Delete this dashboard? It is published: its link stops working for everyone. The dataset is not affected." : "Delete this dashboard? The dataset is not affected.")) return;
    try { await api.deleteDashboard(b.dataset.dash); renderAnalyses(grid, _me); } catch (ex) { alert("delete failed: " + ex.message); }
  }));
}

// "All my papers" — the cached-PDF library (one card per distinct PDF, deduped by
// content hash server-side). A paper persists here after its dataset is deleted, and
// can be (re-)extracted into any dataset with that dataset's recipe.
async function renderPapers(grid, _me) {
  if (!grid) return;
  let papers = [];
  try { papers = (await api.myPapers()).papers || []; }
  catch (e) { grid.innerHTML = `<p class="muted">error: ${esc(e.message)}</p>`; return; }
  if (!papers.length) {
    grid.innerHTML = '<p class="muted">No papers yet. <a href="/extract">Process a paper</a> and it appears here.</p>';
    return;
  }
  grid.innerHTML = papers.map((p) => {
    const name = p.title || p.filename || "untitled";
    // n_records 0 = cached PDF with no current extraction (e.g. its dataset was deleted)
    const bits = [p.n_records ? `${p.n_records} record${p.n_records === 1 ? "" : "s"}` : "not extracted"];
    if (p.n_pages) bits.push(`${p.n_pages} pp`);
    if (p.n_extractions > 1) bits.push(`${p.n_extractions} extractions`);
    const ds = p.datasets || [];
    const inDs = ds.length
      ? "in " + ds.slice(0, 2).map((d) => esc(d.title || "untitled")).join(", ") + (ds.length > 2 ? ` +${ds.length - 2}` : "")
      : "not in a dataset";
    return `<div class="proj-tile-wrap">`
      + `<div class="proj-tile">`
      + `<a class="pt-title" href="/workspace?doc=${esc(p.document_id)}" title="Open in Data review">${esc(name)}</a>`
      + `<div class="pt-meta">${esc(bits.join(" · "))}</div>`
      + `<div class="pt-meta pt-inds">${inDs}</div>`
      + `<div class="pt-actions"><button class="btn btn-ghost btn-sm pt-add" `
      + `data-sha="${esc(p.pdf_sha256)}" data-doc="${esc(p.document_id)}" `
      + `data-name="${esc(p.filename || (name + ".pdf"))}">＋ Add to dataset</button></div>`
      + `</div>`
      + `<button class="pt-del" data-sha="${esc(p.pdf_sha256)}" title="remove paper (deletes all its extractions)">🗑</button></div>`;
  }).join("");
  grid.querySelectorAll(".pt-del").forEach((b) => (b.onclick = async (e) => {
    e.preventDefault();
    if (!confirm("Remove this paper from your library? This permanently deletes all of its extractions and its stored PDF. This cannot be undone.")) return;
    try { await api.deletePaper(b.dataset.sha); b.closest(".proj-tile-wrap").remove(); }
    catch (ex) { alert("delete failed: " + ex.message); }
  }));
  grid.querySelectorAll(".pt-add").forEach((b) => (b.onclick = async () => {
    const dsId = await chooseDataset();
    if (dsId) location.href = `/extract?dataset=${encodeURIComponent(dsId)}`
      + `&source=${encodeURIComponent(b.dataset.doc)}&name=${encodeURIComponent(b.dataset.name)}`;
  }));
}

// Small chooser: pick one of the user's own datasets to add a paper to. Resolves the
// dataset id (or null if cancelled). The /extract page then re-extracts with its recipe.
async function chooseDataset() {
  let datasets = [];
  try { datasets = (await api.myDatasets()).datasets || []; }
  catch (e) { alert("could not load datasets: " + e.message); return null; }
  const mine = datasets.filter((d) => d.owner_user_id);
  return new Promise((resolve) => {
    const ov = document.createElement("div");
    ov.className = "modal-overlay";
    const opts = mine.map((d) =>
      `<button class="btn btn-ghost ds-pick" data-id="${esc(d.id)}">${esc(d.title || "untitled")}</button>`).join("");
    ov.innerHTML = `<div class="modal" role="dialog" aria-modal="true">`
      + `<h3>Add to dataset</h3>`
      + `<p class="muted">Re-extract this paper with the chosen dataset's prompt &amp; model, then add it.</p>`
      + `<div class="ds-pick-list">${opts || '<p class="muted">You have no datasets yet — create one from an extraction first.</p>'}</div>`
      + `<div class="modal-actions"><button class="btn btn-ghost pick-cancel">Cancel</button></div></div>`;
    document.body.appendChild(ov);
    const close = (val) => { ov.remove(); resolve(val); };
    ov.querySelector(".pick-cancel").onclick = () => close(null);
    ov.addEventListener("click", (e) => { if (e.target === ov) close(null); });
    ov.querySelectorAll(".ds-pick").forEach((b) => (b.onclick = () => close(b.dataset.id)));
  });
}

init();
