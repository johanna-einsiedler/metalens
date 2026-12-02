"""Deterministic steps shared by the pipeline and Metalens.

| compute | pipeline source | produces | reads |
|---|---|---|---|
| headlines | s11 `claim_chain_headlines.py`: a regression is a headline when at least one `main` estimate of a stated claim links to it | fields on the tables | the claims documents |
| (grade) | s18 `grade.py`: the reproduced values against the published cells at half the last printed digit, sign never ignored, a whole-table rescaling detected and recorded | not a Metalens compute and nothing of it is uploaded: the re-estimation stays in the repository | — |
| assemble | `metalens/sync/export.py` (the conversion of an extraction + claim files into the import shapes) | document | extract_session, stated_claims, claim_map — once the passes exist (plan step 5) |
| blind | s13 `blind.py` (`BLIND_POLICY` by row type; the leak test needs the package, so it stays in the pipeline) | document | — (plan step 3) |

The pipeline and Metalens hold the same regression in two shapes. The pipeline's
(``pipeline/schema.py``): ``regression_id`` is ``<artid>::<table>::<panel>::<column>``, ``cells``
carry ``row_index``, ``row_type``, ``raw_text``, ``numeric_value``, ``row_label``; a reproduced
target (``reproduce/<artid>.result.json``) has ``status``, ``method``, ``reason``, ``n_obs`` and
``cells`` with ``row_index`` and ``numeric_value``. The Metalens shape (the import preset
``econ-regression-tables``, written by ``sync/export.py``) is the same with the ``<artid>::``
prefix stripped. The functions below take plain dicts of either shape, so the stage script, the
export and the Metalens compute call the same code: ``grade_regressions`` is the whole of
``grade.py``'s cell comparison, ``headline_links`` the whole of ``claim_chain_headlines.py``'s
per-paper rule.

Nothing of the re-estimation goes to Metalens (J.E., 2026-12-01: its values are no Metalens
dataset; 2026-12-02: its verdict is not on the tables either). ``grade_regressions`` is here
because the stage script s18 calls it, not because Metalens does.

A Metalens compute takes the engine's ``ComputeContext``: ``ctx.record`` is the document it
edits (``{document_id, records: [{id, entry_index, field_values}], paper_metadata}``),
``ctx.read(step)`` the document of the data step it reads in the same shape, ``ctx.params``
its parameters; it returns ``{records: {record id: {field: value}}, paper: {field: value},
findings: [...]}`` and the engine writes every edit through the audited path.
"""
from __future__ import annotations

import math
import re
import statistics

# ── what the re-estimation sees withheld (schema.BLIND_POLICY, by row type) ────────────────
# The published cells the agent must reproduce. N is kept (it identifies the regression), the
# Yes/No markers and panel headers are structure, not results.
BLIND_POLICY: dict[str, bool] = {
    "coefficient": True, "se": True, "p_value": True, "ci": True, "t_stat": True,
    "statistic_r2": True, "statistic_f": True, "statistic_other": True,
    "statistic_n_obs": False, "string": False, "panel_header": False,
}

# ── grading (s18) ──────────────────────────────────────────────────────────────────────────
# A ratio counts as a clean power of ten when its log10 is this close to a nonzero integer:
# 0.15 admits 10x / 100x / 1000x mismatches while rejecting the merely similar.
SCALE_LOG_TOL = 0.15
SCALE_MIN_CELLS = 4          # never infer a rescaling from one or two cells
PCT_BANDS = (0.001, 0.01, 0.05, 0.10)   # secondary "how close" bands, reported beside the verdict


def printed_tolerance(raw_text: str | None, value: float) -> float:
    """Half of the last printed digit. '0.033' -> 0.0005; '1,234' -> 0.5."""
    s = (raw_text or "").replace(",", "")
    m = re.search(r"\.(\d+)", s)
    if m:
        return 0.5 * 10 ** (-len(m.group(1)))
    if re.search(r"\d", s):
        return 0.5
    # No printed form to read: fall back to the value's own magnitude.
    return max(abs(value) * 1e-4, 1e-9)


