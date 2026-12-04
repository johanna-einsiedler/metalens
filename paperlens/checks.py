"""Deterministic checks a workflow runs over a dataset: a registry of named rules, each a pure
function over records that returns FINDINGS — never data, never a verdict. A finding names the
record, the cell (a record-relative path), a code, a severity and a message; the workflow stores
them per run (``workflow_finding``), the review screen shows them on the card, the release
freezes them. A person's verdict stays a person's: a check may put a record in front of a
reviewer (``on_fail: flag``) or fail the run (``on_fail: fail``), but it never marks one verified
or flagged.

Checks are code in this repository, not user scripts: parameters are declared and typed, the
rule itself is reviewed like any other code. Each entry says in two sentences what it checks
(``description``) and lists what it looks at, one line each (``contains``): the workflow's public
page shows both under the check's name. A ``rules`` check has no list of its own: what it looks
at are the rules the workflow declares.
"""
from __future__ import annotations

import re
import uuid
from typing import Any

import psycopg
from psycopg.types.json import Json

from .chains.genai_work.codes import CODES as GENAI_PASS_CODES
from .checks_genai import CODES as GENAI_CODES, check_genai_record
from .rules import check_rules

ON_FAIL = ("note", "flag", "fail")
SEVERITIES = ("error", "warn", "info")
SEV_RANK = {"info": 0, "warn": 1, "error": 2}
_PARAM_TYPES = {"list": list, "number": (int, float), "integer": int, "string": str, "boolean": bool, "table": list}


# ── the registry ──────────────────────────────────────────────────────────────

def check_schema(inputs: list[dict], params: dict) -> list[dict]:
    """The declared contract, re-checked on the CURRENT values (after corrections): required
    fields, numbers, options, ranges, tables — what ``preset_spec.validate_result`` found at
    extraction time, but on what the records hold now. Evidence and confidence are stored
    apart from the values, so their codes are ignored by default."""
    from . import preset_spec as ps
    ignore = set(params.get("ignore") or [])
    src = inputs[0]
    spec = src.get("spec") or {}
    key = (spec.get("entries") or {}).get("key") or "records"
    by_doc: dict[str, list[dict]] = {}
    for r in src.get("records") or []:
        by_doc.setdefault(r["document_id"], []).append(r)
    out: list[dict] = []
    head = re.compile(rf"^{re.escape(key)}\[(\d+)\](?:\.(.*))?$")
    for doc_id, recs in by_doc.items():
        recs.sort(key=lambda r: r["entry_index"])
        info = (src.get("documents") or {}).get(doc_id) or {}
        obj = {"paper_metadata": info.get("paper_metadata") or {}, key: [r["field_values"] for r in recs], "evidence": []}
        try:
            issues = ps.validate_result(obj, spec, info.get("params") or {})
        except Exception as exc:  # noqa: BLE001 - never fail the run over a side effect
            out.append({"record_id": None, "document_id": doc_id, "path": None, "code": "check_failed",
                        "severity": "warn", "message": f"the contract could not be checked: {exc}"[:300]})
            continue
        by_index = {r["entry_index"]: r for r in recs}
        for it in issues:
            code = it.get("code") or "issue"
            if code in ignore:
                continue
            path = it.get("path") or ""
            m = head.match(path)
            rec = by_index.get(int(m.group(1))) if m else None
            out.append({"record_id": rec["id"] if rec else None, "document_id": doc_id,
                        "path": (m.group(2) or "") if m else path, "code": code,
                        "severity": "error" if code in ("missing_required", "not_number", "not_in_options", "out_of_range",
                                                        "not_list", "not_table", "bad_path", "dangling_path", "not_object") else "warn",
                        "message": str(it.get("message") or code)[:300]})
    return out


