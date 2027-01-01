// /methods — the one public inventory: a tile per documented method (a preset with a card).
// A tile says what the method extracts, whether it runs on PDFs here or takes results made
// elsewhere, and in one sentence how it was tested (`tested`, from the preset's `meta.tested`).
// What was built with it is counted only where there is something to count. The steps behind
// a method (its workflow) are on the method's own page, not here. The server filters by brand.
import { api } from "/static/api.js";
import { esc } from "/static/grammar.js";
import { iconSvg } from "/static/dash/icons.js";

const n = (k, w) => `${k} ${w}${k === 1 ? "" : "s"}`;
const name = (a) => [a.given, a.family].filter(Boolean).join(" ");
const by = (authors) => { const xs = (authors || []).map(name); return xs.length <= 2 ? xs.join(" & ") : xs.slice(0, -1).join(", ") + " & " + xs[xs.length - 1]; };
const kws = (list) => ((list || []).length ? `<div class="tile-kws">${list.slice(0, 4).map((k) => `<span class="kw">${esc(k)}</span>`).join("")}</div>` : "");
// the method's preview picture when one ships (static/tiles/presets/<id>.png), else a placeholder sketch
const picture = (p) => (p.tile_url ? `<div class="tile-img"><img src="${esc(p.tile_url)}" alt="" loading="lazy"></div>`
  : `<div class="tile-img"><div class="tile-sketch">${iconSvg("rows_table", {})}</div></div>`);
// how a visitor can use it: on their PDFs, or only with results they already have
const elsewhere = (p) => p.mode === "import" && !p.runs;
const kicker = (p) => (elsewhere(p) ? "For results made elsewhere" : "Runs on your PDFs") + (p.latest ? ` · v${p.latest.number}` : "");
// only what exists: "0 datasets · 0 papers" told a visitor nothing but that the page was empty
const counts = (c) => [[c.datasets, "public dataset"], [c.papers, "paper"], [c.dashboards, "dashboard"]].filter(([k]) => k).map(([k, w]) => n(k, w)).join(" · ");

function tile(p) {
  const built = counts(p.counts || {});
  return `<article class="tile"><a class="tile-a" href="/preset?id=${encodeURIComponent(p.id)}">
    ${picture(p)}
    <div class="tile-body"><span class="tile-k">${kicker(p)}</span>
      <h3 class="tile-h">${esc(p.title || p.id)}</h3>${kws(p.keywords)}
      <p class="tile-p clamp">${esc(p.tagline || p.description || "")}</p>
      ${(p.authors || []).length ? `<p class="tile-by">${esc(by(p.authors))}</p>` : ""}</div></a>
    <div class="tile-foot"><div class="tile-tested${p.tested ? "" : " none"}">${p.tested ? `<b>Tested.</b> ${esc(p.tested)}` : "Not yet tested."}</div>${built ? `<div>${built}</div>` : ""}</div></article>`;
}

async function init() {
  const el = document.querySelector("#method-tiles");
  let data;
  try { data = await api.presetCards(); }
  catch (e) { el.innerHTML = `<p class="muted">Could not load: ${esc(e.message)}</p>`; return; }
  const cards = data.cards || [];
  el.innerHTML = cards.length ? cards.map(tile).join("") : `<p class="muted">No method is documented yet.</p>`;
}
init();
