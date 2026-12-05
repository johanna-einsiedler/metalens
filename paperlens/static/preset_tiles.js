// The preset inventory as tiles: one card per curated preset (a preset with a card), with its
// latest release and DOI, its authors, the workflows it is a part of (Metalens only: MASEMiner's
// menu has no Workflows), and counts of what was built with it. The Workflows page
// shows them under the workflows ("Extraction Presets"); the Presets page of a product that
// keeps one (MASEMiner) shows them alone. The server already filtered by brand.
import { api } from "/static/api.js";
import { esc } from "/static/grammar.js";
import { iconSvg } from "/static/dash/icons.js";
const n = (k, w) => `${k} ${w}${k === 1 ? "" : "s"}`;
const name = (a) => [a.given, a.family].filter(Boolean).join(" ");
const by = (authors) => { const xs = (authors || []).map(name); return xs.length <= 2 ? xs.join(" & ") : xs.slice(0, -1).join(", ") + " & " + xs[xs.length - 1]; };
const kws = (list) => ((list || []).length ? `<div class="tile-kws">${list.slice(0, 4).map((k) => `<span class="kw">${esc(k)}</span>`).join("")}</div>` : "");
// the preset's preview picture when one ships (static/tiles/presets/<id>.png), else a placeholder sketch
const picture = (p) => (p.tile_url ? `<div class="tile-img"><img src="${esc(p.tile_url)}" alt="" loading="lazy"></div>`
  : `<div class="tile-img"><div class="tile-sketch">${iconSvg("rows_table", {})}</div></div>`);
const kicker = (p) => p.latest
  ? `Preset · v${p.latest.number}${p.latest.doi ? ` · DOI ${esc(p.latest.doi)}` : ""}`
  : `Preset · unreleased · <code>${esc(p.schema_id || "")}</code>`;
const counts = (c) => [n(c.datasets, "dataset"), n(c.records, "record"), n(c.papers, "paper"), n(c.dashboards, "dashboard")].join(" · ");
const list = (xs) => (xs.length <= 2 ? xs.join(" and ") : xs.slice(0, -1).join(", ") + " and " + xs[xs.length - 1]);
// "Part of the workflow X": a preset is one step of a workflow, never a thing beside it
export const partOf = (workflows) => ((workflows || []).length
  ? `<div class="tile-part ml-only">Part of the workflow${workflows.length === 1 ? "" : "s"} ${list(workflows.map((w) => `<a href="/workflow?id=${encodeURIComponent(w.id)}">${esc(w.title || w.id)}</a>`))}</div>` : "");

export function presetTile(p) {
  return `<article class="tile${p.hidden ? " tile-hidden" : ""}"><a class="tile-a" href="/preset?id=${encodeURIComponent(p.id)}">
    ${picture(p)}
    <div class="tile-body"><span class="tile-k">${kicker(p)}${p.hidden ? ` <span class="tile-new">builder-only</span>` : ""}${p.mode === "import" && !p.runs ? ` <span class="tile-new">import schema</span>` : ""}</span>
      <h3 class="tile-h">${esc(p.title || p.id)}</h3>${kws(p.keywords)}
      <p class="tile-p clamp">${esc(p.tagline || p.description || "")}</p>
      ${(p.authors || []).length ? `<p class="tile-by">${esc(by(p.authors))}</p>` : ""}</div></a>
    <div class="tile-foot">${partOf(p.workflows)}${counts(p.counts || { datasets: 0, records: 0, papers: 0, dashboards: 0 })}${p.runs ? ` · ${p.runs.calls} model call${p.runs.calls === 1 ? "" : "s"} per paper` : p.mode === "import" ? " · data produced outside Metalens" : ""}</div></article>`;
}

// fill `el` with the tiles of every curated preset this brand offers
export async function renderPresetTiles(el) {
  if (!el) return;
  let data;
  try { data = await api.presetCards(); }
  catch (e) { el.innerHTML = `<p class="muted">Could not load: ${esc(e.message)}</p>`; return; }
  const cards = data.cards || [];
  el.innerHTML = cards.length ? cards.map(presetTile).join("") : `<p class="muted">No preset is documented yet.</p>`;
}