def detect_scale(pairs: list[tuple[float, float]]) -> tuple[float, str]:
    """(factor, note) from (published, reproduced) pairs. 1.0 when none found."""
    ratios = [r / p for p, r in pairs
              if p not in (0.0, None) and r not in (0.0, None)
              and math.isfinite(p) and math.isfinite(r)]
    if len(ratios) < SCALE_MIN_CELLS:
        return 1.0, ""
    med = statistics.median(ratios)
    if med <= 0 or not math.isfinite(med):
        return 1.0, ""
    lg = math.log10(med)
    n = round(lg)
    if n != 0 and abs(lg - n) <= SCALE_LOG_TOL:
        return 10.0 ** n, f"reproduced values are 10^{n} x published"
    return 1.0, ""


def grade_regressions(truth: list[dict], targets: list[dict], *, cls_of: dict[str, str] | None = None,
                      apply_scale: bool = True) -> dict:
    """The cell comparison of ``grade.py``, on plain dicts: ``truth`` the published regressions
    (``regression_id``, ``cells``), ``targets`` the reproduced ones (``regression_id``, ``status``,
    ``method``, ``reason``, ``n_obs``, ``cells``), ``cls_of`` the result class per regression id
    (``unclassified`` when absent). A positional join on ``(regression_id, row_index)``; a
    withheld cell (``BLIND_POLICY``) with a published number is graded, the rest is not.

    Returns ``{"factor", "scale_note", "rows": [one per graded cell], "per_reg": {id: {...}}}``
    — the rows and the per-regression dicts exactly as ``grade.py`` writes them."""
    cls_of = cls_of or {}
    by_id = {r["regression_id"]: r for r in truth}

    # Pass 1: collect comparable pairs so scale can be judged on the whole paper.
    pairs: list[tuple[float, float]] = []
    for t in targets:
        tr = by_id.get(t["regression_id"])
        if t.get("status") != "ok" or tr is None:
            continue
        cells = {c["row_index"]: c for c in tr.get("cells") or []}
        for fc in t.get("cells") or []:
            tc = cells.get(fc.get("row_index"))
            if (tc is None or tc.get("numeric_value") is None or fc.get("numeric_value") is None
                    or not BLIND_POLICY.get(tc.get("row_type"), True)):
                continue
            pairs.append((tc["numeric_value"], fc["numeric_value"]))

    factor, scale_note = detect_scale(pairs) if apply_scale else (1.0, "")

    rows: list[dict] = []
    per_reg: dict[str, dict] = {}
    for t in targets:
        rid = t["regression_id"]
        tr = by_id.get(rid)
        if tr is None:
            continue
        rc = cls_of.get(rid, "unclassified")
        reg = per_reg.setdefault(rid, {
            "regression_id": rid, "result_class": rc,
            "status": t.get("status"), "method": t.get("method"), "reason": t.get("reason"),
            "n_cells": 0, "n_match": 0, "n_sign_flip": 0, "n_missing": 0,
            "n_obs_published": None, "n_obs_achieved": t.get("n_obs"),
            "sample_mismatch": False,
        })
        # Sample size is given to the agent, so it is evidence only when the ACHIEVED N is
        # compared against the published one.
        pub_n = next((c.get("numeric_value") for c in tr.get("cells") or []
                      if c.get("row_type") == "statistic_n_obs"), None)
        reg["n_obs_published"] = pub_n
        if pub_n is not None and t.get("n_obs") is not None and abs(pub_n - float(t["n_obs"])) > 0.5:
            reg["sample_mismatch"] = True

        if t.get("status") != "ok":
            continue

        cells = {c["row_index"]: c for c in tr.get("cells") or []}
        filled = {c.get("row_index"): c for c in t.get("cells") or []}
        for ri, tc in cells.items():
            if tc.get("numeric_value") is None or not BLIND_POLICY.get(tc.get("row_type"), True):
                continue
            reg["n_cells"] += 1
            fc = filled.get(ri)
            if fc is None or fc.get("numeric_value") is None:
                reg["n_missing"] += 1
                rows.append({"regression_id": rid, "row_index": ri,
                             "row_type": tc.get("row_type"), "row_label": tc.get("row_label"),
                             "published": tc["numeric_value"], "reproduced": None,
                             "verdict": "missing", "result_class": rc})
                continue

            got = fc["numeric_value"] * factor
            tol = printed_tolerance(tc.get("raw_text"), tc["numeric_value"])
            diff = got - tc["numeric_value"]
            ok = abs(diff) <= tol + 1e-12
            sign_flip = (not ok and tc["numeric_value"] != 0
                         and abs(abs(got) - abs(tc["numeric_value"])) <= tol + 1e-12
                         and (got < 0) != (tc["numeric_value"] < 0))
            reg["n_match"] += ok
            reg["n_sign_flip"] += sign_flip
            rel = abs(diff) / abs(tc["numeric_value"]) if tc["numeric_value"] else None
            rows.append({
                "regression_id": rid, "row_index": ri,
                "row_type": tc.get("row_type"), "row_label": tc.get("row_label"),
                "published": tc["numeric_value"], "reproduced": got,
                "tolerance": tol, "abs_diff": abs(diff), "rel_diff": rel,
                "verdict": "match" if ok else ("sign_flip" if sign_flip else "mismatch"),
                "result_class": rc,
            })
    return {"factor": factor, "scale_note": scale_note, "rows": rows, "per_reg": per_reg}