SUB_TYPES = ("se", "t_stat", "p_value", "ci")
_NUM_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def _parse_printed(raw) -> float | None:
    """The number in a printed cell: stars, parentheses, brackets, daggers and a per-cent sign
    stripped, a unicode minus read as a minus."""
    s = str(raw).replace("−", "-")
    s = re.sub(r"[()\[\]*†‡§%]", " ", s)
    m = _NUM_RE.search(s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(5e-4, 5e-3 * max(abs(a), abs(b)))


def _norm_label(x) -> str:
    return re.sub(r"\s+", " ", str(x if x is not None else "")).strip().lower()


def _isnum(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def check_regression_cells(inputs: list[dict], params: dict) -> list[dict]:
    """The printed cells of a regression column hang together: every standard-error (t, p, CI)
    row names a coefficient row and no coefficient has two; the parsed number is the printed
    one; stars agree with the stated level and with a p-value; a t-statistic agrees with
    coefficient over standard error; the N stated in the sample description is the N printed;
    columns of one table that report different Ns are noted; row indexes run from 0."""
    tol = float(params.get("t_tolerance") or 0.15)
    legend: dict[int, float] = {}
    for pair in params.get("star_legend") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and _isnum(pair[0]) and _isnum(pair[1]):
            legend[int(pair[0])] = float(pair[1])
    src = inputs[0]
    out: list[dict] = []
    by_table: dict[tuple, list] = {}

    def F(rec: dict, path: str | None, code: str, severity: str, message: str, **detail) -> None:
        out.append({"record_id": rec["id"], "document_id": rec["document_id"], "path": path, "code": code,
                    "severity": severity, "message": message, **({"detail": detail} if detail else {})})

    for r in src.get("records") or []:
        fv = r.get("field_values") or {}
        cells = [c for c in (fv.get("cells") or []) if isinstance(c, dict)]
        idx = {c["row_index"]: c for c in cells if _isnum(c.get("row_index"))}
        ris = [c.get("row_index") for c in cells]
        if cells and (any(not _isnum(x) for x in ris) or len(set(ris)) != len(ris) or sorted(ris) != list(range(len(ris)))):
            F(r, "cells", "row_index_gap", "warn", "row indexes are not unique and contiguous from 0")
        se_rows: dict[int, list[int]] = {}
        coef_labels = {_norm_label(c.get("row_label")) for c in cells if c.get("row_type") == "coefficient"}
        for i, c in enumerate(cells):
            rt, path = c.get("row_type"), f"cells[{i}]"
            if rt in SUB_TYPES:
                ref = c.get("refers_to")
                lab = _norm_label(c.get("row_label"))
                if rt in ("p_value", "t_stat") and (ref is None or ref == "") and lab and lab not in coef_labels:
                    continue                        # a test's p-value (t), printed as a row of its own: no coefficient's
                if not _isnum(ref) or ref not in idx:
                    F(r, f"{path}.refers_to", "se_dangling_ref", "error", f"the {rt} row refers to no coefficient row (refers_to {ref!r})")
                elif idx[ref].get("row_type") != "coefficient":
                    F(r, f"{path}.refers_to", "se_refers_noncoef", "error", f"the {rt} row refers to row {ref}, which is a {idx[ref].get('row_type')} row, not a coefficient")
                elif rt == "se":
                    se_rows.setdefault(int(ref), []).append(i)
            raw, nv = c.get("raw_text"), c.get("numeric_value")
            if raw is not None and _isnum(nv):
                parsed = _parse_printed(raw)
                if parsed is not None and not _close(parsed, float(nv)):
                    F(r, f"{path}.numeric_value", "numeric_mismatch", "error", f"numeric_value {nv} is not the printed {raw!r}", printed=parsed)
            stars, lvl = c.get("significance_stars"), c.get("significance_level")
            if _isnum(stars) and int(stars) > 0 and _isnum(lvl) and legend.get(int(stars)) is not None and not _close(float(lvl), legend[int(stars)]):
                F(r, f"{path}.significance_level", "stars_vs_level", "warn", f"{int(stars)} star{'s' if int(stars) != 1 else ''} but level {lvl} (the legend says {legend[int(stars)]})")
        for ref, rows in se_rows.items():
            if len(rows) > 1:
                F(r, f"cells[{rows[1]}].refers_to", "coef_many_se", "error", f"coefficient row {ref} has {len(rows)} standard-error rows")
        for i, c in enumerate(cells):
            rt, ref = c.get("row_type"), c.get("refers_to")
            if not (_isnum(ref) and ref in idx and idx[ref].get("row_type") == "coefficient"):
                continue
            coef = idx[ref].get("numeric_value")
            if rt == "t_stat":
                se_i = (se_rows.get(int(ref)) or [None])[0]
                se = cells[se_i].get("numeric_value") if se_i is not None else None
                t = c.get("numeric_value")
                if _isnum(coef) and _isnum(se) and _isnum(t) and se:
                    want = float(coef) / float(se)
                    if abs(float(t) - want) / max(abs(float(t)), 1.0) > tol:
                        F(r, f"cells[{i}].numeric_value", "t_vs_coef_se", "warn", f"t = {t} but coefficient / se = {want:.3f}", expected=round(want, 4))
            if rt == "p_value":
                stars, pv = idx[ref].get("significance_stars"), c.get("numeric_value")
                if _isnum(stars) and int(stars) > 0 and _isnum(pv) and legend.get(int(stars)) is not None and float(pv) > legend[int(stars)] + 1e-9:
                    F(r, f"cells[{i}].numeric_value", "stars_vs_p", "warn", f"p = {pv} but the coefficient carries {int(stars)} star{'s' if int(stars) != 1 else ''} (≤ {legend[int(stars)]})")
        n_cell = next((c for c in cells if c.get("row_type") == "statistic_n_obs"), None)
        n_val = n_cell.get("numeric_value") if n_cell else None
        m = re.search(r"\bN\s*=\s*([\d,]+)", str(fv.get("sample_restrictions") or ""))
        if m and _isnum(n_val):
            stated = float(m.group(1).replace(",", ""))
            if not _close(stated, float(n_val)):
                F(r, f"cells[{cells.index(n_cell)}].numeric_value", "n_obs_vs_sample", "warn", f"the sample description states N = {m.group(1)} but the column prints {n_val}")
        paper = r.get("paper") or {}
        key = (paper.get("doi") or paper.get("title") or r.get("document_id"), str(fv.get("table_number") or ""), str(fv.get("panel") or ""))
        by_table.setdefault(key, []).append((r, n_val if _isnum(n_val) else None))
    for (_paper, table, panel), items in by_table.items():
        ns = sorted({float(x) for _r, x in items if x is not None})
        if len(ns) > 1:
            for rec, _x in items:
                F(rec, "cells", "n_obs_varies", "info", f"the columns of {table or 'the table'}{' ' + panel if panel else ''} report different N ({', '.join(str(int(n)) if n.is_integer() else str(n) for n in ns)})")
    return out


def check_claims_vs_tables(inputs: list[dict], params: dict) -> list[dict]:
    """Each claim's cited point estimate against the transcribed table cells of the companion
    dataset (``crosscheck.statuses``): a resolved column with no cell equal to the estimate is an
    error, a cited exhibit no column matches is a warning; the rest passes."""
    from . import crosscheck
    src = inputs[0]
    regs = (src.get("companion") or {}).get("regressions") or []
    rows, doc_of = [], {}
    for r in src.get("records") or []:
        fv = r.get("field_values") or {}
        doc_of[r["id"]] = r["document_id"]
        paper = r.get("paper") or {}
        for k, res in enumerate(fv.get("results") or []):
            if not isinstance(res, dict):
                continue
            rows.append({"record_id": r["id"], "path": f"results[{k}]", "claim_id": fv.get("claim_id"), "result_id": res.get("result_id"),
                         "doi": paper.get("doi"), "title": paper.get("title"), "exhibit": res.get("exhibit"), "source_table": res.get("source_table"),
                         "panel": res.get("panel"), "column": res.get("column"), "point_estimate": res.get("point_estimate"),
                         "value_from": res.get("value_from")})
    out: list[dict] = []
    for v in crosscheck.statuses(rows, regs):
        if v["status"] == "mismatch":
            sev, code, path = "error", "estimate_mismatch", f"{v['path']}.point_estimate"
        elif v["status"] == "unlinked":
            sev, code, path = "warn", "exhibit_unlinked", f"{v['path']}.source_table"
        else:
            continue
        out.append({"record_id": v["record_id"], "document_id": doc_of.get(v["record_id"]), "path": path, "code": code, "severity": sev,
                    "message": v.get("detail") or v["status"], "companion_record_id": v.get("companion_record_id"),
                    "detail": {"status": v["status"], "regression_id": v.get("regression_id"), "table_coefficients": v.get("table_coefficients"),
                               "result_id": v.get("result_id")}})
    return out


def check_refs(inputs: list[dict], params: dict) -> list[dict]:
    """Ids referred to across a document's records and paper tables exist: ``refs`` is a table
    of ``[from, to]`` paths — ``<field>``, ``<child>[].<field>`` on every record of the document,
    ``paper.<table>[].<column>`` on its paper block; a trailing ``[]`` reads a list of ids. A
    value at ``from`` that is no id minted at ``to`` is a ``dangling_ref`` on that record (or the
    document, for a paper table)."""
    from . import passes
    inp = inputs[0]
    by_doc: dict[str, list[dict]] = {}
    for r in inp.get("records") or []:
        by_doc.setdefault(r["document_id"], []).append(r)
    out: list[dict] = []
    for did, recs in by_doc.items():
        pm = ((inp.get("documents") or {}).get(did) or {}).get("paper_metadata") or {}

        def values(path: str) -> list[tuple[str | None, str, Any]]:
            if path.startswith("paper."):
                return [(None, at, v) for at, v in passes.walk(pm, path[len("paper."):])]
            return [(r["id"], at, v) for r in recs for at, v in passes.walk(r["field_values"], path)]
        for pair in params.get("refs") or []:
            if not (isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) for x in pair)):
                continue
            src, to = pair
            try:
                minted = {str(v) for _r, _a, v in values(to) if v not in (None, "")}
                refs = values(src)
            except ValueError:
                continue
            for rid, at, v in refs:
                if v in (None, ""):
                    continue
                if not isinstance(v, (str, int)):
                    out.append({"record_id": rid, "document_id": did, "path": at, "code": "bad_ref", "severity": "warn",
                                "message": f"{at} is not an id", "detail": {"to": to}}); continue
                if str(v) not in minted:
                    out.append({"record_id": rid, "document_id": did, "path": at, "code": "dangling_ref", "severity": "error",
                                "message": f"{at} = {v!r} is not an id of {to}", "detail": {"value": v, "to": to}})
    return out


