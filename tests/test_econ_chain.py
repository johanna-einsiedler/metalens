"""The economics workflow that runs from the PDF (``econ-chain``): the four reading passes of the
Robustness-at-Scale chain (table inventory, one call per regression table with the table's pages
shown as images, stated claims, claim map), the two documents assembled from their answers (the
tables and the claims datasets of one project), then the headline step, the checks and the joint
review of the upload route. The model is faked at ``providers.generate_json``; the run skips
without Postgres."""
from __future__ import annotations

import json
import os
import re
import sys
import uuid

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for p in (_ROOT, _HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

from test_analysis_table import _db_ok                           # noqa: E402
from test_workflows import _client, _force_local, _sha           # noqa: E402

from paperlens import chains, passes, providers, records, workflows   # noqa: E402
from paperlens import workflow_spec as ws                        # noqa: E402
from paperlens.chains.robustness import claims as RCL            # noqa: E402
from paperlens.chains.robustness import computes as RC           # noqa: E402
from paperlens.chains.robustness import passes as RP             # noqa: E402
from paperlens.chains.robustness import text as RX               # noqa: E402

ABSTRACT = "We study schooling in rural areas. We find that schooling increases earnings."
INTRO = "Table 2 shows that an additional year of schooling raises earnings by twelve percent."
PAGES = [
    f"Schooling and earnings\nAbstract\n{ABSTRACT}\n1. Introduction\n{INTRO}\nTable 1 describes the sample.",
    "TABLE 1-SUMMARY STATISTICS\nMean SD\nSchooling 8.1 2.3\nEarnings 4.2 1.9",
    "TABLE 2-SCHOOLING AND EARNINGS\n(1) (2)\nSchooling 0.120*** 0.095**\n(0.030) (0.040)\nObservations 1,200 1,150\nNotes: Standard errors in parentheses.",
]


def _paper(tag: str = "") -> bytes:
    import fitz
    d = fitz.open()
    for i, text in enumerate(PAGES):
        d.new_page().insert_text((72, 90), text + (f"\n{tag}" if tag and i == 0 else ""), fontsize=10)
    b = d.tobytes(); d.close()
    return b


def _column(art: str, k: int, coef: str, se: str, nobs: str) -> dict:
    num = lambda s: float(re.sub(r"[^0-9.\-]", "", s))            # noqa: E731
    cells = [{"row_label": "Schooling", "column_label": f"({k})", "row_index": 0, "col_index": k - 1, "raw_text": coef, "numeric_value": num(coef),
              "row_type": "coefficient", "refers_to": None, "significance_stars": coef.count("*"), "significance_level": None, "is_string": False, "statistic_detail": None},
             {"row_label": "", "column_label": f"({k})", "row_index": 1, "col_index": k - 1, "raw_text": se, "numeric_value": num(se),
              "row_type": "se", "refers_to": 0, "significance_stars": 0, "significance_level": None, "is_string": False, "statistic_detail": None},
             {"row_label": "Observations", "column_label": f"({k})", "row_index": 2, "col_index": k - 1, "raw_text": nobs, "numeric_value": num(nobs),
              "row_type": "statistic_n_obs", "refers_to": None, "significance_stars": 0, "significance_level": None, "is_string": False, "statistic_detail": None}]
    return {"regression_id": f"{art}::T2::_::C{k}", "table_number": "Table 2", "table_title": "Schooling and earnings", "page": "3", "panel": None, "column": f"({k})",
            "outcome_variable": "Log earnings", "cells": cells, "target_regressors": [{"name": "Schooling", "row_index": 0, "why": "the treatment"}],
            "spec": {"model_type": "OLS" if k == 1 else "IV", "fixed_effects": ["village"], "controls": ["age"], "se_type": "clustered", "weights_type": "none",
                     "iv": None if k == 1 else {"endogenous": "Schooling", "instruments": ["distance to school"]}, "cluster_level": "village"},
            "evidence": [{"snippet": "Standard errors in parentheses.", "page": "3", "source": "table_notes", "field": "cells"}], "notes": None}


class _Model:
    """Answers each pass's request by the stage prompt it carries; records what it was shown."""
    def __init__(self):
        self.calls: list[dict] = []
        self.empty_tables = 0          # how many per-table answers come back with no regression first
        self.cut_tables = False        # every per-table answer cut by the output cap

    def __call__(self, model, api_key, *, system, user, schema, max_tokens, base_url=None, images=None, **kw):
        kind = ("inventory" if "# Inventory the paper's tables" in user else "table" if "# Extract every regression in ONE table" in user
                else "stated" if "# Stated claims, protocol v2" in user else "map" if "# Claim map, protocol v1" in user else "?")
        self.calls.append({"kind": kind, "system": system, "user": user, "schema": schema, "max_tokens": max_tokens,
                           "images": [im["label"] for im in images or []], "model": model})
        ok = lambda obj: (json.dumps(obj), "stop", {"prompt": 100, "completion": 20, "total": 120}, "fake-1")   # noqa: E731
        if kind == "inventory":
            return ok({"tables": [{"table_number": "Table 1", "table_title": "Summary statistics", "page": "2", "is_regression_table": False, "n_columns_estimated": 0},
                                  {"table_number": "Table 2", "table_title": "Schooling and earnings", "page": "3", "is_regression_table": True, "n_columns_estimated": 2}],
                       "paper": {"title": "Schooling and  earnings", "authors": ["A. Author", "B. Author"], "year": 2019, "journal": None, "doi": "https://doi.org/10.1000/xyz.1."}})
        if kind == "table":
            if self.cut_tables:
                return '{"table_number": "Table 2", "regressions": [{"regr', "length", {"prompt": 100, "completion": 60000, "total": 60100}, "fake-1"
            if self.empty_tables > 0:                       # the header alone, the list left out: what an enforced schema made a model answer
                self.empty_tables -= 1
                return ok({"table_number": "Table 2", "table_title": "Schooling and earnings", "page": "3", "is_regression_table": True})
            art = re.search(r"exactly `([^`:]+)::T2::", user).group(1)
            return ok({"table_number": "Table 2", "table_title": "Schooling and earnings", "page": "3", "is_regression_table": True,
                       "regressions": [_column(art, 1, "0.120***", "(0.030)", "1,200"), _column(art, 2, "0.095**", "(0.040)", "1,150")]})
        if kind == "stated":
            return ok({"abstract_text": ABSTRACT, "claim_source": "abstract", "not_applicable": None, "claims": [
                {"id": "S1", "type": "edge", "cause": "schooling", "effect": "earnings", "sign": "+", "statement": "schooling increases earnings",
                 "anchor": {"quote": "We find that schooling increases earnings."}, "refined_by_introduction": False,
                 "scope": {"setting": "rural areas", "period": None, "population": None, "identification": None}, "magnitude_stated": None,
                 "evidence": [{"quote": "We find that schooling increases earnings.", "page": "1", "section": "abstract", "role": "anchor"}],
                 "support": "explicit", "support_note": None, "source_section": "abstract", "qualifies": [], "moderator": None, "relation": None}]})
        if kind == "map":
            rid = re.search(r"- `([^`]+::T2::_::C1)`", user).group(1)
            return ok({"claims": [{"id": "S1", "confidence": "high", "unmatched_reason": None,
                                   "introduction_evidence": [{"quote": INTRO, "page": "1", "section": "introduction"}],
                                   "matches": [{"regression_id": rid, "target_row": 0, "estimand": "S1/all/all", "subgroup": None, "horizon": None, "role": "main",
                                                "treatment_relation": "direct", "outcome_relation": "direct", "sign_consistent": True, "pointed_to": "reference",
                                                "pointer_quote": INTRO, "preferred_wording": False, "derivation": None, "why": "The baseline column."},
                                               {"regression_id": rid.replace("::C1", "::C2"), "target_row": 0, "estimand": "S1/all/all", "subgroup": None, "horizon": None,
                                                "role": "robustness", "treatment_relation": "direct", "outcome_relation": "direct", "sign_consistent": True,
                                                "pointed_to": "none", "pointer_quote": None, "preferred_wording": False, "derivation": None, "why": "The IV column."}]}]})
        raise AssertionError("an unexpected request")


# ── the pieces, on plain data ───────────────────────────────────────────────────────────────

def test_the_reading_passes_are_registered_at_their_pins_and_the_workflow_names_them() -> None:
    reg = chains.load()
    spec = workflows.load_all()["econ-chain"]
    assert ws.validate(spec) == ([], []) and workflows.later_problems(spec) == []
    by = ws.steps_by_id(spec)
    assert [s["id"] for s in spec["steps"]] == ["inventory", "extract_tables", "stated_claims", "claim_map", "tables", "claims", "headlines",
                                                 "contract_tables", "numbers", "contract_claims", "links", "joint", "release"]
    for sid in ("inventory", "extract_tables", "stated_claims", "claim_map"):
        assert by[sid]["pass"] == chains.pin(f"robustness.{sid}") and reg[f"robustness.{sid}"]["kind"] == "pass"
    assert by["extract_tables"]["reads"] == ["inventory"] and by["claim_map"]["reads"] == ["stated_claims", "extract_tables"]
    assert ws.roles(spec).keys() == {"tables", "claims"} and by["tables"]["fn"] == "robustness.assemble_tables" and by["claims"]["fn"] == "robustness.assemble_claims"
    assert by["headlines"]["edits"] == "tables" and by["headlines"]["reads"] == ["claims"] and by["release"]["gate"] == ["tables", "claims", "joint"]
    # a paper is planned at three calls and ten for its tables; what the tables do not use is given back
    assert {s: workflows.calls_per_paper(spec, s) for s in ("inventory", "extract_tables", "stated_claims", "claim_map")} == \
        {"inventory": 1, "extract_tables": 10, "stated_claims": 1, "claim_map": 1}
    # the stage prompts are the project's files; the claims prompts carry the adapter and the addendum of its stage scripts
    assert "No abstract text is attached to this prompt" in chains.prompt_text("robustness.stated_claims", "adapter")
    assert "exactly one `main` per estimand" in chains.prompt_text("robustness.claim_map", "addendum")
    # the upload route stays for the projects declared on it, off the page
    econ = workflows.load_all()["econ"]
    assert econ["meta"]["hidden"] is True and [s["id"] for s in econ["steps"]][:2] == ["tables", "claims"] and econ["steps"][0]["source"] == "supplied"
    assert [s for s in econ["steps"] if s["id"] in ("headlines", "joint", "release")] == [s for s in spec["steps"] if s["id"] in ("headlines", "joint", "release")]


def test_a_tables_caption_is_found_in_the_page_texts_not_where_the_text_mentions_it() -> None:
    pages = RX.Pages(["Table 3 shows the main result.\nTable 30 is in the appendix.", "TABLE 3—EFFECTS OF X ON Y\n(1) (2)", "Table 3A. Other things", "Table A1: Balance", "Table 4\nRobustness"])
    tabs = [{"table_number": "Table 3", "table_title": "Effects of X on Y", "page": "101"}, {"table_number": "Table 3A", "table_title": "Other things", "page": "102"},
            {"table_number": "Table A1", "table_title": "Balance", "page": "103"}, {"table_number": "Table 4", "table_title": "Robustness", "page": "104"},
            {"table_number": "Table 9", "table_title": "Printed nowhere", "page": "103"}]
    assert RX.locate_tables(pages, tabs) == {"Table 3": 2, "Table 3A": 3, "Table A1": 4, "Table 4": 5, "Table 9": 4}   # the last by its printed page and the others' offset
    assert RX.table_slug("Table A.3") == "TA3" and RX.table_slug("Table 2") == "T2"
    assert RX.cell_snippet("0.12***", RX.Pages(["Schooling 0.12 (0.03)"]), 1) == "0.12"


def test_the_schema_sent_to_a_provider_has_its_references_written_out() -> None:
    sch = RP.plain_schema(chains.schema("robustness.extract_tables"))
    text = json.dumps(sch)
    assert "$ref" not in text and "$defs" not in text and '"title"' not in text and '"default"' not in text
    cell = sch["properties"]["regressions"]["items"]["properties"]["cells"]["items"]
    assert cell["properties"]["raw_text"]["type"] == "string" and "row_index" in cell["required"]
    assert RP.plain_schema(None) is None


def test_the_claim_checks_annotate_quotes_against_the_page_texts() -> None:
    pn = RCL.pages_norm(PAGES)
    doc = {"abstract_text": ABSTRACT, "claims": [{"id": "S1", "type": "edge", "cause": "schooling", "effect": "earnings", "sign": "+", "support": "explicit",
                                                   "statement": "schooling increases earnings", "anchor": {"quote": "We find that schooling increases earnings."},
                                                   "evidence": [{"quote": "Schooling pays off handsomely in the cities.", "section": "introduction", "role": "gives_direction"}]}]}
    RCL.finalise_stated(doc, pn)
    assert doc["abstract_source"] == "printed" and doc["claim_source"] == "abstract"
    c = doc["claims"][0]
    assert c["anchor"]["in_abstract"] is True and c["evidence"][0] == {"quote": "We find that schooling increases earnings.", "page": None, "section": "abstract", "role": "anchor",
                                                                      "quote_verified": True, "pdf_page": 1, "match_ratio": 1.0, "verified_in": "pdf"}
    assert c["evidence"][1]["quote_verified"] is False and c["flags"] == ["unverified_quote"] and doc["checks"]["problems"] == []
    assert RCL.verify_quote("an additional year of schooling raises earnings", pn)[:2] == (True, 1)


# ── the run ─────────────────────────────────────────────────────────────────────────────────

def _project(c, H) -> tuple[str, dict]:
    r = c.post("/api/workflow-datasets", headers=H, json={"workflow": "econ-chain", "title": "From the PDFs"})
    assert r.status_code == 200, r.text
    wd = r.json(); assert wd["workflow"].startswith("econ-chain@")
    for role in ("tables", "claims"):
        g = c.post(f"/api/datasets/{wd['id']}/group/link", headers=H, json={"role": role, "create": True})
        assert g.status_code == 200, g.text
    return wd["id"], g.json()["roles"]


def test_a_paper_is_read_from_its_pdf_into_the_two_linked_datasets(monkeypatch) -> None:
    if not _db_ok():
        pytest.skip("no Postgres")
    _force_local(monkeypatch)
    model = _Model(); monkeypatch.setattr(providers, "generate_json", model)
    conn = records.connect(); records.init_db(conn)
    sess = f"econ-chain-{uuid.uuid4().hex[:6]}"
    c, H = _client(sess)
    wid, roles = _project(c, H)
    pdf = _paper(sess); sha = _sha(pdf)
    staged = [{"sha256": sha, "filename": "aer_1_2_3.pdf"}]
    plan = c.post(f"/api/datasets/{wid}/workflow/plan", headers=H, json={"new_pdfs": staged}).json()
    assert plan["n_calls"] == 13 and [s["kind"] for s in plan["steps"]][:6] == ["pass", "pass", "pass", "pass", "compute", "compute"]
    run = c.post(f"/api/datasets/{wid}/workflow/runs", headers=H, json={"new_pdfs": staged}).json(); rid = run["id"]
    r = c.post(f"/api/workflow-runs/{rid}/papers", headers=H, files={"pdf": ("aer_1_2_3.pdf", pdf, "application/pdf")}, data={"api_key": "k", "model": "fake-model"})
    assert r.status_code == 200, r.text
    assert r.json()["done"] == ["inventory", "extract_tables", "stated_claims", "claim_map"]
    # four requests: each gives the paper's text first, then the stage's prompt, then the schema; only the table's request shows pages
    assert [x["kind"] for x in model.calls] == ["inventory", "table", "stated", "map"]
    for x in model.calls:
        assert x["user"].startswith("=== PAGE 1 ===") and "## How this paper is given to you" in x["user"] and x["user"].rstrip().endswith("```")
        # the schema is in the text, its references written out; the provider is asked for JSON, not handed the schema to enforce
        assert x["system"].startswith("You read one economics research paper") and x["schema"] is None and "$ref" not in x["user"] and '"properties"' in x["user"]
    assert [x["images"] for x in model.calls] == [[], ["PDF page 3"], [], []]                # the caption's page; the paper has no page after it
    assert [x["max_tokens"] for x in model.calls] == [8000, 60000, 16000, 32000]
    table_call = model.calls[1]["user"]
    assert "Extract **Table 2**" in table_call and "exactly `aer_1_2_3::T2::<panel>::C<column>`" in table_call and "## The pages of this table, as images" in table_call
    assert "## A. Stated claims" in model.calls[3]["user"] and "- `aer_1_2_3::T2::_::C1` [col (1)]" in model.calls[3]["user"] and '[0] "Schooling" = 0.120***' in model.calls[3]["user"]
    # the answers, in the stage scripts' shapes, with the checks' annotations
    out = lambda step: c.get(f"/api/workflow-runs/{rid}/passes/{step}/{sha}", headers=H).json()      # noqa: E731
    inv, ex, st, mp = (out(s) for s in ("inventory", "extract_tables", "stated_claims", "claim_map"))
    assert [(t["table_number"], t["pdf_page"]) for t in inv["output"]["tables"]] == [("Table 1", 2), ("Table 2", 3)]
    # the first call also reads what the paper prints about itself: a bare PDF has no other source for its title
    assert inv["output"]["paper"] == {"title": "Schooling and earnings", "authors": ["A. Author", "B. Author"], "year": 2019, "doi": "10.1000/xyz.1"}
    assert "## Also: the paper itself" in model.calls[0]["user"] and '"paper"' in model.calls[0]["user"] and "## Also: the paper itself" not in model.calls[1]["user"]
    assert ex["n_calls"] == 1 and ex["output"]["artid"] == "aer_1_2_3" and ex["output"]["tables_failed"] == [] and len(ex["output"]["regressions"]) == 2
    assert ex["output"]["tables"] == [{"table_number": "Table 2", "is_regression_table": True, "n_regressions": 2, "pdf_page": 3, "pages_shown": [3]}]
    assert st["output"]["abstract_source"] == "printed" and st["output"]["checks"] == {"problems": [], "warnings": []} and st["output"]["claims"][0]["evidence"][0]["pdf_page"] == 1
    assert mp["output"]["checks"]["problems"] == [] and mp["output"]["claims"][0]["matches"][0]["pointer_pdf_page"] == 1 and mp["findings"] == 0
    # the run: the two documents, the headline step, the checks; the joint review holds only the release
    view = c.get(f"/api/workflow-runs/{rid}", headers=H).json()
    s_by = {s["step_id"]: s for s in view["steps"]}
    assert view["status"] == "done", (view["status"], view.get("error"), [(k, v["status"], v.get("error")) for k, v in s_by.items()],
                                      [(p["step_id"], p["status"], p["error"]) for p in view["papers"] if p.get("error")])
    assert s_by["tables"]["outputs"]["n_papers"] == 1 and s_by["claims"]["outputs"]["n_papers"] == 1 and s_by["headlines"]["outputs"]["edited_records"] == 2
    tdocs = c.get("/api/documents", headers=H, params={"dataset": roles["tables"]["dataset_id"]}).json()["documents"]
    cdocs = c.get("/api/documents", headers=H, params={"dataset": roles["claims"]["dataset_id"]}).json()["documents"]
    assert len(tdocs) == 1 and len(cdocs) == 1
    tv = c.get(f"/api/documents/{tdocs[0]['document_id']}/view", headers=H).json()
    fv = {r_["field_values"]["regression_id"]: r_["field_values"] for r_ in tv["records"]}
    c1, c2 = fv["aer_1_2_3::T2::_::C1"], fv["aer_1_2_3::T2::_::C2"]
    assert (c1["table_number"], c1["column"], c1["page"], c1["model_type"], c1["se_type"]) == ("Table 2", "(1)", "3", "OLS", "clustered")
    assert (c2["model_type"], c2["iv_endogenous"], c2["iv_instruments"]) == ("2SLS", "Schooling", ["distance to school"])
    assert [(x["row_type"], x["raw_text"], x["refers_to"]) for x in c1["cells"]] == [("coefficient", "0.120***", None), ("se", "(0.030)", 0), ("statistic_n_obs", "1,200", None)]
    assert c1["target_regressors"][0]["name"] == "Schooling" and c1["target_regressors"][0]["row_index"] == 0
    assert (c1["headline"], c1["n_main"], c1["main_of"], c1["pointed"]) == (True, 1, ["S1"], True) and (c2["headline"], c2["n_main"]) == (False, 0)
    assert [(t["table_number"], t["is_regression_table"]) for t in tv["paper_metadata"]["table_inventory"]] == [("Table 1", False), ("Table 2", True)]
    assert (tv["paper_metadata"]["title"], tv["paper_metadata"]["doi"], tv["paper_metadata"]["year"]) == ("Schooling and earnings", "10.1000/xyz.1", 2019)
    assert tv["chain"]["kind"] == "compute" and [s_["step"] for s_ in tv["chain"]["stages"]] == ["inventory", "extract_tables"]
    cv = c.get(f"/api/documents/{cdocs[0]['document_id']}/view", headers=H).json()
    assert cv["paper_metadata"]["title"] == "Schooling and earnings" and cv["paper_metadata"]["abstract_source"] == "printed"
    assert not [f for f in c.get(f"/api/workflow-runs/{rid}", headers=H).json()["steps"] if f["step_id"].startswith("contract") and (f.get("outputs") or {}).get("findings")]   # both documents meet their contract
    claim = cv["records"][0]["field_values"]
    assert (claim["claim_id"], claim["type"], claim["sign"], claim["anchor_quote"], claim["intro_sentence"]) == ("S1", "edge", "+", "We find that schooling increases earnings.", INTRO)
    res = claim["results"]
    assert [(x["role"], x["source_table"], x["column"], x["point_estimate"], x["estimate_se"]) for x in res] == [("main", "Table 2", "(1)", 0.12, 0.03), ("robustness", "Table 2", "(2)", 0.095, 0.04)]
    assert "points to this estimate by reference" in res[0]["why"]
    joint = s_by["joint"]["review"]
    assert joint["total"] == 3 and joint["satisfied"] is False and joint["blocks"] == "release", joint      # two columns and one claim
    # a second run over the same paper makes no call: every answer is reused
    n = len(model.calls)
    run2 = c.post(f"/api/datasets/{wid}/workflow/runs", headers=H, json={"new_pdfs": staged, "reextract": True}).json()
    assert c.post(f"/api/workflow-runs/{run2['id']}/papers", headers=H, files={"pdf": ("aer_1_2_3.pdf", pdf, "application/pdf")},
                  data={"api_key": "k", "model": "fake-model"}).status_code == 200
    assert len(model.calls) == n
    conn.close()


def test_a_table_that_cannot_be_read_costs_that_table_and_is_named_on_the_paper(monkeypatch) -> None:
    if not _db_ok():
        pytest.skip("no Postgres")
    _force_local(monkeypatch)
    model = _Model(); model.cut_tables = True; monkeypatch.setattr(providers, "generate_json", model)
    conn = records.connect(); records.init_db(conn)
    sess = f"econ-cut-{uuid.uuid4().hex[:6]}"
    c, H = _client(sess)
    wid, roles = _project(c, H)
    pdf = _paper(sess); sha = _sha(pdf)
    run = c.post(f"/api/datasets/{wid}/workflow/runs", headers=H, json={"new_pdfs": [{"sha256": sha, "filename": "my paper (final).pdf"}]}).json(); rid = run["id"]
    r = c.post(f"/api/workflow-runs/{rid}/papers", headers=H, files={"pdf": ("my paper (final).pdf", pdf, "application/pdf")}, data={"api_key": "k", "model": "fake-model"})
    assert r.status_code == 200, r.text
    # two attempts at the table, each cut (a third would cost as much and end the same); the paper goes on without it: the
    # claims are read, and nothing is mapped without a call
    assert [x["kind"] for x in model.calls] == ["inventory", "table", "table", "stated"]
    ex = c.get(f"/api/workflow-runs/{rid}/passes/extract_tables/{sha}", headers=H).json()["output"]
    assert ex["regressions"] == [] and ex["tables_failed"] == ["Table 2"] and ex["failures"] == {"Table 2": "the answer was cut by the output cap"}
    assert ex["artid"] == "p" + sha[:10]                              # a file name that cannot be an id: the paper's hash stands in
    mp = c.get(f"/api/workflow-runs/{rid}/passes/claim_map/{sha}", headers=H).json()
    assert mp["n_calls"] == 0 and mp["output"]["claims"][0]["unmatched_reason"] == "no regression table was extracted from this paper"
    view = c.get(f"/api/workflow-runs/{rid}", headers=H).json()
    assert view["status"] == "done", (view["status"], [(s["step_id"], s["status"], s.get("error")) for s in view["steps"]])
    tdocs = c.get("/api/documents", headers=H, params={"dataset": roles["tables"]["dataset_id"]}).json()["documents"]
    tv = c.get(f"/api/documents/{tdocs[0]['document_id']}/view", headers=H).json()
    assert tv["records"] == [] or all(r_.get("screened_empty") for r_ in tv["records"])
    assert tv["paper_metadata"]["inventory_note"] == "Table 2 was not extracted (the answer was cut by the output cap)"
    # an answer without its list of regressions is no answer: the table is asked for again
    model2 = _Model(); model2.empty_tables = 1; monkeypatch.setattr(providers, "generate_json", model2)
    pdf2 = _paper(sess + "b"); sha2 = _sha(pdf2)
    run2 = c.post(f"/api/datasets/{wid}/workflow/runs", headers=H, json={"new_pdfs": [{"sha256": sha2, "filename": "second.pdf"}]}).json()
    assert c.post(f"/api/workflow-runs/{run2['id']}/papers", headers=H, files={"pdf": ("second.pdf", pdf2, "application/pdf")},
                  data={"api_key": "k", "model": "fake-model"}).status_code == 200
    assert [x["kind"] for x in model2.calls] == ["inventory", "table", "table", "stated", "map"]
    ex2 = c.get(f"/api/workflow-runs/{run2['id']}/passes/extract_tables/{sha2}", headers=H).json()
    assert ex2["n_calls"] == 2 and len(ex2["output"]["regressions"]) == 2 and ex2["output"]["tables_failed"] == []
    conn.close()


def test_a_call_shows_the_pages_it_names_as_images(tmp_path, monkeypatch) -> None:
    """``ctx.call(pages=[…])``: the PDF pages rendered once from the PDF the run keeps and handed
    to the provider after the text; a provider without vision gets the text alone."""
    from paperlens import pdf_utils, storage
    pdf = _paper()
    assert sorted(pdf_utils.pdf_pages_to_images(pdf, [3, 1, 3, 9])) == [1, 3]                       # by page, once each, none the PDF lacks
    monkeypatch.setenv("PAPERLENS_STORAGE", "local"); monkeypatch.setenv("PAPERLENS_STORAGE_DIR", str(tmp_path))
    store = storage.get_store()
    store.put(storage.run_pdf_key("run-1", "sha-1"), pdf, "application/pdf")
    seen: dict = {}

    def fake(model, api_key, *, system, user, schema, max_tokens, base_url=None, **kw):
        seen.update(kw)
        return '{"ok": true}', "stop", {"prompt": 1, "completion": 1, "total": 2}, "fake-1"
    monkeypatch.setattr(providers, "generate_json", fake)
    ctx = passes.PassContext(entry={"id": "_demo.title"}, run_id="run-1", step_id="title", pdf_sha256="sha-1", pages=list(PAGES), paper={}, params={}, reads={}, model="m", store=store)
    assert ctx.call("s", "u", None, pages=[2, 3]) == {"ok": True}
    assert [im["label"] for im in seen["images"]] == ["PDF page 2", "PDF page 3"] and all(len(im["png"]) > 1000 for im in seen["images"])
    assert ctx.calls[0]["pages_shown"] == [2, 3]
    seen.clear(); ctx.call("s", "u", None)
    assert "images" not in seen                                                                       # a call without pages is as before
    # the blocks a chat provider takes: the text, then each page's label and picture
    blocks = providers.image_blocks("the text", [{"label": "PDF page 2", "png": "QUJD"}])
    assert blocks == [{"type": "text", "text": "the text"}, {"type": "text", "text": "PDF page 2"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]