def closeness(rows: list[dict]) -> dict[str, int]:
    """How many graded cells fall within each secondary band (``grade.py``'s ``closeness``)."""
    return {f"within_{int(b * 1000)}permille" if b < 0.01 else f"within_{int(b * 100)}pct":
            sum(1 for x in rows if x.get("rel_diff") is not None and x["rel_diff"] <= b)
            for b in PCT_BANDS}


# ── headline regressions by the claim chain (s11) ──────────────────────────────────────────

def headline_links(stated: dict, mp: dict | None, excl: set[str] | None = None) -> dict[str, dict]:
    """The per-paper rule of ``claim_chain_headlines.py`` on the pipeline's claim files: for every
    edge or comparison claim, each ``main`` match of the claim map links its regression →
    ``{regression_id: {"n_main", "claims": set, "pointed"}}``. ``pointed`` when the abstract or
    introduction points to the estimate by number or by reference. Regressions in ``excl`` (the
    tables adjudicated not to be regression tables) are left out."""
    excl = excl or set()
    types = {c["id"]: c.get("type") for c in stated.get("claims") or []}
    head: dict[str, dict] = {}
    for c in (mp or {}).get("claims") or []:
        if types.get(c["id"]) not in ("edge", "comparison"):
            continue
        for x in c.get("matches") or []:
            if x.get("role") != "main" or x["regression_id"] in excl:
                continue
            h = head.setdefault(x["regression_id"], {"n_main": 0, "claims": set(), "pointed": False})
            h["n_main"] += 1; h["claims"].add(c["id"])
            if (x.get("pointed_to") or "none") != "none":
                h["pointed"] = True
    return head


def _key(table, panel, column) -> tuple[str, str, str]:
    return tuple(str(x or "").strip().lower() for x in (table, panel, column))


POINTED_BY_REFERENCE = "points to this estimate by reference"     # the marker sync/export.py writes into a result's ``why``


def headline_links_import(claims: list[dict], tables: list[dict]) -> tuple[dict[str, dict], list[dict]]:
    """The same rule on the import shapes: ``claims`` the records of a register-claims document
    (``claim_id``, ``type``, ``results[]`` with ``role``, ``source_table``, ``panel``, ``column``,
    ``carries_stated_number``, ``why``), ``tables`` the records of a tables document
    (``regression_id``, ``table_number``, ``panel``, ``column``). A result links by its table,
    panel and column, since the import carries no regression id. Returns the links per
    regression id and the main results that matched no column."""
    cols: dict[tuple[str, str, str], str] = {}
    for r in tables:
        cols.setdefault(_key(r.get("table_number"), r.get("panel"), r.get("column")), r.get("regression_id"))
    head: dict[str, dict] = {}
    unlinked: list[dict] = []
    for c in claims:
        if c.get("type") not in ("edge", "comparison"):
            continue
        for j, x in enumerate(c.get("results") or []):
            if x.get("role") != "main":
                continue
            rid = cols.get(_key(x.get("source_table"), x.get("panel"), x.get("column")))
            if rid is None:
                unlinked.append({"claim_id": c.get("claim_id"), "index": j, "result_id": x.get("result_id"),
                                 "source_table": x.get("source_table"), "panel": x.get("panel"), "column": x.get("column")})
                continue
            h = head.setdefault(rid, {"n_main": 0, "claims": set(), "pointed": False})
            h["n_main"] += 1; h["claims"].add(c.get("claim_id"))
            if x.get("carries_stated_number") is True or POINTED_BY_REFERENCE in str(x.get("why") or ""):
                h["pointed"] = True
    return head, unlinked