REGISTRY: dict[str, dict] = {
    "refs": {"label": "ids referred to across the record and its paper tables exist",
             "description": "Looks up every id that one part of a paper's record uses to point at another part, for example a result row "
                            "that names its arm. An id that points at nothing is reported on the record that carries it.",
             "contains": ["A reference to an id that the paper's record does not have.",
                          "A reference that is not written as an id."],
             "applies_to": {"presets": "*", "unit": "entries"}, "inputs": 1,
             "params": {"refs": {"type": "table", "default": []}},
             "codes": {"dangling_ref": "error", "bad_ref": "warn"}, "fn": check_refs},
    "schema": {"label": "the declared contract, re-checked on the current values",
               "description": "Checks the stored values against what the preset declares: required fields, types, allowed options, ranges "
                              "and tables. It runs on the values as they are now, so it also covers a coder's corrections.",
               "contains": ["A required field that is empty.",
                            "A number field that does not hold a number, or holds one outside its declared range.",
                            "A choice that is not among the declared options.",
                            "A list or a table that does not have the declared shape."],
               "applies_to": {"presets": "*", "unit": "entries"}, "inputs": 1,
               "params": {"ignore": {"type": "list", "default": ["uncited_value", "uncited_row", "missing_confidence"]}},
               "fn": check_schema},
    "regression-cells": {"label": "the printed cells of a regression column hang together",
                         "description": "Checks that the cells of each regression column agree with each other: every standard error belongs to "
                                        "one coefficient, the stored number is the printed one, and stars, p-values and t-statistics fit the "
                                        "coefficient and its standard error. It also compares the number of observations stated in the sample "
                                        "description with the one printed in the table.",
                         "contains": ["Every standard error, t-statistic, p-value or interval belongs to one coefficient, and no coefficient has two standard errors.",
                                      "The stored number is the printed one.",
                                      "The significance stars agree with the stated level and with the p-value.",
                                      "A t-statistic agrees with the coefficient divided by its standard error.",
                                      "The number of observations in the sample description is the one printed in the table.",
                                      "Columns of one table that report different numbers of observations are noted.",
                                      "The rows are numbered from 0 without a gap."],
                         "applies_to": {"presets": ["econ-regression-tables", "register-tables"], "unit": "entries"}, "inputs": 1,
                         "params": {"t_tolerance": {"type": "number", "default": 0.15},
                                    "star_legend": {"type": "table", "default": [[3, 0.01], [2, 0.05], [1, 0.1]]}},
                         "codes": {"se_dangling_ref": "error", "se_refers_noncoef": "error", "coef_many_se": "error", "numeric_mismatch": "error",
                                   "stars_vs_level": "warn", "stars_vs_p": "warn", "t_vs_coef_se": "warn", "n_obs_vs_sample": "warn",
                                   "n_obs_varies": "info", "row_index_gap": "warn"},
                         "fn": check_regression_cells},
    "genai-work-record": {"label": "the GenAI-at-work record's structure, scale, statistics within the rounding, SD vs SE, duplicates, numbers in their quotes",
                          "description": "Looks in each extracted record for values that cannot all be right: missing ids and baselines, implausible "
                                         "signs and scales, intervals, p-values and significance marks that do not fit the standard error, a standard "
                                         "deviation stored as a standard error, and the same numbers entered twice. It also checks that every number "
                                         "appears in the quote it cites and that the quote is found on the page.",
                          "contains": ["Structure: ids are unique, every row names arms that exist, every task has a reference row, and a result has one main row only.",
                                       "Sample sizes: counts are positive, the observations are not fewer than the participants, and a row's sample is not larger than its arm.",
                                       "Intervals and p-values: the ends of an interval are in order with the effect between them, and a p-value lies between 0 and 1.",
                                       "Plausible values: standard errors, standard deviations and ratios are positive, a per-cent change is not printed as a proportion, the effect fits the two arms' means in size and sign, and a standardised difference is not implausibly large.",
                                       "Statistics that must agree, within rounding: the interval, the p-value and the significance stars against the standard error, and the effect against the text it was read from.",
                                       "Standard deviation or standard error: a value stored as one that looks like the other.",
                                       "Means of whole-number scales: a mean that the sample size cannot produce (the GRIM test).",
                                       "Duplicates: the same numbers entered for two estimates.",
                                       "Quotes: every number appears in the quote it cites, and the quote is found on the page."],
                          "applies_to": {"presets": ["genai-work-extraction", "genai-work-extraction-evidence", "genai-work-extraction-labels",
                                                     "genai-work-extraction-values"], "unit": "entries"},
                          "inputs": 1, "params": {}, "codes": GENAI_CODES, "fn": check_genai_record},
    "genai-work-passes": {"label": "the GenAI-at-work chain's checks over its passes: the record assembled from the four passes, the exhibits, estimands and estimates, the readings' disagreements",
                          "applies_to": {"unit": "papers", "passes": ["genai_work.exhibits", "genai_work.estimands", "genai_work.estimates", "genai_work.design"]},
                          "description": "Runs the review project's full list of checks on each paper, from its four readings: the record checks, "
                                         "whether every source is found among the transcribed tables and figures, gaps and duplicates among the "
                                         "estimands and estimates, and the statistics against each other. It also reports every field on which the "
                                         "repeated readings of a paper disagree.",
                          "contains": ["Everything the record checks cover, on the record put together from the readings.",
                                       "Sources: the table or figure, the row and the column that an estimate names are found in the transcription, on the stated page, and the cell holds the stated number.",
                                       "Coverage: every estimand has an estimate and a main result, every estimate belongs to an estimand, and the rows and columns of a cited table that no estimate uses are listed.",
                                       "Duplicates: two estimates read from the same cell, or the same numbers under two estimands.",
                                       "Statistics that must agree: the interval, the p-value, the stars and the t-statistic against the standard error, and the stored standard error and number of observations against the table's own.",
                                       "Standard deviation or standard error: a ± without a label, and brackets read as the wrong one of the two.",
                                       "The sign of an estimate against the sentence that states it.",
                                       "Categories: a value outside the allowed options, or “other” without a proposed term.",
                                       "Readings: every field on which the repeated readings of a paper disagree, and what their majority settled or could not settle."],
                          "inputs": 4, "params": {}, "codes": GENAI_PASS_CODES, "fn": lambda inputs, params: _genai_passes(inputs, params),
                          "source": "paperlens.chains.genai_work.passes_check:check_genai_passes"},   # the function behind the deferring lambda
    "rules": {"label": "rules the workflow declares over the preset's fields: comparisons, ranges, patterns, sums across a table",
              "description": "Applies the rules this workflow declares over the preset's fields: a comparison between two fields, a range, "
                             "a pattern or a sum across a table. A rule that does not hold is reported under the rule's own code; a missing "
                             "value is never a finding.",
              "applies_to": {"presets": "*", "unit": "entries"}, "inputs": 1,
              "params": {"rules": {"type": "table", "default": []}},
              "codes": {}, "fn": check_rules},                       # the codes are the rules' own (params.rules[].code)
    "claims-vs-tables": {"label": "point estimates against the transcribed table cells of the companion dataset",
                         "description": "Compares the point estimate each claim cites with the coefficient cells of the same paper's transcribed "
                                        "regression tables. An estimate that matches no cell of its column is an error; a cited table or figure "
                                        "that matches no column is a warning.",
                         "contains": ["A cited estimate that equals no coefficient cell of its column (an error).",
                                      "A cited table or figure that no transcribed column matches (a warning)."],
                         "applies_to": {"presets": ["register-claims"], "unit": "results", "companion": ["register-tables", "econ-regression-tables"]},
                         "inputs": 1, "needs_companion": True, "params": {},
                         "codes": {"estimate_mismatch": "error", "exhibit_unlinked": "warn"},
                         "fn": check_claims_vs_tables},
}


