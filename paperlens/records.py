"""Postgres persistence for the record spine (psycopg3).

``persist(conn, res)`` writes an ``IngestResult`` (paper + document + records +
evidence + confidence) and returns the document id. ``load(conn, doc_id)`` reads
it back into an ``IngestResult`` so ``reconstruct_publishable(load(...))`` equals
the original publishable form — the DB-level round-trip proof.

Hand-written SQL in the thin-function style of the archive's db.py. UUIDs are
minted here (uuid4); no DB extension required.
"""
from __future__ import annotations

import logging
import math
import os
import random
import re
import time
import sys
import copy
import threading
import uuid
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.types.json import Json

from . import contract
from . import quotes
from .ingest import EvidenceSpan, FieldConfidence, IngestResult, Record

_log = logging.getLogger("paperlens")

_SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "schema.sql")


def dsn() -> str:
    return os.environ.get("PAPERLENS_DATABASE_URL", "dbname=paperlens")


# ── request connection pool ───────────────────────────────────────────────────
# Opening a connection to a managed Postgres is TCP + TLS + auth — several network round
# trips, close to a second in production — and the web process used to pay that on EVERY
# request. The pool keeps a few connections open and lends one per request (``pooled``).
# Only the web path uses it: the worker, the scripts and the tests keep ``connect()``.
#
#   PAPERLENS_DB_POOL_MAX   most connections the pool holds (default 10; 0 = no pool,
#                           every request connects as before)
#   PAPERLENS_DB_POOL_MIN   connections kept open while idle (default 2)
_POOL_WAIT_S = 2.0          # how long a request waits for a pooled connection before going direct
_pool = None
_pool_dsn: str | None = None
_pool_lock = threading.Lock()
_pool_fallbacks = 0         # requests that went direct because the pool was busy or unreachable


def _pool_size() -> tuple[int, int]:
    def _int(name: str, default: int) -> int:
        try:
            return max(0, int(os.environ.get(name, default)))
        except ValueError:
            return default
    max_size = _int("PAPERLENS_DB_POOL_MAX", 10)
    return min(_int("PAPERLENS_DB_POOL_MIN", 2), max_size), max_size


def open_pool():
    """The pool for the current DSN, created on first use (None when pooling is off or
    ``psycopg_pool`` is missing). A changed DSN — tests, the local launcher — replaces it."""
    global _pool, _pool_dsn
    target = dsn()
    if _pool is not None and _pool_dsn == target:
        return _pool
    with _pool_lock:
        if _pool is not None and _pool_dsn == target:
            return _pool
        min_size, max_size = _pool_size()
        if _pool is not None:
            _pool.close()
            _pool = None
        if max_size <= 0:
            return None
        try:
            from psycopg_pool import ConnectionPool
        except ImportError:
            return None
        # check= pings a connection as it is lent, so one the server dropped while idle
        # (a managed Postgres does that) is replaced instead of failing the request.
        # prepare_threshold=None: a pooled connection lives across many requests, so psycopg
        # would start preparing the busiest queries on the server — and a transaction-mode
        # pooler in front of the database (PgBouncer, Supavisor, a Neon "-pooler" host) does
        # not keep those, which fails requests with "prepared statement does not exist".
        _pool = ConnectionPool(target, kwargs={"autocommit": True, "prepare_threshold": None},
                               min_size=min_size, max_size=max_size,
                               check=ConnectionPool.check_connection,
                               open=True, name="paperlens-web")
        _pool_dsn = target
        return _pool


def close_pool() -> None:
    global _pool, _pool_dsn, _pool_fallbacks
    with _pool_lock:
        if _pool is not None:
            _pool.close()
        _pool, _pool_dsn = None, None
        _pool_fallbacks = 0


def warm_pool(timeout: float = 10.0) -> None:
    """Block until the pool holds its ``min_size`` connections, so the first visitor does not
    pay for them and a database the process cannot reach is reported at boot rather than on
    the first request. Raises what the pool raised (PoolTimeout, an auth error)."""
    p = open_pool()
    if p is not None:
        p.wait(timeout=timeout)


def pool_stats() -> dict | None:
    """What the pool is doing, for the health endpoint: ``psycopg_pool``'s own counters —
    ``pool_size`` / ``pool_available`` (connections held / idle), ``requests_num`` / ``requests_queued``
    / ``requests_wait_ms`` (requests served / that had to wait / their total wait),
    ``requests_errors`` (requests the pool failed) — plus ``fallbacks``, how many requests went direct
    because the pool was busy longer than the wait or unreachable, and the configured sizes. A rising
    ``requests_queued`` or ``fallbacks`` says the pool is too small for the traffic. ``None`` when
    pooling is off."""
    p = open_pool()
    if p is None:
        return None
    min_size, max_size = _pool_size()
    return {**p.get_stats(), "min_size": min_size, "max_size": max_size, "fallbacks": _pool_fallbacks,
            "wait_s": _POOL_WAIT_S}


@contextmanager
def pooled() -> Iterator[psycopg.Connection]:
    """A connection for one request: borrowed from the pool and handed back afterwards
    (the pool rolls back anything left open and discards a broken connection). When the
    pool is off, exhausted or cannot reach the database in time, the request falls back to
    its own connection — the old behaviour — so a busy pool slows a request, never fails it."""
    global _pool_fallbacks
    p = open_pool()
    conn = None
    if p is not None:
        try:
            conn = p.getconn(timeout=_POOL_WAIT_S)
        except Exception as exc:  # noqa: BLE001 - PoolTimeout / PoolClosed → connect directly
            conn = None
            _pool_fallbacks += 1
            _log.warning("db pool: %s after %.1fs, request connects directly (fallback #%d)",
                         type(exc).__name__, _POOL_WAIT_S, _pool_fallbacks)
    if conn is None:
        conn = connect()
        try:
            yield conn
        finally:
            conn.close()
        return
    try:
        yield conn
    finally:
        try:
            p.putconn(conn)
        except Exception:  # noqa: BLE001 - the pool was closed or replaced meanwhile
            conn.close()


def connect() -> psycopg.Connection:
    # Autocommit + explicit `with conn.transaction()` for writes. This avoids the
    # footgun where an earlier SELECT (e.g. the principal dependency resolving a
    # session) opens a read transaction, causing a later `with conn.transaction()`
    # to nest as a savepoint that's rolled back when the connection closes. In
    # autocommit mode, reads commit individually and transaction() issues a real
    # BEGIN/COMMIT around each write block.
    return psycopg.connect(dsn(), autocommit=True)


# The schema run is retried on a lock conflict. schema.sql is a hundred-odd idempotent
# DDL statements executed as one transaction; every ALTER TABLE in it takes an ACCESS
# EXCLUSIVE lock, even when it changes nothing. Run against a live database (the deploy's
# release command, the app's own startup) that queues behind requests holding locks on the
# same tables in another order, and Postgres resolves the cycle by killing one side —
# "deadlock detected" — or the run waits on a long request for as long as it lasts. The
# whole transaction rolls back, nothing is half-applied, so trying again is safe: each
# attempt waits at most ``lock_timeout`` for any one lock, then backs off and retries.
INIT_DB_ATTEMPTS = 6
INIT_DB_LOCK_TIMEOUT = "5s"
_RETRY_ON = (psycopg.errors.DeadlockDetected, psycopg.errors.LockNotAvailable)


def init_db(conn: psycopg.Connection, *, attempts: int = INIT_DB_ATTEMPTS,
            lock_timeout: str = INIT_DB_LOCK_TIMEOUT) -> int:
    """Apply schema.sql (idempotent). Returns the number of attempts it took; raises the
    last lock error once ``attempts`` are used up."""
    with open(_SCHEMA_PATH, "r", encoding="utf-8") as fh:
        schema = fh.read()
    for attempt in range(1, attempts + 1):
        try:
            with conn.transaction():
                conn.execute(f"SET LOCAL lock_timeout = '{lock_timeout}'")
                conn.execute(schema)
            conn.commit()
            return attempt
        except _RETRY_ON as exc:
            if attempt >= attempts:
                raise
            pause = min(8.0, 0.5 * 2 ** (attempt - 1)) * (1 + random.random() / 2)
            _log.warning("init_db: %s on attempt %d/%d, retrying in %.1fs",
                         type(exc).__name__, attempt, attempts, pause)
            time.sleep(pause)
    raise AssertionError("unreachable")   # pragma: no cover


def _new_id() -> str:
    return str(uuid.uuid4())


def _is_uuid(value: str | None) -> bool:
    """True iff ``value`` is a well-formed uuid. Path ids reach the DB as ``%s::uuid``,
    where a malformed one (a stale/undefined id from the browser) raises and surfaces as
    a 500 — callers use this to answer "not found" instead."""
    try:
        uuid.UUID(str(value))
        return True
    except (TypeError, ValueError, AttributeError):
        return False


# ── write ─────────────────────────────────────────────────────────────────────

def upsert_paper(conn: psycopg.Connection, res: IngestResult) -> str:
    """Insert or DOI-dedupe the universal paper record. Returns paper id."""
    t = res.paper_typed
    doi = t.get("doi")
    raw = res.paper_metadata_raw
    if doi:
        row = conn.execute(
            """
            INSERT INTO paper (id, doi, title, authors, year, journal, raw_metadata)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (doi) DO UPDATE SET
                title        = COALESCE(paper.title, EXCLUDED.title),
                authors      = COALESCE(paper.authors, EXCLUDED.authors),
                year         = COALESCE(paper.year, EXCLUDED.year),
                journal      = COALESCE(paper.journal, EXCLUDED.journal),
                raw_metadata = COALESCE(paper.raw_metadata, EXCLUDED.raw_metadata)
            RETURNING id
            """,
            (_new_id(), doi, t.get("title"),
             Json(t["authors"]) if t.get("authors") is not None else None,
             t.get("year"), t.get("journal"),
             Json(raw) if raw is not None else None),
        ).fetchone()
        return str(row[0])
    # No DOI -> cannot dedupe yet (fuzzy-match deferred); always a fresh paper.
    pid = _new_id()
    conn.execute(
        """INSERT INTO paper (id, doi, title, authors, year, journal, raw_metadata)
           VALUES (%s, NULL, %s, %s, %s, %s, %s)""",
        (pid, t.get("title"),
         Json(t["authors"]) if t.get("authors") is not None else None,
         t.get("year"), t.get("journal"),
         Json(raw) if raw is not None else None),
    )
    return pid


def upsert_schema(conn: psycopg.Connection, schema_id: str,
                  field_defs: dict | None = None) -> None:
    """Ensure a schema row exists (plan §3: presets emit schema rows on ingest).

    Resolves ``field_defs`` from the preset's view-grammar via
    presets.emit_schema_row() when not supplied. Schemas are immutable once
    referenced, so ON CONFLICT never overwrites an existing row's field_defs;
    a preset change mints a new "<preset>@<version>" id instead.
    """
    from . import presets
    preset_id, _, schema_version = schema_id.partition("@")
    if field_defs is None:
        # pass conn so a DB-backed personal preset resolves its grammar here too
        field_defs = presets.emit_schema_row(preset_id, conn=conn)
    if isinstance(field_defs, dict) and field_defs.get("format") == 2:
        # the row is addressed by the id the caller chose; never let the stored copy claim another
        field_defs = {**field_defs, "schema_id": schema_id}
    source = "preset" if field_defs is not None else "auto"
    # Immutable for EVERY source: a schema row is what already-extracted (and maybe
    # published) records were verified against. Editing a preset mints a new,
    # content-addressed id instead of rewriting the grammar under old documents.
    conn.execute(
        """INSERT INTO schema (id, preset_id, schema_version, field_defs, source)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING""",
        (schema_id, preset_id or None, schema_version or None,
         Json(field_defs) if field_defs is not None else None, source),
    )