# ── the Metalens computes ──────────────────────────────────────────────────────────────────

def headlines(ctx) -> dict:
    """Edits on the tables document: ``headline``, ``n_main``, ``main_of`` and ``pointed`` per
    regression from the claims document's main results; the paper's ``n_headline``; a finding
    per main result that names no column of the tables."""
    tables = (ctx.record or {}).get("records") or []
    claims_doc = ctx.read("claims")
    claims = [r["field_values"] for r in claims_doc.get("records") or []]
    head, unlinked = headline_links_import(claims, [r["field_values"] for r in tables])
    out: dict = {"records": {}, "paper": {}, "findings": []}
    n_head = 0
    for r in tables:
        fv = r["field_values"]
        h = head.get(fv.get("regression_id"))
        is_head = h is not None
        n_head += is_head
        patch = {"headline": is_head, "n_main": h["n_main"] if h else 0,
                 "main_of": sorted(x for x in h["claims"] if x) if h else [], "pointed": bool(h and h["pointed"])}
        if any(fv.get(k) != v for k, v in patch.items()):
            out["records"][r["id"]] = patch
    out["paper"] = {"n_headline": n_head, "n_main_links": sum(h["n_main"] for h in head.values()), "n_main_unlinked": len(unlinked)}
    by_claim = {r["field_values"].get("claim_id"): r for r in claims_doc.get("records") or []}
    for u in unlinked:
        cr = by_claim.get(u["claim_id"])
        out["findings"].append({"record_id": cr["id"] if cr else None, "document_id": claims_doc.get("document_id"),
                                "path": f"results[{u['index']}]", "code": "main_unlinked", "severity": "warn",
                                "message": f"main result {u['result_id'] or ''} of claim {u['claim_id']} names {u['source_table'] or '?'}"
                                           f"{(' ' + u['panel']) if u['panel'] else ''} column {u['column'] or '?'}, which is no column of the tables"})
    ctx.log(f"headlines: {n_head} of {len(tables)} regressions carry a main estimate; {len(unlinked)} main results unlinked")
    return out


# ── the documents, from the passes' answers ─────────────────────────────────────────────────
# What sync/export.py's conversion does for the files of a run, here for the answers of the
# passes of one paper: the tables document in the shape of ``econ-regression-tables`` (the
# transcription as the preset declares it, with the paper's table inventory) and the claims
# document in the shape of ``register-claims``, byte for byte what the export writes for the
# same stated-claims and claim-map files, so the headline rule reads both alike.

MODEL_TYPES = ("OLS", "2SLS", "first_stage", "reduced_form", "diff_in_diff", "event_study", "RD", "probit_logit", "poisson", "quantile", "other", "unknown")
MODEL_MAP = {"IV": "2SLS", "logit": "probit_logit", "probit": "probit_logit", "DiD": "diff_in_diff"}
SE_TYPES = ("conventional", "robust", "clustered", "bootstrap", "unknown")
WEIGHT_TYPES = ("none", "aweight", "pweight", "fweight", "unknown")
ROW_TYPES = ("coefficient", "se", "t_stat", "p_value", "ci", "statistic_r2", "statistic_n_obs", "statistic_f", "statistic_other", "string", "panel_header")
CELL_COLS = ("row_index", "col_index", "row_label", "column_label", "row_type", "raw_text", "numeric_value", "refers_to",
             "significance_stars", "significance_level", "is_string", "statistic_detail")
SPEC_FIELDS = ("model_type", "fixed_effects", "controls", "weights_type", "weights_variable", "cluster_level", "se_type", "sample_restrictions",
               "unit_of_observation", "time_period", "outcome_construction", "data_construction_steps", "reproduction_notes")
TABLE_FIELDS = ("regression_id", "table_number", "table_title", "panel", "column", "column_label", "page", "outcome_variable", "target_regressors",
                "iv_endogenous", "iv_instruments", "notes", "cells") + SPEC_FIELDS
INTRO_ROLE_ORDER = {"gives_direction": 0, "gives_magnitude": 1, "names_variables": 2, "scope": 3}


def _options(preset: dict | None, field: str, fallback: tuple, *, column: str | None = None) -> tuple:
    """The options the pinned preset declares for an entry field (or a column of an entry table)."""
    for f in ((preset or {}).get("entries") or {}).get("fields") or []:
        if f.get("name") != field:
            continue
        if column is None:
            return tuple(f.get("options") or fallback)
        for c in f.get("columns") or []:
            if c.get("name") == column:
                return tuple(c.get("options") or fallback)
    return fallback