def _genai_passes(inputs: list[dict], params: dict) -> list[dict]:
    from .chains.genai_work import passes_check
    return passes_check.check_genai_passes(inputs, params)


def validate_step(st: dict, at: str, E, W, *, presets_of: dict[str, dict | None]) -> None:
    """A check step's declaration against the registry: the check exists, it reads the number
    of steps it takes, those steps' presets are ones it applies to, its parameters are declared
    and typed."""
    name = st.get("check")
    reg = REGISTRY.get(name) if isinstance(name, str) else None
    if reg is None:
        E(f"{at}.check must be one of {', '.join(sorted(REGISTRY))}"); return
    over = [o for o in (st.get("over") or []) if isinstance(o, str)]
    if len(over) != reg["inputs"]:
        E(f"{at}.over: {name!r} reads {reg['inputs']} step(s), not {len(over)}")
    applies = reg["applies_to"]
    for i, o in enumerate(over):
        pspec = presets_of.get(o)
        if not pspec:
            continue
        allowed = applies.get("companion") if i == 1 else applies.get("presets")
        if allowed != "*" and isinstance(allowed, list) and pspec.get("id") not in allowed:
            E(f"{at}.over[{i}]: {name!r} does not apply to {pspec.get('id')!r} (it reads {', '.join(allowed)})")
    params = st.get("params") or {}
    if not isinstance(params, dict):
        E(f"{at}.params must be an object"); return
    for k, v in params.items():
        decl = reg["params"].get(k)
        if decl is None:
            E(f"{at}.params: {name!r} has no parameter {k!r}"); continue
        want = _PARAM_TYPES.get(decl.get("type"), object)
        if not isinstance(v, want) or (decl.get("type") == "number" and isinstance(v, bool)):
            E(f"{at}.params.{k} must be a {decl.get('type')}")
    if name == "rules":                                          # each rule against the preset it reads
        from . import rules as _rules
        pspec = presets_of.get(over[0]) if over else None
        for e in _rules.validate(params.get("rules", []), pspec):
            E(f"{at}.params.rules{e}" if e.startswith("[") else f"{at}.params.rules: {e}")


