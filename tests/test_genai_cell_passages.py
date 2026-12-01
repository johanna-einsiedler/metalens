"""A passage behind every part of a cited cell's mapping (the review project's request 15): the
chain's document gives each cited cell an evidence row per part — the task's sentence, the arm's
and the reference arm's, the outcome's, the subgroup's and the horizon's own sentences and the
estimate's placement quote where the passes have them — the backfill matches rebuilt cells to
stored ones, and a passage cited many times is looked for once in the PDF."""
from __future__ import annotations

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from paperlens import chains, pdf_utils  # noqa: E402
from paperlens.chains.genai_work import document as D  # noqa: E402
from paperlens.chains.genai_work import passages as PG  # noqa: E402

TASK_Q = "Participants rewrote a customer email in twenty minutes"
ARM_Q = "the treatment group had access to ChatGPT while writing"
REF_Q = "Participants in the control group wrote the email alone"
OUT_Q = "We measured the time to complete the email in minutes"
SUB_Q = "women are the participants who reported their gender as female"
HOR_Q = "two weeks later the participants wrote a second email"
PLACE_Q = "Panel A reports the estimates for women"


def _es(check="page"):
    return {"tasks": [{"task_id": "T1", "name": "Email task", "description": "Rewrite an email", "sample": "244 students", "quote": TASK_Q, "page": 1, "check": check}],
            "arms": [{"arm_id": "C", "label": "Control", "is_reference": True, "control_type": "no_ai_concurrent", "task_ids": ["T1"], "treatment": "no AI", "quote": REF_Q, "page": 1, "check": "page"},
                     {"arm_id": "T1", "label": "AI", "is_reference": False, "treatment": "access to ChatGPT", "task_ids": ["T1"], "quote": ARM_Q, "page": 1, "check": "snapped"}],
            "outcomes": [{"outcome_id": "O1", "measure": "time to complete", "how_measured": "minutes", "outcome_class": "performance", "measure_kind": "duration",
                          "finding_type": "productivity_time", "quote": OUT_Q, "page": 1, "check": "page"}],
            "estimands": [{"estimand_id": "E1", "task_id": "T1", "arm_id": "T1", "vs_arm_id": "C", "outcome_id": "O1", "subgroup": "Women", "horizon": "two weeks",
                           "contrast_type": "ai_vs_no_ai", "statement": "s"}],
            "subgroups": [{"label": "women", "task_ids": ["T2"], "definition": "elsewhere", "quote": "not this one", "page": 1, "check": "page"},
                          {"label": "women", "task_ids": ["T1"], "definition": "female", "quote": SUB_Q, "page": 1, "check": "page"}],
            "horizons": [{"label": "two weeks", "task_ids": [], "definition": "14 days on", "quote": HOR_Q, "page": 1, "check": "not_found"}]}


EST = {"estimate_id": "x1", "estimand_id": "E1", "role": "main", "source": {"exhibit": "Table 1", "row": "AI", "column": "(1)"}, "effect_value": -3.0,
       "cell_as_printed": "-3.0", "effect_type": "mean_difference", "se": 1.0, "quote": "AI -3.0 (1.0)", "page": 1, "estimand_type": "itt",
       "placement_quote": PLACE_Q, "placement_page": 1, "placement_check": "page"}


def test_a_cited_cell_has_a_passage_per_part_of_its_mapping() -> None:
    es = _es()
    got = D.cell_passages(es, EST, es["estimands"][0])
    assert [(s, q) for s, q, _ in got] == [("task", TASK_Q), ("arm", ARM_Q), ("reference arm", REF_Q), ("outcome", OUT_Q),
                                          ("subgroup", SUB_Q), ("placement", PLACE_Q)]         # the subgroup of the cell's task; the horizon's sentence was not found
    assert D.cell_passages(_es(check="not_found"), EST, es["estimands"][0])[0][0] == "arm"    # a passage not in the paper is none
    assert D.cell_passages(es, dict(EST, placement_check="empty"), es["estimands"][0])[-1][0] == "subgroup"
    assert D.cell_passages(es, EST, None) == []
    assert {s for s, _, _ in got} <= set(D.PART_SOURCES)