def persist(conn: psycopg.Connection, res: IngestResult, *,
            schema_id: str | None = None, source_job_id: str | None = None,
            session_id: str | None = None, owner_user_id: str | None = None,
            extraction: dict | None = None, filename: str | None = None,
            pdf_sha256: str | None = None, prompt_sha256: str | None = None,
            params: dict | None = None, issues: list | None = None,
            prompt: str | None = None, run_id: str | None = None,
            step_id: str | None = None, role: str = "final", group_id: str | None = None,
            pass_index: int | None = None, chain: dict | None = None, record_chain: dict | None = None) -> str:
    """Persist a full ingest result in one transaction. Returns document id.
    ``prompt_sha256`` / ``params`` record exactly what the extraction ran with; ``prompt`` is
    that text itself, so an export can carry it (None for imports). ``run_id`` / ``step_id``
    name the workflow run and step that produced the document, when one did. A pipeline's
    documents carry ``role`` (``run`` | ``final``), their shared ``group_id`` and the run's
    ``pass_index``; ``chain`` is the final's provenance of every call and ``record_chain``
    maps entry_index → what the engine knows about that entry."""
    with conn.transaction():
        if schema_id:
            upsert_schema(conn, schema_id)
        paper_id = upsert_paper(conn, res)

        doc_id = _new_id()
        conn.execute(
            """INSERT INTO extraction_document
                 (id, paper_id, schema_id, source_job_id, core_key, core_shape,
                  had_top_evidence, top_extras, paper_metadata_raw, owner_user_id,
                  session_id, filename, pdf_sha256, prompt_sha256, params, issues, prompt, run_id, step_id,
                  role, group_id, pass_index, chain)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::uuid, %s, %s, %s, %s, %s, %s, %s, %s::uuid, %s,
                       %s, %s::uuid, %s, %s)""",
            (doc_id, paper_id, schema_id, source_job_id, res.core_key, res.core_shape,
             res.had_top_evidence, Json(res.top_extras),
             Json(res.paper_metadata_raw) if res.paper_metadata_raw is not None else None,
             owner_user_id, session_id, filename, pdf_sha256, prompt_sha256,
             Json(params) if params is not None else None,
             Json(issues) if issues is not None else None, prompt,
             run_id if _is_uuid(run_id or "") else None, step_id,
             role or "final", group_id, pass_index, Json(chain) if chain is not None else None),
        )

        # records, keeping entry_index -> record_id. The rows of a document go to the server in
        # batches (executemany: one round trip for a batch, not one per row): a paper with a
        # thousand quotes costs a handful of round trips, which is what counts when the database
        # is not next to the app.
        rec_ids: dict[int, str] = {}
        rec_rows = []
        for r in res.records:
            rid = _new_id()
            rec_ids[r.entry_index] = rid
            rc = (record_chain or {}).get(r.entry_index)
            rec_rows.append((rid, doc_id, paper_id, schema_id, r.entry_index, Json(r.field_values),
                             Json(extraction) if extraction is not None else None, session_id, owner_user_id,
                             Json(rc) if rc is not None else None))
        ev_rows = [(_new_id(), doc_id, rec_ids.get(s.entry_index) if s.entry_index is not None else None, s.ord, s.placement,
                    s.entry_index, s.field_path, s.snippet, s.page, s.source, s.child_rid, s.row_rid) for s in res.evidence]
        conf_rows = [(_new_id(), doc_id, rec_ids.get(c.entry_index) if c.entry_index is not None else None, c.placement,
                      c.entry_index, c.field_path, c.ord, c.block, c.level, c.notes) for c in res.confidence]
        with conn.cursor() as cur:
            if rec_rows:
                cur.executemany(
                    """INSERT INTO record
                         (id, document_id, paper_id, schema_id, entry_index, field_values,
                          extraction, session_id, owner_user_id, chain)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::uuid, %s)""", rec_rows)
            if ev_rows:
                cur.executemany(
                    """INSERT INTO evidence_span
                         (id, document_id, record_id, ord, placement, entry_index,
                          field_path, snippet, page, source, child_rid, row_rid)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", ev_rows)
            if conf_rows:
                cur.executemany(
                    """INSERT INTO field_confidence
                         (id, document_id, record_id, placement, entry_index, field_path, ord,
                          block, level, notes)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", conf_rows)

    return doc_id


# ── read ──────────────────────────────────────────────────────────────────────

def load(conn: psycopg.Connection, doc_id: str) -> IngestResult:
    """Reload a persisted document into an IngestResult (for round-trip)."""
    doc = conn.execute(
        """SELECT core_key, core_shape, had_top_evidence, top_extras, paper_metadata_raw
           FROM extraction_document WHERE id = %s""",
        (doc_id,),
    ).fetchone()
    if doc is None:
        raise KeyError(doc_id)
    core_key, core_shape, had_top_evidence, top_extras, paper_metadata_raw = doc

    rec_rows = conn.execute(
        "SELECT entry_index, field_values FROM record "
        "WHERE document_id = %s AND NOT screened_empty ORDER BY entry_index",
        (doc_id,),
    ).fetchall()
    records = [Record(entry_index=ei, field_values=fv) for ei, fv in rec_rows]

    ev_rows = conn.execute(
        """SELECT ord, placement, entry_index, field_path, snippet, page, source
           FROM evidence_span WHERE document_id = %s ORDER BY placement, ord""",
        (doc_id,),
    ).fetchall()
    evidence = [
        EvidenceSpan(ord=o, placement=pl, entry_index=ei, field_path=fp,
                     snippet=sn, page=pg, source=src)
        for (o, pl, ei, fp, sn, pg, src) in ev_rows
    ]

    cf_rows = conn.execute(
        """SELECT block, level, notes, placement, entry_index, field_path, ord
           FROM field_confidence WHERE document_id = %s ORDER BY ord""",
        (doc_id,),
    ).fetchall()
    confidence = [FieldConfidence(block=b, level=lv, notes=nt, placement=pl, entry_index=ei,
                                  field_path=fp, ord=o)
                  for (b, lv, nt, pl, ei, fp, o) in cf_rows]

    return IngestResult(
        core_key=core_key,
        core_shape=core_shape,
        records=records,
        evidence=evidence,
        confidence=confidence,
        paper_metadata_raw=paper_metadata_raw,
        paper_typed=_typed_from_raw(paper_metadata_raw),
        top_extras=top_extras or {},
        schema_version=(top_extras or {}).get("schema_version"),
        had_top_evidence=had_top_evidence,
    )


def _typed_from_raw(raw: Any) -> dict[str, Any]:
    # load() doesn't need a typed projection for reconstruct; keep it minimal.
    return {} if not isinstance(raw, dict) else {
        k: raw[k] for k in ("title", "doi", "year", "journal") if raw.get(k) is not None
    }


# ── enrichment writers (plan §3.5) ────────────────────────────────────────────

_JSONB_COLS = frozenset({"authors", "openalex_topics", "mesh", "sdg",
                         "supplementary_links", "code_links", "data_links", "funders"})
_DATE_COLS = frozenset({"publication_date"})
_SCALAR_COLS = frozenset({"title", "journal", "publisher", "work_type", "license",
                          "is_oa", "oa_status", "oa_pdf_url", "primary_topic", "openalex_id",
                          "year", "issn", "author_keywords", "jel_codes", "referenced_works"})
_ENRICH_COLS = _JSONB_COLS | _DATE_COLS | _SCALAR_COLS


def get_or_create_paper_by_doi(conn: psycopg.Connection, doi: str) -> str:
    row = conn.execute("SELECT id FROM paper WHERE doi = %s", (doi,)).fetchone()
    if row:
        return str(row[0])
    pid = _new_id()
    conn.execute("INSERT INTO paper (id, doi) VALUES (%s, %s)", (pid, doi))
    return pid


def update_paper_enrichment(conn: psycopg.Connection, paper_id: str,
                            fields: dict[str, Any],
                            provenance: list[tuple]) -> None:
    """Write enriched columns + one paper_field_provenance row per field."""
    with conn.transaction():
        sets, params = [], []
        for col, val in fields.items():
            if col not in _ENRICH_COLS:
                continue
            if col in _JSONB_COLS:
                sets.append(f"{col} = %s")
                params.append(Json(val))
            elif col in _DATE_COLS:
                sets.append(f"{col} = %s::date")
                params.append(val)
            else:
                sets.append(f"{col} = %s")
                params.append(val)
        sets.append("last_enriched_at = now()")
        conn.execute(f"UPDATE paper SET {', '.join(sets)} WHERE id = %s",
                     (*params, paper_id))
        for (field, source, method, confidence) in provenance:
            conn.execute(
                """INSERT INTO paper_field_provenance
                     (id, paper_id, field, source, method, confidence)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (_new_id(), paper_id, field, source, method, confidence),
            )


def attach_rects(conn: psycopg.Connection, document_id: str, highlights: list[dict]) -> int:
    """Set evidence_span.rect from computed highlights + CORRECT the span's page to where the
    snippet was actually found (the cited page may be a printed/journal number, not the PDF
    page — the highlighter resolves it). Matched by (field_path, snippet) when the highlight
    carries a field, else by (page, snippet) for recovered orphans. Returns spans updated.
    """
    if not highlights:
        return 0
    n = 0
    with conn.transaction():
        for h in highlights:
            field, page, snippet = h.get("field"), h.get("page"), h.get("snippet")
            if field is not None:
                cur = conn.execute(
                    """UPDATE evidence_span SET rect = %s, page = %s
                       WHERE document_id = %s AND field_path = %s AND snippet = %s""",
                    (Json(h.get("rects")), page, document_id, field, snippet),
                )
            else:                                  # recovered-orphan span (no field)
                cur = conn.execute(
                    """UPDATE evidence_span SET rect = %s
                       WHERE document_id = %s AND page = %s AND snippet = %s""",
                    (Json(h.get("rects")), document_id, page, snippet),
                )
            n += cur.rowcount
    return n


def refresh_schema_wording(conn: psycopg.Connection, schema_id: str, live_spec: dict) -> bool:
    """Bring a stored format-2 schema row's wording, version and display up to the live preset
    file's when the file has the SAME schema id (the contract is the id, so the data shape cannot
    change). True when the row was rewritten."""
    from . import preset_spec as ps
    row = get_schema(conn, schema_id)
    fd = (row or {}).get("field_defs")
    if not (isinstance(fd, dict) and fd.get("format") == 2 and isinstance(fd.get("spec"), dict)):
        return False
    merged = ps.refreshed_spec(fd["spec"], live_spec)
    if merged is None or ps.schema_id(merged) != schema_id:
        return False
    new_fd = {**ps.field_defs_for(merged), "schema_id": schema_id}
    if new_fd == fd:
        return False
    with conn.transaction():
        conn.execute("UPDATE schema SET field_defs = %s WHERE id = %s", (Json(new_fd), schema_id))
    return True


def refresh_stored_presets(conn: psycopg.Connection, presets_meta: dict | None = None) -> list[str]:
    """For every loaded preset file whose schema id names a stored row, refresh that row's
    wording and display from the file. Returns the ids of the rows rewritten. Best-effort: a
    broken row or file never takes a listing or a start-up down."""
    from . import presets, preset_spec as ps
    done: list[str] = []
    loaded = presets_meta if presets_meta is not None else presets.load_all()
    for item in loaded.values():
        if not isinstance(item, dict):
            continue
        # load_all() gives {id: normalised spec}; a caller may pass preset metas ({spec, schema_id, …}) instead
        spec = item.get("spec") if "schema_id" in item or "spec" in item else item
        if not isinstance(spec, dict) or item.get("legacy") or spec.get("format") != ps.FORMAT:
            continue
        try:
            sid = item.get("schema_id") or ps.schema_id(spec)
            if refresh_schema_wording(conn, sid, spec):
                done.append(sid)
        except Exception as exc:  # noqa: BLE001
            print(f"[presets] could not refresh schema row {spec.get('id')}: {exc}", file=sys.stderr, flush=True)
    return done


def get_schema(conn: psycopg.Connection, schema_id: str) -> dict | None:
    row = conn.execute(
        """SELECT id, preset_id, schema_version, field_defs, source
           FROM schema WHERE id = %s""",
        (schema_id,),
    ).fetchone()
    if row is None:
        return None
    return {"id": row[0], "preset_id": row[1], "schema_version": row[2],
            "field_defs": row[3], "source": row[4]}


def paper_with_provenance(conn: psycopg.Connection, doi: str) -> dict | None:
    """A paper row + its per-field provenance — the §3.5 provenance footer."""
    from .ingest import _normalize_doi
    p = conn.execute(
        """SELECT id, doi, title, journal, year, license, is_oa, oa_status, oa_pdf_url,
                  primary_topic, openalex_topics, jel_codes, author_keywords,
                  code_links, data_links, supplementary_links, last_enriched_at
           FROM paper WHERE doi = %s""",
        (_normalize_doi(doi),),
    ).fetchone()
    if p is None:
        return None
    cols = ["id", "doi", "title", "journal", "year", "license", "is_oa", "oa_status",
            "oa_pdf_url", "primary_topic", "openalex_topics", "jel_codes",
            "author_keywords", "code_links", "data_links", "supplementary_links",
            "last_enriched_at"]
    paper = {c: (str(v) if c == "id" else v) for c, v in zip(cols, p)}
    prov = conn.execute(
        "SELECT field, source, method, confidence FROM paper_field_provenance WHERE paper_id = %s",
        (p[0],),
    ).fetchall()
    paper["provenance"] = [
        {"field": f, "source": s, "method": me, "confidence": c} for (f, s, me, c) in prov
    ]
    return paper


# ── coverage / passport (plan §3.5) ───────────────────────────────────────────

def paper_coverage(conn: psycopg.Connection, doi: str) -> dict | None:
    """Search a paper by DOI -> universal metadata + how it has been processed."""
    from .ingest import _normalize_doi
    norm = _normalize_doi(doi)
    paper = conn.execute(
        """SELECT id, doi, title, year, journal, authors
           FROM paper WHERE doi = %s""",
        (norm,),
    ).fetchone()
    if paper is None:
        return None
    pid, pdoi, title, year, journal, authors = paper
    coverage = conn.execute(
        """SELECT r.schema_id, r.dataset_id, count(*) AS n_records,
                  count(*) FILTER (WHERE r.verification_status = 'verified') AS n_verified
           FROM record r JOIN extraction_document d ON d.id = r.document_id
           WHERE r.paper_id = %s AND d.role <> 'run'
           GROUP BY r.schema_id, r.dataset_id
           ORDER BY r.schema_id""",
        (pid,),
    ).fetchall()
    return {
        "paper": {"id": str(pid), "doi": pdoi, "title": title, "year": year,
                  "journal": journal, "authors": authors},
        "coverage": [
            {"schema_id": sid, "dataset_id": str(did) if did else None,
             "records": n, "verified": nv}
            for (sid, did, n, nv) in coverage
        ],
    }


def count_documents_for_session(conn: psycopg.Connection, session_id: str | None) -> int:
    """How many extraction documents this anonymous session already produced — the
    meter behind the logged-out free-trial cap in /api/extract."""
    if not session_id:
        return 0
    row = conn.execute(
        "SELECT count(*) FROM extraction_document WHERE session_id = %s AND owner_user_id IS NULL "
        "AND role <> 'run'",
        (session_id,)).fetchone()
    return int(row[0]) if row else 0


def list_documents(conn: psycopg.Connection, limit: int | None = 50, *,
                   owner_user_id: str | None = None, session_id: str | None = None,
                   dataset_id: str | None = None, as_coder: str | None = None) -> list[dict]:
    """Recent extraction documents with their paper title + record count (viewer index).

    Scoped to the principal: a document belongs to whoever owns the DOCUMENT or any
    of its records (the logged-in user, or the anonymous session that extracted it).
    Matching on the document's own owner — not only its records' — means a successful
    extraction that yielded ZERO records is still visible to (and deletable by) its
    owner, instead of becoming an invisible orphan. With no principal given (both
    None) it returns all documents — back-compat for tests/admin. ``dataset_id``
    further restricts to documents with records in that project. ``as_coder`` (a user id) lists
    the documents of the datasets that account codes too, with ITS verdicts counted (its coding,
    not the record's status) — the sidebar a coder works from. ``limit`` None: every one."""
    rows = conn.execute(
        """SELECT d.id, d.paper_id, d.schema_id, d.created_at, d.filename,
                  p.title, p.doi,
                  count(r.id) FILTER (WHERE NOT COALESCE(r.screened_empty, false)) AS n_records,
                  count(*) FILTER (WHERE (CASE WHEN %s::text IS NULL THEN r.verification_status ELSE coalesce(rc.verification_status, 'unverified') END) = 'verified'
                                     AND NOT COALESCE(r.screened_empty, false)) AS n_verified,
                  count(*) FILTER (WHERE (CASE WHEN %s::text IS NULL THEN r.verification_status ELSE coalesce(rc.verification_status, 'unverified') END) = 'flagged'
                                     AND NOT COALESCE(r.screened_empty, false)) AS n_flagged,
                  bool_or(COALESCE(r.screened_empty, false)) AS screened
           FROM extraction_document d
           LEFT JOIN paper p ON p.id = d.paper_id
           LEFT JOIN record r ON r.document_id = d.id
           LEFT JOIN record_coding rc ON rc.record_id = r.id AND %s::text IS NOT NULL AND rc.coder_user_id::text = %s::text
           WHERE d.role <> 'run'
           GROUP BY d.id, p.title, p.doi
           HAVING ((%s::text IS NULL AND %s::text IS NULL)
                   OR (%s::text IS NOT NULL
                       AND (d.owner_user_id::text = %s OR bool_or(r.owner_user_id::text = %s)))
                   OR (%s::text IS NOT NULL
                       AND ((d.session_id = %s AND d.owner_user_id IS NULL)
                            OR bool_or(r.session_id = %s AND r.owner_user_id IS NULL)))
                   OR (%s::text IS NOT NULL
                       AND bool_or(r.dataset_id IN (SELECT c.dataset_id FROM dataset_coder c WHERE c.user_id::text = %s::text
                                                    UNION SELECT (jsonb_array_elements_text(COALESCE(sr.outputs -> 'datasets', '[]'::jsonb)))::uuid
                                                      FROM workflow_assignment a JOIN workflow_step_run sr ON sr.id = a.step_run_id
                                                      JOIN workflow_run wr ON wr.id = a.run_id JOIN dataset_coder c2 ON c2.dataset_id = wr.dataset_id AND c2.user_id = a.coder_user_id
                                                      WHERE a.coder_user_id::text = %s::text AND wr.status NOT IN ('cancelled', 'failed', 'planned')))))
              AND (%s::text IS NULL OR bool_or(r.dataset_id::text = %s::text))
           ORDER BY d.created_at DESC
           LIMIT %s""",
        (as_coder, as_coder, as_coder, as_coder,
         owner_user_id, session_id,
         owner_user_id, owner_user_id, owner_user_id,
         session_id, session_id, session_id,
         as_coder, as_coder, as_coder,
         dataset_id, dataset_id, limit),
    ).fetchall()
    return [
        {"document_id": str(did), "paper_id": str(pid) if pid else None,
         "schema_id": sid, "created_at": ca.isoformat() if ca else None,
         "filename": fn, "title": title, "doi": doi,
         "n_records": n, "n_verified": nv, "n_flagged": nf, "screened": bool(sc)}
        for (did, pid, sid, ca, fn, title, doi, n, nv, nf, sc) in rows
    ]


def documents_for_paper(conn: psycopg.Connection, document_id: str, *,
                        owner_user_id: str | None = None, session_id: str | None = None) -> dict | None:
    """Every document of the SAME PAPER as ``document_id`` that the principal owns — the same PDF
    (``pdf_sha256``) or the same paper row (DOI / title) — one per preset it was run or imported
    under, with its review counts and the datasets its records sit in; plus the companion pairs
    among those datasets (``dataset.companion_dataset_id``), so a claims document and the tables
    document it is cross-checked against are known to belong together. Ownership is the
    ``list_documents`` rule (the document's owner, or any of its records'); documents of the paper
    the principal cannot see are only counted (``n_hidden``). None when the document is unknown."""
    if not _is_uuid(document_id):
        return None
    me = conn.execute("SELECT paper_id, pdf_sha256 FROM extraction_document WHERE id = %s::uuid", (document_id,)).fetchone()
    if me is None:
        return None
    paper_id, sha = (str(me[0]) if me[0] else None), me[1]
    same = "((%s::text IS NOT NULL AND d.pdf_sha256 = %s) OR (%s::text IS NOT NULL AND d.paper_id::text = %s))"
    same_args = (sha, sha, paper_id, paper_id)
    rows = conn.execute(
        f"""SELECT d.id, d.schema_id, d.created_at, d.filename, d.pdf_sha256,
                   count(r.id) FILTER (WHERE NOT COALESCE(r.screened_empty, false)) AS n_records,
                   count(*) FILTER (WHERE r.verification_status = 'verified' AND NOT COALESCE(r.screened_empty, false)) AS n_verified,
                   count(*) FILTER (WHERE r.verification_status = 'flagged' AND NOT COALESCE(r.screened_empty, false)) AS n_flagged,
                   array_remove(array_agg(DISTINCT r.dataset_id::text), NULL) AS datasets
            FROM extraction_document d
            LEFT JOIN record r ON r.document_id = d.id
            WHERE {same} AND d.role <> 'run'
            GROUP BY d.id
            HAVING ((%s::text IS NOT NULL AND (d.owner_user_id::text = %s OR bool_or(r.owner_user_id::text = %s)))
                    OR (%s::text IS NOT NULL AND ((d.session_id = %s AND d.owner_user_id IS NULL)
                                                  OR bool_or(r.session_id = %s AND r.owner_user_id IS NULL))))
            ORDER BY d.created_at""",
        (*same_args, owner_user_id, owner_user_id, owner_user_id, session_id, session_id, session_id),
    ).fetchall()
    total = conn.execute(f"SELECT count(*) FROM extraction_document d WHERE {same} AND d.role <> 'run'", same_args).fetchone()[0]
    ds_ids = sorted({x for (*_, dss) in rows for x in (dss or [])})
    dsets = {str(i): {"id": str(i), "title": t, "companion_dataset_id": c}
             for (i, t, c) in conn.execute("SELECT id::text, title, companion_dataset_id::text FROM dataset WHERE id::text = ANY(%s)", (ds_ids,)).fetchall()} if ds_ids else {}
    paper = conn.execute("SELECT title, doi FROM paper WHERE id = %s::uuid", (paper_id,)).fetchone() if paper_id else None
    docs = [{"document_id": str(did), "schema_id": sid, "preset_id": (sid or "").split("@")[0], "created_at": ca.isoformat() if ca else None,
             "filename": fn, "pdf_sha256": dsha, "n_records": n, "n_verified": nv, "n_flagged": nf, "mine": True,
             "datasets": [dsets[x] for x in (dss or []) if x in dsets]}
            for (did, sid, ca, fn, dsha, n, nv, nf, dss) in rows]
    pairs = [{"dataset_id": d["id"], "companion_dataset_id": d["companion_dataset_id"]}
             for d in dsets.values() if d["companion_dataset_id"] and d["companion_dataset_id"] in dsets]
    return {"document_id": document_id, "pdf_sha256": sha, "paper": {"id": paper_id, "title": paper[0] if paper else None, "doi": paper[1] if paper else None},
            "documents": docs, "companions": pairs, "n_hidden": max(0, int(total) - len(docs))}


def list_papers(conn: psycopg.Connection, *, owner_user_id: str | None = None,
                session_id: str | None = None, limit: int = 200) -> list[dict]:
    """The principal's distinct cached PDFs — one row per content hash — regardless of
    dataset membership: the "All my papers" library. A single PDF may have several
    extractions (one per preset/run) and belong to zero or more LIVE datasets; deleting a
    dataset detaches the paper but keeps it here (still re-extractable). ``document_id`` is
    a representative surviving extraction (newest) used to fetch the cached PDF and to
    re-extract without re-upload. Scoped to whoever owns any of the paper's documents or
    records (logged-in user or anonymous session)."""
    if owner_user_id is None and session_id is None:
        return []
    rows = conn.execute(
        """SELECT d.pdf_sha256,
                  (array_agg(p.title    ORDER BY d.created_at DESC) FILTER (WHERE p.title IS NOT NULL))[1]    AS title,
                  (array_agg(d.filename ORDER BY d.created_at DESC) FILTER (WHERE d.filename IS NOT NULL))[1] AS filename,
                  (array_agg(d.id::text ORDER BY d.created_at DESC))[1] AS document_id,
                  max(pd.n_pages)  AS n_pages,
                  min(d.created_at) AS created_at,
                  count(DISTINCT d.id) FILTER (WHERE r.id IS NOT NULL
                      AND NOT COALESCE(r.screened_empty, false)) AS n_extractions,
                  count(DISTINCT r.id) FILTER (WHERE NOT COALESCE(r.screened_empty, false)) AS n_records,
                  jsonb_agg(DISTINCT jsonb_build_object('id', ds.id::text, 'title', ds.title))
                      FILTER (WHERE ds.id IS NOT NULL) AS datasets
           FROM extraction_document d
           LEFT JOIN paper           p  ON p.id = d.paper_id
           LEFT JOIN parsed_document pd ON pd.pdf_sha256 = d.pdf_sha256
           LEFT JOIN record          r  ON r.document_id = d.id
           LEFT JOIN dataset         ds ON ds.id = r.dataset_id
           WHERE d.pdf_sha256 IS NOT NULL AND d.role <> 'run'
           GROUP BY d.pdf_sha256
           HAVING (%s::text IS NOT NULL AND bool_or(d.owner_user_id::text = %s OR r.owner_user_id::text = %s))
               OR (%s::text IS NOT NULL AND bool_or((d.session_id = %s AND d.owner_user_id IS NULL) OR (r.session_id = %s AND r.owner_user_id IS NULL)))
           ORDER BY max(d.created_at) DESC
           LIMIT %s""",
        (owner_user_id, owner_user_id, owner_user_id,
         session_id, session_id, session_id, limit),
    ).fetchall()
    return [
        {"pdf_sha256": sha, "title": title, "filename": fn, "document_id": did,
         "n_pages": npg, "created_at": ca.isoformat() if ca else None,
         "n_extractions": nx, "n_records": nrec, "datasets": dss or []}
        for (sha, title, fn, did, npg, ca, nx, nrec, dss) in rows
    ]


def delete_paper(conn: psycopg.Connection, pdf_sha256: str, *,
                 owner_user_id: str | None = None, session_id: str | None = None) -> int:
    """Remove a cached PDF from the library entirely: hard-delete every extraction_document
    the principal owns that shares this content hash (each cascades its records/evidence and
    deletes its stored PDF + page images via ``delete_document``). Returns the number of
    extractions removed. Owner-scoped so a shared content hash never lets one principal
    delete another's extraction."""
    if owner_user_id is None and session_id is None:
        return 0
    rows = conn.execute(
        """SELECT DISTINCT d.id::text FROM extraction_document d
           LEFT JOIN record r ON r.document_id = d.id
           WHERE d.pdf_sha256 = %s AND d.role <> 'run'
           GROUP BY d.id
           HAVING (%s::text IS NOT NULL AND bool_or(d.owner_user_id::text = %s OR r.owner_user_id::text = %s))
               OR (%s::text IS NOT NULL AND bool_or((d.session_id = %s AND d.owner_user_id IS NULL) OR (r.session_id = %s AND r.owner_user_id IS NULL)))""",
        (pdf_sha256, owner_user_id, owner_user_id, owner_user_id,
         session_id, session_id, session_id),
    ).fetchall()
    n = 0
    for (did,) in rows:
        n += delete_document(conn, did).get("deleted", 0)
    return n


def _findings_for(conn: psycopg.Connection, document_id: str) -> list[dict]:
    try:
        from . import checks
        return checks.for_document(conn, document_id)
    except Exception:  # noqa: BLE001 - the view never fails over a check
        return []


OWN_COPY = "view:"          # ``source_job_id`` of a reader's own copy of a public dataset's paper: "view:<the paper's document id>"


def own_copy_of(source_job_id) -> str | None:
    """The document a reader's own copy was made from, read from the copy's ``source_job_id``."""
    s = source_job_id if isinstance(source_job_id, str) else ""
    return s[len(OWN_COPY):] if s.startswith(OWN_COPY) and _is_uuid(s[len(OWN_COPY):]) else None


def document_view(conn: psycopg.Connection, document_id: str, *, store=None) -> dict | None:
    """Everything the viewer needs for one document: paper metadata, the resolved
    schema grammar, page-image urls, records, and evidence spans (with rects)."""
    from . import storage
    doc = conn.execute(
        "SELECT paper_id, schema_id, filename, paper_metadata_raw, core_key, core_shape, "
        "params, issues, prompt_sha256, prompt, role, group_id::text, pass_index, chain, source_job_id FROM extraction_document WHERE id = %s",
        (document_id,),
    ).fetchone()
    if doc is None:
        return None
    (paper_id, schema_id, filename, paper_metadata_raw, core_key, core_shape, params, issues, prompt_sha256, prompt,
     role, group_id, pass_index, chain_doc, source_job) = doc
    view_of = own_copy_of(source_job)
    role = role or "final"
    # a run of a pipeline owns no PDF or page images: it reads the group's final's
    pages_doc = pdf_document_id(conn, document_id) if role == "run" else document_id

    paper = None
    if paper_id:
        prow = conn.execute(
            "SELECT title, doi, year, journal, authors FROM paper WHERE id = %s",
            (paper_id,),
        ).fetchone()
        if prow:
            paper = {"title": prow[0], "doi": prow[1], "year": prow[2],
                     "journal": prow[3], "authors": prow[4]}

    field_defs = None
    if schema_id:
        srow = conn.execute("SELECT field_defs FROM schema WHERE id = %s", (schema_id,)).fetchone()
        field_defs = srow[0] if srow else None

    rec_rows = conn.execute(
        """SELECT id, entry_index, field_values, verification_status, extraction, screened_empty,
                  chain, dataset_id::text
           FROM record WHERE document_id = %s ORDER BY entry_index""",
        (document_id,),
    ).fetchall()
    # Per-record human corrections (value-changing verification diffs) for provenance in
    # the review UI + the JSON/CSV export — original→final, who, when.
    corrections_by_rec: dict[str, list[dict]] = {}
    rec_ids = [str(rid) for (rid, *_r) in rec_rows]
    if rec_ids:
        for (rid, diff, email, kind, created) in conn.execute(
            """SELECT e.record_id, e.diff, u.email, e.verifier_kind, e.created_at
               FROM verification_event e LEFT JOIN users u ON u.id = e.verifier_user_id
               WHERE e.record_id = ANY(%s::uuid[]) AND e.diff IS NOT NULL
               ORDER BY e.created_at""",
            (rec_ids,),
        ).fetchall():
            for d in (diff if isinstance(diff, list) else []):
                if not isinstance(d, dict) or d.get("original_value") == d.get("final_value"):
                    continue
                corrections_by_rec.setdefault(str(rid), []).append({
                    "field_path": d.get("field_path"),
                    "original_value": d.get("original_value"),
                    "final_value": d.get("final_value"),
                    "editor": email or kind, "at": created.isoformat() if created else None,
                })
    # the reviewer's latest note on each entry ("why I flagged this"), shown back on the card
    notes_by_rec: dict[str, dict] = {}
    if rec_ids:
        for (rid, status, notes, email, kind, created) in conn.execute(
            """SELECT DISTINCT ON (e.record_id) e.record_id, e.status, e.notes, u.email, e.verifier_kind, e.created_at
               FROM verification_event e LEFT JOIN users u ON u.id = e.verifier_user_id
               WHERE e.record_id = ANY(%s::uuid[]) AND coalesce(e.notes, '') <> ''
               ORDER BY e.record_id, e.created_at DESC""",
            (rec_ids,),
        ).fetchall():
            notes_by_rec[str(rid)] = {"text": notes, "status": status, "by": email or kind,
                                      "at": created.isoformat() if created else None}
    # the marks the latest verdict with marks points at ("see here"): the last list given wins,
    # so a verdict given with an empty list detaches them all
    marks_by_rec: dict[str, list] = {}
    if rec_ids:
        pointed = attached_mark_ids(conn, rec_ids)
        marks = _highlights_by_id(conn, [h for hs in pointed.values() for h in hs])
        for rid, hs in pointed.items():
            marks_by_rec[rid] = [marks[h] for h in hs if h in marks]
    conf = document_confidence(conn, document_id)
    records_out = [
        {"id": str(rid), "entry_index": ei, "field_values": fv,
         "verification_status": vs, "extraction": _ex, "screened_empty": bool(_se),
         "corrections": corrections_by_rec.get(str(rid), []), "note": notes_by_rec.get(str(rid)),
         "marks": marks_by_rec.get(str(rid), []),
         # {group: {level, notes}} for this entry, and {"<child>[j]": {group: …}} for its
         # sub-entries — the badges the review UI shows next to each group's fields
         "confidence": conf["by_record"].get(str(rid), {}),
         "child_confidence": conf["by_child"].get(str(rid), {}),
         # what a call chain knows about this entry: support, candidates, flags, trace
         "chain": _ch, "dataset_id": _ds}
        for (rid, ei, fv, vs, _ex, _se, _ch, _ds) in rec_rows
    ]
    n_pages = 0
    for row in rec_rows:
        ex = row[4]                                   # extraction column (not the trailing flag)
        if isinstance(ex, dict) and ex.get("n_pages"):
            n_pages = int(ex["n_pages"]); break
    if not n_pages:
        # Screened / deleted-to-empty docs carry a sentinel with no extraction metadata; without
        # this the page count would fall back to max(evidence page) and show just page 1 — but a
        # reviewer needs the WHOLE paper to confirm "no records". Use the authoritative parsed
        # page count (capped at the render limit — page images beyond it aren't stored).
        from . import pdf_utils
        prow = conn.execute(
            "SELECT pd.n_pages FROM extraction_document d "
            "JOIN parsed_document pd ON pd.pdf_sha256 = d.pdf_sha256 WHERE d.id = %s::uuid",
            (document_id,),
        ).fetchone()
        if prow and prow[0]:
            n_pages = min(int(prow[0]), pdf_utils.MAX_RENDER_PAGES)

    ev_rows = conn.execute(
        """SELECT record_id, entry_index, page, field_path, snippet, source, rect, child_rid, row_rid
           FROM evidence_span WHERE document_id = %s ORDER BY page, ord""",
        (document_id,),
    ).fetchall()
    # rows are addressed by id: the path handed to the client names where the row sits NOW
    fv_by_rec = {r["id"]: r["field_values"] for r in records_out}
    fv_by_entry = {r["entry_index"]: r["field_values"] for r in records_out}
    pm_rows = paper_metadata_raw if isinstance(paper_metadata_raw, dict) else {}       # a paper-level quote's rows live in the paper block
    evidence_out = [
        {"record_id": str(rid) if rid else None, "entry_index": ei, "page": pg,
         "field_path": contract.live_path(fp, crid, rrid, fv_by_rec.get(str(rid)) if rid else fv_by_entry.get(ei) if ei is not None else pm_rows),
         "snippet": sn, "source": src, "rect": rect}
        for (rid, ei, pg, fp, sn, src, rect, crid, rrid) in ev_rows
    ]
    if not n_pages and evidence_out:
        n_pages = max((e["page"] or 0) for e in evidence_out)

    store = store or storage.get_store()
    # a paper imported as JSON alone has page NUMBERS (from its citations) but no page images:
    # say so instead of handing the viewer thirteen broken pictures
    try:
        has_images = n_pages > 0 and bool(pages_doc) and store.exists(storage.page_image_key(pages_doc, 1))
    except Exception:  # noqa: BLE001 - a storage hiccup must not take the review screen down
        has_images = True
    pages = [{"page": i, "url": store.url(storage.page_image_key(pages_doc, i))}
             for i in range(1, n_pages + 1)] if has_images else []

    # The declaration the review UI renders from. A format-2 row carries it; a legacy row
    # (or a designer run with none) is upgraded from its old grammar + the data, at read
    # time, never written back.
    field_defs = _upgraded_field_defs(field_defs, core_key, core_shape, records_out,
                                      conn=conn, schema_id=schema_id)
    return {"document_id": document_id, "paper_id": str(paper_id) if paper_id else None,
            "schema_id": schema_id, "filename": filename, "paper": paper,
            "paper_metadata": paper_metadata_raw if isinstance(paper_metadata_raw, dict) else None,
            "field_defs": field_defs, "spec": (field_defs or {}).get("spec"),
            "params": params, "prompt_sha256": prompt_sha256, "prompt": prompt,   # what it was asked, verbatim
            "issues": issues or [],
            "findings": _findings_for(conn, document_id),   # what the dataset's workflow checks found on these records
            "pages": pages, "records": records_out,
            "evidence": evidence_out,
            "highlights": list_highlights(conn, document_id),   # the coder's own marks
            "paper_confidence": conf["paper"],          # paper-scope groups
            "document_confidence": conf["top"],         # legacy root-level blocks
            # call chains: a run is reviewed read-only through its final's PDF and pages
            "role": role, "group_id": group_id, "pass_index": pass_index, "chain": chain_doc,
            # a reader's own copy of a public dataset's paper (made with their PDF) is looked at, not edited
            "read_only": role == "run" or bool(view_of), "view_of": view_of, "pages_document_id": pages_doc}


def _upgraded_field_defs(field_defs: dict | None, core_key: str | None, core_shape: str | None,
                         records: list[dict], *, conn=None, schema_id: str | None = None) -> dict | None:
    """``field_defs`` with a ``spec`` in it, whatever generation the row is from. For a
    format-2 row, the live preset's ``display`` block is overlaid when its data contract
    still hashes the same (a tab relabel reaches old documents; a field change does not).
    A legacy row missing grammar its preset does carry (typed controls added after the row
    was minted) borrows it from the preset — the row itself is never rewritten."""
    from . import presets, presets_legacy, preset_spec   # lazy: records <-> presets cycle
    if isinstance(field_defs, dict) and field_defs.get("format") == 2 and field_defs.get("spec"):
        spec = field_defs["spec"]
        try:
            live = presets.get(spec.get("id"))
        except Exception:                      # a broken file must never take the viewer down
            live = None
        if live and not live.get("legacy") and preset_spec.content_hash(live["spec"]) == field_defs.get("hash"):
            spec = {**spec, "display": live["spec"].get("display", spec.get("display"))}
        out = {**field_defs, "spec": spec}
        if live and not live.get("legacy"):          # what the preset file is now, so a coder can tell an older contract
            out["live_schema_id"] = live.get("schema_id")
            out["live_label"] = live.get("label")
        return out
    if core_key is None and field_defs is None:
        return None
    if conn is not None and schema_id:
        pid = schema_id.partition("@")[0]
        try:
            live = presets.get(pid, conn) if pid else None
        except Exception:
            live = None
        if live:
            base = (presets_legacy.legacy_schema_row(live) if live.get("legacy")
                    else preset_spec.field_defs_for(live["spec"]))
            merged = dict(field_defs or {})
            for k in ("sub_views", "field_types", "render_hints", "title", "tagline", "mode"):
                if not merged.get(k) and base.get(k):
                    merged[k] = base[k]
            field_defs = merged
    return presets_legacy.upgrade_field_defs(field_defs, core_key or "records",
                                             core_shape or "list", records)


def schema_spec(conn: psycopg.Connection, schema_id: str) -> dict | None:
    """The spec a schema row implies — exact for format-2 rows, inferred (from the row's
    grammar and one of its documents) for legacy ones. None if the row is unknown."""
    row = conn.execute("SELECT field_defs, preset_id FROM schema WHERE id = %s", (schema_id,)).fetchone()
    if row is None:
        return None
    fd = row[0]
    doc = conn.execute(
        """SELECT d.id, d.core_key, d.core_shape FROM extraction_document d
           WHERE d.schema_id = %s ORDER BY d.created_at DESC LIMIT 1""", (schema_id,)).fetchone()
    recs = []
    core_key, core_shape = (doc[1], doc[2]) if doc else (None, None)
    if doc:
        recs = [{"field_values": fv} for (fv,) in conn.execute(
            "SELECT field_values FROM record WHERE document_id = %s ORDER BY entry_index LIMIT 50",
            (doc[0],)).fetchall()]
    up = _upgraded_field_defs(fd, core_key, core_shape, recs, conn=conn, schema_id=schema_id)
    return (up or {}).get("spec")


def document_confidence(conn: psycopg.Connection, document_id: str) -> dict:
    """Every confidence rating of a document, grouped by what it rates:
    ``by_record[record_id][group]``, ``by_child[record_id]["<child>[j]"][group]``,
    ``paper[group]`` and the legacy root blocks ``top[group]``. The declared per-entry
    block wins over a legacy per-sample one on the same group."""
    rows = conn.execute(
        """SELECT record_id, placement, field_path, block, level, notes
           FROM field_confidence WHERE document_id = %s ORDER BY ord""",
        (document_id,),
    ).fetchall()
    out: dict = {"by_record": {}, "by_child": {}, "paper": {}, "top": {}}
    for (rid, placement, field_path, block, level, notes) in rows:
        val = {"level": level, "notes": notes}
        rid = str(rid) if rid else None
        if placement == "paper":
            out["paper"][block] = val
        elif placement == "top":
            out["top"][block] = val
        elif placement in ("entry", "entry_legacy") and rid:
            bucket = out["by_record"].setdefault(rid, {})
            if placement == "entry" or block not in bucket:
                bucket[block] = val
        elif placement == "child" and rid and field_path:
            rel = field_path.split("].", 1)[1] if "]." in field_path else field_path
            out["by_child"].setdefault(rid, {}).setdefault(rel, {})[block] = val
    return out


# ── verification / credibility (Phase 3) ──────────────────────────────────────

# "corrected" logs a human value-edit for provenance/audit WITHOUT claiming the record was
# verified — editing a value is a correction, not an affirmation, so it must not inflate the
# verified count. It records an event + updates field_values but leaves verification_status.
_VALID_STATUS = ("verified", "flagged", "unverified", "corrected", "noted")


# ── the coder's marks ──────────────────────────────────────────────────────────

def _highlight_row(row) -> dict:
    hid, doc_id, page, text, rects, created, by, note = row
    return {"id": str(hid), "document_id": str(doc_id), "page": page, "text": text, "rects": rects,
            "created_at": created.isoformat() if created else None, "created_by": by, "note": note}


def add_highlight(conn: psycopg.Connection, document_id: str, *, page: int, text: str, rects: list,
                  created_by: str | None = None, note: str | None = None) -> dict:
    """Keep a sentence the coder marked on a page of the document."""
    hid = _new_id()
    with conn.transaction():
        conn.execute(
            """INSERT INTO coder_highlight (id, document_id, page, text, rects, created_by, note)
               VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s)""",
            (hid, document_id, int(page), text, Json(rects), created_by, note))
    return get_highlight(conn, hid)


def get_highlight(conn: psycopg.Connection, highlight_id: str) -> dict | None:
    if not _is_uuid(highlight_id):
        return None
    row = conn.execute(
        "SELECT id, document_id, page, text, rects, created_at, created_by, note FROM coder_highlight WHERE id = %s::uuid",
        (highlight_id,)).fetchone()
    return _highlight_row(row) if row else None


def list_highlights(conn: psycopg.Connection, document_id: str) -> list[dict]:
    if not _is_uuid(document_id):
        return []
    rows = conn.execute(
        """SELECT id, document_id, page, text, rects, created_at, created_by, note FROM coder_highlight
           WHERE document_id = %s::uuid ORDER BY page, created_at""", (document_id,)).fetchall()
    return [_highlight_row(r) for r in rows]


def delete_highlight(conn: psycopg.Connection, highlight_id: str) -> dict:
    if not _is_uuid(highlight_id):
        return {"deleted": 0}
    with conn.transaction():
        cur = conn.execute("DELETE FROM coder_highlight WHERE id = %s::uuid", (highlight_id,))
    return {"deleted": cur.rowcount}


def get_record(conn: psycopg.Connection, record_id: str) -> dict | None:
    if not _is_uuid(record_id):
        return None
    r = conn.execute(
        """SELECT id, document_id, paper_id, dataset_id, entry_index, schema_id,
                  field_values, verification_status FROM record WHERE id = %s::uuid""",
        (record_id,),
    ).fetchone()
    if r is None:
        return None
    return {"id": str(r[0]), "document_id": str(r[1]) if r[1] else None,
            "paper_id": str(r[2]) if r[2] else None,
            "dataset_id": str(r[3]) if r[3] else None, "entry_index": r[4],
            "schema_id": r[5], "field_values": r[6], "verification_status": r[7]}


def verify_record(conn: psycopg.Connection, record_id: str, *, status: str,
                  diff: list | None = None, notes: str | None = None,
                  verifier_user_id: str | None = None, verifier_kind: str = "maintainer",
                  field_values: dict | None = None, patch: list | None = None,
                  highlight_ids: list | None = None) -> dict:
    """Record a verification event + project it onto record.verification_status.

    Optionally apply a correction — the "editing values routes through the verification
    layer" rule. ``patch`` = [{field_path, value}] sets those cells on the record AS STORED
    (the row is locked for the write, so two edits that cross on the wire both land);
    ``field_values`` replaces the whole record, for structural edits (a row added or removed).
    ``highlight_ids`` are the coder's marks this verdict points at — "see here" on a flag; they
    must be marks on the record's own paper (ValueError otherwise), and the list is kept as
    given, so a later verdict with a shorter list detaches. One transaction.
    """
    if status not in _VALID_STATUS:
        raise ValueError(f"status must be one of {_VALID_STATUS}")
    if highlight_ids is not None:
        ids = [str(h) for h in highlight_ids]
        if not all(_is_uuid(h) for h in ids):
            raise ValueError("highlight_ids must be mark ids")
        if ids:
            n = conn.execute(
                """SELECT count(*) FROM coder_highlight h JOIN record r ON r.document_id = h.document_id
                   WHERE r.id = %s::uuid AND h.id::text = ANY(%s)""", (record_id, ids)).fetchone()[0]
            if n != len(set(ids)):
                raise ValueError("every mark must be on this entry's paper")
        highlight_ids = ids
    eid = _new_id()
    with conn.transaction():
        conn.execute(
            """INSERT INTO verification_event
                 (id, record_id, verifier_user_id, verifier_kind, status, diff, notes, highlight_ids)
               VALUES (%s::uuid, %s::uuid, %s::uuid, %s, %s, %s, %s, %s)""",
            (eid, record_id, verifier_user_id, verifier_kind, status,
             Json(diff) if diff is not None else None, notes,
             Json(highlight_ids) if highlight_ids is not None else None),
        )
        if status not in ("corrected", "noted"):   # an edit or a note records provenance but is
            # NOT a verification — the record's status stays whatever the reviewer last judged
            conn.execute("UPDATE record SET verification_status = %s WHERE id = %s::uuid",
                         (status, record_id))
        if field_values is not None:
            contract.ensure_row_ids(field_values)              # a row added by hand gets its permanent id here
            conn.execute("UPDATE record SET field_values = %s WHERE id = %s::uuid",
                         (Json(field_values), record_id))
        elif patch:
            # NO KEY UPDATE, not UPDATE: the event insert above already holds a KEY SHARE on the
            # record row (its foreign key), and so does a second edit's insert crossing on the
            # wire — FOR UPDATE conflicts with that share and the two edits deadlock; NO KEY UPDATE
            # serialises the writes among themselves and lets the inserts be
            row = conn.execute("SELECT field_values FROM record WHERE id = %s::uuid FOR NO KEY UPDATE",
                               (record_id,)).fetchone()
            if row is None:
                raise ValueError("Record not found.")
            fv = row[0] if isinstance(row[0], dict) else {}
            for p in patch:
                if not isinstance(p, dict) or not p.get("field_path"):
                    raise ValueError("a patch names a field_path and a value")
                contract.set_path(fv, p["field_path"], p.get("value"))
            contract.ensure_row_ids(fv)
            conn.execute("UPDATE record SET field_values = %s WHERE id = %s::uuid", (Json(fv), record_id))
    return {"id": eid, "record_id": record_id, "status": status,
            "verifier_kind": verifier_kind}


def record_events(conn: psycopg.Connection, record_id: str) -> list[dict]:
    """The record's change history (verification + corrections), newest first,
    with the editor's email when it was a logged-in user."""
    rows = conn.execute(
        """SELECT e.id, e.verifier_user_id, u.email, e.verifier_kind, e.status,
                  e.diff, e.notes, e.created_at, e.highlight_ids
           FROM verification_event e
           LEFT JOIN users u ON u.id = e.verifier_user_id
           WHERE e.record_id = %s::uuid ORDER BY e.created_at DESC""",
        (record_id,),
    ).fetchall()
    marks = _highlights_by_id(conn, [h for (*_r, hs) in rows for h in (hs if isinstance(hs, list) else [])])
    return [
        {"id": str(i), "verifier_user_id": str(u) if u else None, "verifier_email": em,
         "verifier_kind": k, "status": s, "diff": d, "notes": n,
         "created_at": c.isoformat() if c else None,
         "highlights": [marks[h] for h in (hs if isinstance(hs, list) else []) if h in marks]}
        for (i, u, em, k, s, d, n, c, hs) in rows
    ]


def attached_mark_ids(conn: psycopg.Connection, rec_ids: list) -> dict[str, list[str]]:
    """``{record_id: [highlight_id, …]}`` — the marks each record's latest verdict-with-marks points
    at ("see here"). The last list given wins, so a verdict given with an empty list detaches them
    all; a record no verdict pointed anything at is absent. Ids as stored, whether or not the
    mark still exists — callers resolve them with ``_highlights_by_id``."""
    rec_ids = [str(x) for x in rec_ids]
    if not rec_ids:
        return {}
    rows = conn.execute(
        """SELECT DISTINCT ON (e.record_id) e.record_id, e.highlight_ids
           FROM verification_event e
           WHERE e.record_id = ANY(%s::uuid[]) AND e.highlight_ids IS NOT NULL
           ORDER BY e.record_id, e.created_at DESC""",
        (rec_ids,),
    ).fetchall()
    return {str(rid): [str(h) for h in hs] for (rid, hs) in rows if isinstance(hs, list)}


def _highlights_by_id(conn: psycopg.Connection, ids: list) -> dict[str, dict]:
    """``{id: {id, page, text}}`` for the marks among ``ids`` that still exist (a removed mark
    simply drops out of the verdicts that pointed at it)."""
    ids = sorted({str(h) for h in ids if _is_uuid(str(h))})
    if not ids:
        return {}
    return {str(i): {"id": str(i), "page": p, "text": t} for (i, p, t) in conn.execute(
        "SELECT id, page, text FROM coder_highlight WHERE id::text = ANY(%s)", (ids,)).fetchall()}


def _diff_changes_value(diff: Any) -> bool:
    if not isinstance(diff, list):
        return False
    return any(isinstance(e, dict) and e.get("original_value") != e.get("final_value")
               for e in diff)


def _wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    """Wilson score interval for a proportion k/n (agreement rate CI)."""
    if n == 0:
        return None
    phat = k / n
    denom = 1 + z * z / n
    center = (phat + z * z / (2 * n)) / denom
    half = z * math.sqrt((phat * (1 - phat) + z * z / (4 * n)) / n) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def dataset_credibility(conn: psycopg.Connection, dataset_id: str) -> dict:
    """COMPUTED dataset badge (never hand-assigned): AI-only -> sample-verified
    (X% audited · Y% agree, Wilson CI) -> human-verified."""
    total = conn.execute(
        "SELECT count(*) FROM record WHERE dataset_id = %s::uuid AND NOT screened_empty",
        (dataset_id,),
    ).fetchone()[0]
    rows = conn.execute(
        """SELECT r.id::text, ve.status, ve.diff
           FROM record r JOIN verification_event ve ON ve.record_id = r.id
           WHERE r.dataset_id = %s::uuid AND NOT COALESCE(r.screened_empty, false)
           ORDER BY ve.created_at, ve.id""",
        (dataset_id,),
    ).fetchall()

    # A record is audited when a person left events on it — UNLESS their last verdict was
    # "unverified", which withdraws the audit: the record returns to the unreviewed pool and
    # the badge must not keep counting it (the events themselves stay, as history).
    by_record: dict[str, list] = {}
    last_verdict: dict[str, str] = {}
    for rid, status, diff in rows:                 # ordered: the latest verdict wins
        by_record.setdefault(rid, []).append((status, diff))
        if status in ("verified", "flagged", "unverified"):
            last_verdict[rid] = status
    # …and so is one a CODER gave a verdict on (paperlens/coders.py): the coders' verdicts and
    # value changes count exactly as the owner's — the catalogue SQL below keeps the same rule
    from . import coders as _coders
    cod = _coders.badge_counts(conn, dataset_id)
    owner_audited = {rid for rid in by_record if last_verdict.get(rid) != "unverified"}
    coder_audited = {rid for rid, c in cod.items() if c["audited"]}
    audited = len(owner_audited | coder_audited)

    agreed = 0
    for rid in owner_audited | coder_audited:
        evs = by_record.get(rid, [])
        disagreed = any(s == "flagged" for s, _ in evs) or \
            any(_diff_changes_value(d) for _, d in evs) or bool((cod.get(rid) or {}).get("disagreed"))
        if not disagreed:
            agreed += 1

    # a workflow's random draws and its deterministic checks say more than the audited share
    sample = checks_summary = None
    try:
        from . import checks as _checks
        from . import review_gate
        sample = review_gate.dataset_sample(conn, dataset_id)
        checks_summary = _checks.summary_for_dataset(conn, dataset_id)
    except Exception:  # noqa: BLE001, S110 - the badge never fails over the workflow tables
        pass
    return {"dataset_id": dataset_id, **_badge_from_counts(total, audited, agreed, sample=sample, checks=checks_summary), "agreed": agreed}


def _badge_from_counts(total: int, audited: int, agreed: int, *, sample: dict | None = None, checks: dict | None = None) -> dict:
    """The single source of badge truth — used by the per-dataset credibility call
    AND the batched public-datasets query, so the two can never drift. ``sample`` is the
    dataset's random-draw estimate (``review_gate.dataset_sample``), ``checks`` what its
    deterministic checks found; both refine the label, neither changes the tier."""
    if audited == 0:
        tier = "ai_only"
    elif total > 0 and audited >= total:
        tier = "human_verified"
    else:
        tier = "sample_verified"
    return {
        "tier": tier, "n_records": total, "audited": audited,
        "audited_pct": round(100 * audited / total, 1) if total else 0.0,
        "agreement": round(agreed / audited, 4) if audited else None,
        "agreement_ci": _wilson(agreed, audited),
        "label": _badge_label(tier, total, audited, agreed, sample=sample, checks=checks),
        "label_long": _badge_label_long(tier, total, audited, agreed, sample=sample, checks=checks),
        **({"sample": sample} if sample else {}), **({"checks": checks} if checks else {}),
    }


def _pct(k: int, n: int) -> int:
    return round(100 * k / n) if n else 0


def _badge_label(tier: str, total: int, audited: int, agreed: int, *, sample: dict | None = None, checks: dict | None = None) -> str:
    if tier == "ai_only":
        if checks and checks.get("findings"):
            return f"AI-only · {checks['findings']} check finding{'s' if checks['findings'] != 1 else ''}"
        return "AI-only · checks passed" if checks else "AI-only"
    agree = _pct(agreed, audited)
    if tier == "human_verified":
        # counts, not "N% agree": a low agreement here means people corrected the model's
        # values, which is the point of the review, and read as poor data on the catalogue
        changed = audited - agreed
        return f"Human-verified · {changed} of {audited} corrected" if changed else "Human-verified · none corrected"
    if sample and sample.get("checked"):
        if sample.get("pending"):
            return f"Sampled {sample['checked']} of {sample['drawn']} · {_pct(sample['checked'] - sample['disagreed'], sample['checked'])}% agree"
        return f"Sampled {sample['drawn']}/{sample['frame']} · {_pct(sample['checked'] - sample['disagreed'], sample['checked'])}% agree"
    return f"{_pct(audited, total)}% audited · {agree}% agree"


def _badge_label_long(tier: str, total: int, audited: int, agreed: int, *, sample: dict | None = None, checks: dict | None = None) -> str:
    """The sentence behind the chip: how the figures came about."""
    parts = []
    if sample and sample.get("drawn"):
        strat = sorted({f for st in sample.get("steps") or [] for f in (st.get("stratify") or [])})
        parts.append(f"{sample['drawn']} of {sample['frame']} records drawn at random{' (stratified by ' + ', '.join(strat) + ')' if strat else ''}, "
                     f"{sample['checked']} checked, {sample['disagreed']} disagreed"
                     + (f" → estimated error rate {100 * sample['error_rate']:.1f}% (95% CI {100 * sample['error_ci'][0]:.1f}–{100 * sample['error_ci'][1]:.1f}%) "
                        f"for the {sample['frame']} records of the sampled steps." if sample.get("checked") and sample.get("error_ci") else "."))
    if checks:
        sev = checks.get("by_severity") or {}
        parts.append(f"Deterministic checks: {checks.get('findings', 0)} finding{'s' if checks.get('findings', 0) != 1 else ''}"
                     + (f" ({', '.join(f'{n} {k}' for k, n in sorted(sev.items()))})" if sev else "") + ".")
    if tier == "ai_only":
        parts.append("No record was reviewed by a person.")
    elif tier == "human_verified":
        parts.append(f"Every record was reviewed by a person; {audited - agreed} of {audited} were corrected or flagged, "
                     f"the other {agreed} ({_pct(agreed, audited)}%) stand as the model extracted them.")
    else:
        parts.append(f"Overall {_pct(audited, total)}% of records audited · {_pct(agreed, audited)}% agree"
                     + ("" if sample and sample.get("drawn") else ", audited at the reviewer's choice, not a random sample") + ".")
    return " ".join(parts)


# ── views (Phase 4: the observatory is a saved view over records) ─────────────

def create_view(conn: psycopg.Connection, *, title: str, view_type: str = "aggregate",
                dataset_ids: list | None = None, query: dict | None = None,
                viz_config: dict | None = None, owner_user_id: str | None = None,
                session_id: str | None = None, visibility: str = "public",
                theme_id: str | None = None) -> dict:
    vid = _new_id()
    with conn.transaction():
        conn.execute(
            """INSERT INTO saved_view
                 (id, owner_user_id, session_id, title, view_type, dataset_ids,
                  query, viz_config, theme_id, visibility)
               VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s, %s::uuid, %s)""",
            (vid, owner_user_id, session_id, title, view_type,
             Json(dataset_ids or []), Json(query or {}), Json(viz_config or {}),
             theme_id, visibility),
        )
    return get_view(conn, vid)


def get_view(conn: psycopg.Connection, view_id: str) -> dict | None:
    r = conn.execute(
        """SELECT id, owner_user_id, session_id, title, view_type, dataset_ids,
                  query, viz_config, theme_id, visibility, created_at
           FROM saved_view WHERE id = %s::uuid""",
        (view_id,),
    ).fetchone()
    if r is None:
        return None
    return {"id": str(r[0]), "owner_user_id": str(r[1]) if r[1] else None,
            "session_id": r[2], "title": r[3], "view_type": r[4],
            "dataset_ids": r[5] or [], "query": r[6] or {}, "viz_config": r[7] or {},
            "theme_id": str(r[8]) if r[8] else None, "visibility": r[9],
            "created_at": r[10].isoformat() if r[10] else None}


def list_views(conn: psycopg.Connection, *, owner_user_id: str | None = None,
               session_id: str | None = None, limit: int = 50) -> list[dict]:
    rows = conn.execute(
        """SELECT id, title, view_type, dataset_ids, visibility, created_at, owner_user_id
           FROM saved_view
           WHERE visibility = 'public'
              OR (%s::text IS NOT NULL AND owner_user_id::text = %s::text)
              OR (%s::text IS NOT NULL AND session_id = %s::text AND owner_user_id IS NULL)
           ORDER BY created_at DESC LIMIT %s""",
        (owner_user_id, owner_user_id, session_id, session_id, limit),
    ).fetchall()
    return [{"id": str(i), "title": t, "view_type": vt, "dataset_ids": d or [],
             "visibility": v, "created_at": c.isoformat() if c else None,
             "owner_user_id": str(o) if o else None}
            for (i, t, vt, d, v, c, o) in rows]


def _path(obj: Any, path: str) -> Any:
    cur = obj
    for part in str(path).split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def aggregate(conn: psycopg.Connection, *, filters: dict, group_by: str | None,
              measure: str = "count", value_field: str | None = None,
              public_only: bool | None = True) -> dict:
    """Group the records matching ``filters`` by ``group_by`` into a count/mean —
    the OWID-style cross-dataset aggregation. ``group_by`` is either a paper column
    (``paper.year`` / ``paper.primary_topic``) grouped in SQL, or a dotted path into
    ``field_values`` bucketed in Python. Reuses the shared _record_query builder.
    The ad-hoc catalogue endpoint keeps ``public_only=True``; ``run_view`` passes
    ``None`` (the view's dataset_ids are its scope, gated at the view level)."""
    where, params = _record_query(filters, public_only=public_only)
    rows = conn.execute(
        f"""SELECT r.field_values, p.year, p.primary_topic
            FROM record r JOIN paper p ON p.id = r.paper_id
            LEFT JOIN dataset d ON d.id = r.dataset_id WHERE {where}""",
        params,
    ).fetchall()
    total = len(rows)
    base = {"group_by": group_by, "measure": measure, "value_field": value_field,
            "total_records": total}
    if not group_by:
        return {**base, "series": []}

    buckets: dict[str, dict] = {}
    for fv, year, primary_topic in rows:
        if group_by == "paper.year":
            key = year
        elif group_by == "paper.primary_topic":
            key = primary_topic
        else:
            key = _path(fv, group_by)
        key = "(none)" if key is None else str(key)
        b = buckets.setdefault(key, {"group": key, "n": 0, "sum": 0.0, "num": 0})
        b["n"] += 1
        if measure == "mean" and value_field:
            val = _num(_path(fv, value_field))
            if val is not None:
                b["sum"] += val
                b["num"] += 1

    series = []
    for b in buckets.values():
        value = (round(b["sum"] / b["num"], 4) if b["num"] else None) if measure == "mean" else b["n"]
        series.append({"group": b["group"], "value": value, "n": b["n"]})
    if measure == "mean":
        series.sort(key=lambda s: s["group"])
    else:
        series.sort(key=lambda s: -(s["value"] or 0))
    return {**base, "series": series}


def run_view(conn: psycopg.Connection, view_id: str) -> dict | None:
    """Execute a saved view against the CURRENT records (recomputes on every call).
    The observatory is now one saved instance of ``aggregate``."""
    v = get_view(conn, view_id)
    if v is None:
        return None
    q, cfg = v["query"], v["viz_config"]
    filters = {"dataset": v["dataset_ids"] or None,
               "schema": q.get("schema_id"),
               "status": q.get("verification_status")}
    agg = aggregate(conn, filters=filters, group_by=cfg.get("group_by"),
                    measure=cfg.get("measure", "count"), value_field=cfg.get("value_field"),
                    public_only=None)   # a view's dataset_ids ARE its scope; access gated at the view level
    return {"view_id": v["id"], "title": v["title"], "kind": cfg.get("kind", "bar"), **agg}


# ── catalog query layer (cross-dataset search / facets / paper search) ─────────

def _visibility_clause(principal, *, public_only: bool) -> tuple[str, list]:
    """The authorization predicate ANDed into every record query. Assumes the
    query LEFT JOINs ``dataset AS d``. A null principal (or public_only) sees only
    records in a PUBLIC dataset; otherwise the principal's own records are added —
    the same NULL-guard idiom proven in ``list_documents``."""
    if public_only or principal is None:
        return "(d.visibility = 'public')", []
    uid, sid = principal.user_id, principal.session_id
    return (
        "(d.visibility = 'public'"
        " OR (%s::text IS NOT NULL AND r.owner_user_id::text = %s::text)"
        " OR (%s::text IS NOT NULL AND r.session_id = %s::text AND r.owner_user_id IS NULL))",
        [uid, uid, sid, sid],
    )


def _owns(principal, owner_user_id, session_id) -> bool:
    """Does the principal own a row with these owner/session columns? A row that belongs to an
    ACCOUNT is reachable through that account only: the browser session id it was created in
    stays in the browser after logout, so a session match counts for anonymous rows alone."""
    if principal is None:
        return False
    if owner_user_id is not None:
        return principal.user_id is not None and owner_user_id == principal.user_id
    return principal.session_id is not None and session_id == principal.session_id


def is_document_owner(conn: psycopg.Connection, document_id: str, principal) -> bool:
    if not _is_uuid(document_id):
        return False
    r = conn.execute(
        "SELECT owner_user_id::text, session_id FROM extraction_document WHERE id = %s::uuid",
        (document_id,)).fetchone()
    return r is not None and _owns(principal, r[0], r[1])


def dataset_is_ownerless(conn: psycopg.Connection, dataset_id: str) -> bool:
    """A dataset nobody can reach as its owner. ``github_sync`` imports a folder from the
    datasets repository with neither an account nor a session on it, so _owns() is False for
    everyone: without this, an imported dataset can never be withdrawn or deleted by anyone."""
    if not _is_uuid(dataset_id):
        return False
    r = conn.execute("SELECT owner_user_id, session_id FROM dataset WHERE id = %s::uuid", (dataset_id,)).fetchone()
    return r is not None and r[0] is None and r[1] is None


def is_dataset_owner(conn: psycopg.Connection, dataset_id: str, principal) -> bool:
    if not _is_uuid(dataset_id):
        return False
    r = conn.execute(
        "SELECT owner_user_id::text, session_id FROM dataset WHERE id = %s::uuid",
        (dataset_id,)).fetchone()
    return r is not None and _owns(principal, r[0], r[1])


def is_view_owner(conn: psycopg.Connection, view_id: str, principal) -> bool:
    r = conn.execute(
        "SELECT owner_user_id::text, session_id FROM saved_view WHERE id = %s::uuid",
        (view_id,)).fetchone()
    return r is not None and _owns(principal, r[0], r[1])


def record_is_visible(conn: psycopg.Connection, record_id: str, principal) -> bool:
    """A record is visible iff it's in a public dataset OR owned by the principal."""
    r = conn.execute(
        """SELECT d.visibility, rec.owner_user_id::text, rec.session_id
           FROM record rec LEFT JOIN dataset d ON d.id = rec.dataset_id
           WHERE rec.id = %s::uuid""", (record_id,)).fetchone()
    if r is None:
        return False
    return r[0] == "public" or _owns(principal, r[1], r[2])


def records_all_owned(conn: psycopg.Connection, record_ids: list[str], principal) -> bool:
    """True iff every given record exists and is owned by the principal."""
    ids = [str(x) for x in (record_ids or [])]
    if not ids or not all(_is_uuid(i) for i in ids):
        return False
    rows = conn.execute(
        "SELECT owner_user_id::text, session_id FROM record WHERE id::text = ANY(%s)",
        (ids,)).fetchall()
    return len(rows) == len(ids) and all(_owns(principal, o, s) for (o, s) in rows)


def _record_query(filters: dict, principal=None, *, public_only: bool | None = True) -> tuple[str, list]:
    """Shared WHERE builder for search / facets / aggregate. Assumes the query
    aliases record as ``r``, paper as ``p``, and LEFT JOINs dataset as ``d``.
    Appends the visibility predicate (default public-only, so the catalogue never
    returns private/not-yet-donated records). ``public_only=None`` skips the
    predicate entirely — for view-scoped aggregation where the explicit
    ``dataset`` filter is the scope and access is gated at the view level.
    Returns (where_sql, params)."""
    clauses, params = [], []
    if filters.get("q"):
        clauses.append("r.field_values_tsv @@ websearch_to_tsquery('english', %s)")
        params.append(filters["q"])
    if filters.get("schema"):
        clauses.append("r.schema_id = %s")
        params.append(filters["schema"])
    if filters.get("dataset"):
        clauses.append("r.dataset_id::text = ANY(%s)")
        params.append([str(x) for x in filters["dataset"]])
    if filters.get("status"):
        clauses.append("r.verification_status = %s")
        params.append(filters["status"])
    if filters.get("year") not in (None, ""):
        clauses.append("p.year = %s")
        params.append(int(filters["year"]))
    if filters.get("jel"):
        clauses.append("p.jel_codes && %s")
        params.append([filters["jel"]])
    if filters.get("topic"):
        clauses.append("p.primary_topic = %s")
        params.append(filters["topic"])
    if public_only is not None:
        vis_sql, vis_params = _visibility_clause(principal, public_only=public_only)
        clauses.append(vis_sql)
        params.extend(vis_params)
    return (" AND ".join(clauses) or "TRUE"), params


def search_records(conn: psycopg.Connection, filters: dict,
                   limit: int = 50, offset: int = 0) -> dict:
    where, params = _record_query(filters)
    has_q = bool(filters.get("q"))
    rank = ("ts_rank(r.field_values_tsv, websearch_to_tsquery('english', %s))"
            if has_q else "0")
    order = "rank DESC, p.year DESC NULLS LAST" if has_q else "r.created_at DESC"
    sql = f"""
      SELECT r.id, r.entry_index, r.schema_id, r.verification_status, r.field_values,
             r.dataset_id, p.id, p.doi, p.title, p.year, p.journal, p.primary_topic,
             p.jel_codes, d.slug, d.title, {rank} AS rank, count(*) OVER() AS total
      FROM record r JOIN paper p ON p.id = r.paper_id
      LEFT JOIN dataset d ON d.id = r.dataset_id
      WHERE {where}
      ORDER BY {order} LIMIT %s OFFSET %s"""
    rank_params = [filters["q"]] if has_q else []
    rows = conn.execute(sql, [*rank_params, *params, limit, offset]).fetchall()
    total = rows[0][16] if rows else 0
    results = cap_field_values(conn, [{
        "id": str(r[0]), "entry_index": r[1], "schema_id": r[2],
        "verification_status": r[3], "field_values": r[4],
        "paper": {"id": str(r[6]) if r[6] else None, "doi": r[7], "title": r[8],
                  "year": r[9], "journal": r[10], "primary_topic": r[11], "jel_codes": r[12]},
        "dataset": ({"id": str(r[5]), "slug": r[13], "title": r[14]} if r[5] else None),
    } for r in rows])                                           # the public catalogue: verbatim fields cut
    return {"total": total, "limit": limit, "offset": offset, "results": results}


def facets(conn: psycopg.Connection, filters: dict) -> dict:
    """Value+count drill-downs for the current query (v1: no self-exclusion —
    all active filters apply to all facets)."""
    where, params = _record_query(filters)
    base = (f"FROM record r JOIN paper p ON p.id = r.paper_id "
            f"LEFT JOIN dataset d ON d.id = r.dataset_id WHERE {where}")
    out: dict = {}
    for key, col in [("schema", "r.schema_id"),
                     ("verification_status", "r.verification_status"),
                     ("primary_topic", "p.primary_topic"), ("year", "p.year")]:
        rows = conn.execute(
            f"SELECT {col} AS v, count(*) AS c {base} GROUP BY {col} "
            f"ORDER BY c DESC NULLS LAST LIMIT 40", params).fetchall()
        out[key] = [{"value": v, "count": c} for (v, c) in rows if v is not None]
    rows = conn.execute(
        f"SELECT j AS v, count(*) AS c FROM record r JOIN paper p ON p.id = r.paper_id "
        f"LEFT JOIN dataset d ON d.id = r.dataset_id, "
        f"LATERAL unnest(p.jel_codes) j WHERE {where} GROUP BY j "
        f"ORDER BY c DESC LIMIT 40", params).fetchall()
    out["jel"] = [{"value": v, "count": c} for (v, c) in rows]
    return out


def public_datasets_with_badges(conn: psycopg.Connection,
                                limit: int = 50, offset: int = 0,
                                q: str | None = None, preset_bases: list[str] | None = None) -> list[dict]:
    """Public datasets each with a COMPUTED credibility badge, in ONE query (no N+1).
    When ``q`` is given, full-text search the dataset's title/description/prompt/schema
    (the recipe) and rank by relevance; otherwise most-recent first. ``preset_bases`` keeps
    only datasets built with one of those presets (base ids, every version, the dataset's own
    schema or any record's)."""
    q = (q or "").strip() or None
    bases = list(preset_bases) if preset_bases else None
    rows = conn.execute(
        """
        WITH ev AS (
          SELECT record_id,
                 bool_or(status = 'flagged' OR EXISTS (
                   SELECT 1 FROM jsonb_array_elements(coalesce(diff, '[]'::jsonb)) e
                   WHERE e->>'original_value' IS DISTINCT FROM e->>'final_value')) AS disagreed,
                 (array_agg(status ORDER BY created_at DESC, id DESC) FILTER (WHERE status IN ('verified', 'flagged', 'unverified')))[1] AS last_verdict
          FROM verification_event WHERE record_id IS NOT NULL GROUP BY record_id
        ),
        cod AS (                                    -- the coders' codings count as the owner's verdicts do (records.dataset_credibility)
          SELECT rc.record_id,
                 bool_or(rc.verification_status IN ('verified', 'flagged')) AS audited,
                 bool_or(rc.verification_status = 'flagged' OR (rc.field_values IS NOT NULL AND rc.field_values <> r0.field_values)) AS disagreed
          FROM record_coding rc JOIN record r0 ON r0.id = rc.record_id GROUP BY rc.record_id
        ),
        rec AS (
          SELECT r.dataset_id,
                 count(*) AS n_records,
                 count(*) FILTER (WHERE (ev.record_id IS NOT NULL AND ev.last_verdict IS DISTINCT FROM 'unverified') OR coalesce(cod.audited, false)) AS audited,
                 count(*) FILTER (WHERE ((ev.record_id IS NOT NULL AND ev.last_verdict IS DISTINCT FROM 'unverified') OR coalesce(cod.audited, false))
                                    AND NOT coalesce(ev.disagreed, false) AND NOT coalesce(cod.disagreed, false)) AS agreed
          FROM record r LEFT JOIN ev ON ev.record_id = r.id LEFT JOIN cod ON cod.record_id = r.id
          WHERE r.dataset_id IS NOT NULL AND NOT COALESCE(r.screened_empty, false)
          GROUP BY r.dataset_id
        )
        SELECT d.id, d.slug, d.title, d.description, d.schema_id,
               coalesce(rec.n_records, 0), coalesce(rec.audited, 0), coalesce(rec.agreed, 0),
               CASE WHEN d.attribution = 'anonymous' THEN NULL ELSE u.citation_name END,
               d.keywords, d.git_pr_url, d.github_source, d.published_meta, d.published_file_sha
        FROM dataset d LEFT JOIN rec ON rec.dataset_id = d.id
                       LEFT JOIN users u ON u.id = d.owner_user_id
        WHERE d.visibility = 'public' AND d.publish_status = 'published' AND d.catalogue
          AND (d.group_id IS NULL OR d.group_id <> d.id)
          AND (%s::text IS NULL OR d.search_tsv @@ websearch_to_tsquery('english', %s))
          AND (%s::text[] IS NULL OR split_part(d.schema_id, '@', 1) = ANY(%s::text[])
               OR EXISTS (SELECT 1 FROM record r2 WHERE r2.dataset_id = d.id AND split_part(r2.schema_id, '@', 1) = ANY(%s::text[])))
        ORDER BY
          CASE WHEN %s::text IS NULL THEN 0
               ELSE ts_rank(d.search_tsv, websearch_to_tsquery('english', %s)) END DESC,
          d.created_at DESC
        LIMIT %s OFFSET %s""",
        (q, q, bases, bases, bases, q, q, limit, offset),
    ).fetchall()
    out = []
    samples = _samples_for(conn, [str(r[0]) for r in rows])
    for (did, slug, title, desc, schema_id, n, audited, agreed, cite, kw, pr, ghs, pmeta, fsha) in rows:
        badge = _badge_from_counts(int(n), int(audited), int(agreed), sample=samples.get(str(did)))
        if ghs and isinstance(pmeta, dict) and isinstance(pmeta.get("credibility"), dict):
            badge = {**badge, **{k: v for k, v in pmeta["credibility"].items() if k != "dataset_id"}}   # as published
        out.append({
            "id": str(did), "slug": slug, "title": title, "description": desc,
            "schema_id": schema_id, "cite_as": cite, "keywords": list(kw or []),
            "published_url": dataset_github_url(slug) if (fsha or pr or ghs) else None,   # a GitHub copy exists
            "github_source": bool(ghs), "credibility": badge})
    return out


def _samples_for(conn: psycopg.Connection, dataset_ids: list[str]) -> dict[str, dict]:
    """The random-draw estimate per listed dataset (the catalogue's chips), one call each — the
    list is short and the draws are rare."""
    out: dict[str, dict] = {}
    if not dataset_ids:
        return out
    try:
        from . import review_gate
        with_draws = {str(r[0]) for r in conn.execute(
            """SELECT DISTINCT d.id FROM dataset d JOIN workflow_run r ON (r.dataset_id = d.id OR (d.group_id IS NOT NULL AND r.group_id = d.group_id))
               JOIN workflow_step_run sr ON sr.run_id = r.id
               WHERE d.id = ANY(%s::uuid[]) AND sr.review ->> 'mode' = 'sample'""", (dataset_ids,)).fetchall()}
        for did in with_draws:
            smp = review_gate.dataset_sample(conn, did)
            if smp:
                out[did] = smp
    except Exception:  # noqa: BLE001, S110 - the catalogue never fails over the workflow tables
        pass
    return out


def papers_search(conn: psycopg.Connection, *, q: str | None = None, jel: str | None = None,
                  topic: str | None = None, year=None, limit: int = 25, offset: int = 0) -> dict:
    """Fuzzy paper search (title/abstract/keywords + jel/topic/year) — the front
    door complementing exact-DOI ``paper_coverage``."""
    clauses, params = [], []
    if q:
        like = f"%{q}%"
        clauses.append("(p.title ILIKE %s OR coalesce(p.raw_metadata->>'abstract','') ILIKE %s "
                       "OR array_to_string(coalesce(p.author_keywords, '{}'), ' ') ILIKE %s)")
        params += [like, like, like]
    if jel:
        clauses.append("p.jel_codes && %s"); params.append([jel])
    if topic:
        clauses.append("p.primary_topic = %s"); params.append(topic)
    if year not in (None, ""):
        clauses.append("p.year = %s"); params.append(int(year))
    where = " AND ".join(clauses) or "TRUE"
    rows = conn.execute(
        f"""SELECT p.id, p.doi, p.title, p.year, p.journal, p.primary_topic, p.jel_codes, p.is_oa,
                   (SELECT count(*) FROM record r WHERE r.paper_id = p.id) AS n_records,
                   count(*) OVER() AS total
            FROM paper p WHERE {where}
            ORDER BY p.year DESC NULLS LAST LIMIT %s OFFSET %s""",
        [*params, limit, offset],
    ).fetchall()
    total = rows[0][9] if rows else 0
    papers = [{"id": str(r[0]), "doi": r[1], "title": r[2], "year": r[3], "journal": r[4],
               "primary_topic": r[5], "jel_codes": r[6], "is_oa": r[7], "n_records": r[8]}
              for r in rows]
    return {"total": total, "limit": limit, "offset": offset, "papers": papers}


def cap_field_values(conn: psycopg.Connection, rows: list[dict], *, key: str = "field_values",
                     schema_key: str = "schema_id", keep=None) -> list[dict]:
    """``rows`` with the verbatim fields of each row's ``key`` cut to the public limit (quotes.py),
    the fields read from the row's schema. ``keep(row)`` → True leaves a row whole (its owner)."""
    names: dict[str | None, frozenset] = {}
    out = []
    for row in rows:
        if keep is not None and keep(row):
            out.append(row); continue
        sid = row.get(schema_key)
        if sid not in names:
            names[sid] = quotes.verbatim_names(schema_spec(conn, sid) if sid else None)
        out.append({**row, key: quotes.cap_values(row.get(key), names[sid])} if names[sid] else row)
    return out


def record_detail(conn: psycopg.Connection, record_id: str, *, full: bool = False) -> dict | None:
    """Full record detail for the catalog detail panel / deep-link. Quotes are cut to the public
    limit around the field's value unless ``full`` (the record's owner)."""
    rec = get_record(conn, record_id)
    if rec is None:
        return None
    paper = None
    if rec["paper_id"]:
        prow = conn.execute(
            """SELECT id, doi, title, year, journal, primary_topic, jel_codes, oa_pdf_url
               FROM paper WHERE id = %s::uuid""", (rec["paper_id"],)).fetchone()
        if prow:
            paper = {"id": str(prow[0]), "doi": prow[1], "title": prow[2], "year": prow[3],
                     "journal": prow[4], "primary_topic": prow[5], "jel_codes": prow[6],
                     "oa_pdf_url": prow[7]}
            if prow[1]:
                pwp = paper_with_provenance(conn, prow[1])
                paper["provenance"] = pwp.get("provenance", []) if pwp else []
    ev = conn.execute(
        """SELECT field_path, snippet, page, source, rect
           FROM evidence_span WHERE record_id = %s::uuid ORDER BY ord""",
        (record_id,)).fetchall()
    evidence = [{"field_path": f, "snippet": s, "page": pg, "source": src, "rect": rect}
                for (f, s, pg, src, rect) in ev]
    if not full:
        fv = rec.get("field_values") if isinstance(rec, dict) else None
        evidence = [quotes.shorten_item(e, value=quotes.value_at(fv, e["field_path"])) for e in evidence]
        rec = cap_field_values(conn, [rec])[0]                  # verbatim fields too
    dataset = None
    if rec["dataset_id"]:
        d = get_dataset(conn, rec["dataset_id"])
        dataset = {"id": d["id"], "slug": d["slug"], "title": d["title"]} if d else None
    return {"record": rec, "paper": paper, "evidence": evidence,
            "events": record_events(conn, record_id), "dataset": dataset}


# ── datasets (Phase 2: persistent owned collections) ──────────────────────────

def _slugify(s: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:40]
    return slug or "dataset"


def create_dataset(conn: psycopg.Connection, *, title: str, description: str | None = None,
                   schema_id: str | None = None, owner_user_id: str | None = None,
                   session_id: str | None = None, visibility: str = "private",
                   prompt: str | None = None, model: str | None = None,
                   slug: str | None = None, github_source: bool = False) -> dict:
    did = _new_id()
    slug = slug or f"{_slugify(title)}-{did[:8]}"
    with conn.transaction():
        if schema_id:
            upsert_schema(conn, schema_id)     # ensure the FK target exists (avoids a 500)
        conn.execute(
            """INSERT INTO dataset
                 (id, slug, schema_id, title, description, owner_user_id, session_id,
                  visibility, prompt, model, updated_at, github_source,
                  publish_status)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), %s,
                       CASE WHEN %s = 'public' THEN 'published' END)""",
            (did, slug, schema_id, title, description, owner_user_id, session_id,
             visibility, prompt, model, github_source, visibility),
        )
    return {"id": did, "slug": slug, "title": title, "description": description,
            "schema_id": schema_id, "visibility": visibility,
            "owner_user_id": owner_user_id, "session_id": session_id,
            "prompt": prompt, "model": model, "n_records": 0}


def list_datasets(conn: psycopg.Connection, *, owner_user_id: str | None = None,
                  session_id: str | None = None, limit: int = 50) -> list[dict]:
    """Datasets visible to the principal: public + owned (by user, or by anon session)."""
    rows = conn.execute(
        """SELECT d.id, d.slug, d.title, d.description, d.schema_id, d.visibility,
                  d.owner_user_id, d.session_id, d.created_at, count(r.id) AS n_records, d.group_id, d.group_role
           FROM dataset d
           LEFT JOIN record r ON r.dataset_id = d.id
           WHERE (d.visibility = 'public'
              OR (%s::text IS NOT NULL AND d.owner_user_id::text = %s::text)
              OR (%s::text IS NOT NULL AND d.session_id = %s::text AND d.owner_user_id IS NULL))
             AND (d.group_id IS NULL OR d.group_id <> d.id)      -- a workflow dataset holds no records of its own
           GROUP BY d.id
           ORDER BY d.created_at DESC
           LIMIT %s""",
        (owner_user_id, owner_user_id, session_id, session_id, limit),
    ).fetchall()
    return [
        {"id": str(r[0]), "slug": r[1], "title": r[2], "description": r[3],
         "schema_id": r[4], "visibility": r[5],
         "owner_user_id": str(r[6]) if r[6] else None, "session_id": r[7],
         "created_at": r[8].isoformat() if r[8] else None, "n_records": r[9],
         "workflow_dataset_id": str(r[10]) if r[10] else None, "group_role": r[11]}   # the workflow dataset this one is a side of
        for r in rows
    ]


def get_dataset(conn: psycopg.Connection, dataset_id: str) -> dict | None:
    r = conn.execute(
        """SELECT d.id, d.slug, d.title, d.description, d.schema_id, d.visibility,
                  d.owner_user_id, d.session_id, d.created_at, u.citation_name,
                  d.prompt, d.model, d.updated_at, d.git_pr_url,
                  d.readme, d.keywords, d.attribution, d.citation, d.version, u.email,
                  d.publish_status, d.published_at, d.published_file_sha, d.github_source, d.published_meta,
                  d.catalogue, d.zenodo_concept_doi, d.companion_dataset_id::text, d.workflow, d.group_id::text, d.group_role
           FROM dataset d LEFT JOIN users u ON u.id = d.owner_user_id
           WHERE d.id = %s::uuid""",
        (dataset_id,),
    ).fetchone()
    if r is None:
        return None
    attribution = r[16] if r[16] in ("named", "anonymous") else "named"
    author = None if attribution == "anonymous" else (r[9] or None)
    year = r[8].year if r[8] else None
    status = r[20] or "draft"
    # the GitHub copy is the published location once the pull request is merged (the sync
    # flips the status); a legacy public dataset with no GitHub copy has no published_url
    published_url = dataset_github_url(r[1]) if status == "published" and (r[22] or r[13] or r[23]) else None
    # the concept DOI (Zenodo) is the best address: it always resolves to the newest release —
    # unless it is a sandbox one (10.5072) left from testing, which resolves nowhere
    concept = r[26] if r[26] and not (r[26].startswith("10.5072/") and (os.environ.get("PAPERLENS_ZENODO_SANDBOX") or "").lower() not in ("1", "true", "yes", "on")) else None
    suggested = dataset_citation(title=r[2], slug=r[1], dataset_id=str(r[0]), author=author,
                                 anonymous=attribution == "anonymous", year=year, version=r[18] or 1,
                                 url=f"https://doi.org/{concept}" if concept else published_url)
    # A stored citation that merely equals one of the suggested variants (named/anonymous,
    # page URL/GitHub URL, any version) is not a hand-edit: keep it live so it follows the
    # attribution and the publication instead of freezing an old URL.
    custom = r[17]
    if custom:
        variants = {dataset_citation(title=r[2], slug=r[1], dataset_id=str(r[0]), author=a, anonymous=an, year=year, version=v, url=u)
                    for a in (r[9] or None, None) for an in (False, True)
                    for u in (None, dataset_github_url(r[1]), *([f"https://doi.org/{r[26]}"] if r[26] else [])) for v in range(1, (r[18] or 1) + 1)}
        if custom.strip() in {x.strip() for x in variants}:
            custom = None
    return {"id": str(r[0]), "slug": r[1], "title": r[2], "description": r[3],
            "schema_id": r[4], "visibility": r[5],
            "owner_user_id": str(r[6]) if r[6] else None, "session_id": r[7],
            "created_at": r[8].isoformat() if r[8] else None,
            "cite_as": author, "prompt": r[10], "model": r[11],
            "updated_at": r[12].isoformat() if r[12] else None,
            "git_pr_url": r[13],
            "published_url": published_url,        # the GitHub copy, once merged
            "publish_status": status, "published_at": r[21].isoformat() if r[21] else None,
            "published_file_sha": r[22], "github_source": bool(r[23]), "catalogue": bool(r[25]),
            "published_badge": ((r[24] or {}).get("credibility") or None) if r[23] else None,
            # publishing details
            "readme": r[14], "keywords": list(r[15] or []), "attribution": attribution,
            "citation": custom or suggested, "citation_suggested": suggested,
            "citation_custom": bool(custom), "version": r[18] or 1,
            "zenodo_concept_doi": concept,         # always resolves to the newest release, once one was minted
            "companion_dataset_id": r[27],         # the dataset this one is cross-checked against (crosscheck.py)
            "workflow": r[28], "group_id": r[29], "group_role": r[30],                      # the declared workflow, by contract (workflows.py); NULL = the preset's implicit one
            # a workflow dataset is the row a group of linked datasets hangs from: its id IS the group id
            "kind": "workflow" if r[29] and r[29] == str(r[0]) else "dataset",
            # the owner's own citation name, for the owner's form only — the API strips it for
            # everyone else so an anonymous dataset stays anonymous
            "owner_citation_name": r[9]}


DATASETS_REPO_DEFAULT = "johanna-einsiedler/metalens-datasets"


def datasets_repo() -> str:
    return os.environ.get("PAPERLENS_DATASETS_REPO", DATASETS_REPO_DEFAULT)


def dataset_github_url(slug: str | None) -> str | None:
    """Where a published dataset lives: its folder in the datasets repository — versioned,
    forkable, and independent of this server's hostname. That is what a citation points to."""
    return f"https://github.com/{datasets_repo()}/tree/main/datasets/{slug}" if slug else None


def dataset_by_slug(conn: psycopg.Connection, slug: str) -> dict | None:
    r = conn.execute("SELECT id FROM dataset WHERE slug = %s", (slug,)).fetchone()
    return get_dataset(conn, str(r[0])) if r else None


def mark_published(conn: psycopg.Connection, dataset_id: str, *, file_sha: str | None, meta: dict | None) -> None:
    """The dataset's folder is on the datasets repo's default branch: it is published."""
    with conn.transaction():
        conn.execute(
            """UPDATE dataset SET publish_status = 'published',
                      visibility = CASE WHEN catalogue THEN 'public' ELSE visibility END,
                      published_at = COALESCE(published_at, now()), published_file_sha = %s,
                      published_meta = %s, updated_at = now()
               WHERE id = %s::uuid""",
            (file_sha, Json(meta) if meta is not None else None, dataset_id))


def set_publish_target(conn: psycopg.Connection, dataset_id: str, *, catalogue: bool) -> None:
    """'GitHub and the catalogue' vs 'GitHub only': whether the dataset is listed here."""
    with conn.transaction():
        conn.execute("UPDATE dataset SET catalogue = %s, updated_at = now() WHERE id = %s::uuid", (catalogue, dataset_id))


def dataset_papers(conn: psycopg.Connection, dataset_id: str) -> list[dict]:
    """The papers in a dataset as citable references: title, authors, year, journal, DOI and
    how many records each contributed — the 'included papers' list of a publication."""
    rows = conn.execute(
        """SELECT p.id, p.title, p.authors, p.year, p.journal, p.doi, count(r.id)
           FROM record r JOIN paper p ON p.id = r.paper_id
           WHERE r.dataset_id = %s::uuid AND NOT COALESCE(r.screened_empty, false)
           GROUP BY p.id, p.title, p.authors, p.year, p.journal, p.doi
           ORDER BY p.year NULLS LAST, p.title""", (dataset_id,)).fetchall()
    return [{"paper_id": str(pid), "title": t, "authors": list(a or []), "year": y, "journal": j, "doi": d, "n_records": int(n)}
            for pid, t, a, y, j, d, n in rows]


def paper_coverage_search(conn: psycopg.Connection, q: str, *, limit: int = 20) -> list[dict]:
    """Is a paper in a published dataset? ``q`` is a DOI or words of the title; each hit lists
    the public, catalogue-listed datasets that contain it."""
    from .ingest import _normalize_doi
    q = (q or "").strip()
    if not q:
        return []
    doi = _normalize_doi(q) if ("10." in q and "/" in q) else None
    rows = conn.execute(
        """SELECT p.id, p.title, p.authors, p.year, p.journal, p.doi
           FROM paper p
           WHERE (%s::text IS NOT NULL AND p.doi = %s) OR (%s::text IS NULL AND p.title ILIKE %s)
           ORDER BY p.year DESC NULLS LAST LIMIT %s""",
        (doi, doi, doi, f"%{q}%", limit)).fetchall()
    out = []
    for pid, t, a, y, j, d in rows:
        ds = conn.execute(
            """SELECT DISTINCT ds.id, ds.slug, ds.title, ds.published_file_sha, ds.git_pr_url, ds.github_source, count(r.id) OVER (PARTITION BY ds.id)
               FROM record r JOIN dataset ds ON ds.id = r.dataset_id
               WHERE r.paper_id = %s::uuid AND ds.visibility = 'public' AND ds.publish_status = 'published' AND ds.catalogue""",
            (pid,)).fetchall()
        out.append({"paper_id": str(pid), "title": t, "authors": list(a or []), "year": y, "journal": j, "doi": d,
                    "datasets": [{"id": str(i), "slug": sl, "title": tt, "n_records": int(n),
                                  "published_url": dataset_github_url(sl) if (fs or pr or gs) else None}
                                 for i, sl, tt, fs, pr, gs, n in ds]})
    return out


def bump_version(conn: psycopg.Connection, dataset_id: str) -> int:
    """A re-publication of an already published dataset is a new version."""
    with conn.transaction():
        row = conn.execute("UPDATE dataset SET version = COALESCE(version, 1) + 1, updated_at = now() WHERE id = %s::uuid RETURNING version",
                           (dataset_id,)).fetchone()
    return int(row[0])


def set_publish_status(conn: psycopg.Connection, dataset_id: str, status: str) -> None:
    with conn.transaction():
        conn.execute("UPDATE dataset SET publish_status = %s, updated_at = now() WHERE id = %s::uuid",
                     (status, dataset_id))


def clear_dataset_documents(conn: psycopg.Connection, dataset_id: str) -> int:
    """Drop every document of a dataset (records, evidence, blobs go with them) — used when a
    GitHub-only dataset is re-imported after its files changed."""
    docs = [str(r[0]) for r in conn.execute(
        "SELECT DISTINCT document_id FROM record WHERE dataset_id = %s::uuid AND document_id IS NOT NULL",
        (dataset_id,)).fetchall()]
    for d in docs:
        delete_document(conn, d)
    return len(docs)


def dataset_citation(*, title: str | None, slug: str | None, dataset_id: str, author: str | None,
                     anonymous: bool, year: int | None, version: int = 1, url: str | None = None) -> str:
    """The suggested way to cite a dataset: author (or Anonymous), year, title, version, the
    platform, and the published location — the GitHub copy once it exists, else this
    server's page. Editable by the owner; regenerated when nothing custom is set."""
    import datetime as _dt
    from . import brands
    base = brands.public_url()
    where = url or f"{base}/dataset?id={dataset_id}"
    what = f"{title or slug or 'Untitled dataset'} (version {version}) [Data set]"
    year = year or _dt.date.today().year
    if not anonymous and not author:
        # no citation name on record (a dataset that lives only in the datasets repository has
        # no owner): the title leads, as a work without an author is cited, never a placeholder
        return f"{what}. ({year}). Metalens. {where}"
    return f"{'Anonymous' if anonymous else author} ({year}). {what}. Metalens. {where}"


def set_companion(conn: psycopg.Connection, dataset_id: str, companion_id: str | None) -> None:
    with conn.transaction():
        conn.execute("UPDATE dataset SET companion_dataset_id = %s::uuid WHERE id = %s::uuid", (companion_id, dataset_id))


def update_dataset_meta(conn: psycopg.Connection, dataset_id: str, **fields) -> dict:
    """Publishing details: description, readme, keywords, attribution, citation (a custom
    text, or "" / None to fall back to the suggested one)."""
    allowed = {"description", "readme", "keywords", "attribution", "citation"}
    sets, vals = [], []
    for k, v in fields.items():
        if k not in allowed or k not in fields:
            continue
        if k == "keywords":
            v = Json([str(x).strip() for x in (v or []) if str(x).strip()])
        elif k == "citation" and not (v or "").strip():
            v = None
        elif isinstance(v, str):
            v = v.strip() or None
        sets.append(f"{k} = %s"); vals.append(v)
    if sets:
        sets.append("updated_at = now()")
        with conn.transaction():
            conn.execute(f"UPDATE dataset SET {', '.join(sets)} WHERE id = %s::uuid", (*vals, dataset_id))
    return get_dataset(conn, dataset_id) or {}


# what imports stored as their "prompt hash" before an empty prompt meant no hash: sha256("")
EMPTY_PROMPT_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def dataset_params(conn: psycopg.Connection, dataset_id: str, schema_id: str) -> dict:
    """The preset parameters the dataset's newest document under ``schema_id`` ran with — what
    a paper added later inherits when the caller posts none (the page posts the rendered
    prompt, not the parameters it was rendered from)."""
    row = conn.execute(
        """SELECT ed.params FROM extraction_document ed
           WHERE ed.schema_id = %s AND ed.params IS NOT NULL AND ed.params::text NOT IN ('{}', 'null')
             AND EXISTS (SELECT 1 FROM record r WHERE r.document_id = ed.id AND r.dataset_id = %s::uuid)
           ORDER BY ed.created_at DESC LIMIT 1""", (schema_id, dataset_id)).fetchone()
    return dict(row[0]) if row and isinstance(row[0], dict) else {}


def dataset_recipe(conn: psycopg.Connection, dataset_id: str, d: dict) -> dict:
    """What the dataset was made with: schema, model, prompt. The dataset row carries the prompt
    only when the dataset was created from the extract page; one saved later from the workspace,
    and every dataset made before the text was kept per document, has none. The documents know:
    when every document in the dataset ran with the same prompt, that prompt and its hash stand in.
    Mixed prompts leave the text out of the recipe, and the export names each paper's own."""
    recipe = {"model": d.get("model"), "prompt": d.get("prompt"), "schema_id": d.get("schema_id"),
              "prompt_sha256": None}
    rows = conn.execute(
        """SELECT DISTINCT ed.prompt_sha256, ed.prompt FROM record r
           JOIN extraction_document ed ON ed.id = r.document_id
           WHERE r.dataset_id = %s::uuid AND ed.prompt_sha256 IS NOT NULL
             AND ed.prompt_sha256 <> %s""", (dataset_id, EMPTY_PROMPT_SHA256)).fetchall()
    shas = {sha for sha, _ in rows}
    if len(shas) == 1:
        recipe["prompt_sha256"] = shas.pop()
        texts = {text for _, text in rows if text}
        if recipe["prompt"] is None and len(texts) == 1:
            recipe["prompt"] = texts.pop()
    elif not shas and recipe["prompt"]:
        import hashlib
        recipe["prompt_sha256"] = hashlib.sha256(recipe["prompt"].encode("utf-8")).hexdigest()
    # the process behind the data: the declared workflow (by contract) and the newest finished run
    try:
        from . import workflows
        run = workflows.last_done_run(conn, dataset_id)
        recipe["workflow"] = ({"id": run["workflow_id"], "contract": run["contract"], "release": run.get("workflow_release"),
                               "run_id": run["id"], "run_at": run.get("finished_at")} if run
                              else ({"id": d["workflow"].partition("@")[0], "contract": d["workflow"], "release": None, "run_id": None, "run_at": None}
                                    if d.get("workflow") else None))
    except Exception:  # noqa: BLE001 - the recipe never fails the page over a run
        recipe["workflow"] = None
    return recipe


def dataset_overview(conn: psycopg.Connection, dataset_id: str) -> dict | None:
    """One computed payload for the dataset overview page: recipe (model/prompt/schema),
    on-the-fly stats, the credibility badge, and the papers (documents) list. Reuses
    ``dataset_credibility`` + ``list_documents`` so nothing is denormalized/stored."""
    d = get_dataset(conn, dataset_id)
    if d is None:
        return None

    row = conn.execute(
        """SELECT count(DISTINCT r.paper_id)                                     AS n_papers,
                  count(*) FILTER (WHERE NOT r.screened_empty)                   AS n_records,
                  count(*) FILTER (WHERE r.verification_status = 'verified'
                                     AND NOT r.screened_empty)                   AS n_verified,
                  count(DISTINCT r.schema_id) FILTER (WHERE NOT r.screened_empty) AS n_schemas,
                  count(*) FILTER (WHERE r.screened_empty)                       AS n_screened,
                  count(*) FILTER (WHERE r.screened_empty
                                     AND r.verification_status = 'verified')      AS n_screened_confirmed,
                  min(ed.created_at)                                             AS first_extracted,
                  max(ed.created_at)                                             AS last_extracted,
                  coalesce(sum(CASE
                      WHEN r.extraction -> 'usage' ->> 'total_tokens' ~ '^[0-9]+$'
                      THEN (r.extraction -> 'usage' ->> 'total_tokens')::bigint
                      ELSE 0 END), 0)                                            AS total_tokens
           FROM record r
           LEFT JOIN extraction_document ed ON ed.id = r.document_id
           WHERE r.dataset_id = %s::uuid""",
        (dataset_id,),
    ).fetchone()
    (n_papers, n_records, n_verified, n_schemas, n_screened, n_screened_confirmed,
     first_extracted, last_extracted, total_tokens) = row

    last_change = conn.execute(
        """SELECT max(ve.created_at)
           FROM verification_event ve JOIN record r ON r.id = ve.record_id
           WHERE r.dataset_id = %s::uuid""",
        (dataset_id,),
    ).fetchone()[0]

    cred = dataset_credibility(conn, dataset_id)
    docs = list_documents(conn, limit=500, dataset_id=dataset_id)
    # anything reviewed, edited or added after the last publication → an update is due
    pub_at = conn.execute("SELECT published_at FROM dataset WHERE id = %s::uuid", (dataset_id,)).fetchone()[0]
    changed_since = False
    if pub_at is not None:
        # what was published is the latest RELEASE: changed = the live data differs from it (catches a
        # removed paper and a late-assigned document, which timestamps miss); datasets published before
        # releases existed keep the timestamp rule
        from . import releases   # lazy: releases imports records
        rel = releases.latest(conn, dataset_id)
        if rel is not None:
            changed_since = releases.changed_since(conn, dataset_id, rel)
        else:
            latest = max([t for t in (last_change, last_extracted) if t is not None], default=None)
            changed_since = bool(latest and latest > pub_at)

    return {
        **d,
        "recipe": dataset_recipe(conn, dataset_id, d),
        "stats": {
            "n_papers": n_papers, "n_records": n_records, "n_verified": n_verified,
            "n_screened": n_screened,          # papers attempted that yielded 0 records
            "n_screened_confirmed": n_screened_confirmed,   # of those, human-confirmed "no records"
            "verified_pct": round(100 * n_verified / n_records, 1) if n_records else 0.0,
            "n_schemas": n_schemas, "total_tokens": int(total_tokens or 0),
            "first_extracted": first_extracted.isoformat() if first_extracted else None,
            "last_extracted": last_extracted.isoformat() if last_extracted else None,
            "last_change": last_change.isoformat() if last_change else None,
        },
        "credibility": cred,
        "documents": docs,
        "changed_since_publish": changed_since,
    }


def dataset_export(conn: psycopg.Connection, dataset_id: str) -> dict | None:
    """The dataset as a citable file: metadata + papers, each carrying its own records.

    The flat ``records`` array the download used to emit was just ``field_values``, so a
    row could not be traced back to the paper it came from — with 40-odd papers that makes
    the file unusable for anything but eyeballing the numbers. Grouping by paper puts the
    attribution back and gives every row its record id.

    Each paper also carries ``paper_metadata``: the declared paper-level fields with any
    corrections applied, which the records (one per entry) do not contain.

    Screened papers (attempted, zero records) are included with an empty ``records`` list
    and ``screened: true``. They are part of the dataset — ``stats.n_papers`` counts them —
    so omitting them would leave the file contradicting its own stats block, and would lose
    the record of what was searched and found empty.
    """
    d = get_dataset(conn, dataset_id)
    if d is None:
        return None
    ov = dataset_overview(conn, dataset_id) or {}
    recipe = ov.get("recipe") or {}

    rows = conn.execute(
        """SELECT ed.id, ed.filename, p.title, p.doi, p.year, p.journal, p.authors,
                  ed.prompt_sha256, ed.params, ed.prompt,
                  r.id, r.entry_index, r.verification_status, r.field_values, r.extraction,
                  COALESCE(r.screened_empty, false), ed.paper_metadata_raw
           FROM record r
           JOIN extraction_document ed ON ed.id = r.document_id
           LEFT JOIN paper p ON p.id = r.paper_id
           WHERE r.dataset_id = %s::uuid
           ORDER BY p.title NULLS LAST, ed.id, r.entry_index""",
        (dataset_id,),
    ).fetchall()

    papers: dict[str, dict] = {}
    for (doc_id, fn, title, doi, year, journal, authors, psha, params, ptext,
         rid, ei, vs, fv, extraction, screened, pm_raw) in rows:
        if psha == EMPTY_PROMPT_SHA256:
            psha = None                                    # an older import: no prompt ran
        entry = papers.setdefault(str(doc_id), {
            "document_id": str(doc_id), "filename": fn,
            "paper": {"title": title, "doi": doi, "year": year,
                      "journal": journal, "authors": authors},
            # the declared paper-level fields as corrected (paper_metadata.<name>): the
            # records carry only the entries, so without this a coder's edits to a
            # study-level field never leave the app
            "paper_metadata": pm_raw if isinstance(pm_raw, dict) else None,
            # what produced this paper's records; the prompt text is spelled out here only when it
            # is not the recipe's (a dataset whose papers ran with different prompts)
            "provenance": {"model": (extraction or {}).get("model"), "prompt_sha256": psha, "params": params,
                           **({"prompt": ptext} if ptext and psha != recipe.get("prompt_sha256") else {})},
            "screened": False, "records": [],
        })
        if screened:
            entry["screened"] = True          # the "attempted, nothing found" sentinel
            continue
        entry["records"].append({
            "record_id": str(rid), "entry_index": ei,
            "verification_status": vs, "values": fv,
        })
    # the coder's own marks on each paper, by id; a record's ``marks`` are the ids its latest
    # verdict-with-marks points at ("see here"), so a flag in the file can be traced to the passage
    for p in papers.values():
        p["highlights"] = []
    if papers:
        for row in conn.execute(
            """SELECT id, document_id, page, text, rects, created_at, created_by, note FROM coder_highlight
               WHERE document_id = ANY(%s::uuid[]) ORDER BY document_id, page, created_at""",
            (list(papers),),
        ).fetchall():
            h = _highlight_row(row)
            papers[h["document_id"]]["highlights"].append({k: h[k] for k in ("id", "page", "text", "rects", "created_at", "created_by", "note")})
        have = {h["id"] for p in papers.values() for h in p["highlights"]}
        pointed = attached_mark_ids(conn, [rec["record_id"] for p in papers.values() for rec in p["records"]])
        for p in papers.values():
            for rec in p["records"]:
                rec["marks"] = [h for h in pointed.get(rec["record_id"], []) if h in have]   # a removed mark drops out

    # the coders' codings (paperlens/coders.py): per record each coder's values, verdict and note;
    # per paper each coder's paper-level values. Coders are named by label; the route adds emails
    # for the owner alone.
    from . import coders as _coders
    cb = _coders.export_block(conn, dataset_id)
    for p in papers.values():
        for rec in p["records"]:
            if rec["record_id"] in cb["by_record"]:
                rec["codings"] = cb["by_record"][rec["record_id"]]
        if p["document_id"] in cb["by_document"]:
            p["paper_codings"] = cb["by_document"][p["document_id"]]

    return {
        "title": d["title"], "slug": d["slug"], "description": d["description"],
        "visibility": d["visibility"], "cite_as": d["cite_as"],
        "created_at": d["created_at"], "updated_at": d["updated_at"],
        "recipe": ov.get("recipe"), "stats": ov.get("stats"),
        "credibility": ov.get("credibility"),
        **({"coders": cb["coders"]} if cb["coders"] else {}),
        "papers": list(papers.values()),
    }


def _paper_key(doi: str | None, title: str | None, filename: str | None) -> str | None:
    """What makes two documents 'the same paper': the DOI when both have one, else the
    title (case/punctuation-insensitive), else the uploaded filename without its extension.
    Re-importing a corrected JSON is the common way duplicates arise, and those keep the
    filename and title even when the DOI was never extracted."""
    import re as _re
    d = (doi or "").strip().lower()
    d = _re.sub(r"^https?://(dx\.)?doi\.org/", "", d)
    if d:
        return "doi:" + d
    t = _re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()
    if t:
        return "title:" + t
    f = _re.sub(r"\.(pdf|json)$", "", (filename or "").strip().lower())
    return ("file:" + f) if f else None


def dataset_duplicates(conn: psycopg.Connection, dataset_id: str) -> list[dict]:
    """Groups of documents in a dataset that are the same paper (see ``_paper_key``), each
    group newest first: ``[{key, documents: [{document_id, filename, title, doi, created_at,
    n_records}, …]}]``. Only groups with more than one document are returned."""
    rows = conn.execute(
        """SELECT ed.id, ed.filename, ed.created_at, p.title, p.doi, count(r.id)
           FROM extraction_document ed
           LEFT JOIN paper p ON p.id = ed.paper_id
           JOIN record r ON r.document_id = ed.id AND r.dataset_id = %s::uuid
           GROUP BY ed.id, ed.filename, ed.created_at, p.title, p.doi
           ORDER BY ed.created_at DESC""",
        (dataset_id,),
    ).fetchall()
    groups: dict[str, list[dict]] = {}
    for did, fn, ca, title, doi, n in rows:
        key = _paper_key(doi, title, fn)
        if key is None:
            continue
        groups.setdefault(key, []).append({
            "document_id": str(did), "filename": fn, "title": title, "doi": doi,
            "created_at": ca.isoformat() if ca else None, "n_records": int(n)})
    return [{"key": k, "documents": v} for k, v in groups.items() if len(v) > 1]


def dedupe_dataset(conn: psycopg.Connection, dataset_id: str) -> dict:
    """Remove every document of a duplicated paper except the NEWEST one (the re-import
    that superseded the others). Deletion goes through ``delete_document`` so records,
    evidence and stored blobs go with it. Returns what was kept and removed."""
    kept, removed = [], []
    for g in dataset_duplicates(conn, dataset_id):
        kept.append(g["documents"][0]["document_id"])
        for d in g["documents"][1:]:
            delete_document(conn, d["document_id"])
            removed.append(d["document_id"])
    return {"kept": kept, "removed": removed, "n_removed": len(removed)}


def dataset_activity(conn: psycopg.Connection, dataset_id: str, *, limit: int = 100) -> list[dict]:
    """Merged, newest-first history of everything that has happened to a dataset.

    Two sources, because "what changed and when" spans both:

      * ``extraction_document.created_at`` — a paper entering the dataset
      * ``verification_event``            — a human verifying, flagging, or editing values

    A verification_event with a value-changing diff is an EDIT; one without is a review
    action. ``_diff_changes_value`` draws that line, the same way the verified counts do,
    so a correction never masquerades as an affirmation.

    Note what is NOT here: dataset-level actions (rename, publish/unpublish) are not
    versioned anywhere — the table keeps only ``updated_at``, the last write. Adding them
    would need a real audit table.
    """
    out: list[dict] = []
    for (at, title, doc_id, fn) in conn.execute(
        """SELECT DISTINCT ed.created_at, p.title, ed.id, ed.filename
           FROM record r
           JOIN extraction_document ed ON ed.id = r.document_id
           LEFT JOIN paper p ON p.id = ed.paper_id
           WHERE r.dataset_id = %s::uuid
           ORDER BY ed.created_at DESC LIMIT %s""",
        (dataset_id, limit),
    ).fetchall():
        out.append({"kind": "paper_added", "at": at.isoformat() if at else None,
                    "paper": title or fn, "document_id": str(doc_id),
                    "actor": None, "changes": []})

    for (at, status, diff, notes, kind, email, rid, ei, title, doc_id) in conn.execute(
        """SELECT ve.created_at, ve.status, ve.diff, ve.notes, ve.verifier_kind, u.email,
                  r.id, r.entry_index, p.title, r.document_id
           FROM verification_event ve
           JOIN record r ON r.id = ve.record_id
           LEFT JOIN paper p ON p.id = r.paper_id
           LEFT JOIN users u ON u.id = ve.verifier_user_id
           WHERE r.dataset_id = %s::uuid
           ORDER BY ve.created_at DESC LIMIT %s""",
        (dataset_id, limit),
    ).fetchall():
        changes = [
            {"field_path": d.get("field_path"),
             "from": d.get("original_value"), "to": d.get("final_value")}
            for d in (diff if isinstance(diff, list) else [])
            if isinstance(d, dict) and d.get("original_value") != d.get("final_value")
        ]
        out.append({
            "kind": "edited" if _diff_changes_value(diff) else status,
            "at": at.isoformat() if at else None, "paper": title, "entry_index": ei,
            "record_id": str(rid), "document_id": str(doc_id) if doc_id else None,
            "actor": email or kind, "notes": notes, "changes": changes,
        })

    out.sort(key=lambda e: e["at"] or "", reverse=True)
    return out[:limit]


def verify_all_records(conn: psycopg.Connection, dataset_id: str, *, verifier_user_id: str | None,
                       notes: str | None = None) -> dict:
    """Mark every not-yet-verified record of a dataset verified, one verification event
    each (attributed to the caller), so the dataset's credibility badge is earned the same
    way as by clicking through — flagged and already-verified records are left alone."""
    rows = conn.execute(
        """SELECT id::text, verification_status FROM record
           WHERE dataset_id = %s::uuid AND NOT COALESCE(screened_empty, false)""",
        (dataset_id,)).fetchall()
    done = 0
    for rid, status in rows:
        if status in ("verified", "flagged"):
            continue
        verify_record(conn, rid, status="verified", notes=notes or "Marked verified for the whole dataset",
                      verifier_user_id=verifier_user_id, verifier_kind="maintainer")
        done += 1
    return {"verified": done, "total": len(rows),
            "flagged": sum(1 for _, s in rows if s == "flagged")}


def dataset_records(conn: psycopg.Connection, dataset_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT id, paper_id, entry_index, schema_id, field_values, verification_status
           FROM record WHERE dataset_id = %s::uuid AND NOT screened_empty
           ORDER BY paper_id, entry_index""",
        (dataset_id,),
    ).fetchall()
    return [
        {"id": str(rid), "paper_id": str(pid) if pid else None, "entry_index": ei,
         "schema_id": sid, "field_values": fv, "verification_status": vs}
        for (rid, pid, ei, sid, fv, vs) in rows
    ]


def dataset_rows(conn: psycopg.Connection, dataset_ids, *, principal=None,
                 public_only: bool = False, limit: int = 5000) -> list[dict]:
    """Tidy rows for D3 dashboards: one row per record across the given datasets,
    authz-scoped (a row is visible iff its dataset is public OR the principal owns
    it). ``field_values`` is kept nested; the client flattens what each figure
    needs. Paper ``year``/``primary_topic``/``title`` are surfaced as extra columns
    (the two paper-level vars aggregation already special-cases)."""
    ids = [str(x) for x in (dataset_ids or []) if x]
    if not ids:
        return []
    where, params = _record_query({"dataset": ids}, principal, public_only=public_only)
    rows = conn.execute(
        f"""SELECT r.id, r.document_id, r.paper_id, r.dataset_id, r.schema_id,
                   r.verification_status, r.field_values, p.year, p.primary_topic, p.title,
                   r.owner_user_id::text, r.session_id
            FROM record r JOIN paper p ON p.id = r.paper_id
            LEFT JOIN dataset d ON d.id = r.dataset_id
            WHERE {where} AND NOT r.screened_empty
            ORDER BY r.dataset_id, r.paper_id, r.entry_index
            LIMIT %s""",
        (*params, limit),
    ).fetchall()
    out = [
        {"record_id": str(rid), "document_id": str(doc) if doc else None,
         "paper_id": str(pid) if pid else None,
         "dataset_id": str(dsid) if dsid else None, "schema_id": sid,
         "verification_status": vs, "year": yr, "primary_topic": pt,
         "paper_title": title, "field_values": fv, "_own": _owns(principal, owner, sess)}
        for (rid, doc, pid, dsid, sid, vs, fv, yr, pt, title, owner, sess) in rows
    ]
    # a row the principal does not own shows verbatim fields cut to 200 characters (quotes.py)
    return [{k: v for k, v in r.items() if k != "_own"} for r in cap_field_values(conn, out, keep=lambda r: r["_own"])]


def records_provenance(conn: psycopg.Connection, record_ids, *, principal=None,
                       public_only: bool = False) -> list[dict]:
    """Compact provenance for a set of records (powers the figure's data table +
    chart tooltips): document_id, paper, verification, and the record's TOP evidence
    (page + snippet). Authz-scoped exactly like ``dataset_rows`` — records the
    principal can't see are simply omitted; the snippet of a record the principal does
    not own is cut to the public limit."""
    ids = [str(x) for x in (record_ids or []) if x]
    if not ids:
        return []
    vis_sql, vis_params = _visibility_clause(principal, public_only=public_only)
    rows = conn.execute(
        f"""SELECT r.id, r.document_id, r.verification_status, p.title, p.doi, p.year,
                   e.page, e.snippet, e.source, r.owner_user_id::text, r.session_id
            FROM record r JOIN paper p ON p.id = r.paper_id
            LEFT JOIN dataset d ON d.id = r.dataset_id
            LEFT JOIN LATERAL (
                SELECT page, snippet, source FROM evidence_span ev
                WHERE ev.record_id = r.id ORDER BY ord LIMIT 1) e ON true
            WHERE r.id::text = ANY(%s) AND {vis_sql}""",
        (ids, *vis_params),
    ).fetchall()
    return [
        {"record_id": str(rid), "document_id": str(doc) if doc else None,
         "verification_status": vs, "paper_title": title, "doi": doi, "year": yr,
         "page": page, "source": src,
         **(quotes.shorten_item({"snippet": snippet}) if not _owns(principal, owner, sess) else {"snippet": snippet})}
        for (rid, doc, vs, title, doi, yr, page, snippet, src, owner, sess) in rows
    ]


def assign_records_to_dataset(conn: psycopg.Connection, dataset_id: str,
                              record_ids: list[str]) -> int:
    if not record_ids:
        return 0
    with conn.transaction():
        cur = conn.execute(
            "UPDATE record SET dataset_id = %s::uuid WHERE id::text = ANY(%s)",
            (dataset_id, list(record_ids)),
        )
    return cur.rowcount


def assign_document_to_dataset(conn: psycopg.Connection, dataset_id: str,
                               document_id: str) -> int:
    with conn.transaction():
        # Idempotency: a dataset must never hold the SAME PDF twice (a double-clicked Run,
        # a re-upload while the first extraction is still in flight, or two concurrent
        # workers can each mint a fresh document for the same content hash). Serialize
        # same-(dataset, sha) assigns with a txn advisory lock, then skip if another
        # document with this hash is already in the dataset — non-destructive: the newcomer
        # simply stays private in "All my papers" rather than duplicating the paper.
        sha_row = conn.execute(
            "SELECT pdf_sha256, role FROM extraction_document WHERE id = %s::uuid", (document_id,)
        ).fetchone()
        if sha_row and sha_row[1] == "run":
            raise ValueError("a run of a call chain cannot join a dataset; its final document can")
        sha = sha_row[0] if sha_row else None
        if sha:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))",
                         (str(dataset_id), sha))
            dup = conn.execute(
                """SELECT 1 FROM extraction_document d2
                   JOIN record r ON r.document_id = d2.id AND r.dataset_id = %s::uuid
                   WHERE d2.pdf_sha256 = %s AND d2.id <> %s::uuid LIMIT 1""",
                (dataset_id, sha, document_id),
            ).fetchone()
            if dup is not None:
                return 0     # this paper is already in the dataset → skip the duplicate
        cur = conn.execute(
            "UPDATE record SET dataset_id = %s::uuid WHERE document_id = %s::uuid",
            (dataset_id, document_id),
        )
        n = cur.rowcount
        if n == 0:
            # 0-record document → record a "screened, no records" sentinel so the paper is
            # still part of the dataset (coverage/provenance). Skip if one already exists.
            doc = conn.execute(
                "SELECT paper_id, schema_id, owner_user_id, session_id "
                "FROM extraction_document WHERE id = %s::uuid", (document_id,),
            ).fetchone()
            has_sentinel = conn.execute(
                "SELECT 1 FROM record WHERE document_id = %s::uuid AND screened_empty LIMIT 1",
                (document_id,),
            ).fetchone()
            if doc is not None and has_sentinel is None:
                conn.execute(
                    """INSERT INTO record (id, document_id, paper_id, dataset_id, schema_id,
                            entry_index, field_values, verification_status, screened_empty,
                            owner_user_id, session_id)
                       VALUES (%s, %s::uuid, %s, %s::uuid, %s, 0, %s, 'unverified', true, %s, %s)""",
                    (_new_id(), document_id, doc[0], dataset_id, doc[1], Json({}), doc[2], doc[3]),
                )
                n = 1
    return n


def replace_document_in_dataset(conn: psycopg.Connection, dataset_id: str, old_document_id: str,
                                new_document_id: str) -> int:
    """A paper re-extracted (under a newer contract, say): the new document takes the old one's
    place in the dataset. The old document and its verification events stay in "All my papers";
    only its records leave the dataset. Serialised like ``assign_document_to_dataset``."""
    with conn.transaction():
        sha_row = conn.execute("SELECT pdf_sha256 FROM extraction_document WHERE id = %s::uuid", (new_document_id,)).fetchone()
        sha = sha_row[0] if sha_row else None
        if sha:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))", (str(dataset_id), sha))
        conn.execute("UPDATE record SET dataset_id = NULL WHERE document_id = %s::uuid AND dataset_id = %s::uuid",
                     (old_document_id, dataset_id))
    return assign_document_to_dataset(conn, dataset_id, new_document_id)


def documents_by_hashes(conn: psycopg.Connection, hashes: list[str], *,
                        owner_user_id: str | None = None,
                        session_id: str | None = None,
                        schema_id: str | None = None,
                        preset_id: str | None = None) -> dict[str, list[dict]]:
    """For each pdf_sha256 in ``hashes``, the caller's existing documents with that exact
    content hash that are STILL LIVE IN A DATASET under the given preset — powers the
    "already extracted" warning when adding papers. A duplicate is the SAME PDF, extracted
    with the SAME preset (pass ``schema_id``; None matches any), whose real (non-screened)
    records currently belong to a live dataset. Deliberately does NOT flag papers that are
    merely cached: after ``delete_dataset`` discards a paper's records (leaving only its
    cached PDF), or when re-extracting under a different preset, the paper is no longer a
    duplicate, so a from-scratch rebuild is clean. Scoped to the principal (owner or session);
    returns ``{sha: [{document_id, filename, created_at, n_records}]}`` newest first."""
    hs = [h for h in (hashes or []) if h]
    if not hs or (owner_user_id is None and session_id is None):
        return {}
    # ``preset_id`` matches EVERY version of that preset (and the ids it was renamed from):
    # re-running the same PDF through a re-versioned preset is still a duplicate.
    bases: list[str] | None = None
    if preset_id:
        from . import presets_legacy
        pid = presets_legacy.resolve_id(preset_id)
        bases = [pid] + [old for old, new in presets_legacy.LEGACY_IDS.items() if new == pid]
    # JOIN (not LEFT JOIN) record + dataset so only papers with real records in a still-
    # existing dataset surface. record.dataset_id has no FK, so JOIN dataset (not just
    # dataset_id IS NOT NULL) is required to exclude dangling links to deleted datasets.
    rows = conn.execute(
        """SELECT d.pdf_sha256, d.id, d.filename, d.created_at, count(r.id) AS n_records
           FROM extraction_document d
           JOIN record  r  ON r.document_id = d.id AND NOT COALESCE(r.screened_empty, false)
           JOIN dataset ds ON ds.id = r.dataset_id
           WHERE d.role <> 'run' AND d.pdf_sha256 = ANY(%s)
             AND (%s::text IS NULL OR d.schema_id = %s)
             AND (%s::text[] IS NULL OR split_part(d.schema_id, '@', 1) = ANY(%s::text[]))
             AND ((%s::text IS NOT NULL AND d.owner_user_id::text = %s)
               OR (%s::text IS NOT NULL AND d.session_id = %s AND d.owner_user_id IS NULL))
           GROUP BY d.id
           ORDER BY d.created_at DESC""",
        (hs, schema_id, schema_id, bases, bases, owner_user_id, owner_user_id, session_id, session_id),
    ).fetchall()
    out: dict[str, list[dict]] = {}
    for sha, did, fn, created, nrec in rows:
        out.setdefault(sha, []).append({
            "document_id": str(did), "filename": fn,
            "created_at": created.isoformat() if created else None, "n_records": nrec})
    return out


def set_field_across_records(conn: psycopg.Connection, document_id: str, key: str, value,
                             *, verifier_user_id: str | None = None,
                             verifier_kind: str = "maintainer") -> int:
    """Set ``field_values[key] = value`` on EVERY data record of a document — used when a
    coder edits a study-constant field once and it must apply to all entries. Logs a
    verification_event per changed record (so it appears as a correction). Returns #changed."""
    rows = conn.execute(
        "SELECT id, field_values FROM record "
        "WHERE document_id = %s::uuid AND NOT screened_empty", (document_id,),
    ).fetchall()
    n = 0
    with conn.transaction():
        for rid, fv in rows:
            fv = dict(fv or {})
            old = fv.get(key)
            if old == value:
                continue
            fv[key] = value
            conn.execute("UPDATE record SET field_values = %s WHERE id = %s", (Json(fv), rid))
            conn.execute(
                """INSERT INTO verification_event
                     (id, record_id, verifier_user_id, verifier_kind, status, diff, notes)
                   VALUES (%s::uuid, %s::uuid, %s::uuid, %s, 'corrected', %s, NULL)""",
                (_new_id(), str(rid), verifier_user_id, verifier_kind,
                 Json([{"field_path": key, "original_value": old, "final_value": value}])))
            n += 1
    return n


_PAPER_EDIT_COLS = ("title", "year", "journal", "authors")


def update_paper_fields(conn: psycopg.Connection, paper_id: str, fields: dict) -> dict | None:
    """Update an allowlisted subset of the paper record (title/year/journal/authors) — the
    editable Study-info identity fields. Returns the updated paper dict, or None if nothing
    to change. NOTE: the paper row is DOI-deduped, so this corrects title/year for every
    document sharing the paper (intended)."""
    cols = {k: v for k, v in (fields or {}).items() if k in _PAPER_EDIT_COLS}
    if not cols:
        return None
    sets, vals = [], []
    for k, v in cols.items():
        sets.append(f"{k} = %s")
        vals.append(Json(v) if k == "authors" else v)
    vals.append(str(paper_id))
    with conn.transaction():
        conn.execute(f"UPDATE paper SET {', '.join(sets)} WHERE id = %s::uuid", vals)
    row = conn.execute(
        "SELECT id, title, doi, year, journal, authors FROM paper WHERE id = %s::uuid",
        (str(paper_id),),
    ).fetchone()
    if row is None:
        return None
    return {"id": str(row[0]), "title": row[1], "doi": row[2], "year": row[3],
            "journal": row[4], "authors": row[5]}


def paper_edit(raw: dict, fields: dict | None, patch: list | None) -> list[dict]:
    """Apply an edit of declared paper-level fields to ``raw`` (the paper metadata as stored), in
    place, and return its diff. ``fields`` replaces whole values (a table with a row added or
    removed); ``patch`` (``[{field_path, value}]``, a path inside the metadata: ``statements[2].text``)
    sets single cells and leaves every other cell as stored, so two saves that cross on the wire
    both land. A row the stored table does not have is an error (``contract.set_path``)."""
    diff = []
    fields = copy.deepcopy(fields or {})
    contract.ensure_row_ids(fields)                           # a table row added by hand gets its permanent id
    for name, value in fields.items():
        if raw.get(name) == value:
            continue
        diff.append({"field_path": f"paper_metadata.{name}", "original_value": contract.strip_row_ids(raw.get(name)),
                     "final_value": contract.strip_row_ids(value)})
        raw[name] = value
    for p in patch or []:
        if not isinstance(p, dict) or not p.get("field_path"):
            raise ValueError("a patch names a field_path and a value")
        path, value = str(p["field_path"]), p.get("value")
        cur: Any = raw
        for tok in contract.path_tokens(path):
            cur = (cur[tok] if isinstance(cur, list) and isinstance(tok, int) and 0 <= tok < len(cur)
                   else cur.get(tok) if isinstance(cur, dict) and not isinstance(tok, int) else None)
        contract.set_path(raw, path, value)
        if cur != value:
            diff.append({"field_path": f"paper_metadata.{path}", "original_value": contract.strip_row_ids(cur),
                         "final_value": contract.strip_row_ids(value)})
    return diff


def paper_fields_changed(diff: list[dict]) -> list[str]:
    """The declared fields a paper edit's diff touches, each once, in order."""
    names = [str(contract.path_tokens(d["field_path"].split(".", 1)[1])[0]) for d in diff]
    return list(dict.fromkeys(names))


def set_paper_metadata_fields(conn: psycopg.Connection, document_id: str, fields: dict | None, *,
                              patch: list | None = None,
                              verifier_user_id: str | None = None,
                              verifier_kind: str = "maintainer") -> dict:
    """Correct declared paper-level fields (``paper_metadata.<name>``) of ONE document, logging
    a document-level ``corrected`` event with the diff — same audit trail as a record edit,
    minus a record. ``fields`` replaces whole values, ``patch`` sets single cells on the metadata
    as stored (``paper_edit``), under a row lock: two cell saves arriving together both land.
    Returns {"paper_metadata", "changed": [names]}."""
    with conn.transaction():
        row = conn.execute("SELECT paper_metadata_raw FROM extraction_document WHERE id = %s::uuid FOR NO KEY UPDATE",
                           (document_id,)).fetchone()
        if row is None:
            raise KeyError(document_id)
        raw = copy.deepcopy(row[0]) if isinstance(row[0], dict) else {}
        diff = paper_edit(raw, fields, patch)
        if diff:
            conn.execute("UPDATE extraction_document SET paper_metadata_raw = %s WHERE id = %s::uuid",
                         (Json(raw), document_id))
            conn.execute(
                """INSERT INTO verification_event
                     (id, record_id, document_id, verifier_user_id, verifier_kind, status, diff)
                   VALUES (%s::uuid, NULL, %s::uuid, %s::uuid, %s, 'corrected', %s)""",
                (_new_id(), document_id, verifier_user_id, verifier_kind, Json(diff)))
    return {"paper_metadata": raw, "changed": paper_fields_changed(diff)}


def delete_document(conn: psycopg.Connection, document_id: str, *, _group: bool = False) -> dict:
    """Delete a document — cascades its records/evidence/confidence (FK ON DELETE
    CASCADE) — then its stored PDF + page images. Returns {"deleted": n}. A chain's final
    document also deletes its runs; a run alone is refused (``{"refused": "run"}``) unless
    the group is being taken down (``_group``).

    The blob cleanup is BEST-EFFORT. It runs after the row is already gone, so raising
    here would report a failure for a delete that actually happened (and the local
    backend can't fail at all, which is why this only ever bit the S3/R2 one). An
    unreachable bucket or a token without DeleteObject leaves orphaned blobs — a leak to
    log, not a reason to 500 the caller."""
    if not _is_uuid(document_id):
        return {"deleted": 0}
    from . import pdf_utils, storage
    meta = conn.execute("SELECT role, group_id::text, chain FROM extraction_document WHERE id = %s::uuid",
                        (document_id,)).fetchone()
    if meta is None:
        return {"deleted": 0}
    role, group_id, chain_doc = meta
    n_calls = len((chain_doc or {}).get("calls") or []) if isinstance(chain_doc, dict) else 0
    if role == "run" and not _group:
        return {"deleted": 0, "refused": "run"}
    if role != "run" and group_id:
        # the runs go with the reviewed document (their quotes are what its evidence traces to)
        for (run_id,) in conn.execute(
                "SELECT id::text FROM extraction_document WHERE group_id = %s::uuid AND role = 'run' AND id <> %s::uuid",
                (group_id, document_id)).fetchall():
            delete_document(conn, run_id, _group=True)
    # The page count has to be read BEFORE the row goes away: it turns the page images
    # into an explicit key list, so the cleanup never has to enumerate the bucket.
    # ListObjectsV2 is the first thing to break on an S3-compatible backend, and a
    # delete that can't list is a delete that leaks every page image.
    # The rendered count is the records' extraction.n_pages (the whole paper, up to the render
    # limit); the parsed text layer covers only the pages a model is shown, so it is the floor.
    prow = conn.execute(
        "SELECT GREATEST(COALESCE(max(pd.n_pages), 0), "
        "                COALESCE(max((r.extraction->>'n_pages')::int), 0)) "
        "FROM extraction_document d "
        "LEFT JOIN parsed_document pd ON pd.pdf_sha256 = d.pdf_sha256 "
        "LEFT JOIN record r ON r.document_id = d.id WHERE d.id = %s::uuid",
        (document_id,),
    ).fetchone()
    n_pages = min(int(prow[0]), pdf_utils.MAX_RENDER_PAGES) if prow and prow[0] else 0

    with conn.transaction():
        cur = conn.execute("DELETE FROM extraction_document WHERE id = %s::uuid", (document_id,))
    deleted = cur.rowcount
    orphaned = False
    if deleted:
        store = storage.get_store()
        pages = [storage.page_image_key(document_id, i) for i in range(1, n_pages + 1)]
        # Two independent calls: losing the PDF must not skip the page images. Fall back
        # to prefix deletion only when the page count is unknown (no cached parse).
        # a run owns no PDF or page images (they are the final's); a chain's final also holds
        # its per-call texts and trace — as explicit keys, never a prefix sweep
        ops = ([("pdf", lambda: store.delete(storage.pdf_key(document_id)))] if role != "run" else []) \
            + [("raw", lambda: store.delete(storage.raw_key(document_id)))] \
            + ([("pages", (lambda: store.delete_keys(pages)) if pages
                         else (lambda: store.delete_prefix(f"pages/{document_id}/")))] if role != "run" else []) \
            + ([("chain", lambda: store.delete_keys([storage.call_raw_key(document_id, i) for i in range(n_calls)]
                                                    + [storage.chain_key(document_id)]))] if n_calls else [])
        for label, op in ops:
            try:
                op()
            except Exception as exc:      # noqa: BLE001 - any backend error; the row is gone
                orphaned = True
                _log.warning("delete_document %s: %s blobs left orphaned: %s",
                             document_id, label, exc)
    return {"deleted": deleted, "blobs_orphaned": orphaned}


def document_role(conn: psycopg.Connection, document_id: str) -> str | None:
    """``final`` | ``run`` | None (no such document)."""
    if not _is_uuid(document_id):
        return None
    r = conn.execute("SELECT role FROM extraction_document WHERE id = %s::uuid", (document_id,)).fetchone()
    return (r[0] or "final") if r else None


def chain_group(conn: psycopg.Connection, document_id: str) -> dict | None:
    """The call-chain group a document belongs to: its final and its runs in pass order.
    None for a document outside any chain."""
    if not _is_uuid(document_id):
        return None
    g = conn.execute("SELECT group_id::text FROM extraction_document WHERE id = %s::uuid", (document_id,)).fetchone()
    if not g or not g[0]:
        return None
    rows = conn.execute(
        """SELECT d.id::text, d.role, d.pass_index, d.chain, d.created_at, d.issues,
                  (SELECT count(*) FROM record r WHERE r.document_id = d.id AND NOT COALESCE(r.screened_empty, false))
           FROM extraction_document d WHERE d.group_id = %s::uuid
           ORDER BY (d.role = 'final'), d.pass_index""",
        (g[0],)).fetchall()
    final = next((r for r in rows if r[1] != "run"), None)
    return {"group_id": g[0],
            "final_id": final[0] if final else None,
            "chain": final[3] if final else None,
            "runs": [{"document_id": r[0], "pass_index": r[2], "label": f"r{(r[2] or 0) + 1}",
                      "created_at": r[4].isoformat() if r[4] else None,
                      "n_records": int(r[6] or 0), "issues": r[5] or []}
                     for r in rows if r[1] == "run"]}


def pdf_document_id(conn: psycopg.Connection, document_id: str) -> str | None:
    """The document whose stored PDF and page images serve ``document_id``: itself for a
    final (or any document outside a chain), the group's final for a run."""
    if not _is_uuid(document_id):
        return None
    r = conn.execute(
        """SELECT CASE WHEN d.role = 'run' THEN
                    (SELECT f.id::text FROM extraction_document f
                     WHERE f.group_id = d.group_id AND f.role <> 'run' LIMIT 1)
                  ELSE d.id::text END
           FROM extraction_document d WHERE d.id = %s::uuid""", (document_id,)).fetchone()
    return (r[0] or document_id) if r else None


def delete_group(conn: psycopg.Connection, group_id: str) -> int:
    """Remove every document of a call-chain group (a chain that failed before its final
    existed must leave no orphan runs behind). Returns the number of rows deleted."""
    if not _is_uuid(group_id):
        return 0
    n = 0
    for (did,) in conn.execute("SELECT id::text FROM extraction_document WHERE group_id = %s::uuid",
                               (group_id,)).fetchall():
        n += delete_document(conn, did, _group=True).get("deleted", 0)
    return n


def delete_record(conn: psycopg.Connection, record_id: str) -> dict:
    """Delete a single record/finding (evidence + confidence + verification events
    cascade via FK ON DELETE CASCADE). Returns {"deleted": n}.

    If this was the LAST real (non-screened) record of a paper that belongs to a dataset —
    e.g. a reviewer deleted every entry as out-of-scope — the paper would silently drop out
    of the dataset. Instead we leave a "screened, no records" sentinel so the paper stays in
    the dataset marked as having no extracts (coverage/provenance is preserved)."""
    if not _is_uuid(record_id):
        return {"deleted": 0}
    with conn.transaction():
        row = conn.execute(
            "SELECT document_id, dataset_id FROM record WHERE id = %s::uuid", (record_id,)
        ).fetchone()
        cur = conn.execute("DELETE FROM record WHERE id = %s::uuid", (record_id,))
        deleted = cur.rowcount
        if deleted and row and row[1] is not None:
            document_id, dataset_id = str(row[0]), str(row[1])
            remaining = conn.execute(
                "SELECT 1 FROM record WHERE document_id = %s::uuid AND dataset_id = %s::uuid "
                "AND NOT COALESCE(screened_empty, false) LIMIT 1", (document_id, dataset_id),
            ).fetchone()
            has_sentinel = conn.execute(
                "SELECT 1 FROM record WHERE document_id = %s::uuid AND dataset_id = %s::uuid "
                "AND screened_empty LIMIT 1", (document_id, dataset_id),
            ).fetchone()
            if remaining is None and has_sentinel is None:
                doc = conn.execute(
                    "SELECT paper_id, schema_id, owner_user_id, session_id "
                    "FROM extraction_document WHERE id = %s::uuid", (document_id,),
                ).fetchone()
                if doc is not None:
                    conn.execute(
                        """INSERT INTO record (id, document_id, paper_id, dataset_id, schema_id,
                                entry_index, field_values, verification_status, screened_empty,
                                owner_user_id, session_id)
                           VALUES (%s, %s::uuid, %s, %s::uuid, %s, 0, %s, 'unverified', true, %s, %s)""",
                        (_new_id(), document_id, doc[0], dataset_id, doc[1], Json({}), doc[2], doc[3]),
                    )
    return {"deleted": deleted}


def add_record(conn: psycopg.Connection, document_id: str, *,
               field_values: dict | None = None, session_id: str | None = None,
               owner_user_id: str | None = None) -> dict:
    """Add a manual record/finding to a document. Inherits paper_id + schema_id from
    the document and dataset_id from a sibling record (the "screened — no records" sentinel
    counts as one); entry_index = max + 1 over the real records. A paper kept in its dataset as
    screened gets its first real record here, so the sentinel retires in the same transaction
    (``delete_record`` mints it again when the last real record goes)."""
    doc = conn.execute(
        "SELECT paper_id, schema_id FROM extraction_document WHERE id = %s::uuid",
        (document_id,)).fetchone()
    if doc is None:
        raise KeyError(document_id)
    paper_id, schema_id = doc
    sib = conn.execute(
        "SELECT dataset_id FROM record WHERE document_id = %s::uuid AND dataset_id IS NOT NULL LIMIT 1",
        (document_id,)).fetchone()
    dataset_id = sib[0] if sib else None
    next_ei = conn.execute(
        "SELECT coalesce(max(entry_index), -1) + 1 FROM record WHERE document_id = %s::uuid "
        "AND NOT COALESCE(screened_empty, false)",
        (document_id,)).fetchone()[0]
    rid = _new_id()
    with conn.transaction():
        conn.execute(
            "DELETE FROM record WHERE document_id = %s::uuid AND COALESCE(screened_empty, false)",
            (document_id,))
        conn.execute(
            """INSERT INTO record
                 (id, document_id, paper_id, dataset_id, schema_id, entry_index,
                  field_values, session_id, owner_user_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::uuid)""",
            (rid, document_id, paper_id, dataset_id, schema_id, next_ei,
             Json(field_values or {}), session_id, owner_user_id),
        )
    return get_record(conn, rid)


def delete_dataset(conn: psycopg.Connection, dataset_id: str) -> dict:
    """Delete a dataset and DISCARD its extraction records — they were this dataset's data
    (deleting them cascades their evidence/confidence/verification via FK). Each paper's
    cached PDF is KEPT: the extraction_document + stored PDF survive, so the paper stays in
    "All my papers" and can be re-extracted into another dataset. A record belongs to at
    most one dataset, so this only removes the records that were in THIS one. Returns the
    dataset + record delete counts."""
    with conn.transaction():
        # a workflow dataset (the row its linked datasets hang from) takes nothing with it: the
        # members keep their records and become plain datasets of their own preset again
        conn.execute("""UPDATE dataset SET group_id = NULL, group_role = NULL, workflow = NULL, updated_at = now()
                        WHERE group_id = %s::uuid AND id <> %s::uuid
                          AND EXISTS (SELECT 1 FROM dataset p WHERE p.id = %s::uuid AND p.group_id = p.id)""",
                     (dataset_id, dataset_id, dataset_id))
        rec = conn.execute("DELETE FROM record WHERE dataset_id = %s::uuid", (dataset_id,))
        cur = conn.execute("DELETE FROM dataset WHERE id = %s::uuid", (dataset_id,))
    return {"deleted": cur.rowcount, "records_deleted": rec.rowcount}


def delete_user_data(conn: psycopg.Connection, user_id: str) -> dict:
    """Account deletion (GDPR): delete every document the user owns (cascades their
    records/evidence + removes the stored PDFs/page images), their datasets, then the
    user row (cascades sessions). Returns counts."""
    doc_ids = [str(r[0]) for r in conn.execute(
        "SELECT id FROM extraction_document WHERE owner_user_id = %s::uuid", (user_id,)).fetchall()]
    ds_ids = [str(r[0]) for r in conn.execute(
        "SELECT id FROM dataset WHERE owner_user_id = %s::uuid", (user_id,)).fetchall()]
    for did in doc_ids:
        delete_document(conn, did)          # DB cascade + storage blobs
    for dsid in ds_ids:
        delete_dataset(conn, dsid)
    with conn.transaction():
        conn.execute("DELETE FROM personal_preset WHERE owner_user_id = %s::uuid", (user_id,))
        conn.execute("DELETE FROM dashboard WHERE owner_user_id = %s::uuid", (user_id,))
        conn.execute("DELETE FROM workflow_run WHERE started_by = %s::uuid", (user_id,))
        conn.execute("DELETE FROM users WHERE id = %s::uuid", (user_id,))   # cascades sessions
    return {"documents": len(doc_ids), "datasets": len(ds_ids)}


def dataset_records_all_owned(conn: psycopg.Connection, dataset_id: str, principal) -> bool:
    """True iff every record in the dataset is owned by the principal (an empty
    dataset → True). Gate for publishing — never publish another user's records."""
    rows = conn.execute(
        "SELECT owner_user_id::text, session_id FROM record WHERE dataset_id = %s::uuid",
        (dataset_id,)).fetchall()
    return all(_owns(principal, o, s) for (o, s) in rows)


def rename_dataset(conn: psycopg.Connection, dataset_id: str, title: str) -> dict:
    """Retitle a dataset. Returns {"updated": n, "title": t}.

    The SLUG deliberately does not follow. It was minted from the original title at
    creation and is the dataset's published identity — ``github_publish`` writes to
    ``datasets/<slug>/``, so regenerating it would strand the already-published copy in
    the repo under its old directory and open the next PR against a new one. Titles are
    labels; slugs are addresses. ``search_tsv`` is a generated column, so the catalogue
    picks the new title up on its own.
    """
    title = (title or "").strip()
    if not title:
        raise ValueError("title must not be empty")
    with conn.transaction():
        cur = conn.execute(
            "UPDATE dataset SET title = %s, updated_at = now() WHERE id = %s::uuid",
            (title, dataset_id))
    return {"updated": cur.rowcount, "title": title}


def set_dataset_visibility(conn: psycopg.Connection, dataset_id: str, visibility: str) -> dict:
    """Public without a GitHub copy is the legacy 'published' (listed, no link); the app's
    publish flow overrides the status to 'pending' when it opens a pull request.

    Private = UNLIST here: the page stops being served and the catalogue drops it, and
    ``catalogue`` is cleared so the hourly sync does not list it again. The publish status
    is left alone — a copy that reached the datasets repository is in git history and in
    every fork; nothing here can unpublish it, and pretending otherwise would mislead."""
    with conn.transaction():
        cur = conn.execute(
            """UPDATE dataset SET visibility = %s, updated_at = now(),
                      publish_status = CASE WHEN %s = 'public' THEN COALESCE(publish_status, 'published')
                                            WHEN publish_status IN ('pending', 'published') THEN publish_status
                                            ELSE 'draft' END,
                      catalogue = CASE WHEN %s = 'public' THEN catalogue ELSE false END
               WHERE id = %s::uuid""",
            (visibility, visibility, visibility, dataset_id))
    return {"updated": cur.rowcount, "visibility": visibility}


# ── personal presets (user-owned presets, alongside datasets & analyses) ──────────
# Resolved by id GLOBALLY (get_personal_preset) so the worker/persist path can build a
# schema grammar without a principal; the picker (list_personal_presets) is principal
# scoped. Shape mirrors a file preset so presets.get()/emit_schema_row() treat both alike.

def _preset_meta_from_row(r) -> dict:
    return {"id": r[0], "owner_user_id": r[1], "session_id": r[2], "visibility": r[3],
            "title": r[4], "tagline": r[5], "description": r[6], "mode": r[7],
            "prompt": r[8], "sub_views": r[9], "template_params": r[10],
            "accent_color": r[11], "created_at": r[12].isoformat() if r[12] else None,
            "spec": r[13],                       # the format-2 document (None for old rows)
            "base_preset_id": r[14], "params": r[15],   # set on a saved setup (sub-preset)
            "brand": r[16],                             # product surface it was created on
            "source": "personal"}


_PRESET_COLS = ("id, owner_user_id::text, session_id, visibility, title, tagline, "
                "description, mode, prompt, sub_views, template_params, accent_color, created_at, spec, "
                "base_preset_id, params, brand")


def create_personal_preset(conn: psycopg.Connection, *, title: str, prompt: str,
                           tagline: str | None = None, description: str | None = None,
                           mode: str = "extraction", sub_views=None, template_params=None,
                           accent_color: str | None = None, owner_user_id: str | None = None,
                           session_id: str | None = None, visibility: str = "private",
                           preset_id: str | None = None, spec: dict | None = None,
                           base_preset_id: str | None = None, params: dict | None = None,
                           brand: str | None = None) -> dict:
    pid = preset_id or f"{_slugify(title)}-{_new_id()[:8]}"
    with conn.transaction():
        conn.execute(
            """INSERT INTO personal_preset
                 (id, owner_user_id, session_id, visibility, title, tagline, description,
                  mode, prompt, sub_views, template_params, accent_color, spec,
                  base_preset_id, params, brand, updated_at)
               VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())""",
            (pid, owner_user_id, session_id, visibility, title, tagline, description, mode,
             prompt, Json(sub_views) if sub_views is not None else None,
             Json(template_params) if template_params is not None else None, accent_color,
             Json(spec) if spec is not None else None,
             base_preset_id, Json(params) if params is not None else None, brand),
        )
    return get_personal_preset(conn, pid)


def get_personal_preset(conn: psycopg.Connection, preset_id: str) -> dict | None:
    """Resolve a personal preset by id — GLOBAL (no principal): resolution must work in
    the worker/persist path. Callers gate visibility separately where it matters."""
    r = conn.execute(
        f"SELECT {_PRESET_COLS} FROM personal_preset WHERE id = %s", (preset_id,)).fetchone()
    return _preset_meta_from_row(r) if r else None


def list_personal_presets(conn: psycopg.Connection, *, owner_user_id: str | None = None,
                          session_id: str | None = None, owned_only: bool = False,
                          brand: str | None = None) -> list[dict]:
    """Personal presets visible to the principal. owned_only → just theirs (My Workspace);
    else theirs + everyone's public (the extract picker). A public preset is listed on the
    product surface it was created on (``brand``; rows without one show everywhere); the
    owner sees their own presets on every surface."""
    public = "" if owned_only else "(visibility = 'public' AND (brand IS NULL OR %s::text IS NULL OR brand = %s::text)) OR "
    args = () if owned_only else (brand, brand)
    rows = conn.execute(
        f"""SELECT {_PRESET_COLS} FROM personal_preset
            WHERE {public}(%s::text IS NOT NULL AND owner_user_id::text = %s::text)
               OR (%s::text IS NOT NULL AND session_id = %s::text AND owner_user_id IS NULL)
            ORDER BY created_at DESC""",
        (*args, owner_user_id, owner_user_id, session_id, session_id),
    ).fetchall()
    return [_preset_meta_from_row(r) for r in rows]


def is_preset_owner(conn: psycopg.Connection, preset_id: str, principal) -> bool:
    r = conn.execute(
        "SELECT owner_user_id::text, session_id FROM personal_preset WHERE id = %s",
        (preset_id,)).fetchone()
    return r is not None and _owns(principal, r[0], r[1])


def update_personal_preset(conn: psycopg.Connection, preset_id: str, **fields) -> dict | None:
    allowed = {"title", "tagline", "description", "mode", "prompt", "sub_views",
               "template_params", "accent_color", "visibility", "spec", "params"}
    sets, vals = [], []
    for k, v in fields.items():
        if k not in allowed or v is None:
            continue
        vals.append(Json(v) if k in ("sub_views", "template_params", "spec", "params") else v)
        sets.append(f"{k} = %s")
    if sets:
        sets.append("updated_at = now()")
        with conn.transaction():
            conn.execute(f"UPDATE personal_preset SET {', '.join(sets)} WHERE id = %s",
                         (*vals, preset_id))
    return get_personal_preset(conn, preset_id)


def delete_personal_preset(conn: psycopg.Connection, preset_id: str) -> dict:
    with conn.transaction():
        cur = conn.execute("DELETE FROM personal_preset WHERE id = %s", (preset_id,))
    return {"deleted": cur.rowcount}


def set_preset_visibility(conn: psycopg.Connection, preset_id: str, visibility: str) -> dict:
    with conn.transaction():
        cur = conn.execute(
            "UPDATE personal_preset SET visibility = %s, updated_at = now() WHERE id = %s",
            (visibility, preset_id))
    return {"updated": cur.rowcount, "visibility": visibility}


def promote_dataset_preset(conn: psycopg.Connection, dataset_id: str, principal=None) -> str | None:
    """When a dataset is published (made public), flip its personal preset to public too
    so others can use it. Only promotes a DB preset the principal OWNS. Returns the
    promoted preset id, or None if there was nothing to promote (file preset / not owned)."""
    row = conn.execute("SELECT schema_id FROM dataset WHERE id = %s::uuid", (dataset_id,)).fetchone()
    if not row or not row[0]:
        return None
    preset_id = str(row[0]).split("@")[0]
    if get_personal_preset(conn, preset_id) is None:
        return None                                  # a file preset (already global) — nothing to do
    if principal is not None and not is_preset_owner(conn, preset_id, principal):
        return None                                  # don't publish someone else's private preset
    set_preset_visibility(conn, preset_id, "public")
    return preset_id


def records_for_paper(conn: psycopg.Connection, paper_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT r.id, r.entry_index, r.schema_id, r.field_values, r.verification_status
           FROM record r JOIN extraction_document d ON d.id = r.document_id
           WHERE r.paper_id = %s AND d.role <> 'run' ORDER BY r.entry_index""",
        (paper_id,),
    ).fetchall()
    return [
        {"id": str(rid), "entry_index": ei, "schema_id": sid,
         "field_values": fv, "verification_status": vs}
        for (rid, ei, sid, fv, vs) in rows
    ]
