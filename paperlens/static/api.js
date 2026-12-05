// PaperLens API client — the only module that knows endpoint URLs. Sends the
// anonymous X-Session-Id (browser-minted) and surfaces clean errors.
const SID_KEY = "paperlens_sid";

function sid() {
  let s = localStorage.getItem(SID_KEY);
  if (!s) {
    s = (crypto.randomUUID && crypto.randomUUID()) || String(Math.random()).slice(2);
    localStorage.setItem(SID_KEY, s);
  }
  return s;
}

// Logged-out retention is an idle timeout: every API request refreshes the session's
// last-seen clock server-side (see paperlens/retention.py); nothing to do here.

async function req(path, opts = {}) {
  // opts first: a caller's own headers (content-type) MERGE with the session header
  // rather than replacing it, otherwise every JSON POST would arrive anonymous.
  const r = await fetch(path, {
    credentials: "same-origin",
    ...opts,
    headers: { "X-Session-Id": sid(), ...(opts.headers || {}) },
  });
  if (!r.ok) {
    let msg = r.statusText, detail = null;
    try {
      detail = (await r.json()).detail;
      // a structured detail ({message, errors}) keeps its shape on the error for callers
      // that can show it (the preset editor lists every validation problem)
      msg = (typeof detail === "string" ? detail : detail && detail.message) || msg;
    } catch { /* ignore */ }
    const err = new Error(`${r.status} ${msg}`);
    err.detail = detail;
    throw err;
  }
  const ct = r.headers.get("content-type") || "";
  return ct.includes("json") ? r.json() : r.text();
}

function qs(params) {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) {
    if (v == null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => u.append(k, x));
    else u.set(k, v);
  }
  const s = u.toString();
  return s ? `?${s}` : "";
}

