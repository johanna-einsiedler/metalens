"""The web application: every page and every `/api/...` endpoint of Metalens and MASEMiner.

One FastAPI app serves both products; the Host header picks the brand (`brands.py`). This file
only routes: each endpoint checks who is asking (`current_principal`: an account, or an anonymous
browser session), calls the module that does the work, and shapes the answer. The sections, in
order (search for the `# ── name` rules):

  pages                     the static HTML pages, and redirects for retired addresses
  artifacts                 page images and PDFs, served to their owner only
  extraction and documents  upload, extract, read, edit; the coder's marks
  datasets, releases        saved collections of papers and their frozen, citable copies
  vocabularies, derived     harmonised columns; a workflow's drafted units
  workflows                 the declared process behind a dataset, and its runs
  dashboards, views         charts over a dataset or a release
  catalog                   search across the public datasets
  verification, coders      review events, the credibility badge, who may code
  accounts                  sign-in, API keys, credits
  presets, projects, chains the method inventory, a workflow's instances, pass outputs

Browser-side API keys and the anonymous flow work throughout: nothing here requires an account
unless the endpoint says so.
"""
from __future__ import annotations

from typing import Any, AsyncIterator, Generator

import base64
import contextlib
import json
import dataclasses
import hashlib
import hmac
import os
import sys
import time
import uuid

import psycopg

from fastapi import (Cookie, Depends, FastAPI, File, Form, Header, HTTPException, Request,
                     Query, Response, UploadFile)
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import admins, auth, brands, credits, enrich, extract, localmode, presets, providers, quotes, records, storage, worker, retention, chain, preset_spec
from .ingest import ingest
from .principal import Principal

_SESSION_COOKIE = "pl_session"



def _migrate_on_startup() -> None:
    """Apply the idempotent schema (schema.sql via init_db) when the app boots, so a deploy
    is self-migrating even if the platform's release_command didn't run. Best-effort: a
    migration hiccup must never stop the app from starting."""
    try:
        conn = records.connect()
        try:
            records.init_db(conn)
            # a preset file edited since a row was minted: its wording and display reach the row
            done = records.refresh_stored_presets(conn)
            if done:
                print(f"[presets] refreshed the wording and display of {len(done)} stored schema row(s): {', '.join(done)}", file=sys.stderr, flush=True)
        finally:
            conn.close()
    except Exception as exc:   # pragma: no cover - migration is best-effort
        import logging
        logging.getLogger("paperlens").warning("startup init_db skipped: %s", exc)
    try:                       # fill the request pool so the first visitor doesn't wait for it
        records.warm_pool()
    except Exception as exc:   # pragma: no cover - requests fall back to direct connections
        import logging
        logging.getLogger("paperlens").warning("db pool did not fill at startup: %s", exc)


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Start-up (migrate, fill the connection pool) and shut-down (close the pool)."""
    _migrate_on_startup()
    yield
    records.close_pool()


app = FastAPI(title="Metalens", version="2.0.0", lifespan=_lifespan)

# ── beta gate ────────────────────────────────────────────────────────────────
# A single shared-password HTTP Basic Auth in front of the WHOLE site (beta
# testing). Reads PAPERLENS_BASIC_PASSWORD per request, so it's a complete no-op
# when unset — local dev and the test-suite are untouched. `/healthz` is exempt
# so Fly's health checks (which send no credentials) still pass.
_GATE_EXEMPT = frozenset({"/healthz"})


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.get("/api/health/db")
def health_db() -> dict:
    """The database pool's counters (``records.pool_stats``) and a round trip's time, for finding
    out where a slow site spends its time. ``pool`` is null when pooling is off."""
    import time
    t0 = time.perf_counter()
    with records.pooled() as db:
        db.execute("SELECT 1").fetchone()
    return {"ok": True, "round_trip_ms": round((time.perf_counter() - t0) * 1000, 1), "pool": records.pool_stats()}


@app.middleware("http")
async def _canonical_host(request, call_next):
    """``www.`` → the bare host, permanently. Fly serves whatever hostname points at it, so
    without this both spellings would answer and split links, sessions and search results.
    ``paper.`` is the address the earlier application answered on; the MASEMiner manuscript
    cites it, so it lands on the same page of this one."""
    host = (request.headers.get("host") or "").split(":")[0]
    alias = next((a for a in ("www.", "paper.") if host.startswith(a)), None)
    if alias and request.method in ("GET", "HEAD"):
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme   # behind Fly's proxy
        return Response(status_code=301, headers={"Location": str(request.url.replace(scheme=scheme, netloc=host[len(alias):]))})
    return await call_next(request)


@app.middleware("http")
async def _beta_password_gate(request, call_next):
    password = os.environ.get("PAPERLENS_BASIC_PASSWORD")
    if password and request.url.path not in _GATE_EXEMPT:
        expected_user = os.environ.get("PAPERLENS_BASIC_USER", "beta")
        ok = False
        header = request.headers.get("authorization", "")
        if header.startswith("Basic "):
            try:
                user, _, supplied = base64.b64decode(header[6:]).decode("utf-8").partition(":")
                ok = (hmac.compare_digest(user, expected_user)
                      and hmac.compare_digest(supplied, password))
            except Exception:
                ok = False
        if not ok:
            realm = brands.resolve(request.headers.get("host")).title
            return Response(status_code=401,
                            headers={"WWW-Authenticate": f'Basic realm="{realm} beta"'})
    return await call_next(request)


_STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")


class _RevalidateStatic(StaticFiles):
    """Serve static assets with ``Cache-Control: no-cache`` so browsers always
    REVALIDATE before reusing a cached copy. This is a no-build ES-module front
    end: ``extract.js`` et al. are loaded by url with no content hash, so without
    this header browsers apply *heuristic* freshness and keep serving a stale
    module after a code change — you then see a fresh ``/api`` response (new
    preset title) alongside old JS behaviour (old routing). ``no-cache`` still
    lets the ETag/Last-Modified do their job: unchanged files come back as a
    cheap 304, changed files are re-fetched. (In prod behind a CDN you'd instead
    hash filenames + long-cache; here correctness during iteration wins.)"""

    async def get_response(self, path: str, scope):  # type: ignore[override]
        resp = await super().get_response(path, scope)
        resp.headers.setdefault("Cache-Control", "no-cache")
        return resp


app.mount("/static", _RevalidateStatic(directory=_STATIC_DIR), name="static")

# Locally-stored artifacts (PDFs / page images) are served by the OWNER-GATED
# `/artifacts/{key}` route below — never a public mount — so dev mirrors prod's
# private access model. In prod the S3/R2 backend returns short-TTL presigned urls.


def _page(name: str) -> FileResponse:
    # Same revalidation contract for the HTML shells that import those modules.
    return FileResponse(os.path.join(_STATIC_DIR, name),
                        headers={"Cache-Control": "no-cache"})


def brand(request: Request) -> brands.Brand:
    """The product surface this request belongs to (Host header, or PAPERLENS_BRAND)."""
    return brands.resolve(request.headers.get("host"))


@app.get("/")
def landing(b: brands.Brand = Depends(brand)) -> FileResponse:
    """Public entry — the brand's own landing page."""
    return _page(b.landing)


@app.get("/maseminer")
def maseminer_landing() -> FileResponse:
    """The MASEMiner landing, reachable on every host (its own host serves it at /)."""
    return _page("maseminer.html")


@app.get("/api/version")
def version_info() -> dict:
    """What to cite: engine version + commit, and each built-in preset's content-addressed
    schema id (the data contract a run was made under)."""
    from . import __version__, preset_spec
    return {"version": __version__, "git_sha": _git_sha(),
            "presets": {pid: preset_spec.schema_id(spec) for pid, spec in presets.load_all().items()},
            "local_mode": localmode.enabled()}


def _git_sha() -> str | None:
    sha = os.environ.get("PAPERLENS_GIT_SHA")
    if sha:
        return sha
    head = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".git", "HEAD")
    try:
        ref = open(head).read().strip()
        if ref.startswith("ref: "):
            return open(os.path.join(os.path.dirname(head), ref[5:])).read().strip()[:12]
        return ref[:12]
    except OSError:
        return None


@app.get("/api/brand")
def brand_info(b: brands.Brand = Depends(brand)) -> dict:
    """Public, no DB: what the page chrome needs — title, logo, nav, links, default preset."""
    return b.as_json()


@app.get("/pages")
def pages_page() -> FileResponse:
    """Owner: a dataset's living pages — proposed by one model call, reviewed as changes."""
    return _page("pages.html")


@app.get("/vocabulary")
def vocabulary_page() -> FileResponse:
    """Owner: harmonise a column of a dataset into concepts (an optional, separate feature)."""
    return _page("vocabulary.html")


@app.get("/dashboards")
def dashboards_page() -> FileResponse:
    """Public: every published dashboard — built in Metalens or registered from elsewhere."""
    return _page("dashboards.html")


@app.get("/catalog")
def catalog() -> FileResponse:
    """The published datasets, one card each (records are read inside a dataset)."""
    return _page("catalog.html")


@app.get("/extract")
def extract_page() -> FileResponse:
    """The extraction workflow — pick a task, supply a browser-side key, upload a PDF."""
    return _page("extract.html")


@app.get("/import")
def import_page() -> FileResponse:
    """Import pre-computed extractions (JSON) + their source PDFs into the viewer."""
    return _page("import.html")


@app.get("/workspace")
def workspace() -> FileResponse:
    """PDF + highlight overlays alongside the extracted records (verify / edit-in-place)."""
    return _page("workspace.html")


@app.get("/observatory")
@app.get("/builder")
@app.get("/analysis")
def retired_pages() -> RedirectResponse:
    """The first dashboard pages (observatory, builder, analysis) were replaced by the
    dashboard builder (/compose, /dashboard); old links land on the start page."""
    return RedirectResponse("/", status_code=307)


@app.get("/projects")
def projects_page() -> FileResponse:
    """My Workspace: the signed-in hub listing the user's datasets + analyses."""
    return _page("projects.html")


@app.get("/project")
def project_page() -> FileResponse:
    """A project (?id=…): the workflow's instance — its datasets, people, runs, review tasks and
    releases. The same page as a dataset's, drawn for a project (paperlens/projects.py)."""
    return _page("dataset.html")


def _page_db():
    """get_db for the page routes above its definition: resolved when a request arrives."""
    yield from get_db()


@app.get("/dataset", response_model=None)
def dataset_page(slug: str | None = None, id: str | None = None, db=Depends(_page_db)) -> FileResponse | RedirectResponse:
    """Dataset overview (?id=…): recipe + stats + papers (add / delete / review). ``?slug=`` (what
    release files link to: a slug survives the copy to another Metalens server, an id does not)
    redirects to the dataset's id here; the page's own gate decides what the reader may see."""
    if slug and not id:
        d = records.dataset_by_slug(db, slug)
        if d:
            return RedirectResponse(f"/dataset?id={d['id']}", status_code=307)
    return _page("dataset.html")


@app.get("/derived")
def derived_page() -> FileResponse:
    """A dataset's derived units: the drafts a workflow's derive steps propose, reviewed row by row."""
    return _page("derived.html")


@app.get("/methods")
def methods_page() -> FileResponse:
    """Public: the methods — one card per documented preset: what it extracts, how it was
    tested, how to cite it. The one inventory of both products."""
    return _page("methods.html")


@app.get("/workflows")
@app.get("/presets")
def old_inventories() -> RedirectResponse:
    """The Workflows and Presets inventories became the Methods page; links and citations to
    the old addresses land there."""
    return RedirectResponse("/methods", status_code=307)


@app.get("/workflow")
def workflow_page() -> FileResponse:
    """The public card of a curated workflow (?id=), or a user workflow's page."""
    return _page("workflow.html")


@app.get("/workflow-editor")
def workflow_editor_page() -> FileResponse:
    """The editor: a new workflow, one of the user's own (?id=), or a bundled one to copy."""
    return _page("workflow_editor.html")


@app.get("/preset")
def preset_page() -> FileResponse:
    """Public card of a curated preset (?id=…); the editor with ?edit=1, or without an id (new)."""
    return _page("preset.html")


@app.get("/compose")
def compose_page(dataset: str | None = None, dashboard: str | None = None) -> RedirectResponse:
    """The composer became the edit mode of the dashboard page; old links keep working."""
    from urllib.parse import urlencode
    q = {"id": dashboard, "edit": 1} if dashboard else {"dataset": dataset or "", "edit": 1}
    return RedirectResponse(f"/dashboard?{urlencode(q)}", status_code=307)


@app.get("/dashboard")
def dashboard_page() -> FileResponse:
    """A dashboard over a dataset's analysis table: D3 blocks whose every mark traces back to
    its paper, extraction, verification status and evidence quote."""
    return _page("dashboard.html")


@app.get("/validation")
def validation_page() -> FileResponse:
    """Public: the test results of the documented methods on one page, with their limits."""
    return _page("validation.html")


@app.get("/about")
def about_page() -> FileResponse:
    """What Metalens is, how a value gets from a paper into a dashboard, and what may be done with it."""
    return _page("about.html")


@app.get("/faq")
def faq_page() -> FileResponse:
    """What happens to API keys, PDFs and extracted data; legal access; publishing."""
    return _page("faq.html")


@app.get("/account")
def account_page() -> FileResponse:
    """Account settings: citation name, password, API keys (browser-only), delete."""
    return _page("account.html")


def get_db() -> Generator:
    with records.pooled() as conn:
        yield conn


def principal(
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
    pl_session: str | None = Cookie(default=None),
    db=Depends(get_db),
) -> Principal:
    """Resolve the acting principal: anonymous via X-Session-Id, authenticated via
    the session cookie (Phase 2). Both coexist — logged-out flow is unchanged."""
    if localmode.enabled():                # one machine, one owner: every request is them
        return Principal(session_id=x_session_id, user_id=localmode.local_user_id())
    user_id = auth.resolve_session(db, pl_session)
    try:                                   # activity clock for logged-out retention; never fatal
        retention.touch(db, x_session_id, user_id)
    except Exception:  # noqa: BLE001
        pass
    return Principal(session_id=x_session_id, user_id=user_id)


def principal_brief(
    x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
    pl_session: str | None = Cookie(default=None),
) -> Principal:
    """The acting principal for a handler that must not hold a database connection across
    slow work (a model call, tens of seconds). ``principal`` shares the request's pooled
    connection, which FastAPI keeps until the handler returns — so a handler that depends on
    it holds a connection for the whole call, and ten such calls exhaust the pool. This one
    borrows a connection only to resolve the session and hands it straight back; the handler
    then borrows its own, briefly, with ``records.pooled()`` around each database phase."""
    with records.pooled() as db:
        return principal(x_session_id, pl_session, db)


def _refund_credit(who: Principal, model: str, reason: str) -> None:
    """Give a credit back after a failed model call, on a connection borrowed for just that."""
    with records.pooled() as db:
        credits.refund(db, who.user_id, model=model, reason=reason)


def _no_accounts_locally() -> None:
    if localmode.enabled():
        raise HTTPException(status_code=404, detail="Accounts do not exist in local mode.")


@app.post("/api/session/forget")
def session_forget(who: Principal = Depends(principal), db=Depends(get_db)) -> dict:
    """'Delete my data now' for a logged-out session: everything the anonymous session
    owns goes immediately (a signed-in user's rows are never touched)."""
    if who.user_id or not who.session_id:
        return {"deleted": False, "reason": "signed in — delete papers from your workspace"}
    out = retention.forget_session(db, who.session_id)
    retention.remove_orphans(db, storage.get_store())
    return {"deleted": True, **out}


# ── owner-gated artifact serving (replaces the old public StaticFiles mount) ──
def _secret() -> bytes:
    """PAPERLENS_SECRET signs artifact URLs and salts the trial hashes. A dev checkout may run
    without one; a deployment that stores blobs in S3/R2 or sets secure cookies may not."""
    s = os.environ.get("PAPERLENS_SECRET", "")
    if not s:
        prod = os.environ.get("PAPERLENS_STORAGE", "local").lower() == "s3" or os.environ.get("PAPERLENS_SECURE_COOKIES") == "1"
        if prod:
            raise RuntimeError("PAPERLENS_SECRET is not set: `fly secrets set PAPERLENS_SECRET=$(openssl rand -hex 32)`.")
        s = "dev-artifact-secret"
    return s.encode()


_ARTIFACT_SECRET = _secret()