def contains(st: dict) -> list[str]:
    """What a check step looks at, one line each: the registered check's list; for a ``rules``
    check the workflow's own rules, each by what it says of itself (else its code)."""
    reg = REGISTRY.get(st.get("check")) or {}
    if st.get("check") == "rules":
        return [str(r.get("message") or r.get("code")) for r in ((st.get("params") or {}).get("rules") or []) if isinstance(r, dict) and (r.get("message") or r.get("code"))]
    return list(reg.get("contains") or [])


def params_for(st: dict) -> dict:
    reg = REGISTRY[st["check"]]
    out = {k: d.get("default") for k, d in reg["params"].items()}
    out.update({k: v for k, v in (st.get("params") or {}).items() if k in reg["params"]})
    return out


# ── running a check ───────────────────────────────────────────────────────────

def load_input(conn: psycopg.Connection, dataset_id: str, schema_id: str | None, *,
               document_ids: list[str] | None = None) -> dict:
    """The records a check reads: those of ``document_ids`` (else every document of the dataset
    under ``schema_id``), with each document's parameters and paper metadata."""
    from . import records
    spec = records.schema_spec(conn, schema_id) if schema_id else None
    rows = conn.execute(
        """SELECT r.id::text, r.document_id::text, r.paper_id::text, r.entry_index, r.field_values,
                  p.doi, p.title, ed.params, ed.paper_metadata_raw
           FROM record r JOIN extraction_document ed ON ed.id = r.document_id
           LEFT JOIN paper p ON p.id = r.paper_id
           WHERE r.dataset_id = %s::uuid AND NOT COALESCE(r.screened_empty, false)
             AND (%s::text IS NULL OR ed.schema_id = %s)
             AND (%s::uuid[] IS NULL OR r.document_id = ANY(%s::uuid[]))
           ORDER BY r.document_id, r.entry_index""",
        (dataset_id, schema_id, schema_id, document_ids, document_ids)).fetchall()
    recs, docs = [], {}
    for rid, did, pid, ei, fv, doi, title, params, pmr in rows:
        recs.append({"id": rid, "document_id": did, "paper_id": pid, "entry_index": ei,
                     "field_values": fv if isinstance(fv, dict) else {}, "paper": {"doi": doi, "title": title}})
        docs.setdefault(did, {"params": params if isinstance(params, dict) else {},
                              "paper_metadata": pmr if isinstance(pmr, dict) else {}})
    # the quotes behind the records' values, by record and record-relative path (the entries
    # key prefix dropped, rows addressed where they sit now): what a check reads a number against
    from . import contract
    key = ((spec or {}).get("entries") or {}).get("key") or "records"
    head = re.compile(rf"^{re.escape(key)}\[\d+\]\.")
    fv_of = {r["id"]: r["field_values"] for r in recs}
    evidence: dict[str, list[dict]] = {}
    if recs:
        for rid, fp, snippet, page, rect, crid, rrid in conn.execute(
                """SELECT record_id::text, field_path, snippet, page, rect, child_rid, row_rid FROM evidence_span
                   WHERE record_id = ANY(%s::uuid[]) ORDER BY page, ord""", (list(fv_of),)).fetchall():
            try:
                live = contract.live_path(fp, crid, rrid, fv_of.get(rid))
            except Exception:  # noqa: BLE001 - a quote whose row is gone names nothing
                live = fp
            evidence.setdefault(rid, []).append({"field_path": head.sub("", live or "", count=1), "snippet": snippet, "page": page,
                                                 "located": rect is not None})
    return {"dataset_id": dataset_id, "schema_id": schema_id, "spec": spec, "records": recs, "documents": docs, "evidence": evidence}


