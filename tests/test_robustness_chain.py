"""The robustness chain: a project's deterministic steps (rendered from its package) run inside the
economics workflow over its two supplied datasets — the headline rule from the claims, written on
the tables through the audited path; a compute's ``reads`` naming data steps; chains installed
beside the engine. The workflow reads the paper only: nothing of the project's re-estimation is in
it (the package still holds the grading, for the project's own stage script). The run skips
without Postgres."""
from __future__ import annotations

import copy
import json
import os
import sys
import uuid

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for p in (_ROOT, _HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

from test_analysis_table import _db_ok, _seed                   # noqa: E402
from test_register_presets import CLAIMS                         # noqa: E402
from test_workflows import _client, _force_local, _pdf, _result, _sha   # noqa: E402

from paperlens import chains, records, workflows                 # noqa: E402
from paperlens import workflow_spec as ws                        # noqa: E402
from paperlens.chains.robustness import computes as RC           # noqa: E402


# ── the shared code, on plain dicts ────────────────────────────────────────────────────────

def test_grading_at_printed_precision_sign_never_ignored_scale_recorded() -> None:
    assert abs(RC.printed_tolerance("0.033", 0.033) - 0.0005) < 1e-15 and RC.printed_tolerance("1,234", 1234) == 0.5
    assert RC.detect_scale([(0.033, 3.3), (0.041, 4.1), (0.12, 12.0), (0.07, 7.0)])[0] == 100.0
    assert RC.detect_scale([(0.033, 3.3), (0.041, 4.1)]) == (1.0, "")            # too few cells to infer a scale
    truth = [{"regression_id": "T1::_::C1", "cells": [
        {"row_index": 0, "row_type": "coefficient", "row_label": "x", "raw_text": "0.033", "numeric_value": 0.033},
        {"row_index": 1, "row_type": "se", "row_label": "", "raw_text": "(0.010)", "numeric_value": 0.010},
        {"row_index": 2, "row_type": "coefficient", "row_label": "y", "raw_text": "-0.114", "numeric_value": -0.114},
        {"row_index": 3, "row_type": "statistic_n_obs", "row_label": "N", "raw_text": "1,234", "numeric_value": 1234},
        {"row_index": 4, "row_type": "string", "row_label": "FE", "raw_text": "Yes", "numeric_value": None}]}]
    targets = [{"regression_id": "T1::_::C1", "status": "ok", "method": "stata", "reason": None, "n_obs": 1230,
                "cells": [{"row_index": 0, "numeric_value": 0.0334}, {"row_index": 2, "numeric_value": 0.1139}]}]
    g = RC.grade_regressions(truth, targets)
    reg = g["per_reg"]["T1::_::C1"]
    assert (reg["n_cells"], reg["n_match"], reg["n_sign_flip"], reg["n_missing"]) == (3, 1, 1, 1)   # N and Yes are not graded
    assert reg["sample_mismatch"] is True and reg["n_obs_published"] == 1234
    assert [r["verdict"] for r in g["rows"]] == ["match", "missing", "sign_flip"]
    assert RC.closeness(g["rows"])["within_5pct"] == 1
    assert not hasattr(RC, "reproduction_fields")               # the grading is the project's; it writes nothing a Metalens contract holds


def test_the_headline_rule_reads_the_same_on_the_pipeline_files_and_on_the_import() -> None:
    stated = {"claims": [{"id": "S1", "type": "edge"}, {"id": "S2", "type": "not_causal"}]}
    mp = {"claims": [{"id": "S1", "matches": [{"regression_id": "p::T3::_::C1", "role": "main", "pointed_to": "reference"},
                                             {"regression_id": "p::T3::_::C2", "role": "supporting", "pointed_to": "none"}]},
                     {"id": "S2", "matches": [{"regression_id": "p::T4::_::C1", "role": "main", "pointed_to": "number"}]}]}
    links = RC.headline_links(stated, mp)
    assert set(links) == {"p::T3::_::C1"} and links["p::T3::_::C1"] == {"n_main": 1, "claims": {"S1"}, "pointed": True}
    assert RC.headline_links(stated, mp, excl={"p::T3::_::C1"}) == {}
    tables = [{"regression_id": "T3::_::C1", "table_number": "Table 3", "panel": None, "column": "(1)"},
              {"regression_id": "T3::_::C2", "table_number": "Table 3", "panel": "", "column": "(2)"}]
    claims = [{"claim_id": "S1", "type": "edge", "results": [
                  {"result_id": "R1", "role": "main", "source_table": "Table 3", "panel": None, "column": "(1)", "carries_stated_number": None,
                   "why": 'Tests it. The text points to this estimate by reference: "column 1 of Table 3"'},
                  {"result_id": "R2", "role": "supporting", "source_table": "Table 3", "panel": None, "column": "(2)"},
                  {"result_id": "R3", "role": "main", "source_table": "Table 9", "panel": None, "column": "(7)"}]},
              {"claim_id": "S2", "type": "not_causal", "results": [{"result_id": "R1", "role": "main", "source_table": "Table 3", "column": "(2)"}]}]
    head, unlinked = RC.headline_links_import(claims, tables)
    assert set(head) == {"T3::_::C1"} and head["T3::_::C1"] == {"n_main": 1, "claims": {"S1"}, "pointed": True}
    assert [(u["claim_id"], u["result_id"]) for u in unlinked] == [("S1", "R3")]


def test_an_installed_chain_registers_through_the_environment_and_never_shadows_a_bundled_one(tmp_path, monkeypatch) -> None:
    ext = tmp_path / "ext_chain"; ext.mkdir()
    (ext / "__init__.py").write_text('CHAIN_ID = "ext"\n\ndef _touch(ctx):\n    return {"records": {}, "paper": {}, "findings": []}\n\n'
                                     'def register():\n    return {"touch": {"kind": "compute", "label": "Touch", "produces": "fields", "fn": _touch}}\n')
    dup = tmp_path / "dup_demo"; dup.mkdir()
    (dup / "__init__.py").write_text('CHAIN_ID = "_demo"\n\ndef register():\n    raise AssertionError("a bundled id is never shadowed")\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("PAPERLENS_CHAINS", os.pathsep.join(["ext_chain", "dup_demo"]))
    chains.reset()
    try:
        reg = chains.load()
        assert "ext.touch" in reg and reg["ext.touch"]["base_dir"] == ext and reg["ext.touch"]["produces"] == "fields"
        assert "_demo.mark" in reg and "robustness.headlines" in reg
        assert "robustness.grade" not in reg                     # the grading runs in the pipeline: nothing in Metalens holds the re-estimated values
    finally:
        monkeypatch.delenv("PAPERLENS_CHAINS"); chains.reset(); chains.load()


def test_the_economics_workflows_validate_and_a_compute_may_read_a_data_step() -> None:
    wf = workflows.load_all()
    for wid in ("econ", "econ-regressions", "econ-claims"):
        errs, _ = ws.validate(wf[wid]); assert errs == [], (wid, errs)
    spec = wf["econ"]
    by = ws.steps_by_id(spec)
    assert [s["id"] for s in spec["steps"]] == ["tables", "claims", "headlines", "contract_tables", "numbers", "contract_claims", "links", "joint", "release"]
    assert by["headlines"]["reads"] == ["claims"] and by["headlines"]["edits"] == "tables" and by["release"]["gate"] == ["tables", "claims", "joint"]
    assert ws.roles(spec).keys() == {"tables", "claims"}                             # two datasets: the re-estimation is none of them
    # one review, the joint one; no step names a number of coders (a workflow step that did would make the one person of a
    # local installation a coder, and the joint review theirs alone), and none is routed by the project's re-estimation
    assert [s["id"] for s in spec["steps"] if s["kind"] == "review"] == ["joint"] and not any("coders" in s for s in spec["steps"])
    assert "sign_flip" not in json.dumps(spec) and "re-estimat" not in json.dumps(spec)
    bad = json.loads(json.dumps(spec)); next(s for s in bad["steps"] if s["id"] == "headlines")["reads"] = ["joint"]
    assert any("is not an earlier pass step or data step" in e for e in ws.validate(bad)[0])
    bad = json.loads(json.dumps(spec)); next(s for s in bad["steps"] if s["id"] == "headlines")["reads"] = ["tables"]
    assert any("does not read 'tables'" in e for e in ws.validate(bad)[0])          # the registration says what it reads


# ── the run ──────────────────────────────────────────────────────────────────────────────────

def test_the_economics_workflow_writes_the_headlines_on_the_tables(monkeypatch) -> None:
    if not _db_ok():
        pytest.skip("no Postgres")
    _force_local(monkeypatch)
    conn = records.connect(); records.init_db(conn)
    sess = f"rob-{uuid.uuid4().hex[:6]}"
    c, H = _client(sess)
    ds_t, _doc0 = _seed(conn, _result("p0", n=1), "econ-regression-tables", sess)
    r = c.post("/api/workflow-datasets", headers=H, json={"workflow": "econ", "datasets": {"tables": ds_t}})
    assert r.status_code == 200, r.text
    wd = r.json(); assert wd["workflow"].startswith("econ@")
    g = c.post(f"/api/datasets/{wd['id']}/group/link", headers=H, json={"role": "claims", "create": True}).json()
    assert set(g["roles"]) == {"tables", "claims"}
    panel = c.get(f"/api/datasets/{wd['id']}/workflow", headers=H).json()
    by = {s["id"]: s for s in panel["steps"]}
    assert by["headlines"]["kind"] == "compute" and "grade" not in by and "reproduced" not in by
    # the run: one new paper, two uploads; the headline step runs as the uploads close
    pdf = _pdf("w1"); sha = _sha(pdf)
    run = c.post(f"/api/datasets/{wd['id']}/workflow/runs", headers=H, json={"new_pdfs": [{"sha256": sha, "filename": "w1.pdf"}]}).json()
    assert run["status"] == "running" and run["now"]["phase"] == "waiting for uploads"
    tables = _result("w1", n=2)
    claims = copy.deepcopy(CLAIMS); claims["paper_metadata"]["doi"] = "10.1/w1"; claims["paper_metadata"]["title"] = "Paper w1"
    cl = claims["claims"][0]; cl["type"] = "edge"
    first = tables["regressions"][0]
    cl["results"] = [dict(cl["results"][0], result_id="R1", role="main", source_table=first["table_number"], panel=first.get("panel"),
                          column=first["column"], carries_stated_number=True)]
    for other in claims["claims"][1:]:
        other["results"] = []
    for step, doc in (("tables", tables), ("claims", claims)):
        r = c.post("/api/ingest-pdf", headers=H, files={"pdf": ("w1.pdf", pdf, "application/pdf")},
                   data={"result": json.dumps(doc), "run_id": run["id"], "step_id": step})
        assert r.status_code == 200, (step, r.text)
    view = c.get(f"/api/workflow-runs/{run['id']}", headers=H).json()
    s_by = {s["step_id"]: s for s in view["steps"]}
    # the compute ran as the second upload landed; the joint review holds only the release, so the run is done
    assert view["status"] == "done", (view["status"], view.get("error"), [(k, v["status"], v.get("error")) for k, v in s_by.items()],
                                      [(p["step_id"], p["status"], p["error"]) for p in view["papers"] if p.get("error")])
    assert s_by["headlines"]["status"] == "done"
    assert s_by["headlines"]["outputs"]["n_papers"] == 1 and s_by["headlines"]["outputs"]["edited_records"] == 2 and s_by["headlines"]["outputs"]["findings"] == 0
    # the tables document of the new paper carries the headline the step wrote, the paper its totals
    docs = c.get("/api/documents", headers=H, params={"dataset": ds_t}).json()["documents"]
    did = next(d["document_id"] for d in docs if (d.get("title") or "").endswith("w1") or d.get("filename") == "w1.pdf")
    v = c.get(f"/api/documents/{did}/view", headers=H).json()
    fv = {r_["field_values"]["regression_id"]: r_["field_values"] for r_ in v["records"]}
    c1, c2 = fv["w1::T3::_::C1"], fv["w1::T3::_::C2"]
    assert (c1["headline"], c1["n_main"], c1["main_of"], c1["pointed"]) == (True, 1, [cl["claim_id"]], True)
    assert (c2["headline"], c2["n_main"], c2["main_of"]) == (False, 0, [])
    assert "reproduction" not in c1 and "sign_flips" not in c2
    conn.rollback()
    pm = conn.execute("SELECT paper_metadata_raw FROM extraction_document WHERE id = %s::uuid", (did,)).fetchone()[0]
    assert pm["n_headline"] == 1 and pm["n_main_links"] == 1 and pm["n_main_unlinked"] == 0
    assert "n_sign_flips" not in pm and "match_rate" not in pm
    # the headline edits are audited corrections by the engine
    ev = conn.execute("""SELECT DISTINCT ve.verifier_kind, ve.status, ve.notes FROM verification_event ve JOIN record r ON r.id = ve.record_id
                         WHERE r.document_id = %s::uuid""", (did,)).fetchall()
    assert set(ev) == {("engine", "corrected", "compute:robustness.headlines")}
    assert conn.execute('SELECT count(*) FROM workflow_finding WHERE run_id = %s::uuid AND "check" LIKE %s', (run["id"], "robustness.%")).fetchone()[0] == 0
    # the joint review holds the release (the new paper's two columns and two claims), and it is the only review
    joint = s_by["joint"]["review"]
    assert joint["total"] == 4 and joint["satisfied"] is False and joint["blocks"] == "release", joint
    assert "flips" not in s_by
    # and the joint worklist is the owner's, whole: no step of the workflow made them a coder of their own project
    q = c.get(f"/api/workflow-runs/{run['id']}/queue/joint", headers=H).json()
    assert q["joint"] and len(q["documents"]) == 2 and q["progress"]["papers"] == 1 and len(q["items"]) == 4, q["progress"]
    assert conn.execute("SELECT count(*) FROM dataset_coder WHERE dataset_id = ANY(%s::uuid[])", ([ds_t, g["roles"]["claims"]["dataset_id"], wd["id"]],)).fetchone()[0] == 0
    conn.close()
