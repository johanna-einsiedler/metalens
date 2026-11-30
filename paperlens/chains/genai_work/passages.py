"""The passages behind the parts of a cited cell's mapping, added to documents the chain built
before the document builder wrote them (``document.cell_passages``) — from the run's stored pass
outputs, no model call: the document is rebuilt in memory (``document.assemble``, as the step
would), its cells are matched to the stored ones by what they are (exhibit, panel, row, column,
value, estimate, estimand), and each stored cell gets the evidence rows the rebuilt one carries for
its parts, located in the stored PDF. Nothing else is touched: the record, the paper block, the
codings and every other evidence row stay as they are. A cell that already has a passage of a
source keeps it (running twice adds nothing).
"""
from __future__ import annotations

import re
import uuid

from ... import chains, pdf_utils, storage
from . import document as D

CELLS = "paper_metadata.exhibit_cells"
_CELL_PATH = re.compile(r"^paper_metadata\.exhibit_cells\[(\d+)\]$")
_KEY = ("exhibit_id", "panel", "row_label", "column", "value_as_printed", "estimate_id", "estimand_id")


def _key(row: dict) -> tuple:
    return tuple(str(row.get(k)) if row.get(k) is not None else None for k in _KEY)


def match_cells(rebuilt: list[dict], stored: list[dict]) -> dict[int, int]:
    """{rebuilt index: stored index}: each rebuilt cell to the first stored cell not yet taken with
    the same exhibit, panel, row, column, value, estimate and estimand."""
    free: dict[tuple, list[int]] = {}
    for j, row in enumerate(stored or []):
        if isinstance(row, dict):
            free.setdefault(_key(row), []).append(j)
    out = {}
    for i, row in enumerate(rebuilt or []):
        js = free.get(_key(row))
        if js:
            out[i] = js.pop(0)
    return out


def _step(run: dict) -> dict | None:
    """The run's step that builds the documents with the chain's assemble compute."""
    for st in (run.get("workflow") or {}).get("steps") or []:
        if st.get("kind") == "compute" and st.get("fn") == "genai_work.assemble":
            return st
    return None


def missing(conn, run: dict, st: dict, document_id: str, pdf_sha256: str, *, store=None) -> dict:
    """What one document lacks: ``{rows: [{field_path, child_rid, source, snippet, page}],
    cells, matched, unmatched}`` — the rebuilt document's part passages on the stored cells that
    do not have a passage of that source yet."""
    from ... import passes
    store = store or storage.get_store()
    entry = chains.get(str(st.get("fn") or ""))
    ctx, _by_id = passes._compute_ctx(conn, run, st, pdf_sha256, entry, store=store)
    obj = entry["fn"](ctx)
    pm = conn.execute("SELECT paper_metadata_raw FROM extraction_document WHERE id = %s::uuid", (document_id,)).fetchone()
    stored = list(((pm[0] if pm else None) or {}).get("exhibit_cells") or [])
    rebuilt = list((obj.get("paper_metadata") or {}).get("exhibit_cells") or [])
    pairs = match_cells(rebuilt, stored)
    have = {(r[0], r[1]) for r in conn.execute(
        "SELECT child_rid, source FROM evidence_span WHERE document_id = %s::uuid AND field_path LIKE %s",
        (document_id, CELLS + "[%")).fetchall()}
    rows = []
    for ev in obj.get("evidence") or []:
        m = _CELL_PATH.match(str(ev.get("field") or ""))
        if not m or ev.get("source") not in D.PART_SOURCES:
            continue
        j = pairs.get(int(m.group(1)))
        if j is None:
            continue
        rid = (stored[j] or {}).get("_rid")
        if (rid, ev["source"]) in have:
            continue
        have.add((rid, ev["source"]))
        rows.append({"field_path": f"{CELLS}[{j}]", "child_rid": rid, "source": ev["source"], "snippet": ev.get("snippet"), "page": ev.get("page")})
    return {"rows": rows, "cells": len(stored), "matched": len(pairs), "unmatched": len(rebuilt) - len(pairs)}


