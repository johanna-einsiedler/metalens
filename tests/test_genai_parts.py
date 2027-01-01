"""Three steps of the GenAI-at-work chain as presets of their own — the study's design, the units
of the estimates, the estimates: each a cut of the whole contract, written by a script; each run
as a small workflow of the chain's own passes, read once, whose compute writes the document
through the chain's record assembly; each offered where a paper is turned into data. Needs
Postgres for the runs."""
from __future__ import annotations

import json
import os
import sys
import uuid

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for p in (_ROOT, _HERE, os.path.join(_ROOT, "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import genai_part_presets as GEN  # noqa: E402
from test_analysis_table import _db_ok  # noqa: E402
from test_workflows import _client, _force_local, _pdf, _sha  # noqa: E402

from paperlens import brands, chains, preset_spec as ps, presets, providers, records, workflow_cards, workflow_spec as ws, workflows  # noqa: E402

PARTS = {"genai-work-design": ["exhibits", "estimands", "design"], "genai-work-units": ["exhibits", "estimands"],
         "genai-work-estimates": ["exhibits", "estimands", "estimates"]}
CHAIN = "genai-work-chain"


def test_the_part_files_are_what_the_script_writes() -> None:
    for path, text in GEN.render().items():
        assert path.read_text(encoding="utf-8") == text, f"{path.name} is out of date: run scripts/genai_part_presets.py"


def test_each_part_is_a_cut_of_the_whole_contract_and_names_the_workflow_that_makes_it() -> None:
    allp = presets.load_all()
    whole = allp["genai-work-extraction"]
    wf_names = {f["name"]: f for f in whole["paper"]["fields"]}
    kids = {c["key"]: {f["name"]: f for f in c["fields"]} for c in whole["entries"]["children"]}
    for pid, passes_ in PARTS.items():
        spec = allp[pid]
        meta = spec["meta"]
        assert meta["mode"] == "import" and not (spec["prompt"].get("text") or "").strip()      # no prompt of its own: the passes hold them
        assert ps.runs_as(spec) == pid and not ps.made_elsewhere(spec) and meta["part_of"] == [CHAIN] and ps.has_card(spec)
        assert [a["family"] for a in meta["authors"]] == ["Einsiedler", "del Rio Chanona", "Teutloff"]
        for f in spec["paper"]["fields"]:
            assert f == wf_names[f["name"]], (pid, f["name"])                                   # word for word
        for c in spec["entries"]["children"]:
            if c["key"] == "estimands":
                continue
            for f in c["fields"]:
                assert f == kids[c["key"]][f["name"]], (pid, c["key"], f["name"])
        wf = workflows.get_workflow(pid)
        errs, _warns = ws.validate(wf)
        assert not errs, (pid, errs)
        by = {st["id"]: st for st in wf["steps"]}
        chain = {st["id"]: st for st in workflows.get_workflow(CHAIN)["steps"]}
        assert [st["id"] for st in wf["steps"]] == [*passes_, "document", "contract", "release"]
        for name in passes_:                                                                   # the chain's own pass at the chain's pin, read once
            assert by[name]["pass"] == chain[name]["pass"] and int(by[name].get("k") or 1) == 1 and not by[name].get("match")
        assert by["document"]["preset"] == presets.emit_schema_row(pid)["schema_id"] and chains.get(by["document"]["fn"])["produces"] == "document"
        assert wf["meta"]["hidden"] is True and pid not in workflow_cards.listed(brands.METALENS)   # reached through its preset, not listed
        runs = workflow_cards.runs_of(spec)
        assert runs["workflow"] == pid and runs["calls"] == len(passes_) and [s["id"] for s in runs["steps"]] == [*passes_, "document", "contract"]
    units = allp["genai-work-units"]
    est = next(c for c in units["entries"]["children"] if c["key"] == "estimands")
    assert [f["name"] for f in est["fields"]] == ["estimand_id", "arm", "vs_arm", "outcome", "measure", "subgroup", "horizon", "contrast_type", "reported_in", "statement"]
    assert not any("confidence" in f for f in est["fields"])
    assert [c["key"] for c in allp["genai-work-estimates"]["entries"]["children"]] == ["arms", "outcomes", "results"]
    assert [c["key"] for c in allp["genai-work-design"]["entries"]["children"]] == ["arms"] and len(allp["genai-work-design"]["paper"]["fields"]) == 17
    part_of = workflow_cards.by_preset()                      # parked: no brand lists them, the files still say what they are part of
    assert not set(PARTS) & set(workflow_cards.by_preset(brands.METALENS))
    assert all(part_of[pid] == [{"id": CHAIN, "title": "GenAI at work — Experiments"}] for pid in PARTS)


def test_a_part_is_called_an_extraction_preset_where_an_import_schema_is_named() -> None:
    """Its records are made here, by a workflow: a release, a citation file and the bundle's
    README call it an extraction preset, and only a preset made elsewhere an import schema."""
    from paperlens import preset_bundle, preset_releases
    allp = presets.load_all()
    part, tables = allp["genai-work-units"], allp["econ-regression-tables"]
    assert not ps.made_elsewhere(part) and ps.runs_as(part) == "genai-work-units"
    assert ps.made_elsewhere(tables) and ps.runs_as(tables) is None
    assert preset_releases._what(part) == "extraction preset" and preset_releases._what(tables) == "import schema"   # noqa: SLF001
    rel = {"number": 1, "created_at": "2026-12-05T00:00:00"}
    cff = preset_bundle.citation_cff(part, rel, doi=None, concept_doi=None, card_url=None)
    assert "Metalens extraction preset" in cff and "import schema" not in cff


def test_a_preset_may_name_a_workflow_only_when_it_has_no_prompt() -> None:
    spec = json.loads(json.dumps(presets.load_all()["summarize"]))
    spec["meta"]["workflow"] = "genai-work-units"
    errs, _ = ps.validate(spec)
    assert any("meta.workflow only applies" in e for e in errs)
    spec = json.loads(json.dumps(presets.load_all()["genai-work-units"]))
    spec["meta"]["part_of"] = "genai-work-chain"
    errs, _ = ps.validate(spec)
    assert any("meta.part_of must be a list" in e for e in errs)
    assert ps.made_elsewhere(presets.load_all()["register-tables"]) and ps.runs_as(presets.load_all()["register-tables"]) is None


def test_the_document_is_cut_to_the_fields_a_part_declares() -> None:
    from paperlens.chains.genai_work import parts
    preset = presets.load_all()["genai-work-units"]
    obj = {"paper_metadata": {"title": "T", "scale": "micro", "confidence": {"design": {"level": "high", "notes": ""}}},
           "tasks": [{"task_id": "T1", "task_name": "n", "task_label": "writing", "confidence": {"task": {"level": "medium", "notes": ""}, "complexity": {"level": "low", "notes": ""}},
                      "arms": [{"arm_id": "C", "ai_model": "x", "n_arm": 5, "confidence": {"arm": {"level": "medium", "notes": ""}}}],
                      "outcomes": [{"outcome_id": "O1", "outcome_name": "time"}], "results": [{"arm": "C"}], "estimands": [{"estimand_id": "E1", "arm": "T1", "nope": 1}]}],
           "evidence": [{"field": "paper_metadata.scale", "snippet": "a"}, {"field": "tasks[0]", "snippet": "b"}, {"field": "tasks[0].task_label", "snippet": "c"},
                        {"field": "tasks[0].arms[0].n_arm", "snippet": "d"}, {"field": "tasks[0].arms[0].ai_model", "snippet": "e"}, {"field": "tasks[0].results[0]", "snippet": "f"},
                        {"field": "tasks[0].estimands[0]", "snippet": "g"}, {"field": "tasks[0].outcomes[0]", "snippet": "h"}, {"field": "elsewhere", "snippet": "i"}]}
    out = parts.project(obj, preset)
    assert out["paper_metadata"] == {"title": "T"}                                              # no study field, no design confidence in the units
    t = out["tasks"][0]
    assert set(t) == {"task_id", "task_name", "confidence", "arms", "outcomes", "estimands"} and t["confidence"] == {"task": {"level": "medium", "notes": ""}}
    assert t["arms"] == [{"arm_id": "C", "n_arm": 5, "confidence": {"arm": {"level": "medium", "notes": ""}}}] and t["estimands"] == [{"estimand_id": "E1", "arm": "T1"}]
    assert [e["snippet"] for e in out["evidence"]] == ["b", "d", "g", "h"]


def _run_part(c, H, conn, pid: str, tag: str) -> tuple[dict, str, str]:
    """A part's project through the route the page calls, one synthetic paper with its pass
    outputs supplied (no model), the run to its end: (the run's view, the member dataset, the
    project)."""
    from test_genai_chain_p4 import _synthetic
    made = c.post(f"/api/presets/{pid}/project", headers=H, json={"title": f"{pid} {tag}"})
    assert made.status_code == 200, made.text
    proj = made.json()
    role = next(iter(ws.roles(workflows.get_workflow(pid))))
    member = proj["members"][role]
    assert proj["schema_id"] == presets.emit_schema_row(pid)["schema_id"] and member != proj["id"]
    pdf = _pdf(f"{tag}-{pid}"); sha = _sha(pdf)
    body = {"new_pdfs": [{"sha256": sha, "filename": "p.pdf"}], "use_credits": False}
    plan = c.post(f"/api/datasets/{proj['id']}/workflow/plan", headers=H, json=body).json()
    assert not plan["workflow"]["problems"] and plan["n_calls"] == len(PARTS[pid]), (plan["workflow"]["problems"], plan["n_calls"])
    run = c.post(f"/api/datasets/{proj['id']}/workflow/runs", headers=H, json=body)
    assert run.status_code == 200, run.text
    rid = run.json()["id"]
    ex, es, em, de, pages = _synthetic()
    assert c.post(f"/api/workflow-runs/{rid}/papers", headers=H, files={"pdf": ("p.pdf", pdf, "application/pdf")},
                  data={"dispatch": "false", "pages": json.dumps(pages), "title": "A synthetic paper"}).status_code == 200
    outs = {"exhibits": ex, "estimands": es, "estimates": em, "design": de}
    for step in PARTS[pid]:
        r = c.post(f"/api/workflow-runs/{rid}/passes/{step}/{sha}", headers=H, json={"output": outs[step], "prompt_sha256": chains.prompt_sha(f"genai_work.{step}")})
        assert r.status_code == 200, (step, r.text)
    view = c.get(f"/api/workflow-runs/{rid}", headers=H).json()
    return view, member, proj["id"]


def test_each_part_runs_to_a_document_under_its_preset(monkeypatch) -> None:
    if not _db_ok():
        pytest.skip("no Postgres")
    _force_local(monkeypatch)
    monkeypatch.setattr(providers, "generate_json", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model call expected")))
    conn = records.connect(); records.init_db(conn)
    chains.load()
    tag = uuid.uuid4().hex[:6]
    c, H = _client(f"parts-{tag}")
    want_kids = {"genai-work-design": {"arms"}, "genai-work-units": {"arms", "outcomes", "estimands"}, "genai-work-estimates": {"arms", "outcomes", "results"}}
    for pid in PARTS:
        view, member, _proj = _run_part(c, H, conn, pid, tag)
        errors = [(s["step_id"], s.get("error")) for s in view["steps"] if s.get("error")] + [(p_["step_id"], p_["error"]) for p_ in view.get("papers") or [] if p_.get("error")]
        assert view["status"] in ("done", "waiting_release", "gate"), (pid, view["status"], errors)
        assert not errors, (pid, errors)
        row = conn.execute("""SELECT r.field_values, d.paper_metadata_raw, r.schema_id, d.id::text FROM record r JOIN extraction_document d ON d.id = r.document_id
                              WHERE r.dataset_id = %s::uuid""", (member,)).fetchall()
        assert len(row) == 1, (pid, len(row))                                                  # one task, one record, in the role's dataset
        fv, meta, sid, doc = row[0]
        assert sid == presets.emit_schema_row(pid)["schema_id"]
        kids = {k for k, v in fv.items() if isinstance(v, list) and v and isinstance(v[0], dict)}
        assert kids == want_kids[pid], (pid, kids)
        assert fv["task_id"] == "T1" and [a["arm_id"] for a in fv["arms"]] == ["C", "T1"]
        n_ev = conn.execute("SELECT count(*) FROM evidence_span WHERE document_id = %s::uuid", (doc,)).fetchone()[0]
        assert n_ev >= 1, pid
        if pid == "genai-work-units":
            e = fv["estimands"][0]
            assert (e["arm"], e["vs_arm"], e["outcome"], e["measure"], e["subgroup"], e["contrast_type"]) == ("T1", "C", "O1", "time to complete", "full sample", "ai_vs_no_ai")
            assert "results" not in fv
        if pid == "genai-work-estimates":
            rows = fv["results"]
            assert any(r_.get("effect_value") == -3.0 and r_.get("vs_arm") == "C" for r_ in rows) and "estimands" not in fv
        if pid == "genai-work-design":
            assert isinstance(meta, dict) and "results" not in fv and "outcomes" not in fv
    conn.close()


def test_the_picker_offers_the_parts_and_the_project_route_asks_for_a_login(monkeypatch) -> None:
    if not _db_ok():
        pytest.skip("no Postgres")
    monkeypatch.delenv("PAPERLENS_BRAND", raising=False)
    monkeypatch.delenv("PAPERLENS_LOCAL_MODE", raising=False)
    conn = records.connect(); records.init_db(conn); conn.close()
    c, H = _client(f"pick-{uuid.uuid4().hex[:6]}")
    rows = {r["preset_id"]: r for r in c.get("/api/presets", headers=H).json()["presets"]}
    assert not set(PARTS) & set(rows)                                                            # parked (brands.PARKED): the picker does not offer them
    assert "genai-work-extraction" not in rows and "register-tables" not in rows                # an import schema made elsewhere stays out of the picker
    assert "runs" not in rows["summarize"]
    masem = {r["preset_id"] for r in c.get("/api/presets", headers={**H, "host": "maseminer.metalens.tech"}).json()["presets"]}
    assert not masem & set(PARTS)                                                               # MASEMiner's picker is unchanged
    r = c.post("/api/presets/genai-work-units/project", headers=H, json={})
    assert r.status_code == 401 and "Log in" in r.json()["detail"]                              # a run of several calls needs an account
    assert c.post("/api/presets/summarize/project", headers=H, json={}).status_code == 404
    cards = {x["id"]: x for x in c.get("/api/presets/cards").json()["cards"]}
    assert not set(PARTS) & set(cards)                                                           # nor does the inventory list them; a part's own page still opens
    assert cards["masem-direct"]["runs"] is None
    card = c.get("/api/presets/genai-work-estimates/card").json()
    assert [s["id"] for s in card["runs"]["steps"]] == ["exhibits", "estimands", "estimates", "document", "contract"] and card["prompt"] is None
    doc = c.get("/api/workflows/genai-work-estimates/steps/estimates")                          # a step of a part explains itself, as a step of the chain does
    assert doc.status_code == 200 and doc.json()["prompts"] and doc.json()["code"]
    assert c.get("/api/workflows/genai-work-estimates/steps/document").json()["code"][0]["name"].endswith("part_estimates")
