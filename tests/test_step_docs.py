"""A step of a workflow explained (``step_docs``): what it does, how it works, the prompt it
sends and the Python it runs, read from the declaration and the registries; the endpoint the
workflow's page calls when a step of its diagram is clicked; the checks' two-sentence
descriptions; the Presets page as a section of the Workflows page on Metalens. Skips without
Postgres."""
from __future__ import annotations

import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for p in (_ROOT, _HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

from test_coders import _account
from test_workflows import _skip

from paperlens import app as appmod, checks, records, step_docs, workflows

SRC = "https://github.com/johanna-einsiedler/metalens"


def _client():
    from fastapi.testclient import TestClient
    return TestClient(appmod.app)


def _docs(conn, wid: str) -> dict[str, dict]:
    spec = workflows.get_workflow(wid)
    return {st["id"]: step_docs.describe(conn, spec, st["id"], source_url=SRC) for st in spec["steps"]}


def test_every_registered_check_says_what_it_checks_in_two_sentences() -> None:
    for cid, reg in checks.REGISTRY.items():
        text = reg.get("description")
        assert isinstance(text, str) and text.strip(), cid
        assert len(re.findall(r"[.!?](?:\s|$)", text)) == 2, (cid, text)                 # two sentences, no more
        assert step_docs.check_callable(reg) is not None and step_docs.check_callable(reg).__name__ != "<lambda>", cid


def test_a_chain_step_is_explained_with_its_prompts_and_its_python() -> None:
    _skip()
    conn = records.connect(); records.init_db(conn)
    d = _docs(conn, "genai-work-chain")
    assert all(x and x["what"] and x["how"] and x["what"][0].isupper() and x["what"].endswith(".") for x in d.values())
    # a pass: its prompt files (never an answer schema), its function with the functions of the same file it uses, the matcher of its readings
    ex = d["estimands"]
    assert ex["kind"] == "pass" and [p["title"] for p in ex["prompts"]] == ["Prompt: system", "Prompt: short"] and all(p["text"].strip() for p in ex["prompts"])
    assert "after Exhibits as printed" in ex["how"][0] and any("read twice" in h for h in ex["how"])
    code, match = ex["code"]
    assert code["title"] == "Python: genai_work.estimands" and code["source"].startswith("def estimands(ctx)") and code["n_helpers"] > 0
    assert "def call(ctx" in code["source"] and code["file"] == "paperlens/chains/genai_work/passes.py"
    assert code["url"] == f"{SRC}/blob/main/paperlens/chains/genai_work/passes.py#L{code['line']}"
    assert match["title"] == "Python: genai_work.match_estimands" and match["note"] == "combines the readings"
    assert not any(p["title"].endswith("schema") for p in d["claims"]["prompts"]) and len(d["headline_plan"]["prompts"]) == 5
    # a compute: no model, no prompt, its code; the preset it writes under, or the fields it edits
    asm, route = d["extraction"], d["route"]
    assert asm["prompts"] == [] and asm["code"][0]["source"].startswith("def assemble(") and asm["preset"]["id"] == "genai-work-extraction"
    assert asm["how"][0] == "It is code without a model call and runs once per paper."
    assert any("paper.routed" in h and "Extraction record" in h for h in route["how"]) and "Settings: threshold = 6." in route["how"]
    # a check: the registered description, what a finding does, the function behind a deferring lambda
    rec, chain = d["record"], d["passes_check"]
    assert rec["what"] == checks.REGISTRY["genai-work-record"]["description"] and rec["code"][0]["source"].startswith("def check_genai_record(")
    assert any("noted on the record" in h for h in rec["how"]) and chain["code"][0]["source"].startswith("def check_genai_passes(")
    # a review: who looks at what, how many coders, the template, the purpose, what waits
    rv = d["review_check"]["how"]
    assert rv[0].startswith("For each paper, one row of its exhibits table is drawn at random") and "Each paper goes to one coder." in rv
    assert any("review template" in h for h in rv) and step_docs.PURPOSE["audit"] in rv and rv[-1] == "The release waits until this review is done."
    assert "Each paper goes to 2 coders." in d["review_judgment"]["how"] and step_docs.PURPOSE["routed"] in d["review_routed"]["how"]
    assert d["review_check"]["prompts"] == [] and d["review_check"]["code"] == []
    # the release: what it waits for, by the steps' names
    assert "Extraction record, Judgment, Extraction check and Routed papers" in d["release"]["how"][1]


def test_an_extract_step_shows_its_prompt_only_when_a_model_reads_the_paper() -> None:
    _skip()
    conn = records.connect(); records.init_db(conn)
    live = _docs(conn, "masem")["extract"]
    assert [p["title"] for p in live["prompts"]] == ["Prompt"] and len(live["prompts"][0]["text"]) > 500 and live["code"] == []
    assert live["preset"]["url"] == "/preset?id=masem-direct" and live["how"][0] == "Each paper's PDF is sent to the model with the preset's prompt."
    econ = _docs(conn, "econ")
    assert econ["tables"]["prompts"] == [] and econ["tables"]["how"][0] == "No model is called in this step." and "tables dataset" in econ["tables"]["how"][-1]
    assert any("also reads the tables dataset" in h for h in econ["links"]["how"]) and econ["headlines"]["code"][0]["title"] == "Python: robustness.headlines"
    edges = _docs(conn, "econ-claims")["edges"]                                              # a derive step: its model call's prompt, its fixed rule
    assert [p["title"] for p in edges["prompts"]] == ["Prompt: harmonise"] and any("merge: group by cause_concept and effect_concept" in h for h in edges["how"])
    # a preset the viewer may not read: the step is explained, its prompt is not shown
    hidden = step_docs.describe(conn, workflows.get_workflow("masem"), "extract", can_read_preset=lambda _pid: False)
    assert hidden["prompts"] == [] and hidden["preset"]["title"] == "masem-direct" and hidden["how"]
    assert step_docs.describe(conn, workflows.get_workflow("masem"), "nope") is None


def test_the_endpoint_answers_for_the_workflows_the_card_answers_for() -> None:
    _skip()
    conn = records.connect(); records.init_db(conn)
    c = _client()
    r = c.get("/api/workflows/genai-work-chain/steps/exhibits")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["label"] == "Exhibits as printed" and d["prompts"] and d["code"][0]["url"].startswith(SRC + "/blob/main/paperlens/chains/genai_work/")
    assert c.get("/api/workflows/genai-work-chain/steps/nope").status_code == 404 and c.get("/api/workflows/nope/steps/exhibits").status_code == 404
    card = c.get("/api/workflows/genai-work-chain/card").json()
    info = next(s for s in card["steps"] if s["id"] == "record")["check_info"]
    assert info["description"] == checks.REGISTRY["genai-work-record"]["description"] and info["codes"]
    assert all(x.get("description") for x in c.get("/api/checks").json()["checks"])
    # a user's private workflow: its owner reads a step, nobody else does
    owner, _uid, _ = _account("sd-owner")
    other, _oid, _ = _account("sd-other")
    spec = {"format": 1, "id": "mine", "meta": {"title": "Mine"},
            "steps": [{"id": "tables", "kind": "extract", "preset": "econ-regression-tables@7a189540", "source": "supplied"},
                      {"id": "plaus", "kind": "check", "check": "rules", "over": ["tables"],
                       "params": {"rules": [{"code": "enough_cells", "severity": "warn", "require": {"count(cells)": {"gte": 1}}}]}}]}
    made = owner.post("/api/workflows", json={"spec": spec})
    assert made.status_code == 200, made.text
    wid = made.json()["id"]
    mine = owner.get(f"/api/workflows/{wid}/steps/plaus")
    assert mine.status_code == 200 and mine.json()["rules"][0]["code"] == "enough_cells" and mine.json()["what"] == checks.REGISTRY["rules"]["description"]
    assert other.get(f"/api/workflows/{wid}/steps/plaus").status_code == 404 and c.get(f"/api/workflows/{wid}/steps/plaus").status_code == 404


def test_metalens_shows_the_presets_under_the_workflows_and_maseminer_keeps_its_page(monkeypatch) -> None:
    monkeypatch.delenv("PAPERLENS_BRAND", raising=False)
    monkeypatch.delenv("PAPERLENS_BASIC_PASSWORD", raising=False)
    c = _client()
    r = c.get("/presets", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/workflows#presets"
    page = c.get("/workflows").text
    assert 'id="presets"' in page and "Extraction Presets" in page and 'id="pr-tiles"' in page
    m = c.get("/presets", headers={"host": "maseminer.metalens.tech"}, follow_redirects=False)
    assert m.status_code == 200 and 'id="pr-tiles"' in m.text
    assert [n["href"] for n in c.get("/api/brand", headers={"host": "maseminer.metalens.tech"}).json()["nav_shared"]] == ["/presets"]
    js = open(os.path.join(_ROOT, "paperlens", "static", "workflow.js"), encoding="utf-8").read()
    assert "workflowStepDoc" in js and "wc-steps" not in js                                   # the page explains a step on a click; the long list is gone