def paper_meta(paper: dict | None, read: dict | None = None) -> dict:
    """The paper's identity: what the run was told when the paper was staged (title, DOI,
    journal, year, authors), else what the inventory pass read from the paper itself."""
    p, r = paper or {}, read or {}
    out = {k: p.get(k) or r.get(k) for k in ("title", "doi", "journal") if p.get(k) or r.get(k)}
    year = p.get("year") or r.get("year")
    if str(year or "").isdigit():
        out["year"] = int(year)
    authors = p.get("authors") or r.get("authors")
    if isinstance(authors, list) and authors:
        out["authors"] = [str(a) for a in authors]
    return out


def evidence_fields(field, k: int) -> list[str]:
    """Where a regression's evidence item points: its ``field`` (a name, ``spec.<name>``, several
    separated by commas) as paths into entry ``k`` of the tables document."""
    out = set()
    for part in re.split(r"[,;]\s*", str(field or "")):
        part = part.strip()
        if not part:
            continue
        name = part[5:] if part.startswith("spec.") else part
        if name == "iv" or name.startswith("iv."):
            out.add(f"regressions[{k}].iv_endogenous")
        elif name in ("significance_level", "cells", "statistic_detail", "raw_text", "numeric_value", "row_type", "refers_to"):
            out.add(f"regressions[{k}].cells")
        elif name in TABLE_FIELDS:
            out.add(f"regressions[{k}].{name}")
        else:
            out.add(f"regressions[{k}]")
    return sorted(out) or [f"regressions[{k}]"]