def companion_input(conn: psycopg.Connection, dataset_id: str) -> dict | None:
    """The companion dataset's regression columns, for a check that reads them; None without a
    companion (the planner then blocks the step)."""
    from . import crosscheck, records
    d = records.get_dataset(conn, dataset_id) or {}
    cid = d.get("companion_dataset_id")
    if not cid:
        return None
    return {"dataset_id": cid, "regressions": crosscheck.regressions_of(conn, cid)}


def load_pass_input(conn: psycopg.Connection, run: dict, step_id: str, st: dict, *, store=None) -> dict:
    """What a check over a PASS step reads: the step's primary outputs by paper (pdf sha), their
    stability records and the papers' page texts."""
    from . import passes, storage
    store = store or storage.get_store()
    code = str(st.get("pass") or "").partition("@")[0]
    outputs, stability, pages = {}, {}, {}
    for row in passes.outputs_of(conn, run["id"], step_id, with_output=True):
        if row.get("role") != "primary" or row.get("status") != "done":
            continue
        sha = row["pdf_sha256"]
        outputs[sha] = row["output"]
        stability[sha] = row.get("stability")
        try:
            pages[sha] = passes.page_texts_of(conn, sha, store)
        except Exception:  # noqa: BLE001 - a swept text: the check runs without the pages
            pages[sha] = []
    return {"step_id": step_id, "pass": code, "name": code.partition(".")[2], "outputs": outputs, "stability": stability, "pages": pages,
            "papers": {p["pdf_sha256"]: p for p in passes.papers_of(conn, run["id"])}}