def _sign_artifact(doc_id: str, ttl: int = 3600) -> str:
    """A short-lived capability token so an anonymous owner's <img> tags (which
    can't send X-Session-Id) can fetch their own local page images."""
    exp = int(time.time()) + ttl
    mac = hmac.new(_ARTIFACT_SECRET, f"{doc_id}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]
    return f"{exp}.{mac}"


def _verify_artifact(doc_id: str, token: str | None) -> bool:
    try:
        exp_s, mac = (token or "").split(".", 1)
        exp = int(exp_s)
    except ValueError:
        return False
    if exp < time.time():
        return False
    good = hmac.new(_ARTIFACT_SECRET, f"{doc_id}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(mac, good)


def _doc_id_from_key(key: str) -> str | None:
    parts = key.split("/")
    if len(parts) == 2 and parts[0] == "pdf" and parts[1].endswith(".pdf"):
        return parts[1][:-4]
    if len(parts) == 3 and parts[0] == "pages":
        return parts[1]
    return None


@app.get("/artifacts/{key:path}")
def artifact(key: str, t: str | None = None, db=Depends(get_db),
             who: Principal = Depends(principal)) -> Response:
    """Owner-gated serving of locally-stored PDFs / page images. Authorized by a
    signed token (minted in document_view) OR by the principal owning the doc."""
    doc_id = _doc_id_from_key(key)
    if doc_id is None:
        raise HTTPException(status_code=404, detail="Not found.")
    if not (_verify_artifact(doc_id, t) or records.is_document_owner(db, doc_id, who)):
        raise HTTPException(status_code=403, detail="Not authorized.")
    store = storage.get_store()
    if not store.exists(key):
        raise HTTPException(status_code=404, detail="Not found.")
    media = "application/pdf" if key.endswith(".pdf") else "image/jpeg"
    return Response(content=store.get(key), media_type=media)


class IngestBody(BaseModel):
    result: Any                       # canonical JSON (object or stringified)
    schema_id: str | None = None
    source_job_id: str | None = None
    dataset_id: str | None = None     # add the document to this (owned) dataset
    # Re-importing a corrected JSON for a paper already uploaded: take the PDF from that
    # (owned) document so page images and highlights carry over — a replace must never
    # lose the PDF just because the JSON came alone.
    pdf_from_document_id: str | None = None
    run_id: str | None = None         # a paper of a workflow run's supplied step
    step_id: str | None = None


def _refresh_row_from_file(db, schema_id: str | None) -> None:
    """At import or extraction: the stored row of this schema id takes the preset file's wording
    and display (a no-op when the file has moved to another contract)."""
    if not schema_id:
        return
    try:
        meta = presets.get(schema_id.partition("@")[0], db)
        if meta and not meta.get("legacy") and meta.get("schema_id") == schema_id and meta.get("spec"):
            records.refresh_schema_wording(db, schema_id, meta["spec"])
    except Exception:  # noqa: BLE001 - never fail an import over it
        pass


@app.post("/api/ingest")
def ingest_endpoint(body: IngestBody, db=Depends(get_db),
                    who: Principal = Depends(principal)) -> dict:
    if body.dataset_id and not records.is_dataset_owner(db, body.dataset_id, who):
        raise HTTPException(status_code=403, detail="You don't own that dataset.")
    if body.pdf_from_document_id:
        if not records.is_document_owner(db, body.pdf_from_document_id, who):
            raise HTTPException(status_code=403, detail="Not your document.")
        key = storage.pdf_key(body.pdf_from_document_id)
        store = storage.get_store()
        if store.exists(key):
            fn = db.execute("SELECT filename FROM extraction_document WHERE id = %s::uuid",
                            (body.pdf_from_document_id,)).fetchone()
            return _ingest_with_pdf(db, who, store.get(key), body.result, body.schema_id,
                                    body.dataset_id, filename=fn[0] if fn else None,
                                    run_id=body.run_id, step_id=body.step_id)
        # no stored PDF on the old copy either → plain JSON import below
    run = presets.resolve_run(db, schema_id=body.schema_id)
    try:
        res = ingest(body.result, entries_key=run.entries_key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if run.schema_id:
        with db.transaction():
            records.upsert_schema(db, run.schema_id, run.field_defs)
        _refresh_row_from_file(db, run.schema_id)
    doc_id = records.persist(
        db, res, schema_id=run.schema_id, source_job_id=body.source_job_id,
        session_id=who.session_id, owner_user_id=who.user_id,
    )
    try:      # keep what was imported verbatim — the counterpart of a live run's model response
        import json as _json
        raw = body.result if isinstance(body.result, str) else _json.dumps(body.result, ensure_ascii=False, indent=2)
        storage.get_store().put(storage.raw_key(doc_id), raw.encode("utf-8"), "text/plain; charset=utf-8")
    except Exception:  # noqa: BLE001 - never fail an import over the debugging copy
        pass
    if body.run_id:                       # a paper of a workflow run's supplied step, without its PDF
        from . import workflows
        try:
            workflows.claim_job(db, body.run_id, body.step_id or "", f"doc:{doc_id}", who)
        except workflows.RunRefused as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc))
        workflows.on_document(db, body.run_id, body.step_id, f"doc:{doc_id}", doc_id)
    elif body.dataset_id:
        records.assign_document_to_dataset(db, body.dataset_id, doc_id)
    paper_id = db.execute(
        "SELECT paper_id FROM extraction_document WHERE id = %s", (doc_id,)
    ).fetchone()[0]
    return {
        "document_id": doc_id,
        "paper_id": str(paper_id),
        "n_records": len(res.records),
        "n_evidence": len(res.evidence),
        "doi": res.doi,
    }


@app.get("/api/papers/coverage")
def papers_coverage(q: str, db=Depends(get_db)) -> dict:
    """Public: is this paper (DOI or title words) part of a published dataset? Each hit lists
    the catalogue datasets that contain it."""
    return {"q": q, "papers": records.paper_coverage_search(db, q)}


@app.get("/api/papers/lookup")
def papers_lookup(doi: str, db=Depends(get_db)) -> dict:
    cov = records.paper_coverage(db, doi)
    if cov is None:
        raise HTTPException(status_code=404, detail="Paper not in catalog.")
    return cov


@app.get("/api/papers/{paper_id}/records")
def papers_records(paper_id: str, db=Depends(get_db)) -> dict:
    # a public route: verbatim fields cut to 200 characters (quotes.py)
    return {"paper_id": paper_id, "records": records.cap_field_values(db, records.records_for_paper(db, paper_id))}


@app.get("/api/documents")
def list_documents(limit: int | None = None, dataset: str | None = None, db=Depends(get_db),
                   who: Principal = Depends(principal)) -> dict:
    """The principal's extraction documents (their workspace index); optionally
    restricted to a single project via ``dataset`` — a dataset the caller codes lists its
    documents with the caller's own verdicts counted. ``limit`` defaults to the 50 most recent,
    and to all of them for a dataset: the workspace's sidebar (and a review queue's, which
    keeps the queue's papers of this list) needs every one."""
    from . import coders
    as_coder = who.user_id if dataset and coders.is_coder(db, dataset, who) else None
    if limit is None and not dataset:
        limit = 50
    return {"documents": records.list_documents(
        db, limit=limit, owner_user_id=who.user_id, session_id=who.session_id,
        dataset_id=dataset, as_coder=as_coder)}


def _task_of(db, task: str, who: Principal) -> tuple[dict, dict | None, dict]:
    """``(run, template, step)`` of a ``<run id>:<step id>`` task the caller may read (the owner,
    or a coder of the run's dataset); 404 otherwise, 422 for a malformed task."""
    from . import templates
    if not isinstance(task, str) or ":" not in task:
        raise HTTPException(status_code=422, detail="task must be '<run id>:<step id>'.")
    run_id, step_id = task.split(":", 1)
    run = _run_or_404(db, run_id, who, coder_too=True)
    tpl, st = templates.for_step(run, step_id)
    if st is None:
        raise HTTPException(status_code=404, detail="Step not found.")
    return run, tpl, st


def _task_sampled(db, run: dict, step_id: str, document_id: str) -> dict | None:
    """The document's drawn rows in a task whose review is of rows (``unit: row``), else None."""
    from . import review_gate, workflows
    sr = next((s for s in workflows.step_runs(db, run["id"]) if s["step_id"] == step_id), None)
    return review_gate.sampled_units(db, sr, document_id) if sr else None


def _template_pspec(db, tpl: dict) -> dict:
    """The live spec of the preset a template is for."""
    from . import presets
    meta = presets.get(tpl.get("for"), db) or {}
    spec = meta.get("spec") if isinstance(meta, dict) else None
    if not spec:
        raise HTTPException(status_code=422, detail=f"The template's preset {tpl.get('for')!r} is unknown here.")
    return spec


def _task_missing(db, document_id: str, task: str, who: Principal) -> list[dict]:
    """What a coder still owes a task on a document: the required answers without one."""
    from . import coders as _coders, templates
    _run, tpl, _st = _task_of(db, task, who)
    if tpl is None:
        return []
    v = records.document_view(db, document_id)
    if v is None:
        return []
    v = _coders.apply(db, v, who.user_id)
    pspec = v.get("spec") or _template_pspec(db, tpl)
    answers = _coders.answers_get(db, document_id, who.user_id, tpl["id"])
    return templates.completeness(tpl, v, pspec, answers, sampled=_task_sampled(db, _run, _st["id"], document_id))["missing"]


def _public_dataset_of(db, document_id: str) -> dict | None:
    """The public dataset a document's records sit in — ``{id, title}`` — or None. A run of a call
    chain is never read this way: it is a working document of its final."""
    if not records._is_uuid(document_id):   # noqa: SLF001
        return None
    row = db.execute(
        """SELECT d.id::text, d.title FROM record r
           JOIN dataset d ON d.id = r.dataset_id
           JOIN extraction_document ed ON ed.id = r.document_id
           WHERE r.document_id = %s::uuid AND d.visibility = 'public' AND COALESCE(ed.role, 'final') <> 'run'
           LIMIT 1""", (document_id,)).fetchone()
    return {"id": row[0], "title": row[1]} if row else None


def _public_view(v: dict, ds: dict) -> dict:
    """A paper of a public dataset as anyone may read it in the review screen: its records in that
    dataset and their quotations, every quotation and verbatim field cut to the public limit
    (quotes.py), read-only. What stays behind the wall: page images and highlight boxes (the PDF
    is not ours to show), a reviewer's notes, marks and name, the prompt and parameters of the
    run, a chain's trace, the checks' findings."""
    from . import quotes
    names = quotes.verbatim_names(v.get("spec"))
    mine = [r for r in v.get("records") or [] if r.get("dataset_id") == ds["id"]]
    keep = {r["id"] for r in mine}
    key = ((v.get("spec") or {}).get("entries") or {}).get("key")
    whole = {"paper_metadata": v.get("paper_metadata") or {}}            # what an evidence path is read against, to centre a cut on its value
    if key:
        whole[key] = [r.get("field_values") for r in sorted(v.get("records") or [], key=lambda r: r.get("entry_index") or 0)]

    def cut(e: dict) -> dict:
        try:
            value = quotes.value_at(whole, e.get("field_path"))
        except Exception:                                                # noqa: BLE001 - a path that does not resolve: cut from the start
            value = None
        return quotes.shorten_item({k: e.get(k) for k in ("record_id", "entry_index", "page", "field_path", "snippet", "source")}, value=value)

    return {
        "document_id": v["document_id"], "paper_id": v.get("paper_id"), "schema_id": v.get("schema_id"), "filename": v.get("filename"),
        "paper": v.get("paper"), "paper_metadata": quotes.cap_values(v.get("paper_metadata"), names) if v.get("paper_metadata") else None,
        "field_defs": v.get("field_defs"), "spec": v.get("spec"), "params": None, "prompt_sha256": None, "prompt": None,
        "issues": [], "findings": [], "pages": [], "highlights": [],
        "records": [{"id": r["id"], "entry_index": r.get("entry_index"), "field_values": quotes.cap_values(r.get("field_values"), names),
                     "verification_status": r.get("verification_status"), "screened_empty": bool(r.get("screened_empty")),
                     "extraction": {k: (r.get("extraction") or {}).get(k) for k in ("model", "resolved_model") if isinstance(r.get("extraction"), dict)},
                     "corrections": [], "note": None, "marks": [], "confidence": r.get("confidence") or {},
                     "child_confidence": r.get("child_confidence") or {}, "chain": None, "dataset_id": r.get("dataset_id")} for r in mine],
        "evidence": [{**cut(e), "rect": None} for e in v.get("evidence") or [] if not e.get("record_id") or e["record_id"] in keep],
        "paper_confidence": v.get("paper_confidence"), "document_confidence": v.get("document_confidence"),
        "role": "final", "group_id": None, "pass_index": None, "chain": None, "read_only": True, "pages_document_id": None,
        "public_view": {"dataset_id": ds["id"], "dataset_title": ds["title"]},
    }


_OWN_PDF_MAX = 60 * 1024 * 1024                 # a reader's PDF for their own copy: papers are a few MB, scans some tens


def _own_copy(db, document_id: str, who: Principal) -> str | None:
    """The caller's latest copy of a public dataset's paper with their own PDF (``/with-pdf``),
    so the page offers it again in place of a second upload. An account's copy is found through
    the account only, a logged-out one through its browser session (as records._owns)."""
    if who.user_id:
        mine, arg = "owner_user_id = %s::uuid", who.user_id
    elif who.session_id:
        mine, arg = "owner_user_id IS NULL AND session_id = %s", who.session_id
    else:
        return None
    row = db.execute(f"SELECT id::text FROM extraction_document WHERE source_job_id = %s AND {mine} ORDER BY created_at DESC LIMIT 1",
                     (records.OWN_COPY + document_id, arg)).fetchone()
    return row[0] if row else None


@app.post("/api/documents/{document_id}/with-pdf")
def document_with_own_pdf(document_id: str, pdf: UploadFile = File(...), db=Depends(get_db),
                          who: Principal = Depends(principal)) -> dict:
    """A reader's own copy of a public dataset's paper, with the PDF they bring: the paper's
    records and quotations as published (cut to the public limit) go through the import
    pipeline with that PDF, so the pages are rendered and every quotation is located on them.
    The copy is the caller's (their account, or their browser session, swept like any anonymous
    work), read-only, and never part of the dataset: nobody else sees the PDF or its pages.
    Rendering runs on the worker when the queue is up — the answer is then ``{queued, job_id}``
    and ``/api/jobs/{id}`` carries the copy's ``document_id``."""
    from . import quotes, reconstruct
    if _public_dataset_of(db, document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    data = pdf.file.read()
    if len(data) > _OWN_PDF_MAX:
        raise HTTPException(status_code=413, detail="That file is larger than 60 MB.")
    if b"%PDF-" not in data[:1024]:
        raise HTTPException(status_code=422, detail="That file is not a PDF.")
    sid, filename = db.execute("SELECT schema_id, filename FROM extraction_document WHERE id = %s::uuid", (document_id,)).fetchone()
    names = quotes.verbatim_names(records.schema_spec(db, sid) if sid else None)
    published = quotes.cap_document(reconstruct.reconstruct_publishable(records.load(db, document_id)), names=names)
    made = db.execute("SELECT extraction ->> 'resolved_model' FROM record WHERE document_id = %s::uuid AND extraction ->> 'resolved_model' IS NOT NULL LIMIT 1",
                      (document_id,)).fetchone()
    return _ingest_with_pdf(db, who, data, published, sid, None, filename=pdf.filename or filename,
                            produced_by=made[0] if made else None, queue=True, view_of=document_id)


@app.get("/api/documents/{document_id}/view")
def document_view(document_id: str, coder: str | None = None, task: str | None = None, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    """Full viewer payload: paper + schema grammar + pages + records + evidence rects.
    The owner's, or a coder's of the dataset — documents and their page images are NEVER public
    (the bright wall); this is also the mint-time gate for the page-image URLs in the payload.
    Anyone else gets a paper of a PUBLIC dataset read-only and without pages (``_public_view``:
    the records and quotations the catalogue publishes anyway), and can bring the PDF themselves
    (``/with-pdf``) for a copy of their own with the pages and highlights.
    A coder gets the document with THEIR coding laid over it (paperlens/coders.py); the owner
    gets the record as stored plus a summary of every coding, or one coder's coding read-only
    with ``?coder=<user id>``. ``?task=<run>:<step>`` reads the document through the task's
    review template (paperlens/templates.py): the coder gets it projected — blind fields gone,
    numbers masked where the template says — with their ``answers``; the owner gets the template
    whole with every coder's ``answers_by_coder``."""
    from . import coders as _coders, templates
    role, ds = _doc_reader(db, document_id, who)
    if role is None:
        # not the caller's: a paper of a PUBLIC dataset is still theirs to read — its records and
        # quotations as the catalogue publishes them, never a page image (see _public_view)
        pub = _public_dataset_of(db, document_id)
        v = records.document_view(db, document_id) if pub else None
        if v is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        out = _public_view(v, pub)
        out["public_view"]["own_copy"] = _own_copy(db, document_id, who)   # the PDF they brought before, if any
        return out
    v = records.document_view(db, document_id)
    if v is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if v.get("view_of"):                        # the caller's own copy of a public dataset's paper: where it came from
        src = _public_dataset_of(db, v["view_of"])
        v["view_of"] = {"document_id": v["view_of"], "dataset_id": src["id"] if src else None, "dataset_title": src["title"] if src else None}
    labels = _coders.labels_for(db, ds) if ds else {}
    if role == "coder":
        v = _coders.apply(db, v, who.user_id, label=(labels.get(who.user_id) or {}).get("label"))
    else:
        if coder:
            if coder not in labels:
                raise HTTPException(status_code=404, detail="Not a coder of this dataset.")
            v = _coders.apply(db, v, coder, read_only=True, label=labels[coder]["label"])
        if ds:
            v["codings"] = _coders.summary(db, document_id, ds)
    if task:
        run, tpl, st = _task_of(db, task, who)
        v["task"] = {"run_id": run["id"], "step_id": st["id"], "template": tpl["id"] if tpl else None,
                     "template_id": templates.template_id(tpl) if tpl else None}
        sampled = _task_sampled(db, run, st["id"], document_id)
        if sampled is not None:
            v["task"]["sampled"] = {k: sorted((x for x in vals if x is not None), key=str) for k, vals in sampled.items()}
        if tpl is not None:
            pspec = v.get("spec") or _template_pspec(db, tpl)
            if pspec.get("id") != tpl.get("for"):
                raise HTTPException(status_code=422, detail=f"The task's template is for {tpl.get('for')!r}; this document is under {pspec.get('id')!r}.")
            v = templates.project(v, tpl, pspec, coder=(role == "coder"), sampled=sampled)
            from . import plants, workflows
            sr = next((s for s in workflows.step_runs(db, run["id"]) if s["step_id"] == st["id"]), None) if plants.config(tpl) else None
            if role == "coder":
                v["answers"] = _coders.answers_get(db, document_id, who.user_id, tpl["id"])
                if sr is not None:                                   # an attention check: shown beside the data, never in it
                    v = plants.into_view(db, v, tpl, pspec, sampled, run, sr, document_id, who.user_id)
            else:
                v["answers_by_coder"] = _coders.answers_all(db, document_id, ds, tpl["id"])
                if coder:
                    v["answers"] = _coders.answers_get(db, document_id, coder, tpl["id"])
                if sr is not None:                                   # the owner reads the plants on this paper, with what came of them
                    v["plants"] = [{**{k: p[k] for k in ("unit", "kind", "field", "original", "planted", "status", "first_answer")},
                                    "coder": (labels.get(p["coder_user_id"]) or {}).get("label") or "coder", "coder_user_id": p["coder_user_id"]}
                                   for p in plants.with_status(db, "p.step_run_id = %s::uuid AND p.document_id = %s::uuid", (sr["id"], document_id))]
    # Local backend: sign page urls so the owner's <img> tags fetch through the gate (a run of a
    # pipeline shows its final's pages, so the token is the final's).
    if isinstance(storage.get_store(), storage.LocalObjectStore):
        tok = _sign_artifact(v.get("pages_document_id") or document_id)
        for pg in v.get("pages", []):
            pg["url"] = f"{pg['url']}?t={tok}"
    return v


@app.get("/api/documents/{document_id}/chain")
def document_chain(document_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: the pipeline behind a document — its provenance, each run with its records and
    quotes (the drill-down), and the trace from every final value back to a run's quote."""
    if not _doc_reader(db, document_id, who)[0]:
        raise HTTPException(status_code=404, detail="Document not found.")
    group = records.chain_group(db, document_id)
    if group is None:
        return {"group_id": None, "chain": None, "runs": [], "trace": {}}
    runs = []
    for r in group["runs"]:
        v = records.document_view(db, r["document_id"]) or {}
        runs.append({**r, "schema_id": v.get("schema_id"),
                     "model": next((x.get("extraction", {}).get("resolved_model") for x in v.get("records") or [] if isinstance(x.get("extraction"), dict)), None),
                     "records": [{"id": x["id"], "entry_index": x["entry_index"], "field_values": x["field_values"]} for x in v.get("records") or []],
                     "evidence": [{"record_id": e["record_id"], "entry_index": e["entry_index"], "page": e["page"],
                                   "field_path": e["field_path"], "snippet": e["snippet"], "source": e["source"]} for e in v.get("evidence") or []]})
    trace = {}
    try:
        key = storage.chain_key(group["final_id"] or document_id)
        store = storage.get_store()
        if store.exists(key):
            trace = (json.loads(store.get(key).decode("utf-8")) or {}).get("trace") or {}
    except Exception:  # noqa: BLE001 - the trace is a convenience; the facts live on the records
        trace = {}
    return {"group_id": group["group_id"], "final_id": group["final_id"], "chain": group["chain"], "runs": runs, "trace": trace}


@app.get("/api/documents/{document_id}/paper-documents")
def paper_documents(document_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner-only: the documents of this paper the viewer owns, one per preset (the tables
    document and the claims document of one article, say), each with its review counts, its
    datasets and the companion pairs among them — what the workspace draws as the paper's
    document strip, so a reviewer finishes a paper on both sides before moving to the next."""
    if not _doc_reader(db, document_id, who)[0]:
        raise HTTPException(status_code=404, detail="Document not found.")
    out = records.documents_for_paper(db, document_id, owner_user_id=who.user_id, session_id=who.session_id)
    if out is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    allp = presets.load_all()
    for d in out["documents"]:
        spec = allp.get(presets.resolve_id(d["preset_id"])) or {}
        d["preset_title"] = ((spec.get("meta") or {}).get("title")) or d["preset_id"]
    return out


@app.get("/api/documents/{document_id}/locate")
def locate_value(document_id: str, value: str, page: int, bands: str | None = None,
                 anchor: list[str] | None = Query(None), page_only: bool = False,
                 db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner-only: find ``value`` in the source PDF so the workspace can pinpoint-
    highlight it — tries an exact numeric match first, then a literal text search so a
    non-numeric field the model didn't cite still highlights. `found=false` = not there
    verbatim (may be transformed/rounded/paraphrased) — a soft signal, not an error.

    ``bands`` (``y0:y1,…`` in image pixels of ``page``) restricts the search to the cited
    table row(s): a value covered only by a row citation is pinpointed INSIDE that row,
    never anywhere else on the page."""
    if not _doc_reader(db, document_id, who)[0]:
        raise HTTPException(status_code=404, detail="Document not found.")
    from . import pdf_utils
    store = storage.get_store()
    key = storage.pdf_key(records.pdf_document_id(db, document_id) or document_id)
    if not store.exists(key):
        return {"rects": [], "found": False, "no_pdf": True}
    pdf_bytes = store.get(key)
    if anchor:                          # a table number: on the printed row of its anchor text (item wording, variable label)
        rows = [b for a in anchor[:4] for b in pdf_utils.anchor_bands(pdf_bytes, page, a[:400])]
        if rows:
            hits = pdf_utils.locate_value_rects(pdf_bytes, page, value)
            per_row = [(b, pdf_utils.rects_in_bands(hits, [b])) for b in rows]
            per_row = [(b, r) for b, r in per_row if r]
            if len(per_row) > 1:        # two variable rows both show the value: a triangular matrix
                counts = [pdf_utils.numbers_in_band(pdf_bytes, page, b) for b, _ in per_row]   # prints the pair on the fuller row
                if sorted(counts)[-1] > sorted(counts)[-2]:
                    per_row = [per_row[counts.index(max(counts))]]
            rects = [r for _, rs in per_row for r in rs]
            if rects:
                return {"rects": rects, "found": True, "page": page, "anchored": True}
    if page_only:                       # a table cited as a whole: every whole-number match on ITS page
        rects = pdf_utils.locate_value_rects(pdf_bytes, page, value)
        return {"rects": rects, "found": bool(rects), "page": page, "anchored": False}
    if bands:
        rows = pdf_utils.parse_bands(bands)
        rects = pdf_utils.rects_in_bands(pdf_utils.locate_value_rects(pdf_bytes, page, value), rows)
        return {"rects": rects, "found": bool(rects), "page": page}
    found_page, rects = pdf_utils.locate_value_rects_any(pdf_bytes, value, prefer_page=page)
    if not rects:                       # not a number (or not found) → try literal text
        found_page, rects = pdf_utils.locate_text_rects_any(pdf_bytes, value, prefer_page=page)
    return {"rects": rects, "found": bool(rects), "page": found_page}


@app.get("/api/documents/{document_id}/search")
def search_document(document_id: str, q: str, db=Depends(get_db),
                    who: Principal = Depends(principal)) -> dict:
    """Owner-only: every page on which ``q`` is printed, with the box of each hit in image pixels —
    what the PDF pane's search box lists and walks. ``hits`` is ``[{page, rects}]`` in page order,
    ``n`` the number of boxes, ``truncated`` whether the cap was reached; ``no_pdf`` when the paper
    has no PDF to search."""
    if not _doc_reader(db, document_id, who)[0]:
        raise HTTPException(status_code=404, detail="Document not found.")
    from . import pdf_utils
    store = storage.get_store()
    key = storage.pdf_key(records.pdf_document_id(db, document_id) or document_id)
    if not store.exists(key):
        return {"hits": [], "n": 0, "truncated": False, "no_pdf": True}
    hits, truncated = pdf_utils.search_text_rects(store.get(key), q)
    return {"hits": hits, "n": sum(len(h["rects"]) for h in hits), "truncated": truncated}


@app.get("/api/documents/{document_id}/text")
def document_text(document_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner-only: the PDF's words with their boxes in image pixels, page by page
    (``pdf_utils.text_words``) — fetched once per paper, so the PDF pane's search box looks a text up
    in the browser instead of asking ``/search`` on every keystroke. ``no_pdf`` when there is none."""
    if not _doc_reader(db, document_id, who)[0]:
        raise HTTPException(status_code=404, detail="Document not found.")
    from . import pdf_utils
    store = storage.get_store()
    key = storage.pdf_key(records.pdf_document_id(db, document_id) or document_id)
    if not store.exists(key):
        return {"pages": [], "no_pdf": True}
    return {"pages": pdf_utils.text_words(store.get(key))}


# ── the coder's marks: sentences kept with the paper, tied to no cell ─────────────────────────

class HighlightBody(BaseModel):
    page: int                   # 1-indexed
    x: float                    # the click, in the page image's pixels (the viewer's coordinates)
    y: float
    x2: float | None = None     # the end of a drag: the mark is the words from (x, y) to (x2, y2)
    y2: float | None = None
    note: str | None = None


@app.get("/api/documents/{document_id}/highlights")
def list_highlights(document_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner-only: the coder's marks on this paper, in page order."""
    if not _doc_reader(db, document_id, who)[0]:
        raise HTTPException(status_code=404, detail="Document not found.")
    return {"highlights": records.list_highlights(db, document_id)}


@app.post("/api/documents/{document_id}/highlights")
def add_highlight(document_id: str, body: HighlightBody, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    """Owner-only: mark the sentence under a click, or the words under a drag (x2, y2 given).
    The server finds the word at the point in the page's text layer and expands it to its
    sentence, or takes the words between the two points in reading order (``paperlens.marks``);
    the mark is stored with its text and one rectangle per line and returned. 404 when no word
    is there."""
    if not _doc_reader(db, document_id, who)[0]:
        raise HTTPException(status_code=404, detail="Document not found.")
    store = storage.get_store()
    key = storage.pdf_key(records.pdf_document_id(db, document_id) or document_id)
    if not store.exists(key):
        raise HTTPException(status_code=404, detail="No PDF is attached to this paper.")
    from . import marks
    hit = marks.mark_at(store.get(key), body.page, body.x, body.y, x2_px=body.x2, y2_px=body.y2)
    if hit is None:
        raise HTTPException(status_code=404, detail="No text at that point.")
    h = records.add_highlight(db, document_id, page=hit["page"], text=hit["text"], rects=hit["rects"],
                              created_by=who.user_id or who.session_id, note=body.note)
    return {"highlight": h}


@app.delete("/api/highlights/{highlight_id}")
def delete_highlight(highlight_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Remove one of the coder's marks — the paper's owner only."""
    h = records.get_highlight(db, highlight_id)
    if h is None:
        raise HTTPException(status_code=404, detail="Mark not found.")
    if not (records.is_document_owner(db, h["document_id"], who) or (who.user_id and h.get("created_by") == who.user_id)):
        raise HTTPException(status_code=403, detail="Not your mark.")
    return records.delete_highlight(db, highlight_id)


@app.get("/api/documents/{document_id}/raw")
def document_raw_response(document_id: str, db=Depends(get_db),
                          who: Principal = Depends(principal)) -> Response:
    """Owner-only: the model's verbatim response for this document (or the JSON that was
    imported), exactly as stored at extraction time. 404 for documents from before it was kept."""
    if not _doc_reader(db, document_id, who)[0]:
        raise HTTPException(status_code=404, detail="Document not found.")
    store = storage.get_store()
    key = storage.raw_key(document_id)
    if not store.exists(key):
        raise HTTPException(status_code=404, detail="No stored model response for this document.")
    return Response(content=store.get(key), media_type="text/plain; charset=utf-8")


class DuplicateCheck(BaseModel):
    hashes: list[str] = []
    schema_id: str | None = None       # only flag docs extracted with THIS exact schema row
    preset_id: str | None = None       # …or with ANY version of this preset


@app.post("/api/documents/check-duplicates")
def check_duplicates(body: DuplicateCheck, db=Depends(get_db),
                     who: Principal = Depends(principal)) -> dict:
    """For each pdf_sha256 the client sends, return the caller's existing documents with
    that exact content AND the same preset (schema_id) — so the extract page flags a paper
    only when re-running the identical PDF through the identical preset. Principal-scoped."""
    matches = records.documents_by_hashes(
        db, body.hashes or [], owner_user_id=who.user_id, session_id=who.session_id,
        schema_id=body.schema_id, preset_id=body.preset_id)
    return {"duplicates": matches}


@app.get("/api/documents/{document_id}/text")
def document_text(document_id: str, page: int | None = None, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    """Owner-only: the reusable parsed text layer of the source PDF (a 'parsed text'
    preview, and the substrate for re-extraction). Returns the full markdown, or one
    1-indexed page when ``page`` is given. ``cached=false`` = not parsed yet."""
    if not _doc_reader(db, document_id, who)[0]:
        raise HTTPException(status_code=404, detail="Document not found.")
    from . import parsed
    store = storage.get_store()
    if page is not None:
        text = parsed.page_text(db, store, document_id, page)
        return {"page": page, "text": text, "cached": text is not None}
    data = parsed.for_document(db, store, document_id)
    if not data:
        return {"text": None, "pages": [], "n_pages": 0, "cached": False}
    return {"text": data["markdown"], "pages": data["pages"],
            "n_pages": data["n_pages"], "cached": True}


@app.get("/api/papers/mine")
def my_papers(db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The principal's cached-PDF library ("All my papers") — one entry per distinct PDF,
    with its extraction count and any live datasets that currently contain it. A paper
    stays here after its dataset is deleted, so it can be re-extracted for another one."""
    return {"papers": records.list_papers(
        db, owner_user_id=who.user_id, session_id=who.session_id)}


@app.delete("/api/papers/mine/{sha}")
def delete_my_paper(sha: str, db=Depends(get_db),
                    who: Principal = Depends(principal)) -> dict:
    """Remove a cached PDF from the library entirely — deletes every extraction the caller
    owns for that content hash, plus its stored PDF + page images. Cannot be undone."""
    n = records.delete_paper(db, sha, owner_user_id=who.user_id, session_id=who.session_id)
    return {"deleted": n}


# ── datasets ─────────────────────────────────────────────────────────────────

class DatasetCreate(BaseModel):
    title: str
    description: str | None = None
    schema_id: str | None = None
    visibility: str = "private"
    prompt: str | None = None   # extraction recipe (browser-supplied, saved only here)
    model: str | None = None


class DatasetAdd(BaseModel):
    document_id: str | None = None
    record_ids: list[str] | None = None
    run_id: str | None = None             # the workflow run and step this attach belongs to
    step_id: str | None = None


@app.post("/api/datasets")
def create_dataset(body: DatasetCreate, db=Depends(get_db),
                   who: Principal = Depends(principal)) -> dict:
    """Create an owned dataset (owner = logged-in user, else the anon session)."""
    schema_id = presets.resolve_run(db, schema_id=body.schema_id).schema_id if body.schema_id else None
    return records.create_dataset(
        db, title=body.title, description=body.description, schema_id=schema_id,
        visibility=body.visibility, owner_user_id=who.user_id, session_id=who.session_id,
        prompt=body.prompt, model=body.model)


@app.get("/api/datasets")
def list_datasets(coder: bool = False, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The datasets the caller may see; ``?coder=1``: the ones the caller codes (paperlens/coders.py)."""
    if coder:
        from . import coders as _coders
        return {"datasets": _coders.datasets_for(db, who.user_id) if who.user_id else []}
    return {"datasets": records.list_datasets(
        db, owner_user_id=who.user_id, session_id=who.session_id)}


@app.get("/api/datasets/public")
def datasets_public(limit: int = 50, offset: int = 0, q: str | None = None, preset: str | None = None,
                    db=Depends(get_db)) -> dict:
    """Public datasets each with a computed credibility badge (one query). Declared
    before /{dataset_id} so 'public' isn't captured as an id. ``q`` full-text searches
    the dataset title/description/prompt/preset; ``preset`` keeps the datasets built with
    that preset (every version of it)."""
    from . import preset_cards
    return {"datasets": records.public_datasets_with_badges(
        db, limit=min(limit, 200), offset=offset, q=q, preset_bases=preset_cards.bases_for(preset) if preset else None)}


@app.get("/api/datasets/rows")
def dataset_rows(dataset: list[str] | None = Query(None), db=Depends(get_db),
                 who: Principal = Depends(principal)) -> dict:
    """Tidy rows (each record's field_values) across one or more datasets — the data
    a D3 dashboard aggregates client-side. Authz: public rows + the principal's own
    private rows. Declared before /{dataset_id} so 'rows' isn't captured as an id."""
    return {"rows": records.dataset_rows(db, dataset or [], principal=who, public_only=False)}


@app.get("/api/datasets/{dataset_id}")
def get_dataset(dataset_id: str, db=Depends(get_db),
                who: Principal = Depends(principal)) -> dict:
    role = _dataset_access(db, dataset_id, who)
    d = records.get_dataset(db, dataset_id)
    owner = role == "owner"
    d["records"] = records.dataset_records(db, dataset_id)
    if not owner:                                                   # verbatim fields cut for a public reader
        d["records"] = records.cap_field_values(db, d["records"])
    d["credibility"] = records.dataset_credibility(db, dataset_id)  # computed badge
    if not owner:
        d.pop("owner_citation_name", None)
    return d


@app.get("/api/datasets/{dataset_id}/overview")
def dataset_overview(dataset_id: str, db=Depends(get_db),
                     who: Principal = Depends(principal)) -> dict:
    """Recipe + computed stats + papers list for the dataset overview page. Same
    owner-or-public gate as get_dataset (404 for non-owners on private datasets)."""
    from . import coders as _coders
    role = _dataset_access(db, dataset_id, who)
    d = records.get_dataset(db, dataset_id)
    owner = role == "owner"
    if d.get("kind") == "workflow":           # the row linked datasets hang from: their papers, side by side
        from . import workflows
        ov = workflows.overview(db, d, owner=bool(owner))
        ov["viewer_is_owner"] = bool(owner)
        ov["viewer_is_coder"] = role == "coder"
        ov["viewer_is_anonymous"] = not who.user_id
        ov["review_asks"] = workflows.review_asks(db, d)
        if owner:
            ov["coders"] = _coders.coders_of(db, dataset_id)
        return ov
    ov = records.dataset_overview(db, dataset_id)
    if d.get("group_id"):                      # a side of a joint workflow: what its joint review asks
        from . import workflows
        ov["review_asks"] = workflows.review_asks(db, d)
    # A dataset on an "import" preset was not extracted here: say so, and say what did make it,
    # rather than showing an empty recipe that reads as a missing record.
    rec = ov.get("recipe") or {}
    sid = rec.get("schema_id") or ""
    spec = presets.load_all().get(sid.partition("@")[0])
    if not spec and sid:                       # a personal preset, or one no longer bundled: the schema row remembers
        fd = (records.get_schema(db, sid) or {}).get("field_defs")
        spec = fd.get("spec") if isinstance(fd, dict) and isinstance(fd.get("spec"), dict) else None
    if spec:
        rec["mode"] = (spec.get("meta") or {}).get("mode")
        rec["source_url"] = (spec.get("meta") or {}).get("source_url")
    rec["produced_by"] = sorted({r[0] for r in db.execute(
        "SELECT DISTINCT extraction->>'resolved_model' FROM record WHERE dataset_id = %s::uuid",
        (dataset_id,)).fetchall() if r[0]})[:4]
    # The preset's mode says how this data is MEANT to arrive; whether a model was actually called
    # here is a fact about the records — a supplied result records no requested model. Judging by
    # the mode alone would tell a dataset that was extracted here that it was not.
    rec["extracted_here"] = bool(db.execute(
        "SELECT 1 FROM record WHERE dataset_id = %s::uuid AND coalesce(extraction->>'model', '') <> '' LIMIT 1",
        (dataset_id,)).fetchone())
    ov["recipe"] = rec
    ov["viewer_is_owner"] = bool(owner)
    ov["viewer_is_coder"] = role == "coder"
    ov["viewer_is_anonymous"] = not who.user_id
    if owner:
        ov["coders"] = _coders.coders_of(db, dataset_id)
    # an imported dataset has no owner; a moderator is the only one who can remove it
    ov["ownerless"] = records.dataset_is_ownerless(db, dataset_id)
    if not owner:                        # don't leak the uploader's local filenames publicly
        ov.pop("owner_citation_name", None)   # …nor the name behind an anonymous dataset
        for doc in ov.get("documents", []):
            doc["filename"] = None
    return ov


def _require_admin(db, who: Principal) -> dict:
    """The caller as a moderator (paperlens/admins.py), or 403. Never 404: a moderator endpoint
    that hides itself is only confusing to the one person allowed to use it."""
    user = _viewer(db, who)                 # in local mode the fixed owner moderates, row or no row
    if not admins.is_admin(user):
        raise HTTPException(status_code=403, detail="This account does not moderate this server.")
    return user


def _doc_reader(db, document_id: str, who: Principal) -> tuple[str | None, str | None]:
    """Who the caller is to a document: ``("coder", dataset id)`` when they code the dataset its
    records sit in (a listed coder's view and writes are their coding, the owner's too), else
    ``("owner", dataset id | None)``, else ``(None, None)``. Coder first: an owner who listed
    themselves codes like anyone else."""
    from . import coders
    ds = coders.coder_of_document(db, document_id, who)
    if ds:
        return "coder", ds
    if records.is_document_owner(db, document_id, who):
        row = db.execute("SELECT dataset_id::text FROM record WHERE document_id = %s::uuid AND dataset_id IS NOT NULL LIMIT 1",
                         (document_id,)).fetchone() if records._is_uuid(document_id) else None   # noqa: SLF001
        return "owner", row[0] if row else None
    return None, None


def _dataset_access(db, dataset_id: str, who: Principal) -> str:
    """404 unless the dataset is public, the caller's or coded by the caller; the role:
    ``owner`` | ``coder`` | ``public``."""
    from . import coders
    d = records.get_dataset(db, dataset_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    if records.is_dataset_owner(db, dataset_id, who):
        return "owner"
    if coders.is_coder(db, dataset_id, who):
        return "coder"
    if d.get("visibility") == "public":
        return "public"
    raise HTTPException(status_code=404, detail="Dataset not found.")


def _dataset_gate(db, dataset_id: str, who: Principal) -> bool:
    """404 unless the dataset is public or the caller's; returns whether the caller owns it."""
    d = records.get_dataset(db, dataset_id)
    owner = d is not None and records.is_dataset_owner(db, dataset_id, who)
    if d is None or not (owner or d.get("visibility") == "public"):
        raise HTTPException(status_code=404, detail="Dataset not found.")
    return owner


@app.get("/api/datasets/{dataset_id}/analysis")
def dataset_analysis_table(dataset_id: str, unit: str | None = None, release: int | None = None, db=Depends(get_db),
                           who: Principal = Depends(principal)) -> dict:
    """The flat, typed analysis table of a dataset for one row unit (default: the preset's):
    columns with roles and statistics, papers, records with their provenance, rows. Document
    ids and filenames only for the owner."""
    from . import analysis_table
    owner = _dataset_gate(db, dataset_id, who)
    return analysis_table.build(db, dataset_id, unit, owner=owner, release=_release_or_404(db, dataset_id, release))


def _release_or_404(db, dataset_id: str, number: int | None) -> dict | None:
    """The release with this number (its snapshot loaded), None for the live dataset."""
    if number is None:
        return None
    from . import releases
    rel = releases.get_by_number(db, dataset_id, number, with_snapshot=True)
    if rel is None:
        raise HTTPException(status_code=404, detail="This dataset has no such release.")
    return rel


class CellEvidenceBody(BaseModel):
    unit: str | None = None
    cells: list[dict] = []
    release: int | None = None           # read the evidence of a release instead of the live dataset


@app.post("/api/datasets/{dataset_id}/analysis/evidence")
def dataset_analysis_evidence(dataset_id: str, body: CellEvidenceBody, db=Depends(get_db),
                              who: Principal = Depends(principal)) -> dict:
    """The evidence behind up to 300 cells of the analysis table: quote, page, source label and
    the kind of support (exact value / table row / whole table / entry-level). Never geometry,
    page images or editors: those stay behind the owner-only document view. Quotes are cut to
    200 characters around the value for everyone but the owner."""
    from . import analysis_table
    owner = _dataset_gate(db, dataset_id, who)
    return {"cells": analysis_table.cell_evidence(db, dataset_id, body.unit, body.cells,
                                                   release=_release_or_404(db, dataset_id, body.release), full=owner)}


# ── dataset releases: frozen copies that dashboards pin ─────────────────────────
@app.get("/api/datasets/{dataset_id}/releases")
def dataset_releases(dataset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The releases of a dataset, newest first. The owner also learns whether the live data has
    moved on since the latest one."""
    from . import releases
    owner = _dataset_gate(db, dataset_id, who)
    rows = releases.list_for_dataset(db, dataset_id)
    out = {"releases": [releases.public_row(r) for r in rows]}
    if owner:
        from . import auth, zenodo
        out["head"] = {"changed": releases.changed_since(db, dataset_id, rows[0] if rows else None)}
        out["zenodo"] = zenodo.status(db, auth.get_user(db, who.user_id) if who.user_id else None)
        out["sync"] = _release_sync(db, dataset_id, rows)
    return out


def _release_sync(db, dataset_id: str, rows: list[dict]) -> dict:
    """Where each copy of the dataset stands — Zenodo (the ground truth once a DOI exists), the
    GitHub copy, the Metalens catalogue — and whether they all show the latest release."""
    from . import zenodo
    ds = records.get_dataset(db, dataset_id) or {}
    latest = rows[0]["number"] if rows else None
    on_zenodo = next((r["number"] for r in rows if zenodo.counts_here(r.get("doi"))), None)
    on_github = next((r["number"] for r in rows if r.get("published_at")), None)
    if on_github is None and ds.get("published_url") and rows:      # published before releases recorded it
        on_github = latest
    listed = bool(ds.get("catalogue")) and ds.get("publish_status") in ("published", "pending")
    behind = []
    if on_zenodo is not None and on_zenodo != latest:
        behind.append("zenodo")
    if on_github is not None and on_github != latest:
        behind.append("github")
    if on_github is not None and not listed and ds.get("catalogue"):
        behind.append("catalogue")
    return {"latest": latest, "zenodo": on_zenodo, "github": on_github, "catalogue": listed, "pending": ds.get("publish_status") == "pending",
            "behind": behind, "in_sync": not behind}


# ── vocabularies: a column harmonised into concepts (optional; vocabulary.py) ───────────────
class VocabularyProposeBody(BaseModel):
    unit: str
    column: str
    model: str = ""
    api_key: str = ""
    base_url: str | None = None
    use_credits: bool = False
    vocabulary_id: str | None = None     # a residual pass: propose for the values a committed vocabulary does not cover


class VocabularyDraftBody(BaseModel):
    domains: list[dict] = []
    concepts: list[dict] = []
    left_out: list[dict] = []


class VocabularyExtendBody(BaseModel):
    decisions: list[dict] = []


def _vocab_model(db, who: Principal, body, n: int = 1) -> tuple[str, str, str | None, bool]:
    """(model, key, base_url, charged) — the dashboard proposer's rule: own key or local model
    free and never stored; credits one per pass (``n`` calls); refunded by the caller on failure."""
    own = bool(body.api_key.strip()) or bool((body.base_url or "").strip())
    if own:
        return body.model, body.api_key, body.base_url, False
    if body.use_credits:
        if localmode.enabled():
            raise HTTPException(status_code=422, detail="Local mode runs on your own API key or a local model.")
        if not who.user_id:
            raise HTTPException(status_code=401, detail="Sign in to use credits, or add your own API key.")
        if not credits.offered():
            raise HTTPException(status_code=422, detail="Credits are not available on this server; add your own API key.")
        model = credits.credit_model()
        if not credits.try_consume(db, who.user_id, model=model, reason="vocabulary", n=n):
            raise HTTPException(status_code=402, detail=f"Not enough credits ({n} needed). Add your own API key.")
        return model, credits.server_key_for(providers.get_provider(model, None)), None, True
    raise HTTPException(status_code=422, detail="Choose credits, your own API key or a local model.")


def _vocab_column(db, dataset_id: str, unit: str, column: str) -> tuple[str, str]:
    """(label, help) of the column, 422 when the unit or the column does not exist."""
    from . import analysis_table, presets
    if unit == "paper":                     # a paper-level field (theory_model lives here)
        ds = records.get_dataset(db, dataset_id) or {}
        spec = presets.load_all().get((ds.get("schema_id") or "").partition("@")[0]) or {}
        f = next((f for f in (spec.get("paper") or {}).get("fields") or [] if f.get("name") == column), None)
        if f is None or f.get("type") not in ("string", "text", "enum"):
            raise HTTPException(status_code=422, detail="Choose a text paper-level field of this dataset.")
        return f.get("label") or column, f.get("help") or ""
    t = analysis_table.build(db, dataset_id, unit, owner=True, crosscheck=False, vocabulary=False)
    if t is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    col = next((c for c in t["columns"] if c["name"] == column), None)
    if col is None or col.get("scope") in ("system", "derived", "check", "vocabulary") or col.get("type") not in ("string", "text", "enum"):
        raise HTTPException(status_code=422, detail="Choose a text column of this dataset.")
    return col.get("label") or column, col.get("help") or ""


@app.get("/api/datasets/{dataset_id}/vocabularies")
def dataset_vocabularies(dataset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The dataset's vocabularies: every version for the owner, committed ones for everyone
    else; committed ones say how many live values they do not cover yet."""
    from . import vocabulary
    owner = _dataset_gate(db, dataset_id, who)
    rows = vocabulary.list_for_dataset(db, dataset_id)
    out = []
    for v in rows:
        if v["status"] != "committed" and not owner:
            continue
        item = {k: v[k] for k in ("id", "unit", "column", "version", "status", "model", "created_at", "committed_at")}
        item["n_concepts"] = len(v["concepts"]); item["n_left_out"] = len(v["left_out"])
        if v["status"] == "committed" and owner and not any(x["unit"] == v["unit"] and x["column"] == v["column"] and x["version"] > v["version"] and x["status"] == "committed" for x in rows):
            item["unresolved"] = len(vocabulary.unresolved(vocabulary.values(db, dataset_id, v["unit"], v["column"], examples=False), v["assignments"]))
        out.append(item)
    return {"vocabularies": out, "owner": owner}


@app.get("/api/vocabularies/{vid}")
def vocabulary_get(vid: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """One vocabulary with the column's current values (indexed as the concepts reference them)."""
    from . import vocabulary
    v = vocabulary.get(db, vid)
    if v is None:
        raise HTTPException(status_code=404, detail="Vocabulary not found.")
    owner = _dataset_gate(db, v["dataset_id"], who)
    if v["status"] != "committed" and not owner:
        raise HTTPException(status_code=404, detail="Vocabulary not found.")
    vals = (v.get("proposal") or {}).get("values") or vocabulary.values(db, v["dataset_id"], v["unit"], v["column"], examples=False)
    live = vocabulary.values(db, v["dataset_id"], v["unit"], v["column"], examples=False) if v["status"] == "committed" else vals
    out = {**v, "values": vals, "draft": vocabulary.as_draft(v), "owner": owner}
    if v["status"] == "committed":
        out["unresolved"] = vocabulary.unresolved(live, v["assignments"])
    out.pop("proposal", None)
    out["repairs"] = (v.get("proposal") or {}).get("repairs") or []
    return out


@app.post("/api/datasets/{dataset_id}/vocabularies/propose")
def vocabulary_propose(dataset_id: str, body: VocabularyProposeBody, who: Principal = Depends(principal_brief)) -> dict:
    """Owner, signed in: a model groups the distinct values of a text column into concepts
    (the structure pass) — or, with ``vocabulary_id``, places the values a committed
    vocabulary does not cover (map | new | skip). Either way a person reviews before anything
    is committed. Own key or local model: never stored. Credits: one per pass, refunded on failure."""
    if not who.user_id and not localmode.enabled():
        raise HTTPException(status_code=401, detail="Sign in to build a vocabulary.")
    from . import contract, vocabulary
    with records.pooled() as db:    # gate, column, values and prompt; then the connection goes back before the model call
        if not _dataset_gate(db, dataset_id, who):
            raise HTTPException(status_code=403, detail="Only the owner can build a vocabulary.")
        label, help_ = _vocab_column(db, dataset_id, body.unit, body.column)
        ds = records.get_dataset(db, dataset_id) or {}
        model, key, base_url, charged = _vocab_model(db, who, body)
        if not model:
            raise HTTPException(status_code=422, detail="Choose a model.")
        prior = vocabulary.get(db, body.vocabulary_id) if body.vocabulary_id else None
        if body.vocabulary_id and (prior is None or prior["dataset_id"] != dataset_id or prior["status"] != "committed"):
            raise HTTPException(status_code=404, detail="No committed vocabulary with that id.")
        vals = vocabulary.values(db, dataset_id, body.unit, body.column)
        if not vals:
            raise HTTPException(status_code=422, detail="The column holds no values yet.")
        if prior:
            todo = vocabulary.unresolved(vals, prior["assignments"])
            if not todo:
                return {"ok": True, "residual": True, "decisions": [], "note": "every value is covered already"}
            prompt = vocabulary.residual_prompt(ds.get("title") or "", label, vocabulary.as_draft(prior), todo)
        else:
            prompt = vocabulary.build_prompt(ds.get("title") or "", label, help_, vals)
    raw, parsed = "", None
    try:
        for nudge in ("", "\n\nReturn ONLY the JSON object described above."):
            raw = providers.generate_text(model, key, prompt + nudge, base_url=base_url, max_tokens=16384, json_mode=True)
            parsed = contract.parse_result_json(raw)
            if isinstance(parsed, dict) and (parsed.get("concepts") or parsed.get("decisions")):
                break
    except Exception as exc:  # noqa: BLE001 — provider errors
        if charged:
            _refund_credit(who, model, "vocabulary refund")
        return {"ok": False, "error": providers.extract_provider_message(exc)}
    if not isinstance(parsed, dict) or not (parsed.get("concepts") or parsed.get("decisions")):
        if charged:
            _refund_credit(who, model, "vocabulary refund")
        return {"ok": False, "error": "The model answered, but no concept in its answer could be used.", "raw": (raw or "")[:_RAW_CAP]}
    sha = vocabulary.prompt_sha(prompt)
    if prior:
        idx = {v["idx"] for v in todo}
        decisions = [d for d in parsed.get("decisions") or [] if isinstance(d, dict) and d.get("value") in idx and d.get("action") in ("map", "new", "skip")]
        return {"ok": True, "residual": True, "vocabulary_id": prior["id"], "values": todo, "decisions": decisions, "model": model,
                "prompt_sha256": sha, "charged": charged, "raw": (raw or "")[:_RAW_CAP]}
    draft, repairs = vocabulary.validate_draft(parsed, vals)
    with records.pooled() as db:
        v = vocabulary.create(db, dataset_id, unit=body.unit, column=body.column, draft=draft, model=model, prompt_sha256=sha,
                              proposal={"raw": (raw or "")[:_RAW_CAP], "repairs": repairs, "values": vals, "charged": charged}, owner_user_id=who.user_id)
    return {"ok": True, "vocabulary": {**v, "values": vals, "draft": draft, "repairs": repairs}, "prompt": prompt}


@app.patch("/api/vocabularies/{vid}")
def vocabulary_patch(vid: str, body: VocabularyDraftBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: the reviewed draft (rename, merge, reparent, direction, detach) — validated again."""
    from . import vocabulary
    v = vocabulary.get(db, vid)
    if v is None or not _dataset_gate(db, v["dataset_id"], who):
        raise HTTPException(status_code=404, detail="Vocabulary not found.")
    if v["status"] != "draft":
        raise HTTPException(status_code=409, detail="A committed vocabulary is not edited; extend it with the values it does not cover.")
    vals = (v.get("proposal") or {}).get("values") or vocabulary.values(db, v["dataset_id"], v["unit"], v["column"], examples=False)
    draft, repairs = vocabulary.validate_draft(body.model_dump(), vals)
    out = vocabulary.update_draft(db, vid, draft)
    return {**out, "values": vals, "draft": draft, "repairs": repairs}


@app.post("/api/vocabularies/{vid}/commit")
def vocabulary_commit(vid: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: the draft becomes the vocabulary the analysis table resolves with."""
    from . import vocabulary
    v = vocabulary.get(db, vid)
    if v is None or not _dataset_gate(db, v["dataset_id"], who):
        raise HTTPException(status_code=404, detail="Vocabulary not found.")
    if v["status"] != "draft":
        raise HTTPException(status_code=409, detail="Already committed.")
    vals = vocabulary.values(db, v["dataset_id"], v["unit"], v["column"], examples=False)
    prior = next((c for c in vocabulary.committed(db, v["dataset_id"]) if c["unit"] == v["unit"] and c["column"] == v["column"]), None)
    assignments = vocabulary.resolve((v.get("proposal") or {}).get("values") or vals, vocabulary.as_draft(v), (prior or {}).get("assignments"))
    out = vocabulary.commit(db, vid, assignments)
    return {**out, "unresolved": vocabulary.unresolved(vals, assignments)}


@app.post("/api/vocabularies/{vid}/extend")
def vocabulary_extend(vid: str, body: VocabularyExtendBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: the reviewed residual decisions (map | new | skip) become the next committed version."""
    from . import vocabulary
    v = vocabulary.get(db, vid)
    if v is None or not _dataset_gate(db, v["dataset_id"], who):
        raise HTTPException(status_code=404, detail="Vocabulary not found.")
    if v["status"] != "committed":
        raise HTTPException(status_code=409, detail="Commit the vocabulary first.")
    vals = vocabulary.values(db, v["dataset_id"], v["unit"], v["column"], examples=False)
    merged, notes = vocabulary.apply_decisions(vocabulary.as_draft(v), vals, body.decisions)
    draft, repairs = vocabulary.validate_draft(merged, vals)
    assignments = vocabulary.resolve(vals, draft, v["assignments"])
    nv = vocabulary.create(db, v["dataset_id"], unit=v["unit"], column=v["column"], draft=draft, model=v.get("model"), prompt_sha256=None,
                           proposal={"values": vals, "repairs": repairs + notes, "extended_from": v["id"]}, owner_user_id=who.user_id,
                           status="committed", assignments=assignments)
    return {**nv, "values": vals, "draft": draft, "repairs": repairs + notes, "unresolved": vocabulary.unresolved(vals, assignments)}


@app.delete("/api/vocabularies/{vid}")
def vocabulary_delete(vid: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: drop a draft (committed versions stay: releases were cut with them)."""
    from . import vocabulary
    v = vocabulary.get(db, vid)
    if v is None or not _dataset_gate(db, v["dataset_id"], who):
        raise HTTPException(status_code=404, detail="Vocabulary not found.")
    return {"deleted": vocabulary.delete(db, vid)}


# ── derived units: a workflow's derive steps, reviewed as drafts ─────────────────────────────

class DerivedProposeBody(BaseModel):
    model: str = ""
    api_key: str = ""
    base_url: str | None = None
    use_credits: bool = False


class DerivedPatchBody(BaseModel):
    rows: list[dict] | None = None
    decisions: dict[str, str] | None = None     # {_id: accept | reject}


def _derive_step_or_404(db, dataset_id: str, step: str) -> tuple[dict, dict]:
    from . import derived, workflows
    d = records.get_dataset(db, dataset_id) or {}
    spec, _implicit = workflows.resolve(db, d)
    st = next((s for s in derived.steps_for(spec) if s["id"] == step), None)
    if st is None:
        raise HTTPException(status_code=404, detail="The dataset's workflow has no derive step with that id.")
    return spec, st


def _derived_plan(db, dataset_id: str, st: dict) -> tuple[dict, dict]:
    from . import derived
    old = derived.committed(db, dataset_id, st["id"])
    new_ids = derived.new_since(db, dataset_id, (old or {}).get("built_from")) if old else set()
    inp = derived.input_rows(db, dataset_id, st, new_ids=new_ids)
    pl = derived.plan(inp["rows"], st)
    return inp, pl


@app.get("/api/datasets/{dataset_id}/derived")
def dataset_derived(dataset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The derive steps of the dataset's workflow with their state, and the versions made so far
    (every version for the owner, committed ones for everyone else)."""
    from . import derived, workflows
    owner = _dataset_gate(db, dataset_id, who)
    d = records.get_dataset(db, dataset_id) or {}
    spec, implicit = workflows.resolve(db, d)
    steps = []
    for st in derived.steps_for(spec):
        item = {k: st.get(k) for k in ("id", "label", "help", "over", "identity", "group_by", "input", "output")}
        item["calls"] = [{k: c.get(k) for k in ("id", "kind", "op", "by", "fields") if c.get(k) is not None} for c in st.get("calls") or [] if isinstance(c, dict)]
        item["llm_calls"] = len(derived.llm_calls(st))
        item["review"] = ws_review(spec, st)
        item.update(derived.state(db, dataset_id, st))
        steps.append(item)
    rows = derived.list_for_dataset(db, dataset_id)
    if not owner:
        rows = [r for r in rows if r["status"] == "committed"]
    run = workflows.active_run(db, dataset_id) if owner else None
    return {"owner": owner, "workflow": {"id": spec["id"], "implicit": implicit}, "steps": steps,
            "versions": [{**{k: r[k] for k in ("id", "step", "version", "status", "model", "created_at", "committed_at", "run_id")}, "n_rows": len(r["rows"])} for r in rows],
            "active_run": {"id": run["id"], "status": run["status"]} if run else None}


def ws_review(spec: dict, st: dict) -> dict:
    """The review that covers a derive step: its review step's declaration (``step`` names it),
    else none — the draft is committed at once."""
    from . import workflow_spec as ws
    return ws.review_for(spec, st["id"])


@app.get("/api/datasets/{dataset_id}/derived/{step}/plan")
def derived_plan(dataset_id: str, step: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: what making the next version would take — rows read, new records, chunks, model calls."""
    from . import derived
    if not _dataset_gate(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Only the owner plans a derived unit.")
    _spec, st = _derive_step_or_404(db, dataset_id, step)
    inp, pl = _derived_plan(db, dataset_id, st)
    return {"step": step, "n_rows": pl["n_rows"], "n_new": sum(1 for r in inp["rows"] if r.get("_new")), "n_chunks": pl["n_chunks"],
            "n_calls": pl["n_calls"], "llm_calls": pl["llm_calls"], "over_budget": bool(pl.get("over_budget")), "columns": inp["columns"],
            **derived.state(db, dataset_id, st)}


@app.post("/api/datasets/{dataset_id}/derived/{step}/propose")
def derived_propose(dataset_id: str, step: str, body: DerivedProposeBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner, signed in: make the next draft of a derive step by hand (outside a run). A
    transform-only step needs no model; model calls run on the owner's key or local model (never
    stored) or on credits, one per call, refunded on failure. The draft is reviewed row by row."""
    from . import derived
    if not _dataset_gate(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Only the owner builds a derived unit.")
    if not who.user_id and not localmode.enabled():
        raise HTTPException(status_code=401, detail="Sign in to build a derived unit.")
    _spec, st = _derive_step_or_404(db, dataset_id, step)
    inp, pl = _derived_plan(db, dataset_id, st)
    if not inp["rows"]:
        raise HTTPException(status_code=422, detail="The step's input has no rows yet.")
    model, key, base_url, charged = None, None, None, False
    if pl["n_calls"]:
        if pl.get("over_budget"):
            raise HTTPException(status_code=422, detail=f"The step would make {pl['n_calls']} model calls (the limit is {derived.MAX_CALLS}): narrow the input or add a transform first.")
        model, key, base_url, charged = _vocab_model(db, who, body, n=pl["n_calls"])
    try:
        res = derived.run_step(db, dataset_id, st, model=model, api_key=key, base_url=base_url, owner_user_id=who.user_id)
    except Exception as exc:  # noqa: BLE001 — provider errors and the chain's own refusals
        if charged:
            credits.refund(db, who.user_id, model=model, n=pl["n_calls"], reason="derive refund")
        return {"ok": False, "error": providers.extract_provider_message(exc) if not isinstance(exc, ValueError) else str(exc)}
    return {"ok": True, "n_calls": res["n_calls"], "repairs": res["repairs"], "derived": derived.review(db, res["draft"]["id"])}


def _derived_or_404(db, did: str, who: Principal, *, write: bool = False) -> tuple[dict, bool]:
    from . import derived
    d = derived.get(db, did)
    if d is None:
        raise HTTPException(status_code=404, detail="No derived unit with that id.")
    owner = _dataset_gate(db, d["dataset_id"], who)
    if (not owner and d["status"] != "committed") or (write and not owner):
        raise HTTPException(status_code=404 if not write else 403, detail="No derived unit with that id." if not write else "Only the owner reviews a draft.")
    return d, owner


@app.get("/api/derived/{did}/review")
def derived_review(did: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """A version as the change it proposes against the committed one before it: per row a
    computed verdict, the fields that changed, the new records that explain it."""
    from . import derived
    d, owner = _derived_or_404(db, did, who)
    out = derived.review(db, did)
    try:
        spec, st = _derive_step_or_404(db, d["dataset_id"], d["step"])
        out["step"] = {k: st.get(k) for k in ("id", "label", "help", "over", "identity", "output")}
        out["step"]["review"] = ws_review(spec, st)
        out["step"]["calls"] = [{k: c.get(k) for k in ("id", "kind", "op") if c.get(k) is not None} for c in st.get("calls") or [] if isinstance(c, dict)]
    except HTTPException:
        out["step"] = None
    out["owner"] = owner
    if not owner:
        out["derived"] = {**out["derived"], "proposal": {}}
    return out


@app.patch("/api/derived/{did}")
def derived_patch(did: str, body: DerivedPatchBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: edit a draft's rows (validated against the step) or record per-row decisions."""
    from . import derived
    d, _owner = _derived_or_404(db, did, who, write=True)
    if d["status"] != "draft":
        raise HTTPException(status_code=409, detail="Only a draft can be edited.")
    rows = None
    if body.rows is not None:
        _spec, st = _derive_step_or_404(db, d["dataset_id"], d["step"])
        rows, _repairs = derived.validate_rows(body.rows, st, set(derived.current_record_ids(db, d["dataset_id"])))
    decisions = None
    if body.decisions is not None:
        decisions = {k: v for k, v in body.decisions.items() if v in ("accept", "reject")}
    out = derived.update_draft(db, did, rows=rows, decisions=decisions)
    if out is None:
        raise HTTPException(status_code=409, detail="Only a draft can be edited.")
    return derived.review(db, did)


@app.post("/api/derived/{did}/commit")
def derived_commit(did: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: commit the draft (rows marked reject are dropped); a run waiting on it goes on."""
    from . import derived, workflows
    d, _owner = _derived_or_404(db, did, who, write=True)
    out = derived.commit(db, did)
    if out is None:
        raise HTTPException(status_code=409, detail="Only a draft can be committed.")
    run = workflows.active_run(db, d["dataset_id"])
    if run:
        workflows.advance(db, run["id"])
    db.commit()
    return derived.review(db, did)


@app.delete("/api/derived/{did}")
def derived_delete(did: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import derived
    _d, _owner = _derived_or_404(db, did, who, write=True)
    n = derived.delete(db, did)
    if not n:
        raise HTTPException(status_code=409, detail="Only a draft can be deleted.")
    db.commit()
    return {"deleted": True}


class PageProposeBody(BaseModel):
    group: str
    key: str
    keyed_by: str                        # the entries column whose value keys this page
    model: str = ""
    api_key: str = ""
    base_url: str | None = None
    use_credits: bool = False


class PageDraftBody(BaseModel):
    title: str | None = None
    sections: list
    curated_md: str | None = None


@app.get("/api/datasets/{dataset_id}/pages")
def dataset_pages(dataset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Every page of the dataset (all versions), plus the declared update steps with their
    state — what the dataset page's Update card paints."""
    from . import pages, presets, vocabulary
    owner = _dataset_gate(db, dataset_id, who)
    rows = pages.list_for_dataset(db, dataset_id)
    if not owner:                                     # drafts are the owner's working state
        rows = [r for r in rows if r["status"] == "committed"]
    ds = records.get_dataset(db, dataset_id) or {}
    spec = presets.load_all().get((ds.get("schema_id") or "").partition("@")[0]) or {}
    steps = []
    for st in ((spec.get("meta") or {}).get("update") or []):
        item = dict(st)
        if st.get("type") == "vocabulary":
            vs = [v for v in vocabulary.list_for_dataset(db, dataset_id)
                  if v["column"] == st.get("column") and v["status"] == "committed"]
            item["state"] = "missing" if not vs else "committed"
            if vs:
                v = vocabulary.get(db, max(vs, key=lambda x: x["version"])["id"])
                item["version"] = v["version"]
                item["unresolved"] = len(vocabulary.unresolved(
                    vocabulary.values(db, dataset_id, v["unit"], v["column"], examples=False), v["assignments"]))
        if st.get("type") == "pages":
            mine = [r for r in rows if r["group"] == st.get("group")]
            now = set(pages.current_record_ids(db, dataset_id))
            item["pages"] = [{"key": r["key"], "version": r["version"], "status": r["status"], "id": r["id"],
                              "stale": bool(set((r.get("built_from") or {}).get("record_ids") or []) ^ now)}
                             for r in mine]
        steps.append(item)
    return {"pages": rows, "steps": steps, "owner": owner}


@app.post("/api/datasets/{dataset_id}/pages/propose")
def page_propose(dataset_id: str, body: PageProposeBody, who: Principal = Depends(principal_brief)) -> dict:
    """Owner, signed in: ONE model call writes or updates one page from the dataset's own
    rows. The draft is reviewed as a CHANGE against the committed version — never silently
    applied. Own key or local model: never stored. Credits: one per pass, refunded on failure."""
    from . import contract, pages, vocabulary
    with records.pooled() as db:    # gate, rows, prior page and prompt; then the connection goes back before the model call
        if not _dataset_gate(db, dataset_id, who):
            raise HTTPException(status_code=403, detail="Only the owner can build pages.")
        if not who.user_id and not localmode.enabled():
            raise HTTPException(status_code=401, detail="Sign in to build a page.")
        ds = records.get_dataset(db, dataset_id) or {}
        rows = pages.rows_for(db, dataset_id, body.keyed_by, body.key)
        if not rows:
            raise HTTPException(status_code=422, detail=f"No rows have {body.keyed_by} = {body.key!r}.")
        model, key, base_url, charged = _vocab_model(db, who, body)
        old = pages.committed(db, dataset_id, body.group, body.key)
        allowed = {r["record_id"] for r in rows if r.get("record_id")}
        new_ids = pages.new_since(db, dataset_id, (old or {}).get("built_from")) & allowed
        concept = None
        for v in vocabulary.committed(db, dataset_id):
            for c in v.get("concepts") or []:
                if c.get("id") == body.key:
                    concept = c
        prompt = pages.build_prompt(ds.get("title") or "", body.group, body.key, concept=concept,
                                    old_page=old, curated_md=(old or {}).get("curated_md"),
                                    rows=rows, reads=pages.paper_reads(db, dataset_id), new_ids=new_ids)
    raw, parsed = "", None
    try:
        for nudge in ("", "\n\nReturn ONLY the JSON object described above."):
            raw = providers.generate_text(model, key, prompt + nudge, base_url=base_url, max_tokens=16384, json_mode=True)
            parsed = contract.parse_result_json(raw)
            if isinstance(parsed, dict) and parsed.get("sections"):
                break
    except Exception as exc:  # noqa: BLE001 — provider errors
        if charged:
            _refund_credit(who, model, "page refund")
        return {"ok": False, "error": providers.extract_provider_message(exc)}
    if not isinstance(parsed, dict) or not parsed.get("sections"):
        if charged:
            _refund_credit(who, model, "page refund")
        return {"ok": False, "error": "The model answered, but no usable section came back.", "raw": (raw or "")[:_RAW_CAP]}
    draft, repairs = pages.validate_draft(parsed, allowed, new_ids, (old or {}).get("sections"))
    with records.pooled() as db:
        pg = pages.create(db, dataset_id, group=body.group, key=body.key, draft=draft,
                          curated_md=(old or {}).get("curated_md"), model=model,
                          prompt_sha256=pages.prompt_sha(prompt), basis=pages.built_from(db, dataset_id),
                          proposal={"raw": (raw or "")[:_RAW_CAP], "repairs": repairs, "keyed_by": body.keyed_by, "charged": charged},
                          owner_user_id=who.user_id)
    return {"ok": True, "page": pg, "repairs": repairs}


@app.get("/api/pages/{pid}/review")
def page_review(pid: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The draft as a CHANGE: per-section verdicts against the committed version (computed,
    never the model's own account), the inline word diff, and each section's sources split
    into new-since-the-old-page (the triggers) and carried."""
    from . import pages
    pg = pages.get(db, pid)
    if pg is None or not _dataset_gate(db, pg["dataset_id"], who):
        raise HTTPException(status_code=404, detail="Page not found.")
    old = None
    if pg["status"] == "draft":
        old = pages.committed(db, pg["dataset_id"], pg["group"], pg["key"])
    new_ids = pages.new_since(db, pg["dataset_id"], (old or {}).get("built_from"))
    labels = {r[0]: f"{r[1] or r[2] or ''} · {r[3]}".strip(" ·")
              for r in db.execute(
                  """SELECT r.id::text, p.title, d.filename, r.entry_index
                     FROM record r JOIN extraction_document d ON d.id = r.document_id
                     LEFT JOIN paper p ON p.id = r.paper_id
                     WHERE r.dataset_id = %s::uuid""", (pg["dataset_id"],)).fetchall()}
    return {"page": pg, "committed": old,
            "diff": pages.section_diff((old or {}).get("sections") or [], pg["sections"], new_ids),
            "labels": labels,
            "repairs": (pg.get("proposal") or {}).get("repairs") or []}


@app.patch("/api/pages/{pid}")
def page_patch(pid: str, body: PageDraftBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: the reviewed draft — edited section text, the curated lede — validated again."""
    from . import pages
    pg = pages.get(db, pid)
    if pg is None or not _dataset_gate(db, pg["dataset_id"], who):
        raise HTTPException(status_code=404, detail="Page not found.")
    allowed = {s2 for s in pg["sections"] for s2 in s.get("sources") or []}
    for s in body.sections if isinstance(body.sections, list) else []:
        for s2 in (s.get("sources") or []) if isinstance(s, dict) else []:
            allowed.add(s2)
    draft, repairs = pages.validate_draft({"title": body.title or pg["title"], "sections": body.sections,
                                           "change_log": pg["change_log"]}, allowed, set(), None)
    out = pages.update_draft(db, pid, title=draft["title"], sections=draft["sections"], curated_md=body.curated_md)
    if out is None:
        raise HTTPException(status_code=409, detail="Only drafts can be edited.")
    return {"page": out, "repairs": repairs}


@app.post("/api/pages/{pid}/commit")
def page_commit(pid: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import pages
    pg = pages.get(db, pid)
    if pg is None or not _dataset_gate(db, pg["dataset_id"], who):
        raise HTTPException(status_code=404, detail="Page not found.")
    out = pages.commit(db, pid)
    if out is None:
        raise HTTPException(status_code=409, detail="Already committed.")
    return {"page": out}


@app.delete("/api/pages/{pid}")
def page_delete(pid: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: drop a draft (committed versions stay: releases were cut with them)."""
    from . import pages
    pg = pages.get(db, pid)
    if pg is None or not _dataset_gate(db, pg["dataset_id"], who):
        raise HTTPException(status_code=404, detail="Page not found.")
    return {"deleted": pages.delete(db, pid)}


# ── workflows: the process a dataset is built with, and its runs ────────────────
class WorkflowPlanBody(BaseModel):
    new_pdfs: list[dict] | None = None     # [{sha256, filename}] the page has staged
    reextract: bool = False                # re-run papers under an older contract and replace them
    use_credits: bool = False
    model: str | None = None


class WorkflowValidateBody(BaseModel):
    spec: dict


class UserWorkflowBody(BaseModel):
    spec: dict | None = None               # the document (normalised and validated on the way in)
    visibility: str | None = None          # private | public


class RunResumeBody(BaseModel):
    step_id: str | None = None
    override: bool = False                 # go on although drawn records are unchecked (recorded on the gate)
    api_key: str = ""                      # a run waiting on a key (needs_key:<step>): the owner's key, used now, never stored
    base_url: str | None = None
    model: str = ""


class RunCompleteBody(BaseModel):
    step_id: str


class RunRetryBody(BaseModel):
    pdf_sha256: str | None = None
    model: str | None = None
    api_key: str | None = None
    base_url: str | None = None


def _refuse_run(db, document_id: str | None) -> None:
    """A run of a pipeline is evidence, not a reviewed document: it is read, never edited or
    deleted on its own (its final carries the review and takes the runs with it)."""
    if document_id and records.document_role(db, document_id) == "run":
        raise HTTPException(status_code=409, detail="This is a run of a pipeline: review and edit its final document instead.")


def _run_or_404(db, run_id: str, who: Principal, *, coder_too: bool = False) -> dict:
    from . import coders, workflows
    run = workflows.get_run(db, run_id)
    if run is None or not (workflows.is_run_owner(run, who) or (coder_too and coders.coder_of_run(db, run, who))):
        raise HTTPException(status_code=404, detail="Run not found.")
    return run


def _refused(exc) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"message": str(exc), **exc.extra} if exc.extra else str(exc))


@app.get("/api/workflows")
def workflows_list(db=Depends(get_db), b: brands.Brand = Depends(brand), who: Principal = Depends(principal)) -> dict:
    """The bundled workflows: what they run, pinned to which contracts — and the caller's own
    (``personal``, ``owned``) plus everyone's public ones."""
    from . import user_workflows, workflow_spec as ws, workflows
    out = []
    for spec in workflows.load_all().values():
        meta = spec.get("meta") or {}
        if meta.get("hidden") or not b.shows_preset(meta):
            continue
        out.append({"id": spec["id"], "contract": ws.workflow_id(spec), "version": spec.get("version", 1), "title": meta.get("title"),
                    "tagline": meta.get("tagline"), "has_card": ws.has_card(spec),
                    "steps": [{"id": st["id"], "kind": st["kind"], "label": st.get("label"), "preset": st.get("preset"), "source": st.get("source"),
                               "review": ws.review_of(st) if st["kind"] == "review" else None, "over": st.get("over") if st["kind"] == "review" else None,
                               "check": st.get("check"), "dataset": st.get("dataset")} for st in spec["steps"]],
                    "presets": [p for _s, p in ws.pins(spec)]})
    if who.user_id or who.session_id or localmode.enabled():
        for row in user_workflows.list_for(db, who):
            out.append(user_workflows.summary(row, who))
    return {"workflows": out}


class WorkflowProposeBody(BaseModel):
    questions: list[str] = []
    context: str = ""
    feedback: str = ""
    previous: dict | None = None         # an earlier proposal to revise (free)
    use_credits: bool = False
    api_key: str = ""
    base_url: str | None = None
    model: str | None = None


@app.post("/api/workflows/propose")
def workflows_propose(body: WorkflowProposeBody, b: brands.Brand = Depends(brand), who: Principal = Depends(principal_brief)) -> dict:
    """A model proposes a workflow for what the user wants from their papers — a preset to use or
    a new one, the steps around it — inside the grammar; the validator checks it and the person
    reviews it in the editor before anything is saved. Own key or self-hosted model: never stored,
    no ledger. Credits: ONE per proposal; a revision with feedback is free; a failed proposal is
    refunded. Runs in the web process, so the server key is never queued."""
    if not who.user_id and not localmode.enabled():
        raise HTTPException(status_code=401, detail="Sign in to propose a workflow.")
    import hashlib
    from . import contract, workflow_propose
    own = bool(body.api_key.strip()) or bool((body.base_url or "").strip())
    revision = bool(body.previous and isinstance(body.previous, dict) and body.previous.get("workflow"))
    charged = False
    with records.pooled() as db:                 # gate, credit and prompt; the connection goes back before the model call
        if own:
            model, key, base_url = body.model, body.api_key, body.base_url
        elif body.use_credits:
            if localmode.enabled():
                raise HTTPException(status_code=422, detail="Local mode runs on your own API key or a local model.")
            if not credits.offered():
                raise HTTPException(status_code=422, detail="Credits are not available on this server; add your own API key.")
            model = credits.credit_model()
            key, base_url = credits.server_key_for(providers.get_provider(model, None)), None
            if not revision:
                if not credits.try_consume(db, who.user_id, model=model, reason="workflow"):
                    raise HTTPException(status_code=402, detail="No credits left. Add your own API key.")
                charged = True
        else:
            raise HTTPException(status_code=422, detail="Choose credits, your own API key or a local model.")
        if not model:
            raise HTTPException(status_code=422, detail="Choose a model.")
        questions = [{"id": f"q{k + 1}", "text": q.strip()[:400]} for k, q in enumerate(body.questions) if isinstance(q, str) and q.strip()][:workflow_propose.MAX_QUESTIONS]
        cat = workflow_propose.catalogue(db, who, b)
        prompt = workflow_propose.build_prompt(questions, cat, context=body.context, previous=body.previous if revision else None, feedback=body.feedback)
    attempts, raw, proposal = 0, "", None
    try:
        nudge = ""
        for _ in range(2):
            attempts += 1
            raw = providers.generate_text(model, key, prompt + nudge, base_url=base_url, max_tokens=16384, json_mode=True)
            parsed = contract.parse_result_json(raw)
            if not isinstance(parsed, dict) or not (parsed.get("workflow") or parsed.get("preset")):
                nudge = "\n\nReturn ONLY the JSON object described above, with a \"preset\" and a \"workflow\"."; proposal = None
                continue
            with records.pooled() as db:
                proposal = workflow_propose.normalize(db, parsed, who, questions=questions)
            if not proposal["errors"]:
                break
            nudge = "\n\nYour last answer had these problems; return the whole corrected JSON object:\n- " + "\n- ".join(proposal["errors"][:8])
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - provider errors (bad key, quota, unreachable server)
        if charged:
            _refund_credit(who, model, "workflow refund")
        return {"ok": False, "error": providers.extract_provider_message(exc)}
    if proposal is None:
        if charged:
            _refund_credit(who, model, "workflow refund")
        text = (raw or "").strip()
        why = ("The model returned nothing." if not text
               else "The model's answer was cut off before the JSON ended (it ran out of output tokens)." if not text.rstrip("`\n ").endswith(("}", "]"))
               else "The model answered, but not with a preset and a workflow.")
        return {"ok": False, "error": f"{why} Try again or rephrase what you want from the papers.", "raw": text[:_RAW_CAP], "prompt": prompt, "model": model, "attempts": attempts}
    out = {"ok": True, **proposal, "questions": questions,
           "proposal": {"model": model, "provider": providers.get_provider(model, base_url), "attempts": attempts, "charged": charged,
                        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(), "registry_version": workflow_propose.REGISTRY_VERSION,
                        "feedback": body.feedback[:400] or None, "raw": (raw or "")[:_RAW_CAP]},
           "prompt": prompt}
    if who.user_id and not own:
        with records.pooled() as db:
            out["credits"] = credits.summary(db, who.user_id)
    return out


@app.get("/api/workflows/grammar")
def workflow_grammar() -> dict:
    """What a workflow document may say, for the editor: the step kinds, the review options
    (purposes when this engine has them), the checks' outcomes."""
    from . import checks, workflow_spec as ws
    return {"kinds": list(ws.KINDS), "families": {"extract": ["extract"], "check": ["check"], "review": ["review"], "release": ["release"]},
            "review": {"modes": [m for m in ws.REVIEW_MODES if m != "none"], "units": list(ws.REVIEW_UNITS), "blocks": list(ws.BLOCKS),
                       "purposes": list(getattr(ws, "PURPOSES", ()))},
            "on_fail": list(checks.ON_FAIL), "severities": list(checks.SEVERITIES), "max_k": ws.MAX_K, "sources": list(ws.SOURCES)}


@app.get("/api/checks")
def checks_list() -> dict:
    """The checks registry: what each check reads and finds, its parameters with their types and
    defaults — what the workflow editor offers."""
    from . import checks
    return {"checks": [{"id": cid, "label": reg.get("label"), "description": reg.get("description"), "contains": list(reg.get("contains") or []), "applies_to": reg.get("applies_to") or {}, "inputs": reg.get("inputs", 1),
                        "params": reg.get("params") or {}, "codes": reg.get("codes") or {}, "needs_companion": bool(reg.get("needs_companion"))}
                       for cid, reg in checks.REGISTRY.items()]}


def _user_workflow_or_404(db, workflow_id: str, who: Principal) -> dict:
    from . import user_workflows
    row = user_workflows.get(db, workflow_id)
    if row is None or not user_workflows.readable(row, who):
        raise HTTPException(status_code=404, detail="Workflow not found.")
    return row


def _checked_workflow(db, doc: dict, who: Principal) -> tuple[dict, list[str]]:
    """Normalise and validate a posted document; 422 with every error at once. A pin to a
    personal preset the caller may not read is refused too."""
    from . import workflow_spec as ws, workflows
    try:
        spec = ws.normalize(doc)
    except ws.WorkflowError as exc:
        raise HTTPException(status_code=422, detail={"message": "Invalid workflow", "errors": exc.errors, "warnings": []})
    errs, warns = workflows.validate_for(db, spec)
    for _s, pin in ws.pins(spec):
        base = ws.preset_base(pin)
        row = records.get_personal_preset(db, base)
        if row is not None and row.get("visibility") != "public" and not records.is_preset_owner(db, base, who):
            errs.append(f"preset {base!r} is someone else's private preset")
    if errs:
        raise HTTPException(status_code=422, detail={"message": "Invalid workflow", "errors": errs, "warnings": warns})
    return spec, warns


@app.post("/api/workflows")
def workflow_create(body: UserWorkflowBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Store a workflow of the caller's own (the editor's Save): validated like a bundled one,
    its id minted so no bundled id is ever shadowed."""
    from . import user_workflows
    if not who.user_id and not who.session_id and not localmode.enabled():
        raise HTTPException(status_code=401, detail="Sign in to save a workflow.")
    if not isinstance(body.spec, dict):
        raise HTTPException(status_code=422, detail={"message": "Invalid workflow", "errors": ["spec: the workflow document is required"], "warnings": []})
    if body.visibility not in (None, "private", "public"):
        raise HTTPException(status_code=422, detail="visibility must be 'private' or 'public'.")
    spec, warns = _checked_workflow(db, body.spec, who)
    row = user_workflows.create(db, spec, owner_user_id=who.user_id, session_id=who.session_id, visibility=body.visibility or "private")
    db.commit()
    return {**user_workflows.summary(row, who), "spec": row["spec"], "warnings": warns, "spec_sha": row["spec_sha"]}


@app.get("/api/templates")
def templates_list(db=Depends(get_db)) -> dict:
    """The bundled review templates: what each asks, for which preset."""
    from . import templates
    out = []
    for tpl in templates.load_all().values():
        meta = tpl.get("meta") or {}
        if meta.get("hidden"):
            continue
        out.append({"id": tpl["id"], "template_id": templates.template_id(tpl), "version": tpl.get("version", 1), "for": tpl.get("for"),
                    "title": meta.get("title"), "tagline": meta.get("tagline"), "verify": tpl.get("verify"),
                    "stages": [{"id": s["id"], "label": s.get("label"), "blocks": len(s.get("blocks") or [])} for s in tpl.get("stages") or []]})
    return {"templates": out}


@app.get("/api/templates/{template_id}")
def template_get(template_id: str, db=Depends(get_db)) -> dict:
    """One template, resolved against its preset (the questions' options expanded)."""
    from . import templates
    tpl = templates.get(template_id)
    if tpl is None:
        raise HTTPException(status_code=404, detail="Template not found.")
    return templates.resolved(tpl, _template_pspec(db, tpl))


class TemplateValidateBody(BaseModel):
    template: dict


@app.post("/api/templates/validate")
def template_validate(body: TemplateValidateBody, db=Depends(get_db)) -> dict:
    """Validate a template document against the preset it is for."""
    from . import presets, templates
    try:
        tpl = templates.normalize(body.template)
    except templates.TemplateError as exc:
        return {"ok": False, "errors": exc.errors, "warnings": [], "template_id": None}
    meta = presets.get(tpl.get("for"), db) if isinstance(tpl.get("for"), str) else None
    pspec = meta.get("spec") if isinstance(meta, dict) else None
    errs, warns = templates.validate(tpl, pspec) if pspec else templates.validate(tpl)
    return {"ok": not errs, "errors": errs, "warnings": warns, "template_id": templates.template_id(tpl) if not errs and isinstance(tpl.get("id"), str) else None}


@app.get("/api/workflows/cards")
def workflow_cards_list(db=Depends(get_db), b: brands.Brand = Depends(brand), who: Principal = Depends(principal)) -> dict:
    """Public: every curated workflow this brand offers, with its steps, pins, review policy,
    latest release, citation and counts of what was built with it."""
    from . import workflow_cards
    out: dict = {"cards": workflow_cards.inventory(db, b)}
    user = _viewer(db, who)
    if admins.is_admin(user):
        from . import zenodo
        out["viewer"] = {"is_admin": True}
        out["zenodo"] = zenodo.status(db, user)
    return out


@app.get("/api/workflows/{workflow_id}/card")
def workflow_card(workflow_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Public: the card of a curated workflow — its text, every step documented, releases and
    citations, the public datasets built with it, the verification roll-up. Not gated by brand."""
    from . import user_workflows, workflow_cards
    user = _viewer(db, who)
    out = workflow_cards.card(db, workflow_id, viewer_is_admin=admins.is_admin(user), user=user)
    if out is None:                                        # a user workflow: a plain page, no prose, no releases
        row = user_workflows.get(db, workflow_id)
        if row is not None and user_workflows.readable(row, who):
            out = workflow_cards.user_card(db, row, owned=user_workflows.is_owner(db, workflow_id, who))
    if out is None:
        raise HTTPException(status_code=404, detail="No card for this workflow.")
    return out


@app.get("/api/workflows/{workflow_id}/steps/{step_id}")
def workflow_step_doc(workflow_id: str, step_id: str, db=Depends(get_db), b: brands.Brand = Depends(brand),
                      who: Principal = Depends(principal)) -> dict:
    """Public: one step of a workflow explained — what it does, how it works, the prompt it
    sends and the code it runs — for the workflow's page, where a click on a step of the diagram
    opens it. Answers for the workflows the card endpoint answers for; a preset the viewer may
    not read shows no prompt."""
    from . import step_docs, user_workflows, workflow_cards
    from . import workflows as _wf
    wid = workflow_id.partition("@")[0]
    spec = workflow_cards.card_workflows().get(wid)
    if spec is None and wid in workflow_cards.preset_workflows():      # what a public preset runs as: no card of its own
        spec = _wf.get_workflow(wid)
    if spec is None:
        row = user_workflows.get(db, workflow_id)
        if row is not None and user_workflows.readable(row, who):
            spec = row["spec"]
    out = step_docs.describe(db, spec, step_id, can_read_preset=lambda pid: presets.is_visible(db, pid, who),
                             source_url=(b.links or {}).get("source")) if spec is not None else None
    if out is None:
        raise HTTPException(status_code=404, detail="No such step.")
    return out


@app.get("/api/workflows/{workflow_id}/releases/{number}/bundle")
def workflow_release_bundle(workflow_id: str, number: int, db=Depends(get_db)):
    """Public: one release as a zip — a loadable workflow directory (workflow.json, card.md, any
    derive prompt) plus steps.md, CITATION.cff and a README; the same files a deposit holds."""
    from fastapi.responses import Response

    from . import workflow_bundle, workflow_cards, workflow_releases, zenodo
    wid = workflow_id.partition("@")[0]
    rel = workflow_releases.get_by_number(db, wid, number)
    if rel is None:
        raise HTTPException(status_code=404, detail="No such release.")
    files = workflow_bundle.build(rel["spec"], rel, doi=rel["doi"] if zenodo.counts_here(rel.get("doi")) else None,
                                  concept_doi=workflow_releases.concept_doi(db, wid), card_url=workflow_cards.card_url(wid))
    return Response(content=workflow_bundle.as_zip(files, wid, number), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{wid}-v{number}.zip"'})


class WorkflowReleaseBody(BaseModel):
    notes: str = ""
    doi: bool = False


def _mint_workflow(db, rel: dict, who: Principal) -> dict:
    from . import workflow_cards, zenodo
    wid = rel["workflow_id"]
    return zenodo.deposit_workflow(db, rel, minted_by=who.user_id, card_url=workflow_cards.card_url(wid),
                                   dataset_dois=workflow_cards.dataset_dois_for(db, wid))


@app.post("/api/workflows/{workflow_id}/releases")
def workflow_release_create(workflow_id: str, body: WorkflowReleaseBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Moderators only: cut the next release of a curated workflow as shipped now. 404 for a
    workflow without a card, 409 when nothing changed since the latest release."""
    from . import workflow_releases, zenodo
    user = _require_admin(db, who)
    try:
        rel = workflow_releases.create(db, workflow_id, notes=body.notes, created_by=who.user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    out: dict = {**workflow_releases.public_row(rel), "problems": []}
    if body.doi:
        why = "Zenodo isn’t configured on this server." if not zenodo.configured() else zenodo.may_mint(db, user)
        if why:
            out["problems"].append(f"no DOI: {why}")
        else:
            try:
                out.update(workflow_releases.public_row(_mint_workflow(db, rel, who)))
            except RuntimeError as exc:
                out["problems"].append(f"no DOI: {exc}")
    return out


@app.post("/api/workflows/{workflow_id}/releases/{number}/doi")
def workflow_release_doi(workflow_id: str, number: int, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Moderators only: mint the DOI of a workflow release on Zenodo."""
    from . import workflow_releases, zenodo
    user = _require_admin(db, who)
    rel = workflow_releases.get_by_number(db, workflow_id.partition("@")[0], number)
    if rel is None:
        raise HTTPException(status_code=404, detail="No such release.")
    if not zenodo.configured():
        raise HTTPException(status_code=400, detail="Zenodo isn’t configured on this server.")
    if zenodo.counts_here(rel.get("doi")):
        raise HTTPException(status_code=409, detail=f"Release v{number} already has a DOI: {rel['doi']}")
    why = zenodo.may_mint(db, user)
    if why:
        raise HTTPException(status_code=403, detail=why)
    try:
        rel = _mint_workflow(db, rel, who)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return {**workflow_releases.public_row(rel), "minted": True}


@app.get("/api/workflows/{workflow_id}")
def workflow_detail(workflow_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """A bundled workflow, or a user workflow the caller may read (the owner's, or a public one)."""
    from . import user_workflows, workflow_spec as ws, workflows
    spec = workflows.get_workflow(workflow_id)
    row = None
    if spec is None:
        row = _user_workflow_or_404(db, workflow_id, who)
        spec = row["spec"]
    errs, warns = workflows.validate_for(db, spec)
    return {"spec": spec, "contract": ws.workflow_id(spec), "spec_sha": ws.spec_sha(spec), "errors": errs, "warnings": warns,
            "later": workflows.later_problems(spec), "card_md": (spec.get("card") or {}).get("text"),
            "personal": row is not None, "owned": bool(row and user_workflows.is_owner(db, workflow_id, who)),
            "visibility": row["visibility"] if row else None, "version": row["version"] if row else spec.get("version", 1)}


@app.patch("/api/workflows/{workflow_id}")
def workflow_update(workflow_id: str, body: UserWorkflowBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The owner saves a new document (the version moves, the contract follows) or changes the
    visibility. A bundled workflow is not editable: duplicate it with POST."""
    from . import user_workflows, workflows
    if workflows.get_workflow(workflow_id) is not None:
        raise HTTPException(status_code=409, detail="A bundled workflow is read-only; save a copy of your own.")
    _user_workflow_or_404(db, workflow_id, who)
    if not user_workflows.is_owner(db, workflow_id, who):
        raise HTTPException(status_code=403, detail="Only the owner edits a workflow.")
    if body.visibility not in (None, "private", "public"):
        raise HTTPException(status_code=422, detail="visibility must be 'private' or 'public'.")
    spec, warns = (None, [])
    if body.spec is not None:
        spec, warns = _checked_workflow(db, body.spec, who)
    row = user_workflows.update(db, workflow_id, spec=spec, visibility=body.visibility)
    db.commit()
    return {**user_workflows.summary(row, who), "spec": row["spec"], "warnings": warns, "spec_sha": row["spec_sha"]}


@app.delete("/api/workflows/{workflow_id}")
def workflow_delete(workflow_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The owner deletes a workflow nothing runs any more (409 while a dataset or project
    declares it)."""
    from . import user_workflows, workflows
    if workflows.get_workflow(workflow_id) is not None:
        raise HTTPException(status_code=409, detail="A bundled workflow cannot be deleted.")
    _user_workflow_or_404(db, workflow_id, who)
    if not user_workflows.is_owner(db, workflow_id, who):
        raise HTTPException(status_code=403, detail="Only the owner deletes a workflow.")
    using = user_workflows.declared_by(db, workflow_id)
    if using:
        raise HTTPException(status_code=409, detail=f"{len(using)} dataset{'s' if len(using) != 1 else ''} still run{'' if len(using) != 1 else 's'} this workflow; take them off it first.")
    n = user_workflows.delete(db, workflow_id)
    db.commit()
    return {"deleted": n}


@app.post("/api/workflows/validate")
def workflow_validate(body: WorkflowValidateBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Every problem of a document at once, and — when it validates — its contract and the
    normalised document (what the editor draws)."""
    from . import workflow_spec as ws, workflows
    if not who.user_id and not who.session_id and not localmode.enabled():
        raise HTTPException(status_code=401, detail="Log in to validate a workflow.")
    try:
        spec = ws.normalize(body.spec)
    except ws.WorkflowError as exc:
        return {"ok": False, "errors": exc.errors, "warnings": [], "contract": None, "spec": None}
    errs, warns = workflows.validate_for(db, spec)
    return {"ok": not errs, "errors": errs, "warnings": warns, "later": workflows.later_problems(spec),
            "contract": ws.workflow_id(spec) if not errs else None, "spec": spec}


@app.get("/api/datasets/{dataset_id}/workflow")
def dataset_workflow(dataset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The dataset page's Workflow panel: the declared steps with their state, the active run,
    the past runs, the release gate. Anyone who may see the dataset sees the states; the owner
    also sees the work a run would do and may start one."""
    from . import coders, workflows
    role = _dataset_access(db, dataset_id, who)
    out = workflows.panel(db, dataset_id, who=who, owner=role == "owner")
    if role == "coder" or coders.is_coder(db, dataset_id, who):   # the owner too, once they are one of the people
        out["viewer_coder"] = next(({"user_id": c["user_id"], "label": c["label"]} for c in coders.coders_of(db, dataset_id) if c["user_id"] == who.user_id), None)
    return out


@app.get("/api/datasets/{dataset_id}/workflow/steps/{step_id}")
def dataset_workflow_step(dataset_id: str, step_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """One step of the dataset's workflow in detail — how it is set up and, run by run, the papers
    it ran on and what came of each (the Workflow card's panel under the diagram). Whoever sees the
    Workflow card may read it; error messages only the owner."""
    from . import step_detail
    role = _dataset_access(db, dataset_id, who)
    out = step_detail.detail(db, dataset_id, step_id, owner=role == "owner")
    if out is None:
        raise HTTPException(status_code=404, detail="No such step in this dataset's workflow.")
    return out


class GroupLinkBody(BaseModel):
    role: str
    dataset_id: str | None = None          # an existing dataset of mine under the role's preset
    create: bool = False                   # else: make an empty one
    title: str | None = None


@app.get("/api/datasets/{dataset_id}/group")
def dataset_group(dataset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The dataset group this dataset belongs to (the workflow's dataset roles and their datasets),
    and — for the owner — the datasets that could fill an unlinked role."""
    from . import workflow_spec as ws, workflows
    owner = _dataset_access(db, dataset_id, who) == "owner"
    d = records.get_dataset(db, dataset_id) or {}
    spec, _implicit = workflows.resolve(db, d)
    roles = ws.roles(spec)
    grp = workflows.group_of(db, d) or {"id": d.get("group_id"), "role": d.get("group_role"), "roles": {}}
    out = {"id": grp.get("id"), "role": grp.get("role"), "roles": []}
    for role, info in roles.items():
        linked = grp["roles"].get(role)
        item = {"role": role, "step": info["step"], "label": info["label"], "preset": info["preset"], "dataset": linked, "candidates": []}
        if owner and not linked:
            base = ws.preset_base(info["preset"])
            item["candidates"] = [{"id": r[0], "title": r[1]} for r in db.execute(
                """SELECT id::text, title FROM dataset WHERE split_part(schema_id, '@', 1) = %s AND group_id IS NULL AND id <> %s::uuid
                     AND ((%s::uuid IS NOT NULL AND owner_user_id = %s::uuid) OR (%s::text IS NOT NULL AND session_id = %s))
                   ORDER BY created_at DESC LIMIT 50""",
                (base, dataset_id, who.user_id if records._is_uuid(who.user_id or "") else None, who.user_id if records._is_uuid(who.user_id or "") else None,   # noqa: SLF001
                 who.session_id, who.session_id)).fetchall()]
        out["roles"].append(item)
    return out


class WorkflowDatasetBody(BaseModel):
    workflow: str                                  # a bundled workflow id
    title: str | None = None
    datasets: dict[str, str] | None = None         # {role: an existing dataset of mine under that role's preset}


@app.post("/api/workflow-datasets")
def workflow_dataset_create(body: WorkflowDatasetBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Make the dataset a workflow runs on: for a workflow over several presets, a workflow
    dataset with my datasets linked into their roles (the others are linked or created on its
    page); for a workflow over one preset, a new dataset of that preset carrying the workflow."""
    from . import workflows
    if not who.user_id and not who.session_id:
        raise HTTPException(status_code=401, detail="Sign in to make a project.")
    spec = workflows.get_workflow(body.workflow)
    if spec is None:                                      # a user workflow: the caller's own, or a public one
        from . import user_workflows
        row = user_workflows.get(db, body.workflow)
        spec = row["spec"] if row and user_workflows.readable(row, who) else None
    if spec is None:
        raise HTTPException(status_code=404, detail="Workflow not found.")
    errs, _w = workflows.validate_for(db, spec)
    if errs:
        raise HTTPException(status_code=422, detail="This workflow does not validate here: " + "; ".join(errs[:3]))
    try:
        d = workflows.create_workflow_dataset(db, spec, owner_user_id=who.user_id, session_id=who.session_id,
                                              title=body.title, members=body.datasets, who=who)
    except workflows.RunRefused as exc:
        raise _refused(exc)
    db.commit()
    return {k: d.get(k) for k in ("id", "kind", "title", "workflow", "group_id", "group_role")}


@app.get("/api/workflow-datasets")
def workflow_datasets_mine(db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """My workspace → Workflows: my workflow datasets and my datasets running a declared workflow,
    each with its linked datasets and what its latest run is doing."""
    from . import workflows
    return {"workflows": workflows.list_mine(db, owner_user_id=who.user_id, session_id=who.session_id)}


@app.post("/api/datasets/{dataset_id}/group/link")
def dataset_group_link(dataset_id: str, body: GroupLinkBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: fill a role of the group — link one of my datasets under that role's preset, or
    create an empty one. The linked dataset takes the same workflow."""
    from . import workflows
    if not _dataset_gate(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Only the owner links datasets.")
    d = records.get_dataset(db, dataset_id) or {}
    try:
        grp = workflows.link_role(db, d, body.role, other_id=body.dataset_id if not body.create else None, create_title=body.title, who=who)
    except workflows.RunRefused as exc:
        raise _refused(exc)
    db.commit()
    return grp


@app.post("/api/datasets/{dataset_id}/workflow/plan")
def dataset_workflow_plan(dataset_id: str, body: WorkflowPlanBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: what a run would do with the staged papers — per step the work and the calls, the
    credits it needs, what cannot run yet."""
    from . import workflows
    if not _dataset_gate(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Only the owner plans a run.")
    try:
        return workflows.plan(db, dataset_id, who=who, new_pdfs=body.new_pdfs, reextract=body.reextract,
                              use_credits=body.use_credits, model=body.model)
    except LookupError:
        raise HTTPException(status_code=404, detail="Dataset not found.")


@app.post("/api/datasets/{dataset_id}/workflow/runs")
def dataset_workflow_start(dataset_id: str, body: WorkflowPlanBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner, signed in: start a run from the same inputs as the plan. Credits for every planned
    call are spent now; the page then posts each staged PDF to /api/extract (or the pipeline
    uploads its files to /api/ingest-pdf) with the run and step ids."""
    from . import workflows
    if not _dataset_gate(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Only the owner starts a run.")
    if not who.user_id and not localmode.enabled():
        raise HTTPException(status_code=401, detail="Log in to run a workflow.")
    try:
        return workflows.start(db, dataset_id, who=who, new_pdfs=body.new_pdfs, reextract=body.reextract,
                               use_credits=body.use_credits, model=body.model)
    except workflows.RunRefused as exc:
        raise _refused(exc)


@app.get("/api/datasets/{dataset_id}/workflow/runs")
def dataset_workflow_runs(dataset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import workflows
    if not _dataset_gate(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Only the owner sees the runs.")
    return {"runs": [{k: v for k, v in r.items() if k not in ("workflow", "plan")} for r in workflows.list_runs(db, dataset_id)]}


@app.get("/api/workflow-runs/{run_id}")
def workflow_run_get(run_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The run with its steps, gates and papers — advanced first, so a poll never shows a run
    that is waiting on nothing."""
    from . import workflows
    run = _run_or_404(db, run_id, who, coder_too=True)
    if run["status"] not in workflows.TERMINAL:
        run = workflows.advance(db, run_id) or run
    return workflows.run_view(db, run)


@app.post("/api/workflow-runs/{run_id}/advance")
def workflow_run_advance(run_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import workflows
    _run_or_404(db, run_id, who)
    return workflows.run_view(db, workflows.advance(db, run_id))


@app.post("/api/workflow-runs/{run_id}/resume")
def workflow_run_resume(run_id: str, body: RunResumeBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import workflows
    try:
        return workflows.resume(db, run_id, who=who, step_id=body.step_id, override=body.override,
                                api_key=body.api_key or None, base_url=(body.base_url or "").strip() or None, model=body.model or None)
    except workflows.RunRefused as exc:
        raise _refused(exc)


@app.post("/api/workflow-runs/{run_id}/complete")
def workflow_run_complete(run_id: str, body: RunCompleteBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The owner says a supplied step has everything it will get."""
    from . import workflows
    try:
        return workflows.complete_uploads(db, run_id, who=who, step_id=body.step_id)
    except workflows.RunRefused as exc:
        raise _refused(exc)


@app.post("/api/workflow-runs/{run_id}/cancel")
def workflow_run_cancel(run_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import workflows
    try:
        return workflows.cancel(db, run_id, who=who)
    except workflows.RunRefused as exc:
        raise _refused(exc)


@app.post("/api/workflow-runs/{run_id}/retry")
def workflow_run_retry(run_id: str, body: RunRetryBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Re-run the failed papers of a live step from the PDFs the run kept. A credit run uses
    the server's key; an own-key run passes the key here, as /api/extract does."""
    from . import workflows
    try:
        run, failed = workflows.failed_jobs(db, run_id, who=who, pdf_sha256=body.pdf_sha256)
    except workflows.RunRefused as exc:
        raise _refused(exc)
    if run["status"] in workflows.TERMINAL:
        raise HTTPException(status_code=409, detail=f"The run is {run['status']}.")
    from . import passes
    from . import workflow_spec as ws
    kinds = {sid: st.get("kind") for sid, st in ws.steps_by_id(run["workflow"]).items()}
    chain, plain = [j for j in failed if kinds.get(j["step_id"]) in ("pass", "compute")], [j for j in failed if kinds.get(j["step_id"]) not in ("pass", "compute")]
    try:
        out = workflows.requeue_papers(db, run, plain, who=who, api_key=body.api_key or None, base_url=body.base_url, model=body.model or None) if plain else {"retried": [], "skipped": []}
        if chain:
            more = passes.requeue_papers(db, run, chain, api_key=body.api_key or None, base_url=(body.base_url or "").strip() or None, model=body.model or None)
            out = {"retried": out["retried"] + more["retried"], "skipped": out["skipped"] + more["skipped"]}
    except workflows.RunRefused as exc:
        raise _refused(exc)
    db.commit()
    workflows.advance(db, run_id)
    return {**out, "run": workflows.run_view(db, workflows.get_run(db, run_id))}


@app.get("/api/workflow-runs/{run_id}/queue/{step_id}")
def workflow_run_queue(run_id: str, step_id: str, coder: str | None = None, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """A review gate as a worklist: the drawn (or all) records of the step in order, with their
    verdicts, the documents they sit in, the progress and what comes next. The owner's, or a
    reader's of a public dataset (states only)."""
    from . import coders, review_gate, workflows
    run = workflows.get_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    as_coder = None
    if coders.coder_of_run(db, run, who):
        as_coder = who.user_id                                  # a coder's queue: their assignment alone — the owner's too, once they are one of the people
    elif not workflows.is_run_owner(run, who):
        d = records.get_dataset(db, run["dataset_id"]) or {}
        if d.get("visibility") != "public":
            raise HTTPException(status_code=404, detail="Run not found.")
    if coder and workflows.is_run_owner(run, who):                 # the owner looking at one coder's queue
        as_coder = coder
    sr = next((s for s in workflows.step_runs(db, run_id) if s["step_id"] == step_id), None)
    if sr is None:
        raise HTTPException(status_code=404, detail="Step not found.")
    out = review_gate.queue(db, run, sr, coder=as_coder)
    if not workflows.is_run_owner(run, who):                         # the attention checks are the owner's to read
        (out.get("gate") or {}).pop("plants", None)
    return out


class AssignBody(BaseModel):
    step_id: str
    document_id: str
    coders: list[str] = []                 # user ids of the dataset's coders who review this paper


@app.post("/api/workflow-runs/{run_id}/assign")
def workflow_run_assign(run_id: str, body: AssignBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The owner's hand on one paper's assignment in a gate reviewed by coders: who reviews it."""
    from . import review_gate, workflows
    run = _run_or_404(db, run_id, who)
    sr = next((s for s in workflows.step_runs(db, run_id) if s["step_id"] == body.step_id), None)
    if sr is None or not (sr.get("review") or {}).get("coders"):
        raise HTTPException(status_code=404, detail="No coders' gate on this step.")
    try:
        out = review_gate.reassign(db, sr, body.document_id, body.coders)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.commit()
    return {**out, "gate": review_gate.state(db, workflows.get_step_run(db, sr["id"]))}


@app.get("/api/workflow-runs/{run_id}/plants")
def workflow_run_plants(run_id: str, step: str | None = None, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The owner's list of the run's planted errors (paperlens/plants.py): per coder and paper the
    unit shown altered, how, and whether the coder caught it — what an analysis leaves out."""
    from . import coders as _coders, plants
    run = _run_or_404(db, run_id, who)
    labels = _coders.labels_for(db, run["dataset_id"]) if run.get("dataset_id") else {}
    where, args = ("p.run_id = %s::uuid AND p.step_id = %s", (run_id, step)) if step else ("p.run_id = %s::uuid", (run_id,))
    out = []
    for p in plants.with_status(db, where, args):
        doc = db.execute("SELECT filename FROM extraction_document WHERE id = %s::uuid", (p["document_id"],)).fetchone()
        out.append({**{k: p[k] for k in ("step_id", "document_id", "unit", "kind", "field", "question", "original", "planted", "status", "first_answer")},
                    "filename": doc[0] if doc else None, "coder_user_id": p["coder_user_id"],
                    "coder": (labels.get(p["coder_user_id"]) or {}).get("label") or "coder", "created_at": p["created_at"].isoformat() if p.get("created_at") else None})
    return {"plants": out}


@app.get("/api/workflow-runs/{run_id}/issues")
def workflow_run_issues(run_id: str, step: str | None = None, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """What the run's checks found."""
    from . import checks
    _run_or_404(db, run_id, who)
    return {"findings": checks.for_run(db, run_id, step)}


@app.get("/api/datasets/{dataset_id}/crosscheck")
def dataset_crosscheck(dataset_id: str, release: int | None = None, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The dataset checked against its companion (claims' point estimates against the tables'
    cells): one verdict per row, live or as frozen in a release. Whoever may see the dataset may
    see the check; without a companion it only says whether a check applies."""
    from . import crosscheck, releases
    _dataset_gate(db, dataset_id, who)
    rel = None
    if release is not None:
        rel = releases.get_by_number(db, dataset_id, release, with_snapshot=True)
        if rel is None:
            raise HTTPException(status_code=404, detail="This dataset has no such release.")
    out = crosscheck.run(db, dataset_id, release=rel)
    if out is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    return out


@app.post("/api/datasets/{dataset_id}/releases/{number}/doi")
def dataset_release_doi(dataset_id: str, number: int, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Signed-in owner only (owning every record): mint a DOI for this release on Zenodo (a new
    version of the dataset's Zenodo record). Permanent and issued under the server's Zenodo
    account, so guarded: the allow-list when set, a daily cap per account, a release with papers.
    400 when Zenodo is not configured. A release that already has its DOI is not minted again:
    the call then only (re)sends the DOI to the GitHub copy, so a missed pull request can be redone."""
    from . import auth, github_publish, releases, zenodo
    if not _dataset_gate(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Only the owner can mint a DOI.")
    if not zenodo.configured():
        raise HTTPException(status_code=400, detail="Zenodo isn’t configured on this server.")
    if not records.dataset_records_all_owned(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="This dataset holds records you don't own.")
    rel = releases.get_by_number(db, dataset_id, number)
    if rel is None:
        raise HTTPException(status_code=404, detail="This dataset has no such release.")
    if zenodo.counts_here(rel.get("doi")):
        minted, fresh = rel, False                                   # resending is not minting: not capped
    else:
        why = zenodo.may_mint(db, auth.get_user(db, who.user_id) if who.user_id else None)
        if why:
            raise HTTPException(status_code=401 if not who.user_id else 403, detail=why)
        if not ((rel.get("stats") or {}).get("n_papers") or 0):
            raise HTTPException(status_code=409, detail="This release holds no papers; a DOI is for data.")
        try:
            minted, fresh = zenodo.deposit(db, rel), True
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
    out = {**releases.public_row(minted), "minted": fresh}
    # on GitHub already (a recorded publication, or a published dataset whose latest release this is):
    # the copy there learns its DOI through a small pull request
    ds = records.get_dataset(db, dataset_id) or {}
    on_github = bool(minted.get("published_at")) or (bool(ds.get("published_url")) and (releases.latest(db, dataset_id) or {}).get("number") == number)
    if on_github and github_publish.token():
        try:
            out["github"] = github_publish.push_release_doi(db, minted)
        except Exception as exc:                                     # the DOI exists either way; say what did not follow
            out["github"] = {"error": f"the GitHub copy could not be updated: {exc}"}
    elif not fresh:
        raise HTTPException(status_code=409, detail=f"Release v{number} already has a DOI: {minted['doi']}")
    return out


@app.get("/api/datasets/{dataset_id}/releases/pending")
def dataset_release_pending(dataset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner only: what the next release would contain (changes, what is not reviewed yet, the badge)."""
    from . import releases, zenodo
    if not _dataset_gate(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Only the owner can create releases.")
    out = releases.pending(db, dataset_id)
    # a dataset with a DOI publishes its releases as new versions on Zenodo first
    out["has_doi"] = any(zenodo.counts_here(r.get("doi")) for r in releases.list_for_dataset(db, dataset_id))
    return out


@app.get("/api/datasets/{dataset_id}/releases/{number}/export")
def dataset_release_export(dataset_id: str, number: int, file: str | None = None, db=Depends(get_db),
                           who: Principal = Depends(principal)):
    """A release as static files (release.json, tables/<unit>.json, evidence.json, README.md): a
    zip, or ONE of the files with ``?file=``. What a dashboard written outside Metalens reads.
    Same gate as the dataset; never file names, document ids or geometry."""
    from . import release_export
    _dataset_gate(db, dataset_id, who)
    files = release_export.build(db, _release_or_404(db, dataset_id, number))
    if file:
        if file not in files:
            raise HTTPException(status_code=404, detail="This release has no such file.")
        kind = "text/markdown; charset=utf-8" if file.endswith(".md") else "application/json"
        return Response(content=files[file], media_type=kind)
    slug = (records.get_dataset(db, dataset_id) or {}).get("slug") or "dataset"
    name = f"{slug}-v{number}"
    return Response(content=release_export.as_zip(files, name), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})


# ── dashboards built outside Metalens, registered on the dataset ────────────────────────────────
class ExternalDashboardBody(BaseModel):
    title: str
    url: str
    repo_url: str | None = None
    manifest_url: str | None = None


@app.get("/api/datasets/{dataset_id}/external-dashboards")
def external_dashboards_list(dataset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import external_dashboards, releases
    _dataset_gate(db, dataset_id, who)
    latest = releases.latest(db, dataset_id)
    return {"dashboards": external_dashboards.list_for_dataset(db, dataset_id), "latest_release": latest["number"] if latest else None}


def _dataset_owner_or_moderator(db, dataset_id: str, who: Principal) -> None:
    """The owner — or, on a dataset imported from the datasets repository (which has no owner
    at all), a moderator: the same rule that lets a moderator delete one. 403 otherwise."""
    if _dataset_gate(db, dataset_id, who):
        return
    if not records.dataset_is_ownerless(db, dataset_id):
        raise HTTPException(status_code=403, detail="Only the owner can manage dashboards here.")
    _require_admin(db, who)


@app.post("/api/datasets/{dataset_id}/external-dashboards")
def external_dashboards_create(dataset_id: str, body: ExternalDashboardBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner (or a moderator, on an ownerless GitHub-imported dataset), signed in:
    register a dashboard hosted elsewhere; it is checked right away."""
    from . import external_dashboards
    _dataset_owner_or_moderator(db, dataset_id, who)
    if not who.user_id and not localmode.enabled():
        raise HTTPException(status_code=401, detail="Sign in to register a dashboard.")
    for u in (body.url, body.repo_url, body.manifest_url):
        if u and not external_dashboards.valid_url(u):
            raise HTTPException(status_code=422, detail=f"Not an http(s) URL: {u}")
    if not body.title.strip():
        raise HTTPException(status_code=422, detail="A title is needed.")
    ext = external_dashboards.create(db, dataset_id=dataset_id, owner_user_id=who.user_id, title=body.title, url=body.url,
                                     repo_url=body.repo_url, manifest_url=body.manifest_url)
    return external_dashboards.check(db, ext)


@app.post("/api/external-dashboards/{ext_id}/check")
def external_dashboards_check(ext_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import external_dashboards
    ext = external_dashboards.get(db, ext_id)
    if ext is None:
        raise HTTPException(status_code=404, detail="Not found.")
    _dataset_gate(db, ext["dataset_id"], who)
    return external_dashboards.check(db, ext)


class ExternalDashboardPatch(BaseModel):
    preview_url: str | None = None            # "" or null clears it; the manifest's image is used again


@app.patch("/api/external-dashboards/{ext_id}")
def external_dashboards_patch(ext_id: str, body: ExternalDashboardPatch, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner only: supply the tile image directly, instead of the one the page's manifest names."""
    from . import external_dashboards
    ext = external_dashboards.get(db, ext_id)
    if ext is None:
        raise HTTPException(status_code=404, detail="Not found.")
    _dataset_owner_or_moderator(db, ext["dataset_id"], who)
    try:
        return external_dashboards.set_preview(db, ext_id, body.preview_url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/external-dashboards/pending")
def external_dashboards_pending(db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Moderators only: what is waiting to be listed on the public Dashboards page."""
    from . import external_dashboards
    _require_admin(db, who)
    return {"dashboards": external_dashboards.list_pending(db)}


@app.post("/api/external-dashboards/{ext_id}/approve")
def external_dashboards_approve(ext_id: str, approved: bool = True, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Moderators only: list this registration publicly, or take it off the page again."""
    from . import external_dashboards
    user = _require_admin(db, who)
    if external_dashboards.get(db, ext_id) is None:
        raise HTTPException(status_code=404, detail="Not found.")
    return external_dashboards.set_approved(db, ext_id, by_user_id=user["id"], approved=approved)


@app.delete("/api/external-dashboards/{ext_id}")
def external_dashboards_delete(ext_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import external_dashboards
    ext = external_dashboards.get(db, ext_id)
    if ext is None:
        raise HTTPException(status_code=404, detail="Not found.")
    _dataset_owner_or_moderator(db, ext["dataset_id"], who)
    return {"deleted": external_dashboards.delete(db, ext_id)}


class ReleaseBody(BaseModel):
    group: bool = True                     # release the other datasets of the group with this one
    notes: str = ""
    doi: bool = False           # mint a DOI on Zenodo first (the ground truth), so the copies name it
    publish: str | None = None  # then publish the release: "github+metalens" | "github" | None (keep it here)
    allow_stale: bool = False   # release although a gate step of the workflow is stale or missing (recorded)
    override_gates: bool = False   # release although a review gate still wants verdicts (recorded)


def _release_members(db, grp: dict, who: Principal, body: ReleaseBody, *, skip: str | None = None) -> tuple[list[dict], list[str]]:
    """Freeze every linked dataset of a group (but ``skip``), each under its own number and gate
    (``releases.release_members``). Returns ``(released, problems)``."""
    from . import releases
    done, problems = releases.release_members(db, grp, notes=body.notes, created_by=who.user_id, allow_stale=body.allow_stale,
                                              override_gates=body.override_gates, who=who, skip=skip)
    return [{k: m[k] for k in ("role", "dataset_id", "number", "unchanged") if k in m and not (k == "unchanged" and not m[k])} for m in done], problems


@app.post("/api/datasets/{dataset_id}/releases")
def dataset_release_create(dataset_id: str, body: ReleaseBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner only: freeze the dataset as it is now into the next release. 409 when nothing changed.
    A workflow dataset holds no records: releasing it releases each linked dataset."""
    from . import releases
    if not _dataset_gate(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Only the owner can create releases.")
    d0 = records.get_dataset(db, dataset_id) or {}
    if d0.get("kind") == "workflow":
        from . import workflows
        grp = workflows.group_of(db, d0) or {"roles": {}}
        if not grp["roles"]:
            raise HTTPException(status_code=409, detail="No dataset is linked to this workflow yet.")
        done, problems = _release_members(db, grp, who, body)
        if done and all(x.get("unchanged") for x in done) and not problems:
            raise HTTPException(status_code=409, detail="Nothing changed in the linked datasets since their last releases.")
        return {"group": done, "problems": problems}
    if not records.dataset_records_all_owned(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="This dataset holds records you don't own.")
    last = releases.latest(db, dataset_id)
    if last and not releases.changed_since(db, dataset_id, last):
        raise HTTPException(status_code=409, detail=f"Nothing changed since release v{last['number']}.")
    try:
        rel = releases.create(db, dataset_id, reason="manual", notes=body.notes, created_by=who.user_id,
                              allow_stale=body.allow_stale, override_gates=body.override_gates)
    except releases.GateClosed as exc:
        raise HTTPException(status_code=409, detail={"message": str(exc), "gate": exc.gate})
    out: dict = {**releases.public_row(rel), "problems": []}
    # the other datasets of the group are frozen with it (each under its own number and gate)
    from . import workflows
    grp = workflows.group_of(db, records.get_dataset(db, dataset_id) or {})
    if grp and body.group:
        me = next((r for r, info in grp["roles"].items() if info["dataset_id"] == dataset_id), None)
        others, problems = _release_members(db, grp, who, body, skip=dataset_id)
        out["group"] = ([{"role": me, "dataset_id": dataset_id, "number": rel["number"]}] if me else []) + others
        out["problems"] += problems
    # Zenodo first: it reserves the DOI the GitHub copy and the catalogue then name
    if body.doi:
        from . import auth, zenodo
        why = None if not zenodo.configured() else zenodo.may_mint(db, auth.get_user(db, who.user_id) if who.user_id else None)
        if not zenodo.configured():
            why = "Zenodo isn’t configured on this server."
        if why:
            out["problems"].append(f"no DOI: {why}")
        else:
            try:
                rel = zenodo.deposit(db, rel); out.update(releases.public_row(rel))
            except RuntimeError as exc:
                out["problems"].append(f"no DOI: {exc}")
    if body.publish:
        try:
            out["publish"] = _publish_dataset(db, dataset_id, who, body.publish, rel["number"])
        except HTTPException as exc:
            out["problems"].append(f"not published: {exc.detail}")
    return out


# ── dashboards: questions → blocks → D3, every mark traceable ───────────────────
@app.get("/api/analysis/templates")
def analysis_templates() -> dict:
    """The building blocks a dashboard is made of: figure, table and key-number templates with
    their slots. Icons, slot editors and the validator all read this one declaration."""
    from . import dashboard_spec
    return dashboard_spec.registry()


class DashboardValidateBody(BaseModel):
    dataset_id: str
    spec: dict | None = None            # None → the default dashboard for this dataset


@app.post("/api/dashboards/validate")
def dashboards_validate(body: DashboardValidateBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Validate (and repair) a dashboard spec against the dataset's columns; without a spec,
    return the deterministic default dashboard. Sufficiency is computed here from the data."""
    from . import dashboard_spec, dashboards
    owner = _dataset_gate(db, body.dataset_id, who)
    if body.spec is None:
        spec, report = dashboards.default_spec(db, body.dataset_id, owner=owner)
        return {"spec": spec, "report": report, "default": True}
    tables, default = dashboards.tables_for(db, body.dataset_id, owner=owner)
    spec, report = dashboard_spec.validate({**body.spec, "dataset_id": body.dataset_id}, tables, default_unit=default)
    return {"spec": spec, "report": report, "default": False}


class DashboardProposeBody(BaseModel):
    dataset_id: str
    questions: list[str] = []
    model: str = ""
    api_key: str = ""
    base_url: str | None = None
    use_credits: bool = False
    dashboard_id: str | None = None      # a re-proposal on a saved dashboard (free, capped)
    feedback: str = ""
    previous: dict | None = None
    keep: list[str] = []
    context: str = ""                    # free-text background and requests for the planner


FREE_REPROPOSALS = 5
_RAW_CAP = 64_000          # characters of the model's answer kept


@app.post("/api/dashboards/propose")
def dashboards_propose(body: DashboardProposeBody, who: Principal = Depends(principal_brief)) -> dict:
    """A model proposes the dashboard's STRUCTURE for the user's questions, out of our building
    blocks; the validator repairs and checks it against the data, and a person reviews it
    before anything is built. Own key or self-hosted model: never stored, no ledger. Credits:
    ONE credit per dashboard; re-proposals with feedback are free (up to FREE_REPROPOSALS),
    and a failed proposal is refunded. Runs in the web process, so the server key is never queued."""
    if not who.user_id and not localmode.enabled():
        raise HTTPException(status_code=401, detail="Sign in to build dashboards.")
    import hashlib
    from . import contract, dashboard_spec, dashboards
    with records.pooled() as db:    # gate, credit, tables and prompt; then the connection goes back before the model call
        owner = _dataset_gate(db, body.dataset_id, who)
        own = bool(body.api_key.strip()) or bool((body.base_url or "").strip())
        revision = bool(body.previous and (body.previous.get("blocks") or []))
        charged = False
        if own:
            model, key, base_url = body.model, body.api_key, body.base_url
        elif body.use_credits:
            if localmode.enabled():
                raise HTTPException(status_code=422, detail="Local mode runs on your own API key or a local model.")
            if not who.user_id:
                raise HTTPException(status_code=401, detail="Sign in to use credits, or add your own API key.")
            if not credits.offered():
                raise HTTPException(status_code=422, detail="Credits are not available on this server; add your own API key.")
            model = credits.credit_model()
            key, base_url = credits.server_key_for(providers.get_provider(model, None)), None
            prior = dashboards.get(db, body.dashboard_id) if body.dashboard_id else None
            n_prior = int(((prior or {}).get("proposal") or {}).get("attempts_total") or 0) if prior and dashboards.owns(who, prior) else 0
            free = revision and (n_prior < FREE_REPROPOSALS if prior else True)
            if not free:
                if not credits.try_consume(db, who.user_id, model=model, reason="dashboard"):
                    raise HTTPException(status_code=402, detail="No credits left. Add your own API key, or start from the default dashboard.")
                charged = True
        else:
            raise HTTPException(status_code=422, detail="Choose credits, your own API key or a local model; or start from the default dashboard.")
        if not model:
            raise HTTPException(status_code=422, detail="Choose a model.")

        tables, default = dashboards.tables_for(db, body.dataset_id, owner=owner)
        questions = [{"id": f"q{k + 1}", "text": q.strip()[:400]} for k, q in enumerate(body.questions) if isinstance(q, str) and q.strip()][:12]
        prompt = dashboard_spec.build_prompt(questions, tables, default, previous=body.previous if revision else None,
                                             feedback=body.feedback, keep=body.keep, context=body.context)
    attempts, raw, spec, report = 0, "", None, None
    try:
        for nudge in ("", "\n\nReturn ONLY the JSON object described above, with at least one block."):
            attempts += 1
            raw = providers.generate_text(model, key, prompt + nudge, base_url=base_url, max_tokens=16384, json_mode=True)
            parsed = contract.parse_result_json(raw)
            parsed = parsed if isinstance(parsed, dict) else {"blocks": parsed} if isinstance(parsed, list) else {}
            if revision and body.keep:                       # locked blocks survive verbatim, whatever came back
                locked = [b for b in body.previous.get("blocks") or [] if b.get("id") in body.keep]
                parsed["blocks"] = locked + [b for b in parsed.get("blocks") or [] if isinstance(b, dict) and b.get("id") not in body.keep]
            for b in parsed.get("blocks") or []:
                if isinstance(b, dict) and b.get("origin") not in ("user", "default"):
                    b["origin"] = "llm"
            parsed["context"] = body.context                 # the user's, never the model's
            if revision:                                     # a revision keeps the look and the labels the user settled on
                prev = body.previous or {}
                parsed["theme"] = prev.get("theme")
                parsed["column_labels"] = prev.get("column_labels")
                new_labels = parsed.get("value_labels") if isinstance(parsed.get("value_labels"), dict) else {}
                parsed["value_labels"] = {**new_labels, **{c: {**(new_labels.get(c) or {}), **m} for c, m in (prev.get("value_labels") or {}).items() if isinstance(m, dict)}}
            spec, report = dashboard_spec.validate({**parsed, "questions": questions, "dataset_id": body.dataset_id}, tables, default_unit=default)
            if spec["blocks"]:
                break
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - provider errors (bad key, quota, unreachable server)
        if charged:
            _refund_credit(who, model, "dashboard refund")
        return {"ok": False, "error": providers.extract_provider_message(exc)}
    if not spec or not spec["blocks"]:
        if charged:
            _refund_credit(who, model, "dashboard refund")
        text = (raw or "").strip()
        why = ("The model returned nothing." if not text
               else "The model's answer was cut off before the JSON ended (it ran out of output tokens)." if not text.rstrip("`\n ").endswith(("}", "]"))
               else "The model answered, but no block in its answer could be used.")
        return {"ok": False, "error": f"{why} Try again, rephrase the questions, or start from the default dashboard.",
                "raw": text[:_RAW_CAP], "prompt": prompt, "report": report or {"dropped": [], "repairs": []}, "model": model, "attempts": attempts}
    out = {"ok": True, "spec": spec, "report": report,
           "proposal": {"model": model, "provider": providers.get_provider(model, base_url), "attempts": attempts, "charged": charged,
                        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                        "registry_version": dashboard_spec.REGISTRY_VERSION, "feedback": body.feedback[:400] or None,
                        # the model's verbatim answer: shown in the composer (to debug, to keep) and stored
                        # with the dashboard for its owner. The prompt is returned once and never stored.
                        "raw": (raw or "")[:_RAW_CAP]},
           "prompt": prompt}
    with records.pooled() as db:
        if who.user_id and not own:
            out["credits"] = credits.summary(db, who.user_id)
        if body.dashboard_id:                                    # count the attempt on the saved dashboard
            prior = dashboards.get(db, body.dashboard_id)
            if prior and dashboards.owns(who, prior):
                dashboards.count_proposal(db, body.dashboard_id)
    return out


class DashboardCreateBody(BaseModel):
    dataset_id: str
    title: str = ""
    spec: dict
    proposal: dict | None = None


def _dashboard_or_404(db, dashboard_id: str, who: Principal, *, write: bool = False) -> dict:
    from . import dashboards
    d = dashboards.get(db, dashboard_id)
    if d is None or not (dashboards.owns(who, d) if write else dashboards.visible(db, d, who)):
        raise HTTPException(status_code=404, detail="Dashboard not found.")
    return d


@app.post("/api/dashboards")
def dashboards_create(body: DashboardCreateBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Save a dashboard over a dataset the caller may see (their own, or a public one). The spec
    is validated again here: what is stored is always a clean spec."""
    from . import dashboard_spec, dashboards
    if not who.user_id and not localmode.enabled():
        raise HTTPException(status_code=401, detail="Sign in to build dashboards.")   # dashboards are kept, updated and published: account work
    owner = _dataset_gate(db, body.dataset_id, who)
    tables, default = dashboards.tables_for(db, body.dataset_id, owner=owner)
    spec, _report = dashboard_spec.validate({**body.spec, "dataset_id": body.dataset_id}, tables, default_unit=default)
    if not spec["blocks"]:
        raise HTTPException(status_code=422, detail="A dashboard needs at least one valid block.")
    ds = records.get_dataset(db, body.dataset_id) or {}
    prop = {k: v for k, v in (body.proposal or {}).items() if k in ("model", "provider", "prompt_sha256", "registry_version", "attempts", "feedback", "created_at")}
    if isinstance((body.proposal or {}).get("raw"), str):
        prop["raw"] = body.proposal["raw"][:_RAW_CAP]
    return dashboards.create(db, dataset_id=body.dataset_id, title=(body.title.strip() or spec.get("title") or f"{ds.get('title') or 'Dataset'}: dashboard")[:200],
                             spec=spec, proposal=prop or None, owner_user_id=who.user_id, session_id=who.session_id)


@app.get("/api/dashboards")
def dashboards_list(dataset: str | None = None, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Dashboards of one dataset the caller may see, or (without ``dataset``) the caller's own."""
    from . import dashboards
    if dataset:
        _dataset_gate(db, dataset, who)
        return {"dashboards": dashboards.list_for_dataset(db, dataset, who)}
    return {"dashboards": dashboards.list_mine(db, who)}


def _dashboard_view(db, d: dict, who: Principal, view: str | None) -> tuple[str, dict | None]:
    """Which face of a dashboard the caller gets: ('draft', None) = the owner's live working copy;
    ('published', release) = the frozen page over its pinned release; ('live', None) = a public
    dashboard from before releases existed. Only the owner may ask for the draft."""
    from . import dashboards, releases
    mine = dashboards.owns(who, d)
    if view not in (None, "draft", "published"):
        raise HTTPException(status_code=422, detail="view is 'draft' or 'published'.")
    if view == "draft" and not mine:
        raise HTTPException(status_code=404, detail="Dashboard not found.")
    if (view == "published" or not mine) and dashboards.is_published(d):
        return "published", releases.get(db, d["published_release_id"], with_snapshot=True)
    if view == "published":
        raise HTTPException(status_code=404, detail="This dashboard is not published.")
    return ("draft" if mine else "live"), None


@app.get("/api/dashboards/public")
def dashboards_public(db=Depends(get_db)) -> dict:
    from . import dashboards, external_dashboards
    return {"metalens": dashboards.list_public(db), "external": external_dashboards.list_public(db)}


@app.get("/api/dashboards/{dashboard_id}")
def dashboards_get(dashboard_id: str, view: str | None = None, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """A dashboard. Its owner gets the draft (``?view=published`` shows them the public page);
    everyone else gets the published page: the frozen spec over the pinned release."""
    from . import dashboards, releases
    d = _dashboard_or_404(db, dashboard_id, who)
    face, rel = _dashboard_view(db, d, who, view)
    mine = dashboards.owns(who, d)
    out = {"id": d["id"], "dataset_id": d["dataset_id"], "grammar": d["grammar"], "visibility": d["visibility"], "view": face,
           "title": d.get("published_title") or d["title"] if face == "published" else d["title"],
           "spec": d["published_spec"] if face == "published" else d["spec"],
           "created_at": d["created_at"], "updated_at": d["published_at"] if face == "published" else d["updated_at"],
           "release": {k: rel[k] for k in ("number", "created_at", "content_sha")} if rel else None,
           "published": dashboards.is_published(d), "can_edit": mine,
           "author": dashboards.author_name(db, d, records.get_dataset(db, d["dataset_id"]))}
    if mine:                                                # the owner's bookkeeping; never for readers
        pinned = rel or (releases.get(db, d["published_release_id"]) if d.get("published_release_id") else None)
        latest = releases.latest(db, d["dataset_id"])
        out.update({"rev": d["rev"], "proposal": d.get("proposal"), "published_at": d.get("published_at"),
                    "draft_differs": dashboards.is_published(d) and (d["spec"] != d["published_spec"] or d["title"] != d.get("published_title")),
                    "update": {"pinned": pinned["number"] if pinned else None, "latest": latest["number"] if latest else None,
                               "available": bool(pinned and latest and latest["number"] > pinned["number"]),
                               "head_changed": releases.changed_since(db, d["dataset_id"], latest)} if dashboards.is_published(d) else None})
    return out


def _dashboard_data_source(db, dashboard_id: str, who: Principal, view: str | None) -> tuple[dict, bool, dict | None]:
    """(dashboard, read as owner?, release) for the data endpoints of a dashboard. Readers of a
    published dashboard reach its data HERE, never through the dataset's own endpoints, so a
    published dashboard works over a private dataset without opening the dataset."""
    from . import dashboards
    d = _dashboard_or_404(db, dashboard_id, who)
    face, rel = _dashboard_view(db, d, who, view)
    if face == "live" and (records.get_dataset(db, d["dataset_id"]) or {}).get("visibility") != "public":
        raise HTTPException(status_code=404, detail="Dashboard not found.")
    # the published page is ALWAYS read without owner rights: no filenames, no document ids
    return d, (face == "draft" and records.is_dataset_owner(db, d["dataset_id"], who)), rel


@app.get("/api/dashboards/{dashboard_id}/table")
def dashboards_table(dashboard_id: str, unit: str | None = None, view: str | None = None, db=Depends(get_db),
                     who: Principal = Depends(principal)) -> dict:
    """The analysis table behind a dashboard, for one row unit: the pinned release for the
    published page, the live dataset for the owner's draft."""
    from . import analysis_table
    d, as_owner, rel = _dashboard_data_source(db, dashboard_id, who, view)
    return analysis_table.build(db, d["dataset_id"], unit, owner=as_owner, release=rel)


class DashboardEvidenceBody(CellEvidenceBody):
    view: str | None = None


@app.post("/api/dashboards/{dashboard_id}/evidence")
def dashboards_evidence(dashboard_id: str, body: DashboardEvidenceBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import analysis_table
    d, as_owner, rel = _dashboard_data_source(db, dashboard_id, who, body.view)
    return {"cells": analysis_table.cell_evidence(db, d["dataset_id"], body.unit, body.cells, release=rel, full=as_owner)}


class DashboardPublishBody(BaseModel):
    rev: int
    release: int | str = "latest"        # a release number, "latest", or "new" (cut one from the live data first)
    source: str = "draft"                # "draft" = publish my current edits; "published" = keep the public spec, move the data


@app.post("/api/dashboards/{dashboard_id}/publish")
def dashboards_publish(dashboard_id: str, body: DashboardPublishBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner only, signed in. Freezes a spec over a dataset release as the public page: the first
    publication, publishing draft edits, or moving the page to a newer release (the update)."""
    from . import dashboard_spec, dashboards, releases
    d = _dashboard_or_404(db, dashboard_id, who, write=True)
    if not who.user_id:
        raise HTTPException(status_code=401, detail="Sign in to publish a dashboard.")
    ds_owner = records.is_dataset_owner(db, d["dataset_id"], who)
    if body.release == "new" or (body.release == "latest" and releases.latest(db, d["dataset_id"]) is None):
        if not ds_owner or not records.dataset_records_all_owned(db, d["dataset_id"], who):
            raise HTTPException(status_code=409, detail="This dataset has no release yet; only its owner can create one.")
        rel = releases.ensure_current(db, d["dataset_id"], reason="dashboard_publish", created_by=who.user_id)
    elif body.release == "latest":
        rel = releases.latest(db, d["dataset_id"])
    else:
        rel = releases.get_by_number(db, d["dataset_id"], int(body.release)) if str(body.release).isdigit() else None
    if rel is None:
        raise HTTPException(status_code=404, detail="This dataset has no such release.")
    rel = releases.get(db, rel["id"], with_snapshot=True)
    use_published = body.source == "published" and dashboards.is_published(d)
    source_spec, title = (d["published_spec"], d.get("published_title") or d["title"]) if use_published else (d["spec"], d["title"])
    tables, default = dashboards.tables_for(db, d["dataset_id"], owner=False, release=rel)
    spec, report = dashboard_spec.validate({**source_spec, "dataset_id": d["dataset_id"]}, tables, default_unit=default)
    hidden = [b["title"] for b in spec["blocks"] if b["sufficiency"]["status"] == "insufficient"]
    spec["blocks"] = [b for b in spec["blocks"] if b["sufficiency"]["status"] != "insufficient"]   # a public page has no empty cards
    if not spec["blocks"]:
        raise HTTPException(status_code=422, detail="No block of this dashboard can be drawn from that release.")
    out = dashboards.publish(db, dashboard_id, rev=body.rev, release_id=rel["id"], spec=spec, title=title)
    if out is None:
        raise HTTPException(status_code=409, detail="This dashboard was changed elsewhere; reload and try again.")
    return {"id": out["id"], "rev": out["rev"], "release": rel["number"], "published_at": out["published_at"],
            "hidden_blocks": hidden, "report": report}


@app.get("/api/dashboards/{dashboard_id}/update-preview")
def dashboards_update_preview(dashboard_id: str, release: str = "latest", source: str = "published",
                              db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner only: what moving the public page to another release would do, block by block
    (rows and studies before → after; broken / needs attention / changed / unchanged).
    ``release`` = a number, "latest", or "head" (the live dataset, not yet released)."""
    from . import dashboard_diff, dashboards, releases
    d = _dashboard_or_404(db, dashboard_id, who, write=True)
    if not dashboards.is_published(d):
        raise HTTPException(status_code=409, detail="This dashboard is not published yet.")
    pinned = releases.get(db, d["published_release_id"], with_snapshot=True)
    if release == "head":
        target, snap_b = None, releases.snapshot(db, d["dataset_id"])
    else:
        target = releases.latest(db, d["dataset_id"]) if release == "latest" else (
            releases.get_by_number(db, d["dataset_id"], int(release)) if release.isdigit() else None)
        if target is None:
            raise HTTPException(status_code=404, detail="This dataset has no such release.")
        target = releases.get(db, target["id"], with_snapshot=True)
        snap_b = target["snapshot"]
    spec = d["spec"] if source == "draft" else d["published_spec"]
    tables_a, default_a = dashboards.tables_for(db, d["dataset_id"], owner=False, release=pinned)
    tables_b, default_b = dashboards.tables_for(db, d["dataset_id"], owner=False, release=target)
    out = dashboard_diff.preview({**spec, "dataset_id": d["dataset_id"]}, tables_a, default_a, tables_b, default_b,
                                 changes=releases.diff_snapshots(pinned["snapshot"], snap_b))
    out["from"] = pinned["number"]
    out["to"] = target["number"] if target else None       # None = the live dataset (a release would be created)
    return out


@app.post("/api/dashboards/{dashboard_id}/unpublish")
def dashboards_unpublish(dashboard_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import dashboards
    _dashboard_or_404(db, dashboard_id, who, write=True)
    out = dashboards.unpublish(db, dashboard_id)
    return {"id": out["id"], "rev": out["rev"], "visibility": out["visibility"]}


class DashboardPatchBody(BaseModel):
    rev: int
    title: str | None = None
    spec: dict | None = None
    visibility: str | None = None


@app.patch("/api/dashboards/{dashboard_id}")
def dashboards_patch(dashboard_id: str, body: DashboardPatchBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner only. ``rev`` must be the revision the edit started from (409 otherwise)."""
    from . import dashboard_spec, dashboards
    d = _dashboard_or_404(db, dashboard_id, who, write=True)
    spec = None
    if body.spec is not None:
        tables, default = dashboards.tables_for(db, d["dataset_id"], owner=True)
        spec, _ = dashboard_spec.validate({**body.spec, "dataset_id": d["dataset_id"]}, tables, default_unit=default)
        if not spec["blocks"]:
            raise HTTPException(status_code=422, detail="A dashboard needs at least one valid block.")
    if body.visibility == "public":                          # going public freezes a spec over a release: a separate act
        raise HTTPException(status_code=409, detail="Use publish to make a dashboard public.")
    if body.visibility == "private" and dashboards.is_published(d):
        dashboards.unpublish(db, dashboard_id); body.rev += 1
    out = dashboards.update(db, dashboard_id, rev=body.rev, title=(body.title.strip()[:200] if body.title else None),
                            spec=spec, visibility=body.visibility)
    if out is None:
        raise HTTPException(status_code=409, detail="This dashboard was changed elsewhere; reload and try again.")
    return {k: v for k, v in out.items() if k not in ("owner_user_id", "session_id", "published_spec")}


@app.delete("/api/dashboards/{dashboard_id}")
def dashboards_delete(dashboard_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import dashboards
    _dashboard_or_404(db, dashboard_id, who, write=True)
    return {"deleted": dashboards.delete(db, dashboard_id)}


@app.get("/api/datasets/{dataset_id}/audit")
def dataset_audit_report(dataset_id: str, db=Depends(get_db),
                         who: Principal = Depends(principal)) -> dict:
    """Audit report: per extraction target, how many values the model extracted and what the
    human review changed, with sensitivity / precision / Jaccard against the reviewed state.
    Same owner-or-public gate as the overview."""
    from . import audit
    d = records.get_dataset(db, dataset_id)
    if d is None or not (records.is_dataset_owner(db, dataset_id, who) or d.get("visibility") == "public"):
        raise HTTPException(status_code=404, detail="Dataset not found.")
    return audit.dataset_audit(db, dataset_id)


@app.get("/api/datasets/{dataset_id}/export")
def dataset_export(dataset_id: str, db=Depends(get_db),
                   who: Principal = Depends(principal)) -> dict:
    """The downloadable dataset file: metadata + papers, each with its own records.
    Same owner-or-public gate as the overview; no account needed (a logged-out visitor's
    data is deleted after the idle timeout, so taking it away as a file is how they keep it)."""
    d = records.get_dataset(db, dataset_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    owner = records.is_dataset_owner(db, dataset_id, who)
    if d["visibility"] != "public" and not owner:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    out = records.dataset_export(db, dataset_id)
    if owner and out.get("coders"):
        from . import coders as _coders
        out["coders"] = _coders.export_block(db, dataset_id, with_emails=True)["coders"]
    if not owner:                        # don't leak the uploader's local filenames
        names = {sid: quotes.verbatim_names(records.schema_spec(db, sid))
                 for (sid,) in db.execute("SELECT DISTINCT schema_id FROM record WHERE dataset_id = %s::uuid AND schema_id IS NOT NULL",
                                          (dataset_id,)).fetchall()}
        cut = frozenset().union(*names.values()) if names else frozenset()
        for paper in out.get("papers", []):
            paper["filename"] = None
            for rec in paper.get("records") or []:                  # verbatim fields cut to 200 characters
                rec["values"] = quotes.cap_values(rec.get("values"), cut)
    return out


@app.get("/api/datasets/{dataset_id}/activity")
def dataset_activity(dataset_id: str, limit: int = 100, db=Depends(get_db),
                     who: Principal = Depends(principal)) -> dict:
    """Newest-first history of the dataset: papers added, and records verified / flagged /
    edited. Same owner-or-public gate as the overview."""
    d = records.get_dataset(db, dataset_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    if d["visibility"] != "public" and not records.is_dataset_owner(db, dataset_id, who):
        raise HTTPException(status_code=404, detail="Dataset not found.")
    return {"dataset_id": dataset_id, "created_at": d["created_at"],
            "updated_at": d["updated_at"],
            "events": records.dataset_activity(db, dataset_id, limit=max(1, min(limit, 500)))}


@app.get("/api/datasets/{dataset_id}/credibility")
def dataset_credibility(dataset_id: str, db=Depends(get_db)) -> dict:
    if records.get_dataset(db, dataset_id) is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    return records.dataset_credibility(db, dataset_id)


@app.post("/api/datasets/{dataset_id}/add")
def add_to_dataset(dataset_id: str, body: DatasetAdd, db=Depends(get_db),
                   who: Principal = Depends(principal)) -> dict:
    """Assign records to a dataset — by `document_id` (all its records) or `record_ids`.
    Requires owning the dataset AND the source rows (blocks cross-user injection)."""
    if records.get_dataset(db, dataset_id) is None:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    if not records.is_dataset_owner(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Not your dataset.")
    if body.document_id:
        if not records.is_document_owner(db, body.document_id, who):
            raise HTTPException(status_code=403, detail="Not your document.")
        n = records.assign_document_to_dataset(db, dataset_id, body.document_id)
        if body.run_id:
            from . import workflows
            sha = db.execute("SELECT pdf_sha256 FROM extraction_document WHERE id = %s::uuid", (body.document_id,)).fetchone()
            try:
                workflows.claim_job(db, body.run_id, body.step_id or "", (sha[0] if sha else None) or f"doc:{body.document_id}", who)
            except workflows.RunRefused as exc:
                raise HTTPException(status_code=exc.status, detail=str(exc))
            workflows.on_document(db, body.run_id, body.step_id, sha[0] if sha else None, body.document_id, attached=True)
    else:
        if not records.records_all_owned(db, body.record_ids or [], who):
            raise HTTPException(status_code=403, detail="Not your records.")
        n = records.assign_records_to_dataset(db, dataset_id, body.record_ids or [])
    return {"dataset_id": dataset_id, "assigned": n}


@app.delete("/api/documents/{document_id}")
def delete_document(document_id: str, db=Depends(get_db),
                    who: Principal = Depends(principal)) -> dict:
    """Owner-only: delete the document, its records/evidence, and its stored PDF + pages (a
    pipeline's final takes its runs with it; a run alone cannot be deleted)."""
    if not records.is_document_owner(db, document_id, who):
        raise HTTPException(status_code=403, detail="Not authorized.")
    _refuse_run(db, document_id)
    return records.delete_document(db, document_id)


class SetField(BaseModel):
    key: str
    value: Any = None                  # any JSON value (string / number / array / null)


@app.post("/api/documents/{document_id}/set-field")
def set_document_field(document_id: str, body: SetField, db=Depends(get_db),
                       who: Principal = Depends(principal)) -> dict:
    """Owner-only: set one field on EVERY record of the document — used to edit a study-
    constant field once and have it apply to all entries. Logs a correction per record."""
    if not records.is_document_owner(db, document_id, who):
        raise HTTPException(status_code=404, detail="Document not found.")
    _refuse_run(db, document_id)
    n = records.set_field_across_records(
        db, document_id, body.key, body.value, verifier_user_id=who.user_id,
        verifier_kind=("maintainer" if who.user_id else "community"))
    return {"updated": n}


class PaperEdit(BaseModel):
    title: str | None = None
    year: int | None = None
    journal: str | None = None
    authors: list[str] | None = None
    fields: dict | None = None         # declared paper-level fields → paper_metadata.<name> (the whole value)
    patch: list[dict] | None = None    # [{field_path, value}]: set these cells of declared fields, the rest stays as stored


@app.patch("/api/documents/{document_id}/paper")
def edit_document_paper(document_id: str, body: PaperEdit, db=Depends(get_db),
                        who: Principal = Depends(principal)) -> dict:
    """Owner-only: correct the paper identity (title / year / venue / authors) shown in the
    Study-information panel. The paper row is DOI-deduped, so this applies to every document
    that shares the paper. A coder of the dataset may set the declared paper-level ``fields``
    — in their coding (paperlens/coders.py); the identity stays the owner's.

    ``fields`` replaces a declared field's whole value (a table with a row added or removed);
    ``patch`` sets single cells (``table_inventory[2].page``) on the metadata as stored, so the
    saves of two cells may cross on the wire and both land — a cell edit travels this way."""
    from . import coders
    role, _ds = _doc_reader(db, document_id, who)
    if role is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    _refuse_run(db, document_id)
    row = db.execute("SELECT paper_id, schema_id FROM extraction_document WHERE id = %s::uuid",
                     (document_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found.")
    out: dict = {}
    fields = {}
    for k in ("title", "year", "journal", "authors"):
        v = getattr(body, k)
        if v is not None:
            fields[k] = v
    if fields and role == "coder":
        raise HTTPException(status_code=403, detail="The paper's identity is the owner's to change; your coding holds the declared fields.")
    if fields:
        if not row[0]:
            raise HTTPException(status_code=400, detail="Document has no paper record.")
        out["paper"] = records.update_paper_fields(db, str(row[0]), fields)
    if body.fields or body.patch:
        # only fields the document's preset DECLARED at paper level are editable here —
        # anything else would silently invent a column in the export
        spec = records.schema_spec(db, row[1]) if row[1] else None
        declared = {f["name"] for f in ((spec or {}).get("paper") or {}).get("fields") or []}
        from . import contract
        patched = [(contract.path_tokens(p.get("field_path")) or [None])[0] for p in body.patch or []]
        if any(not isinstance(n, str) for n in patched):
            raise HTTPException(status_code=422, detail="a patch names a field_path and a value")
        unknown = sorted((set(body.fields or {}) | set(patched)) - declared)
        if unknown:
            raise HTTPException(status_code=422, detail=(
                f"Not declared paper-level fields of this preset: {', '.join(unknown)}"))
        try:
            if role == "coder":
                out.update(coders.set_paper_fields(db, document_id, who.user_id, body.fields, patch=body.patch))
            else:
                out.update(records.set_paper_metadata_fields(
                    db, document_id, body.fields, patch=body.patch, verifier_user_id=who.user_id,
                    verifier_kind="maintainer" if who.user_id else "community"))
        except ValueError as exc:                                # a cell of a row the stored table does not have
            raise HTTPException(status_code=422, detail=str(exc))
    return out


@app.post("/api/datasets/{dataset_id}/verify-all")
def dataset_verify_all(dataset_id: str, db=Depends(get_db),
                       who: Principal = Depends(principal)) -> dict:
    """Owner-only: mark every unverified record of the dataset verified (one event per
    record, attributed to the caller). Flagged records stay flagged."""
    if not records.is_dataset_owner(db, dataset_id, who):
        raise HTTPException(status_code=404, detail="Dataset not found.")
    if not records.dataset_records_all_owned(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="You can only verify records you own.")
    out = records.verify_all_records(db, dataset_id, verifier_user_id=who.user_id)
    return {**out, "credibility": records.dataset_credibility(db, dataset_id)}


def _dataset_keeper(db, dataset_id: str, who: Principal) -> None:
    """Who may tidy a dataset's papers: its owner — or, on a dataset imported from the datasets
    repository (which has no owner at all), a moderator, the rule that lets a moderator delete
    one. Anyone else gets 404 on an owned dataset and 403 on an ownerless one."""
    if records.is_dataset_owner(db, dataset_id, who):
        return
    if not records.dataset_is_ownerless(db, dataset_id):
        raise HTTPException(status_code=404, detail="Dataset not found.")
    _require_admin(db, who)


@app.get("/api/datasets/{dataset_id}/duplicates")
def dataset_duplicates_endpoint(dataset_id: str, db=Depends(get_db),
                                who: Principal = Depends(principal)) -> dict:
    """The owner (a moderator, on an ownerless dataset): papers that appear more than once in
    the dataset (same DOI, title or filename), each group newest first — what a re-import of a
    corrected file leaves behind, or two imports of the same folder running side by side."""
    _dataset_keeper(db, dataset_id, who)
    return {"groups": records.dataset_duplicates(db, dataset_id)}


@app.post("/api/datasets/{dataset_id}/dedupe")
def dataset_dedupe_endpoint(dataset_id: str, db=Depends(get_db),
                            who: Principal = Depends(principal)) -> dict:
    """The owner (a moderator, on an ownerless dataset): delete the older copies of every
    duplicated paper, keeping the newest."""
    _dataset_keeper(db, dataset_id, who)
    return records.dedupe_dataset(db, dataset_id)


@app.delete("/api/datasets/{dataset_id}")
def delete_dataset(dataset_id: str, db=Depends(get_db),
                   who: Principal = Depends(principal)) -> dict:
    """Owner-only: delete the dataset and discard its extraction records; each paper's
    cached PDF is kept in "All my papers" so it can be re-extracted into another dataset.

    A dataset imported from the datasets repository has no owner at all, so nobody could ever
    remove it; a moderator can, and only in that case."""
    if not records.is_dataset_owner(db, dataset_id, who):
        if not records.dataset_is_ownerless(db, dataset_id):
            raise HTTPException(status_code=403, detail="Not authorized.")
        _require_admin(db, who)
    return records.delete_dataset(db, dataset_id)


class DatasetPatch(BaseModel):
    visibility: str | None = None          # public | private
    title: str | None = None               # rename; the slug deliberately stays put
    # publishing details (all optional; only the keys sent are changed)
    description: str | None = None
    readme: str | None = None
    keywords: list[str] | None = None
    attribution: str | None = None         # named | anonymous
    citation: str | None = None            # custom citation text; "" resets to the suggested one
    companion_dataset_id: str | None = None   # the dataset this one is cross-checked against; "" clears it
    workflow: str | None = None               # the workflow the dataset is built with ("<id>" or "<id>@<hash>"); "" clears it


@app.patch("/api/datasets/{dataset_id}")
def patch_dataset(dataset_id: str, body: DatasetPatch, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    """Owner-only: rename and/or change visibility. Publishing (→ public) requires owning
    EVERY record in the dataset — never publish another user's work (the bright wall)."""
    if not records.is_dataset_owner(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Not authorized.")
    meta = {k: v for k, v in body.model_dump(exclude_unset=True).items()
            if k in ("description", "readme", "keywords", "attribution", "citation")}
    companion = "companion_dataset_id" in body.model_fields_set
    wf_set = "workflow" in body.model_fields_set
    if body.visibility is None and body.title is None and not meta and not companion and not wf_set:
        raise HTTPException(status_code=422, detail="Nothing to change.")
    if wf_set:                            # the declared process: a bundled workflow pinning this dataset's preset
        from . import workflow_spec as ws, workflows
        wid = (body.workflow or "").strip() or None
        if wid:
            spec = workflows.get_workflow(wid)
            if spec is None:                              # a user workflow the caller may read
                from . import user_workflows
                row = user_workflows.get(db, wid)
                spec = row["spec"] if row and user_workflows.readable(row, who) else None
            if spec is None:
                raise HTTPException(status_code=404, detail="Workflow not found.")
            errs, _w = workflows.validate_for(db, spec)
            if errs:
                raise HTTPException(status_code=422, detail="This workflow does not validate here: " + "; ".join(errs[:3]))
            d = records.get_dataset(db, dataset_id) or {}
            base = (d.get("schema_id") or "").partition("@")[0]
            pinned = {ws.preset_base(p) for _s, p in ws.pins(spec)}
            if base and pinned and base not in pinned:          # a chain of passes pins no preset: it starts from the PDFs
                raise HTTPException(status_code=422, detail=f"This workflow does not extract with this dataset's preset ({base}).")
            try:
                workflows.declare(db, d, spec)
            except workflows.RunRefused as exc:
                raise _refused(exc)
        else:
            try:
                workflows.declare(db, records.get_dataset(db, dataset_id) or {"id": dataset_id}, None)
            except workflows.RunRefused as exc:
                raise _refused(exc)
    if companion:                         # the other side of the same papers, checked row by row (crosscheck.py)
        from . import crosscheck
        cid = (body.companion_dataset_id or "").strip() or None
        if cid:
            other = records.get_dataset(db, cid) if records._is_uuid(cid) else None   # noqa: SLF001
            if other is None or not records.is_dataset_owner(db, cid, who):
                raise HTTPException(status_code=404, detail="Companion dataset not found (it must be yours).")
            if cid == dataset_id or not crosscheck.check_for((records.get_dataset(db, dataset_id) or {}).get("schema_id"), other.get("schema_id")):
                raise HTTPException(status_code=422, detail="No cross-check is registered for these two presets.")
        records.set_companion(db, dataset_id, cid)
    if "attribution" in meta and meta["attribution"] not in ("named", "anonymous"):
        raise HTTPException(status_code=422, detail="attribution must be named|anonymous")
    if "keywords" in meta and meta["keywords"] is not None and len(meta["keywords"]) > 20:
        raise HTTPException(status_code=422, detail="At most 20 keywords.")
    if "readme" in meta and meta["readme"] and len(meta["readme"]) > 20000:
        raise HTTPException(status_code=422, detail="README must be 20,000 characters or fewer.")

    res: dict = {}
    if wf_set:                            # where the workflow now lives (a workflow dataset for several presets)
        dd = records.get_dataset(db, dataset_id) or {}
        res["dataset"] = {k: dd.get(k) for k in ("id", "kind", "workflow", "group_id", "group_role")}
    if meta:
        res = {**res, "meta": records.update_dataset_meta(db, dataset_id, **meta)}
    if body.title is not None:
        title = body.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="Title must not be empty.")
        if len(title) > 200:
            raise HTTPException(status_code=422, detail="Title must be 200 characters or fewer.")
        res = {**res, **records.rename_dataset(db, dataset_id, title)}
    if body.visibility is None:
        return res

    if body.visibility not in ("public", "private"):
        raise HTTPException(status_code=422, detail="visibility must be public|private")
    if (records.get_dataset(db, dataset_id) or {}).get("kind") == "workflow":
        raise HTTPException(status_code=422, detail="A workflow dataset is published through its linked datasets: release and publish those.")
    if body.visibility == "public" and not records.dataset_records_all_owned(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="You can only publish records you own.")
    before = records.get_dataset(db, dataset_id) or {}          # status BEFORE the visibility flip
    res = {**res, **records.set_dataset_visibility(db, dataset_id, body.visibility)}
    if body.visibility == "public":
        # publishing a dataset also publishes the personal preset it was built with,
        # so others can find and use it (only if the publisher owns that preset)
        promoted = records.promote_dataset_preset(db, dataset_id, who)
        if promoted:
            res["promoted_preset"] = promoted
        # …and creates the canonical copy in the datasets repository, which is what the
        # citation and the catalogue link to. Not having a token, or GitHub failing, must not
        # stop the dataset from going public here.
        # The datasets repository is the source of truth: publishing opens a pull request
        # there and the dataset is 'pending' until it is merged (the sync flips it to
        # 'published'). Without a token (local mode, a dev checkout) it is listed here only.
        from . import github_publish
        if github_publish.token() and before.get("publish_status") != "published":
            try:
                res["github"] = github_publish.publish_dataset(db, dataset_id)
                records.set_publish_status(db, dataset_id, "pending")
                res["publish_status"] = "pending"
            except Exception as exc:  # noqa: BLE001 - reported, not fatal
                res["github_error"] = str(exc)[:300]
    return res


@app.post("/api/github/sync")
def github_sync_now(db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Reconcile the catalogue with the datasets repository now (merged pull requests become
    published; GitHub-only datasets are imported). Runs hourly on the worker as well."""
    if not who.user_id:
        raise HTTPException(status_code=401, detail="Sign in to sync.")
    from . import github_sync
    try:
        return github_sync.sync(db)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Sync failed: {exc}")


class PublishBody(BaseModel):
    target: str = "github+metalens"     # github+metalens | github | metalens
    release: int | None = None          # publish this release (default: the current data, releasing it first)


def _publish_dataset(db, dataset_id: str, who: Principal, target: str, release: int | None) -> dict:
    """The publish step, shared by the publish endpoint and "create a release and publish it"."""
    from . import github_publish, releases
    if target not in ("github+metalens", "github", "metalens"):
        raise HTTPException(status_code=422, detail="target must be github+metalens | github | metalens")
    if not records.is_dataset_owner(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="Not authorized.")
    if not records.dataset_records_all_owned(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="You can only publish records you own.")
    if target != "metalens" and not github_publish.token():          # validate before any write
        raise HTTPException(status_code=400,
                            detail="GitHub publishing isn’t configured on this server.")
    records.set_publish_target(db, dataset_id, catalogue=(target != "github"))
    if target == "metalens":
        records.set_dataset_visibility(db, dataset_id, "public")
        records.set_publish_status(db, dataset_id, "published")    # the catalogue lists published datasets only
        records.promote_dataset_preset(db, dataset_id, who)
        return {"queued": False, "publish_status": "published", "target": target}
    already = (records.get_dataset(db, dataset_id) or {}).get("publish_status") == "published"
    # what goes to GitHub is a RELEASE: the current one when nothing changed since, else a new one
    # (a re-publication of changed data is the next version). Dashboards elsewhere pin its files.
    if release is not None:
        rel = releases.get_by_number(db, dataset_id, release)
        if rel is None:
            raise HTTPException(status_code=404, detail="This dataset has no such release.")
        if (releases.latest(db, dataset_id) or {}).get("number") != rel["number"]:
            raise HTTPException(status_code=409, detail="Only the latest release can be published (GitHub holds one current copy).")
    else:
        rel = releases.ensure_current(db, dataset_id, reason="github_publish", created_by=who.user_id)
    new_version = rel["number"] if rel else None
    if target == "github+metalens" and not already:
        records.set_dataset_visibility(db, dataset_id, "public")    # viewable by link while the PR is open
    records.promote_dataset_preset(db, dataset_id, who)   # share the preset alongside the data
    job_id = worker.enqueue("publish_dataset_task", dataset_id)
    if job_id:
        if not already:
            records.set_publish_status(db, dataset_id, "pending")
        return {"queued": True, "job_id": job_id, "update": already, **({"version": new_version} if already else {})}
    try:
        out = github_publish.publish_dataset(db, dataset_id)
        if not already:                     # an update keeps the current copy listed until the merge lands
            records.set_publish_status(db, dataset_id, "pending")
        return {"queued": False, **out, "update": already, **({"version": new_version} if already else {})}
    except Exception as exc:                    # network / GitHub API / auth errors
        raise HTTPException(status_code=502, detail=f"Publish failed: {exc}")


@app.post("/api/datasets/{dataset_id}/publish")
def publish_dataset(dataset_id: str, body: PublishBody | None = None, db=Depends(get_db),
                    who: Principal = Depends(principal)) -> dict:
    """Publish a dataset. ``github+metalens`` (default): pull request in the datasets repo,
    viewable by link now, listed in the catalogue once merged. ``github``: the pull request
    only — never listed here. ``metalens``: listed here only (no GitHub configured, local
    mode). Owner-only, and only when the owner owns EVERY record. Returns {pr_url} or
    {queued, job_id}."""
    return _publish_dataset(db, dataset_id, who, body.target if body else "github+metalens", body.release if body else None)


# ── views: a saved chart over a dataset ────────────────────────────────────────

class ViewCreate(BaseModel):
    title: str
    view_type: str = "aggregate"
    dataset_ids: list[str] | None = None
    query: dict | None = None        # {schema_id?, verification_status?}
    viz_config: dict | None = None   # {kind, group_by, measure, value_field}
    visibility: str = "public"


@app.post("/api/views")
def create_view(body: ViewCreate, db=Depends(get_db),
                who: Principal = Depends(principal)) -> dict:
    return records.create_view(
        db, title=body.title, view_type=body.view_type, dataset_ids=body.dataset_ids,
        query=body.query, viz_config=body.viz_config, visibility=body.visibility,
        owner_user_id=who.user_id, session_id=who.session_id)


@app.get("/api/views")
def list_views(db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    return {"views": records.list_views(db, owner_user_id=who.user_id,
                                        session_id=who.session_id)}


def _require_view(db, view_id: str, who: Principal) -> dict:
    v = records.get_view(db, view_id)
    if v is None or (v["visibility"] != "public" and not records.is_view_owner(db, view_id, who)):
        raise HTTPException(status_code=404, detail="View not found.")
    return v


@app.get("/api/views/{view_id}")
def get_view(view_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    return _require_view(db, view_id, who)


@app.get("/api/views/{view_id}/data")
def view_data(view_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Run the view against the CURRENT records — recomputes on every request."""
    _require_view(db, view_id, who)
    result = records.run_view(db, view_id)
    if result is None:
        raise HTTPException(status_code=404, detail="View not found.")
    return result


# ── catalog query layer (cross-dataset search / facets / paper search) ─────────

def _search_filters(q, schema, jel, topic, status, year, dataset) -> dict:
    return {"q": q, "schema": schema, "jel": jel, "topic": topic,
            "status": status, "year": year, "dataset": dataset}


@app.get("/api/search")
def search(q: str | None = None, schema: str | None = None, jel: str | None = None,
           topic: str | None = None, status: str | None = None, year: int | None = None,
           dataset: list[str] | None = Query(None), limit: int = 50, offset: int = 0,
           db=Depends(get_db)) -> dict:
    """Cross-dataset record search + filters (the catalog browser's engine)."""
    return records.search_records(
        db, _search_filters(q, schema, jel, topic, status, year, dataset),
        limit=min(limit, 200), offset=offset)


@app.get("/api/facets")
def facets(q: str | None = None, schema: str | None = None, jel: str | None = None,
           topic: str | None = None, status: str | None = None, year: int | None = None,
           dataset: list[str] | None = Query(None), db=Depends(get_db)) -> dict:
    """Facet value+counts for the current query (drill-down rail)."""
    return records.facets(db, _search_filters(q, schema, jel, topic, status, year, dataset))


@app.get("/api/papers/search")
def papers_search(q: str | None = None, jel: str | None = None, topic: str | None = None,
                  year: int | None = None, limit: int = 25, offset: int = 0,
                  db=Depends(get_db)) -> dict:
    """Fuzzy paper search (title/abstract/keywords + jel/topic/year)."""
    return records.papers_search(db, q=q, jel=jel, topic=topic, year=year,
                                 limit=min(limit, 100), offset=offset)


@app.get("/api/records/{record_id}")
def record_detail(record_id: str, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    """Full record detail: record + paper(+provenance) + evidence + events + dataset.
    Visible iff the record is in a public dataset OR owned by the principal; the owner sees the
    full quotes, everyone else at most 200 characters of each."""
    if not records.record_is_visible(db, record_id, who):
        raise HTTPException(status_code=404, detail="Record not found.")
    d = records.record_detail(db, record_id, full=records.records_all_owned(db, [record_id], who))
    if d is None:
        raise HTTPException(status_code=404, detail="Record not found.")
    return d


class ProvenanceBody(BaseModel):
    ids: list[str] = []


@app.post("/api/records/provenance")
def records_provenance(body: ProvenanceBody, db=Depends(get_db),
                       who: Principal = Depends(principal)) -> dict:
    """Compact provenance (document_id, paper, top evidence page+snippet) for a set of
    record ids — powers a figure's data table + chart tooltips. Records the caller
    can't see are omitted (same gate as the tidy rows)."""
    return {"records": records.records_provenance(
        db, body.ids or [], principal=who, public_only=False)}


@app.delete("/api/records/{record_id}")
def delete_record(record_id: str, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    """Delete a single finding/record — owner only."""
    rec = records.get_record(db, record_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Record not found.")
    if not records.records_all_owned(db, [record_id], who):
        raise HTTPException(status_code=403, detail="Not your record.")
    _refuse_run(db, rec.get("document_id"))
    return records.delete_record(db, record_id)


class AddRecordBody(BaseModel):
    field_values: dict | None = None


@app.post("/api/documents/{document_id}/records")
def add_record(document_id: str, body: AddRecordBody, db=Depends(get_db),
               who: Principal = Depends(principal)) -> dict:
    """Add a manual finding/record to a document — owner only."""
    if not records.is_document_owner(db, document_id, who):
        raise HTTPException(status_code=403, detail="Not your document.")
    _refuse_run(db, document_id)
    try:
        return records.add_record(db, document_id, field_values=body.field_values,
                                  session_id=who.session_id, owner_user_id=who.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Document not found.")


class AggregateBody(BaseModel):
    filters: dict | None = None
    group_by: str | None = None
    measure: str = "count"
    value_field: str | None = None


@app.post("/api/aggregate")
def aggregate(body: AggregateBody, db=Depends(get_db)) -> dict:
    """Ad-hoc cross-dataset aggregation (the observatory generalized)."""
    return records.aggregate(db, filters=body.filters or {}, group_by=body.group_by,
                             measure=body.measure, value_field=body.value_field)


# ── verification / credibility ───────────────────────────────────────────────

class VerifyBody(BaseModel):
    status: str = "verified"               # verified | flagged | unverified | noted (a note alone)
    diff: list[dict] | None = None         # [{field_path, original_value, final_value}]
    notes: str | None = None
    verifier_kind: str | None = None       # maintainer | community | paperlens
    field_values: dict | None = None       # optional correction (full entry replacement: a row added / removed)
    patch: list[dict] | None = None        # [{field_path, value}]: set these cells, the rest stays as stored (a cell edit)
    task: str | None = None                # "<run>:<step>": a coder's verdict in a task — refused while required answers are missing
    highlight_ids: list[str] | None = None # the coder's marks this verdict points at ("see here"), on the record's paper


class AnswerItem(BaseModel):
    record_id: str | None = None
    unit: str = ""
    answers: dict


class AnswersBody(BaseModel):
    task: str                              # "<run>:<step>" — the task whose template asks
    record_id: str | None = None           # the entry's own unit or a child's row; None: the paper's units
    unit: str = ""                         # the unit key ("" the paper or the entry; "<child>#<_rid>"; "<table>#<_rid>"; "<x>.<field>=<v>"; "<unit>#+<id>")
    answers: dict | None = None            # {question: value}; None clears a question
    items: list[AnswerItem] | None = None  # several units at once (all or none land), in place of record_id/unit/answers
    via: str | None = Field(default=None, pattern=r"^[a-z_]{1,24}$")   # how the coder gave them ("confirm": the one-click "everything else correct"), kept on the event


@app.post("/api/documents/{document_id}/answers")
def document_answers(document_id: str, body: AnswersBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """A coder's answers to a task's questions on one unit of the document, into their coding.
    The owner reads answers (the view's ``answers_by_coder``); only a coder writes them."""
    from . import coders, templates
    role, _ds = _doc_reader(db, document_id, who)
    if role is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if role != "coder":
        raise HTTPException(status_code=403, detail="Answers belong to a coder's coding; the owner reads them.")
    _refuse_run(db, document_id)
    run_, tpl, st_ = _task_of(db, body.task, who)
    if tpl is None:
        raise HTTPException(status_code=404, detail="This task has no review template: nothing to answer.")
    items = body.items if body.items is not None else [AnswerItem(record_id=body.record_id, unit=body.unit, answers=body.answers or {})]
    if not items or len(items) > 500:
        raise HTTPException(status_code=422, detail="items must list 1–500 units")
    pspec = _template_pspec(db, tpl)
    for it in items:                                           # every unit checked before any is written: all or none land
        if it.record_id is not None:
            rec = records.get_record(db, it.record_id)
            if rec is None or rec.get("document_id") != document_id:
                raise HTTPException(status_code=404, detail="Record not found in this document.")
        try:
            templates.validate_answers(tpl, pspec, it.unit, it.answers, has_record=it.record_id is not None)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    with db.transaction():
        outs = [coders.answers_set(db, document_id, who.user_id, tpl["id"], it.unit, it.answers, record_id=it.record_id, via=body.via) for it in items]
    db.commit()
    from . import plants
    caught = plants.caught_now(db, run_["id"], st_["id"], document_id, who.user_id, {it.unit for it in items}) if plants.config(tpl) else []
    extra = {"caught": caught} if caught else {}                     # an attention check just caught: the workspace says so at once
    if body.items is None:
        return {**outs[0], "template": tpl["id"], **extra}
    return {"items": outs, "template": tpl["id"], **extra}


@app.post("/api/records/{record_id}/verify")
def verify_record(record_id: str, body: VerifyBody, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    """Record a verification/flag event (+ optional value correction) on a record.

    Who may: the record's owner, anything; anyone else only on a record they can READ (it sits
    in a public dataset) and only an opinion (verified / flagged, with notes) — never a change of
    the values. A record id alone opens nothing: ids travel with published dashboards."""
    from . import coders
    rec0 = records.get_record(db, record_id)
    if rec0 and rec0.get("document_id") and coders.coder_of_document(db, rec0["document_id"], who):
        _refuse_run(db, rec0["document_id"])                       # a coder's verdict, edit or note: their coding, never the record
        if body.task and body.status in ("verified", "flagged"):   # a task's verdict: the template's required answers first
            missing = _task_missing(db, rec0["document_id"], body.task, who)
            if missing:
                raise HTTPException(status_code=422, detail={"message": f"{len(missing)} required answer{'s' if len(missing) != 1 else ''} missing", "missing": missing})
        try:
            return coders.verify(db, record_id, who.user_id, status=body.status, diff=body.diff, notes=body.notes,
                                 field_values=body.field_values, patch=body.patch)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    if not records.record_is_visible(db, record_id, who):
        raise HTTPException(status_code=404, detail="Record not found.")
    mine = records.records_all_owned(db, [record_id], who)
    if not mine and (body.field_values is not None or body.patch or body.diff):
        raise HTTPException(status_code=403, detail="Only the owner can change the values of an entry.")
    if not mine and body.highlight_ids:        # the marks are the owner's, kept with their paper
        raise HTTPException(status_code=403, detail="Only the owner can attach marks to an entry.")
    _refuse_run(db, (records.get_record(db, record_id) or {}).get("document_id"))
    kind = ("maintainer" if who.user_id else "community") if not mine else (body.verifier_kind or ("maintainer" if who.user_id else "community"))
    try:
        return records.verify_record(
            db, record_id, status=body.status, diff=body.diff, notes=body.notes,
            verifier_user_id=who.user_id, verifier_kind=kind, field_values=body.field_values,
            patch=body.patch, highlight_ids=body.highlight_ids)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.get("/api/records/{record_id}/events")
def record_events(record_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The record's history — a coder's own, when the caller codes the dataset."""
    from . import coders
    rec0 = records.get_record(db, record_id)
    if rec0 and rec0.get("document_id") and coders.coder_of_document(db, rec0["document_id"], who):
        return {"record_id": record_id, "events": coders.events(db, record_id, who.user_id), "coding": True}
    if not records.record_is_visible(db, record_id, who):
        raise HTTPException(status_code=404, detail="Record not found.")
    return {"record_id": record_id, "events": records.record_events(db, record_id)}


# ── coders: the accounts the owner lets code a dataset ────────────────────────

class CoderBody(BaseModel):
    email: str


@app.get("/api/datasets/{dataset_id}/coders")
def dataset_coders(dataset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: the dataset's coders in join order (a workflow dataset's grants cover its members)."""
    from . import coders
    if _dataset_access(db, dataset_id, who) != "owner":
        raise HTTPException(status_code=403, detail="Only the owner manages the coders.")
    return {"coders": coders.coders_of(db, dataset_id)}


@app.post("/api/datasets/{dataset_id}/coders")
def dataset_coder_add(dataset_id: str, body: CoderBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: let the account with this email code the dataset — its papers, read; its records,
    coded independently (paperlens/coders.py)."""
    from . import coders
    if _dataset_access(db, dataset_id, who) != "owner":
        raise HTTPException(status_code=403, detail="Only the owner manages the coders.")
    if not who.user_id:
        raise HTTPException(status_code=401, detail="Sign in to add coders.")
    try:
        return {"coder": coders.add(db, dataset_id, body.email, by=who.user_id)}
    except KeyError:
        raise HTTPException(status_code=404, detail="No account with that email.")


@app.delete("/api/datasets/{dataset_id}/coders/{user_id}")
def dataset_coder_remove(dataset_id: str, user_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: withdraw a coder's access; their codings stay as the record of what was done."""
    from . import coders
    if _dataset_access(db, dataset_id, who) != "owner":
        raise HTTPException(status_code=403, detail="Only the owner manages the coders.")
    if not records._is_uuid(user_id):   # noqa: SLF001
        raise HTTPException(status_code=404, detail="Coder not found.")
    return coders.remove(db, dataset_id, user_id)


# ── accounts ─────────────────────────────────────────────────────────────────

class Credentials(BaseModel):
    email: str
    password: str


def _set_session_cookie(response: Response, token: str) -> None:
    # secure=False for local http dev; set PAPERLENS_SECURE_COOKIES=1 behind HTTPS (prod/Fly).
    secure = os.environ.get("PAPERLENS_SECURE_COOKIES") == "1"
    response.set_cookie(_SESSION_COOKIE, token, httponly=True, samesite="lax",
                        secure=secure, max_age=30 * 24 * 3600, path="/")


@app.post("/api/auth/register")
def register(body: Credentials, response: Response, db=Depends(get_db),
             who: Principal = Depends(principal)) -> dict:
    """Create an account, start a session, and claim the anon session's work."""
    _no_accounts_locally()
    try:
        user = auth.create_user(db, body.email, body.password)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    _set_session_cookie(response, auth.create_session(db, user["id"]))
    claimed = auth.claim_anonymous(db, session_id=who.session_id, user_id=user["id"])
    return {"user": user, "claimed": claimed}


@app.post("/api/auth/login")
def login(body: Credentials, response: Response, db=Depends(get_db),
          who: Principal = Depends(principal)) -> dict:
    _no_accounts_locally()
    uid = auth.authenticate(db, body.email, body.password)
    if not uid:
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    _set_session_cookie(response, auth.create_session(db, uid))
    claimed = auth.claim_anonymous(db, session_id=who.session_id, user_id=uid)
    return {"user": auth.get_user(db, uid), "claimed": claimed}


@app.post("/api/auth/logout")
def logout(response: Response, pl_session: str | None = Cookie(default=None),
           db=Depends(get_db)) -> dict:
    _no_accounts_locally()
    auth.delete_session(db, pl_session)
    response.delete_cookie(_SESSION_COOKIE, path="/")
    return {"ok": True}


def _db_if_someone(x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
                   pl_session: str | None = Cookie(default=None)) -> Generator:
    """/api/auth/me's connection, opened only when there can be someone to look up — a
    session cookie, or the local owner — or when this session owes the activity clock its
    once-a-minute write. Every page's header asks who is signed in, mostly for visitors
    who are not, and their 401 needs no database."""
    if pl_session or localmode.enabled() or retention.touch_due(x_session_id):
        yield from get_db()
    else:
        yield None


@app.get("/api/auth/me")
def me(x_session_id: str | None = Header(default=None, alias="X-Session-Id"),
       pl_session: str | None = Cookie(default=None), db=Depends(_db_if_someone)) -> dict:
    who = principal(x_session_id, pl_session, db) if db is not None else None
    if who is None or not who.user_id:
        raise HTTPException(status_code=401, detail="Not logged in.")
    if localmode.enabled():                # the fixed local owner; the UI hides the account widget
        return {"id": who.user_id, "email": localmode.LOCAL_EMAIL, "local_mode": True, "is_admin": True}
    user = auth.get_user(db, who.user_id)
    return {**user, "is_admin": admins.is_admin(user)} if user else user


# How many papers a logged-OUT visitor may extract on the server's own key before they
# have to make an account. Bringing your own API key lifts the cap entirely.
ANON_FREE_EXTRACTIONS = 1


@app.get("/api/extraction-config")
def extraction_config(who: Principal = Depends(principal), db=Depends(get_db)) -> dict:
    """Public: what the extract page needs before it knows who you are — the model
    extraction runs on by default, and the logged-out limits. Adds the credit balance
    when there IS a user, so the page can render its whole model line from one call."""
    model = credits.credit_model()
    out = {
        "model": model,
        "offered": credits.offered(),          # server actually holds a key for it
        "logged_in": bool(who.user_id),
        "anon_free_extractions": ANON_FREE_EXTRACTIONS,
        "anon_extractions_used": 0,
        "anon_retention_minutes": retention.ANON_RETENTION_MINUTES,
        "can_download": True,                  # JSON / CSV export needs no account
        "local_mode": localmode.enabled(),
        "github_publishing": bool(os.environ.get("PAPERLENS_GITHUB_TOKEN")),   # the publish dialog's options
    }
    if localmode.enabled():                    # own key or a local model; no credits, no trial
        out["offered"] = False
        return out
    if who.user_id:
        out["credits"] = credits.summary(db, who.user_id)
    else:
        out["anon_extractions_used"] = retention.trial_used(db, who.session_id)
    return out


@app.get("/api/credits")
def get_credits(who: Principal = Depends(principal), db=Depends(get_db)) -> dict:
    """The logged-in user's credit balance + recent ledger, and whether keyless
    credit extraction is currently offered by the server (so the UI can show the toggle)."""
    if not who.user_id:
        raise HTTPException(status_code=401, detail="Not logged in.")
    return {**credits.summary(db, who.user_id),
            "ledger": credits.ledger(db, who.user_id),
            "offered": credits.offered(), "model": credits.credit_model()}


class ProfileBody(BaseModel):
    citation_name: str | None = None


@app.patch("/api/auth/me")
def update_me(body: ProfileBody, who: Principal = Depends(principal), db=Depends(get_db)) -> dict:
    """Update the citation name used to attribute the user's public datasets."""
    if not who.user_id:
        raise HTTPException(status_code=401, detail="Not logged in.")
    auth.update_profile(db, who.user_id, citation_name=body.citation_name)
    return auth.get_user(db, who.user_id)


class PasswordBody(BaseModel):
    old_password: str
    new_password: str


@app.post("/api/auth/password")
def change_password(body: PasswordBody, who: Principal = Depends(principal), db=Depends(get_db)) -> dict:
    _no_accounts_locally()
    if not who.user_id:
        raise HTTPException(status_code=401, detail="Not logged in.")
    if not auth.change_password(db, who.user_id, body.old_password, body.new_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect, or the new one is empty.")
    return {"ok": True}


@app.delete("/api/auth/me")
def delete_account(response: Response, who: Principal = Depends(principal),
                   pl_session: str | None = Cookie(default=None), db=Depends(get_db)) -> dict:
    """Account deletion (GDPR): removes the user's documents (+ stored PDFs/pages),
    datasets, and the account itself (cascading sessions)."""
    if not who.user_id:
        raise HTTPException(status_code=401, detail="Not logged in.")
    result = records.delete_user_data(db, who.user_id)
    response.delete_cookie(_SESSION_COOKIE, path="/")
    return {"ok": True, **result}


@app.post("/api/papers/enrich")
def enrich_endpoint(doi: str, abstract: str | None = None, db=Depends(get_db)) -> dict:
    """Trigger DOI enrichment (Crossref->Unpaywall->OpenAlex + JEL).

    Enqueues an Arq job when Redis is up (restart-safe); falls back to running
    synchronously otherwise. Never called from a read path.
    """
    job_id = worker.enqueue("enrich_paper_task", doi, abstract)
    if job_id:
        return {"queued": True, "job_id": job_id}
    result = enrich.enrich_paper(db, doi, abstract=abstract)
    return {"queued": False, **result}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str) -> dict:
    """Poll an Arq job (status + result/error). Mirrors the archive's extract->poll."""
    st = worker.job_status(job_id)
    if st is None:
        raise HTTPException(status_code=503, detail="Queue unavailable.")
    return st


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    """Stop a queued or in-progress extraction (mirrors the id-gated job-status endpoint)."""
    return {"cancelled": worker.cancel_job(job_id)}


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Re-run a failed extraction from its original stored args (PDF bytes + recipe) — no
    re-upload. Owner-gated; re-consumes a credit for credit runs like the first attempt."""
    ja = worker.job_args(job_id)
    if not ja or ja["function"] != "extract_job":
        raise HTTPException(status_code=410,
                            detail="This job's data has expired — re-upload the paper to retry.")
    kw = ja["kwargs"]
    owner, sess = kw.get("owner_user_id"), kw.get("session_id")
    if not ((owner and who.user_id and str(owner) == str(who.user_id))
            or (sess and sess == who.session_id)):
        raise HTTPException(status_code=403, detail="Not authorized to retry this job.")
    if kw.get("use_credits"):                     # mirror the extract endpoint's consume-at-enqueue
        cuid = kw.get("credit_user_id") or who.user_id
        cmodel = kw.get("model") or credits.credit_model()
        if not (cuid and cmodel and credits.try_consume(db, cuid, model=cmodel)):
            raise HTTPException(status_code=402,
                                detail="You have no Metalens credits left. Use your own API key instead.")
    new_id = worker.enqueue(ja["function"], *ja["args"], **kw)
    if not new_id:
        raise HTTPException(status_code=503, detail="Queue unavailable — try again shortly.")
    return {"job_id": new_id}


@app.post("/api/extract")
def extract_endpoint(
    request: Request,
    pdf: UploadFile = File(...),
    prompt: str = Form(""),
    preset_id: str | None = Form(None),
    model: str = Form(""),
    api_key: str = Form(""),
    base_url: str | None = Form(None),
    use_text: bool = Form(False),
    schema_id: str | None = Form(None),
    use_credits: bool = Form(False),
    dataset_id: str | None = Form(None),
    params: str | None = Form(None),
    run_id: str | None = Form(None),
    step_id: str | None = Form(None),
    db=Depends(get_db),
    who: Principal = Depends(principal),
) -> dict:
    """Upload a PDF -> extract into records. Browser supplies the model + api_key
    per request (never persisted). The SERVER decides the prompt and the schema row:
    ``preset_id`` (+ JSON ``params``) renders the preset's prompt and mints its
    content-addressed schema id; an existing ``schema_id`` is kept as is; a posted
    ``prompt`` always wins (and is flagged as edited). Enqueues when Redis is up
    (restart-safe), else runs synchronously. When ``dataset_id`` is given (add-papers),
    the finished document is attached to that dataset server-side — so queued papers
    land in it even though the browser has no document_id yet."""
    data = pdf.file.read()
    fname = pdf.filename or None
    # a paper of a WORKFLOW RUN: the run's job row tags the document; its credits were spent at start
    claim = None
    pdf_sha = None
    if run_id:
        from . import workflows
        if not (who.user_id or localmode.enabled()):
            raise HTTPException(status_code=401, detail="Log in to run a workflow.")
        pdf_sha = hashlib.sha256(data).hexdigest()
        try:
            claim = workflows.claim_job(db, run_id, step_id or "", pdf_sha, who, filename=fname)
        except workflows.RunRefused as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc))
        dataset_id = workflows.dataset_for_step(db, claim["run"], step_id or "")
        schema_id = schema_id or claim["step"].get("preset")
        try:                                  # kept until the step is done: a retry needs no re-upload
            storage.get_store().put(storage.run_pdf_key(run_id, pdf_sha), data, "application/pdf")
        except Exception:  # noqa: BLE001, S110 - a retry then needs the upload again
            pass
    _tag = {"run_id": run_id, "step_id": step_id} if claim else {}
    # a step that runs its preset k times, or reads an earlier step's runs: the pipeline of one
    # paper, under the longer job; its calls were planned and paid at the run's start
    pipeline = workflows.pipeline_for(claim["run"]["workflow"], step_id) if claim else None
    n_calls = chain.n_calls_of(pipeline) if pipeline else 1
    job_fn = "extract_chain_job" if pipeline else "extract_job"
    _tag.update({"pipeline": pipeline, "credit_cost": n_calls} if pipeline else {})

    def _landed(result: dict) -> None:
        if claim and isinstance(result, dict) and result.get("document_id"):
            workflows.on_document(db, run_id, step_id, pdf_sha, result["document_id"])

    def _lost(exc: Exception) -> None:
        if claim:
            workflows.on_job_failed(db, run_id, pdf_sha256=pdf_sha, error=str(exc)[:500], final=True)

    if dataset_id and not records.is_dataset_owner(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="You don't own that dataset.")

    try:
        run = presets.resolve_run(db, preset_id=preset_id, schema_id=schema_id,
                                  params=params, prompt=prompt)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if dataset_id and run.schema_id and not run.params:
        # add-papers posts the dataset's prompt but no parameters: the dataset's own documents
        # know the ones the preset ran with, and the new paper is stored with the same
        inherited = records.dataset_params(db, dataset_id, run.schema_id)
        if inherited:
            run = dataclasses.replace(run, params=inherited)
    prompt = run.prompt
    schema_id = run.schema_id
    if run.spec and preset_spec.is_followup(run.spec) and not pipeline:
        raise HTTPException(status_code=422, detail="This preset reads an earlier step's runs (${previous}): run it from a workflow whose step declares input.previous.")
    if not prompt.strip():
        pid = preset_id or (schema_id.split("@")[0] if schema_id else None)
        raise HTTPException(status_code=422, detail=(
            f"No `prompt` given and preset {pid!r} is unknown. Pass a `prompt` with full "
            "canonical-JSON instructions (it must ask the model for an `evidence` array), "
            "or use one of the built-in presets (masem-direct / masem-indirect / summarize)."))
    if schema_id:
        # mint the row NOW, before the worker needs it, so a queued job never races it
        with db.transaction():
            records.upsert_schema(db, schema_id, run.field_defs)
        _refresh_row_from_file(db, schema_id)

    own_key = bool(api_key.strip()) or bool((base_url or "").strip())   # a self-hosted model needs no key

    # Is this a keyless request this deployment can actually serve? ``credits.offered()``
    # gates the whole story: with no server key configured there is nothing to run on, so
    # such a request falls through to the legacy path (enqueue what the caller supplied)
    # rather than being refused something this deployment never promised.
    if localmode.enabled() and (use_credits or not own_key):
        raise HTTPException(status_code=422, detail="Local mode runs on your own API key (or a local model): add a key first.")
    keyless_available = not own_key and not use_credits and credits.offered()

    # ── logged-out free trial: the server's own key, capped per anonymous session ──
    # The model picker is gone from the UI, so a visitor with no account and no key still
    # has to be able to run something. They get ANON_FREE_EXTRACTIONS papers on the default
    # model; after that it's an account or their own key. NOTE: the cap is measured from
    # documents already persisted, so papers submitted concurrently can slip past it —
    # it's a free-trial nudge, not a hard quota.
    if keyless_available and not who.user_id:
        server_model = credits.credit_model()
        server_key = credits.server_key_for(providers.get_provider(server_model, None))
        if retention.trial_used(db, who.session_id) >= ANON_FREE_EXTRACTIONS:
            raise HTTPException(status_code=402, detail=(
                f"You’ve used your free trial ({ANON_FREE_EXTRACTIONS} paper). Create a free "
                "account to keep extracting, or add your own API key."))
        # a fresh browser profile is not a fresh trial: cap trials per network per day
        iph = retention.ip_hash(retention.client_ip(request)) if request is not None else None
        if retention.ip_trials_today(db, iph) >= retention.ANON_TRIAL_PER_IP_DAY:
            raise HTTPException(status_code=402, detail=(
                "The free trial has been used from this network today. Create a free account "
                "to keep extracting, or add your own API key."))
        retention.bump_trial(db, who.session_id, iph)
        # use_credits=True tells the WORKER to resolve the server key from its own env, so
        # the key never enters the Redis payload; credit_user_id=None means no ledger entry
        # and nothing to refund — an anonymous trial run spends no credits.
        job_id = worker.enqueue(
            "extract_job", base64.b64encode(data).decode(), prompt,
            model=server_model, api_key="", base_url=None, use_text=use_text,
            schema_id=schema_id, session_id=who.session_id, owner_user_id=None,
            filename=fname, params=run.params, prompt_edited=run.prompt_edited,
            use_credits=True, credit_user_id=None,
            dataset_id=dataset_id, _expires=1800)
        if job_id:
            return {"queued": True, "job_id": job_id, "schema_id": schema_id}
        try:                                   # Redis down → run it inline
            result = extract.run_extraction(
                db, data, prompt, model=server_model, api_key=server_key, base_url=None,
                use_text=use_text, schema_id=schema_id, session_id=who.session_id,
                owner_user_id=None, filename=fname, spec=run.spec, params=run.params,
                prompt_edited=run.prompt_edited)
            if dataset_id:
                records.assign_document_to_dataset(db, dataset_id, result["document_id"])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502,
                                detail=f"Extraction failed: {providers.extract_provider_message(exc)}")
        return {"queued": False, **result}

    # A logged-in user with neither credits selected nor a key would otherwise reach the
    # provider with an empty key and get an opaque 401 — say what's actually wrong.
    if keyless_available and who.user_id:
        raise HTTPException(status_code=402, detail=(
            "You have no Metalens credits left. Add your own API key on the Review "
            "prompt step to keep extracting."))

    # ── Metalens credits: keyless run on the server's key + fixed model ───────────
    # ENQUEUED like any extraction so it survives navigation (review the first result
    # while the rest finish) and retries with backoff (beats provider rate limits). The
    # server key is NOT in the job payload — the worker resolves it from its env when it
    # sees ``use_credits``. Consume-at-enqueue; the worker refunds on final failure.
    if use_credits:
        if not who.user_id:
            raise HTTPException(status_code=401, detail="Log in to use Metalens credits.")
        cmodel = model if (model and credits.is_allowed_model(model)) else credits.credit_model()
        server_key = credits.server_key_for(providers.get_provider(cmodel, None)) if cmodel else None
        if not cmodel or not server_key:
            raise HTTPException(status_code=400,
                                detail="Metalens credits aren’t available right now — use your own API key.")
        prepaid = bool(claim and claim["prepaid"])
        if not prepaid and not credits.try_consume(db, who.user_id, model=cmodel):
            raise HTTPException(status_code=402,
                                detail="You have no Metalens credits left. Use your own API key instead.")
        job_id = worker.enqueue(
            job_fn, base64.b64encode(data).decode(), prompt,
            model=cmodel, api_key="", base_url=None, use_text=use_text, schema_id=schema_id,
            session_id=who.session_id, owner_user_id=who.user_id, filename=fname,
            params=run.params, prompt_edited=run.prompt_edited,
            use_credits=True, credit_user_id=who.user_id, dataset_id=dataset_id, _expires=1800, **_tag)
        if job_id:
            if claim:
                workflows.mark_queued(db, claim["job"]["id"], job_id)
            return {"queued": True, "job_id": job_id, "schema_id": schema_id, "n_calls": n_calls}
        # Redis down → run synchronously (no Redis payload to protect anyway)
        try:
            result = extract.run(
                db, data, prompt, pipeline=pipeline, model=cmodel, api_key=server_key, base_url=None,
                use_text=use_text, schema_id=schema_id, session_id=who.session_id,
                owner_user_id=who.user_id, filename=fname, spec=run.spec, params=run.params,
                prompt_edited=run.prompt_edited, **{k: v for k, v in _tag.items() if k not in ("pipeline", "credit_cost")})
            if dataset_id and not claim:
                records.assign_document_to_dataset(db, dataset_id, result["document_id"])
            _landed(result)
        except ValueError as exc:
            credits.refund(db, who.user_id, model=cmodel); _lost(exc)
            raise HTTPException(status_code=422, detail=str(exc))
        except Exception as exc:
            credits.refund(db, who.user_id, model=cmodel); _lost(exc)
            raise HTTPException(status_code=502,
                                detail=f"Extraction failed: {providers.extract_provider_message(exc)}")
        return {"queued": False, "credits": credits.summary(db, who.user_id), **result}

    job_id = worker.enqueue(
        job_fn, base64.b64encode(data).decode(), prompt,
        model=model, api_key=api_key, base_url=base_url, use_text=use_text,
        schema_id=schema_id, session_id=who.session_id, owner_user_id=who.user_id,
        filename=fname, dataset_id=dataset_id,
        params=run.params, prompt_edited=run.prompt_edited,
        # discard the job if no worker consumes it within 30 min (avoid running a
        # long-stale extraction the user has already abandoned — see delayed=… logs)
        _expires=1800, **_tag)
    if job_id:
        if claim:
            workflows.mark_queued(db, claim["job"]["id"], job_id)
        return {"queued": True, "job_id": job_id, "schema_id": schema_id, "n_calls": n_calls}

    # Synchronous fallback (Redis down): translate failures into clean responses.
    try:
        result = extract.run(
            db, data, prompt, pipeline=pipeline, model=model, api_key=api_key, base_url=base_url,
            use_text=use_text, schema_id=schema_id, session_id=who.session_id,
            owner_user_id=who.user_id, filename=fname, spec=run.spec, params=run.params,
            prompt_edited=run.prompt_edited, **{k: v for k, v in _tag.items() if k not in ("pipeline", "credit_cost")})
        if dataset_id and not claim:
            records.assign_document_to_dataset(db, dataset_id, result["document_id"])
        _landed(result)
    except ValueError as exc:                 # bad/empty PDF, unparseable model output
        _lost(exc)
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:                   # provider errors (bad key/model/quota)
        _lost(exc)
        raise HTTPException(status_code=502,
                            detail=f"Extraction failed: {providers.extract_provider_message(exc)}")
    return {"queued": False, **result}


def _ingest_with_pdf(db, who: Principal, data: bytes, result, schema_id: str | None,
                     dataset_id: str | None, *, filename: str | None,
                     produced_by: str | None = None, run_id: str | None = None,
                     step_id: str | None = None, queue: bool = False, view_of: str | None = None) -> dict:
    """The import pipeline with a PDF: render pages, locate the JSON's own evidence,
    persist a full viewable document — /api/extract minus the model call. With ``run_id``
    and ``step_id`` the document is a paper of a workflow run's supplied step. What is cheap
    and must be answered at once happens here: the owner check, the JSON's validation, the
    schema row. The rendering — the expensive part — runs here too, unless ``queue`` asks for
    the worker and the queue is up: then {queued, job_id} comes back and /api/jobs/{id} carries
    the finished import. A paper of a workflow run is always imported here, whatever ``queue``
    says: the run's bookkeeping (the claim, ``on_document``) belongs to this request."""
    import json as _json
    claim = None
    pdf_sha = None
    if run_id:
        from . import workflows
        pdf_sha = hashlib.sha256(data).hexdigest()
        try:
            claim = workflows.claim_job(db, run_id, step_id or "", pdf_sha, who, filename=filename)
        except workflows.RunRefused as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc))
        dataset_id = workflows.dataset_for_step(db, claim["run"], step_id or "")
        schema_id = schema_id or claim["step"].get("preset")
    if dataset_id and not records.is_dataset_owner(db, dataset_id, who):
        raise HTTPException(status_code=403, detail="You don't own that dataset.")
    obj = result
    if isinstance(obj, str):
        try:
            obj = _json.loads(obj)
        except Exception:
            raise HTTPException(status_code=422, detail="`result` is not valid JSON.")
    canonical = (obj.get("extraction") if isinstance(obj, dict)
                 and isinstance(obj.get("extraction"), dict) else obj)
    text = _json.dumps(canonical)
    usage = (obj.get("usage") if isinstance(obj, dict) else None) or {}
    run = presets.resolve_run(db, schema_id=schema_id)
    schema_id = run.schema_id
    try:                 # malformed canonical JSON (no records, no evidence) is refused HERE, at
        ingest(canonical, entries_key=run.entries_key)   # once — never as a queued job retried thrice
    except ValueError as exc:
        if claim:
            workflows.on_job_failed(db, run_id, pdf_sha256=pdf_sha, error=str(exc)[:500], final=True)
        raise HTTPException(status_code=422, detail=str(exc))
    if schema_id:
        with db.transaction():
            records.upsert_schema(db, schema_id, run.field_defs)
        _refresh_row_from_file(db, schema_id)

    made_by = (produced_by or "").strip()[:200] or "imported"
    if queue and not claim:
        job_id = worker.enqueue(
            "ingest_pdf_job", base64.b64encode(data).decode(), text, usage=usage, made_by=made_by,
            schema_id=schema_id, session_id=who.session_id, owner_user_id=who.user_id,
            filename=filename, dataset_id=dataset_id, **({"view_of": view_of} if view_of else {}), _expires=1800)
        if job_id:
            return {"queued": True, "job_id": job_id, "schema_id": schema_id}
        # the queue is down (or this process runs jobs inline) → import synchronously, as before
    try:
        res = extract.import_supplied(
            db, data, text=text, usage=usage, made_by=made_by, schema_id=schema_id, spec=run.spec,
            session_id=who.session_id, owner_user_id=who.user_id, filename=filename,
            **({"source_job_id": records.OWN_COPY + view_of} if view_of else {}),
            **({"run_id": run_id, "step_id": step_id} if claim else {}))
    except ValueError as exc:                 # malformed canonical JSON (no records/evidence)
        if claim:
            workflows.on_job_failed(db, run_id, pdf_sha256=pdf_sha, error=str(exc)[:500], final=True)
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        if claim:
            workflows.on_job_failed(db, run_id, pdf_sha256=pdf_sha, error=str(exc)[:500], final=True)
        raise HTTPException(status_code=502, detail=f"Import failed: {exc}")
    if claim:
        workflows.on_document(db, run_id, step_id, pdf_sha, res["document_id"])
    elif dataset_id:
        records.assign_document_to_dataset(db, dataset_id, res["document_id"])
    return {"queued": False, **res}


@app.post("/api/ingest-pdf")
def ingest_pdf_endpoint(
    pdf: UploadFile = File(...),
    result: str = Form(...),
    schema_id: str | None = Form(None),
    dataset_id: str | None = Form(None),
    produced_by: str | None = Form(None),
    run_id: str | None = Form(None),
    step_id: str | None = Form(None),
    queue: bool = Form(False),
    db=Depends(get_db),
    who: Principal = Depends(principal),
) -> dict:
    """Import a PRE-COMPUTED extraction (canonical JSON) together with its source PDF: render
    the pages and compute highlight rects from the JSON's own evidence, then persist a full
    viewable document — the SAME pipeline as /api/extract, but with the result SUPPLIED
    instead of calling a model (no model, key, or credits).  Accepts either the canonical
    object or a ``{…, "extraction": {…}}`` wrapper.  With ``dataset_id`` the imported document
    is added to that dataset (owner-gated).  ``produced_by`` names what actually made the
    records — a model, or the agent pipeline that ran outside — and is stored where a normal
    run stores its model, so an imported record can say where it came from; without it the
    record only says "imported".  ``queue`` hands the rendering to the worker when the queue
    is up — the answer is then ``{queued: true, job_id}`` and ``/api/jobs/{id}`` carries the
    finished import; the browser's import page asks for this, so a dataset coming in does
    not hold the web process. Without it (the scripts, the tests) the import runs here and
    the answer carries the document, as it always has."""
    return _ingest_with_pdf(db, who, pdf.file.read(), result, schema_id, dataset_id,
                            filename=pdf.filename, produced_by=produced_by, run_id=run_id, step_id=step_id,
                            queue=queue)


@app.get("/api/papers/provenance")
def papers_provenance(doi: str, db=Depends(get_db)) -> dict:
    """The §3.5 provenance footer: enriched paper + per-field source/method."""
    p = records.paper_with_provenance(db, doi)
    if p is None:
        raise HTTPException(status_code=404, detail="Paper not in catalog.")
    return p


@app.get("/api/presets")
def list_presets(usage: str = "extract", db=Depends(get_db), who: Principal = Depends(principal),
                 b: brands.Brand = Depends(brand)) -> dict:
    """The resolved view-grammar for every preset in the picker: global file presets
    (minus ``landing_hidden`` ones, e.g. the MASEMiner factor-loadings variant, and minus
    those tagged for another brand) PLUS the principal's own DB-backed personal presets AND
    the PUBLIC ones created on this brand. Each row is tagged ``personal``/``owned`` so the
    UI can label & manage them.

    ``usage=import`` asks a different question — not "what can I run?" but "what shape might
    the data I already have be in?" — so it keeps the presets the extraction picker hides: the
    landing-hidden variants (the MASEMiner factor-loadings one, reachable in the builder only
    through its parent) and the ``mode: "import"`` schemas, which exist ONLY to be imported
    into. Hiding those on the import page leaves data with no selectable schema at all."""
    for_import = usage == "import"
    allp = presets.load_all()
    try:                                   # each listing also brings stored rows up to the files' wording
        records.refresh_stored_presets(db, allp)
    except Exception:  # noqa: BLE001 - never fail a listing over it
        pass
    rows = []
    for pid in sorted(allp):
        meta = allp[pid].get("meta") or {}
        # an "import" preset is a schema for data produced elsewhere: offering it on the
        # EXTRACT picker would suggest a prompt in Metalens made the records
        if not b.shows_preset(meta):
            continue
        if not for_import and (meta.get("hidden") or preset_spec.made_elsewhere(allp[pid])):
            continue
        row = presets.emit_schema_row(pid)
        if row:
            row.update(personal=False, owned=False)
            runs = _preset_runs(allp[pid])
            if runs:                   # its records are made by a workflow's steps: the picker runs that workflow
                row.update(runs=runs)
            rows.append(row)
    for p in records.list_personal_presets(db, owner_user_id=who.user_id, session_id=who.session_id, brand=b.id):
        if p["id"] in allp:            # a built-in shadows a same-id personal row (seeded copies of old presets)
            continue
        base = allp.get(presets.resolve_id(p["base_preset_id"])) if p.get("base_preset_id") else None
        if base is not None and not b.shows_preset(base.get("meta")):
            continue                   # a setup of a preset this brand does not offer
        row = presets.emit_schema_row(p["id"], conn=db, row=p)   # p is the listed row: no lookup
        if row:
            row.update(personal=True, visibility=p["visibility"],
                       owned=records._owns(who, p["owner_user_id"], p["session_id"]))
            if p.get("base_preset_id"):        # a saved setup: shown under its base, run as the base
                row.update(preset_id=p["id"], title=p["title"], tagline=p.get("tagline"),
                           setup=True, base_preset_id=p["base_preset_id"], params=p.get("params") or {})
            rows.append(row)
    return {"presets": rows}


def _preset_runs(spec: dict) -> dict | None:
    """What a preset that names a workflow (``meta.workflow``) runs for a paper: the workflow, its
    steps in order and the model calls a paper takes. None for any other preset, and for one
    whose workflow is not installed here."""
    from . import workflow_cards
    return workflow_cards.runs_of(spec)


class PresetProjectBody(BaseModel):
    title: str | None = None


@app.post("/api/presets/{preset_id}/project")
def preset_project_create(preset_id: str, body: PresetProjectBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Signed in: the project a preset's papers run in, for a preset whose records a workflow
    makes (``meta.workflow``) — the workflow's instance with an empty dataset under the preset
    created for each of its roles, ready for ``/workflow/plan`` and ``/workflow/runs``. What
    "Turn a paper into data" calls when such a preset is picked and Run is pressed."""
    from . import workflows
    spec = presets.load_all().get(presets.resolve_id(preset_id))
    wid = preset_spec.runs_as(spec) if spec else None
    wf = workflows.get_workflow(wid) if wid else None
    if wf is None:
        raise HTTPException(status_code=404, detail="This preset does not run as a workflow.")
    if not who.user_id and not localmode.enabled():
        raise HTTPException(status_code=401, detail="Log in to run this preset: it takes several model calls per paper and runs as a workflow.")
    errs, _w = workflows.validate_for(db, wf)
    if errs:
        raise HTTPException(status_code=422, detail="This preset's workflow does not validate here: " + "; ".join(errs[:3]))
    title = (body.title or "").strip() or (spec.get("meta") or {}).get("title") or wid
    try:
        d = workflows.create_workflow_dataset(db, wf, owner_user_id=who.user_id, session_id=who.session_id, title=title, who=who)
        members: dict[str, str] = {}
        if d.get("group_id"):                              # a role per document step: an empty dataset under each role's preset
            from . import workflow_spec as ws
            for role in ws.roles(wf):
                workflows.link_role(db, records.get_dataset(db, d["id"]), role, create_title=title, who=who)
            grp = workflows.group_of(db, records.get_dataset(db, d["id"])) or {}
            members = {role: info["dataset_id"] for role, info in (grp.get("roles") or {}).items()}
    except workflows.RunRefused as exc:
        raise _refused(exc)
    db.commit()
    return {"id": d["id"], "title": d.get("title") or title, "kind": d.get("kind"), "workflow": d.get("workflow"), "members": members,
            "schema_id": presets.schema_id_for(spec["id"])}


class PresetBody(BaseModel):
    title: str | None = None
    prompt: str | None = None
    tagline: str | None = None
    description: str | None = None
    mode: str = "extraction"
    sub_views: list | None = None
    template_params: dict | None = None
    accent_color: str | None = None
    visibility: str = "private"
    spec: dict | None = None            # the declarative preset document (preferred)
    base_preset_id: str | None = None   # a saved setup: values for a built-in preset's parameters
    params: dict | None = None
    keep_id: bool = False               # a preset loaded from a file keeps its own id (and so its schema id) when free


def _free_preset_id(db, pid) -> bool:
    """Can a loaded preset file keep this id? A valid preset id that no built-in, retired or
    personal preset uses: ids are global, so the first to load a file keeps its schema id."""
    from . import preset_spec, presets_legacy
    return (isinstance(pid, str) and bool(preset_spec.ID_RE.match(pid)) and pid not in presets.load_all()
            and pid not in presets_legacy.LEGACY_IDS and pid not in presets_legacy.ADAPTER_ONLY_IDS
            and records.get_personal_preset(db, pid) is None)


def _validated_spec(doc: dict, preset_id: str) -> dict:
    """Normalise + validate a posted spec under the row id it will live at; 422 with the
    full error list otherwise (the editor shows them all at once)."""
    from . import preset_spec
    doc = dict(doc or {})
    doc["id"] = preset_id
    doc.setdefault("format", preset_spec.FORMAT)
    try:
        return preset_spec.normalize(doc)
    except preset_spec.SpecError as exc:
        raise HTTPException(status_code=422, detail={"message": "Invalid preset spec",
                                                     "errors": exc.errors})


@app.post("/api/presets")
def create_preset(body: PresetBody, db=Depends(get_db),
                  who: Principal = Depends(principal), b: brands.Brand = Depends(brand)) -> dict:
    """Create a personal preset owned by the principal (user, or anon session claimable
    on login). Usable immediately in the extract picker. Post a ``spec`` (the declarative
    document; the server assigns its id and renders its prompt) or, legacy, a bare
    ``title`` + ``prompt``."""
    if body.visibility not in ("public", "private"):
        raise HTTPException(status_code=422, detail="visibility must be public|private")
    if body.base_preset_id:
        return _create_setup(db, who, body, brand_id=b.id)
    if body.spec is not None:
        from . import preset_spec
        title = ((body.spec.get("meta") or {}).get("title") or body.title or "").strip()
        if not title:
            raise HTTPException(status_code=422, detail="spec.meta.title is required.")
        fresh = f"{records._slugify(title)}-{uuid.uuid4().hex[:8]}"
        wanted = body.spec.get("id") if body.keep_id else None
        pid = wanted if wanted and _free_preset_id(db, wanted) else fresh
        spec = _validated_spec(body.spec, pid)
        kw = dict(title=spec["meta"]["title"], prompt=preset_spec.render_prompt(spec),
                  tagline=spec["meta"].get("tagline"), description=spec["meta"].get("description"),
                  mode=spec["meta"]["mode"], owner_user_id=who.user_id,
                  session_id=who.session_id, visibility=body.visibility, brand=b.id)
        try:
            records.create_personal_preset(db, preset_id=pid, spec=spec, **kw)
        except psycopg.errors.UniqueViolation:       # taken between the check and the insert
            pid = fresh
            spec = _validated_spec(body.spec, pid)
            records.create_personal_preset(db, preset_id=pid, spec=spec, **kw)
        return {**presets.get(pid, conn=db), "id_kept": bool(wanted) and pid == wanted, "id_wanted": wanted}
    if not (body.title or "").strip() or not (body.prompt or "").strip():
        raise HTTPException(status_code=422, detail="title and prompt are required.")
    return records.create_personal_preset(
        db, title=body.title, prompt=body.prompt, tagline=body.tagline,
        description=body.description, mode=body.mode, sub_views=body.sub_views,
        template_params=body.template_params, accent_color=body.accent_color,
        owner_user_id=who.user_id, session_id=who.session_id, visibility=body.visibility, brand=b.id)


def _setup_params(base_id: str, params: dict | None) -> tuple[dict, dict]:
    """(base spec, the declared subset of params); 422 on an unknown base or parameter."""
    base = presets.load_all().get(presets.resolve_id(base_id))
    if base is None:
        raise HTTPException(status_code=422, detail="base_preset_id must name a built-in preset.")
    decl = (base.get("prompt") or {}).get("params") or {}
    if not decl:
        raise HTTPException(status_code=422, detail=f"{base['id']} has no parameters to save.")
    unknown = sorted(set(params or {}) - set(decl))
    if unknown:
        raise HTTPException(status_code=422,
                            detail=f"unknown parameters for {base['id']}: {', '.join(unknown)}")
    return base, {k: v for k, v in (params or {}).items() if k in decl}


def _create_setup(db, who: Principal, body: PresetBody, *, brand_id: str | None = None) -> dict:
    """A saved setup (sub-preset): a name + parameter values for a built-in preset. Private
    to its creator for now; runs resolve the live base, so the setup only pins the values."""
    base, params = _setup_params(body.base_preset_id, body.params)
    title = (body.title or "").strip()
    if not title:
        raise HTTPException(status_code=422, detail="title is required.")
    pid = f"{records._slugify(title)}-{uuid.uuid4().hex[:8]}"
    rendered = presets.render(base["id"], params)["prompt"]
    records.create_personal_preset(
        db, preset_id=pid, title=title, prompt=rendered,
        tagline=body.tagline or f"Saved setup of {base['meta'].get('title') or base['id']}",
        mode=base["meta"].get("mode", "extraction"), base_preset_id=base["id"], params=params,
        owner_user_id=who.user_id, session_id=who.session_id, visibility="private", brand=brand_id)
    return presets.get(pid, conn=db)


class SpecBody(BaseModel):
    spec: dict


@app.post("/api/presets/validate")
def validate_preset(body: SpecBody) -> dict:
    """Check a spec without saving it: every error and warning at once, and the schema
    id it would run under (the editor's live feedback)."""
    from . import preset_spec
    doc = dict(body.spec or {}); doc.setdefault("format", preset_spec.FORMAT)
    doc.setdefault("id", "draft")
    try:
        spec = preset_spec.normalize(doc)
    except preset_spec.SpecError as exc:
        return {"ok": False, "errors": exc.errors, "warnings": [], "schema_id": None}
    _errs, warns = preset_spec.validate(spec)
    return {"ok": True, "errors": [], "warnings": warns, "schema_id": preset_spec.schema_id(spec),
            "prompt": preset_spec.render_prompt(spec)}


@app.get("/api/presets/mine")
def my_presets(db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The principal's OWN personal presets (My Workspace list)."""
    return {"presets": records.list_personal_presets(
        db, owner_user_id=who.user_id, session_id=who.session_id, owned_only=True)}


class PresetPatch(BaseModel):
    title: str | None = None
    prompt: str | None = None
    tagline: str | None = None
    description: str | None = None
    mode: str | None = None
    sub_views: list | None = None
    template_params: dict | None = None
    accent_color: str | None = None
    visibility: str | None = None
    spec: dict | None = None            # replaces the whole declaration (re-renders the prompt)
    params: dict | None = None          # a saved setup's values (re-renders its prompt)


@app.patch("/api/presets/{preset_id}")
def update_preset(preset_id: str, body: PresetPatch, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    if not records.is_preset_owner(db, preset_id, who):
        raise HTTPException(status_code=403, detail="Not authorized.")
    if body.visibility is not None and body.visibility not in ("public", "private"):
        raise HTTPException(status_code=422, detail="visibility must be public|private")
    row = records.get_personal_preset(db, preset_id) or {}
    if row.get("base_preset_id") and body.visibility == "public":
        raise HTTPException(status_code=422, detail="Saved setups are private for now.")
    if body.params is not None and not row.get("base_preset_id"):
        raise HTTPException(status_code=422, detail="params can only be set on a saved setup.")
    fields = {k: v for k, v in {
        "title": body.title, "prompt": body.prompt, "tagline": body.tagline,
        "description": body.description, "mode": body.mode, "sub_views": body.sub_views,
        "template_params": body.template_params, "accent_color": body.accent_color,
        "visibility": body.visibility}.items() if v is not None}
    if body.spec is not None:
        from . import preset_spec
        spec = _validated_spec(body.spec, preset_id)
        fields.update(spec=spec, prompt=preset_spec.render_prompt(spec), title=spec["meta"]["title"],
                      tagline=spec["meta"].get("tagline"), description=spec["meta"].get("description"),
                      mode=spec["meta"]["mode"])
    if body.params is not None:
        base, params = _setup_params(row["base_preset_id"], body.params)
        fields.update(params=params, prompt=presets.render(base["id"], params)["prompt"])
    records.update_personal_preset(db, preset_id, **fields)
    return presets.get(preset_id, conn=db)


@app.delete("/api/presets/{preset_id}")
def delete_preset(preset_id: str, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    if not records.is_preset_owner(db, preset_id, who):
        raise HTTPException(status_code=403, detail="Not authorized.")
    return records.delete_personal_preset(db, preset_id)


class RenderBody(BaseModel):
    params: dict = {}


@app.post("/api/presets/{preset_id}/render")
def render_preset(preset_id: str, body: RenderBody, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    """The prompt (+ schema id) this preset produces for ``params`` — what a run will use."""
    if not presets.is_visible(db, preset_id, who):
        raise HTTPException(status_code=404, detail="Preset not found.")
    out = presets.render(preset_id, body.params or {}, conn=db)
    if out is None:
        raise HTTPException(status_code=404, detail="Preset not found.")
    return {"prompt": out["prompt"], "schema_id": out["schema_id"], "params": out["params"],
            "sub_views": out["sub_views"]}


@app.get("/api/presets/{preset_id}/prompt")
def preset_prompt(preset_id: str, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    """The fully-rendered extraction prompt for a preset (for the Review-prompt step).
    Owner-or-public: a private personal preset must not be readable by id."""
    if not presets.is_visible(db, preset_id, who):
        raise HTTPException(status_code=404, detail="Preset not found.")
    p = presets.prompt_for(preset_id, conn=db)
    if p is None:
        raise HTTPException(status_code=404, detail="Preset not found.")
    return {"preset_id": preset_id, "prompt": p}


@app.get("/api/presets/{preset_id}/detail")
def preset_detail(preset_id: str, db=Depends(get_db),
                  who: Principal = Depends(principal)) -> dict:
    """Full preset meta incl. ``template_params`` (MASEMiner builder seeds its form
    from these) or the raw fields of a personal preset (the preset editor loads these).
    Owner-or-public, like the picker."""
    if not presets.is_visible(db, preset_id, who):
        raise HTTPException(status_code=404, detail="Preset not found.")
    meta = presets.get(preset_id, conn=db)
    if meta is None:
        raise HTTPException(status_code=404, detail="Preset not found.")
    return meta


# ── the preset inventory: one card per curated preset, with releases and DOIs ─────────────────

def _viewer(db, who: Principal) -> dict | None:
    user = auth.get_user(db, who.user_id) if who.user_id else None
    if user is None and localmode.enabled() and who.user_id:        # the fixed local owner moderates its own instance
        user = {"id": who.user_id, "email": localmode.LOCAL_EMAIL}
    return user


@app.get("/api/presets/cards")
def preset_cards_list(db=Depends(get_db), b: brands.Brand = Depends(brand), who: Principal = Depends(principal)) -> dict:
    """Public: every curated preset this brand offers (hidden and import-mode ones included),
    with its latest release, citation and counts of what was built with it. A moderator also
    learns whether this account may mint DOIs here: the workspace cuts releases from this list."""
    from . import preset_cards
    out: dict = {"cards": preset_cards.inventory(db, b)}
    user = _viewer(db, who)
    if admins.is_admin(user):
        from . import zenodo
        out["viewer"] = {"is_admin": True}
        out["zenodo"] = zenodo.status(db, user)
    return out


@app.get("/api/presets/{preset_id}/rules")
def preset_rules(preset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The rules a preset's field names imply (``rules.suggest``), for the workflow editor to
    offer; nothing applies them by itself."""
    from . import presets
    try:
        from . import rules
    except ImportError:                                      # an engine without the rules check: nothing to suggest
        rules = None
    meta = presets.get(preset_id, db)
    if not meta or not meta.get("spec"):
        raise HTTPException(status_code=404, detail="Preset not found.")
    row = records.get_personal_preset(db, preset_id)
    if row is not None and row.get("visibility") != "public" and not records.is_preset_owner(db, preset_id, who):
        raise HTTPException(status_code=404, detail="Preset not found.")
    return {"preset": meta.get("preset_id") or preset_id, "schema_id": meta.get("schema_id"), "rules": rules.suggest(meta["spec"]) if rules else []}


@app.get("/api/presets/{preset_id}/card")
def preset_card(preset_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Public: the card of a curated preset — its text, every field documented, releases and
    citations, the public datasets and dashboards built with it, the verification roll-up. Not
    gated by brand (a DOI landing must always resolve); 404 for anything without a card."""
    from . import preset_cards
    user = _viewer(db, who)
    out = preset_cards.card(db, preset_id, viewer_is_admin=admins.is_admin(user), user=user)
    if out is None:
        raise HTTPException(status_code=404, detail="No card for this preset.")
    return out


@app.get("/api/presets/{preset_id}/releases/{number}/bundle")
def preset_release_bundle(preset_id: str, number: int, db=Depends(get_db)):
    """Public: one release as a zip — a loadable preset directory (preset.json, prompt.md,
    card.md) plus fields.md, CITATION.cff and a README; the same files a deposit holds."""
    from fastapi.responses import Response
    from . import preset_bundle, preset_cards, preset_releases, zenodo
    pid = presets.resolve_id(preset_id)
    rel = preset_releases.get_by_number(db, pid, number)
    if rel is None:
        raise HTTPException(status_code=404, detail="No such release.")
    files = preset_bundle.build(rel["spec"], rel, doi=rel["doi"] if zenodo.counts_here(rel.get("doi")) else None,
                                concept_doi=preset_releases.concept_doi(db, pid), card_url=preset_cards.card_url(pid))
    return Response(content=preset_bundle.as_zip(files, pid, number), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{pid}-v{number}.zip"'})


class PresetReleaseBody(BaseModel):
    notes: str = ""
    doi: bool = False           # mint the DOI in the same call


def _mint_preset(db, rel: dict, who: Principal) -> dict:
    from . import preset_cards, zenodo
    pid = rel["preset_id"]
    return zenodo.deposit_preset(db, rel, minted_by=who.user_id, card_url=preset_cards.card_url(pid),
                                 dataset_dois=preset_cards.dataset_dois_for(db, pid, rel["spec"]))


@app.post("/api/presets/{preset_id}/releases")
def preset_release_create(preset_id: str, body: PresetReleaseBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Moderators only (PAPERLENS_ADMINS): cut the next release of a curated preset as shipped
    now — declaration, prompt and card frozen next to the schema row they hash to. 404 for a
    preset without a card, 409 when nothing changed since the latest release."""
    from . import preset_releases, zenodo
    user = _require_admin(db, who)
    try:
        rel = preset_releases.create(db, preset_id, notes=body.notes, created_by=who.user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    out: dict = {**preset_releases.public_row(rel), "problems": []}
    if body.doi:
        why = "Zenodo isn’t configured on this server." if not zenodo.configured() else zenodo.may_mint(db, user)
        if why:
            out["problems"].append(f"no DOI: {why}")
        else:
            try:
                out.update(preset_releases.public_row(_mint_preset(db, rel, who)))
            except RuntimeError as exc:
                out["problems"].append(f"no DOI: {exc}")
    return out


@app.post("/api/presets/{preset_id}/releases/{number}/doi")
def preset_release_doi(preset_id: str, number: int, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Moderators only: mint the DOI of a preset release on Zenodo (a new version of the
    preset's record, under the server's account — permanent). 400 when Zenodo is not configured,
    403 when this account may not mint (allow-list, daily cap), 409 when the release has its DOI,
    502 when Zenodo refuses a step."""
    from . import preset_releases, zenodo
    user = _require_admin(db, who)
    if not zenodo.configured():
        raise HTTPException(status_code=400, detail="Zenodo isn’t configured on this server.")
    rel = preset_releases.get_by_number(db, presets.resolve_id(preset_id), number)
    if rel is None:
        raise HTTPException(status_code=404, detail="No such release.")
    if zenodo.counts_here(rel.get("doi")):
        raise HTTPException(status_code=409, detail=f"Release v{number} already has a DOI: {rel['doi']}")
    why = zenodo.may_mint(db, user)
    if why:
        raise HTTPException(status_code=403, detail=why)
    try:
        rel = _mint_preset(db, rel, who)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return {**preset_releases.public_row(rel), "minted": True}


class BuildPresetBody(BaseModel):
    preset_id: str
    template_params: dict = {}     # alias kept for the MASEMiner builder
    params: dict | None = None
    segments: bool = False         # also return the prompt cut into template text and entries


@app.post("/api/build-preset-prompt")
def build_preset_prompt(body: BuildPresetBody, db=Depends(get_db),
                        who: Principal = Depends(principal)) -> dict:
    """Render a preset's prompt with user-supplied parameter values (the MASEMiner
    builder posts here on every form change for the live preview). Values merge over the
    preset's declared defaults, so only changed fields need be sent. Works for built-in
    and (visible) personal presets alike."""
    if not presets.is_visible(db, body.preset_id, who):
        raise HTTPException(status_code=404, detail="Preset not found.")
    given = body.params or body.template_params or {}
    out = presets.render(body.preset_id, given, conn=db)
    if out is None:
        raise HTTPException(status_code=404, detail="Preset not found.")
    res = {"prompt": out["prompt"], "sub_views": out["sub_views"],
           "schema_id": out["schema_id"], "params": out["params"]}
    if body.segments and out.get("spec"):
        # the colour-coded preview: what the template says vs what the user's entries inserted
        # (only when the pieces join to the prompt sent, which a pre-format-2 preset's stored text may not)
        from . import preset_spec
        segs = preset_spec.render_prompt_segments(
            out["spec"], out["params"], preset_spec.given_params(out["spec"], given))
        if "".join(x["text"] for x in segs) == out["prompt"]:
            res["segments"] = segs
    return res


class TestKeyBody(BaseModel):
    model: str
    api_key: str
    base_url: str | None = None


@app.post("/api/providers/test")
def providers_test(body: TestKeyBody) -> dict:
    """Test-connection: a tiny live call to the provider with the browser-supplied
    key. The key is used once and never stored."""
    try:
        providers.generate_text(body.model, body.api_key, "ping", base_url=body.base_url)
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": providers.extract_provider_message(exc)}


@app.get("/api/schemas/{schema_id}")
def get_schema(schema_id: str, db=Depends(get_db)) -> dict:
    s = records.get_schema(db, schema_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Schema not found.")
    s["spec"] = records.schema_spec(db, schema_id)
    return s


# ── projects: a workflow's instance, by its own name (paperlens/projects.py) ───────────────────

def _project_or_404(db, project_id: str, who: Principal) -> tuple[dict, str]:
    """``(project row, role)`` for a project the caller may see: ``owner`` | ``coder`` | ``public``."""
    from . import projects
    role = _dataset_access(db, project_id, who)
    p = projects.get(db, project_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Not a project.")
    return p, role


@app.post("/api/projects")
def project_create(body: WorkflowDatasetBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Make a project: the workflow's instance, with my datasets linked into its roles (the rest
    are linked or created on its page). A workflow over one preset makes a dataset of that
    preset carrying the workflow (not a project row). Alias of ``POST /api/workflow-datasets``."""
    return workflow_dataset_create(body, db, who)


@app.get("/api/projects")
def projects_mine(db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """My projects (and my datasets running a workflow on themselves), each with its datasets and
    what its latest run is doing. Alias of ``GET /api/workflow-datasets``."""
    from . import projects
    return {"projects": projects.list_mine(db, owner_user_id=who.user_id, session_id=who.session_id)}


@app.get("/api/projects/{project_id}")
def project_get(project_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """A project's page: the workflow, the linked datasets with their papers, the runs, the review
    tasks of the latest run (with who reviews which paper), the owner's people, the viewer's role."""
    from . import projects
    p, role = _project_or_404(db, project_id, who)
    ov = projects.overview(db, p, owner=role == "owner")
    ov["viewer"] = {"is_owner": role == "owner", "is_coder": role == "coder", "user_id": who.user_id}
    return ov


@app.patch("/api/projects/{project_id}")
def project_patch(project_id: str, body: DatasetPatch, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: rename a project, or its description. Alias of ``PATCH /api/datasets/{id}``."""
    _project_or_404(db, project_id, who)
    return patch_dataset(project_id, body, db, who)


@app.delete("/api/projects/{project_id}")
def project_delete(project_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: delete a project; its datasets stay, with their records and releases, and become
    plain datasets again. Alias of ``DELETE /api/datasets/{id}``."""
    _project_or_404(db, project_id, who)
    return delete_dataset(project_id, db, who)


@app.get("/api/projects/{project_id}/people")
def project_people(project_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: the people who code for the project, in join order (``coder_1`` …)."""
    _project_or_404(db, project_id, who)
    return {"people": dataset_coders(project_id, db, who)["coders"]}


@app.post("/api/projects/{project_id}/people")
def project_person_add(project_id: str, body: CoderBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: let the account with this email code for the project — every linked dataset's papers."""
    _project_or_404(db, project_id, who)
    return {"person": dataset_coder_add(project_id, body, db, who)["coder"]}


@app.delete("/api/projects/{project_id}/people/{user_id}")
def project_person_remove(project_id: str, user_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: withdraw a person's access; their codings stay."""
    _project_or_404(db, project_id, who)
    return dataset_coder_remove(project_id, user_id, db, who)


@app.get("/api/projects/{project_id}/tasks")
def project_tasks(project_id: str, run: str | None = None, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The review tasks of a run of the project (the active one, else the latest; ``?run=`` names
    one): each with its template, datasets, gate and — when coders review — who reviews which paper."""
    from . import projects, workflows
    p, role = _project_or_404(db, project_id, who)
    if role == "public":
        raise HTTPException(status_code=404, detail="Not a project.")
    r = None
    if run:
        r = workflows.get_run(db, run)
        if r is None or r.get("dataset_id") != project_id:
            raise HTTPException(status_code=404, detail="Run not found.")
    tasks = projects.tasks(db, p, run=r)
    if role != "owner":                                              # the attention checks are the owner's to read
        for t in tasks:
            (t.get("gate") or {}).pop("plants", None)
    return {"tasks": tasks}


@app.post("/api/projects/{project_id}/tasks/{step_run_id}/assign")
def project_task_assign(project_id: str, step_run_id: str, body: AssignBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: who reviews one paper of a task (``{document_id, coders: [user ids]}``), until a
    verdict was given. Alias of ``POST /api/workflow-runs/{rid}/assign``."""
    from . import review_gate, workflows
    p, role = _project_or_404(db, project_id, who)
    if role != "owner":
        raise HTTPException(status_code=403, detail="Only the owner assigns papers.")
    sr = workflows.get_step_run(db, step_run_id) if records._is_uuid(step_run_id) else None   # noqa: SLF001
    run = workflows.get_run(db, sr["run_id"]) if sr else None
    if sr is None or run is None or run.get("dataset_id") != project_id or not (sr.get("review") or {}).get("coders"):
        raise HTTPException(status_code=404, detail="No coders' task with that id in this project.")
    try:
        out = review_gate.reassign(db, sr, body.document_id, body.coders)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.commit()
    return out


class TaskConfigBody(BaseModel):
    coders: int | list[str] | None = None     # how many of the project's people per paper, or which (emails or user ids); null clears


@app.patch("/api/projects/{project_id}/tasks/{step_id}")
def project_task_config(project_id: str, step_id: str, body: TaskConfigBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: how many of the project's people review each paper of a task, or which ones — over
    the workflow's own `coders`. Read when the task's gate opens; a gate that still waits for
    coders assigns at once. ``null`` clears it."""
    from . import projects, workflows
    from . import workflow_spec as ws
    p, role = _project_or_404(db, project_id, who)
    if role != "owner":
        raise HTTPException(status_code=403, detail="Only the owner configures a task.")
    spec = workflows.spec_for(db, p.get("workflow"))
    st = ws.steps_by_id(spec).get(step_id) if spec else None
    if st is None or st.get("kind") != "review":
        raise HTTPException(status_code=404, detail="No review step with that id in the project's workflow.")
    try:
        cfg = projects.set_task_config(db, p, step_id, body.coders)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    db.commit()
    return {"step_id": step_id, "config": cfg, "tasks": projects.tasks(db, p)}


@app.get("/api/projects/{project_id}/releases")
def project_releases(project_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The project's releases, newest first — each with its members' numbers, the workflow and run,
    the review statistics and the badge; the owner also learns whether the project moved since."""
    from . import releases
    p, role = _project_or_404(db, project_id, who)
    rows = releases.list_project(db, project_id)
    out = {"releases": [releases.public_project_row(r) for r in rows]}
    if role == "owner":
        out["head"] = {"changed": releases.changed_since_project(db, p, rows[0] if rows else None)}
    return out


@app.post("/api/projects/{project_id}/releases")
def project_release_create(project_id: str, body: ReleaseBody, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """Owner: cut a project release — every linked dataset under its own number (kept when
    unchanged), the workflow and its newest run, the review statistics per task and coder, one
    badge over all. 409 while the project's gate holds (unless overridden, recorded) or when
    nothing moved since the last one."""
    from . import releases
    p, role = _project_or_404(db, project_id, who)
    if role != "owner":
        raise HTTPException(status_code=403, detail="Only the owner releases a project.")
    last = releases.latest_project(db, project_id)
    if last and not releases.changed_since_project(db, p, last):
        raise HTTPException(status_code=409, detail=f"Nothing changed since project release v{last['number']}.")
    try:
        rel = releases.create_project(db, p, notes=body.notes, created_by=who.user_id, allow_stale=body.allow_stale,
                                      override_gates=body.override_gates, who=who)
    except releases.GateClosed as exc:
        raise HTTPException(status_code=409, detail={"message": str(exc), "gate": exc.gate})
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.commit()
    return releases.public_project_row(rel)


@app.get("/api/projects/{project_id}/releases/{number}")
def project_release_get(project_id: str, number: int, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    from . import releases
    _project_or_404(db, project_id, who)
    rel = releases.get_project(db, project_id, number)
    if rel is None:
        raise HTTPException(status_code=404, detail="No such project release.")
    return releases.public_project_row(rel)


@app.get("/api/projects/{project_id}/releases/{number}/export")
def project_release_export(project_id: str, number: int, file: str | None = None, db=Depends(get_db), who: Principal = Depends(principal)):
    """A project release as static files: ``project.json``, ``README.md`` and every member's own
    release files under ``members/<role>/`` — a zip, or one file with ``?file=``."""
    from . import release_export, releases
    p, _role = _project_or_404(db, project_id, who)
    rel = releases.get_project(db, project_id, number)
    if rel is None:
        raise HTTPException(status_code=404, detail="No such project release.")
    files = release_export.build_project(db, p, rel)
    if file:
        if file not in files:
            raise HTTPException(status_code=404, detail="This release has no such file.")
        kind = "text/markdown; charset=utf-8" if file.endswith(".md") else "application/json"
        return Response(content=files[file], media_type=kind)
    name = f"{(p.get('slug') or 'project')}-v{number}"
    return Response(content=release_export.as_zip(files, name), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})


@app.get("/api/me/tasks")
def my_tasks(db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """My review tasks: every task of a live run that assigned me a paper, with what is left of
    my share and where to code it."""
    from . import projects
    return {"tasks": projects.tasks_for(db, who.user_id)}


# ── chains: a run's papers and the outputs of its pass steps (paperlens/passes.py) ─────────────

@app.post("/api/workflow-runs/{run_id}/papers")
def workflow_run_paper(run_id: str, pdf: UploadFile = File(...), api_key: str = Form(""), base_url: str | None = Form(None),
                       model: str | None = Form(None), dispatch: bool = Form(True), pages: str | None = Form(None),
                       title: str | None = Form(None), doi: str | None = Form(None), abstract: str | None = Form(None), journal: str | None = Form(None),
                       year: int | None = Form(None), authors: str | None = Form(None), peer_reviewed: str | None = Form(None),
                       db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """A paper of a run that starts with PASS steps: the PDF is kept under the run, its page text
    stored once, and the paper's passes run in order in one job — on the server's key (a credit
    run) or on the key sent with the paper (an own-key run; as `/api/extract` does). Only a paper
    in the run's plan is taken. ``dispatch=false`` stages the paper without running it (a seeder
    then supplies its pass outputs); ``pages`` (a JSON list of strings) stands in for the page
    text the engine would extract; ``title``, ``doi``, ``abstract`` and ``journal`` are what the
    passes know of the paper."""
    from . import passes, worker, workflows
    run = _run_or_404(db, run_id, who)
    if run["status"] in workflows.TERMINAL:
        raise HTTPException(status_code=409, detail=f"The run is {run['status']}.")
    steps = passes.pass_steps(run["workflow"])
    if not steps:
        raise HTTPException(status_code=422, detail="This workflow has no pass steps.")
    data = pdf.file.read()
    sha = passes._sha(data)  # noqa: SLF001
    first_jobs = {j["pdf_sha256"]: j for j in workflows.jobs(db, run_id, steps[0]["id"])}
    job = first_jobs.get(sha)
    if job is None:
        raise HTTPException(status_code=409, detail="This paper is not in the run's plan.")
    rows = [j for st in steps for j in workflows.jobs(db, run_id, st["id"]) if j["pdf_sha256"] == sha and j["status"] not in workflows.JOB_TERMINAL]
    if not rows and dispatch:                         # every pass of it is done (or supplied): nothing left to run
        raise HTTPException(status_code=409, detail="This paper already landed in the run.")
    own_key = bool((api_key or "").strip()) or bool((base_url or "").strip())
    if dispatch and not run["use_credits"] and not own_key:
        raise HTTPException(status_code=422, detail="This run uses your own API key: send it with the paper (or a local model server).")
    page_list = None
    if pages:
        try:
            page_list = json.loads(pages)
        except ValueError:
            page_list = None
        if not isinstance(page_list, list) or not all(isinstance(p, str) for p in page_list):
            raise HTTPException(status_code=422, detail="pages must be a JSON list of strings, one per page.")
    author_list = None
    if authors:
        try:
            author_list = json.loads(authors)
        except ValueError:
            author_list = [a.strip() for a in authors.split(";") if a.strip()]
        if not isinstance(author_list, list):
            raise HTTPException(status_code=422, detail="authors must be a JSON list of names (or names separated by ';').")
    paper = passes.stage_paper(db, run_id, data, filename=pdf.filename, title=title or None, doi=doi or None, abstract=abstract or None, journal=journal or None,
                               pages=page_list, year=year, authors=author_list, peer_reviewed=peer_reviewed or None)
    if not dispatch:
        return {"queued": False, "staged": True, "pdf_sha256": sha, "n_pages": paper["n_pages"]}
    key = (api_key or "").strip() if own_key else ""
    job_id = worker.enqueue("pass_job", run_id, sha, api_key=key, base_url=(base_url or "").strip() or None, model=model or None, _expires=3600)
    if job_id:
        for j in rows:
            workflows.mark_queued(db, j["id"], job_id)
        return {"queued": True, "job_id": job_id, "pdf_sha256": sha, "n_pages": paper["n_pages"]}
    res = passes.run_paper(db, run_id, sha, model=model or None, api_key=key, base_url=(base_url or "").strip() or None)
    return {"queued": False, "pdf_sha256": sha, "n_pages": paper["n_pages"], **res}


@app.get("/api/workflow-runs/{run_id}/papers")
def workflow_run_papers(run_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """The papers a run holds (their page counts and identity), for the panel."""
    from . import passes
    _run_or_404(db, run_id, who, coder_too=True)
    return {"papers": passes.papers_of(db, run_id)}


@app.get("/api/workflow-runs/{run_id}/passes/{step_id}")
def workflow_run_pass_outputs(run_id: str, step_id: str, db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """One pass step's outputs per paper (without the JSON itself): status, runs, calls, usage,
    findings, whether reused or supplied — and the step's job rows."""
    from . import passes, workflows
    _run_or_404(db, run_id, who, coder_too=True)
    return {"step_id": step_id, "outputs": passes.outputs_of(db, run_id, step_id),
            "jobs": [{k: j[k] for k in ("pdf_sha256", "filename", "status", "error", "tries")} for j in workflows.jobs(db, run_id, step_id)]}


@app.get("/api/workflow-runs/{run_id}/passes/{step_id}/{pdf_sha256}")
def workflow_run_pass_output(run_id: str, step_id: str, pdf_sha256: str, pass_index: int = 0, role: str = "primary",
                             db=Depends(get_db), who: Principal = Depends(principal)) -> dict:
    """One pass output of one paper: the JSON the pass wrote, with its provenance."""
    from . import passes
    _run_or_404(db, run_id, who, coder_too=True)
    row = passes.get_output(db, run_id, step_id, pdf_sha256, role=role, pass_index=pass_index)
    if row is None:
        raise HTTPException(status_code=404, detail="No such pass output.")
    return row


class PassOutputBody(BaseModel):
    output: dict
    pass_index: int = 0
    role: str = "primary"
    prompt_sha256: str | None = None       # the hash the output was made under elsewhere (recorded as given)
    stability: dict | None = None


@app.post("/api/workflow-runs/{run_id}/passes/{step_id}/{pdf_sha256}")
def workflow_run_pass_supply(run_id: str, step_id: str, pdf_sha256: str, body: PassOutputBody, db=Depends(get_db),
                             who: Principal = Depends(principal)) -> dict:
    """Owner: a pass output made outside Metalens (the pipeline's own file) stands in for the
    call — stored as supplied, the paper's job for the step done, the run advanced. A primary
    output is what the later passes read; a ``run`` output with its ``pass_index`` feeds the
    matcher."""
    from . import chains, passes, workflows
    from . import workflow_spec as ws
    run = _run_or_404(db, run_id, who)
    if run["status"] in workflows.TERMINAL:
        raise HTTPException(status_code=409, detail=f"The run is {run['status']}.")
    st = ws.steps_by_id(run["workflow"]).get(step_id)
    if st is None or st.get("kind") != "pass":
        raise HTTPException(status_code=422, detail="Not a pass step of this run.")
    if body.role not in ("primary", "run"):
        raise HTTPException(status_code=422, detail="role must be 'primary' or 'run'.")
    code = str(st["pass"]).partition("@")[0]
    try:
        psha = body.prompt_sha256 or chains.prompt_sha(code)
    except KeyError:
        psha = body.prompt_sha256
    row = passes.store_output(db, run_id=run_id, step_id=step_id, code=code, pdf_sha256=pdf_sha256, output=body.output, prompt_sha256=psha,
                              inputs_sha256=None, model=run.get("model"), usage=None, n_calls=0, role=body.role, pass_index=body.pass_index,
                              stability=body.stability, supplied=True, log=["supplied"])
    if body.role == "primary":
        entry = chains.get(code)
        if entry is not None:
            row["findings"] = passes.refs_after(db, run, st, pdf_sha256, entry, body.output)
        job = next((j for j in workflows.jobs(db, run_id, step_id) if j["pdf_sha256"] == pdf_sha256), None)
        if job is None:
            with db.transaction():
                db.execute("INSERT INTO workflow_job (id, run_id, step_id, pdf_sha256, status) VALUES (%s::uuid, %s::uuid, %s, %s, 'done')",
                           (str(uuid.uuid4()), run_id, step_id, pdf_sha256))
        elif job["status"] not in workflows.JOB_DONE:
            workflows._set_job(db, job["id"], status="done", error=None)  # noqa: SLF001
        db.commit()
        workflows.advance(db, run_id)
    return {k: v for k, v in row.items() if k != "output"}