def tables_document(extraction: dict, inventory: dict | None, pages: "X.Pages", *, paper: dict | None = None, preset: dict | None = None) -> tuple[dict, dict]:
    """(the tables document, {regression id: the PDF page of its table}) from the answer of
    ``extract_tables`` (``regressions``, ``tables_failed``, ``failures``) and the inventory."""
    from . import text as X
    regs = [r for r in extraction.get("regressions") or [] if isinstance(r, dict)]
    inv = [t for t in (inventory or {}).get("tables") or [] if isinstance(t, dict) and t.get("table_number")]
    at = X.locate_tables(pages, inv + regs)
    model_types, se_types = _options(preset, "model_type", MODEL_TYPES), _options(preset, "se_type", SE_TYPES)
    weight_types, row_types = _options(preset, "weights_type", WEIGHT_TYPES), _options(preset, "cells", ROW_TYPES, column="row_type")
    entries, evidence, tpages = [], [], {}
    for r in regs:
        k = len(entries); sp = r.get("spec") or {}; notes = [r.get("notes") or ""]
        mt = MODEL_MAP.get(sp.get("model_type"), sp.get("model_type")) or "unknown"
        if mt not in model_types:
            notes.append(f"model_type as extracted: {sp.get('model_type')}"); mt = "other"
        se = sp.get("se_type") or "unknown"
        if se not in se_types:
            notes.append(f"se_type as extracted: {sp.get('se_type')}"); se = "unknown"
        wt = sp.get("weights_type") or "unknown"
        if wt not in weight_types:
            notes.append(f"weights_type as extracted: {sp.get('weights_type')}"); wt = "unknown"
        cells = []
        for x in r.get("cells") or []:
            if not isinstance(x, dict):
                continue
            c = {col: x.get(col) for col in CELL_COLS}
            c["column_label"] = c["column_label"] or r.get("column")
            c["row_label"] = c["row_label"] if c["row_label"] is not None else ""
            if c["row_type"] not in row_types:
                c["row_type"] = "string" if x.get("numeric_value") is None else "statistic_other"
            cells.append(c)
        iv = sp.get("iv") if isinstance(sp.get("iv"), dict) else {}
        entries.append({
            "regression_id": r.get("regression_id"), "table_number": r.get("table_number"), "table_title": r.get("table_title"), "panel": r.get("panel"),
            "column": r.get("column"), "column_label": next((x.get("column_label") for x in cells if x.get("column_label") and x.get("column_label") != r.get("column")), None),
            "page": str(r["page"]) if r.get("page") is not None else None, "outcome_variable": r.get("outcome_variable") or "",
            "target_regressors": [{"name": t.get("name"), "row_index": t.get("row_index"), "why": t.get("why")}
                                  for t in r.get("target_regressors") or [] if isinstance(t, dict) and t.get("name")],
            "model_type": mt, "fixed_effects": sp.get("fixed_effects") or [], "controls": sp.get("controls") or [],
            "iv_endogenous": iv.get("endogenous"), "iv_instruments": iv.get("instruments") or [],
            "weights_type": wt, "weights_variable": sp.get("weights_variable"), "cluster_level": sp.get("cluster_level"), "se_type": se,
            "sample_restrictions": sp.get("sample_restrictions"), "unit_of_observation": sp.get("unit_of_observation"), "time_period": sp.get("time_period"),
            "outcome_construction": sp.get("outcome_construction"), "data_construction_steps": sp.get("data_construction_steps") or [],
            "reproduction_notes": sp.get("reproduction_notes"), "notes": "\n".join(x for x in notes if x) or None, "cells": cells})
        # the table's PDF page, and its caption there as the quotation behind the column
        page = at.get(str(r.get("table_number") or "").strip())
        tpages[r.get("regression_id")] = page
        snippet = next((cand for cand in (r.get("table_title"), r.get("table_number")) if cand and pages.found(cand, page)), None) or (r.get("table_number") if page else None)
        if snippet:
            evidence.append({"snippet": snippet, "page": page, "source": r.get("table_number"), "field": [f"regressions[{k}]", f"regressions[{k}].cells"]})
        for ev in r.get("evidence") or []:
            if not isinstance(ev, dict) or not ev.get("snippet"):
                continue
            evidence.append({"snippet": ev["snippet"], "page": pages.find(ev["snippet"], page), "source": ev.get("source"), "field": evidence_fields(ev.get("field"), k)})
    # the inventory: the pass's list; without one (a supplied extraction), the tables the regressions name
    if inv:
        rows = [{"table_number": t.get("table_number"), "table_title": t.get("table_title"), "page": str(t["page"]) if t.get("page") is not None else None,
                 "is_regression_table": bool(t.get("is_regression_table")), "n_columns_estimated": t.get("n_columns_estimated")} for t in inv]
    else:
        seen: dict[str, dict] = {}
        for r in regs:
            row = seen.setdefault(str(r.get("table_number")), {"table_number": r.get("table_number"), "table_title": r.get("table_title"),
                                                               "page": str(r["page"]) if r.get("page") is not None else None,
                                                               "is_regression_table": True, "n_columns_estimated": 0})
            row["n_columns_estimated"] += 1
        rows = list(seen.values())
    failures = extraction.get("failures") or {t: "not extracted" for t in extraction.get("tables_failed") or []}
    note = "; ".join(f"{t} was not extracted ({why})" for t, why in failures.items()) or None
    if not regs and not note:
        note = extraction.get("inventory_note") or ("the paper reports no regression table" if rows else None)
    pm = {**paper_meta(paper, (inventory or {}).get("paper") or extraction.get("paper")), "table_inventory": rows, "inventory_note": note}
    return {"paper_metadata": pm, "regressions": entries, "evidence": evidence}, tpages


