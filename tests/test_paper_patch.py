"""A cell of a paper-level table (the econ presets' table inventory) is saved on its own
(``patch`` on PATCH /api/documents/{id}/paper), set on the paper metadata as stored: two cell
saves that cross on the wire both land, in the document for its owner and in a coder's coding
for a coder; a row added or removed still sends the table whole, and keeps the id the page
gave the new row. Before, every cell save sent the whole table as the page knew it, so the cell
typed just before "＋ row" came back empty.

Skips the database parts without Postgres.
"""
from __future__ import annotations

import os
import sys
import threading
import uuid

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for p in (_ROOT, _HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

from test_coders import _account, _dataset_with_papers  # noqa: E402
from test_workflows import _skip  # noqa: E402

from paperlens import records  # noqa: E402

T = "table_inventory"


def test_a_paper_edit_sets_cells_on_what_is_stored_and_says_what_changed() -> None:
    raw = {T: [{"table_number": "Table 1", "page": "3", "_rid": "o0"}, {"table_number": "Table 2", "page": None, "_rid": "o1"}], "inventory_note": None}
    diff = records.paper_edit(raw, None, [{"field_path": f"{T}[1].page", "value": "7"}, {"field_path": "inventory_note", "value": "two tables"},
                                          {"field_path": f"{T}[0].page", "value": "3"}])               # unchanged: no diff line
    assert raw[T][1] == {"table_number": "Table 2", "page": "7", "_rid": "o1"} and raw[T][0]["page"] == "3" and raw["inventory_note"] == "two tables"
    assert diff == [{"field_path": f"paper_metadata.{T}[1].page", "original_value": None, "final_value": "7"},
                    {"field_path": "paper_metadata.inventory_note", "original_value": None, "final_value": "two tables"}]
    assert records.paper_fields_changed(diff) == [T, "inventory_note"]
    # a whole value and a cell in one edit: the table replaced (a row added, named by the page), then the cell set on it
    rows = raw[T] + [{"table_number": None, "page": None, "_rid": "nabcdef12"}]
    diff = records.paper_edit(raw, {T: rows}, [{"field_path": f"{T}[2].table_number", "value": "Table 3"}])
    assert [r["_rid"] for r in raw[T]] == ["o0", "o1", "nabcdef12"] and raw[T][2]["table_number"] == "Table 3"
    assert [d["field_path"] for d in diff] == [f"paper_metadata.{T}", f"paper_metadata.{T}[2].table_number"]
    assert "_rid" not in str(diff)                                                                     # what is logged carries no internal id
    assert records.paper_fields_changed(diff) == [T]
    with pytest.raises(ValueError):
        records.paper_edit(raw, None, [{"field_path": f"{T}[9].page", "value": "1"}])                  # a row the stored table does not have
    with pytest.raises(ValueError):
        records.paper_edit(raw, None, [{"value": 1}])
    assert len(raw[T]) == 3


def _inventory(client, doc: str) -> list[dict]:
    return client.get(f"/api/documents/{doc}/view").json()["paper_metadata"][T]


def test_two_cells_of_the_inventory_saved_at_once_both_land() -> None:
    _skip()
    conn = records.connect(); records.init_db(conn)
    owner, _oid, _ = _account("inv-owner")
    _ds, (doc,) = _dataset_with_papers(owner, n=1)
    start = _inventory(owner, doc)
    assert len(start) >= 2 and all(r.get("_rid") for r in start)
    url = f"/api/documents/{doc}/paper"
    # the page as it was: the WHOLE table with one cell set, built twice from the same copy — the second undoes the first
    a = [dict(r) for r in start]; a[0] = {**a[0], "page": "101"}
    b = [dict(r) for r in start]; b[1] = {**b[1], "table_title": "Renamed"}
    assert owner.patch(url, json={"fields": {T: a}}).status_code == 200 and owner.patch(url, json={"fields": {T: b}}).status_code == 200
    now = _inventory(owner, doc)
    assert now[1]["table_title"] == "Renamed" and now[0]["page"] == start[0]["page"]                  # the first cell is back to what it was
    # the page now: each save names its cell — in either order both land, and nothing else moves
    r2 = owner.patch(url, json={"patch": [{"field_path": f"{T}[1].page", "value": "202"}]})
    r1 = owner.patch(url, json={"patch": [{"field_path": f"{T}[0].page", "value": "101"}]})
    assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
    assert r1.json()["changed"] == [T]
    now = _inventory(owner, doc)
    assert (now[0]["page"], now[1]["page"], now[1]["table_title"]) == ("101", "202", "Renamed")
    assert [r["_rid"] for r in now] == [r["_rid"] for r in start] and now[0]["table_number"] == start[0]["table_number"]
    conn.rollback()
    ev = conn.execute("SELECT diff FROM verification_event WHERE document_id = %s::uuid AND record_id IS NULL ORDER BY created_at DESC LIMIT 1", (doc,)).fetchone()[0]
    assert ev == [{"field_path": f"paper_metadata.{T}[0].page", "original_value": start[0]["page"], "final_value": "101"}]
    # a scalar paper field travels the same way; a value set to what it is logs nothing
    assert owner.patch(url, json={"patch": [{"field_path": "inventory_note", "value": "checked"}]}).json()["paper_metadata"]["inventory_note"] == "checked"
    assert owner.patch(url, json={"patch": [{"field_path": "inventory_note", "value": "checked"}]}).json()["changed"] == []
    # a row added on the page carries the id the page gave it; a cell typed into it afterwards finds it
    rows = now + [{"table_number": None, "table_title": None, "page": None, "is_regression_table": None, "n_columns_estimated": None, "_rid": "n0a1b2c3d"}]
    assert owner.patch(url, json={"fields": {T: rows}}).status_code == 200
    assert owner.patch(url, json={"patch": [{"field_path": f"{T}[{len(rows) - 1}].table_number", "value": "Table 9"}]}).status_code == 200
    now = _inventory(owner, doc)
    assert now[-1]["_rid"] == "n0a1b2c3d" and now[-1]["table_number"] == "Table 9" and len(now) == len(start) + 1
    # refused: a row the stored table does not have, a field the preset does not declare, a patch without a path
    assert owner.patch(url, json={"patch": [{"field_path": f"{T}[99].page", "value": "1"}]}).status_code == 422
    assert owner.patch(url, json={"patch": [{"field_path": "bogus[0].x", "value": 1}]}).status_code == 422
    assert owner.patch(url, json={"patch": [{"value": 1}]}).status_code == 422
    assert _inventory(owner, doc) == now
    conn.close()


def test_a_coders_cells_land_in_their_coding_and_nowhere_else() -> None:
    _skip()
    conn = records.connect(); records.init_db(conn)
    owner, _oid, _ = _account("inv-owner")
    a, _aid, a_email = _account("inv-a")
    b, _bid, b_email = _account("inv-b")
    ds, (doc,) = _dataset_with_papers(owner, n=1)
    for email in (a_email, b_email):
        assert owner.post(f"/api/datasets/{ds}/coders", json={"email": email}).status_code == 200
    start = _inventory(owner, doc)
    url = f"/api/documents/{doc}/paper"
    # coder A adds a row, then fills two of its cells and corrects one above — the cell saves in the order they happen to arrive
    k = len(start)
    rows = start + [{"table_number": None, "table_title": None, "page": None, "is_regression_table": None, "n_columns_estimated": None, "_rid": "n11223344"}]
    assert a.patch(url, json={"fields": {T: rows}}).json()["coding"] is True
    for path, value in ((f"{T}[{k}].page", "44"), (f"{T}[0].table_title", "A's caption"), (f"{T}[{k}].table_number", "Table A1"), (f"{T}[{k}].is_regression_table", True)):
        r = a.patch(url, json={"patch": [{"field_path": path, "value": value}]})
        assert r.status_code == 200 and r.json()["coding"] is True, r.text
    mine = _inventory(a, doc)
    assert mine[k] == {"table_number": "Table A1", "table_title": None, "page": "44", "is_regression_table": True, "n_columns_estimated": None, "_rid": "n11223344"}
    assert mine[0]["table_title"] == "A's caption" and len(mine) == k + 1
    # B and the owner still see the paper as extracted
    assert _inventory(b, doc) == start and _inventory(owner, doc) == start
    conn.rollback()
    assert conn.execute("SELECT count(*) FROM verification_event WHERE document_id = %s::uuid AND record_id IS NULL", (doc,)).fetchone()[0] == 0
    ev = conn.execute("SELECT diff FROM coding_event WHERE document_id = %s::uuid AND record_id IS NULL ORDER BY created_at", (doc,)).fetchall()
    assert len(ev) == 5 and ev[1][0] == [{"field_path": f"paper_metadata.{T}[{k}].page", "original_value": None, "final_value": "44"}]
    # a cell of a row A's coding does not have is refused, and changes nothing
    assert a.patch(url, json={"patch": [{"field_path": f"{T}[{k + 5}].page", "value": "1"}]}).status_code == 422
    assert _inventory(a, doc) == mine
    conn.close()


def test_cells_saved_at_the_same_moment_all_land() -> None:
    """Two connections setting different cells of one table, twenty-five times each, from the same
    start: every write reads the metadata under the row's lock, so none is lost."""
    _skip()
    conn = records.connect(); records.init_db(conn)
    owner, _oid, _ = _account("inv-owner")
    _ds, (doc,) = _dataset_with_papers(owner, n=1)
    n, gate, errors = 25, threading.Barrier(2), []

    def edits(path, values):
        c = records.connect()
        try:
            gate.wait()
            for v in values:
                records.set_paper_metadata_fields(c, doc, None, patch=[{"field_path": path, "value": v}]); c.commit()
        except Exception as e:  # noqa: BLE001
            errors.append(f"{path}: {e!r}")
        finally:
            c.close()
    ts = [threading.Thread(target=edits, args=(f"{T}[0].page", [f"a{i}" for i in range(n)])),
          threading.Thread(target=edits, args=(f"{T}[1].page", [f"b{i}" for i in range(n)]))]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=60)
    assert errors == [], errors
    conn.rollback()
    pm = conn.execute("SELECT paper_metadata_raw FROM extraction_document WHERE id = %s::uuid", (doc,)).fetchone()[0]
    assert (pm[T][0]["page"], pm[T][1]["page"]) == (f"a{n - 1}", f"b{n - 1}")
    assert conn.execute("SELECT count(*) FROM verification_event WHERE document_id = %s::uuid AND record_id IS NULL", (doc,)).fetchone()[0] == 2 * n
    conn.close()
