"""A step of a workflow explained (``step_docs``): what it does, how it works, the prompt it
sends and the Python it runs, read from the declaration and the registries; the endpoint the
workflow's page calls when a step of its diagram is clicked; the checks' two-sentence
descriptions and the list of what each looks at; the Presets page as a section of the Workflows
page on Metalens, each preset naming the workflow it is part of. Skips without Postgres."""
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

from paperlens import app as appmod, brands, checks, records, step_docs, workflow_cards, workflows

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


def test_every_registered_check_lists_what_it_looks_at() -> None:
    for cid, reg in checks.REGISTRY.items():
        if cid == "rules":                                                               # a rules check has no list of its own: it lists the workflow's rules
            continue
        items = reg.get("contains")
        assert isinstance(items, list) and len(items) >= 2, cid
        assert all(isinstance(x, str) and x.strip() and x.endswith(".") for x in items), (cid, items)
        assert checks.contains({"kind": "check", "check": cid}) == items
    own = {"kind": "check", "check": "rules", "params": {"rules": [{"code": "n_pos", "message": "The sample size is positive."}, {"code": "enough_cells"}, "junk"]}}
    assert checks.contains(own) == ["The sample size is positive.", "enough_cells"]      # each rule by what it says of itself, else by its code
    assert checks.contains({"kind": "check", "check": "rules"}) == [] and checks.contains({"kind": "check", "check": "nope"}) == []


def test_a_preset_names_the_listed_workflows_it_is_part_of() -> None:
    _skip()
    assert workflow_cards.by_preset()["genai-work-extraction"] == [{"id": "genai-work-chain", "title": "GenAI at work — Experiments"}]
    part = workflow_cards.by_preset(brands.METALENS)
    assert "genai-work-extraction" not in part                                            # parked: named by its files, listed on no brand
    shown = set(workflow_cards.listed(brands.METALENS))
    assert part and all(w["id"] in shown for ws_ in part.values() for w in ws_)           # a hidden workflow is never named
    assert all(len({w["id"] for w in ws_}) == len(ws_) for ws_ in part.values())           # and none twice, however many of its steps run the preset
    c = _client()
    cards = {x["id"]: x for x in c.get("/api/presets/cards").json()["cards"]}
    assert cards["masem-direct"]["workflows"] == [{"id": "masem", "title": "MASEMiner direct information"}]
    assert all(x["workflows"] == part[x["id"]] and x["workflows"] for x in cards.values())  # every preset with a card is part of a listed workflow
    assert c.get("/api/presets/econ-regression-tables/card").json()["workflows"] == part["econ-regression-tables"]
    static = os.path.join(_ROOT, "paperlens", "static")
    tiles = open(os.path.join(static, "preset_tiles.js"), encoding="utf-8").read()
    page = open(os.path.join(static, "preset_card.js"), encoding="utf-8").read()
    assert "Part of the workflow" in tiles and "ml-only" in tiles                         # said on every tile, on Metalens only: MASEMiner has no Workflows page
    assert "part of the workflow" in page and "ml-only" in page
    assert "one part of a workflow" in c.get("/workflows").text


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
    assert info["contains"] == checks.REGISTRY["genai-work-record"]["contains"]            # the card's Checks section lists what the check looks at
    assert c.get("/api/workflows/genai-work-chain/steps/record").json()["contains"] == info["contains"]    # and so does the step's panel
    assert "contains" not in d                                                             # a step that is no check has no such list
    listing = {x["id"]: x for x in c.get("/api/checks").json()["checks"]}
    assert all(x.get("description") for x in listing.values())
    assert listing["schema"]["contains"] == checks.REGISTRY["schema"]["contains"] and listing["rules"]["contains"] == []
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
    assert mine.json()["contains"] == ["enough_cells"]                                     # a rules check lists the workflow's own rules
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
    doc = open(os.path.join(_ROOT, "paperlens", "static", "step_doc.js"), encoding="utf-8").read()   # a step explained: shared with a preset's page
    assert "wc-check-list" in js and "stepDocBody" in js and "What it checks" in doc          # a check's fold and a check step's panel list what it looks at
    card = open(os.path.join(_ROOT, "paperlens", "static", "preset_card.js"), encoding="utf-8").read()
    assert "stepDocBody" in card and "workflowStepDoc" in card                                 # a preset a workflow makes lists its steps, each explained the same way


def test_the_genai_workflow_names_its_three_authors_and_keeps_its_contract() -> None:
    _skip()
    card = _client().get("/api/workflows/genai-work-chain/card").json()
    assert card["title"] == "GenAI at work — Experiments"
    assert [(a["family"], a["given"]) for a in card["authors"]] == [("Einsiedler", "Johanna"), ("del Rio Chanona", "Maria"), ("Teutloff", "Ole")]
    assert card["contract"] == "genai-work-chain@a71197e0"                                    # a title and authors are no part of the contract