def claims_document(stated: dict, cmap: dict | None, extraction: dict, tpages: dict, pages: "X.Pages", *, paper: dict | None = None, excl: set | None = None) -> dict:
    """The claims document from the stated-claims file, the claim map and the extraction: one
    entry per claim with its quotations, the regression results that carry it as children."""
    from . import text as X
    excl = excl or set()
    regs = {r["regression_id"]: r for r in extraction.get("regressions") or [] if isinstance(r, dict) and r.get("regression_id")}
    mpc = {c["id"]: c for c in (cmap or {}).get("claims") or [] if isinstance(c, dict) and c.get("id")}
    src = stated.get("abstract_source")
    pm = {**paper_meta(paper, extraction.get("paper")), "abstract_source": "none" if src == "none" else "printed"}
    claims, evidence = [], []
    for i, c in enumerate(stated.get("claims") or []):
        evs = c.get("evidence") or []
        anchor_ev = next((e for e in evs if e.get("role") == "anchor"), None)
        anchor = (c.get("anchor") or {}).get("quote") or (anchor_ev or {}).get("quote") or (evs[0]["quote"] if evs else c.get("statement"))
        intro = sorted((e for e in evs if e.get("section") == "introduction" and e.get("role") != "anchor"), key=lambda e: INTRO_ROLE_ORDER.get(e.get("role"), 9))
        m = mpc.get(c["id"]) or {}
        intro_map = [e for e in m.get("introduction_evidence") or [] if e.get("quote")]
        chosen = intro[0] if intro else (intro_map[0] if intro_map else None)
        sc = c.get("scope") or {}
        notes = [c.get("support_note") or ""] + [f"flag: {f}" for f in c.get("flags") or []]
        if m.get("unmatched_reason"):
            notes.append(f"no result linked: {m['unmatched_reason']}")
        entry = {"claim_id": c["id"], "anchor_id": None, "type": c.get("type"), "statement": c.get("statement") or "", "cause": c.get("cause"), "effect": c.get("effect"),
                 "cause_construct": None, "effect_construct": None, "construct_basis": None, "construct_note": None, "sign": c.get("sign"),
                 "anchor_quote": anchor, "intro_sentence": chosen.get("quote") if chosen else None, "support": c.get("support") or "weak",
                 "refined_by_introduction": c.get("refined_by_introduction"), "scope_setting": sc.get("setting"), "scope_period": sc.get("period"),
                 "scope_population": sc.get("population"), "scope_identification": sc.get("identification"), "design": [], "identifying_variation": None,
                 "instrument": None, "magnitude_stated": c.get("magnitude_stated"), "qualifies": c.get("qualifies") or [], "moderator": c.get("moderator"),
                 "relation": c.get("relation"), "notes": "\n".join(x for x in notes if x) or None, "results": []}
        claims.append(entry)
        p = f"claims[{i}]"
        items: dict[str, dict] = {}                       # one evidence item per distinct quote; its fields accumulate

        def cite(quote, page, source, *fields):
            it = items.setdefault(X.norm(quote), {"snippet": quote, "page": page, "source": source, "field": []})
            it["page"] = it["page"] or page
            for f in fields:
                if f not in it["field"]:
                    it["field"].append(f)

        cite(anchor, (anchor_ev or {}).get("pdf_page"), (anchor_ev or {}).get("section") or "abstract",
             p, f"{p}.anchor_quote", *([f"{p}.sign"] if c.get("sign") else []))
        if chosen:
            cite(chosen["quote"], chosen.get("pdf_page"), chosen.get("section") or "introduction", f"{p}.intro_sentence")
        for e in intro + intro_map:
            cite(e["quote"], e.get("pdf_page"), e.get("section") or "introduction", p)
        mag = c.get("magnitude_stated")
        if mag:                                           # the preset wants a quote behind every stated magnitude
            nums = re.findall(r"\d+(?:[.,]\d+)?", mag)
            mag_ev = next((e for e in evs if e.get("role") == "gives_magnitude"), None)
            ptr = next((x for x in m.get("matches") or [] if x.get("pointed_to") == "number" and x.get("pointer_quote")), None)
            if mag_ev:
                cite(mag_ev["quote"], mag_ev.get("pdf_page"), mag_ev.get("section") or "introduction", f"{p}.magnitude_stated")
            elif nums and any(x in anchor for x in nums):
                cite(anchor, None, None, f"{p}.magnitude_stated")
            elif ptr:
                cite(ptr["pointer_quote"], ptr.get("pointer_pdf_page"), "text pointer", f"{p}.magnitude_stated")
        evidence.extend(items.values())
        j = 0
        for mt in m.get("matches") or []:
            if mt.get("regression_id") in excl or mt.get("regression_id") not in regs:
                continue
            r = regs[mt["regression_id"]]
            cell = next((x for x in r.get("cells") or [] if x.get("row_index") == mt.get("target_row")), None)
            se = next((x for x in r.get("cells") or [] if x.get("row_type") == "se" and x.get("refers_to") == mt.get("target_row")), None)
            pe = (cell or {}).get("numeric_value")
            why = mt.get("why") or ""
            if mt.get("pointed_to") in ("number", "reference") and mt.get("pointer_quote"):
                why = (why + f" The text points to this estimate by {mt['pointed_to']}: \"{mt['pointer_quote']}\"").strip()
            if mt.get("preferred_wording"):
                why = (why + " The body calls this specification preferred / baseline / main.").strip()
            res = {"result_id": f"R{j + 1}", "estimand": mt.get("estimand"), "role": mt.get("role") or "supporting", "exhibit": "table",
                   "source_table": r.get("table_number") or "", "panel": r.get("panel"), "column": r.get("column"), "row_label": (cell or {}).get("row_label"),
                   "subgroup": mt.get("subgroup"), "horizon": mt.get("horizon"), "horizon_lo": None, "horizon_hi": None, "horizon_kind": None,
                   "outcome_variable": r.get("outcome_variable"),
                   "regressor": (cell or {}).get("row_label") or next((t.get("name") for t in r.get("target_regressors") or []), None),
                   "theory_parameter": None, "value_from": "printed" if pe is not None else "absent",
                   "carries_stated_number": True if mt.get("pointed_to") == "number" else None, "point_estimate": pe,
                   "estimate_se": (se or {}).get("numeric_value"), "derivation": mt.get("derivation"), "equation_tex": None, "equation_formula": None,
                   "treatment_relation": mt.get("treatment_relation"), "outcome_relation": mt.get("outcome_relation"), "sign_consistent": mt.get("sign_consistent"),
                   "why": why or None}
            entry["results"].append(res)
            q = f"{p}.results[{j}]"
            if (cell or {}).get("raw_text"):
                tp = tpages.get(mt["regression_id"])
                evidence.append({"snippet": X.cell_snippet(cell["raw_text"], pages, tp), "page": tp, "source": f"{r.get('table_number')}, column {r.get('column')}",
                                 "field": [q, f"{q}.point_estimate"]})
            if mt.get("pointed_to") in ("number", "reference") and mt.get("pointer_quote"):
                evidence.append({"snippet": mt["pointer_quote"], "page": mt.get("pointer_pdf_page"), "source": "text pointer", "field": q})
            j += 1
    return {"paper_metadata": pm, "claims": claims, "evidence": evidence}


