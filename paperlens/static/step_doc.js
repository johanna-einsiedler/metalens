// One step of a workflow explained (GET /api/workflows/<id>/steps/<step>): what it does, what a
// check looks at, how it works, the preset it runs, then its prompts and its Python, each
// folded. Shared by the workflow page (the panel under the diagram) and a preset's page (the
// steps a preset runs).
import { esc } from "/static/grammar.js";

// a fold: a line to click that opens what is under it (a prompt, a script, a check's description)
export const fold = (summary, inner) => `<details class="wc-fold"><summary>${summary}</summary>${inner}</details>`;

export function stepDocBody(d) {
  const prompts = (d.prompts || []).map((p) => fold(`${esc(p.title)}${p.note ? ` <span class="muted">· ${esc(p.note)}</span>` : ""}`, `<pre class="wc-pre">${esc(p.text)}</pre>`)).join("");
  const code = (d.code || []).map((c) => fold(`${esc(c.title)}${c.note ? ` <span class="muted">· ${esc(c.note)}</span>` : ""}`,
    `<pre class="wc-pre wc-code">${esc(c.source)}</pre><p class="wc-from muted">From ${c.url ? `<a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.file)}</a>` : `<code>${esc(c.file || "")}</code>`}, where the whole file is.</p>`)).join("");
  const rules = (d.rules || []).length ? fold("The rules", `<pre class="wc-pre wc-code">${esc(JSON.stringify(d.rules, null, 2))}</pre>`) : "";
  return `${d.what ? `<h4>What it does</h4><p>${esc(d.what)}</p>` : ""}
    ${(d.contains || []).length ? `<h4>What it checks</h4><ul class="wc-how">${d.contains.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    ${(d.how || []).length ? `<h4>How it works</h4><ul class="wc-how">${d.how.map((h) => `<li>${esc(h)}</li>`).join("")}</ul>` : ""}
    ${d.preset ? `<p class="wc-doc-preset">Preset: <a href="${esc(d.preset.url)}">${esc(d.preset.title)}</a></p>` : ""}
    ${prompts}${code}${rules}`;
}