const json = (body) => ({ method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

export const api = {
  search: (f) => req(`/api/search${qs(f)}`),
  facets: (f) => req(`/api/facets${qs(f)}`),
  papersSearch: (f) => req(`/api/papers/search${qs(f)}`),
  datasetsPublic: (q) => req(`/api/datasets/public${qs({ q })}`),
  dataset: (id) => req(`/api/datasets/${id}`),
  datasetOverview: (id) => req(`/api/datasets/${id}/overview`),
  datasetActivity: (id) => req(`/api/datasets/${id}/activity`),
  datasetExport: (id) => req(`/api/datasets/${id}/export`),
  datasetAudit: (id) => req(`/api/datasets/${id}/audit`),
  analysisTemplates: () => req(`/api/analysis/templates`),
  validateDashboard: (datasetId, spec) => req(`/api/dashboards/validate`, json({ dataset_id: datasetId, spec: spec || null })),
  proposeDashboard: (body) => req(`/api/dashboards/propose`, json(body)),
  dashboards: (datasetId) => req(`/api/dashboards${qs({ dataset: datasetId })}`),
  dashboard: (id, view) => req(`/api/dashboards/${id}${qs({ view })}`),          // view: "draft" | "published" (default: the owner's draft, else the public page)
  dashboardTable: (id, unit, view) => req(`/api/dashboards/${id}/table${qs({ unit, view })}`),
  dashboardEvidence: (id, unit, cells, view) => req(`/api/dashboards/${id}/evidence`, json({ unit, cells, view: view || null })),
  publishDashboard: (id, body) => req(`/api/dashboards/${id}/publish`, json(body)),   // {rev, release: N|"latest"|"new", source: "draft"|"published"}
  unpublishDashboard: (id) => req(`/api/dashboards/${id}/unpublish`, { method: "POST" }),
  dashboardUpdatePreview: (id, release, source) => req(`/api/dashboards/${id}/update-preview${qs({ release, source })}`),   // release: N | "latest" | "head"
  createDashboard: (body) => req(`/api/dashboards`, json(body)),
  updateDashboard: (id, body) => req(`/api/dashboards/${id}`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }),
  deleteDashboard: (id) => req(`/api/dashboards/${id}`, { method: "DELETE" }),
  analysisTable: (id, unit, release) => req(`/api/datasets/${id}/analysis${qs({ unit, release })}`),
  analysisEvidence: (id, unit, cells, release) => req(`/api/datasets/${id}/analysis/evidence`, json({ unit, cells, release: release ?? null })),
  // releases: frozen copies of a dataset that published dashboards pin
  releases: (id) => req(`/api/datasets/${id}/releases`),
  pendingRelease: (id) => req(`/api/datasets/${id}/releases/pending`),
  createRelease: (id, body) => req(`/api/datasets/${id}/releases`, json({ notes: "", ...body })),   // {notes, doi, publish}
  // dashboards built outside Metalens, registered on the dataset
  publicDashboards: () => req(`/api/dashboards/public`),
  externalDashboards: (id) => req(`/api/datasets/${id}/external-dashboards`),
  addExternalDashboard: (id, body) => req(`/api/datasets/${id}/external-dashboards`, json(body)),
  checkExternalDashboard: (xid) => req(`/api/external-dashboards/${xid}/check`, { method: "POST" }),
  patchExternalDashboard: (xid, body) => req(`/api/external-dashboards/${xid}`, { ...json(body), method: "PATCH" }),
  pendingExternalDashboards: () => req("/api/external-dashboards/pending"),
  approveExternalDashboard: (xid, approved = true) => req(`/api/external-dashboards/${xid}/approve?approved=${approved}`, { method: "POST" }),
  deleteExternalDashboard: (xid) => req(`/api/external-dashboards/${xid}`, { method: "DELETE" }),
  publishRelease: (id, number, target) => req(`/api/datasets/${id}/publish`, json({ target, release: number })),
  // a release as static files (release.json, tables/, evidence.json): what a dashboard written outside Metalens reads
  vocabularies: (id) => req(`/api/datasets/${id}/vocabularies`),
  vocabulary: (vid) => req(`/api/vocabularies/${vid}`),
  proposeVocabulary: (id, body) => req(`/api/datasets/${id}/vocabularies/propose`, json(body)),
  saveVocabulary: (vid, draft) => req(`/api/vocabularies/${vid}`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(draft) }),
  commitVocabulary: (vid) => req(`/api/vocabularies/${vid}/commit`, { method: "POST" }),
  extendVocabulary: (vid, decisions) => req(`/api/vocabularies/${vid}/extend`, json({ decisions })),
  deleteVocabulary: (vid) => req(`/api/vocabularies/${vid}`, { method: "DELETE" }),
  pagesList: (id) => req(`/api/datasets/${id}/pages`),
  // workflows: the process a dataset is built with, and its runs
  workflows: () => req(`/api/workflows`),
  workflow: (id) => req(`/api/workflows/${encodeURIComponent(id)}`),
  datasetWorkflow: (id) => req(`/api/datasets/${id}/workflow`),
  workflowStep: (datasetId, stepId) => req(`/api/datasets/${encodeURIComponent(datasetId)}/workflow/steps/${encodeURIComponent(stepId)}`),
  workflowPlan: (id, body) => req(`/api/datasets/${id}/workflow/plan`, json(body || {})),
  workflowStart: (id, body) => req(`/api/datasets/${id}/workflow/runs`, json(body || {})),
  workflowRuns: (id) => req(`/api/datasets/${id}/workflow/runs`),
  workflowRun: (rid) => req(`/api/workflow-runs/${rid}`),
  workflowPaper: (rid, formData) => req(`/api/workflow-runs/${rid}/papers`, { method: "POST", body: formData }),   // a PDF of a run that starts on passes
  workflowPassOutputs: (rid, step) => req(`/api/workflow-runs/${rid}/passes/${encodeURIComponent(step)}`),
  workflowSupply: (rid, step, sha, body) => req(`/api/workflow-runs/${rid}/passes/${encodeURIComponent(step)}/${sha}`, json(body)),   // a pass output made outside Metalens
  workflowPassOutput: (rid, step, sha, q) => req(`/api/workflow-runs/${rid}/passes/${encodeURIComponent(step)}/${sha}${q ? `?${new URLSearchParams(q)}` : ""}`),
  workflowResume: (rid, body) => req(`/api/workflow-runs/${rid}/resume`, json(body || {})),
  workflowComplete: (rid, stepId) => req(`/api/workflow-runs/${rid}/complete`, json({ step_id: stepId })),
  workflowCancel: (rid) => req(`/api/workflow-runs/${rid}/cancel`, { method: "POST" }),
  workflowRetry: (rid, body) => req(`/api/workflow-runs/${rid}/retry`, json(body || {})),
  workflowIssues: (rid, step) => req(`/api/workflow-runs/${rid}/issues${step ? `?step=${encodeURIComponent(step)}` : ""}`),
  workflowQueue: (rid, step, coder) => req(`/api/workflow-runs/${rid}/queue/${encodeURIComponent(step)}${coder ? `?coder=${encodeURIComponent(coder)}` : ""}`),
  assignPaper: (rid, body) => req(`/api/workflow-runs/${rid}/assign`, json(body)),      // {step_id, document_id, coders: [user ids]}
  workflowCards: () => req(`/api/workflows/cards`),
  workflowGrammar: () => req(`/api/workflows/grammar`),
  proposeWorkflow: (body) => req(`/api/workflows/propose`, json(body)),                         // {questions, context, feedback?, previous?, use_credits | api_key+model | base_url+model}
  checks: () => req(`/api/checks`),
  presetRules: (id) => req(`/api/presets/${encodeURIComponent(id)}/rules`),
  validateWorkflow: (spec) => req(`/api/workflows/validate`, json({ spec })),
  createWorkflow: (body) => req(`/api/workflows`, json(body)),                                   // {spec, visibility?}
  updateWorkflow: (id, body) => req(`/api/workflows/${encodeURIComponent(id)}`, { ...json(body), method: "PATCH" }),
  deleteWorkflow: (id) => req(`/api/workflows/${encodeURIComponent(id)}`, { method: "DELETE" }),
  workflowCard: (id) => req(`/api/workflows/${encodeURIComponent(id)}/card`),
  workflowStepDoc: (id, stepId) => req(`/api/workflows/${encodeURIComponent(id)}/steps/${encodeURIComponent(stepId)}`),
  createWorkflowRelease: (id, body) => req(`/api/workflows/${encodeURIComponent(id)}/releases`, json({ notes: "", ...(body || {}) })),
  workflowReleaseDoi: (id, n) => req(`/api/workflows/${encodeURIComponent(id)}/releases/${n}/doi`, { method: "POST" }),
  setWorkflow: (id, workflow) => req(`/api/datasets/${id}`, { ...json({ workflow }), method: "PATCH" }),
  // workflow datasets: a workflow over several presets on a dataset of its own, linking one dataset per preset
  createWorkflowDataset: (body) => req(`/api/workflow-datasets`, json(body)),
  myWorkflows: () => req(`/api/workflow-datasets`),
  createProject: (body) => req(`/api/projects`, json(body)),                    // {workflow, title?, datasets?}: a workflow's instance
  myProjects: () => req(`/api/projects`),
  project: (id) => req(`/api/projects/${id}`),
  projectTasks: (id, run) => req(`/api/projects/${id}/tasks${run ? `?run=${encodeURIComponent(run)}` : ""}`),
  assignTaskPaper: (id, srid, body) => req(`/api/projects/${id}/tasks/${srid}/assign`, json(body)),   // {document_id, coders: [user ids]}
  setTaskConfig: (id, step, body) => req(`/api/projects/${id}/tasks/${encodeURIComponent(step)}`, { ...json(body), method: "PATCH" }),   // {coders: N | [emails] | null}
  myTasks: () => req(`/api/me/tasks`),
  projectReleases: (id) => req(`/api/projects/${id}/releases`),
  createProjectRelease: (id, body) => req(`/api/projects/${id}/releases`, json({ notes: "", ...(body || {}) })),   // {notes, allow_stale, override_gates}
  datasetGroup: (id) => req(`/api/datasets/${id}/group`),
  linkGroupRole: (id, body) => req(`/api/datasets/${id}/group/link`, json(body)),
  // derived units: what a workflow's derive steps make, reviewed as drafts
  documentChain: (id) => req(`/api/documents/${id}/chain`),
  derivedList: (id) => req(`/api/datasets/${id}/derived`),
  derivedPlan: (id, step) => req(`/api/datasets/${id}/derived/${encodeURIComponent(step)}/plan`),
  derivedPropose: (id, step, body) => req(`/api/datasets/${id}/derived/${encodeURIComponent(step)}/propose`, json(body || {})),
  derivedReview: (did) => req(`/api/derived/${did}/review`),
  saveDerived: (did, body) => req(`/api/derived/${did}`, { ...json(body), method: "PATCH" }),
  commitDerived: (did) => req(`/api/derived/${did}/commit`, { method: "POST" }),
  deleteDerived: (did) => req(`/api/derived/${did}`, { method: "DELETE" }),
  pagePropose: (id, body) => req(`/api/datasets/${id}/pages/propose`, json(body)),
  pageReview: (pid) => req(`/api/pages/${pid}/review`),
  savePage: (pid, body) => req(`/api/pages/${pid}`, { ...json(body), method: "PATCH" }),
  commitPage: (pid) => req(`/api/pages/${pid}/commit`, { method: "POST" }),
  deletePage: (pid) => req(`/api/pages/${pid}`, { method: "DELETE" }),
  crosscheck: (id, release) => req(`/api/datasets/${id}/crosscheck${release ? `?release=${release}` : ""}`),
  setCompanion: (id, companionId) => req(`/api/datasets/${id}`, { method: "PATCH", headers: { "content-type": "application/json" },
                                                                 body: JSON.stringify({ companion_dataset_id: companionId || "" }) }),
  releaseDoi: (id, number) => req(`/api/datasets/${id}/releases/${number}/doi`, { method: "POST" }),
  releaseExport: async (id, n) => {
    const r = await fetch(`/api/datasets/${id}/releases/${n}/export`, { credentials: "same-origin", headers: { "X-Session-Id": sid() } });
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    const m = /filename="([^"]+)"/.exec(r.headers.get("content-disposition") || "");
    return { blob: await r.blob(), name: m ? m[1] : `release-v${n}.zip` };
  },
  myDatasets: () => req(`/api/datasets`),
  createDataset: (body) => req(`/api/datasets`, json(body)),
  addToDataset: (id, body) => req(`/api/datasets/${id}/add`, json(body)),
  deleteDocument: (id) => req(`/api/documents/${id}`, { method: "DELETE" }),
  forgetSession: () => req(`/api/session/forget`, { method: "POST" }),
  brand: () => req(`/api/brand`),
  datasetDuplicates: (id) => req(`/api/datasets/${id}/duplicates`),
  verifyAllDataset: (id) => req(`/api/datasets/${id}/verify-all`, { method: "POST" }),
  dedupeDataset: (id) => req(`/api/datasets/${id}/dedupe`, { method: "POST" }),
  deleteDataset: (id) => req(`/api/datasets/${id}`, { method: "DELETE" }),
  setDatasetVisibility: (id, visibility) =>
    req(`/api/datasets/${id}`, { method: "PATCH", headers: { "content-type": "application/json" },
                                 body: JSON.stringify({ visibility }) }),
  updateDatasetMeta: (id, body) =>
    req(`/api/datasets/${id}`, { method: "PATCH", headers: { "content-type": "application/json" },
                                 body: JSON.stringify(body) }),
  renameDataset: (id, title) =>
    req(`/api/datasets/${id}`, { method: "PATCH", headers: { "content-type": "application/json" },
                                 body: JSON.stringify({ title }) }),
  publishDataset: (id, body) => req(`/api/datasets/${id}/publish`, json(body || { target: "github+metalens" })),
  paperCoverage: (q) => req(`/api/papers/coverage${qs({ q })}`),
  githubSync: () => req(`/api/github/sync`, { method: "POST" }),
  record: (id) => req(`/api/records/${id}`),
  recordsProvenance: (ids) => req(`/api/records/provenance`, json({ ids })),
  deleteRecord: (id) => req(`/api/records/${id}`, { method: "DELETE" }),
  // the coder's own marks on a paper
  highlights: (docId) => req(`/api/documents/${docId}/highlights`),
  addHighlight: (docId, body) => req(`/api/documents/${docId}/highlights`, json(body)),
  deleteHighlight: (id) => req(`/api/highlights/${id}`, { method: "DELETE" }),
  addRecord: (docId, body) => req(`/api/documents/${docId}/records`, json(body)),
  documents: (f) => req(`/api/documents${qs(f)}`),
  myPapers: () => req(`/api/papers/mine`),
  deletePaper: (sha) => req(`/api/papers/mine/${encodeURIComponent(sha)}`, { method: "DELETE" }),
  checkDuplicates: (hashes, schemaId, presetId) => req(`/api/documents/check-duplicates`,
    json({ hashes, schema_id: schemaId, preset_id: presetId || null })),
  setDocumentField: (docId, key, value) => req(`/api/documents/${docId}/set-field`, json({ key, value })),
  updatePaper: (docId, fields, extra) => req(`/api/documents/${docId}/paper`, { method: "PATCH",   // {fields} whole values, {patch} single cells; extra: fetch options (keepalive)
    headers: { "content-type": "application/json" }, body: JSON.stringify(fields), ...(extra || {}) }),
  documentWithPdf: (id, formData) => req(`/api/documents/${id}/with-pdf`, { method: "POST", body: formData }),   // a reader's own copy of a public dataset's paper, with the PDF they bring
  documentView: (id, coder, task) => req(`/api/documents/${id}/view${qs({ coder, task })}`),   // coder: the owner's look at one coding; task: "<run>:<step>", the document through the task's template
  answers: (docId, body) => req(`/api/documents/${docId}/answers`, json(body)),                  // {task, record_id?, unit, answers}: a coder's answers on one unit
  templates: () => req(`/api/templates`),
  template: (id) => req(`/api/templates/${encodeURIComponent(id)}`),
  // coders: the accounts the owner lets code a dataset, each in a coding of their own
  coders: (id) => req(`/api/datasets/${id}/coders`),
  addCoder: (id, email) => req(`/api/datasets/${id}/coders`, json({ email })),
  removeCoder: (id, userId) => req(`/api/datasets/${id}/coders/${encodeURIComponent(userId)}`, { method: "DELETE" }),
  codedDatasets: () => req(`/api/datasets?coder=1`),
  paperDocuments: (id) => req(`/api/documents/${id}/paper-documents`),   // this paper's documents, one per preset
  recordEvents: (id) => req(`/api/records/${id}/events`),
  // `bands` ("y0:y1,…", image pixels of `page`) restricts the search to the cited table row(s)
  locateValue: (id, value, page, bands, opts) =>
    req(`/api/documents/${id}/locate?value=${encodeURIComponent(value)}&page=${page}${bands ? `&bands=${encodeURIComponent(bands)}` : ""}`
      + `${(opts && opts.anchor ? [].concat(opts.anchor) : []).map((a) => `&anchor=${encodeURIComponent(a)}`).join("")}${opts && opts.pageOnly ? "&page_only=true" : ""}`),
  // the PDF pane's search box: every page `q` is printed on, with the box of each hit
  searchPdf: (id, q) => req(`/api/documents/${id}/search?q=${encodeURIComponent(q)}`),
  pdfText: (id) => req(`/api/documents/${id}/text`),
  // the model's verbatim response as stored at extraction time; null when none was kept
  rawResponse: async (id) => {
    const r = await fetch(`/api/documents/${id}/raw`, { credentials: "same-origin", headers: { "X-Session-Id": sid() } });
    return r.ok ? r.text() : null;
  },
  documentText: (id, page) =>
    req(`/api/documents/${id}/text${page != null ? `?page=${page}` : ""}`),
  aggregate: (body) => req(`/api/aggregate`, json(body)),
  verify: (id, body, extra) => req(`/api/records/${id}/verify`, { ...json(body), ...(extra || {}) }),   // extra: fetch options (keepalive)
  views: () => req(`/api/views`),
  viewData: (id) => req(`/api/views/${id}/data`),
  viewGet: (id) => req(`/api/views/${id}`),
  createView: (body) => req(`/api/views`, json(body)),
  datasetRows: (datasetIds) => req(`/api/datasets/rows${qs({ dataset: datasetIds })}`),
  schema: (id) => req(`/api/schemas/${encodeURIComponent(id)}`),
  presets: (usage) => req(`/api/presets${usage ? `?usage=${encodeURIComponent(usage)}` : ""}`),
  ingest: (body) => req(`/api/ingest`, json(body)),                    // JSON only, no PDF
  myPresets: () => req(`/api/presets/mine`),
  presetPrompt: (id) => req(`/api/presets/${id}/prompt`),
  presetProject: (id, body) => req(`/api/presets/${id}/project`, json(body || {})),   // the project a preset's papers run in (a preset a workflow makes)
  presetDetail: (id) => req(`/api/presets/${encodeURIComponent(id)}/detail`),
  presetCards: () => req(`/api/presets/cards`),
  presetCard: (id) => req(`/api/presets/${encodeURIComponent(id)}/card`),
  createPresetRelease: (id, body) => req(`/api/presets/${encodeURIComponent(id)}/releases`, json({ notes: "", ...(body || {}) })),
  presetReleaseDoi: (id, n) => req(`/api/presets/${encodeURIComponent(id)}/releases/${n}/doi`, { method: "POST" }),
  createPreset: (body) => req(`/api/presets`, json(body)),
  validatePreset: (spec) => req(`/api/presets/validate`, json({ spec })),
  renderPreset: (id, params) => req(`/api/presets/${encodeURIComponent(id)}/render`, json({ params: params || {} })),
  updatePreset: (id, body) => req(`/api/presets/${encodeURIComponent(id)}`,
    { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }),
  deletePreset: (id) => req(`/api/presets/${encodeURIComponent(id)}`, { method: "DELETE" }),
  buildPresetPrompt: (body) => req(`/api/build-preset-prompt`, json(body)),
  models: () => req(`/static/models.json`),
  testKey: (body) => req(`/api/providers/test`, json(body)),
  extract: (formData) => req(`/api/extract`, { method: "POST", body: formData }),
  ingestPdf: (formData) => req(`/api/ingest-pdf`, { method: "POST", body: formData }),
  job: (id) => req(`/api/jobs/${id}`),
  // Wait for a queued job: its result once it succeeds; an Error when it fails or the wait runs
  // out. A blip in the poll itself (the network, a 503 from the queue) is retried, not fatal.
  waitJob: async (id, { every = 2000, tries = 900 } = {}) => {
    for (let i = 0; i < tries; i++) {
      await new Promise((r) => setTimeout(r, every));
      let st; try { st = await req(`/api/jobs/${id}`); } catch { continue; }
      if (st.success === true) return st.result;
      if (st.success === false) throw new Error(st.error || "the job failed");
    }
    throw new Error("timed out — is the worker running?");
  },
  retryJob: (id) => req(`/api/jobs/${id}/retry`, { method: "POST" }),
  cancelJob: (id) => req(`/api/jobs/${id}/cancel`, { method: "POST" }),
  me: () => req(`/api/auth/me`).catch(() => null),
  credits: () => req(`/api/credits`),
  extractionConfig: () => req(`/api/extraction-config`),
  login: (email, password) => req(`/api/auth/login`, json({ email, password })),
  register: (email, password) => req(`/api/auth/register`, json({ email, password })),
  logout: () => req(`/api/auth/logout`, { method: "POST" }),
  updateProfile: (body) => req(`/api/auth/me`, { method: "PATCH",
    headers: { "content-type": "application/json" }, body: JSON.stringify(body) }),
  changePassword: (body) => req(`/api/auth/password`, json(body)),
  deleteAccount: () => req(`/api/auth/me`, { method: "DELETE" }),
};