def locate_evidence(result: dict, pages: "X.Pages") -> tuple[int, int, int]:
    """Confirm every snippet on its page; move it to the page where it is found; count (total,
    on page, moved)."""
    total = on = moved = 0
    for ev in result["evidence"]:
        total += 1
        if pages.found(ev["snippet"], ev.get("page")):
            on += 1
            continue
        p = pages.find(ev["snippet"], ev.get("page"))
        if p:
            ev["page"], moved = p, moved + 1
    return total, on, moved


def assemble_tables(ctx) -> dict:
    """The tables document of a paper from its inventory and its per-table extraction."""
    from . import text as X
    pages = X.Pages(ctx.pages)
    doc, _tpages = tables_document(ctx.read("extract_tables"), ctx.read("inventory"), pages, paper=ctx.paper, preset=ctx.preset)
    total, on, moved = locate_evidence(doc, pages)
    ctx.log(f"tables: {len(doc['regressions'])} regression columns, {sum(len(e['cells']) for e in doc['regressions'])} cells; "
            f"{on + moved} of {total} quotations found on a page")
    return doc


def assemble_claims(ctx) -> dict:
    """The claims document of a paper from its stated claims, its claim map and its extraction."""
    from . import text as X
    pages = X.Pages(ctx.pages)
    extraction = ctx.read("extract_tables")
    at = X.locate_tables(pages, [r for r in extraction.get("regressions") or [] if isinstance(r, dict)])
    tpages = {r.get("regression_id"): at.get(str(r.get("table_number") or "").strip()) for r in extraction.get("regressions") or [] if isinstance(r, dict)}
    doc = claims_document(ctx.read("stated_claims"), ctx.read("claim_map"), extraction, tpages, pages, paper=ctx.paper)
    total, on, moved = locate_evidence(doc, pages)
    ctx.log(f"claims: {len(doc['claims'])} claims with {sum(len(c['results']) for c in doc['claims'])} results; {on + moved} of {total} quotations found on a page")
    return doc


def registrations() -> dict[str, dict]:
    return {
        "headlines": {"kind": "compute", "label": "Headline regressions by the claim chain", "produces": "fields",
                      "reads": ["claims"], "fn": headlines},
        "assemble_tables": {"kind": "compute", "label": "The tables document from the inventory and the per-table extraction", "produces": "document",
                            "reads": ["inventory", "extract_tables"], "fn": assemble_tables},
        "assemble_claims": {"kind": "compute", "label": "The claims document from the stated claims and the claim map", "produces": "document",
                            "reads": ["stated_claims", "claim_map", "extract_tables"], "fn": assemble_claims},
    }