def test_the_document_gives_each_cited_cell_its_part_passages() -> None:
    chains.load()
    e = chains.get("genai_work.assemble")
    es = _es()
    em = {"estimates": [EST], "unmatched_estimands": [], "orphan_numbers": []}
    de = {"study": {"scale": {"value": "micro", "quote": "a lab study", "page": 1, "proposed": None}}, "tasks": [{"task_id": "T1", "arms": []}]}
    ex = {"tables": [{"id": "Table 1", "page": 1, "caption": "Effects", "notes": "", "panels": [{"panel": None, "header": ["", "(1)"], "rows": [["AI", "-3.0"], ["", "(1.0)"]], "markdown": "| | (1) |"}],
                      "check": "table_cells", "cells_checked": 2, "cells_found": 2}], "figures": [], "text_numbers": []}
    page = " ".join(["A lab study.", TASK_Q + ".", REF_Q + ";", ARM_Q + ".", OUT_Q + ".", SUB_Q + ".", PLACE_Q + ".", "Table 1. Effects AI -3.0 (1.0)"])

    class Ctx:
        pages, paper, params, reads = [page], {"title": "T", "doi": "10/x", "year": 2025}, {}, {"exhibits": ex, "estimands": es, "estimates": em, "design": de}
        log_lines: list = []

        def read(self, n):
            return self.reads[n]

        def log(self, line):
            self.log_lines.append(line)
    obj = e["fn"](Ctx())
    cells = obj["paper_metadata"]["exhibit_cells"]
    assert len(cells) == 1 and cells[0]["estimate_id"] == "x1" and cells[0]["estimand_text"] == "T1 · AI vs Control · time to complete · Women · two weeks"
    ev = [x for x in obj["evidence"] if x["field"] == "paper_metadata.exhibit_cells[0]"]
    assert [(x["source"], x["snippet"]) for x in ev] == [("task", TASK_Q), ("arm", ARM_Q), ("reference arm", REF_Q), ("outcome", OUT_Q),
                                                        ("subgroup", SUB_Q), ("placement", PLACE_Q)]
    assert all(x["page"] == 1 for x in ev)


def test_rebuilt_cells_are_matched_to_the_stored_ones_by_what_they_are() -> None:
    c = lambda est, row="AI", col="(1)": {"exhibit_id": "Table 1", "panel": None, "row_label": row, "column": col, "value_as_printed": "1", "estimate_id": est, "estimand_id": "E1"}  # noqa: E731
    stored = [dict(c("x2"), _rid="r0"), dict(c("x1"), _rid="r1"), dict(c("x1"), _rid="r2"), dict(c("x9", row="Other"), _rid="r3")]
    rebuilt = [c("x1"), c("x1"), c("x2"), c("x1"), c("x5")]
    assert PG.match_cells(rebuilt, stored) == {0: 1, 1: 2, 2: 0}                 # in order; a third x1 and an unknown cell stay unmatched


def test_a_passage_cited_many_times_is_looked_for_once_and_drawn_for_each() -> None:
    import fitz
    d = fitz.open(); pg = d.new_page()
    pg.insert_text((72, 90), "Participants rewrote a customer email in twenty minutes.", fontsize=10)
    pg.insert_text((72, 120), "The control group wrote it alone.", fontsize=10)
    pdf = d.tobytes(); d.close()
    items = [{"page": 1, "snippet": "Participants rewrote a customer email", "field": f"paper_metadata.exhibit_cells[{i}]", "source": "task"} for i in range(5)]
    items.append({"page": 1, "snippet": "The control group wrote it alone", "field": "paper_metadata.exhibit_cells[0]", "source": "reference arm"})
    calls = []
    real = pdf_utils._snippet_candidates
    pdf_utils._snippet_candidates = lambda norm: (calls.append(norm), real(norm))[1]
    try:
        _pages, hl, _scanned = pdf_utils.pdf_to_pages_with_rects(pdf, items, render_pages=False)
    finally:
        pdf_utils._snippet_candidates = real
    assert [h["field"] for h in hl] == [f"paper_metadata.exhibit_cells[{i}]" for i in range(5)] + ["paper_metadata.exhibit_cells[0]"]
    assert all(h["rects"] == hl[0]["rects"] for h in hl[:5]) and hl[5]["rects"] != hl[0]["rects"] and hl[0]["rects"]
    hl[1]["rects"][0][0] = -1.0
    assert hl[2]["rects"][0][0] != -1.0                                           # each highlight has its own copy
    assert len(calls) == 4                                                       # two passages: a page lookup and a draw each
