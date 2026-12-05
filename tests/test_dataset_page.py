"""A dataset's page as a visitor sees it: no empty Dashboards card, air on both sides, and a way
back that is theirs. These are checks on the page's own files; the moderator's duplicate removal
is tested with the database in test_dataset_dedupe.py."""
from __future__ import annotations

import os
import re

_STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "paperlens", "static")


def _read(name: str) -> str:
    with open(os.path.join(_STATIC, name), encoding="utf-8") as f:
        return f.read()


def test_the_dashboards_card_waits_for_a_dashboard_unless_the_viewer_adds_them() -> None:
    js = _read("dataset.js")
    assert 'id="ds-dash"${addsDashboards() ? "" : " hidden"}' in js                      # hidden until the lists say otherwise
    assert re.search(r"const addsDashboards = \(\) => OWNER \|\| \(ADMIN && !!\(OV && OV\.ownerless\)\);", js)
    assert "card.hidden = !all && !(DASH_N.saved || DASH_N.ext);" in js
    assert 'id="ds-dash-saved"' in js and 'id="ds-dash-ext"' in js                       # each list on its own
    assert js.count("showDashCard();") >= 4                                              # after either list loads, or fails to


def test_the_overview_is_not_the_whole_window_wide() -> None:
    css, js = _read("base.css"), _read("dataset.js")
    assert re.search(r"\.wrap\.wrap-wide\.wrap-roomy\s*\{\s*max-width:\s*1280px;", css)
    assert "function render() {\n  roomy(true);" in js
    assert "function renderWorkflowDataset() {\n  roomy(false);" in js                   # a project's page keeps the width
    assert "async function showSpreadsheet() {\n  roomy(false);" in js                   # so does the spreadsheet


def test_my_workspace_is_offered_only_with_an_account() -> None:
    html, js = _read("dataset.html"), _read("dataset.js")
    assert re.search(r'<a class="muted" id="ds-back" href="/projects"[^>]* hidden>← My Workspace</a>', html)
    assert 'if (!(me && (me.email || me.local_mode))) { back.href = "/catalog"; back.textContent = "← Data Catalogue"; }' in js


def test_a_moderator_gets_the_duplicate_button_on_a_dataset_without_an_owner() -> None:
    js = _read("dataset.js")
    card = js[js.index('<div class="ds-card-h">Moderator</div>'):]
    assert 'id="ds-moddedupe"' in card[:1600]
    assert "moddd.onclick = () => removeDuplicates(moddd);" in js
