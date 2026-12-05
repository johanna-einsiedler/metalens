"""A paper of a public dataset in the review screen, for someone who neither owns nor codes it:
readable (the records and quotations the catalogue publishes anyway, cut to the public limit),
never with page images; with the PDF they bring themselves they get a copy of their own, with
the pages and every quotation located, read-only and outside the dataset.

Skips without Postgres.
"""
from __future__ import annotations

import json
import os
import sys
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for p in (_ROOT, _HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

from paperlens import app as appmod, quotes, records  # noqa: E402

LONG = ("Participants who worked from home on the assigned days completed more tasks per hour than those in the office, "
        "and the standardised mean difference was 0.42 with a confidence interval from 0.23 to 0.61, an effect that held "
        "across the three sites and for both junior and senior staff over the nine months of the experiment.")
SHORT = "Jones 2020 reports an effect of 0.13 in the second sample."


def _db_ok() -> bool:
    try:
        c = records.connect(); c.close(); return True
    except Exception:
        return False


def _pdf() -> bytes:
    import fitz
    doc = fitz.open(); page = doc.new_page()
    page.insert_textbox(fitz.Rect(60, 60, 540, 400), LONG + "\n\n" + SHORT, fontsize=10)
    return doc.tobytes()


def _result() -> dict:
    return {"paper_metadata": {"title": f"Remote work and productivity {uuid.uuid4().hex[:6]}", "doi": f"10.1/{uuid.uuid4().hex[:8]}", "year": 2022, "authors": ["Smith J"]},
            "metric": "SMD",
            "studies": {"_table": [{"id": "Smith 2018", "yi": 0.42, "vi": 0.05, "year": 2018, "n": 312, "design": "RCT", "notes": ""},
                                   {"id": "Jones 2020", "yi": 0.13, "vi": 0.02, "year": 2020, "n": 488, "design": "cohort", "notes": ""}]},
            "evidence": [{"snippet": LONG, "page": 1, "source": "p. 1", "field": "studies._table[0]"},
                         {"snippet": SHORT, "page": 1, "source": "p. 1", "field": "studies._table[1]"}]}


def _public_paper(c, conn, owner: dict) -> tuple[str, str]:
    """An owner's dataset with one paper imported with its PDF, made public: (dataset id, document id)."""
    ds = c.post("/api/datasets", json={"title": f"Public review {uuid.uuid4().hex[:6]}"}, headers=owner).json()
    made = c.post("/api/ingest-pdf", files={"pdf": ("paper.pdf", _pdf(), "application/pdf")},
                  data={"result": json.dumps(_result()), "dataset_id": ds["id"]}, headers=owner).json()
    assert made["n_pages"] == 1, made
    return ds["id"], made["document_id"]


def test_a_visitor_reads_a_public_datasets_paper_without_its_pages() -> None:
    if not _db_ok():
        import pytest; pytest.skip("no Postgres")
    from fastapi.testclient import TestClient
    conn = records.connect(); records.init_db(conn)
    c = TestClient(appmod.app)
    owner, visitor = {"X-Session-Id": "own-" + uuid.uuid4().hex[:8]}, {"X-Session-Id": "vis-" + uuid.uuid4().hex[:8]}
    ds, doc = _public_paper(c, conn, owner)
    # private: not theirs to read
    assert c.get(f"/api/documents/{doc}/view", headers=visitor).status_code == 404
    mine = c.get(f"/api/documents/{doc}/view", headers=owner).json()
    assert mine["pages"] and not mine.get("public_view") and mine["read_only"] is False
    assert any(e["snippet"] == LONG and e["rect"] for e in mine["evidence"])                 # the owner: the whole quotation, located

    records.set_dataset_visibility(conn, ds, "public"); conn.commit()
    v = c.get(f"/api/documents/{doc}/view", headers=visitor).json()
    assert v["public_view"]["dataset_id"] == ds and v["read_only"] is True
    assert v["pages"] == [] and v["highlights"] == [] and v["prompt"] is None and v["chain"] is None    # no page image, nothing of the reviewers'
    assert [r["id"] for r in v["records"]] == [r["id"] for r in mine["records"]]
    assert all(r["note"] is None and r["marks"] == [] and r["corrections"] == [] for r in v["records"])
    assert all(e["rect"] is None for e in v["evidence"])                                     # no boxes without pages
    long_ev = next(e for e in v["evidence"] if e["field_path"] == mine["evidence"][[e["snippet"] for e in mine["evidence"]].index(LONG)]["field_path"])
    assert len(long_ev["snippet"]) <= quotes.LIMIT and long_ev["truncated"] and "0.42" in long_ev["snippet"]   # cut to the public limit, around its value
    assert any(e["snippet"] == SHORT for e in v["evidence"])                                 # a short one is whole
    # the other routes of the document stay the owner's
    for path in ("locate?q=x", "text", "highlights", "raw"):
        assert c.get(f"/api/documents/{doc}/{path}", headers=visitor).status_code in (403, 404, 422)
    r = c.post(f"/api/documents/{doc}/set-field", json={"record_id": v["records"][0]["id"], "path": "metric", "value": "x"}, headers=visitor)
    assert r.status_code in (403, 404, 422)                                                  # and nothing is theirs to change
    rid = v["records"][0]["id"]
    r = c.post(f"/api/records/{rid}/verify", json={"status": "corrected", "patch": [{"field_path": "yi", "value": 9.9}]}, headers=visitor)
    assert r.status_code == 403                                                              # a value is the owner's to change
    assert c.delete(f"/api/records/{rid}", headers=visitor).status_code in (403, 404)
    assert c.delete(f"/api/documents/{doc}", headers=visitor).status_code in (403, 404)
    again = c.get(f"/api/documents/{doc}/view", headers=owner).json()
    assert [(r["id"], r["field_values"]) for r in again["records"]] == [(r["id"], r["field_values"]) for r in mine["records"]]
    records.clear_dataset_documents(conn, ds); records.delete_dataset(conn, ds); conn.close()


def test_with_their_own_pdf_a_visitor_gets_a_copy_with_pages_and_highlights(monkeypatch) -> None:
    if not _db_ok():
        import pytest; pytest.skip("no Postgres")
    from fastapi.testclient import TestClient
    monkeypatch.setattr(appmod.worker, "enqueue", lambda *a, **k: None)                      # the queue is down: the copy is made in the request
    conn = records.connect(); records.init_db(conn)
    c = TestClient(appmod.app)
    owner, visitor, other = ({"X-Session-Id": k + uuid.uuid4().hex[:8]} for k in ("own-", "vis-", "oth-"))
    ds, doc = _public_paper(c, conn, owner)
    up = lambda h, data=None, name="mine.pdf": c.post(f"/api/documents/{doc}/with-pdf", files={"pdf": (name, data or _pdf(), "application/pdf")}, headers=h)
    assert up(visitor).status_code == 404                                                    # a private dataset's paper: no
    records.set_dataset_visibility(conn, ds, "public"); conn.commit()
    assert up(visitor, data=b"not a pdf at all").status_code == 422
    n_before = conn.execute("SELECT count(DISTINCT document_id) FROM record WHERE dataset_id = %s::uuid", (ds,)).fetchone()[0]

    assert c.get(f"/api/documents/{doc}/view", headers=visitor).json()["public_view"]["own_copy"] is None
    made = up(visitor).json()
    assert made["queued"] is False and made["document_id"] != doc and made["n_pages"] == 1   # no queue in the tests: made at once
    copy = c.get(f"/api/documents/{made['document_id']}/view", headers=visitor).json()
    assert copy["read_only"] is True and copy["view_of"] == {"document_id": doc, "dataset_id": ds, "dataset_title": copy["view_of"]["dataset_title"]}
    assert len(copy["pages"]) == 1 and len(copy["records"]) == 2
    located = [e for e in copy["evidence"] if e["rect"]]
    assert len(located) == len(copy["evidence"]) == 2                                        # both quotations found in the PDF they brought
    assert all(len(e["snippet"]) <= quotes.LIMIT for e in copy["evidence"])                  # the copy holds what is public, no more
    # the copy is theirs alone and outside the dataset
    assert c.get(f"/api/documents/{made['document_id']}/view", headers=other).status_code == 404
    assert conn.execute("SELECT count(DISTINCT document_id) FROM record WHERE dataset_id = %s::uuid", (ds,)).fetchone()[0] == n_before
    assert conn.execute("SELECT count(*) FROM record WHERE document_id = %s::uuid AND dataset_id IS NOT NULL", (made["document_id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT source_job_id, session_id FROM extraction_document WHERE id = %s::uuid", (made["document_id"],)).fetchone() == ("view:" + doc, visitor["X-Session-Id"])
    # the paper's page offers them their copy again, and nobody else's
    assert c.get(f"/api/documents/{doc}/view", headers=visitor).json()["public_view"]["own_copy"] == made["document_id"]
    assert c.get(f"/api/documents/{doc}/view", headers=other).json()["public_view"]["own_copy"] is None
    # the owner's document is as it was
    mine = c.get(f"/api/documents/{doc}/view", headers=owner).json()
    assert mine["read_only"] is False and mine.get("view_of") is None and any(e["snippet"] == LONG for e in mine["evidence"])
    # the copy is theirs to delete (not the next visitor's); the dataset's paper stays
    assert c.delete(f"/api/documents/{made['document_id']}", headers=other).status_code in (403, 404)
    assert c.delete(f"/api/documents/{doc}", headers=visitor).status_code in (403, 404)
    assert c.delete(f"/api/documents/{made['document_id']}", headers=visitor).status_code == 200
    assert c.get(f"/api/documents/{made['document_id']}/view", headers=visitor).status_code == 404
    after = c.get(f"/api/documents/{doc}/view", headers=visitor).json()
    assert after["public_view"]["own_copy"] is None and len(after["records"]) == 2
    records.clear_dataset_documents(conn, ds); records.delete_dataset(conn, ds); conn.close()


def test_the_copy_is_made_on_the_worker_when_the_queue_is_up(monkeypatch) -> None:
    """Rendering a PDF is the expensive part: the request hands it to the worker and answers with
    the job; the job's copy carries the same mark as one made in the request."""
    if not _db_ok():
        import pytest; pytest.skip("no Postgres")
    import asyncio
    from fastapi.testclient import TestClient
    from paperlens import worker
    conn = records.connect(); records.init_db(conn)
    c = TestClient(appmod.app)
    owner, visitor = {"X-Session-Id": "own-" + uuid.uuid4().hex[:8]}, {"X-Session-Id": "vis-" + uuid.uuid4().hex[:8]}
    monkeypatch.setattr(appmod.worker, "enqueue", lambda *a, **k: None)
    ds, doc = _public_paper(c, conn, owner)
    records.set_dataset_visibility(conn, ds, "public"); conn.commit()
    sent = {}

    def enqueue(fn, *args, **kw):
        sent.update(fn=fn, args=args, kw={k: v for k, v in kw.items() if not k.startswith("_")})
        return "job-1"
    monkeypatch.setattr(appmod.worker, "enqueue", enqueue)
    out = c.post(f"/api/documents/{doc}/with-pdf", files={"pdf": ("mine.pdf", _pdf(), "application/pdf")}, headers=visitor).json()
    assert out["queued"] is True and out["job_id"] == "job-1"
    assert sent["fn"] == "ingest_pdf_job" and sent["kw"]["view_of"] == doc and sent["kw"]["session_id"] == visitor["X-Session-Id"]
    assert sent["kw"]["dataset_id"] is None                                                  # never into the dataset
    res = asyncio.run(worker.ingest_pdf_job({"job_id": "job-1"}, *sent["args"], **sent["kw"]))
    assert conn.execute("SELECT source_job_id FROM extraction_document WHERE id = %s::uuid", (res["document_id"],)).fetchone()[0] == "view:" + doc
    copy = c.get(f"/api/documents/{res['document_id']}/view", headers=visitor).json()
    assert copy["read_only"] is True and copy["view_of"]["document_id"] == doc and all(e["rect"] for e in copy["evidence"])
    records.delete_document(conn, res["document_id"])
    records.clear_dataset_documents(conn, ds); records.delete_dataset(conn, ds); conn.close()
