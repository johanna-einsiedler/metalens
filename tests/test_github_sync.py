"""The datasets repository is the source of truth: `github_sync.sync` marks a local dataset
published once its folder is on the default branch, imports GitHub-only datasets as
read-only public datasets with their records and as-published badge, and re-imports one
whose results.json changed. GitHub is a MockTransport; skips without Postgres.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for p in (_ROOT, _HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import httpx  # noqa: E402

import fixtures  # noqa: E402
from paperlens import app as appmod, github_sync, presets, records  # noqa: E402


def _db_ok() -> bool:
    try:
        c = records.connect(); c.close(); return True
    except Exception:
        return False


def _b64(obj) -> str:
    return base64.b64encode(json.dumps(obj).encode()).decode()


def _repo(files: dict) -> httpx.Client:
    """A fake datasets repo: files = {"datasets/<slug>/metadata.json": (obj, sha), …}."""
    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if request.method == "GET" and p.endswith("/metalens-datasets"):
            return httpx.Response(200, json={"default_branch": "main"})
        if request.method == "GET" and p.endswith("/contents/datasets"):
            slugs = sorted({k.split("/")[1] for k in files})
            return httpx.Response(200, json=[{"type": "dir", "name": s} for s in slugs])
        if request.method == "GET" and "/contents/" in p:
            key = p.split("/contents/")[1]
            if key not in files:
                return httpx.Response(404, json={})
            obj, sha = files[key]
            if sha.startswith("big"):                                # over 1 MB: GitHub gives the sha and no content
                return httpx.Response(200, json={"sha": sha, "content": "", "encoding": "none"})
            return httpx.Response(200, json={"sha": sha, "content": _b64(obj), "encoding": "base64"})
        if request.method == "GET" and "/git/blobs/" in p:           # where a file over 1 MB is read from
            sha = p.rsplit("/", 1)[1]
            obj = next(o for o, s_ in files.values() if s_ == sha)
            return httpx.Response(200, json={"sha": sha, "content": _b64(obj), "encoding": "base64"})
        return httpx.Response(500, json={"path": p})
    return httpx.Client(transport=httpx.MockTransport(handler))


def _material(slug: str, title: str, n_papers: int = 1, badge: str = "human_verified") -> tuple[dict, dict]:
    spec = presets.load_all()["masem-direct"]
    metadata = {"title": title, "slug": slug, "description": "from the repo", "schema_id": "masem-direct@x",
                "keywords": ["repo", "test"], "attribution": "anonymous", "citation": "Anonymous (2026). " + title,
                "readme": "## Hi", "recipe": {"model": "gemini-x", "prompt": None, "schema_id": "masem-direct@x"},
                "credibility": {"tier": badge, "n_records": 1, "audited": 1, "audited_pct": 100.0,
                                "agreement": 1.0, "agreement_ci": [0.2, 1.0], "label": "Human-verified · 100% agree"},
                "preset": {"schema_id": "masem-direct@x", "preset_id": "masem-direct", "spec": spec}}
    results = {"papers": [{"filename": f"p{i}.pdf", "model": "gemini-x", "result": json.loads(fixtures.MASEM_V2_JSON)}
                          for i in range(n_papers)]}
    return metadata, results


def test_sync_publishes_merged_and_imports_github_only_datasets() -> None:
    if not _db_ok():
        import pytest; pytest.skip("no Postgres")
    conn = records.connect(); records.init_db(conn)
    sess = f"sync-{uuid.uuid4().hex[:6]}"
    # a local dataset whose PR was merged (its slug is on main)
    local = records.create_dataset(conn, title="Local set", schema_id=None, session_id=sess)
    records.set_dataset_visibility(conn, local["id"], "public"); records.set_publish_status(conn, local["id"], "pending")
    gh_slug = f"github-only-{uuid.uuid4().hex[:6]}"
    lmeta, lres = _material(local["slug"], "Local set")
    gmeta, gres = _material(gh_slug, "GitHub only set", n_papers=2)
    files = {f"datasets/{local['slug']}/metadata.json": (lmeta, "m1"), f"datasets/{local['slug']}/results.json": (lres, "r1"),
             f"datasets/{gh_slug}/metadata.json": (gmeta, "m2"), f"datasets/{gh_slug}/results.json": (gres, "r2")}
    out = github_sync.sync(conn, client=_repo(files), gh_repo="o/metalens-datasets")
    assert out["published"] == 1 and out["imported"] == 1
    mine = records.get_dataset(conn, local["id"])
    assert mine["publish_status"] == "published" and mine["published_url"].endswith(f"/datasets/{local['slug']}")
    assert mine["citation"].endswith(mine["published_url"])
    imp = records.dataset_by_slug(conn, gh_slug)
    assert imp and imp["github_source"] and imp["visibility"] == "public" and imp["publish_status"] == "published"
    assert imp["keywords"] == ["repo", "test"] and imp["attribution"] == "anonymous" and imp["readme"] == "## Hi"
    n_docs = conn.execute("SELECT count(DISTINCT document_id) FROM record WHERE dataset_id = %s::uuid", (imp["id"],)).fetchone()[0]
    assert n_docs == 2                                              # both papers' records
    # catalogue: both listed; the imported one carries the as-published badge and the GitHub link
    pub = {d["id"]: d for d in records.public_datasets_with_badges(conn)}
    assert pub[local["id"]]["published_url"] == mine["published_url"]
    assert pub[imp["id"]]["credibility"]["tier"] == "human_verified" and pub[imp["id"]]["github_source"]
    # second run: nothing changes
    out = github_sync.sync(conn, client=_repo(files), gh_repo="o/metalens-datasets")
    assert out["unchanged"] == 2 and out["imported"] == 0 and out["published"] == 0
    # results.json changed on GitHub → the GitHub-only dataset is re-imported, no duplicates
    gmeta2, gres2 = _material(gh_slug, "GitHub only set", n_papers=1)
    files[f"datasets/{gh_slug}/results.json"] = (gres2, "r3")
    out = github_sync.sync(conn, client=_repo(files), gh_repo="o/metalens-datasets")
    assert out["reimported"] == 1
    n_docs = conn.execute("SELECT count(DISTINCT document_id) FROM record WHERE dataset_id = %s::uuid", (imp["id"],)).fetchone()[0]
    assert n_docs == 1 and records.dataset_by_slug(conn, gh_slug)["id"] == imp["id"]
    for d in (local["id"], imp["id"]):
        records.clear_dataset_documents(conn, d); records.delete_dataset(conn, d)
    conn.commit(); conn.close()


def test_texts_edited_on_github_reach_an_imported_dataset_without_a_second_import() -> None:
    """``metadata.json`` alone changed (a title, a sentence in the description, the citation, the
    badge): the imported dataset takes the new texts and keeps its papers as they are."""
    if not _db_ok():
        import pytest; pytest.skip("no Postgres")
    conn = records.connect(); records.init_db(conn)
    slug = f"texts-{uuid.uuid4().hex[:6]}"
    meta, res = _material(slug, "Working title", n_papers=2, badge="ai_only")
    files = {f"datasets/{slug}/metadata.json": (meta, "m1"), f"datasets/{slug}/results.json": (res, "r1")}
    assert github_sync.sync(conn, client=_repo(files), gh_repo="o/metalens-datasets")["imported"] == 1
    ds = records.dataset_by_slug(conn, slug)
    docs = lambda: sorted(str(r[0]) for r in conn.execute("SELECT DISTINCT document_id FROM record WHERE dataset_id = %s::uuid", (ds["id"],)).fetchall())
    before = docs()
    assert github_sync.sync(conn, client=_repo(files), gh_repo="o/metalens-datasets")["updated"] == 0     # nothing edited: nothing touched

    meta2 = {**meta, "title": "The title it should have", "description": "36 of 100 papers checked by two coders.", "readme": "## New",
             "keywords": ["one"], "citation": "A. Author (2026). The title it should have.",
             "credibility": {**meta["credibility"], "tier": "sample_verified", "label": "Sample-verified"}}
    files[f"datasets/{slug}/metadata.json"] = (meta2, "m2")
    out = github_sync.sync(conn, client=_repo(files), gh_repo="o/metalens-datasets")
    assert out["updated"] == 1 and out["reimported"] == 0 and out["imported"] == 0
    now = records.dataset_by_slug(conn, slug)
    assert now["id"] == ds["id"] and now["slug"] == slug                                    # the address stays
    assert now["title"] == "The title it should have" and now["description"] == "36 of 100 papers checked by two coders."
    assert now["readme"] == "## New" and now["keywords"] == ["one"] and now["citation"] == "A. Author (2026). The title it should have."
    assert docs() == before                                                                  # the same documents: no second import
    pub = {d["id"]: d for d in records.public_datasets_with_badges(conn)}
    assert pub[ds["id"]]["credibility"]["tier"] == "sample_verified"                          # the badge as published now
    out = github_sync.sync(conn, client=_repo(files), gh_repo="o/metalens-datasets")
    assert out["updated"] == 0                                                               # taken once
    records.clear_dataset_documents(conn, ds["id"]); records.delete_dataset(conn, ds["id"])
    conn.commit(); conn.close()


def test_pending_dataset_is_not_listed_until_merged() -> None:
    if not _db_ok():
        import pytest; pytest.skip("no Postgres")
    from fastapi.testclient import TestClient
    conn = records.connect(); records.init_db(conn)
    sess = f"pend-{uuid.uuid4().hex[:6]}"
    ds = records.create_dataset(conn, title="Pending set", schema_id=None, session_id=sess)
    records.set_dataset_visibility(conn, ds["id"], "public"); records.set_publish_status(conn, ds["id"], "pending"); conn.commit()
    c = TestClient(appmod.app)
    listed = {d["id"] for d in c.get("/api/datasets/public").json()["datasets"]}
    assert ds["id"] not in listed
    records.mark_published(conn, ds["id"], file_sha="r9", meta={})
    listed = {d["id"] for d in c.get("/api/datasets/public").json()["datasets"]}
    assert ds["id"] in listed
    assert c.post("/api/github/sync").status_code == 401             # sign in to trigger a sync
    records.delete_dataset(conn, ds["id"]); conn.commit(); conn.close()



def test_a_large_results_file_is_read_through_the_blob_api() -> None:
    """A results.json over 1 MB comes back from the contents API without its content; the sync
    reads it by its sha and imports the dataset all the same."""
    if not _db_ok():
        import pytest; pytest.skip("no Postgres")
    conn = records.connect(); records.init_db(conn)
    slug = f"github-big-{uuid.uuid4().hex[:6]}"
    meta, res = _material(slug, "A big set", n_papers=3)
    files = {f"datasets/{slug}/metadata.json": (meta, "m-big"), f"datasets/{slug}/results.json": (res, "big-r1")}
    out = github_sync.sync(conn, client=_repo(files), gh_repo="o/metalens-datasets")
    assert out["imported"] == 1
    imp = records.dataset_by_slug(conn, slug)
    assert imp["published_file_sha"] == "big-r1"
    assert conn.execute("SELECT count(DISTINCT document_id) FROM record WHERE dataset_id = %s::uuid", (imp["id"],)).fetchone()[0] == 3
    records.clear_dataset_documents(conn, imp["id"]); records.delete_dataset(conn, imp["id"])
    conn.close()


def test_only_one_sync_runs_at_a_time() -> None:
    """While one sync imports, a second one (the hourly job, the button) leaves at once without
    reading the repository: it would take the half-imported dataset for changed and import it again."""
    if not _db_ok():
        import pytest; pytest.skip("no Postgres")
    conn = records.connect(); records.init_db(conn)
    other = records.connect()
    other.execute("SELECT pg_advisory_lock(%s)", (github_sync._SYNC_LOCK,))        # noqa: SLF001 - a sync running elsewhere

    def never(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the repository was read while another sync held the lock")

    out = github_sync.sync(conn, client=httpx.Client(transport=httpx.MockTransport(never)), gh_repo="o/metalens-datasets")
    assert out["skipped"] and out["seen"] == 0
    other.execute("SELECT pg_advisory_unlock(%s)", (github_sync._SYNC_LOCK,))      # noqa: SLF001
    slug = f"github-after-{uuid.uuid4().hex[:6]}"
    meta, res = _material(slug, "After the lock")
    files = {f"datasets/{slug}/metadata.json": (meta, "m-a"), f"datasets/{slug}/results.json": (res, "r-a")}
    out = github_sync.sync(conn, client=_repo(files), gh_repo="o/metalens-datasets")
    assert out["imported"] == 1 and "skipped" not in out
    # the lock is given back at the end: the next sync runs
    assert github_sync.sync(conn, client=_repo(files), gh_repo="o/metalens-datasets")["unchanged"] >= 1
    imp = records.dataset_by_slug(conn, slug)
    records.clear_dataset_documents(conn, imp["id"]); records.delete_dataset(conn, imp["id"])
    other.close(); conn.close()


def test_storing_a_paper_takes_a_handful_of_statements_whatever_its_evidence() -> None:
    """A document's records, quotes and confidence rows go to the database in batches: the number
    of statements does not grow with the number of quotes (one round trip each on a far database)."""
    if not _db_ok():
        import pytest; pytest.skip("no Postgres")
    import psycopg
    from paperlens.ingest import ingest
    conn = records.connect(); records.init_db(conn)
    res = ingest(json.loads(fixtures.MASEM_V2_JSON))
    assert len(res.evidence) >= 3
    more = [type(res.evidence[0])(**{**res.evidence[0].__dict__, "ord": 1000 + i}) for i in range(400)]   # a paper with hundreds of quotes
    res.evidence.extend(more)
    seen = {"execute": [], "many": []}
    orig_e, orig_m = psycopg.Cursor.execute, psycopg.Cursor.executemany

    def execute(self, query, *a, **k):
        seen["execute"].append(" ".join(str(query).split())[:40])
        return orig_e(self, query, *a, **k)

    def executemany(self, query, params, *a, **k):
        params = list(params)
        seen["many"].append((" ".join(str(query).split())[:40], len(params)))
        return orig_m(self, query, params, *a, **k)

    psycopg.Cursor.execute, psycopg.Cursor.executemany = execute, executemany
    try:
        doc = records.persist(conn, res, schema_id=None, source_job_id="batch-test", filename="batch.pdf")
    finally:
        psycopg.Cursor.execute, psycopg.Cursor.executemany = orig_e, orig_m
    assert not [q for q in seen["execute"] if q.startswith(("INSERT INTO evidence_span", "INSERT INTO field_confidence", "INSERT INTO record"))]
    assert len(seen["execute"]) <= 12                                 # the paper, the document, the transaction: not a row each
    many = dict(seen["many"])
    assert many[next(q for q in many if q.startswith("INSERT INTO evidence_span"))] == len(res.evidence)
    assert conn.execute("SELECT count(*) FROM evidence_span WHERE document_id = %s", (doc,)).fetchone()[0] == len(res.evidence)
    assert conn.execute("SELECT count(*) FROM record WHERE document_id = %s", (doc,)).fetchone()[0] == len(res.records)
    assert conn.execute("SELECT count(*) FROM field_confidence WHERE document_id = %s", (doc,)).fetchone()[0] == len(res.confidence)
    back = records.load(conn, doc)                                    # what was stored reads back in order
    assert [(s.ord, s.field_path, s.snippet) for s in back.evidence] == [(s.ord, s.field_path, s.snippet) for s in sorted(res.evidence, key=lambda s: s.ord)]
    records.delete_document(conn, doc)
    conn.close()
