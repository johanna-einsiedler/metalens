// Dataset overview (?id=…) — recipe + computed stats + papers. Owner actions:
// add papers (reusing the recipe), review, publish/unpublish, export, delete.
import { api } from "/static/api.js";
import { addPapersMenu } from "/static/addpapers.js";
import { flowSvg, flowWidth } from "/static/flow.js";
import { stepIcon } from "/static/step_icons.js";
import { esc, renderMarkdown } from "/static/grammar.js";
import { renderGrid } from "/static/gridview.js";

const $ = (s, el = document) => el.querySelector(s);
const id = new URLSearchParams(location.search).get("id");
const body = $("#ds-body");

const fmtNum = (n) => (n || 0).toLocaleString();
function fmtDate(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

let OV = null, OWNER = false, ANON = false, ADMIN = false, AUDIT = null, ZEN = { configured: false, sandbox: false, allowed: false };   // ZEN: may this account mint a DOI here?
let JUST_SAVED = new URLSearchParams(location.search).get("saved") === "1";   // arrived from "Save" in the review
const IMPORTED = new URLSearchParams(location.search).get("imported");          // arrived from the import page: offer the next step
let CODER = false;                                                              // the viewer codes this dataset (paperlens/coders.py)

// "My Workspace" is the hub of an account (or of the one owner of a local install): anyone else
// goes back to the catalogue.
function backLink(me) {
  const back = document.getElementById("ds-back"); if (!back) return;
  if (!(me && (me.email || me.local_mode))) { back.href = "/catalog"; back.textContent = "← Data Catalogue"; }
  back.hidden = false;
}

async function init() {
  if (!id) { backLink(null); body.innerHTML = '<p class="muted">No dataset id.</p>'; return; }
  let me;
  try { [OV, me] = await Promise.all([api.datasetOverview(id), api.me()]); }
  catch (e) { backLink(null); body.innerHTML = `<p class="muted">Couldn’t load this dataset: ${esc(e.message)}</p>`; return; }
  // an anonymous browser session can own a dataset too (Save without an account)
  OWNER = !!OV.viewer_is_owner || !!(me && me.email && OV.owner_user_id && OV.owner_user_id === me.id);
  ANON = !!OV.viewer_is_anonymous;
  ADMIN = !!(me && me.is_admin);
  CODER = !!OV.viewer_is_coder && !OWNER;
  backLink(me);
  if (OV.kind === "workflow") {                                       // a project: the row the linked datasets hang from
    if (location.pathname === "/dataset") { location.replace(`/project?id=${encodeURIComponent(id)}${location.hash}`); return; }
    renderWorkflowDataset(); return;
  }
  render();
  loadAudit();
}

// Was this data made elsewhere? The preset's mode says how it is MEANT to arrive; whether a
// model was actually called here is a fact about the records, so both have to agree.
const imported = (r) => r.mode === "import" && !r.extracted_here;

// A dataset's overview is a column of cards: it keeps air on both sides. A project's page (the
// diagram and its step panel) and the spreadsheet take the whole width the window gives.
function roomy(on) { const m = document.querySelector("main.wrap"); if (m) m.classList.toggle("wrap-roomy", on); }

function render() {
  roomy(true);
  const s = OV.stats, cred = OV.credibility, r = OV.recipe, vis = OV.visibility;
  const range = (s.first_extracted && s.last_extracted && s.first_extracted !== s.last_extracted)
    ? `${fmtDate(s.first_extracted)} – ${fmtDate(s.last_extracted)}` : fmtDate(s.last_extracted);

  body.innerHTML = `
    ${OWNER && ANON ? `<div class="ds-keep">
      <div><b>Save this dataset.</b> You are not signed in, so it stays private and is kept for two hours after your last
        activity, then deleted. Create a free account to save it, or download the results and the audit report now.</div>
      <a class="btn btn-primary btn-sm" href="/account?next=${encodeURIComponent(location.pathname + "?id=" + id + "&saved=1")}">Create a free account to save</a>
    </div>` : ""}
    ${OWNER && !ANON && JUST_SAVED ? `<form class="ds-keep" id="ds-saveform">
      <div style="flex:1"><b>Save this dataset.</b> It is in your workspace as a private dataset. Give it a name to find it again; you can publish it later.
        <input id="ds-savename" type="text" value="${esc(OV.title || "")}" placeholder="dataset name" required style="display:block;width:100%;margin-top:8px"/></div>
      <button class="btn btn-primary btn-sm" type="submit">Save</button>
    </form>` : ""}
    <div class="ds-head">
      <div>
        <h2 style="margin:.2em 0 4px">${esc(OV.title || "Untitled dataset")}${
          OWNER ? ` <button class="ds-rename" id="ds-rename" title="rename dataset">✎</button>` : ""}</h2>
        <div class="muted ds-sub">
          <span class="pt-vis ${esc(vis)}">${esc(vis)}</span>
          · ${s.n_papers} paper${s.n_papers === 1 ? "" : "s"} · ${s.n_records} record${s.n_records === 1 ? "" : "s"}
          ${OV.cite_as ? ` · by ${esc(OV.cite_as)}` : (OV.attribution === "anonymous" ? " · published anonymously" : "")}
          ${publishState()}<span id="ds-doi"></span><span id="ds-wfpill"></span>
        </div>
      </div>
      <span class="badge tier-${esc(cred.tier)}" title="Computed from human verification">${esc(cred.label)}</span>
    </div>

    ${OWNER ? `<div class="ds-actions">
      ${addPapersMenu(id, r.mode === "import", "btn btn-primary btn-sm")}
      <a class="btn btn-ghost btn-sm" href="/workspace?dataset=${esc(id)}">Data review</a>
      <button class="btn btn-ghost btn-sm" id="ds-rel-btn" hidden title="freeze the dataset as it is now; published dashboards pin a release">Create release</button>
      ${OV.publish_status === "pending" ? `<button class="btn btn-ghost btn-sm" id="ds-sync" title="check the datasets repository now (runs hourly anyway)">↻ Check GitHub</button>` : ""}
      <button class="btn btn-ghost btn-sm" id="ds-export">Export JSON</button>
      ${OWNER && (OV.stats || {}).n_records > (OV.stats || {}).n_verified ? `<button class="btn btn-ghost btn-sm" id="ds-verify-all" title="mark every unverified record verified — one verification event per record, in your name">✓ Mark all verified (${(OV.stats.n_records || 0) - (OV.stats.n_verified || 0)} left)</button>` : ""}
      ${OWNER && dupGroups().length ? `<button class="btn btn-ghost btn-sm" id="ds-dedupe" title="the same paper appears more than once; keep the newest copy of each">Remove duplicate papers (${dupGroups().reduce((n, g) => n + g.length - 1, 0)})</button>` : ""}
      <button class="btn btn-ghost btn-sm" id="ds-del">Delete dataset</button>
    </div>` : CODER ? `<div class="ds-actions"><a class="btn btn-primary btn-sm" href="/workspace?dataset=${esc(id)}" title="the papers of this dataset, coded in your own name — what you enter is your coding; the owner sees every coder's">Code the papers</a>
      <span class="muted" style="font-size:12.5px">You code this dataset for its owner.</span></div>` : ""}
    <div id="ds-next"></div>

    <!-- 1 · the dataset itself: numbers, recipe, papers, history -->
    <div class="ds-stats">
      ${stat(fmtNum(s.n_papers), "papers")}
      ${stat(fmtNum(s.n_records), "records extracted")}
      ${s.n_screened ? stat(fmtNum(s.n_screened), `screened${s.n_screened_confirmed ? ` · ${s.n_screened_confirmed} confirmed` : " (no records)"}`) : ""}
      ${stat(`${s.verified_pct}%`, `verified (${s.n_verified}/${s.n_records})`)}
      ${stat(fmtNum(s.total_tokens), "tokens used")}
      ${stat(fmtDate(OV.created_at), "created", true)}
      ${stat(range, "extracted", true)}
      ${stat(fmtDate(s.last_change), "last change", true)}
    </div>

    <!-- releases sit right under the numbers; the publishing details belong to releasing, so they show up with it -->
    <div id="ds-rel-new"></div>
    <div class="ds-card" id="ds-rel"><div class="ds-card-h">Release history
        <span class="muted" id="ds-rel-state" style="margin-left:auto;font-size:12.5px;font-weight:400"></span></div>
      <div id="ds-rel-sync" style="font-size:13px;margin:0 0 8px"></div>
      <p class="muted" style="font-size:13px;margin:0 0 8px">A release freezes the dataset as it is now: papers, values, review status and evidence. Published dashboards show one release and are updated on purpose, so adding or editing papers never changes a public page by itself.</p>
      <div id="ds-rellist" class="muted" style="font-size:13px">…</div></div>

    <div id="ds-pubwrap" hidden>${OWNER && ANON ? "" : publishingCard()}</div>

    <div class="ds-card">
      <div class="ds-card-h">${imported(r) ? "Where this data comes from" : "Extraction recipe"}</div>
      <div class="ds-recipe">
        ${imported(r)
          ? `<div><span class="rk">Produced by</span> ${(r.produced_by || []).length ? (r.produced_by || []).map((m) => `<code>${esc(m)}</code>`).join(" ") : "<code>imported</code>"}</div>`
          : `<div><span class="rk">Model</span> <code>${esc(r.model || "—")}</code></div>`}
        <div><span class="rk">Schema</span> <code>${esc(r.schema_id || "—")}</code></div>
        ${imported(r) && r.source_url ? `<div><span class="rk">Pipeline</span> <a href="${esc(r.source_url)}" target="_blank" rel="noopener">${esc(r.source_url.replace(/^https?:\/\//, ""))}</a></div>` : ""}
      </div>
      ${imported(r)
        ? ""
        : r.prompt
        ? `<details class="ds-prompt"><summary>Prompt</summary><pre>${esc(r.prompt)}</pre></details>`
        : `<p class="muted ds-mixed">Prompt not recorded for this dataset.</p>`}
      ${s.n_schemas > 1
        ? `<p class="muted ds-mixed">⚠ Mixed schemas — records span ${s.n_schemas} different schemas.</p>` : ""}
    </div>

    <div class="ds-card">
      <div class="ds-card-h">Papers <span class="muted">(${dupGroups().length ? `${s.n_papers} paper${s.n_papers === 1 ? "" : "s"} in ${OV.documents.length} extractions` : OV.documents.length})</span>
        <button class="btn btn-ghost btn-sm" id="ds-grid" style="margin-left:auto">▦ Spreadsheet</button></div>
      ${dupGroups().length ? `<p class="dash-dupnote">The same paper is in this dataset more than once (${dupGroups().map((g) => esc(g[0].title || g[0].filename || "untitled")).slice(0, 3).join("; ")}): for instance imported from a file AND extracted from its PDF. Every copy's rows count in dashboards and releases.${OWNER ? " Use “Remove duplicate papers” above to keep the newest copy of each." : ADMIN && OV.ownerless ? " As a moderator you can remove the older copies under “Moderator” below." : ""}</p>` : ""}
      <div class="ds-papers">${OV.documents.map(paperRow).join("") || '<p class="muted">No papers.</p>'}</div>
    </div>

    <div class="ds-card">
      <div class="ds-card-h">Activity
        <button class="btn btn-ghost btn-sm" id="ds-act" style="margin-left:auto">Show history</button></div>
      <div class="ds-activity" id="ds-actbody"></div>
    </div>

    <!-- 3 · how the extraction held up in review -->
    <div class="ds-card" id="ds-audit"><div class="ds-card-h">Audit report</div><p class="muted" style="margin:0">Comparing the model output with the reviewed data…</p></div>

    <!-- 4 · dashboards over the dataset -->
    <div class="ds-card" id="ds-dash"${addsDashboards() ? "" : " hidden"}><div class="ds-card-h">Dashboards
        <span style="margin-left:auto;display:inline-flex;gap:6px">
          <a class="btn btn-ghost btn-sm" href="/dashboard?dataset=${esc(id)}" title="built from the column types, no model involved">Default view</a>
          ${ANON ? `<a class="btn btn-primary btn-sm" href="/account?next=${encodeURIComponent(`/dashboard?dataset=${id}&edit=1`)}" title="dashboards are kept, updated and published from an account">Sign in to build a dashboard</a>`
            : `<a class="btn btn-primary btn-sm" href="/dashboard?dataset=${esc(id)}&edit=1">＋ Build a dashboard</a>`}</span></div>
      <div id="ds-dash-saved"><p class="muted" style="font-size:13px;margin:0 0 8px">Interactive figures, tables and key numbers over this dataset. Every point traces back to its paper, its verification status and the quoted evidence.</p>
      <div id="ds-dashlist" class="muted" style="font-size:13px">…</div></div>
      <div id="ds-dash-ext"><div class="ds-card-h" style="margin-top:18px">Dashboards built elsewhere
        ${((OWNER && !ANON) || (ADMIN && OV.ownerless)) ? `<button type="button" class="btn btn-ghost btn-sm" id="ds-ext-add" style="margin-left:auto">＋ Register a dashboard</button>` : ""}</div>
      <p class="muted" style="font-size:13px;margin:0 0 8px">Pages in their authors’ own code over a release of this dataset, hosted on their own sites (e.g. GitHub Pages). Metalens lists them and checks which release each one shows; the release files they read are in the datasets repository.</p>
      <div id="ds-ext-new"></div>
      <div id="ds-extlist" class="muted" style="font-size:13px">…</div></div></div>

    <!-- 5 · the other side of the same papers (only for presets with a registered check) -->
    <div class="ds-card" id="ds-crosscheck" hidden></div>

    <!-- 5b · the declared update process: what runs when this dataset grows (presets with meta.update) -->
    <span id="workflow"></span><div class="ds-card" id="ds-update" hidden></div>

    <!-- 6a · a dataset imported from the datasets repository has no owner: only a moderator can remove it -->
    ${ADMIN && OV.ownerless ? `<div class="ds-card" style="margin-top:10px"><div class="ds-card-h">Moderator</div>
      <p class="muted" style="font-size:13px;margin:0 0 8px">This dataset was imported from the datasets repository, so it has no owner and nobody can withdraw it the usual way. Deleting removes it and its records from Metalens. The copy in the repository on GitHub is untouched — if the folder is still on the default branch, the hourly sync will import it again.</p>
      ${dupGroups().length ? `<button type="button" class="btn btn-ghost btn-sm" id="ds-moddedupe" title="the same paper appears more than once; keep the newest copy of each">Remove duplicate papers (${dupGroups().reduce((n, g) => n + g.length - 1, 0)})</button> ` : ""}<button type="button" class="btn btn-ghost btn-sm" id="ds-modkill">Delete this dataset</button> <span class="muted" id="ds-modmsg" style="font-size:13px"></span></div>` : ""}

    ${OWNER && !ANON ? codersCard() : ""}

    <!-- 6 · owner-only extras that most datasets never need -->
    ${OWNER && !ANON ? `<details class="ds-adv" id="ds-advanced" style="margin:10px 0 0"><summary class="muted" style="font-size:13px;cursor:pointer">Advanced</summary>
      <div class="ds-card" style="margin-top:8px"><div class="ds-card-h">Vocabulary <span class="muted" style="font-weight:400;font-size:12.5px">· harmonise a column into concepts</span>
          <a class="btn btn-ghost btn-sm" href="/vocabulary?dataset=${esc(id)}" style="margin-left:auto">Open</a></div>
        <p class="muted" style="font-size:13px;margin:0 0 6px">A model groups the phrases of a text column (a cause, an effect, a measure name) into concepts; you review and commit; the analysis table gains a <code>…_concept</code> column. Optional: nothing changes until you commit one.</p>
        <div id="ds-voclist" class="muted" style="font-size:13px"></div></div>
      ${OV.visibility === "public" ? `<div class="ds-card" style="margin-top:8px"><div class="ds-card-h">Take out of the catalogue</div>
        <p class="muted" style="font-size:13px;margin:0 0 8px">Removes this dataset from the public <a href="/catalog">data catalogue</a> and from anyone else's view. Nothing is deleted: the records, releases and history stay, and you can publish it again. A copy already merged into the datasets repository on GitHub stays there.</p>
        <button type="button" class="btn btn-ghost btn-sm" id="ds-unpublish">Unpublish</button> <span class="muted" id="ds-unpub-msg" style="font-size:13px"></span></div>` : ""}
      </details>` : ""}`;

  const modkill = $("#ds-modkill");
  if (modkill) modkill.onclick = async () => {
    if (!confirm(`Delete “${OV.title || "this dataset"}” from Metalens? Its records go with it. The GitHub copy is untouched.`)) return;
    modkill.disabled = true; $("#ds-modmsg").textContent = "deleting…";
    try { await api.deleteDataset(id); location.href = "/catalog"; }
    catch (ex) { modkill.disabled = false; $("#ds-modmsg").textContent = ex.message; }
  };
  const moddd = $("#ds-moddedupe");
  if (moddd) moddd.onclick = () => removeDuplicates(moddd);
  const unpub = $("#ds-unpublish");
  if (unpub) unpub.onclick = async () => {
    if (!confirm("Take this dataset out of the public catalogue? Nothing is deleted and you can publish it again.")) return;
    unpub.disabled = true; $("#ds-unpub-msg").textContent = "unpublishing…";
    try { await api.setDatasetVisibility(id, "private"); location.reload(); }
    catch (ex) { unpub.disabled = false; $("#ds-unpub-msg").textContent = ex.message; }
  };
  if (!(OWNER && ANON)) wirePublishing();
  if (AUDIT) renderAudit();
  loadReleases();
  DASH_N = { saved: 0, ext: 0 };
  loadDashboards();
  loadExternal();
  loadWorkflowCard();
  loadCoders();
  renderNext();
  loadCrosscheck();
  loadVocabularies();
  const sf = $("#ds-saveform");
  if (sf) sf.onsubmit = async (e) => {
    e.preventDefault();
    const title = $("#ds-savename").value.trim(); if (!title) return;
    try {
      if (title !== OV.title) OV.title = (await api.renameDataset(id, title)).title;
      JUST_SAVED = false;
      const u = new URL(location.href); u.searchParams.delete("saved"); history.replaceState(null, "", u);
      ACT = null; render();
    } catch (ex) { alert("save failed: " + ex.message); }
  };
  const gridBtn = $("#ds-grid"); if (gridBtn) gridBtn.onclick = showSpreadsheet;
  const actBtn = $("#ds-act"); if (actBtn) actBtn.onclick = () => toggleActivity(actBtn);
  if (OWNER) wireActions();
}

// ── releases: what changed since the last one, and cutting the next ──────────
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
function changesInWords(c) {
  if (!c) return "";
  if (c.first) return `${plural(c.n_papers, "paper")}, ${plural(c.n_records, "entry", "entries")}`;
  const bits = [];
  if (c.papers_added.length) bits.push(`+${plural(c.papers_added.length, "paper")} (${c.papers_added.slice(0, 3).map((p) => p.study || p.title).join(", ")}${c.papers_added.length > 3 ? ", …" : ""})`);
  if (c.papers_removed.length) bits.push(`−${plural(c.papers_removed.length, "paper")} (${c.papers_removed.slice(0, 3).map((p) => p.study || p.title).join(", ")})`);
  if (c.records.changed) bits.push(`${plural(c.records.changed, "entry", "entries")} edited`);
  if (c.status.newly_verified) bits.push(`${c.status.newly_verified} newly verified`);
  if (c.status.newly_flagged) bits.push(`${c.status.newly_flagged} newly flagged`);
  if (c.preset_changed) bits.push("preset settings changed");
  return bits.join(" · ") || "review status or metadata changed";
}
function showPublishing(on) {
  const w = $("#ds-pubwrap"); if (w) w.hidden = !on;
}
async function loadReleases() {
  const host = $("#ds-rellist"); if (!host) return;
  let r; try { r = await api.releases(id); } catch { host.textContent = ""; return; }
  const list = r.releases || [];
  ZEN = r.zenodo || ZEN;
  // the DOI of the newest release that has one, next to the GitHub link in the header (sandbox DOIs resolve nowhere)
  const minted = list.find((x) => x.doi && !/^10\.5072\//.test(x.doi));
  const doiSpan = $("#ds-doi");
  if (doiSpan) doiSpan.innerHTML = minted ? ` · <a href="https://doi.org/${encodeURIComponent(minted.doi)}" target="_blank" rel="noopener" title="release v${minted.number} on Zenodo">Zenodo ↗</a>` : "";
  renderSync(r.sync, list);
  const gh = OV.published_url || (OV.git_pr_url ? OV.git_pr_url.replace(/\/pull\/\d+$/, "") : "");
  const pubState = (x, k) => x.published_at ? (k === 0 && OV.publish_status === "pending" ? `<span class="badge">pull request open</span>` : `<a class="badge" href="${esc(gh ? gh + "/releases/v" + x.number : "#")}" target="_blank" rel="noopener" title="on GitHub since ${esc(fmtDate(x.published_at))}">on GitHub ↗</a>`)
    : (k === 0 && OWNER && !ANON ? `<button type="button" class="btn btn-ghost btn-sm" data-relpub="${x.number}" title="send this release to the datasets repository">⬆ Publish</button>` : `<span class="muted">not published</span>`);
  const testDoi = (x) => (x.doi || "").startsWith("10.5072/");
  const doiState = (x) => x.doi && (testDoi(x) === ZEN.sandbox || !ZEN.configured) ? ` <a class="badge" href="${esc(testDoi(x) ? x.zenodo_url || "#" : "https://doi.org/" + encodeURIComponent(x.doi))}" target="_blank" rel="noopener" title="${testDoi(x) ? "a sandbox DOI from testing: it resolves nowhere" : "the DOI of this release" + (x.zenodo_url ? " · " + esc(x.zenodo_url) : "")}">${testDoi(x) ? "test " : ""}DOI ${esc(x.doi)}</a>`
    + (OWNER && !ANON && ZEN.allowed && !testDoi(x) && (x.published_at || OV.published_url) ? ` <button type="button" class="btn btn-ghost btn-sm" data-doigh="${x.number}" title="send this DOI to the GitHub copy of the release (a small pull request), if it does not have it yet">DOI → GitHub</button>` : "")
    : (OWNER && !ANON && ZEN.allowed ? ` <button type="button" class="btn btn-ghost btn-sm" data-reldoi="${x.number}" title="mint a permanent DOI for this release on Zenodo${ZEN.sandbox ? " (sandbox: a test DOI)" : ""}">◎ DOI</button>` : "");
  host.innerHTML = list.length ? list.map((x, k) => `<div class="ds-dashrow"><b>v${x.number}</b> ${pubState(x, k)}${doiState(x)} <span class="muted">· ${esc(fmtDate(x.created_at))} · ${esc(changesInWords(x.changes))}`
    + ` · <span class="badge tier-${esc((x.credibility || {}).tier || "ai_only")}" title="${esc((x.credibility || {}).label_long || "")}">${esc((x.credibility || {}).label || "")}</span>`
    + ((x.gates || {}).gates_overridden || (x.gates || {}).stale_overridden ? ` <span class="badge" title="the owner released although the workflow's gate held">gate overridden</span>` : "")
    + ` · <span title="sha256 of the release's content">${esc((x.content_sha || "").slice(0, 8))}</span>`
    + ` · <a href="#" data-relzip="${x.number}" title="this release as static files (tables, evidence, metadata): what a dashboard you write yourself reads">⬇ files</a></span>${x.notes ? `<div class="muted" style="margin:2px 0 0 0">${esc(x.notes)}</div>` : ""}</div>`).join("")
    : "No release yet. Dashboards you publish will pin one.";
  // A dataset nobody released is just a working artifact in its owner's account: the publishing
  // details (description, keywords, citation, where to publish) come with the first release.
  showPublishing(list.length > 0 || ["published", "pending"].includes(OV.publish_status) || !OWNER);
  host.querySelectorAll("[data-relpub]").forEach((b) => (b.onclick = async () => {
    const target = confirm("Publish to GitHub AND list it in the Metalens catalogue? (Cancel = GitHub only)") ? "github+metalens" : "github";
    b.disabled = true; b.textContent = "Publishing…";
    try { await api.publishRelease(id, +b.dataset.relpub, target); OV = await api.datasetOverview(id); } catch (e) { alert(`Publishing failed: ${e.message}`); }
    loadReleases();
  }));
  host.querySelectorAll("[data-doigh]").forEach((b) => (b.onclick = async () => {
    b.disabled = true; b.textContent = "Sending…";
    try { const r = await api.releaseDoi(id, +b.dataset.doigh); alert(r.github && r.github.pr_url ? `Pull request opened: ${r.github.pr_url}\nMerge it and the dashboards following this dataset pick the DOI up.` : (r.github && r.github.error) || "Nothing to send."); }
    catch (e) { alert(e.message); }
    loadReleases();
  }));
  host.querySelectorAll("[data-reldoi]").forEach((b) => (b.onclick = async () => {
    if (!confirm(`Mint a DOI for release v${b.dataset.reldoi} on Zenodo${ZEN.sandbox ? " (sandbox: a test DOI that resolves nowhere)" : ""}? A DOI is permanent: the release's files are deposited under it and cannot be withdrawn.`)) return;
    b.disabled = true; b.textContent = "Minting…";
    try { await api.releaseDoi(id, +b.dataset.reldoi); } catch (e) { alert(`Minting the DOI failed: ${e.message}`); }
    loadReleases();
  }));
  host.querySelectorAll("[data-relzip]").forEach((a) => (a.onclick = async (e) => {
    e.preventDefault(); const was = a.textContent; a.textContent = "preparing…";
    try {
      const { blob, name } = await api.releaseExport(id, +a.dataset.relzip);
      const link = document.createElement("a"); link.href = URL.createObjectURL(blob); link.download = name; link.click(); URL.revokeObjectURL(link.href);
    } catch (ex) { alert("download failed: " + ex.message); }
    a.textContent = was;
  }));
  const btn = $("#ds-rel-btn"), state = $("#ds-rel-state");
  if (!OWNER || !r.head) { if (btn) btn.hidden = true; return; }
  const next = list.length ? list[0].number + 1 : (OV.version || 1);
  if (btn) { btn.hidden = !r.head.changed; btn.textContent = `Create release v${next}`; btn.classList.toggle("btn-primary", r.head.changed); btn.classList.toggle("btn-ghost", !r.head.changed); btn.onclick = openReleaseForm; }
  if (state) state.textContent = list.length ? (r.head.changed ? `the dataset changed since v${list[0].number}` : `up to date with v${list[0].number}`) : "";
}
// The three copies of the dataset must tell the same story; Zenodo is the ground truth once a DOI
// exists. Out of step → say which copy lags and offer the one action that catches it up.
function renderSync(sync, list) {
  const host = $("#ds-rel-sync"); if (!host || !sync || !list.length) { if (host) host.innerHTML = ""; return; }
  const at = (n) => (n == null ? "—" : `v${n}`);
  const cells = [[`Zenodo`, sync.zenodo == null ? "no DOI" : at(sync.zenodo), sync.behind.includes("zenodo")],
                 [`GitHub`, sync.github == null ? "not published" : at(sync.github) + (sync.pending ? " (pull request open)" : ""), sync.behind.includes("github")],
                 [`Catalogue`, sync.pending && sync.catalogue ? "listed when the pull request is merged" : sync.catalogue ? "listed" : "not listed", sync.behind.includes("catalogue")]];
  host.innerHTML = `<span class="ds-sync${sync.in_sync ? "" : " off"}">${cells.map(([k, v, lag]) => `<span${lag ? ' class="lag"' : ""}><b>${k}</b> ${esc(v)}</span>`).join(" · ")}</span>`
    + (!sync.in_sync && OWNER && !ANON ? ` <button type="button" class="btn btn-ghost btn-sm" id="ds-sync-go" title="bring every copy to release v${sync.latest}${sync.zenodo != null && sync.behind.includes("zenodo") ? ": a new version on Zenodo (new DOI), then the GitHub copy and the catalogue" : ": the GitHub copy and the catalogue"}">Sync to v${sync.latest}</button>` : "")
    // on GitHub but not in the catalogue (published as "GitHub only"): one click lists it
    + (sync.in_sync && sync.github != null && !sync.catalogue && OWNER && !ANON ? ` <button type="button" class="btn btn-ghost btn-sm" id="ds-list-go" title="make the dataset public here and list it in the Data Catalogue; the GitHub copy and the DOI stay as they are">List in the catalogue</button>` : "");
  const lst = $("#ds-list-go");
  if (lst) lst.onclick = async () => {
    lst.disabled = true; lst.textContent = "Listing…";
    try { await api.publishRelease(id, sync.latest, "metalens"); OV = await api.datasetOverview(id); render(); }
    catch (e) { alert(`Could not list it: ${e.message}`); lst.disabled = false; lst.textContent = "List in the catalogue"; }
  };
  const go = $("#ds-sync-go");
  if (go) go.onclick = async () => {
    go.disabled = true; go.textContent = "Syncing…";
    const problems = [];
    try {
      if (sync.zenodo != null && sync.behind.includes("zenodo")) { try { await api.releaseDoi(id, sync.latest); } catch (e) { problems.push(`Zenodo: ${e.message}`); } }
      if (sync.behind.includes("github") || sync.behind.includes("catalogue")) { try { await api.publishRelease(id, sync.latest, "github+metalens"); } catch (e) { problems.push(`GitHub: ${e.message}`); } }
      OV = await api.datasetOverview(id);
    } finally { if (problems.length) alert(problems.join("\n")); loadReleases(); }
  };
}
// (a) the dataset has a DOI → publish as a new version everywhere (Zenodo, then GitHub, then the
// catalogue) or keep the release here; (b) no DOI yet → publish with a DOI, without, or keep it here.
function publishChoices(p) {
  const hasDoi = p.has_doi, published = OV.publish_status === "published" || OV.publish_status === "pending";
  const opt = (v, label, note, checked) => `<label><input type="radio" name="ds-relpub" value="${v}"${checked ? " checked" : ""}/> ${label}${note ? ` <span class="muted">· ${note}</span>` : ""}</label>`;
  let rows;
  if (hasDoi) {
    rows = [opt("doi", `Publish v${p.next_number} as a new version everywhere`, `new DOI on Zenodo (same concept DOI), the GitHub copy, the Metalens catalogue`, true),
            opt("none", "Keep it in Metalens only", "not published; Zenodo and GitHub stay at their release until you sync")];
  } else {
    rows = [ZEN.allowed ? opt("doi", "Publish with a DOI", `Zenodo${ZEN.sandbox ? " (sandbox: a test DOI)" : ""} first, then GitHub and the Metalens catalogue · a DOI is permanent`, false) : "",
            opt("github+metalens", "Publish without a DOI", "GitHub and the Metalens catalogue", published),
            opt("none", "Keep it in Metalens only", "you can publish it later from the release history", !published)];
  }
  return `<div class="ds-relpub"><b>Publish it?</b> <span class="muted">Only releases are published. ${hasDoi ? "This dataset has a DOI, so Zenodo is the reference copy: a published release is a new version there, and GitHub and the catalogue follow." : "The release's files go to the datasets repository on GitHub as a pull request; the dataset is listed in the catalogue once it is merged."}</span>${rows.join("")}</div>`;
}
async function openReleaseForm() {
  const host = $("#ds-rel-new"); host.innerHTML = '<p class="muted" style="font-size:13px">checking what changed…</p>';
  host.scrollIntoView({ behavior: "smooth", block: "center" });
  let p; try { p = await api.pendingRelease(id); } catch (e) { host.innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
  const w = p.warnings, warn = [];
  if (w.empty) warn.push("The dataset has no entries yet.");
  if (w.unverified) warn.push(`${plural(w.unverified, "entry is", "entries are")} not yet verified${w.unverified_in_new_papers ? ` (${w.unverified_in_new_papers} of them in papers added since v${p.latest.number})` : ""}: they enter the release as unverified.`);
  if (w.flagged) warn.push(`${plural(w.flagged, "entry is", "entries are")} flagged.`);
  if (w.crosscheck_mismatch) warn.push(`${plural(w.crosscheck_mismatch, "point estimate disagrees", "point estimates disagree")} with the companion dataset's table cells: the release freezes that verdict.`);
  if (w.companion_moved) warn.push("The companion dataset changed since the last release; the cross-check is redone against its latest release.");
  if (w.check_findings) warn.push(`${plural(w.check_findings, "check finding is", "check findings are")} frozen with the release.`);
  const gate = p.gate || {}, gates = gate.gates || [];
  const open = gates.filter((g) => !g.satisfied), holding = gate.blocking || [];
  const gateRows = [...holding.map((b) => `<li class="ds-gate hold">${esc(b.step)} is ${esc(b.state)}${(b.because || []).length ? ` — ${esc(b.because.join("; "))}` : ""}</li>`),
    ...open.map((g) => `<li class="ds-gate${g.blocks === "release" ? " hold" : ""}">Gate · ${esc(g.step_id)}: ${g.checked} of ${g.total} checked${g.disagreed ? `, ${g.disagreed} disagreed` : ""}${g.blocks === "release" ? "" : " (holds the run, not the release)"}`
      + ` <a href="/workspace?queue=${esc(g.run_id)}:${esc(g.step_id)}">review ${g.pending} →</a></li>`)];
  const blocked = holding.length || open.some((g) => g.blocks === "release");
  host.innerHTML = `<div class="ds-relform"><b>Release v${p.next_number}</b> <span class="muted">· ${esc(changesInWords(p.changes))}</span>`
    + `<div style="margin:6px 0">Badge that will be frozen with it: <span class="badge tier-${esc(p.credibility.tier || "ai_only")}" title="${esc(p.credibility.label_long || "")}">${esc(p.credibility.label || "")}</span>`
    + (p.credibility.label_long ? `<div class="muted" style="font-size:12.5px;margin-top:2px">${esc(p.credibility.label_long)}</div>` : "") + `</div>`
    + (gateRows.length ? `<ul class="ds-relwarn ds-gates">${gateRows.join("")}</ul>` : "")
    + (blocked ? `<label class="ds-override"><input type="checkbox" id="ds-rel-override"/> Release anyway — the release records that the gate was overridden</label>` : "")
    + (warn.length ? `<ul class="ds-relwarn">${warn.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "")
    + `<textarea id="ds-rel-notes" rows="2" maxlength="4000" placeholder="Release notes (optional): what is new in this release?"></textarea>`
    + (ANON ? "" : publishChoices(p))
    + `<div id="ds-rel-dash"></div>`
    + `<div style="display:flex;gap:8px;margin-top:8px"><button type="button" class="btn btn-primary btn-sm" id="ds-rel-go">Create release v${p.next_number}</button>`
    + `<button type="button" class="btn btn-ghost btn-sm" id="ds-rel-no">Cancel</button><span class="muted" id="ds-rel-msg" style="font-size:12.5px"></span></div></div>`;
  showPublishing(true);                                     // releasing is when these details matter
  $("#ds-rel-no").onclick = () => { host.innerHTML = ""; loadReleases(); };
  // Published dashboards of this dataset stay on their release until they are updated: ask now.
  // Each one says what the new data would do to it; one that would break is left unticked.
  let linked = [];
  try { linked = ((await api.dashboards(id)).dashboards || []).filter((d) => d.mine && d.published); } catch { /* none */ }
  if (linked.length) {
    const previews = await Promise.all(linked.map((d) => api.dashboardUpdatePreview(d.id, "head", "published").catch(() => null)));
    $("#ds-rel-dash").innerHTML = `<div class="ds-reldash"><b>Update ${linked.length === 1 ? "the published dashboard" : "published dashboards"} to this release?</b>`
      + linked.map((d, k) => {
        const sm = previews[k] && previews[k].summary, risky = !sm || sm.broken || sm.attention;
        const what = !sm ? "could not be checked" : [sm.changed ? `${plural(sm.changed, "block")} change` : "", sm.unchanged ? `${sm.unchanged} unchanged` : "",
          sm.attention ? `${sm.attention} need${sm.attention === 1 ? "s" : ""} attention` : "", sm.broken ? `${sm.broken} cannot be drawn any more` : ""].filter(Boolean).join(", ");
        return `<label><input type="checkbox" class="ds-rel-upd" value="${esc(d.id)}"${risky ? "" : " checked"}/> <span><a href="/dashboard?id=${encodeURIComponent(d.id)}" target="_blank" rel="noopener">${esc(d.title || "Untitled dashboard")}</a>`
          + ` <span class="muted">· now on v${d.release} · ${esc(what)}${risky ? " — better reviewed on the dashboard (“Update to v" + p.next_number + "” shows the details)" : ""}</span></span></label>`;
      }).join("") + `<div class="muted">Unticked dashboards keep showing v${linked[0].release}; you can update them later from the dashboard.</div></div>`;
  }
  $("#ds-rel-go").onclick = async () => {
    $("#ds-rel-go").disabled = true;
    const msg = $("#ds-rel-msg"), chosen = [...document.querySelectorAll(".ds-rel-upd:checked")].map((x) => x.value);
    try {
      const choice = (document.querySelector('input[name="ds-relpub"]:checked') || {}).value || "none";
      msg.textContent = choice === "none" ? "Creating the release…" : choice === "doi" ? "Creating the release, minting its DOI, publishing…" : "Creating the release and publishing…";
      const over = !!($("#ds-rel-override") && $("#ds-rel-override").checked);
      const rel = await api.createRelease(id, { notes: $("#ds-rel-notes").value, doi: choice === "doi", publish: choice === "none" ? null : choice === "doi" ? "github+metalens" : choice,
                                               allow_stale: over, override_gates: over });
      if ((rel.problems || []).length) alert(`Release v${rel.number} was created, but:\n${rel.problems.join("\n")}`);
      if (choice !== "none") OV = await api.datasetOverview(id);
      const done = [];
      for (const did of chosen) {
        msg.textContent = `Release v${rel.number} created. Updating dashboards…`;
        try { const d = await api.dashboard(did); await api.publishDashboard(did, { rev: d.rev, release: rel.number, source: "published" }); done.push(did); }
        catch (e) { alert(`The release was created, but a dashboard could not be updated: ${e.message}`); }
      }
      if (done.length === 1) { location.href = `/dashboard?id=${encodeURIComponent(done[0])}&view=published`; return; }   // go and look at it
      host.innerHTML = ""; await loadReleases(); loadDashboards();
    } catch (e) { msg.textContent = e.message; $("#ds-rel-go").disabled = false; }
  };
}

// ── vocabularies (Advanced): what exists, and whether the live data outgrew it ──────────────────
async function loadVocabularies() {
  const host = $("#ds-voclist"); if (!host) return;
  let r; try { r = await api.vocabularies(id); } catch { host.textContent = ""; return; }
  const list = r.vocabularies || [];
  host.innerHTML = list.length ? list.map((v) => `<div><code>${esc(v.column)}</code> · ${esc(v.unit)} · v${v.version} · ${esc(v.status)}${v.unresolved ? ` · <span class="lag">${v.unresolved} new value${v.unresolved === 1 ? "" : "s"} unresolved</span>` : ""} · <a href="/vocabulary?dataset=${esc(id)}&id=${esc(v.id)}">open</a></div>`).join("") : "No vocabulary yet.";
}

// ── cross-check against a companion dataset (claims ↔ tables): one verdict per row ─────────────
// Shown only for presets with a registered check; the companion is chosen under "Advanced".
async function loadCrosscheck() {
  const host = $("#ds-crosscheck"); if (!host) return;
  let r; try { r = await api.crosscheck(id); } catch { host.hidden = true; return; }
  if (!r.applies) { host.hidden = true; return; }
  host.hidden = false;
  const STATUS = { exact: "exact", mismatch: "mismatch", unlinked: "unlinked", no_estimate: "no estimate", figure: "figure" };
  const sm = r.summary || {};
  const order = { mismatch: 0, unlinked: 1, no_estimate: 2, exact: 3, figure: 4 };
  const rows = (r.rows || []).slice().sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9)).slice(0, 80);
  host.innerHTML = `<div class="ds-card-h">Cross-check${r.companion ? ` against <a href="/dataset?id=${esc(r.companion.id)}" style="margin-left:4px">${esc(r.companion.title || "companion dataset")}</a>` : ""}
      ${r.frozen ? `<span class="badge" title="as frozen in this release">release</span>` : ""}</div>
    <p class="muted" style="font-size:13px;margin:0 0 8px">${r.companion
      ? `Every table result a claim cites is looked up in the companion’s regression columns (transcribed cell by cell, independently) and the printed coefficient must agree.${r.companion.release != null ? ` Checked against its release v${r.companion.release}.` : " The companion has no release yet: checked against its live data."}`
      : `Claims can be checked row by row against a <b>${esc(companionNames(r))}</b> dataset of the same papers: each cited table result must reappear as a transcribed coefficient cell. No companion is set${OWNER && !ANON ? " — choose one under Advanced." : "."}`}</p>
    ${r.companion && r.summary ? `<div class="ds-sync${sm.mismatch ? " off" : ""}" style="font-size:13px;margin:0 0 8px"><b>${sm.exact || 0}</b> exact · <span${sm.mismatch ? ' class="lag"' : ""}><b>${sm.mismatch || 0}</b> mismatch</span> · <b>${sm.unlinked || 0}</b> unlinked · <b>${sm.no_estimate || 0}</b> without estimate · <b>${sm.figure || 0}</b> figures</div>
      ${rows.length ? `<table class="ds-cc"><thead><tr><th>Claim</th><th>Result</th><th>Exhibit</th><th>Estimate</th><th>Cells</th><th>Status</th></tr></thead><tbody>${rows.map((x) => `<tr class="cc-${esc(x.status)}"><td>${esc(x.claim_id || "")}</td><td>${esc(x.result_id || "")}</td><td>${esc([x.source_table, x.panel, x.column].filter(Boolean).join(" "))}</td><td>${x.point_estimate == null ? "—" : esc(String(x.point_estimate))}</td><td class="muted">${esc((x.table_coefficients || []).map(String).join(", "))}</td><td title="${esc(x.detail || "")}">${esc(STATUS[x.status] || x.status)}</td></tr>`).join("")}</tbody></table>${(r.rows || []).length > rows.length ? `<p class="muted" style="font-size:12px">first ${rows.length} of ${r.rows.length} rows; every row is in the analysis table as <code>_crosscheck</code></p>` : ""}` : ""}` : ""}
    ${OWNER && !ANON ? `<details class="ds-adv" style="margin-top:10px"><summary class="muted" style="font-size:13px;cursor:pointer">Advanced</summary>
      <div style="margin:8px 0 0;font-size:13px">Companion dataset (a <b>${esc(companionNames(r))}</b> dataset of yours over the same papers): <select id="ds-companion"><option value="">— none —</option></select> <button type="button" class="btn btn-ghost btn-sm" id="ds-companion-set">Set</button> <span class="muted" id="ds-companion-msg"></span></div></details>` : ""}`;
  const sel = $("#ds-companion");
  if (sel) {
    try {
      const want = r.companion_presets || (r.companion_preset ? [r.companion_preset] : []);
      const mine = ((await api.myDatasets()).datasets || []).filter((d) => d.id !== id && want.some((pid) => String(d.schema_id || "").startsWith(`${pid}@`)));
      sel.innerHTML = `<option value="">— none —</option>` + mine.map((d) => `<option value="${esc(d.id)}"${r.companion && r.companion.id === d.id ? " selected" : ""}>${esc(d.title || d.slug || d.id)}</option>`).join("");
    } catch { /* keep the empty select */ }
    $("#ds-companion-set").onclick = async () => {
      const msg = $("#ds-companion-msg"); msg.textContent = "saving…";
      try { await api.setCompanion(id, sel.value); msg.textContent = ""; loadCrosscheck(); loadReleases(); } catch (e) { msg.textContent = e.message; }
    };
  }
}

// "register-tables or econ-regression-tables": every preset a dataset of this one may be checked against
function companionNames(r) {
  const names = r.companion_presets || (r.companion_preset ? [r.companion_preset] : []);
  return names.length ? names.join(" or ") : "companion";
}

// ── the declared update process (meta.update): each step with its state ────────────────────────
async function loadUpdateCard() {
  const host = $("#ds-update"); if (!host) return;
  let r; try { r = await api.pagesList(id); } catch { return; }
  const steps = r.steps || [];
  if (!steps.length) return;
  host.hidden = false;
  const line = (st) => {
    if (st.type === "crosscheck") return `<div class="ds-dashrow">↔ Cross-check <span class="muted">· runs against the companion; see the card above</span></div>`;
    if (st.type === "vocabulary") {
      const state = st.state === "committed"
        ? `<span class="badge tier-human_verified">v${st.version}</span>${st.unresolved ? ` <span class="badge tier-sample_verified">${st.unresolved} new value${st.unresolved === 1 ? "" : "s"} unresolved</span>` : ""}`
        : `<span class="badge">not built yet</span>`;
      return `<div class="ds-dashrow">${stepIcon("vocabulary")} Vocabulary <b>${esc(st.column)}</b> ${state}
        ${OWNER && !ANON ? `<a class="muted" href="/vocabulary?dataset=${esc(id)}">open</a>` : ""}</div>`;
    }
    if (st.type === "pages") {
      const pages = st.pages || [];
      const chips = pages.map((p) => `<a href="/pages?dataset=${esc(id)}&id=${esc(p.id)}">${esc(p.key)}</a>
        <span class="badge ${p.status === "committed" ? "tier-human_verified" : ""}">${p.status === "committed" ? `v${p.version}` : "draft"}</span>${p.stale ? `<span class="badge tier-sample_verified" title="records were added or removed since this page was written">stale</span>` : ""}`).join(" · ");
      return `<div class="ds-dashrow">${stepIcon("pages")} ${esc(st.label || st.group + " pages")} <span class="muted">· keyed by ${esc(st.keyed_by)}</span>
        ${chips || `<span class="muted">none yet</span>`}
        ${OWNER && !ANON ? ` <a class="muted" href="/pages?dataset=${esc(id)}">open</a>` : ""}</div>`;
    }
    return "";
  };
  host.innerHTML = `<div class="ds-card-h">Update process
      ${OWNER && !ANON ? `<a class="btn btn-ghost btn-sm" href="/pages?dataset=${esc(id)}" style="margin-left:auto">Open pages</a>` : ""}</div>
    <p class="muted" style="font-size:13px;margin:0 0 8px">This dataset's preset declares what happens when the data grows.
    Every step produces a draft you review — vocabulary assignments as map / new / skip, pages as a change-by-change diff
    naming the evidence that triggered each edit. Nothing updates silently.</p>
    ${steps.map(line).join("")}`;
}

// ── the workflow: the process the dataset is built with, its steps' states, the current run ─────
// Every dataset has one — the declared workflow or its preset's implicit one-step workflow — so
// the panel replaces the Update card: per step a state chip (fresh · stale · missing · draft ·
// awaiting review · blocked), what a run would do, the review gate, and the run in progress.
let WF = null, WF_TIMER = null;
let WF_STEP = null;                                    // the step chosen in the diagram (its panel stays open across repaints)
const WF_DETAIL = {};                                  // step id → its detail (GET …/workflow/steps/{id}), refetched while a run is live
const WF_STATE = { fresh: ["tier-human_verified", "fresh"], stale: ["tier-sample_verified", "stale"], missing: ["", "not yet"],
                   draft: ["tier-sample_verified", "draft"], awaiting_review: ["tier-sample_verified", "awaiting review"],
                   blocked: ["", "blocked"], unsupported: ["", "not in this release"] };

let WF_SCROLLED = false;
async function loadWorkflowCard() {
  const host = $("#ds-update"); if (!host) return;
  let w; try { w = await api.datasetWorkflow(id); } catch { return OV.kind === "workflow" ? null : loadUpdateCard(); }
  if (!w || !(w.steps || []).length) return OV.kind === "workflow" ? null : loadUpdateCard();
  WF = w; host.hidden = false;
  if (w.member_of) renderMemberCard(host, w);
  else renderWorkflowCard(host, w);
  if ($("#ds-coderlist")) loadCoders();                  // the coders' tallies read the gates
  if (!WF_SCROLLED && location.hash === "#workflow") { WF_SCROLLED = true; host.scrollIntoView({ block: "start" }); }
  if (w.current_run && !/^(done|failed|cancelled)$/.test(w.current_run.status) && !w.current_run.status.startsWith("awaiting")) {
    clearTimeout(WF_TIMER);
    WF_TIMER = setTimeout(loadWorkflowCard, 8000);        // the run moves as papers land
  }
}

const PURPOSE_HELP = { audit: "a first look at a model step: how often a person agrees with it feeds the preset's stamp",
  routed: "the papers a rule sends on — the uncertain ones; never counted in the stamp",
  monitor: "a draw of each run's new papers that extends the stamp and holds nothing",
  calibrate: "two or more coders on the same units, so the coders' own agreement is known",
  adjudicate: "the units an earlier coders' review disagreed on, settled by a further verdict" };
// what a review wrote for the stamp when its gate closed: papers, agreement with its interval, the coders' own agreement
function stampText(v) {
  const pc = (x) => `${Math.round(100 * x)}%`;
  const ci = v.agreement_ci ? ` (${pc(v.agreement_ci[0])}–${pc(v.agreement_ci[1])})` : "";
  return `${v.n_papers} paper${v.n_papers === 1 ? "" : "s"} checked${v.agreement != null ? ` · ${pc(v.agreement)} agree${ci}` : ""}${v.human_agreement != null ? ` · coders agree ${pc(v.human_agreement)}` : ""}`;
}

function wfChip(state, title) {
  const [cls, label] = WF_STATE[state] || ["", state];
  return `<span class="badge ${cls}"${title ? ` title="${esc(title)}"` : ""}>${esc(label)}</span>`;
}

// How long, in words: an estimate is rounded, never a stopwatch.
function fmtDur(sec) {
  if (sec == null) return "";
  if (sec < 60) return "under a minute";
  const m = Math.round(sec / 60);
  if (m < 60) return `about ${m} min`;
  return `about ${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
}

// What the run is doing now: the step, what it waits for or works on, how far, and — when the
// server could measure it — roughly how long it still takes. A run that waits for its owner
// (uploads, a review, a key) says so, and for how long: nothing is computed meanwhile.
function nowLine(run) {
  const n = run && run.now; if (!n) return "";
  if (n.waiting_for_you) {
    const since = n.elapsed_s != null ? ` · for ${fmtDur(n.elapsed_s)}` : "";
    let what;
    if (n.phase === "waiting for uploads") {
      const got = (u) => !u.total ? "none uploaded yet" : u.pending ? `${u.done} of ${u.total} arrived` : `${u.done} uploaded`;
      what = `waiting for your uploads${(n.uploads || []).map((u) => ` · ${esc(u.label)}: ${got(u)}`).join("")}`;
    } else if (n.phase === "waiting for review") what = `waiting for your review · ${esc(n.label || n.step)}${n.total != null ? ` · ${n.done || 0} of ${n.total} checked` : ""}`;
    else what = `waiting for your API key · ${esc(n.label || n.step)}`;
    const todo = n.phase === "waiting for uploads"
      ? ((n.uploads || []).some((u) => u.kind === "pass") ? "Upload the planned PDFs from the Add papers page; each paper runs its passes as it arrives, and the run goes on once every paper is in (or you close the uploads)."
         : "Upload each side's files from the Import page; the run goes on by itself once every side is in.")
      : n.phase === "waiting for review" ? "Give the verdicts, then resume the run." : "Give a key; it is used once and never stored.";
    return `<span class="wf-now"><b>Now:</b> ${what}${since}</span><div class="muted wf-nowtodo">Nothing is computed while the run waits. ${todo}</div>`;
  }
  let counts = "";
  if (n.total != null) {
    if (n.phase === "waiting for uploads") counts = ` · ${n.done} of ${n.total} arrived`;
    else if (n.phase === "waiting for review") counts = ` · ${n.done || 0} of ${n.total} checked`;
    else if (n.kind === "derive") counts = ` · ${n.total} model call${n.total === 1 ? "" : "s"}`;
    else counts = ` · ${n.done} of ${n.total} paper${n.total === 1 ? "" : "s"}`;
  }
  const eta = n.eta_s != null ? ` · ${fmtDur(n.eta_s)} left <span class="muted" title="${n.basis === "this run" ? "measured from the papers of this run that have landed" : "measured from the last finished steps of this kind on this server"}">(${n.basis === "this run" ? "at this run's pace" : "from earlier runs"})</span>` : "";
  return `<span class="wf-now"><b>Now:</b> ${esc(n.label || n.step)} · ${esc(n.phase || "")}${counts}${eta}</span>`;
}

// A linked dataset: the workflow runs on its workflow dataset, so this page only points there.
function renderMemberCard(host, w) {
  const m = w.member_of, run = w.current_run, wf = w.workflow;
  const live = run && !/^(done|failed|cancelled)$/.test(run.status);
  host.innerHTML = `<div class="ds-card-h">Workflow <span class="muted" style="font-weight:400">· ${esc(wf.title || wf.id)} v${esc(String(wf.version || 1))}</span>
      <a class="btn btn-ghost btn-sm" style="margin-left:auto" href="/dataset?id=${esc(m.id)}#workflow">Open the workflow</a></div>
    <p style="font-size:13px;margin:0">This dataset is the <b>${esc(m.label || m.role || "")}</b> side of the project <a href="/project?id=${esc(m.id)}">${esc(m.title || "")}</a>. Runs, the review tasks and the release happen there.</p>
    ${live ? `<p style="font-size:13px;margin:6px 0 0">${nowLine(run) || esc(run.status)} · <a href="/dataset?id=${esc(m.id)}#workflow">follow the run →</a></p>` : ""}`;
  const pill = $("#ds-wfpill");
  if (pill) pill.innerHTML = ` · <a href="/project?id=${esc(m.id)}" title="the project this dataset belongs to">${esc(m.label || m.role || "")} side of ${esc(m.title || "a project")}</a>`;
}

// Join a workflow: over several presets this dataset becomes one side of a new workflow dataset
// (opened next, to link the other sides); over one preset the workflow runs on this dataset.
async function joinWorkflow(a, btn) {
  if (btn) btn.disabled = true;
  try {
    if (a.role) {
      const wd = await api.createWorkflowDataset({ workflow: a.id, datasets: { [a.role]: id } });
      location.href = `/dataset?id=${encodeURIComponent(wd.id)}`;
      return;
    }
    await api.setWorkflow(id, a.id);
    location.href = `/dataset?id=${encodeURIComponent(id)}#workflow`;
  } catch (e) { alert(`Could not add this dataset to the workflow: ${e.message}`); if (btn) btn.disabled = false; }
}

// After an import: nothing opened by itself; this card offers the two next steps.
async function renderNext() {
  const host = $("#ds-next"); if (!host || IMPORTED == null || !OWNER) return;
  let w = null; try { w = await api.datasetWorkflow(id); } catch { /* the card still offers the review */ }
  const avail = (w && w.available) || [];
  const roleLabel = (a, r) => ((a.roles || []).find((x) => x.role === r) || {}).label || r;
  const already = w && w.member_of ? `This dataset is already the ${esc(w.member_of.label || w.member_of.role)} side of <a href="/dataset?id=${esc(w.member_of.id)}">${esc(w.member_of.title)}</a>.`
    : w && w.workflow && !w.workflow.implicit ? `This dataset already runs the workflow ${esc(w.workflow.title || w.workflow.id)}: see the Workflow card below.` : "";
  const n = +IMPORTED;
  host.innerHTML = `<div class="ds-card ds-next"><div class="ds-card-h">${n ? `${n} paper${n === 1 ? "" : "s"} imported` : "Import finished"} <span class="muted" style="font-weight:400">· what next?</span>
      <button type="button" class="btn btn-ghost btn-sm" id="ds-next-x" style="margin-left:auto" title="hide this">✕</button></div>
    <div class="ds-next-opts">
      <a class="ds-next-opt" href="/workspace?dataset=${esc(id)}"><b>Review the data</b><span class="muted">Check each paper's values against the PDF, correct them, mark them verified.</span></a>
      <div class="ds-next-opt"><b>Add to a workflow</b>
        ${already ? `<span class="muted">${already}</span>`
          : avail.length ? `<span class="muted">A workflow adds checks, a review and releases, and can link this dataset to datasets of other presets over the same papers.</span>
              ${avail.map((a, i) => `<div class="ds-next-wf"><button type="button" class="btn btn-ghost btn-sm" data-join="${i}">Add to ${esc(a.title || a.id)}</button>
                <span class="muted">${a.role ? `as its ${esc(roleLabel(a, a.role))} side; you link ${(a.roles || []).filter((r) => r.role !== a.role).map((r) => esc(r.label || r.role)).join(", ") || "the other sides"} next` : "it runs on this dataset"}</span></div>`).join("")}`
          : `<span class="muted">No workflow uses this dataset's preset yet. <a href="/methods">See the methods</a>.</span>`}
      </div></div></div>`;
  $("#ds-next-x").onclick = () => { host.innerHTML = ""; const u = new URL(location.href); u.searchParams.delete("imported"); history.replaceState(null, "", u); };
  host.querySelectorAll("[data-join]").forEach((b) => (b.onclick = () => joinWorkflow(avail[+b.dataset.join], b)));
}

// Fill a role of a workflow dataset: link one of my datasets under that role's preset, or make an empty one.
// A role of the group is filled one of three ways: a dataset the owner already has under the
// role's preset is linked; or a new dataset is made for the role and filled on the Import page
// (the pipeline's JSON + PDF files) or on the extract page (the preset's model call per paper —
// not for an import-only preset, which has no prompt). `source` is the role's extract step's.
async function openLinkForm(role, form, groupOf, done, source) {
  let g; try { g = await api.datasetGroup(groupOf); } catch (e) { alert(e.message); return; }
  const r = (g.roles || []).find((x) => x.role === role) || { candidates: [] };
  const cands = r.candidates || [];
  form.hidden = false;
  form.innerHTML = `<div class="ds-relform lf" style="margin-top:6px"><b>${esc(r.label || role)}</b> <span class="muted">· preset <code>${esc(r.preset || "")}</code></span>
    <div class="lf-opt"><b>Link a dataset you have</b> ${cands.length
      ? `<select data-lf="pick">${cands.map((c) => `<option value="${esc(c.id)}">${esc(c.title)}</option>`).join("")}</select> <button type="button" class="btn btn-ghost btn-sm" data-lf="link">Link</button>`
      : `<span class="muted">— none under this preset yet</span>`}</div>
    <div class="lf-opt"><b>Import extraction files</b> <span class="muted">— a new dataset for this role, filled from JSON + PDF files on the Import page</span> <button type="button" class="btn btn-ghost btn-sm" data-lf="import">Import…</button></div>
    ${source === "supplied" ? "" : `<div class="lf-opt"><b>Extract from PDFs</b> <span class="muted">— a new dataset for this role, filled by the preset's model call per paper</span> <button type="button" class="btn btn-ghost btn-sm" data-lf="extract">Extract…</button></div>`}
    <div class="lf-opt"><input data-lf="title" placeholder="name of the new dataset (optional)" style="min-width:260px"/></div></div>`;
  const title = () => form.querySelector("[data-lf=title]").value.trim() || null;
  const make = async () => {
    const g2 = await api.linkGroupRole(groupOf, { role, create: true, title: title() });
    return ((g2.roles || {})[role] || {}).dataset_id;
  };
  const lk = form.querySelector("[data-lf=link]");
  if (lk) lk.onclick = async () => {
    try { await api.linkGroupRole(groupOf, { role, dataset_id: form.querySelector("[data-lf=pick]").value }); } catch (e) { alert(e.message); return; }
    done();
  };
  form.querySelector("[data-lf=import]").onclick = async () => {
    let nid; try { nid = await make(); } catch (e) { alert(e.message); return; }
    location.href = `/import?dataset=${encodeURIComponent(nid)}&back=${encodeURIComponent(groupOf)}`;
  };
  const ex = form.querySelector("[data-lf=extract]");
  if (ex) ex.onclick = async () => {
    let nid; try { nid = await make(); } catch (e) { alert(e.message); return; }
    location.href = `/extract?dataset=${encodeURIComponent(nid)}`;
  };
}

// Papers with their results made outside Metalens: each PDF with a JSON file of the same name
// ({pages?, title?, doi?, abstract?, journal?, year?, authors?, peer_reviewed?, outputs: {step: output},
// prompt_sha256?: {step: sha}, stability?: {step: record}, runs?: [{step, pass_index, output, prompt_sha256?}]}).
// One run is started for them; each PDF is staged without running its passes, then its outputs
// are supplied in the workflow's order — the chain assembles, checks and routes the paper as it
// would after live passes (the seeder's path, from the browser).
async function sha256Hex(buf) {
  const h = await crypto.subtle.digest("SHA-256", buf);
  return Array.from(new Uint8Array(h)).map((b) => b.toString(16).padStart(2, "0")).join("");
}
async function uploadWithResults(files, w) {
  // the progress, one line per paper (what the Add papers page shows per file): staging, each
  // output supplied, done — or the error, the other papers going on
  const rows = {}; let tail = "";
  const paint = () => {                                      // the box is re-made with the card, so it is looked up each time
    const box = $("#wf-upmsg"); if (!box) return;
    box.hidden = false;
    box.innerHTML = `<div class="wf-upprog">${Object.values(rows).map((r) => `<div class="wf-upline ${r.state}"><span class="wf-upname">${esc(r.name)}</span> <span class="wf-upstate">${r.state === "done" ? "✓ " : r.state === "failed" ? "✗ " : `<span class="spin"></span> `}${esc(r.text)}</span></div>`).join("")}${tail ? `<div class="muted">${esc(tail)}</div>` : ""}</div>`;
  };
  const say = (stem, state, text) => { rows[stem] = { name: rows[stem] ? rows[stem].name : stem, state, text }; paint(); };
  const pdfs = {}, jsons = {};
  for (const f of files) {
    const m = f.name.match(/^(.*)\.(pdf|json)$/i);
    if (m) (m[2].toLowerCase() === "pdf" ? pdfs : jsons)[m[1]] = f;
  }
  const stems = Object.keys(pdfs).filter((s) => jsons[s]).sort();
  if (!stems.length) { alert("Pick each paper's PDF together with its results file of the same name (<name>.pdf and <name>.json)."); return; }
  const bundles = {};
  for (const s of stems) {
    try { bundles[s] = JSON.parse(await jsons[s].text()); } catch (e) { alert(`${jsons[s].name} is not JSON: ${e.message}`); return; }
    if (!bundles[s] || typeof bundles[s].outputs !== "object") { alert(`${jsons[s].name} has no "outputs" object (one pass output per step).`); return; }
  }
  const passIds = (w.steps || []).filter((s) => s.kind === "pass").map((s) => s.id);
  const shas = {};
  for (const s of stems) { rows[s] = { name: pdfs[s].name, state: "pending", text: "waiting" }; shas[s] = await sha256Hex(await pdfs[s].arrayBuffer()); }
  tail = `starting a run for ${stems.length} paper${stems.length === 1 ? "" : "s"}…`; paint();
  const run = await api.workflowStart(id, { new_pdfs: stems.map((s) => ({ sha256: shas[s], filename: pdfs[s].name })), use_credits: false });
  tail = ""; paint();
  let n = 0, bad = 0;
  for (const s of stems) {
    const b = bundles[s];
    const supplies = [...(b.runs || []).filter((r) => r && r.step && r.output), ...passIds.filter((st) => b.outputs[st]).map((st) => ({ step: st, primary: true }))];
    let k = 0;
    try {
      say(s, "running", "staging the PDF and its page text…");
      const fd = new FormData();
      fd.append("pdf", pdfs[s]); fd.append("dispatch", "false");
      if (Array.isArray(b.pages) && b.pages.every((p) => typeof p === "string")) fd.append("pages", JSON.stringify(b.pages));
      for (const key of ["title", "doi", "abstract", "journal", "peer_reviewed"]) if (b[key]) fd.append(key, String(b[key]));
      if (b.year) fd.append("year", String(b.year));
      if (Array.isArray(b.authors)) fd.append("authors", JSON.stringify(b.authors));
      await api.workflowPaper(run.id, fd);
      for (const r of supplies) {
        k += 1;
        say(s, "running", `output ${k} of ${supplies.length}: ${r.step}${r.primary ? "" : ` (reading ${(r.pass_index || 0) + 1})`}…${k === supplies.length ? " then the chain takes the paper over" : ""}`);
        if (r.primary) await api.workflowSupply(run.id, r.step, shas[s], { output: b.outputs[r.step], role: "primary", pass_index: 0, prompt_sha256: (b.prompt_sha256 || {})[r.step] || null, stability: (b.stability || {})[r.step] || null });
        else await api.workflowSupply(run.id, r.step, shas[s], { output: r.output, role: "run", pass_index: r.pass_index || 1, prompt_sha256: r.prompt_sha256 || null, stability: r.stability || null });
      }
      say(s, "done", `${supplies.length} outputs supplied`);
      n += 1;
    } catch (e) {
      bad += 1;
      say(s, "failed", `${k ? `after output ${k} of ${supplies.length}: ` : ""}${e.message}`);
    }
  }
  tail = bad ? `${n} of ${stems.length} papers uploaded; ${bad} failed — the run goes on with the papers that landed (retry the others from the run's panel).` : `${n} paper${n === 1 ? "" : "s"} uploaded with their results; the chain assembles, checks and routes them now — the run below shows each paper as it lands.`;
  paint();
  await loadWorkflowCard();
  paint();                                                   // the card was re-made: the summary stays in view
}

function renderWorkflowCard(host, w) {
  const wf = w.workflow, run = w.current_run, mine = OWNER && !ANON;
  const live = run && !/^(done|failed|cancelled)$/.test(run.status);
  const cur = live ? ((run.now && run.now.step) || run.current_step) : null;     // the step the run is on
  const stepDs = (sid) => ((w.steps || []).find((x) => x.id === sid) || {}).dataset_id || id;   // a derive step's drafts live with the dataset it reads
  const dsTitle = (did) => ((((w.group || {}).roles || []).find((r) => r.dataset && r.dataset.dataset_id === did) || {}).dataset || {}).title;
  const ex = (w.steps || []).find((s) => s.kind === "extract" || s.kind === "agent") || {};
  const supplied = ex.source === "supplied";
  // every supplied step whose documents enter a dataset (one per role in a group): an upload button each, all completed together
  const suppliedSteps = (w.steps || []).filter((s) => (s.kind === "extract" || s.kind === "agent") && s.source === "supplied" && !s.pipeline_of);
  const unlinked = !!(w.group && (w.group.roles || []).some((r) => !r.dataset));         // a role without a dataset yet
  // a review that waits for the owner, after the checks: the primary thing to do
  const waitingGate = (w.steps || []).find((s) => s.gate && s.gate.pending && s.gate.run_id && !s.gate.draft);
  const reviewNow = waitingGate ? `<a class="btn btn-primary btn-sm" href="/workspace?queue=${esc(waitingGate.gate.run_id)}:${esc(waitingGate.id)}" title="${esc(`${waitingGate.label || waitingGate.id}: ${waitingGate.gate.pending} of ${waitingGate.gate.total} still to check`)}">Review now · ${waitingGate.gate.pending}</a>` : "";
  const ready = !unlinked && suppliedSteps.length > 0 && suppliedSteps.every((s) => s.state === "fresh" || s.state === "stale");   // every side has papers
  const hasPass = (w.steps || []).some((s) => s.kind === "pass");                     // a chain: papers come in with their passes run, or with results supplied
  const line = (st) => {
    const because = (st.because || []).join("; ");
    let what = "";
    if (st.kind === "extract" || st.kind === "agent") {
      what = `${st.role ? `<span class="badge" title="the group's dataset of this role">${esc(st.role)}${st.dataset_id && st.dataset_id !== id ? ` · <a href="/dataset?id=${esc(st.dataset_id)}">${esc(dsTitle(st.dataset_id) || "other dataset")}</a>` : st.dataset_id ? " · this dataset" : ""}</span> ` : ""}${esc(st.source === "supplied" ? "uploaded" : "extracted by a model call per paper")} · <code>${esc(st.preset || "")}</code>`;
      if (st.work && (st.work.wait_for || st.work.extract || st.work.attach)) what += ` · ${st.work.wait_for || st.work.extract || st.work.attach} new`;
    } else if (st.kind === "check") what = `deterministic · <code>${esc(st.check || "")}</code>${st.findings && st.findings.findings != null ? ` · ${st.findings.n_checked} checked, ${st.findings.findings} finding${st.findings.findings === 1 ? "" : "s"}${st.findings.findings && mine ? ` · <a href="/workspace?dataset=${esc(id)}&triage=checks${st.findings.first_document ? `&doc=${esc(st.findings.first_document)}` : ""}">open</a>` : ""}` : ""}`;
    else if (st.kind === "vocabulary") what = `vocabulary <b>${esc(st.column || "")}</b>${st.version ? ` · v${st.version}` : ""}${mine ? ` · <a class="muted" href="/vocabulary?dataset=${esc(id)}">open</a>` : ""}`;
    else if (st.kind === "pages") what = `${esc(st.label || st.group + " pages")} · ${(st.pages || []).map((p) => `<a href="/pages?dataset=${esc(id)}&id=${esc(p.id)}">${esc(p.key)}</a> <span class="badge ${p.status === "committed" ? "tier-human_verified" : ""}">${p.status === "committed" ? `v${p.version}` : "draft"}</span>${p.stale ? `<span class="badge tier-sample_verified">stale</span>` : ""}`).join(" · ") || `<span class="muted">none yet</span>`}${mine ? ` <a class="muted" href="/pages?dataset=${esc(id)}">open</a>` : ""}`;
    else if (st.kind === "derive") what = `over <code>${esc(st.over || "")}</code>${st.version ? ` · v${st.version} (${st.committed_rows || 0} row${st.committed_rows === 1 ? "" : "s"})` : ""}${st.n_calls ? ` · ${st.n_calls} model call${st.n_calls === 1 ? "" : "s"}` : ""}${mine ? ` · <a class="muted" href="/derived?dataset=${esc(st.dataset_id || id)}&step=${esc(st.id)}${st.draft_id ? `&id=${esc(st.draft_id)}` : st.derived_id ? `&id=${esc(st.derived_id)}` : ""}">${st.draft_id ? "review the draft" : "open"}</a>` : ""}`;
    else if (st.kind === "crosscheck") what = `against the companion dataset · see the card above${st.findings && st.findings.findings != null ? ` · ${st.findings.findings} finding${st.findings.findings === 1 ? "" : "s"}${st.findings.findings && mine ? ` · <a href="/workspace?dataset=${esc(id)}&triage=checks${st.findings.first_document ? `&doc=${esc(st.findings.first_document)}` : ""}">open</a>` : ""}` : ""}`;
    else if (st.kind === "review") what = (st.over || []).length > 1 ? `both sides of each paper: ${st.over.join(" → ")}` : st.draft_of ? `the draft of <code>${esc(st.draft_of)}</code>, committed by the owner` : `over <code>${esc((st.over || [])[0] || "")}</code>`;
    else if (st.kind === "release") what = st.release ? `latest v${st.release.number}` : `none yet`;
    else if (st.kind === "pass") {
      const l = st.last, fails = (l && l.failed || []).length, codes = l && l.findings_by_code ? Object.entries(l.findings_by_code) : [];
      what = `registered code <code>${esc(String(st.pass || "").split("@")[0])}</code>${(st.k || 1) > 1 ? ` · ${st.k} runs per paper` : ""}`
        + (l ? ` · last run: ${l.n_papers || 0} paper${l.n_papers === 1 ? "" : "s"}${l.reused ? `, ${l.reused} reused` : ""}${fails ? `, ${fails} failed` : ""}, ${l.n_calls || 0} call${l.n_calls === 1 ? "" : "s"}${codes.length ? ` · findings: ${codes.map(([c, n]) => `${esc(c)} ${n}`).join(", ")}` : ""}` : "")
        + (st.work && st.work.extract ? ` · ${st.work.extract} new` : "")
        + (st.last_run && mine ? ` · <a class="muted" href="/api/workflow-runs/${esc(st.last_run)}/passes/${esc(st.id)}" title="the outputs per paper (JSON)">outputs</a>` : "");
    } else if (st.kind === "compute") {
      what = `registered code <code>${esc(st.fn || "")}</code> · ${st.preset ? `one document per paper${st.role ? ` into <span class="badge" title="the group's dataset of this role">${esc(st.role)}</span>` : ""}` : `edits <code>${esc(st.edits || "")}</code> (${(st.writes || []).join(", ")})`}`
        + (st.work && st.work.extract ? ` · ${st.work.extract} new` : "");
    }
    const rv = st.review && st.review.mode !== "none" ? st.review : null;
    const rvWhat = !rv ? "" : rv.unit === "row" ? (rv.mode === "sample" ? `${rv.per_paper || 1} row${(rv.per_paper || 1) === 1 ? "" : "s"} of <code>${esc(rv.table || "")}</code> per paper` : `every row of <code>${esc(rv.table || "")}</code>${rv.where ? " that meets the filter" : ""}`)
      : rv.mode === "sample" ? `a sample of ${rv.n != null ? `${rv.n} ${rv.unit === "paper" ? "papers" : "records"}` : `${Math.round((rv.share || 0) * 100)}%`}${(rv.stratify || []).length ? ` by ${rv.stratify.join(", ")}` : ""}` : st.draft_of ? "the whole draft" : `every ${rv.unit === "paper" ? "paper" : "record"}${rv.where ? " that meets the filter" : ""}`;
    const review = rv ? ` <span class="muted">· ${rvWhat}${rv.template ? ` · template <code>${esc(rv.template)}</code>` : ""}${rv.coders ? `, ${rv.coders} coder${rv.coders === 1 ? "" : "s"} per paper` : ""}${rv.blocks === "next" ? ", holds the run" : rv.blocks === "none" ? ", holds nothing" : ""}</span>` : "";
    const purpose = st.purpose ? ` <span class="badge wf-purpose" title="${esc(PURPOSE_HELP[st.purpose] || "")}">${esc(st.purpose)}</span>` : "";
    const stamp = st.validation ? ` <span class="muted wf-stamp" title="the record this review wrote for the stamp when its gate last closed${st.validation.model ? ` · model ${esc(st.validation.model)}` : ""}">· ${stampText(st.validation)}</span>` : "";
    const gate = st.gate && st.gate.draft ? (st.gate.pending ? ` <span class="muted">· the draft awaits its commit</span>${mine ? ` <a href="/derived?dataset=${esc(st.dataset_id || id)}&step=${esc(st.gate.draft.step || st.draft_of || st.id)}&id=${esc(st.gate.draft.id)}&run=${esc(st.gate.run_id)}">review →</a>` : ""}` : "")
      : st.gate && st.gate.total ? ` <span class="muted">· ${st.gate.checked} of ${st.gate.total} checked${st.gate.mode === "sample" ? " (drawn at random)" : ""}${st.gate.disagreed ? `, ${st.gate.disagreed} disagreed` : ""}</span>${mine && st.gate.pending && !st.gate.coders ? ` <a href="/workspace?queue=${esc(st.gate.run_id)}:${esc(st.id)}">review ${st.gate.pending} →</a>` : ""}` : "";
    // a gate reviewed by coders: who has how much left (the owner may open one coder's queue); a coder sees their own share
    const coders = st.gate && st.gate.coders
      ? (st.gate.needs_coders ? ` <span class="muted">· waits for ${st.gate.needs_coders} coders per paper (${st.gate.n_coders || 0} added${mine ? ", see Coders below" : ""})</span>`
        : ` <span class="muted">· by coder: ${(st.gate.by_coder || []).map((b) => mine ? `<a href="/workspace?queue=${esc(st.gate.run_id)}:${esc(st.id)}&coder=${esc(b.user_id)}" title="this coder's queue, read-only">${esc(b.label)}</a> ${b.checked}/${b.total}` : `${esc(b.label)} ${b.checked}/${b.total}`).join(", ")}</span>`)
        + (mine ? plantsLine(st.gate.plants) : "")
      : "";
    const me = w.viewer_coder, mineGate = me && st.gate && st.gate.coders ? (st.gate.by_coder || []).find((b) => b.user_id === me.user_id) : null;
    const codeNow = mineGate && mineGate.pending ? ` <a href="/workspace?queue=${esc(st.gate.run_id)}:${esc(st.id)}"><b>code your ${mineGate.pending} →</b></a>` : "";
    const now = st.id === cur ? ` <span class="badge wf-nowchip" title="the step the run is on">${(run.now || {}).waiting_for_you ? "waiting for you" : `<span class="spin"></span> running`}</span>` : "";
    return `<div class="ds-dashrow wf-row${st.id === cur ? " wf-current" : ""}"><span class="wf-kind">${stepIcon(st.kind, st.kind)}</span> <b>${esc(st.label || st.id)}</b>${purpose}${now} ${wfChip(st.state, because)} <span class="muted wf-what">${what}</span>${review}${stamp}${gate}${coders}${codeNow}${because && st.state !== "fresh" ? ` <span class="muted wf-why">— ${esc(because)}</span>` : ""}</div>`;
  };
  const runLine = run ? (() => {
    const pr = run.progress || {}, pp = pr.papers || {};
    const passWait = run.status === "running" && run.now && run.now.phase === "waiting for uploads" && (run.now.uploads || []).some((u) => u.kind === "pass");
    const waiting = run.status === "running" && (supplied || passWait);
    const uploads = passWait ? `<a class="btn btn-ghost btn-sm" href="/extract?dataset=${esc(id)}&workflow=1&run=${esc(run.id)}" title="the papers planned for this run: each runs its passes as it arrives">Upload the papers</a>`
      : waiting ? suppliedSteps.map((s) => `<a class="btn btn-ghost btn-sm" href="/import?dataset=${esc(s.dataset_id || id)}&run=${esc(run.id)}&step=${esc(s.id)}&back=${esc(id)}">Upload the ${esc(s.role ? s.role + " " : "")}files</a>`).join(" ") : "";
    const st = run.status.startsWith("awaiting_review:") ? `awaiting review of ${run.status.split(":")[1]}` : run.status.startsWith("needs_key:") ? `${run.status.split(":")[1]} needs an API key`
      : live && run.now && run.now.waiting_for_you ? "waiting for you" : run.status;
    const draftStep = run.status.startsWith("awaiting_review:") ? (run.steps || []).find((x) => x.step_id === run.status.split(":")[1] && x.review && x.review.draft) : null;
    // the fallback for what the Import page does by itself: nothing to upload, or a side that will get no files
    const ups = ((run.now || {}).uploads || []).filter((u) => !u.pending);
    const goOn = waiting && ups.some((u) => u.total) && ups.some((u) => !u.total)
      ? `<button class="btn btn-ghost btn-sm" id="wf-complete" title="the sides still waiting get no files: the run goes on with what arrived">Go on without the missing files</button>` : "";
    return `<div class="ds-dashrow wf-run"><b>Run</b> <span class="badge tier-sample_verified">${esc(st)}</span> <span class="muted">· started ${esc((run.created_at || "").slice(0, 16).replace("T", " "))} · ${pp.total ? `papers ${pp.done || 0} of ${pp.total}` : "no papers yet"}${run.credits && run.credits.planned ? ` · ${run.credits.planned} credit${run.credits.planned === 1 ? "" : "s"}${run.credits.refunded ? `, ${run.credits.refunded} given back` : ""}` : ""}${run.error ? ` · ${esc(run.error)}` : ""}</span>
      ${live && run.now ? `<div class="wf-nowline">${nowLine(run)}</div>` : ""}
      ${mine ? `<div class="wf-actions">
        ${waiting ? `${uploads} ${goOn}` : ""}
        ${run.status.startsWith("awaiting_review:") ? `<a class="btn btn-ghost btn-sm" href="${draftStep ? `/derived?dataset=${esc(stepDs(draftStep.review.draft.step || draftStep.step_id))}&step=${esc(draftStep.review.draft.step || draftStep.step_id)}&id=${esc(draftStep.review.draft.id)}&run=${esc(run.id)}` : `/workspace?queue=${esc(run.id)}:${esc(run.status.split(":")[1])}`}">Review</a><button class="btn btn-ghost btn-sm" id="wf-resume">Resume run</button>` : ""}
        ${run.status.startsWith("needs_key:") ? `<a class="btn btn-ghost btn-sm" href="/derived?dataset=${esc(stepDs(run.status.split(":")[1]))}&step=${esc(run.status.split(":")[1])}&run=${esc(run.id)}" title="the step makes model calls on your own key, which is used once and never stored">Give a key and go on</a>` : ""}
        ${!/^(done|failed|cancelled)$/.test(run.status) ? `<button class="btn btn-ghost btn-sm" id="wf-cancel">Cancel run</button>` : ""}
      </div>` : ""}</div>`;
  })() : "";
  const picker = mine && wf.implicit && (w.available || []).length
    ? `<div class="ds-dashrow muted" style="font-size:12.5px">Add to a workflow: <select id="wf-pick"><option value="">— the preset's own process —</option>${w.available.map((a, i) => `<option value="${i}">${esc(a.title || a.id)}${a.role ? ` (as its ${esc(((a.roles || []).find((r) => r.role === a.role) || {}).label || a.role)} side)` : ""}</option>`).join("")}</select> <button class="btn btn-ghost btn-sm" id="wf-set">Add</button></div>` : "";
  const problems = (wf.problems || []).length ? `<div class="ds-relwarn" style="font-size:12.5px">${wf.problems.map((p) => `<div>${esc(p)}</div>`).join("")}</div>` : "";
  const group = w.group && w.kind !== "workflow" ? `<div class="ds-dashrow wf-group" style="font-size:12.5px"><b>Linked datasets</b> ${w.group.roles.map((r) => r.dataset
      ? `<span class="badge tier-human_verified">${esc(r.role)}</span> ${r.dataset.dataset_id === id ? "this dataset" : `<a href="/dataset?id=${esc(r.dataset.dataset_id)}">${esc(r.dataset.title || r.role)}</a>`}`
      : `<span class="badge">${esc(r.role)}</span> <span class="muted">not linked</span>${mine ? ` <button class="btn btn-ghost btn-sm" data-link-role="${esc(r.role)}">link or create…</button>` : ""}`).join(" · ")}
      <span class="muted">· one run and one release cover them all</span><div id="wf-link-form" hidden></div></div>` : "";
  host.innerHTML = `<div class="ds-card-h">Workflow <span class="muted" style="font-weight:400">· ${esc(wf.title || wf.id)}${wf.implicit ? " (the preset's own process)" : ` v${wf.version} · <code>${esc(wf.contract)}</code>`}</span>
      ${mine && (!run || /^(done|failed|cancelled)$/.test(run.status)) ? `<span style="margin-left:auto;display:flex;gap:6px;align-items:center">${reviewNow}${supplied
        ? (unlinked ? `<span class="muted" style="font-size:12.5px">link or make a dataset for each side first</span>`
          : `${ready ? `<button class="btn btn-primary btn-sm" id="wf-checks" title="run the checks and the review over the papers already in the datasets">Run the checks</button>` : `<span class="muted" style="font-size:12.5px">import or extract papers into the datasets first</span>`}
             <button class="btn btn-ghost btn-sm" id="wf-start" title="a run that takes new papers' files uploaded into it, side by side">Start a run with uploads</button>`)
        : `<a class="btn btn-ghost btn-sm" href="/extract?dataset=${esc(id)}&workflow=1" title="${hasPass ? "upload PDFs and run the workflow's passes on them (your model key; the run is planned first)" : "stage new PDFs; the run is planned (calls, credits) before it starts"}">${hasPass ? "Add papers and run the passes" : "Add papers"}</a>
           ${hasPass ? `<button class="btn btn-ghost btn-sm" id="wf-upres" title="upload each PDF with a results file of the same name (<name>.json: the pass outputs made outside Metalens); no model call">Upload papers with results</button><input type="file" id="wf-upres-files" multiple accept=".pdf,.json,application/pdf,application/json" hidden>` : ""}
           <button class="btn btn-ghost btn-sm" id="wf-start" title="run the checks and the update steps over the papers already here">Update</button>`}</span>` : ""}</div>
    <p class="muted" style="font-size:13px;margin:0 0 8px">Each time papers are added, these steps run in this order. The release waits until every review below is done.</p>
    <div class="wf-flow">${flowSvg(w.steps, { current: cur, selected: WF_STEP, width: flowWidth(host) })}</div>
    <div id="wf-step" class="wf-step">${WF_STEP && (w.steps || []).some((s) => s.id === WF_STEP) ? "" : `<p class="muted wf-step-hint">Click a step in the diagram to see how it is set up and which papers it has run on.</p>`}</div>
    <div id="wf-upmsg" hidden></div>
    ${problems}${picker}${group}
    ${runLine}`;
  // the diagram's boxes: a click (or Enter) opens the step's panel under it; the same step again closes it
  const openStep = (sid) => {
    WF_STEP = WF_STEP === sid ? null : sid;
    host.querySelectorAll(".flow .flow-box").forEach((r) => r.classList.remove("flow-selected"));
    const node = WF_STEP && host.querySelector(`.flow [data-step="${CSS.escape(WF_STEP)}"] .flow-box`);
    if (node) node.classList.add("flow-selected");
    renderStepPanel($("#wf-step"), w, WF_STEP, line, live);
  };
  host.querySelectorAll(".flow [data-step]").forEach((g) => {
    g.addEventListener("click", () => openStep(g.dataset.step));
    g.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openStep(g.dataset.step); } });
  });
  if (WF_STEP && (w.steps || []).some((s) => s.id === WF_STEP)) renderStepPanel($("#wf-step"), w, WF_STEP, line, live);
  const upres = $("#wf-upres"), upfiles = $("#wf-upres-files");
  if (upres && upfiles) {
    upres.onclick = () => upfiles.click();
    upfiles.onchange = () => uploadWithResults(Array.from(upfiles.files || []), w).catch((e) => alert(`Upload failed: ${e.message}`));
  }
  const start = $("#wf-start");
  if (start) start.onclick = async () => {
    start.disabled = true;
    try { await api.workflowStart(id, {}); await loadWorkflowCard(); }
    catch (e) { alert(`Could not start the run: ${e.message}`); start.disabled = false; }
  };
  // the checks over what the datasets hold: a run whose supplied steps take nothing new
  const checks = $("#wf-checks");
  if (checks) checks.onclick = async () => {
    checks.disabled = true; checks.textContent = "Working…";
    try {
      const r = await api.workflowStart(id, {});
      for (const s of suppliedSteps.length ? suppliedSteps : [ex]) await api.workflowComplete(r.id, s.id || "extract");
      await loadWorkflowCard();
    } catch (e) { alert(`Could not run the checks: ${e.message}`); loadWorkflowCard(); }
  };
  const cancel = $("#wf-cancel");
  if (cancel && run) cancel.onclick = async () => {
    if (!confirm("Cancel this run? Papers that already landed stay in the dataset; credits for papers that never ran are given back.")) return;
    try { await api.workflowCancel(run.id); } catch (e) { alert(e.message); }
    loadWorkflowCard();
  };
  const complete = $("#wf-complete");
  if (complete && run) complete.onclick = async () => {
    clearTimeout(WF_TIMER);                                 // no poll repaints the old state mid-request
    complete.disabled = true; complete.textContent = "Working…";
    const nl = host.querySelector(".wf-nowline");
    if (nl) nl.innerHTML = `<span class="wf-now"><span class="spin"></span> <b>Now:</b> running the next steps</span>`;
    try { for (const s of suppliedSteps.length ? suppliedSteps : [ex]) await api.workflowComplete(run.id, s.id || "extract"); } catch (e) { alert(e.message); }
    loadWorkflowCard();
  };
  const resume = $("#wf-resume");
  if (resume && run) resume.onclick = async () => {
    try { await api.workflowResume(run.id, {}); }
    catch (e) {
      const m = /(\d+) of (\d+) records/.exec(e.message || "");
      if (m && confirm(`${m[1]} of ${m[2]} ${m[2] === "1" ? "draft is" : "records"} still ${m[2] === "1" ? "uncommitted" : "need a verdict"}. Resume anyway? The run records that the gate was overridden.`)) {
        try { await api.workflowResume(run.id, { override: true }); } catch (e2) { alert(e2.message); }
      } else alert(e.message);
    }
    loadWorkflowCard();
  };
  host.querySelectorAll("[data-link-role]").forEach((b) => (b.onclick = () => openLinkForm(b.dataset.linkRole, $("#wf-link-form"), id, loadWorkflowCard,
    ((w.steps || []).find((s) => s.role === b.dataset.linkRole) || {}).source)));
  const set = $("#wf-set");
  if (set) set.onclick = () => { const v = $("#wf-pick").value; if (v !== "") joinWorkflow(w.available[+v], set); };
}

// ── a step of the workflow, in detail: its state and what to do (the line it used to have in a
// list), how it is set up (its declaration, in words), and run by run the papers it ran on ──
const SETUP_KIND = { extract: "Extraction: a preset per paper", agent: "Agent: results supplied per paper", pass: "A registered pass over each paper",
  compute: "Registered code over each paper", check: "A deterministic check", review: "Where a person looks", release: "The release",
  derive: "A model call over the dataset's entries", vocabulary: "A vocabulary of a column", pages: "Pages over the dataset", crosscheck: "A cross-check against the companion",
  loop: "A loop: re-extract until a check passes" };
const code = (x) => `<code>${esc(typeof x === "string" ? x : JSON.stringify(x))}</code>`;
const presetLink = (pin) => pin ? `<a href="/preset?id=${encodeURIComponent(String(pin).split("@")[0])}">${esc(String(pin).split("@")[0])}</a> <span class="muted">${code(pin)}</span>` : "—";
function stepSetup(s, info) {
  const rows = [];
  const add = (k, v) => { if (v != null && v !== "" && !(Array.isArray(v) && !v.length)) rows.push([k, v]); };
  add("Kind", esc(SETUP_KIND[s.kind] || s.kind));
  if (s.kind === "extract" || s.kind === "agent") {
    add("Preset", presetLink(s.preset));
    add("Papers come in", s.source === "supplied" ? "uploaded with their results (no model call)" : "a model call per paper");
    if ((s.k || 1) > 1) add("Readings per paper", `${s.k}${s.vote ? ` · vote ${code(s.vote)}` : ""}`);
    const prev = s.input && s.input.previous;
    if (Array.isArray(prev) ? prev.length : prev) add("Follows", (Array.isArray(prev) ? prev : [prev]).map(code).join(", "));
    add("Dataset role", s.dataset ? esc(s.dataset) : "");
    if (s.params && Object.keys(s.params).length) add("Parameters", code(s.params));
  } else if (s.kind === "pass") {
    add("Registered pass", code(s.pass || ""));
    add("Reads", (s.reads || []).map(code).join(", "));
    if ((s.k || 1) > 1) add("Readings per paper", `${s.k}${s.match ? ` · matched by ${code(s.match)}` : ""}`);
    add("Over", (Array.isArray(s.over) ? s.over : s.over ? [s.over] : []).map(code).join(", "));
    if (s.params && Object.keys(s.params).length) add("Parameters", code(s.params));
    add("Model", s.model ? code(s.model) : "");
  } else if (s.kind === "compute") {
    add("Registered code", code(s.fn || ""));
    add("Reads", (s.reads || []).map(code).join(", "));
    add("Makes", s.preset ? `one document per paper under ${presetLink(s.preset)}${s.dataset ? ` into the <b>${esc(s.dataset)}</b> dataset` : ""}` : "");
    add("Edits", s.edits ? code(s.edits) : "");
    if (s.params && Object.keys(s.params).length) add("Parameters", code(s.params));
  } else if (s.kind === "check") {
    add("Check", `${code(s.check || "")}${info && info.label ? ` — ${esc(info.label)}` : ""}`);
    add("Over", (s.over || []).map(code).join(", "));
    add("On a finding", `${s.on_fail === "fail" ? "fail the run" : s.on_fail === "flag" ? "put the record in front of a reviewer" : "note it"} at or above ${code(s.severity || "error")}`);
    const rules = (s.params || {}).rules;
    if (Array.isArray(rules) && rules.length) add("Rules", `<ul class="wf-rules">${rules.map((r) => `<li>${code(r.code || "")} <span class="muted">(${esc(r.severity || "error")}${r.unit ? `, ${esc(r.unit)}` : ""})</span> ${r.require ? "requires" : "finds"} ${code(r.require || r.when)}${r.where ? ` where ${code(r.where)}` : ""}</li>`).join("")}</ul>`);
    else if (s.params && Object.keys(s.params).length) add("Parameters", code(s.params));
  } else if (s.kind === "review") {
    add("Purpose", s.purpose ? `<span class="badge wf-purpose">${esc(s.purpose)}</span> <span class="muted">${esc(PURPOSE_HELP[s.purpose] || "")}</span>` : "");
    add("Over", (s.over || []).map(code).join(", "));
    const unit = s.unit === "row" ? `rows of ${code(s.table || "")}` : s.unit === "entry" ? "entries" : "papers";
    add("What is checked", s.mode === "sample"
      ? `a random draw of ${s.unit === "row" ? `${s.per_paper || 1} per paper of the ${unit}` : s.n != null ? `${s.n} ${unit}` : `${Math.round((s.share || 0) * 100)}% of the ${unit}`}${(s.stratify || []).length ? `, stratified by ${s.stratify.map(code).join(", ")}` : ""}${s.seed != null ? ` · seed ${code(s.seed)}` : ""}`
      : `every one of the ${unit}`);
    add("Which papers", s.where ? `those where ${code(s.where)}` : s.new_only === false ? "every paper of the sides, each run" : "the run's new papers");
    add("Coders per paper", s.coders ? String(s.coders) : "the owner reviews");
    add("Template", s.template ? `${code(s.template)} <span class="muted">(the questions a coder answers)</span>` : "");
    add("Asks", s.asks && typeof s.asks === "object" ? `<ul class="wf-rules">${Object.entries(s.asks).map(([side, fs]) => `<li>${code(side)}: ${(fs || []).map(esc).join(", ")}</li>`).join("")}</ul>` : "");
    add("Holds", s.blocks === "next" ? "the run, until done" : s.blocks === "none" ? "nothing" : "the release, until done");
  } else if (s.kind === "release") {
    add("Waits for", (s.gate || []).map(code).join(", "));
  }
  return `<table class="wf-setup">${rows.map(([k, v]) => `<tr><th>${esc(k)}</th><td>${v}</td></tr>`).join("")}</table>
    <details class="wf-decl"><summary class="muted">The step as declared (JSON)</summary><pre>${esc(JSON.stringify(s, null, 2))}</pre></details>`;
}
function paperName(p) {
  const t = p.title || p.filename || (p.document_id ? `document ${p.document_id.slice(0, 8)}` : p.pdf_sha256 ? `PDF ${p.pdf_sha256.slice(0, 8)}` : "paper");
  return `${esc(t)}${p.doi ? ` <span class="muted"><small>${esc(p.doi)}</small></span>` : ""}`;
}
function paperOutcome(kind, p) {
  const sev = (f) => Object.entries(f || {}).map(([k, n]) => `${n} ${k === "warn" ? "warning" : k}${n === 1 ? "" : "s"}`).join(", ");
  if (kind === "pass") return [p.how, p.n_calls ? `${p.n_calls} call${p.n_calls === 1 ? "" : "s"}` : "", p.findings ? `${p.findings} finding${p.findings === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · ");
  if (kind === "check") return sev(p.findings) || "no findings";
  if (kind === "review") return `${p.checked} of ${p.items} checked${p.sides > 1 ? ` on ${p.sides} sides` : ""}${p.disagreed ? `, ${p.disagreed} disagreed` : ""}${(p.coders || []).length ? ` · ${p.coders.map((c) => `${esc(c.label)} ${c.checked}/${c.items}`).join(", ")}` : ""}`;
  if (p.n_records != null) return `${p.n_records} record${p.n_records === 1 ? "" : "s"}`;
  return "";
}
function runBlock(kind, r, open) {
  const s = r.summary || {};
  const when = (r.finished_at || r.started_at || r.created_at || "").slice(0, 16).replace("T", " ");
  const facts = [`${(r.papers || []).length} paper${(r.papers || []).length === 1 ? "" : "s"}`,
    kind === "check" && s.findings != null ? `${s.n_checked || 0} checked, ${s.findings} finding${s.findings === 1 ? "" : "s"}` : "",
    kind === "review" && s.total != null ? `${s.checked} of ${s.total} checked${s.disagreed ? `, ${s.disagreed} disagreed` : ""}${s.satisfied ? " · done" : ""}` : "",
    r.n_calls ? `${r.n_calls} model call${r.n_calls === 1 ? "" : "s"}` : "", r.model ? esc(r.model) : ""].filter(Boolean).join(" · ");
  const queue = kind === "review" && s.queue && s.pending ? ` <a href="${esc(s.queue)}">open its queue →</a>` : "";
  const rows = (r.papers || []).map((p) => `<tr><td>${p.document_id ? `<a href="/workspace?dataset=${esc(id)}&doc=${esc(p.document_id)}">${paperName(p)}</a>` : paperName(p)}</td>
      <td><span class="badge ${p.status === "failed" ? "tier-ai_only" : p.status === "open" ? "tier-sample_verified" : "tier-human_verified"}">${esc(p.status || "")}</span></td>
      <td class="muted">${paperOutcome(kind, p)}${p.error ? ` <span class="wf-err" title="${esc(p.error)}">${esc(p.error.slice(0, 90))}</span>` : ""}</td></tr>`).join("");
  return `<details class="wf-runblock"${open ? " open" : ""}><summary><b>Run of ${esc(when)}</b> <span class="muted">· ${esc(r.status)}${r.run_status !== r.status ? ` (run ${esc(r.run_status)})` : ""} · ${facts}</span>${queue}</summary>
    ${rows ? `<table class="ds-cc wf-papers"><thead><tr><th>Paper</th><th>Status</th><th>Outcome</th></tr></thead><tbody>${rows}</tbody></table>` : `<p class="muted" style="margin:4px 0">No paper in this run.</p>`}
    ${r.error ? `<p class="wf-err">${esc(r.error)}</p>` : ""}</details>`;
}
async function renderStepPanel(box, w, sid, line, live) {
  if (!box) return;
  const st = (w.steps || []).find((s) => s.id === sid);
  if (!st) { box.innerHTML = `<p class="muted wf-step-hint">Click a step in the diagram to see how it is set up and which papers it has run on.</p>`; return; }
  const paint = (d) => {
    if (WF_STEP !== sid) return;                                    // another step was chosen meanwhile
    const runs = (d && d.runs) || [];
    box.innerHTML = `<div class="wf-step-head">${line(st)}</div>
      ${st.help ? `<p class="wf-step-help">${esc(st.help)}</p>` : ""}
      <div class="wf-step-cols"><div class="wf-step-setup"><h4>How it is set up</h4>${d ? stepSetup(d.step || st, d.check_info) : `<p class="muted">Loading…</p>`}</div>
        <div class="wf-step-runs"><h4>Papers it ran on</h4>${!d ? `<p class="muted">Loading…</p>` : runs.length
          ? runs.map((r) => runBlock(st.kind, r, false)).join("") + (runs.length > 1 ? `<p class="muted" style="font-size:12px;margin:4px 0 0">${runs.length} runs, newest first.</p>` : "")
          : `<p class="muted">${st.kind === "release" ? "A release is made from the Releases card." : "This step has not run yet."}</p>`}</div></div>`;
  };
  paint(WF_DETAIL[sid] || null);
  if (WF_DETAIL[sid] && !live) return;
  try { WF_DETAIL[sid] = await api.workflowStep(id, sid); } catch (e) { box.innerHTML = `<div class="wf-step-head">${line(st)}</div><p class="muted">${esc(e.message)}</p>`; return; }
  paint(WF_DETAIL[sid]);
}

// ── a workflow dataset: the workflow over several presets, the linked datasets, their papers side by side ──
// It holds no records itself. Its papers are the members' papers, one row per PDF with each
// side's document beside it; its runs and its release cover every linked dataset.
function renderWorkflowDataset() {
  roomy(false);
  const wf = OV.workflow || {}, st = OV.stats || {}, mine = OWNER && !ANON;
  const members = OV.members || [], linked = members.filter((m) => m.dataset);
  const pl = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
  const memberRow = (m) => `<div class="ds-dashrow wd-member"><span class="badge ${m.dataset ? "tier-human_verified" : ""}">${esc(m.label || m.role)}</span>
      <span class="muted">preset <a href="/preset?id=${esc(m.preset_id)}">${esc(m.preset_title || m.preset_id)}</a> · ${m.source === "supplied" ? "uploaded" : m.source === "compute" ? "assembled by the workflow's code" : "extracted by a model call per paper"}</span>
      ${m.dataset ? `→ <a href="/dataset?id=${esc(m.dataset.id)}">${esc(m.dataset.title || m.role)}</a> <span class="muted">· ${pl(m.dataset.n_papers, "paper")}, ${pl(m.dataset.n_records, "record")}${m.dataset.release ? ` · release v${m.dataset.release.number}` : " · not released"}</span>`
        : `<span class="muted">→ not linked yet</span>${mine ? ` <button type="button" class="btn btn-ghost btn-sm" data-wd-link="${esc(m.role)}" data-wd-source="${esc(m.source || "")}">Link or make a dataset…</button>` : ""}`}</div>`;
  const cell = (p, m) => {
    const d = p.documents[m.role];
    if (!d) return `<td class="muted">missing</td>`;
    return `<td><a href="/workspace?dataset=${esc(id)}&doc=${esc(d.document_id)}">${pl(d.n_records, "record")}</a><span class="muted"> · ${d.n_verified} verified${d.n_flagged ? `, ${d.n_flagged} flagged` : ""}</span></td>`;
  };
  const papers = (OV.papers || []).length
    ? `<table class="ds-cc wd-ptable"><thead><tr><th>Paper</th>${linked.map((m) => `<th>${esc(m.label || m.role)}</th>`).join("")}<th>Reviewed</th></tr></thead><tbody>
        ${OV.papers.map((p) => `<tr><td>${esc(p.title || p.filename || p.doi || "untitled")}${p.year ? ` <span class="muted">(${esc(String(p.year))})</span>` : ""}${p.doi ? `<div class="muted"><small>${esc(p.doi)}</small></div>` : ""}</td>
          ${linked.map((m) => cell(p, m)).join("")}<td>${p.reviewed ? "✓" : ""}</td></tr>`).join("")}</tbody></table>`
    : `<p class="muted" style="font-size:13px;margin:0">No papers yet. ${linked.length ? "Start a run in the Workflow card below and upload or extract the first papers." : "Link the datasets first."}</p>`;
  const made = (OV.derived || []).map((d) => `<div class="ds-dashrow"><b>${esc(d.label)}</b> ${wfChip(d.state, (d.because || []).join("; "))}
      <span class="muted">${d.version ? `v${d.version} · ${pl(d.committed_rows || 0, "row")}` : "not made yet"}</span>
      ${mine ? ` · <a href="/derived?dataset=${esc(d.dataset_id)}&step=${esc(d.step)}${d.draft_id ? `&id=${esc(d.draft_id)}` : d.derived_id ? `&id=${esc(d.derived_id)}` : ""}">${d.draft_id ? "review the draft" : "open"}</a>` : ""}</div>`).join("");
  const rels = linked.map((m) => `<div class="ds-dashrow"><span class="badge">${esc(m.label || m.role)}</span> <a href="/dataset?id=${esc(m.dataset.id)}">${esc(m.dataset.title || m.role)}</a>
      <span class="muted">· ${m.dataset.release ? `v${m.dataset.release.number}, ${esc(m.dataset.release.created_at || "")}${m.dataset.release.doi ? ` · DOI ${esc(m.dataset.release.doi)}` : ""}` : "no release yet"}</span></div>`).join("");
  body.innerHTML = `
    <div class="ds-head"><div>
      <div class="muted" style="font-size:12px;text-transform:uppercase;letter-spacing:.06em">Project</div>
      <h2 style="margin:.2em 0 4px">${esc(OV.title || "Untitled project")}${OWNER ? ` <button class="ds-rename" id="ds-rename" title="rename">✎</button>` : ""}</h2>
      <div class="muted ds-sub">runs ${wf.has_card ? `<a href="/workflow?id=${esc(wf.id)}">${esc(wf.title || wf.id)}</a>` : esc(wf.title || wf.id || "")} v${esc(String(wf.version || 1))}
        · ${pl(st.n_papers || 0, "paper")}${linked.length > 1 ? ` · ${st.n_complete || 0} with every side` : ""} · ${pl(st.n_records || 0, "record")}</div>
      ${wf.tagline ? `<p class="muted" style="margin:6px 0 0;font-size:13px">${esc(wf.tagline)}</p>` : ""}
    </div></div>
    ${OWNER ? `<div class="ds-actions">
      ${linked.length ? `<a class="btn btn-primary btn-sm" href="/workspace?dataset=${esc(id)}">Review the papers</a>` : ""}
      <a class="btn btn-ghost btn-sm" href="#workflow">Workflow and runs</a>
      <button type="button" class="btn btn-ghost btn-sm" id="wd-del">Delete project</button></div>` : CODER ? `<div class="ds-actions">
      ${linked.length ? `<a class="btn btn-primary btn-sm" href="/workspace?dataset=${esc(id)}" title="the papers of every side, coded in your own name">Code the papers</a>` : ""}
      <a class="btn btn-ghost btn-sm" href="#tasks">Review tasks</a> <span class="muted" style="font-size:12.5px">You code this project's papers for its owner.</span></div>` : ""}
    <div class="ds-card" id="wd-members"><div class="ds-card-h">Datasets</div>
      ${members.map(memberRow).join("")}<div id="wd-link-form" hidden></div></div>
    ${mine ? codersCard() : ""}
    <span id="workflow"></span><div class="ds-card" id="ds-update" hidden></div>
    <span id="tasks"></span><div class="ds-card" id="wd-tasks"><div class="ds-card-h">Review tasks <span class="muted" style="font-weight:400;font-size:12.5px">· one per review step, over every run: who checks what</span></div><div id="wd-tasklist" class="muted" style="font-size:13px">…</div></div>
    <div class="ds-card" id="wd-papers"><div class="ds-card-h">Papers <span class="muted">(${st.n_papers || 0})</span></div>${papers}</div>
    ${made ? `<div class="ds-card"><div class="ds-card-h">Made from the papers</div>${made}</div>` : ""}
    <div class="ds-card" id="wd-rel"><div class="ds-card-h">Releases <span class="muted" style="font-weight:400;font-size:12.5px">· one number for the project: its datasets, the workflow and run, the review statistics</span></div>
      <div id="wd-prels" class="muted" style="font-size:13px">…</div>
      <p class="muted" style="font-size:13px;margin:8px 0 6px">A project release freezes each of its datasets under its own number (kept when unchanged), as long as the project's gate is open. The datasets' own latest releases:</p>
      ${rels || `<p class="muted" style="font-size:13px;margin:0">No dataset linked yet.</p>`}
      ${mine && linked.length ? `<div class="ds-relform" style="margin-top:8px"><textarea id="wd-notes" rows="2" placeholder="release notes: what changed and why"></textarea>
        <div style="display:flex;gap:10px;align-items:center;margin-top:6px"><button type="button" class="btn btn-primary btn-sm" id="wd-release">Release the project</button>
        <label class="muted" style="font-size:12.5px"><input type="checkbox" id="wd-anyway"/> release even where a gate still holds (recorded)</label></div>
        <div id="wd-relmsg" style="font-size:13px;margin-top:6px"></div></div>` : ""}</div>`;
  const ren = $("#ds-rename"); if (ren) ren.onclick = doRename;
  body.querySelectorAll("[data-wd-link]").forEach((b) => (b.onclick = () => openLinkForm(b.dataset.wdLink, $("#wd-link-form"), id, () => location.reload(), b.dataset.wdSource)));
  const del = $("#wd-del");
  if (del) del.onclick = async () => {
    if (!confirm("Delete this project? Its datasets stay, with all their records and releases; they leave the workflow and become plain datasets again.")) return;
    try { await api.deleteDataset(id); location.href = "/projects"; } catch (e) { alert(`Delete failed: ${e.message}`); }
  };
  const relBtn = $("#wd-release");
  if (relBtn) relBtn.onclick = async () => {
    const anyway = $("#wd-anyway").checked, msg = $("#wd-relmsg");
    relBtn.disabled = true; msg.textContent = "Releasing…";
    try {
      const out = await api.createProjectRelease(id, { notes: $("#wd-notes").value, allow_stale: anyway, override_gates: anyway });
      const made = (out.members || []).map((g) => `${g.role} v${g.number}${g.unchanged ? " (unchanged)" : ""}`).join(", ");
      const probs = ((out.stats || {}).problems || []);
      msg.innerHTML = `Project release v${out.number}: ${esc(made)}.${probs.length ? `<div class="ds-relwarn">${probs.map((p) => `<div>${esc(p)}</div>`).join("")}</div>` : ""}`;
      setTimeout(() => location.reload(), 1500);
    } catch (e) { msg.textContent = `✗ ${e.message}`; }
    relBtn.disabled = false;
  };
  loadWorkflowCard();
  loadCoders();
  loadTasks();
  loadProjectReleases();
}

// ── the project's releases: one number each, its datasets' numbers, the review statistics, the badge ──
async function loadProjectReleases() {
  const host = $("#wd-prels"); if (!host) return;
  let r; try { r = await api.projectReleases(id); } catch (e) { host.textContent = e.message; return; }
  const list = r.releases || [];
  if (!list.length) { host.innerHTML = `<p class="muted" style="margin:0">No project release yet.</p>`; return; }
  host.innerHTML = list.map((x) => {
    const members = (x.members || []).map((m) => `${esc(m.role)} v${m.number}${m.unchanged ? " (unchanged)" : ""}`).join(", ");
    const tasks = ((x.review || {}).tasks || []).map((t) => `${esc(t.label)} ${t.checked}/${t.total}${t.disagreed ? ` (${t.disagreed} disagreed)` : ""}`).join(" · ");
    const cred = x.credibility || {};
    return `<div class="ds-dashrow"><b>v${x.number}</b> <span class="muted">· ${esc((x.created_at || "").slice(0, 10))}</span> ${cred.label ? `<span class="badge tier-${esc(cred.tier || "")}" title="${esc(cred.label_long || "")}">${esc(cred.label)}</span>` : ""}
      <span class="muted">· ${members}${tasks ? ` · ${tasks}` : ""}${x.gates && (x.gates.gates_overridden || x.gates.stale_overridden) ? " · gate overridden" : ""}</span>
      <a class="muted" href="/api/projects/${esc(id)}/releases/${x.number}/export" title="project.json, README.md and every dataset's release files, as a zip">⬇ files</a>${x.notes ? `<div class="muted" style="font-size:12.5px">${esc(x.notes)}</div>` : ""}</div>`;
  }).join("") + (r.head && r.head.changed ? `<p class="muted" style="margin:4px 0 0;font-size:12.5px">The project moved since v${list[0].number}.</p>` : "");
}

// the attention checks of a task (paperlens/plants.py): per coder, the planted errors caught of
// those they have answered, and how many still wait for an answer — the owner's line only
function plantsLine(pl) {
  if (!Array.isArray(pl) || !pl.length) return "";
  return ` · <span title="planted errors (attention checks): caught of those the coder has answered; + open: shown, not answered yet">attention checks: ${pl.map((b) => `${esc(b.label)} ${b.caught}/${b.caught + b.missed}${b.open ? ` (+${b.open} open)` : ""}`).join(", ")}</span>`;
}

// ── the review tasks of a project's latest run: each task's template and datasets, its gate, and
// who reviews which paper (the owner moves a paper between coders until a verdict was given) ──
async function loadTasks() {
  const host = $("#wd-tasklist"); if (!host) return;
  let tasks = [], me = null;
  try { tasks = (await api.projectTasks(id)).tasks || []; } catch (e) { host.textContent = e.message; return; }
  try { me = await api.me(); } catch { /* */ }
  if (!tasks.length) { host.innerHTML = `<p class="muted" style="margin:0">No run yet. A run opens one task per review step of the workflow.</p>`; return; }
  const myId = me && me.id;
  host.innerHTML = tasks.map((t) => {
    const g = t.gate || {};
    const what = t.unit === "row" ? `${t.mode === "sample" ? `${t.per_paper || 1} row${(t.per_paper || 1) === 1 ? "" : "s"} of ${esc(t.table || "")} per paper` : `every row of ${esc(t.table || "")}`}`
      : t.mode === "sample" ? `a sample of ${g.n_target != null ? g.n_target : ""} ${t.unit === "paper" ? "papers" : "records"}` : `every ${t.unit === "paper" ? "paper" : "record"}`;
    const nRuns = (t.runs || []).length;
    const prog = (g.total ? `${g.checked} of ${g.total} checked${g.disagreed ? `, ${g.disagreed} disagreed` : ""}` : g.mode ? "nothing to check" : "not opened yet")
      + (nRuns > 1 ? ` · over ${nRuns} runs` : "");
    const mine = myId && (g.by_coder || []).find((b) => b.user_id === myId);
    const people = ((g.by_coder || []).length ? ` · by coder: ${g.by_coder.map((b) => `${esc(b.label)} ${b.checked}/${b.total}`).join(", ")}` : "")
      + (OWNER ? plantsLine(g.plants) : "");
    const waits = g.needs_coders ? ` · <span class="badge tier-sample_verified">waits for ${g.needs_coders} coders per paper</span>` : "";
    // the owner's hand on the task: how many of the project's people review each paper, over the workflow's number
    const cfgN = t.config && typeof t.config.coders === "number" ? t.config.coders : null;
    const cfg = OWNER && t.coders ? ` <select class="wd-cfg" data-step="${esc(t.step_id)}" title="how many of the project's people review each paper of this task (the workflow says ${t.coders})">`
      + `<option value=""${cfgN == null ? " selected" : ""}>${t.coders} per paper (the workflow's)</option>${[1, 2, 3].filter((n) => n !== t.coders).map((n) => `<option value="${n}"${cfgN === n ? " selected" : ""}>${n} per paper</option>`).join("")}</select>` : "";
    const matrix = OWNER && (t.assignments || []).length ? `<details class="wd-matrix"><summary class="muted">who reviews which paper (${t.assignments.length})</summary><table class="ds-cc"><thead><tr><th>Paper</th><th>Coders</th></tr></thead><tbody>${t.assignments.map((a) => `<tr><td>${esc(a.title || a.document_id)}</td><td>${a.coders.map((c) => `<span class="badge${c.done ? " tier-human_verified" : ""}" title="${c.done ? "every verdict given" : "still coding"}">${esc(c.label)}${c.done ? " ✓" : ""}</span>`).join(" ")}
        ${a.coders.some((c) => !c.done) && (OV.coders || []).length > a.coders.length ? ` <select class="wd-move" data-srid="${esc(a.step_run_id || t.step_run_id)}" data-doc="${esc(a.document_id)}" title="move this paper to another coder (the slot of the first coder who has not given a verdict)"><option value="">move to…</option>${(OV.coders || []).filter((c) => !a.coders.some((x) => x.user_id === c.user_id)).map((c) => `<option value="${esc(c.user_id)}">${esc(c.label)}</option>`).join("")}</select>` : ""}</td></tr>`).join("")}</tbody></table></details>` : "";
    return `<div class="ds-dashrow wd-task"><span class="wf-kind">${stepIcon("review", "review")}</span> <b>${esc(t.label)}</b> ${wfChip(g.pending ? "awaiting_review" : g.satisfied ? "fresh" : t.status, g.pending ? `${g.pending} still to check` : "")}
      <span class="muted wf-what">${what}${t.template ? ` · template <code>${esc(t.template)}</code>` : ""}${t.coders ? ` · ${t.coders} coder${t.coders === 1 ? "" : "s"} per paper` : ""} · ${prog}${people}${waits}</span>
      ${mine && mine.pending ? ` <a href="${esc(t.queue)}"><b>code your ${mine.pending} →</b></a>` : OWNER && g.pending && !t.coders ? ` <a href="${esc(t.queue)}">review ${g.pending} →</a>` : ""}${cfg}${matrix}</div>`;
  }).join("");
  host.querySelectorAll(".wd-cfg").forEach((sel) => (sel.onchange = async () => {
    try { await api.setTaskConfig(id, sel.dataset.step, { coders: sel.value ? Number(sel.value) : null }); loadTasks(); } catch (e) { alert(e.message); }
  }));
  host.querySelectorAll(".wd-move").forEach((sel) => (sel.onchange = async () => {
    const a = tasks.flatMap((x) => x.assignments || []).find((x) => (x.step_run_id || "") === sel.dataset.srid && x.document_id === sel.dataset.doc);
    if (!a || !sel.value) return;
    const slot = a.coders.findIndex((c) => !c.done); if (slot < 0) return;
    const coders = a.coders.map((c) => c.user_id); coders[slot] = sel.value;
    try { await api.assignTaskPaper(id, sel.dataset.srid, { document_id: a.document_id, coders }); loadTasks(); } catch (e) { alert(e.message); sel.value = ""; }
  }));
}

// ── people: the accounts the owner lets code this project's papers, each in a coding of their own ──
function codersCard() {
  return `<div class="ds-card" id="ds-coders"><div class="ds-card-h">People</div>
    <p class="muted" style="font-size:13px;margin:0 0 6px">Human coders that can be assigned to the review tasks of this project.</p>
    <div id="ds-coderlist" class="muted" style="font-size:13px">…</div>
    <form id="ds-coderform" style="display:flex;gap:6px;align-items:center;margin-top:8px;flex-wrap:wrap"><input id="ds-coderemail" type="email" placeholder="the coder's account email" required style="flex:1;min-width:200px;max-width:320px"/>
      <button class="btn btn-ghost btn-sm" type="submit">Add coder</button><span class="muted" id="ds-codermsg" style="font-size:12.5px"></span></form></div>`;
}
async function loadCoders() {
  const list = $("#ds-coderlist"); if (!list) return;
  let cs = [];
  try { cs = (await api.coders(id)).coders || []; } catch (e) { list.textContent = e.message; return; }
  const prog = {};                                               // per coder, what the workflow's open gates ask of them
  for (const st of (WF && WF.steps) || []) for (const b of (st.gate && st.gate.by_coder) || []) {
    const p = prog[b.user_id] || (prog[b.user_id] = { checked: 0, total: 0 }); p.checked += b.checked; p.total += b.total;
  }
  const fromGroup = (c) => c.scope === "group" && OV.kind !== "workflow";
  if (OV.kind === "workflow") OV.coders = cs;                     // the task matrix offers the project's people
  list.innerHTML = cs.length ? cs.map((c) => `<div class="ds-dashrow"><span class="badge">${esc(c.label)}</span> ${esc(c.email)}
      <span class="muted">· since ${esc((c.added_at || "").slice(0, 10))}${fromGroup(c) ? " · via the project" : ""}${prog[c.user_id] ? ` · ${prog[c.user_id].checked} of ${prog[c.user_id].total} to check done` : ""}</span>
      ${fromGroup(c) ? "" : `<button type="button" class="btn btn-ghost btn-sm" data-rm-coder="${esc(c.user_id)}" style="margin-left:8px" title="withdraw the access; the coding stays">Remove</button>`}</div>`).join("")
    : `<p class="muted" style="margin:0">Nobody yet. Add an account by its email; the person then finds the papers under “Coding for” and their tasks under “My review tasks” in their workspace.</p>`;
  list.querySelectorAll("[data-rm-coder]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Withdraw this coder's access? Their coding stays.")) return;
    try { await api.removeCoder(id, b.dataset.rmCoder); loadCoders(); } catch (e) { alert(e.message); }
  }));
  const form = $("#ds-coderform");
  if (form) form.onsubmit = async (e) => {
    e.preventDefault();
    const msg = $("#ds-codermsg"), email = $("#ds-coderemail").value.trim();
    msg.textContent = "adding…";
    try { const r = await api.addCoder(id, email); msg.textContent = `${r.coder.label} added.`; $("#ds-coderemail").value = ""; loadCoders(); }
    catch (ex) { msg.textContent = ex.message; }
  };
}

// The Dashboards card is where the owner builds a dashboard and where the owner — or a moderator,
// on a dataset without an owner — registers one built elsewhere, so they always see it. Anyone
// else sees it only once there is a dashboard to open, and then only the list that has one.
let DASH_N = { saved: 0, ext: 0 };
const addsDashboards = () => OWNER || (ADMIN && !!(OV && OV.ownerless));
function showDashCard() {
  const card = $("#ds-dash"); if (!card) return;
  const all = addsDashboards(), part = (sel, n) => { const el = $(sel); if (el) el.hidden = !all && !n; };
  card.hidden = !all && !(DASH_N.saved || DASH_N.ext);
  part("#ds-dash-saved", DASH_N.saved); part("#ds-dash-ext", DASH_N.ext);
}

// ── dashboards built elsewhere: URL, the release they show, last check ─────────────────────────
async function loadExternal() {
  const host = $("#ds-extlist"); if (!host) return;
  let r; try { r = await api.externalDashboards(id); } catch { host.textContent = ""; DASH_N.ext = 0; showDashCard(); return; }
  const list = r.dashboards || [], latest = r.latest_release;
  DASH_N.ext = list.length; showDashCard();
  const state = (x) => x.release_shown == null ? `<span class="badge" title="${esc(x.check_note || "")}">release unknown</span>`
    : latest && x.release_shown < latest ? `<span class="badge tier-sample_verified" title="the page shows an older release than the latest">shows v${x.release_shown} · v${latest} available</span>`
    : `<span class="badge tier-human_verified">shows v${x.release_shown}${latest ? " · current" : ""}</span>`;
  // a registration is listed on the public Dashboards page only once a moderator approves it
  const listed = (x) => x.approved
    ? `<span class="badge tier-human_verified" title="listed on the public Dashboards page">listed</span>`
    : `<span class="badge" title="a moderator lists it on the public Dashboards page; until then only you see it here">awaiting approval</span>`;
  host.innerHTML = list.length ? list.map((x) => `<div class="ds-dashrow"><a href="${esc(x.url)}" target="_blank" rel="noopener"><b>${esc(x.title)}</b> ↗</a> ${state(x)} ${listed(x)}`
    + ` <span class="muted">${x.repo_url ? `· <a href="${esc(x.repo_url)}" target="_blank" rel="noopener">source</a> ` : ""}· ${x.checked_at ? `checked ${esc(fmtDate(x.checked_at))}` : "not checked yet"}${x.check_note ? ` · ${esc(x.check_note)}` : ""}</span>`
    + ((OWNER && !ANON) || (ADMIN && OV && OV.ownerless) ? ` <a class="muted" href="#" data-extcheck="${esc(x.id)}">check now</a> · <a class="muted" href="#" data-extimg="${esc(x.id)}">tile image</a> · <a class="muted" href="#" data-extdel="${esc(x.id)}">remove</a>` : "")
    + `<div class="ds-extimg" data-imgfor="${esc(x.id)}" hidden></div></div>`).join("")
    : "None registered yet.";
  host.querySelectorAll("[data-extcheck]").forEach((a) => (a.onclick = async (e) => { e.preventDefault(); a.textContent = "checking…"; try { await api.checkExternalDashboard(a.dataset.extcheck); } catch (ex) { alert(ex.message); } loadExternal(); }));
  host.querySelectorAll("[data-extimg]").forEach((a) => (a.onclick = (e) => {
    e.preventDefault();
    const x = list.find((d) => d.id === a.dataset.extimg), box = host.querySelector(`[data-imgfor="${a.dataset.extimg}"]`);
    if (!box.hidden) { box.hidden = true; return; }
    box.hidden = false;
    box.innerHTML = `<p class="muted">The picture on the Dashboards page. Leave it empty and the image your page's
      <code>metalens.json</code> names is used${x.preview_url ? ` (now: <a href="${esc(x.preview_url)}" target="_blank" rel="noopener">that one</a>)` : ", if it names one"}.
      <a href="/dashboards" target="_blank">See the tiles</a>; a release's <code>tile-prompt.md</code> has a prompt for generating one in the house style.</p>
      <input type="url" placeholder="https://…/preview.png" value="${esc(x.preview_override || "")}" style="display:block;width:100%;margin:6px 0"/>
      <button type="button" class="btn btn-primary btn-sm">Save</button> <span class="muted"></span>`;
    const input = box.querySelector("input"), msg = box.querySelector("span");
    box.querySelector("button").onclick = async () => {
      msg.textContent = "saving…";
      try { await api.patchExternalDashboard(x.id, { preview_url: input.value.trim() || null }); loadExternal(); }
      catch (ex) { msg.textContent = ex.message; }
    };
  }));
  host.querySelectorAll("[data-extdel]").forEach((a) => (a.onclick = async (e) => {
    e.preventDefault(); if (!confirm("Remove this dashboard from the list? The page itself is not affected.")) return;
    try { await api.deleteExternalDashboard(a.dataset.extdel); } catch (ex) { alert(ex.message); } loadExternal();
  }));
  const add = $("#ds-ext-add");
  if (add) add.onclick = () => {
    const f = $("#ds-ext-new");
    f.innerHTML = `<form class="ds-relform" id="ds-ext-form"><b>Register a dashboard</b>
      <input id="ds-ext-title" type="text" required maxlength="200" placeholder="title, e.g. Humans & GenAI in Decision Tasks"/>
      <input id="ds-ext-url" type="url" required placeholder="page URL, e.g. https://name.github.io/dashboard/"/>
      <input id="ds-ext-repo" type="url" placeholder="source repository (optional)"/>
      <p class="muted" style="margin:6px 0 0">To be checked, the page publishes <code>metalens.json</code> next to its index (a dev-kit page does) naming the release it shows.</p>
      <div style="display:flex;gap:8px;margin-top:8px"><button type="submit" class="btn btn-primary btn-sm">Register</button><button type="button" class="btn btn-ghost btn-sm" id="ds-ext-no">Cancel</button><span class="muted" id="ds-ext-msg"></span></div></form>`;
    f.querySelectorAll("input").forEach((i) => { i.style.cssText = "display:block;width:100%;margin-top:6px"; });
    $("#ds-ext-no").onclick = () => { f.innerHTML = ""; };
    $("#ds-ext-form").onsubmit = async (e) => {
      e.preventDefault();
      try { await api.addExternalDashboard(id, { title: $("#ds-ext-title").value, url: $("#ds-ext-url").value, repo_url: $("#ds-ext-repo").value || null }); f.innerHTML = ""; loadExternal(); }
      catch (ex) { $("#ds-ext-msg").textContent = ex.message; }
    };
  };
}

async function loadDashboards() {
  const host = $("#ds-dashlist"); if (!host) return;
  let list = [];
  try { list = (await api.dashboards(id)).dashboards || []; } catch { host.textContent = ""; DASH_N.saved = 0; showDashCard(); return; }
  DASH_N.saved = list.length; showDashCard();
  host.innerHTML = list.length ? list.map((d) => `<div class="ds-dashrow"><a href="/dashboard?id=${encodeURIComponent(d.id)}"><b>${esc(d.title || "Untitled dashboard")}</b></a>`
    + ` <span class="muted">· ${d.n_blocks} block${d.n_blocks === 1 ? "" : "s"} · ${d.published ? `published over release v${d.release}` : "private draft"}${d.mine ? "" : " · by another user"} · updated ${esc(fmtDate(d.updated_at))}</span>`
    + (d.update_available ? ` <a class="badge tier-sample_verified" href="/dashboard?id=${encodeURIComponent(d.id)}" title="a newer release of this dataset exists; open the dashboard to update its public page">update to v${d.update_available} available</a>` : "")
    + (d.mine ? ` <a class="muted" href="/dashboard?id=${encodeURIComponent(d.id)}&edit=1">edit</a> · <a class="muted" href="#" data-deldash="${esc(d.id)}">delete</a>` : "") + `</div>`).join("")
    : "No saved dashboards yet.";
  host.querySelectorAll("[data-deldash]").forEach((a) => (a.onclick = async (e) => {
    e.preventDefault();
    if (!confirm("Delete this dashboard? The dataset is not affected.")) return;
    try { await api.deleteDashboard(a.dataset.deldash); loadDashboards(); } catch (ex) { alert("delete failed: " + ex.message); }
  }));
}

// ── audit report: an APA-style table of what the model extracted and what the review changed ──
async function loadAudit() {
  try { AUDIT = await api.datasetAudit(id); } catch { AUDIT = { error: true }; }
  renderAudit();
}
const fmtIdx = (v) => (v == null ? "—" : v >= 1 ? "1.00" : v.toFixed(2).replace(/^0/, ""));   // APA: no leading zero
const AUDIT_COLS = [["extracted", "Extracted"], ["reviewed", "Reviewed"], ["unchanged", "Unchanged"], ["changed", "Changed"],
                    ["removed", "Removed"], ["added", "Added"]];
function auditNote(a) {
  const parts = [
    `Extracted = non-null values in the model output (${a.n_papers - a.n_papers_without_original} paper${a.n_papers - a.n_papers_without_original === 1 ? "" : "s"}, ${a.n_entries} entr${a.n_entries === 1 ? "y" : "ies"}).`,
    `Reviewed = extracted values in entries a human verified or removed (${a.n_entries_reviewed} of ${a.n_entries} entries).`,
    "Changed = value replaced by the reviewer, counted as a false positive and a false negative; Removed = value, row or entry deleted (false positive); Added = value supplied by the reviewer (false negative).",
    "SEN = sensitivity, TP / (TP + FN); PRE = precision, TP / (TP + FP); JAC = Jaccard index, TP / (TP + FN + FP), where TP = Unchanged and the human-reviewed data are the reference. A dash marks an index that is not defined.",
  ];
  if (a.edits_in_unreviewed_entries) parts.push(`${a.edits_in_unreviewed_entries} further edit${a.edits_in_unreviewed_entries === 1 ? " lies" : "s lie"} in entries not yet verified and ${a.edits_in_unreviewed_entries === 1 ? "is" : "are"} not included.`);
  if (a.n_papers_without_original) parts.push(`${a.n_papers_without_original} paper${a.n_papers_without_original === 1 ? "" : "s"} without a stored model response ${a.n_papers_without_original === 1 ? "is" : "are"} not included.`);
  if (a.model) parts.push(`Extraction model: ${a.model}.`);
  parts.push(`Generated ${String(a.generated_at || "").slice(0, 10)}.`);
  return parts.join(" ");
}
// On the page: the platform's own table style. The APA layout is for the downloads.
function auditPageHtml(a) {
  let group = null;
  const idx = (v) => `<td class="au-idx">${fmtIdx(v)}</td>`;
  const rows = a.rows.map((r) => {
    const head = (r.group && r.group !== group) ? `<tr class="au-group"><td colspan="10">${esc(r.group)}</td></tr>` : "";
    group = r.group || group;
    return head + `<tr><td class="au-var">${esc(r.label)}</td>`
      + AUDIT_COLS.map(([k]) => `<td class="${(k === "changed" || k === "removed" || k === "added") && r[k] ? "au-hit" : ""}">${r[k]}</td>`).join("")
      + idx(r.sen) + idx(r.pre) + idx(r.jac) + `</tr>`;
  }).join("");
  const t = a.total;
  return `<table class="au-table"><thead><tr><th class="au-var">Variable</th>`
    + AUDIT_COLS.map(([k, l]) => `<th title="${esc(AUDIT_HELP[k])}">${l}</th>`).join("")
    + `<th title="sensitivity: TP / (TP + FN)">SEN</th><th title="precision: TP / (TP + FP)">PRE</th><th title="Jaccard: TP / (TP + FN + FP)">JAC</th></tr></thead>`
    + `<tbody>${rows}<tr class="au-total"><td class="au-var">Total</td>` + AUDIT_COLS.map(([k]) => `<td>${t[k]}</td>`).join("")
    + idx(t.sen) + idx(t.pre) + idx(t.jac) + `</tr></tbody></table>`;
}
const AUDIT_HELP = {
  extracted: "non-null values in the model output", reviewed: "extracted values in entries a human verified or removed",
  unchanged: "reviewed values that stand as extracted (true positives)", changed: "values the reviewer replaced (false positive and false negative)",
  removed: "values, rows or entries the reviewer deleted (false positives)", added: "values the reviewer supplied (false negatives)",
};
// LaTeX (booktabs, APA layout): \usepackage{booktabs} and, for the note, threeparttable.
function auditTex(a) {
  const TEX = { "\\": "\\textbackslash{}", "&": "\\&", "%": "\\%", "$": "\\$", "#": "\\#", "_": "\\_", "{": "\\{", "}": "\\}", "~": "\\textasciitilde{}", "^": "\\textasciicircum{}" };
  const tx = (s) => String(s == null ? "" : s).replace(/[\\&%$#_{}~^]/g, (ch) => TEX[ch]);   // one pass, so inserted braces are not escaped again
  const line = (label, r, indent) => `${indent ? "\\hspace{1em}" : ""}${tx(label)} & ` + AUDIT_COLS.map(([k]) => r[k]).join(" & ")
    + ` & ${[r.sen, r.pre, r.jac].map((v) => fmtIdx(v).replace("—", "---")).join(" & ")} \\\\`;
  let group = null; const body = [];
  a.rows.forEach((r) => {
    if (r.group && r.group !== group) { body.push(`\\textit{${tx(r.group)}} \\\\`); group = r.group; }
    body.push(line(r.label, r, !!r.group));
  });
  return [
    "% requires \\usepackage{booktabs,threeparttable}",
    "\\begin{table}[htbp]", "\\begin{threeparttable}",
    `\\caption{${tx(AUDIT_TITLE)}}`, "\\label{tab:extraction-audit}",
    "\\begin{tabular}{l" + "r".repeat(AUDIT_COLS.length + 3) + "}", "\\toprule",
    "Variable & " + AUDIT_COLS.map(([, l]) => l).join(" & ") + " & SEN & PRE & JAC \\\\", "\\midrule",
    ...body, "\\midrule", line("Total", a.total, false), "\\bottomrule", "\\end{tabular}",
    "\\begin{tablenotes}[flushleft]\\small", `\\item \\textit{Note.} ${tx(auditNote(a)).replace(/—/g, "---")}`, "\\end{tablenotes}",
    "\\end{threeparttable}", "\\end{table}", "",
  ].join("\n");
}
function auditTableHtml(a) {
  let group = null;
  const bodyRows = a.rows.map((r) => {
    const head = (r.group && r.group !== group) ? `<tr class="apa-group"><td colspan="10"><i>${esc(r.group)}</i></td></tr>` : "";
    group = r.group || group;
    return head + `<tr><td class="apa-var${r.group ? " apa-indent" : ""}">${esc(r.label)}</td>`
      + AUDIT_COLS.map(([k]) => `<td>${r[k]}</td>`).join("")
      + `<td>${fmtIdx(r.sen)}</td><td>${fmtIdx(r.pre)}</td><td>${fmtIdx(r.jac)}</td></tr>`;
  }).join("");
  const t = a.total;
  return `<table class="apa"><thead><tr><th class="apa-var">Variable</th>`
    + AUDIT_COLS.map(([, l]) => `<th>${l}</th>`).join("") + `<th>SEN</th><th>PRE</th><th>JAC</th></tr></thead>`
    + `<tbody>${bodyRows}<tr class="apa-total"><td class="apa-var">Total</td>`
    + AUDIT_COLS.map(([k]) => `<td>${t[k]}</td>`).join("")
    + `<td>${fmtIdx(t.sen)}</td><td>${fmtIdx(t.pre)}</td><td>${fmtIdx(t.jac)}</td></tr></tbody></table>`;
}
const AUDIT_TITLE = "Audit of the AI-Assisted Extraction: Extracted Values, Human Revisions, and Agreement With the Reviewed Data";
function renderAudit() {
  const box = $("#ds-audit"); if (!box || !AUDIT) return;
  const head = `<div class="ds-card-h">Audit report`;
  if (AUDIT.error) { box.innerHTML = `${head}</div><p class="muted" style="margin:0">The audit report could not be computed.</p>`; return; }
  if (!AUDIT.rows.length) {
    box.innerHTML = `${head}</div><p class="muted" style="margin:0">${AUDIT.n_papers_without_original
      ? "No stored model response for these papers, so there is nothing to compare the reviewed data with."
      : "Nothing extracted yet."}</p>`;
    return;
  }
  box.innerHTML = `${head}
      <span style="margin-left:auto;display:inline-flex;gap:6px">
        <span class="muted" style="font-weight:400;font-size:12.5px;align-self:center">APA-style table:</span>
        <button class="btn btn-ghost btn-sm" id="au-csv">⬇ CSV</button>
        <button class="btn btn-ghost btn-sm" id="au-doc" title="APA-style table with note; opens in Word, prints to PDF">⬇ DOC</button>
        <button class="btn btn-ghost btn-sm" id="au-tex" title="APA-style LaTeX table (booktabs, threeparttable)">⬇ TeX</button></span></div>
    <p class="muted" style="font-size:13px;margin:0 0 10px">What the model extracted and what the review changed, per extraction target. Hover a column for its definition.</p>
    <div class="au-wrap">${auditPageHtml(AUDIT)}</div>
    <details class="au-note"><summary>How this is computed</summary><p>${esc(auditNote(AUDIT))}</p></details>
    ${AUDIT.n_entries_reviewed < AUDIT.n_entries ? `<p class="muted" style="font-size:12.5px;margin:10px 0 0">Only ${AUDIT.n_entries_reviewed} of ${AUDIT.n_entries} entries are verified so far. The indices describe the verified part; verify the rest in <a href="/workspace?dataset=${esc(id)}">Data review</a> to complete the report.</p>` : ""}`;
  const slug = (OV.slug || "dataset");
  $("#au-csv").onclick = () => {
    const q = (v) => `"${String(v == null ? "" : v).replace(/"/g, '""')}"`;
    const lines = [["group", "variable", ...AUDIT_COLS.map(([k]) => k), "sen", "pre", "jac"].join(",")]
      .concat([...AUDIT.rows, { group: "", label: "Total", ...AUDIT.total }].map((r) =>
        [q(r.group || ""), q(r.label), ...AUDIT_COLS.map(([k]) => r[k]), r.sen ?? "", r.pre ?? "", r.jac ?? ""].join(",")));
    saveBlob(`${slug}-audit.csv`, lines.join("\n") + "\n", "text/csv");
  };
  $("#au-tex").onclick = () => saveBlob(`${slug}-audit.tex`, auditTex(AUDIT), "application/x-tex");
  $("#au-doc").onclick = () => {
    const css = "body{font-family:'Times New Roman',serif;font-size:12pt;line-height:1.5;margin:1in}table{border-collapse:collapse;width:100%}"
      + "th,td{padding:3pt 6pt;text-align:center;border:none}th{font-weight:normal;border-top:1.5pt solid #000;border-bottom:.75pt solid #000}"
      + ".apa-var{text-align:left}.apa-indent{padding-left:14pt}.apa-group td{text-align:left}.apa-total td{border-top:.75pt solid #000;border-bottom:1.5pt solid #000}p{margin:6pt 0}";
    const html = `<!doctype html><html><head><meta charset="utf-8"><title>${esc(OV.title || "Audit report")}</title><style>${css}</style></head><body>`
      + `<p><b>Table 1</b></p><p><i>${esc(AUDIT_TITLE)}</i></p>${auditTableHtml(AUDIT)}<p><i>Note.</i> ${esc(auditNote(AUDIT))}</p>`
      + `<p style="font-size:10pt">Dataset: ${esc(OV.title || "")}${OV.published_url ? ` (${esc(OV.published_url)})` : ""}. Schema: ${esc(AUDIT.schema_id || "")}.</p></body></html>`;
    saveBlob(`${slug}-audit.doc`, html, "application/msword");
  };
}
function saveBlob(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name;
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

// Precise timestamp for the history — a date alone can't order same-day edits.
function fmtWhen(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" })
    + " " + d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

const ACT_LABEL = {
  paper_added: ["＋", "added"], edited: ["✎", "edited"], verified: ["✓", "verified"],
  flagged: ["⚑", "flagged"], unverified: ["↺", "reset to unverified"],
  corrected: ["✎", "corrected"],
};

function activityRow(e) {
  const [icon, verb] = ACT_LABEL[e.kind] || ["·", esc(e.kind)];
  const what = e.kind === "paper_added"
    ? esc(e.paper || "a paper")
    : `entry ${e.entry_index} of ${esc(e.paper || "a paper")}`;
  // Show the actual before→after for value edits; that IS the "what changed".
  const changes = (e.changes || []).map((c) =>
    `<div class="act-diff"><code>${esc(c.field_path || "?")}</code> `
    + `<span class="act-from">${esc(JSON.stringify(c.from))}</span> → `
    + `<span class="act-to">${esc(JSON.stringify(c.to))}</span></div>`).join("");
  return `<div class="act-row">
    <span class="act-icon">${icon}</span>
    <div class="act-main">
      <div>${verb} ${what}${e.actor ? ` · <span class="muted">${esc(e.actor)}</span>` : ""}</div>
      ${changes}${e.notes ? `<div class="muted act-note">${esc(e.notes)}</div>` : ""}
    </div>
    <span class="muted act-when">${esc(fmtWhen(e.at))}</span>
  </div>`;
}

let ACT = null;
async function toggleActivity(btn) {
  const host = $("#ds-actbody");
  if (host.innerHTML) { host.innerHTML = ""; btn.textContent = "Show history"; return; }
  btn.disabled = true; host.innerHTML = '<p class="muted">Loading…</p>';
  try {
    ACT = ACT || await api.datasetActivity(id);
    const rows = (ACT.events || []).map(activityRow).join("");
    host.innerHTML =
      `<div class="muted act-head">Created ${esc(fmtWhen(ACT.created_at))}`
      + `${ACT.updated_at ? ` · dataset last edited ${esc(fmtWhen(ACT.updated_at))}` : ""}</div>`
      + (rows || '<p class="muted">No activity recorded yet.</p>');
    btn.textContent = "Hide history";
  } catch (ex) {
    host.innerHTML = `<p class="muted">Couldn’t load the history: ${esc(ex.message)}</p>`;
  } finally { btn.disabled = false; }
}

function stat(num, label, small) {
  return `<div class="stat"><div class="stat-num${small ? " small" : ""}">${esc(String(num))}</div>`
    + `<div class="stat-lbl">${esc(label)}</div></div>`;
}

// where the dataset stands on its way to the datasets repository (the source of truth)
function publishState() {
  if (OV.github_source) return ` · <a href="${esc(OV.published_url)}" target="_blank" rel="noopener">imported from GitHub ↗</a> (read-only)`;
  if (OV.publish_status === "published" && OV.published_url) return ` · <a href="${esc(OV.published_url)}" target="_blank" rel="noopener">published on GitHub ↗</a>${OV.catalogue ? "" : " · not listed here"}`;
  if (OV.publish_status === "pending") return ` · pending review on GitHub${OV.git_pr_url ? ` (<a href="${esc(OV.git_pr_url)}" target="_blank" rel="noopener">pull request ↗</a>)` : ""}${OV.catalogue ? "" : " · GitHub only"}`;
  if (OV.visibility === "public") return " · public here only (not on GitHub yet)";
  return "";
}

// ── publishing details: description, README, keywords, attribution, citation ─────────
// Owners edit them here; everyone else sees them rendered. They travel into the catalogue
// card, the JSON export (metadata) and the README of the GitHub publication.
const chips = (kws) => (kws || []).map((k) => `<span class="kw">${esc(k)}</span>`).join(" ");

function publishingCard() {
  const kws = OV.keywords || [];
  if (!OWNER) {
    if (!OV.description && !OV.readme && !kws.length && !OV.citation) return "";
    return `<div class="ds-card">
      <div class="ds-card-h">About this dataset</div>
      ${OV.description ? `<p class="ds-desc">${esc(OV.description)}</p>` : ""}
      ${kws.length ? `<div class="ds-kws">${chips(kws)}</div>` : ""}
      ${OV.readme ? `<div class="ds-readme md">${renderMarkdown(OV.readme)}</div>` : ""}
      ${OV.citation ? `<div class="ds-cite"><span class="rk">How to cite</span><blockquote id="ds-cite-text">${esc(OV.citation)}</blockquote>
        <button class="btn btn-ghost btn-sm" id="ds-cite-copy">Copy</button></div>` : ""}
    </div>`;
  }
  const named = OV.attribution !== "anonymous";
  return `<div class="ds-card" id="ds-pub">
    <div class="ds-card-h">Publishing details <span class="muted" style="font-weight:400">— shown in the catalogue, the export and the GitHub README</span></div>
    <div class="ds-form">
      <label>One-line description<input id="pd-desc" type="text" maxlength="300" value="${esc(OV.description || "")}" placeholder="What the dataset contains, in one sentence"/></label>
      <label>Keywords <span class="muted">(comma-separated)</span><input id="pd-kw" type="text" value="${esc(kws.join(", "))}" placeholder="meta-analysis, human–AI collaboration, decision tasks"/></label>
      <div class="pd-row"><span class="rk">Published as</span>
        <label class="radio"><input type="radio" name="pd-attr" value="named" ${named ? "checked" : ""}/> ${OV.owner_citation_name ? esc(OV.owner_citation_name) : 'your name <span class="muted">(set a citation name under <a href="/account">Account</a>)</span>'}</label>
        <label class="radio"><input type="radio" name="pd-attr" value="anonymous" ${named ? "" : "checked"}/> Anonymous</label>
      </div>
      <label>Suggested citation <span class="muted">(edit freely; <a href="#" id="pd-cite-reset">reset to the suggested one</a>)</span>
        <textarea id="pd-cite" rows="2">${esc(OV.citation || "")}</textarea></label>
      <label>README <span class="muted">(Markdown: what was extracted, how, caveats, how to use it)</span>
        <textarea id="pd-readme" rows="8" placeholder="## What is in here&#10;…">${esc(OV.readme || "")}</textarea></label>
      <div class="pd-row"><button class="btn btn-primary btn-sm" id="pd-save">Save details</button>
        <button class="btn btn-ghost btn-sm" id="pd-preview">Preview README</button><span class="muted" id="pd-status"></span></div>
      <div class="ds-readme md" id="pd-previewbox" hidden></div>
    </div>
  </div>`;
}

// The suggested citation under another attribution. The server writes "Author (year). Title
// (version n) [Data set]. Metalens. url", or, with no citation name on record, the title first:
// "Title (version n) [Data set]. (year). Metalens. url" (records.dataset_citation). `who` empty
// gives the second form; a citation in neither form is returned as it is.
function citeAs(cite, who) {
  const m = cite.match(/^(?:.+?) \((\d{4})\)\. (.+ \[Data set\])\. (.*)$/) || cite.match(/^()(.+ \[Data set\])\. \((\d{4})\)\. (.*)$/);
  if (!m) return cite;
  const [year, what, rest] = m.length === 4 ? [m[1], m[2], m[3]] : [m[3], m[2], m[4]];
  return who ? `${who} (${year}). ${what}. ${rest}` : `${what}. (${year}). ${rest}`;
}

function wirePublishing() {
  const copy = $("#ds-cite-copy");
  if (copy) copy.onclick = async () => { try { await navigator.clipboard.writeText($("#ds-cite-text").textContent); copy.textContent = "Copied"; } catch { /* clipboard blocked */ } };
  const save = $("#pd-save"); if (!save) return;
  $("#pd-cite-reset").onclick = (e) => { e.preventDefault(); $("#pd-cite").value = OV.citation_suggested || ""; };
  $("#pd-preview").onclick = () => { const b = $("#pd-previewbox"); b.hidden = !b.hidden; if (!b.hidden) b.innerHTML = renderMarkdown($("#pd-readme").value || "*nothing yet*"); };
  document.querySelectorAll('input[name="pd-attr"]').forEach((r) => (r.onchange = () => {
    // the suggested citation depends on the attribution: refresh it unless hand-edited
    if (!OV.citation_custom) $("#pd-cite").value = citeAs(OV.citation_suggested || "", r.value === "anonymous" ? "Anonymous" : (OV.owner_citation_name || ""));
  }));
  save.onclick = async () => {
    save.disabled = true; $("#pd-status").textContent = "saving…";
    const cite = $("#pd-cite").value.trim();
    const body = {
      description: $("#pd-desc").value.trim(),
      keywords: $("#pd-kw").value.split(",").map((k) => k.trim()).filter(Boolean),
      attribution: document.querySelector('input[name="pd-attr"]:checked').value,
      readme: $("#pd-readme").value,
      citation: cite === (OV.citation_suggested || "") ? "" : cite,   // "" = keep the suggested one
    };
    try { await api.updateDatasetMeta(id, body); OV = await api.datasetOverview(id); render(); }
    catch (ex) { $("#pd-status").textContent = "save failed: " + ex.message; save.disabled = false; }
  };
}

function paperRow(d) {
  const name = d.filename || d.title || "(untitled)";
  const meta = d.screened
    ? `screened — no applicable records${d.doi ? " · " + esc(d.doi) : ""}`
    : `${d.n_records} record${d.n_records === 1 ? "" : "s"}`
      + (d.n_verified ? ` · ${d.n_verified} verified` : "")
      + (d.doi ? ` · ${esc(d.doi)}` : "");
  return `<div class="paper-row" data-doc="${esc(d.document_id)}">
    <div class="pr-main">
      <div class="pr-name">${esc(name)}</div>
      <div class="pr-meta muted">${meta}</div>
    </div>
    <div class="pr-actions">
      <a class="btn btn-ghost btn-sm" href="/workspace?doc=${esc(d.document_id)}">Review</a>
      ${OWNER ? `<button class="pr-del" data-doc="${esc(d.document_id)}" title="remove paper">🗑</button>` : ""}
    </div></div>`;
}

// Papers listed more than once (same DOI, else title, else filename) — mirrors the server rule.
function dupGroups() {
  const key = (d) => {
    const doi = String(d.doi || "").trim().toLowerCase().replace(/^https?:\/\/(dx\.)?doi\.org\//, "");
    if (doi) return "doi:" + doi;
    const t = String(d.title || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
    if (t) return "title:" + t;
    const f = String(d.filename || "").toLowerCase().replace(/\.(pdf|json)$/, "");
    return f ? "file:" + f : null;
  };
  const groups = {};
  for (const d of OV.documents || []) { const k = key(d); if (k) (groups[k] ||= []).push(d); }
  return Object.values(groups).filter((g) => g.length > 1);
}

// The owner's button, and a moderator's on a dataset without an owner.
async function removeDuplicates(btn) {
  const n = dupGroups().reduce((k, g) => k + g.length - 1, 0);
  if (!confirm(`Remove ${n} older duplicate cop${n === 1 ? "y" : "ies"}? The newest copy of each paper stays; the older documents and their records are deleted.`)) return;
  btn.disabled = true;
  try { const r = await api.dedupeDataset(id); OV = await api.datasetOverview(id); render(); if (!r.n_removed) alert("Nothing to remove."); }
  catch (ex) { alert("cleanup failed: " + ex.message); btn.disabled = false; }
}

function wireActions() {
  const va = $("#ds-verify-all");
  if (va) va.onclick = async () => {
    const left = (OV.stats.n_records || 0) - (OV.stats.n_verified || 0);
    if (!confirm(`Mark ${left} record${left === 1 ? "" : "s"} as verified in your name? Flagged records stay flagged.`)) return;
    va.disabled = true;
    try {
      const r = await api.verifyAllDataset(id); OV = await api.datasetOverview(id); render();
      alert(`${r.verified} record${r.verified === 1 ? "" : "s"} marked verified · ${r.credibility.label}`);
      // the published copy carries the old badge: the next release (and its publication) carries the new one
      if (OV.publish_status === "published" && r.verified > 0) openReleaseForm();
    }
    catch (ex) { alert("failed: " + ex.message); va.disabled = false; }
  };
  const dd = $("#ds-dedupe");
  if (dd) dd.onclick = () => removeDuplicates(dd);
  const rn = $("#ds-rename"); if (rn) rn.onclick = doRename;
  $("#ds-export").onclick = doExport;

  const sy = $("#ds-sync"); if (sy) sy.onclick = async () => {
    sy.disabled = true;
    try { const r = await api.githubSync(); OV = await api.datasetOverview(id); render();
      if (r.skipped) alert("A sync with the repository is already running. Look again in a few minutes.");
      else if (OV.publish_status !== "published") alert(`Not merged yet (repository checked: ${r.seen} dataset${r.seen === 1 ? "" : "s"} on the main branch).`); }
    catch (ex) { alert(ex.message); sy.disabled = false; }
  };
  $("#ds-del").onclick = async () => {
    if (!confirm("Delete this dataset? Its records become private again (the underlying documents are kept).")) return;
    try { await api.deleteDataset(id); location.href = "/projects"; }
    catch (ex) { alert("delete failed: " + ex.message); }
  };
  body.querySelectorAll(".pr-del").forEach((b) => (b.onclick = async () => {
    if (!confirm("Delete this paper — its records, PDF, and page images? This cannot be undone.")) return;
    try { await api.deleteDocument(b.dataset.doc); OV = await api.datasetOverview(id); render(); }
    catch (ex) { alert("delete failed: " + ex.message); }
  }));
}

// Rename the dataset. The slug stays as it was — it is the published address
// (datasets/<slug>/ in the GitHub repo), so a retitle must not move it.
async function doRename() {
  const next = prompt("Rename this dataset:", OV.title || "");
  if (next === null) return;                      // cancelled
  const title = next.trim();
  if (!title || title === OV.title) return;       // unchanged / empty → nothing to do
  try {
    const r = await api.renameDataset(id, title);
    OV.title = r.title;
    ACT = null;                 // its header carries updated_at, which just moved
    if (OV.kind === "workflow") renderWorkflowDataset(); else render();
  } catch (ex) { alert("rename failed: " + ex.message); }
}

// Publish the dataset to the metalens-datasets GitHub repo as a PR (owner-only).
// The endpoint enqueues when Redis is up (poll the job) or runs synchronously.
// One Publish button, three destinations. GitHub is the source of truth: a pull request in
// the datasets repository, listed in this catalogue once merged (or never, for "GitHub
// only"). "Here only" exists for servers without GitHub configured.
// Grouped by paper: every row carries its record id and the paper it came from.
// The old flat `records: [field_values]` shape dropped both, so a row could not be
// traced back to its source — unusable once a dataset spans more than a paper or two.
async function doExport() {
  try {
    const out = await api.datasetExport(id);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(out, null, 2)], { type: "application/json" }));
    a.download = `${(OV.slug || "dataset")}.json`;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  } catch (e) { alert("export failed: " + e.message); }
}

// Cross-document spreadsheet of every record in the dataset. Cells don't inline the
// PDF (many documents) — a row/cell click deep-links into Data review for that record,
// where the evidence + highlight live.
async function showSpreadsheet() {
  roomy(false);
  body.innerHTML = '<p class="muted">Loading spreadsheet…</p>';
  let rows = [], sub = [];
  try {
    const rowsResp = await api.datasetRows([id]);
    rows = (rowsResp && rowsResp.rows) || [];
    const schemaId = (OV.recipe && OV.recipe.schema_id) || (rows[0] && rows[0].schema_id);
    if (schemaId) {
      try { const s = await api.schema(schemaId); sub = (s.field_defs && s.field_defs.sub_views) || []; }
      catch { /* schema optional — grid falls back to raw column order */ }
    }
  } catch (e) { body.innerHTML = `<p class="muted">Couldn’t load rows: ${esc(e.message)}</p>`; return; }

  const records = rows.map((r, i) => ({
    id: r.record_id, entry_index: i + 1, field_values: r.field_values,
    verification_status: r.verification_status, document_id: r.document_id,
  }));
  body.innerHTML = `<div class="ds-head"><h2 style="margin:0">${esc(OV.title || "Dataset")} — spreadsheet</h2>`
    + `<button class="btn btn-ghost btn-sm" id="ds-back" style="margin-left:auto">← Back to dataset</button></div>`
    + `<div id="ds-grid-host"></div>`;
  $("#ds-back").onclick = render;
  renderGrid($("#ds-grid-host"), {
    records, subViews: sub,
    onRowClick: (rec) => {
      location.href = `/workspace?doc=${encodeURIComponent(rec.document_id || "")}&rec=${encodeURIComponent(rec.id || "")}`;
    },
  });
}

init();
