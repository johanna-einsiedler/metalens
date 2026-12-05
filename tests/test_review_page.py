"""The review screen for a reader (static/workspace.js): someone who neither owns nor codes a
public dataset opens its papers read-only, is asked for the paper's PDF where the pages would be,
and gets a view of their own with it. The server side is tests/test_public_review.py; these pin
what the page does with it, read from the page's files (no browser needed)."""
from __future__ import annotations

import os
import re

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(_ROOT, "paperlens", "static")


def _read(name: str) -> str:
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


def _fn(js: str, name: str) -> str:
    """The source of one top-level function of the page (up to the next line that starts a statement)."""
    m = re.search(rf"^(?:async )?function {re.escape(name)}\(.*?^}}", js, re.S | re.M)
    assert m, f"{name}() is gone from the page"
    return m.group(0)


def test_a_public_datasets_paper_opens_for_a_visitor_before_the_empty_state() -> None:
    """A link to one paper (the dataset page's "Review") must reach the paper even though the
    visitor's own list of documents is empty: the lookup by id comes before "nothing here yet"."""
    js = _read("workspace.js")
    by_id, empty = js.index("v.public_view.dataset_id"), js.index('id="empty-add"')
    assert by_id < empty
    assert "VISITOR = true" in js[:empty]
    assert re.search(r"!VISITOR \? addPapersMenu", js)            # a visitor adds no paper to someone else's dataset


def test_the_place_of_the_pages_asks_for_the_papers_pdf() -> None:
    js = _read("workspace.js")
    assert "if (DATA.public_view) mountOwnPdf(docId)" in js
    card = _fn(js, "mountOwnPdf")
    assert "api.documentWithPdf(docId, fd)" in card and "api.waitJob(r.job_id" in card     # sent, then waited for on the worker
    assert "/workspace?doc=${encodeURIComponent(made.document_id)}" in card                # then their own view opens
    assert "not added to the dataset and nobody else sees it" in card                      # what happens to the PDF, said on the card
    assert "DATA.public_view.own_copy" in card and "Open your view" in card                # a PDF added before is offered, not asked for again
    assert 'id="ownpdf-legal"' in card and "metalens_legal_ok" in card                     # lawful access confirmed first, as on every upload page
    assert card.index("if (!legal.checked)") < card.index("api.documentWithPdf(docId, fd)")
    assert 'documentWithPdf: (id, formData) => req(`/api/documents/${id}/with-pdf`' in _read("api.js")


def test_a_readers_document_is_read_only_in_every_layout() -> None:
    """The layouts differ in which controls they draw; a reader's document is locked in one place:
    field controls switched off as they are drawn, the acting buttons hidden by the page's class."""
    js, css = _read("workspace.js"), _read("grammar.css")
    assert "READER = !!(DATA.public_view || DATA.view_of)" in js
    assert 'document.body.classList.toggle("reader", READER)' in js
    lock = _fn(js, "lockForReader")
    assert "if (!READER || !root) return" in lock and "el.disabled = true" in lock and 'setAttribute("contenteditable", "false")' in lock
    assert "new MutationObserver(() => lockForReader(root))" in _fn(js, "mountReaderLock")
    assert re.search(r"if \(READER && /\^\[vfh\]\$/\.test\(e\.key\)\) return", js)          # no verdict or mark by key either
    hidden = css[css.index("body.reader .verify"):css.index("{ display: none !important; }", css.index("body.reader .verify"))]
    for sel in (".verify", ".vbtn", ".recdel", ".rv-addrow", "#addfinding", "#pdfmark", "#stg-verifyall", ".stg-addtask", ".sh-addrow", ".chain-addres", ".chain-editbtn"):
        assert f"body.reader {sel}" in hidden, sel
    banner = _fn(js, "readerBanner")
    assert "read-only" in banner and "DATA.public_view.dataset_id" in banner and "quoted passage" in banner
    assert "found < n / 2" in banner and "another paper, or another version" in banner       # the wrong PDF is said, not left to be guessed


def test_a_readers_own_view_is_theirs_to_delete_and_leads_back_to_the_paper() -> None:
    js, css = _read("workspace.js"), _read("grammar.css")
    assert 'document.body.classList.toggle("reader-own", !!DATA.view_of)' in js
    assert "body.ro:not(.reader-own) #deldoc" in css                                         # read-only hides the bin, except on their own copy
    assert "body.reader-public .pdftools" in css                                             # no pages: no search box or zoom over nothing
    gone = _fn(js, "doDelete")
    assert "DATA.view_of.document_id" in gone and "The paper stays in its dataset." in gone