def locate(rows: list[dict], pdf_bytes: bytes | None) -> None:
    """The rects of each row's passage in the PDF (and the page it was found on), in place."""
    if not rows or not pdf_bytes:
        return
    items = [{"field": r["field_path"], "snippet": r["snippet"], "page": r["page"], "source": r["source"]} for r in rows]
    _pages, highlights, _scanned = pdf_utils.pdf_to_pages_with_rects(pdf_bytes, items, render_pages=False)
    found = {(h["field"], h["snippet"]): h for h in highlights}
    for r in rows:
        h = found.get((r["field_path"], r["snippet"]))
        if h:
            r["rect"], r["page"] = h.get("rects"), h.get("page") or r["page"]


def add(conn, document_id: str, rows: list[dict]) -> int:
    """Insert the rows as the document's own paper-level evidence (after its last one)."""
    from psycopg.types.json import Json
    if not rows:
        return 0
    with conn.transaction():
        base = conn.execute("SELECT coalesce(max(ord), -1) FROM evidence_span WHERE document_id = %s::uuid AND placement = 'top'",
                            (document_id,)).fetchone()[0]
        for k, r in enumerate(rows, start=1):
            conn.execute(
                """INSERT INTO evidence_span (id, document_id, record_id, ord, placement, entry_index, field_path, snippet, page, source, rect, child_rid, row_rid)
                   VALUES (%s::uuid, %s::uuid, NULL, %s, 'top', NULL, %s, %s, %s, %s, %s, %s, NULL)""",
                (str(uuid.uuid4()), document_id, base + k, r["field_path"], r["snippet"], r["page"], r["source"],
                 Json(r["rect"]) if r.get("rect") else None, r["child_rid"]))
    return len(rows)


def backfill(conn, run_id: str, *, apply: bool = False, store=None, log=print) -> dict:
    """Every document of the run's assemble step: what it lacks, and with ``apply`` the rows
    added. Returns ``{documents, rows, unmatched}``."""
    from ... import workflows
    store = store or storage.get_store()
    run = workflows.get_run(conn, run_id)
    if run is None:
        raise LookupError(f"run {run_id} not found")
    st = _step(run)
    if st is None:
        raise LookupError(f"run {run_id} has no genai_work.assemble step")
    docs = conn.execute(
        """SELECT id::text, pdf_sha256, coalesce(filename, '') FROM extraction_document
           WHERE run_id = %s::uuid AND step_id = %s AND role = 'final' ORDER BY created_at""", (run_id, st["id"])).fetchall()
    conn.commit()
    total = {"documents": 0, "rows": 0, "unmatched": 0}
    for doc_id, sha, name in docs:
        try:
            got = missing(conn, run, st, doc_id, sha, store=store)
        except Exception as exc:  # noqa: BLE001 - one paper's stored outputs never stop the others
            conn.rollback()
            log(f"{doc_id} {name}: skipped ({type(exc).__name__}: {exc})")
            continue
        conn.commit()
        by_src: dict[str, int] = {}
        for r in got["rows"]:
            by_src[r["source"]] = by_src.get(r["source"], 0) + 1
        n = 0
        if apply and got["rows"]:
            key = storage.run_pdf_key(run_id, sha) if sha else None
            if not (key and store.exists(key)):
                key = storage.pdf_key(doc_id)
            locate(got["rows"], store.get(key) if store.exists(key) else None)
            n = add(conn, doc_id, got["rows"])
        total["documents"] += 1
        total["rows"] += n if apply else len(got["rows"])
        total["unmatched"] += got["unmatched"]
        log(f"{doc_id} {name}: {got['matched']}/{got['cells']} cells matched, {len(got['rows'])} passages "
            f"({', '.join(f'{s} {c}' for s, c in sorted(by_src.items())) or 'none missing'})" + (f", {n} added" if apply else ""))
    return total
