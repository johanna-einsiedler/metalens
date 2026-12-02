// One small line icon per kind of workflow step, drawn on a 16 × 16 grid in the palette's own
// colour (base.css: .step-ic in a page, .flow-ic inside the flow diagram). A step list, the
// diagram, the dataset page's Workflow panel and the task tiles all take theirs from here.
// Pure strings, no DOM: flow.js imports this file under node in the tests.

const PATHS = {
  // a page with a folded corner and two lines of text: a preset read over the paper
  extract: '<path d="M4 1.75h5.1l2.9 2.9v9.6H4z"/><path d="M9 1.9v2.9h2.9"/><path d="M6.2 8.3h3.6M6.2 11h3.6"/>',
  // one reading of the paper that hands its answer on: an arrow into a bar
  pass: '<path d="M1.75 8h8.5"/><path d="M7.4 4.9 10.5 8l-3.1 3.1"/><path d="M13.75 3.25v9.5"/>',
  // registered code: the function sign
  compute: '<path d="M11.4 3.3c-1.8-.7-3 .1-3.3 1.9L7 11.1c-.3 1.8-1.5 2.5-3.3 1.8"/><path d="M5.2 7.3h5.1"/>',
  // a deterministic check: a tick in a ring
  check: '<circle cx="8" cy="8" r="6.1"/><path d="m5.3 8.3 1.9 1.9 3.6-4"/>',
  // one dataset held against its companion: two arrows that pass each other
  crosscheck: '<path d="M2.2 5.4h11.2"/><path d="m10.6 2.6 2.8 2.8-2.8 2.8"/><path d="M13.8 10.6H2.6"/><path d="m5.4 7.8-2.8 2.8 2.8 2.8"/>',
  // a table derived from the records: the sum sign
  derive: '<path d="M11.6 4.5V3H4.6l4.1 5-4.1 5h7v-1.5"/>',
  // a controlled list of terms: a label
  vocabulary: '<path d="M2.4 2.4h5.3l5.9 5.9-5.3 5.3-5.9-5.9z"/><circle cx="5.5" cy="5.5" r=".9"/>',
  // pages written from the records: an open book
  pages: '<path d="M8 4.3C6.5 3.2 4.6 2.9 2.2 3.3v8.9c2.4-.4 4.3-.1 5.8 1 1.5-1.1 3.4-1.4 5.8-1V3.3c-2.4-.4-4.3-.1-5.8 1z"/><path d="M8 4.3v8.9"/>',
  // steps repeated until a check passes: an arrow coming round
  loop: '<path d="M13.3 8.6A5.4 5.4 0 1 1 11.6 4"/><path d="M12.2 1.6v2.7H9.5"/>',
  // a person looks: an eye
  review: '<path d="M1.3 8S3.8 3.4 8 3.4 14.7 8 14.7 8 12.2 12.6 8 12.6 1.3 8 1.3 8z"/><circle cx="8" cy="8" r="2.1"/>',
  // a frozen, citable version: a closed box
  release: '<path d="M8 1.7 13.7 4.6v6.8L8 14.3l-5.7-2.9V4.6z"/><path d="M2.5 4.7 8 7.5l5.5-2.8"/><path d="M8 7.5v6.6"/>',
};
PATHS.agent = PATHS.extract;
const DOT = '<circle cx="8" cy="8" r="1.6"/>';

// the drawing alone, for a place that is already an SVG (the flow diagram puts it in a <g>)
export function stepIconPaths(kind) { return PATHS[kind] || DOT; }

// the icon as an inline SVG for a page; `title` names the kind for a pointer and a screen reader
export function stepIcon(kind, title) {
  const k = String(kind || "").replace(/[^a-z_-]/gi, "");
  const t = title == null ? "" : String(title).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  return `<svg class="step-ic step-ic-${k}" viewBox="0 0 16 16" width="14" height="14" ${t ? `role="img" aria-label="${t}"` : 'aria-hidden="true"'}>${t ? `<title>${t}</title>` : ""}${stepIconPaths(kind)}</svg>`;
}

export const STEP_KINDS = Object.keys(PATHS);
