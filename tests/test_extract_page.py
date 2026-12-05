"""The first step of "Turn a paper into data": two ways in — a template (a ready-made method,
with a few named on the card) or a prompt of one's own. The summary is one of the templates.
MASEMiner shows the template card alone, under its own wording."""
from __future__ import annotations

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

from test_analysis_table import _db_ok  # noqa: E402
from test_workflows import _client  # noqa: E402

from paperlens import records  # noqa: E402

_STATIC = os.path.join(_ROOT, "paperlens", "static")


def _read(name: str) -> str:
    with open(os.path.join(_STATIC, name), encoding="utf-8") as f:
        return f.read()


def test_the_first_step_offers_a_template_or_a_prompt_of_ones_own() -> None:
    html, js, css = _read("extract.html"), _read("extract.js"), _read("base.css")
    assert re.findall(r'class="task-card[^"]*" data-task="(\w+)"', html) == ["workflow", "extract"]      # two cards, the template first
    assert "Choose a template" in html and "Build your own prompt" in html
    assert 'id="template-examples"' in html and "renderTemplateExamples()" in js                          # a few templates named on the card
    assert "Coming soon" not in html and 'data-task="summarise"' not in html and 'data-task="label"' not in html
    # the summary is a template: listed with the others, run as before under its own task
    assert 'p.preset_id === "summarize"' in js and 'task = isSummary(p) ? "summarise" : "workflow"' in js
    # MASEMiner: the template card alone, in its own words
    assert '<span class="mm-only">Use a pre-built method</span>' in html
    assert ".brand-maseminer .mm-only { display: inline; }" in css and ".mm-only { display: none; }" in css
    assert '.brand-maseminer .task-card[data-task]:not([data-task="workflow"]) { display: none; }' in css
    assert 'isMaseminer() ? "Workflow" : "Template"' in js


def test_the_templates_on_offer_include_the_summary_on_metalens_only(monkeypatch) -> None:
    if not _db_ok():
        pytest.skip("no Postgres")
    monkeypatch.delenv("PAPERLENS_BRAND", raising=False)
    monkeypatch.delenv("PAPERLENS_LOCAL_MODE", raising=False)
    conn = records.connect(); records.init_db(conn); conn.close()
    c, H = _client(f"tpl-{uuid.uuid4().hex[:6]}")
    rows = {r["preset_id"]: r for r in c.get("/api/presets", headers=H).json()["presets"]}
    assert rows["summarize"]["mode"] == "summarize" and rows["summarize"]["title"]                       # what the page lists as a template
    assert c.get("/api/presets/summarize/prompt", headers=H).json()["prompt"]                             # and its prompt, shown in step 3
    masem = {r["preset_id"] for r in c.get("/api/presets", headers={**H, "host": "maseminer.metalens.tech"}).json()["presets"]}
    assert "summarize" not in masem                                                                       # MASEMiner's list is unchanged