def run_step(conn: psycopg.Connection, run_id: str, step_run_id: str, st: dict, inputs: list[dict]) -> dict:
    """Run one check step: call the rule, replace this step-run's findings, summarise. Returns
    ``{n_checked, findings, by_severity, by_code, status}`` — ``failed`` when ``on_fail: fail``
    and a finding reaches the step's severity."""
    reg = REGISTRY[st["check"]]
    findings = reg["fn"](inputs, params_for(st))
    rank = SEV_RANK[st.get("severity") or "error"]
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"step-findings:{step_run_id}",))   # a second job of the same step waits, then replaces
        conn.execute("DELETE FROM workflow_finding WHERE step_run_id = %s::uuid", (step_run_id,))
        with conn.cursor() as cur:                          # one pipelined batch, not a round trip per finding
            cur.executemany(
                """INSERT INTO workflow_finding (id, run_id, step_run_id, step_id, "check", record_id, document_id,
                                                 companion_record_id, pdf_sha256, path, code, severity, message, detail)
                   VALUES (%s::uuid, %s::uuid, %s::uuid, %s, %s, %s::uuid, %s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s)""",
                [(str(uuid.uuid4()), run_id, step_run_id, st["id"], st["check"], f.get("record_id"), f.get("document_id"),
                  f.get("companion_record_id"), f.get("pdf_sha256"), f.get("path"), f.get("code"), f.get("severity") or "warn",
                  (f.get("message") or f.get("code") or "")[:1000], Json(f["detail"]) if f.get("detail") is not None else None)
                 for f in findings])
    by_sev: dict[str, int] = {}
    by_code: dict[str, int] = {}
    for f in findings:
        by_sev[f.get("severity") or "warn"] = by_sev.get(f.get("severity") or "warn", 0) + 1
        by_code[f.get("code") or "issue"] = by_code.get(f.get("code") or "issue", 0) + 1
    hit = any(SEV_RANK.get(f.get("severity") or "warn", 0) >= rank for f in findings)
    n_checked = sum(len(i.get("records") or []) for i in inputs) or (len(inputs[0].get("outputs") or {}) if inputs else 0)
    return {"n_checked": n_checked, "findings": len(findings), "by_severity": by_sev, "by_code": by_code,
            "flagged_record_ids": sorted({f["record_id"] for f in findings if f.get("record_id") and SEV_RANK.get(f.get("severity") or "warn", 0) >= rank}),
            "status": "failed" if hit and st.get("on_fail") == "fail" else "done"}


def _rows(rows) -> list[dict]:
    return [{"id": r[0], "run_id": r[1], "step_id": r[2], "check": r[3], "record_id": r[4], "document_id": r[5],
             "companion_record_id": r[6], "path": r[7], "code": r[8], "severity": r[9], "message": r[10], "detail": r[11]}
            for r in rows]


_SEL = ('f.id::text, f.run_id::text, f.step_id, f."check", f.record_id::text, f.document_id::text, f.companion_record_id::text, '
        'f.path, f.code, f.severity, f.message, f.detail')


def for_document(conn: psycopg.Connection, document_id: str) -> list[dict]:
    """The findings on a document's records from the newest run that has any — what the review
    screen shows on the card."""
    run = conn.execute(
        """SELECT f.run_id::text FROM workflow_finding f JOIN workflow_run r ON r.id = f.run_id
           WHERE f.document_id = %s::uuid AND r.status <> 'cancelled' ORDER BY r.created_at DESC LIMIT 1""",
        (document_id,)).fetchone()
    if not run:
        return []
    return _rows(conn.execute(f"SELECT {_SEL} FROM workflow_finding f WHERE f.run_id = %s::uuid AND f.document_id = %s::uuid ORDER BY f.severity, f.code",
                              (run[0], document_id)).fetchall())


def for_run(conn: psycopg.Connection, run_id: str, step_id: str | None = None) -> list[dict]:
    return _rows(conn.execute(
        f"SELECT {_SEL} FROM workflow_finding f WHERE f.run_id = %s::uuid AND (%s::text IS NULL OR f.step_id = %s) ORDER BY f.step_id, f.severity, f.code",
        (run_id, step_id, step_id)).fetchall())


def frozen(conn: psycopg.Connection, dataset_id: str) -> dict | None:
    """The findings of the dataset's newest finished run, for a release snapshot."""
    from . import workflows
    where, args = workflows._run_scope(conn, dataset_id)   # noqa: SLF001 - a member's runs are its project's
    run = conn.execute(
        f"""SELECT id::text FROM workflow_run WHERE {where} AND status = 'done'
             AND EXISTS (SELECT 1 FROM workflow_finding f WHERE f.run_id = workflow_run.id)
           ORDER BY created_at DESC LIMIT 1""", args).fetchone()
    if not run:
        return None
    rows = for_run(conn, run[0])
    gid = conn.execute("SELECT group_id::text FROM dataset WHERE id = %s::uuid", (dataset_id,)).fetchone()
    if gid and gid[0] and gid[0] != dataset_id:                   # a member: the findings on its own records
        own = {r[0] for r in conn.execute("SELECT id::text FROM record WHERE dataset_id = %s::uuid", (dataset_id,)).fetchall()}
        rows = [f for f in rows if not f.get("record_id") or f["record_id"] in own]
    by_sev: dict[str, int] = {}
    for f in rows:
        by_sev[f["severity"]] = by_sev.get(f["severity"], 0) + 1
    return {"run_id": run[0], "n": len(rows), "by_severity": by_sev, "findings": rows}


def summary_for_dataset(conn: psycopg.Connection, dataset_id: str) -> dict | None:
    fz = frozen(conn, dataset_id)
    if not fz:
        return None
    by_check: dict[str, int] = {}
    for f in fz["findings"]:
        by_check[f["check"]] = by_check.get(f["check"], 0) + 1
    return {"run_id": fz["run_id"], "findings": fz["n"], "by_severity": fz["by_severity"], "by_check": by_check}


def is_json(x: Any) -> bool:
    return isinstance(x, (dict, list, str, int, float, bool)) or x is None
