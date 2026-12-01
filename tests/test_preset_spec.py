"""The declarative preset format itself: validation, paths, hashing, and the generated
prompt. Stdlib-only; no DB."""
from __future__ import annotations

import copy
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for p in (_ROOT, _HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest  # noqa: E402

from paperlens import preset_spec as ps, presets  # noqa: E402

GOOD = {
    "format": 2, "id": "demo", "meta": {"title": "Demo"},
    "prompt": {"text": "Do the thing.\n\nCodes:\n${codes}\n",
               "params": {"codes": {"type": "table", "columns": ["code", "label"],
                                    "default": [{"code": "r", "label": "Correlation"}]}}},
    "paper": {"fields": [{"name": "design", "type": "enum", "options": ["rct", "obs"], "confidence": "dq"}]},
    "entries": {"key": "samples", "label": "Sample", "id_field": "sample_id", "title": "Sample {sample_id}",
                "fields": [{"name": "sample_id", "type": "string", "required": True, "evidence": "row"},
                           {"name": "n", "type": "integer", "confidence": "meta"},
                           {"name": "matrix", "type": "table", "columns": [{"name": "a", "type": "number"}]}],
                "children": [{"key": "records", "label": "Effect size", "title": "{var1}",
                              "fields": [{"name": "var1", "type": "enum", "options": "${codes}", "required": True,
                                          "evidence": "row", "confidence": "es"},
                                         {"name": "es", "type": "number", "range": [-1, 1], "confidence": "es"}]}]},
    "confidence": {"groups": [{"id": "dq", "label": "Design", "scope": "paper"},
                              {"id": "meta", "label": "Metadata"},
                              {"id": "es", "label": "Effect sizes", "scope": "child"}]},
    "display": {"tabs": [{"id": "a", "label": "A", "fields": ["records", "sample_id", "n", "matrix"]}]},
}


def _bad(mutate):
    doc = copy.deepcopy(GOOD)
    mutate(doc)
    errs, _ = ps.validate(ps.normalize.__wrapped__(doc) if hasattr(ps.normalize, "__wrapped__") else _fill(doc))
    return errs


def _fill(doc):
    """normalize() raises on invalid input; run the default-filling part only."""
    try:
        return ps.normalize(doc)
    except ps.SpecError as e:
        return e


def _errors(mutate) -> list[str]:
    doc = copy.deepcopy(GOOD)
    mutate(doc)
    try:
        ps.normalize(doc)
    except ps.SpecError as e:
        return e.errors
    return []


def test_good_spec_normalises_with_defaults() -> None:
    spec = ps.normalize(GOOD)
    assert spec["entries"]["cardinality"] == "many" and spec["entries"]["evidence"] == "row"
    assert spec["entries"]["fields"][1]["evidence"] == "value"          # scalar default
    assert spec["entries"]["fields"][2]["evidence"] == "table"          # table default
    assert spec["entries"]["children"][0]["layout"] == "table"
    assert spec["confidence"]["levels"] == ["high", "medium", "low"]
    assert spec["confidence"]["groups"][1]["scope"] == "entry"          # scope default
    assert spec["prompt"]["generate"] == list(ps.GENERATED_SECTIONS)
    assert ps.validate(spec) == ([], [])


@pytest.mark.parametrize("label,mutate,needle", [
    ("format", lambda d: d.__setitem__("format", 1), "format"),
    ("id with @", lambda d: d.__setitem__("id", "a@b"), "id"),
    ("no title", lambda d: d["meta"].pop("title"), "title"),
    ("bad mode", lambda d: d["meta"].__setitem__("mode", "label"), "mode"),
    ("unknown key", lambda d: d.__setitem__("bogus", 1), "unknown key"),
    ("empty prompt", lambda d: d["prompt"].__setitem__("text", "  "), "prompt.text"),
    ("undeclared placeholder", lambda d: d["prompt"].__setitem__("text", "hi ${nope}"), "${nope}"),
    ("bad generate", lambda d: d["prompt"].__setitem__("generate", ["schema"]), "generate"),
    ("reserved field name", lambda d: d["entries"]["fields"].append({"name": "evidence"}), "reserved"),
    ("dotted field name", lambda d: d["entries"]["fields"].append({"name": "F1.2"}), "name"),
    ("duplicate name", lambda d: d["entries"]["fields"].append({"name": "n"}), "already used"),
    ("child key collides", lambda d: d["entries"]["children"][0].__setitem__("key", "n"), "collides"),
    ("nested children", lambda d: d["entries"]["children"][0].__setitem__("children", []), "may not nest"),
    ("enum without options", lambda d: d["entries"]["fields"].append({"name": "x", "type": "enum"}), "options"),
    ("options on string", lambda d: d["entries"]["fields"].append({"name": "x", "options": ["a"]}), "options"),
    ("allow_other on string", lambda d: d["entries"]["fields"].append({"name": "x", "allow_other": True}), "allow_other"),
    ("option help not a string", lambda d: d["paper"]["fields"][0].__setitem__("options", [{"value": "rct", "label": "RCT", "help": 3}, "obs"]), "help must be a string"),
    ("table without columns", lambda d: d["entries"]["fields"].append({"name": "x", "type": "table"}), "columns"),
    ("bad range", lambda d: d["entries"]["fields"].append({"name": "x", "type": "number", "range": [1, 0]}), "range"),
    ("value evidence on table", lambda d: d["entries"]["fields"][2].__setitem__("evidence", "value"), "evidence"),
    ("table evidence on scalar", lambda d: d["entries"]["fields"][1].__setitem__("evidence", "table"), "evidence"),
    ("id_field unknown", lambda d: d["entries"].__setitem__("id_field", "zzz"), "id_field"),
    ("title placeholder unknown", lambda d: d["entries"].__setitem__("title", "{zzz}"), "title"),
    ("dangling group", lambda d: d["entries"]["fields"][1].__setitem__("confidence", "nope"), "not a declared group"),
    ("scope mismatch", lambda d: d["entries"]["fields"][1].__setitem__("confidence", "dq"), "scope"),
    ("bad scope", lambda d: d["confidence"]["groups"][0].__setitem__("scope", "field"), "scope"),
    ("tab ref unknown", lambda d: d["display"]["tabs"][0]["fields"].append("zzz"), "not an entry field"),
    ("tab ref to paper field", lambda d: d["display"]["tabs"][0]["fields"].append("design"), "not an entry field"),
    ("grid_rows unknown", lambda d: d["display"].__setitem__("grid_rows", "zzz"), "grid_rows"),
    ("reserved entries key", lambda d: d["entries"].__setitem__("key", "evidence"), "reserved"),
    ("review layout unknown", lambda d: d["display"].__setitem__("review", {"layout": "tree"}), "review"),
    ("evidence review without items", lambda d: d["display"].__setitem__("review", {"layout": "evidence"}), "items"),
    ("evidence review items not a table", lambda d: d["display"].__setitem__("review", {"layout": "evidence", "items": "sample_id"}), "table field"),
    ("evidence review items table lacks a column", lambda d: d["display"].__setitem__("review", {"layout": "evidence", "items": "matrix"}), "needs a column"),
    ("evidence review unknown key", lambda d: (_with_items(d), d["display"].__setitem__("review", {"layout": "evidence", "items": "items", "edge": {}})), "unknown key"),
    ("evidence review paper_fields unknown", lambda d: (_with_items(d), d["display"].__setitem__("review", {"layout": "evidence", "items": "items", "paper_fields": ["zzz"]})), "paper_fields"),
    ("sheet not an object", lambda d: d["display"].__setitem__("sheet", "matrix"), "sheet must be an object"),
    ("sheet field not a table", lambda d: d["display"].__setitem__("sheet", {"field": "sample_id", "row_label": "a", "value": "a"}), "table field"),
    ("sheet value not a column", lambda d: d["display"].__setitem__("sheet", {"field": "matrix", "row_label": "a", "value": "zzz"}), "sheet.value must name a column"),
    ("sheet row_type not a column", lambda d: d["display"].__setitem__("sheet", {"field": "matrix", "row_label": "a", "value": "a", "row_type": "zzz"}), "sheet.row_type"),
    ("sheet column not an entry field", lambda d: d["display"].__setitem__("sheet", {"field": "matrix", "row_label": "a", "value": "a", "column": "design"}), "scalar entry field"),
    ("sheet column a table", lambda d: d["display"].__setitem__("sheet", {"field": "matrix", "row_label": "a", "value": "a", "header": "matrix"}), "scalar entry field"),
    ("sheet group unknown", lambda d: d["display"].__setitem__("sheet", {"field": "matrix", "row_label": "a", "value": "a", "group": ["zzz"]}), "sheet.group"),
    ("sheet unknown key", lambda d: d["display"].__setitem__("sheet", {"field": "matrix", "row_label": "a", "value": "a", "rows": "a"}), "unknown key"),
    ("sheet panel not an entry field", lambda d: d["display"].__setitem__("sheet", {"field": "matrix", "row_label": "a", "value": "a", "panel": "zzz"}), "sheet.panel must name a scalar entry field"),
    ("sheet target not a list or table", lambda d: d["display"].__setitem__("sheet", {"field": "matrix", "row_label": "a", "value": "a", "target": "sample_id"}), "sheet.target must name"),
    ("hidden not a list", lambda d: d["display"].__setitem__("hidden", "sample_id"), "display.hidden must list entry fields"),
    ("hidden names no field", lambda d: d["display"].__setitem__("hidden", ["zzz"]), "display.hidden must list entry fields"),
])
def test_validation_rejects(label, mutate, needle) -> None:
    errs = _errors(mutate)
    assert errs, f"{label}: expected an error"
    assert any(needle in e for e in errs), f"{label}: {errs}"


def test_validation_warns_without_blocking() -> None:
    doc = copy.deepcopy(GOOD)
    doc["display"]["tabs"][0]["fields"] = ["records"]          # n / sample_id / matrix unplaced
    doc["confidence"]["groups"].append({"id": "lonely", "label": "Lonely"})
    spec = ps.normalize(doc)
    _, warns = ps.validate(spec)
    assert any("'n' is in no tab" in w for w in warns)
    assert any("'lonely' is not referenced" in w for w in warns)


def test_parse_path_grammar() -> None:
    spec = ps.normalize(GOOD)
    def P(path, **want):
        got = ps.parse_path(path, spec)
        assert got is not None, path
        for k, v in want.items():
            assert got[k] == v, (path, k, got)
        return got
    P("paper_metadata.design", scope="paper", field="design", valid=True)
    P("samples", scope="entries", valid=True)
    P("samples[0]", scope="entry", entry_index=0, field=None, valid=True)
    P("samples[0].n", scope="entry", entry_index=0, field="n", valid=True)
    P("samples[0].matrix", scope="entry", table_key="matrix", row_index=None, valid=True)
    P("samples[0].matrix[3]", scope="entry", table_key="matrix", row_index=3, valid=True)
    P("samples[1].records[2]", scope="child", entry_index=1, child_key="records", child_index=2, valid=True)
    P("samples[1].records[2].es", scope="child", child_index=2, field="es", valid=True)
    P("studies._table[1]", scope="entry", entry_index=1, valid=False)        # wrong entries key
    assert ps.parse_path("studies._table[1]", None)["entry_index"] == 1       # legacy, no spec
    assert ps.parse_path("samples[0].n.deeper", spec)["valid"] is False
    assert ps.parse_path("sample identification", spec) is None
    assert ps.parse_path("", spec) is None


def test_hash_ignores_wording_and_display() -> None:
    a = ps.normalize(GOOD)
    b = copy.deepcopy(GOOD)
    b["meta"]["title"] = "Other"; b["prompt"]["text"] = "Other text ${codes}"
    b["entries"]["fields"][1]["label"] = "Sample size"; b["entries"]["fields"][1]["help"] = "…"
    b["display"] = {"entries": "table"}
    assert ps.content_hash(ps.normalize(b)) == ps.content_hash(a)
    c = copy.deepcopy(GOOD); c["entries"]["fields"][1]["type"] = "number"
    assert ps.content_hash(ps.normalize(c)) != ps.content_hash(a)
    assert ps.schema_id(a) == f"demo@{ps.content_hash(a)[:8]}"
    assert ps.label(a) == f"Demo v1 ({ps.content_hash(a)[:8]})"


def test_generated_prompt_covers_the_declaration() -> None:
    spec = ps.normalize(GOOD)
    text = ps.render_prompt(spec)
    assert text.startswith("Do the thing.")
    assert '- "r" = Correlation' in text                     # table param rendered
    skel = json.loads(text.split("# OUTPUT SCHEMA (generated — follow exactly)")[1]
                      .split("\n{", 1)[1].split("\n}\n", 1)[0].join(["{", "}"]))
    assert list(skel) == ["paper_metadata", "samples", "evidence"]
    assert skel["paper_metadata"]["design"] == "rct|obs|null"
    assert skel["samples"][0]["records"][0]["var1"] == "r"           # enum from ${codes}
    assert skel["samples"][0]["records"][0]["confidence"]["es"]["level"] == "high|medium|low"
    assert skel["samples"][0]["matrix"] == [{"a": "number|null"}]
    for name in ("sample_id", "n", "matrix", "var1", "es", "design"):
        assert f"- {name} (" in text                        # every field gets a FIELDS line
    assert 'one item identifying each Sample: field "samples[i]"' in text
    assert 'one item per Effect size: field "samples[i].records[j]"' in text
    assert "samples[i].records[j].es" in text and "paper_metadata.design" in text
    assert 'For EACH element of "samples[].records"' in text
    assert ps.render_prompt(spec) == text                     # deterministic


def test_generated_sections_can_be_placed_or_disabled() -> None:
    doc = copy.deepcopy(GOOD)
    doc["prompt"]["text"] = "Intro.\n\n${output_schema}\n\nOutro."
    doc["prompt"]["generate"] = ["output_schema"]
    text = ps.render_prompt(ps.normalize(doc))
    assert text.index("Intro.") < text.index("# OUTPUT SCHEMA") < text.index("Outro.")
    assert "# EVIDENCE (generated)" not in text and "# CONFIDENCE" not in text
    doc["prompt"]["generate"] = []
    assert ps.render_prompt(ps.normalize(doc)).strip() == "Intro.\n\nOutro."


def test_params_merge_over_defaults_and_ignore_unknowns() -> None:
    spec = ps.normalize(GOOD)
    got = ps.resolve_params(spec, {"codes": [{"code": "d"}], "instrument_name": "x", "empty": ""})
    assert got == {"codes": [{"code": "d"}]}
    assert ps.render_param(spec["prompt"]["params"]["codes"], got["codes"]) == '- "d" = Cohen\'s d'
    assert ps.render_param({"type": "list", "numbered": True}, ["a", "b"]) == "1: a\n2: b"
    assert ps.render_param({"type": "list"}, ["a"]) == "- a"


def test_validate_result_flags_what_the_coder_must_check() -> None:
    spec = ps.normalize(GOOD)
    good = {"paper_metadata": {"title": "T", "design": "rct", "confidence": {"dq": {"level": "high", "notes": ""}}},
            "samples": [{"sample_id": "S1", "n": 5, "matrix": [{"a": 1}],
                         "records": [{"var1": "r", "es": 0.2, "confidence": {"es": {"level": "high", "notes": ""}}}],
                         "confidence": {"meta": {"level": "high", "notes": ""}}}],
            "evidence": [{"snippet": "x", "page": 1, "source": None, "field": "samples[0].n"},
                         {"snippet": "y", "page": 1, "source": None, "field": "samples[0].records[0].es"},
                         {"snippet": "z", "page": 1, "source": None, "field": "paper_metadata.design"},
                         {"snippet": "S1", "page": 1, "source": None, "field": "samples[0]"},
                         {"snippet": "row", "page": 1, "source": None, "field": "samples[0].records[0]"}]}
    assert ps.validate_result(good, spec) == []
    # a sample / effect-size row without its identifying item is reported
    partial = copy.deepcopy(good); partial["evidence"] = partial["evidence"][:3]
    assert {(i["code"], i["path"]) for i in ps.validate_result(partial, spec)} == {
        ("uncited_row", "samples[0]"), ("uncited_row", "samples[0].records[0]")}
    bad = copy.deepcopy(good)
    bad["samples"][0]["records"][0].update({"var1": "zzz", "es": 7})
    bad["samples"][0].pop("confidence")
    bad["evidence"].append({"snippet": "q", "page": "3", "source": None, "field": "samples[9].n"})
    codes = {(i["path"], i["code"]) for i in ps.validate_result(bad, spec)}
    assert ("samples[0].records[0].var1", "not_in_options") in codes
    assert ("samples[0].records[0].es", "out_of_range") in codes
    assert ("samples[0].confidence.meta", "missing_confidence") in codes
    assert ("evidence[5].field", "dangling_path") in codes
    assert ("evidence[5].page", "bad_page") in codes


def test_shipped_prompt_snapshot() -> None:
    """The exact prompt masem-direct renders is pinned: a generator change shows up as a
    diff here, not as a silent extraction-quality drift. Set PAPERLENS_UPDATE_SNAPSHOTS=1
    to accept a change."""
    snap = os.path.join(_HERE, "snapshots", "masem-direct.prompt.txt")
    text = presets.prompt_for("masem-direct")
    assert isinstance(text, str) and text.strip(), "masem-direct did not render"
    stale = not os.path.exists(snap) or not open(snap, encoding="utf-8").read().strip()
    if stale or os.environ.get("PAPERLENS_UPDATE_SNAPSHOTS"):
        os.makedirs(os.path.dirname(snap), exist_ok=True)
        open(snap, "w", encoding="utf-8").write(text)
    assert text == open(snap, encoding="utf-8").read()


def test_validate_result_follows_the_prompt_mode() -> None:
    """A declared preset (generated sections) wants a citation per value and the new
    confidence block; a frozen prompt is judged by its own rules — the legacy per-entry
    ``extraction_confidence`` counts, and value coverage is not checked."""
    import copy
    spec = ps.load_dir()["human-ai-collab"]
    out = {"paper_metadata": {"title": "T"},
           "experiments": [{"Exp_ID": "1", "Exp_Design": "Between-Subjects", "Comp_Type": "Independent Samples",
                            "N_Exp": 92, "Task_Desc": "Do x", "Task_Type": "Decide", "conditions": [],
                            "extraction_confidence": {"design": "high", "task": "high", "participants": "high"}}],
           "evidence": []}
    codes = [(i["code"], i["path"]) for i in ps.validate_result(out, spec)]
    assert ("uncited_value", "experiments[0].N_Exp") in codes
    assert ("missing_confidence", "experiments[0].confidence.design") in codes
    frozen = copy.deepcopy(spec); frozen["prompt"]["generate"] = []
    codes = [(i["code"], i["path"]) for i in ps.validate_result(out, frozen)]
    assert not any(c == "uncited_value" for c, _ in codes)
    assert not any(c == "missing_confidence" for c, _ in codes)


def test_validate_result_counts_rows_and_linked_fields() -> None:
    """One quote may be reused for several values (``field`` as a list of paths), and a
    condition or table row without its identifying item is reported — so a model that
    stops citing after the first condition shows up in the issues, not only in the cells."""
    spec = ps.load_dir()["human-ai-collab"]

    def cond(name: str, model: str) -> dict:
        return {"Condition_Name": name, "AI_Type": "Generative", "LLM_Model": model, "Final_Decision": "AI",
                "measures": [{"Perf_Metric": "Agreement (%)", "Avg_Perf_HumanAI": 94}],
                "confidence": {"condition": {"level": "high", "notes": ""}, "results": {"level": "high", "notes": ""}}}
    out = {"paper_metadata": {"title": "T"},
           "experiments": [{"Exp_ID": "PRISMA", "Task_Type": "Decide", "conditions": [cond("A", "Claude-3-Opus"), cond("B", "GPT-4")],
                            "confidence": {g: {"level": "high", "notes": ""} for g in ("design", "task", "participants")}}],
           "evidence": [
               {"snippet": "id", "page": 1, "source": None, "field": "experiments[0]"},
               {"snippet": "deferred", "page": 1, "source": None,
                "field": ["experiments[0].conditions[0].Final_Decision", "experiments[0].conditions[1].Final_Decision"]},
               {"snippet": "row", "page": 7, "source": "Table 3", "field": "experiments[0].conditions[0]"},
               {"snippet": "row", "page": 7, "source": "Table 3", "field": "experiments[0].conditions[0].measures[0]"}]}
    codes = {(i["code"], i["path"]) for i in ps.validate_result(out, spec)}
    assert not any(p.endswith("Final_Decision") for c, p in codes if c == "uncited_value")   # the list covered both
    assert ("uncited_row", "experiments[0].conditions[1]") in codes
    assert ("uncited_row", "experiments[0].conditions[1].measures[0]") in codes
    assert ("uncited_row", "experiments[0].conditions[0]") not in codes
    assert ("uncited_row", "experiments[0]") not in codes
    text = presets.prompt_for("human-ai-collab")
    assert "Coverage is per instance" in text and "a LIST of paths" in text


def _criteria_spec() -> dict:
    """A screening: one entry per paper with yes/no calls, drawn as one row per criterion."""
    fields = []
    for c in ("c1", "c2"):
        fields += [{"name": c, "type": "enum", "required": True, "label": c.upper(), "options": ["true", "false"], "evidence": "value", "confidence": c},
                   {"name": f"{c}_p", "type": "number", "label": "p", "range": [0, 1], "evidence": "none"},
                   {"name": f"{c}_reason", "type": "text", "label": "why", "evidence": "none"},
                   {"name": f"{c}_overturn", "type": "enum", "label": "changed", "options": ["none", "evidence_missing"], "evidence": "none"},
                   {"name": f"{c}_support", "type": "text", "label": "passages", "evidence": "none"}]
    fields += [{"name": "n", "type": "integer", "label": "n", "evidence": "value"}, {"name": "notes", "type": "text", "label": "notes", "evidence": "none"}]
    return {"format": 2, "id": "crit-test", "version": 1,
            "meta": {"title": "Screening", "mode": "import", "description": "produced OUTSIDE Metalens"},
            "prompt": {}, "paper": {"fields": []},
            "entries": {"key": "screening", "label": "Screening", "cardinality": "one", "title": "Screening", "evidence": "none", "fields": fields, "children": []},
            "confidence": {"levels": ["high", "medium", "low"], "notes": True, "groups": [{"id": "c1", "label": "C1", "scope": "entry"}, {"id": "c2", "label": "C2", "scope": "entry"}]},
            "display": {"tabs": [{"id": "all", "label": "All", "fields": [f["name"] for f in fields]}],
                        "review": {"layout": "criteria",
                                   "criteria": [{"call": c, "probability": f"{c}_p", "reasoning": f"{c}_reason", "overturn": f"{c}_overturn", "hidden": [f"{c}_support"]} for c in ("c1", "c2")],
                                   "sides": {"for": "supporting", "against": ["contradictory", "questioning"]}, "blind": True, "fields": ["n", "notes"]}}}


def test_the_criteria_review_layout_names_fields_of_the_right_types() -> None:
    spec = ps.normalize(_criteria_spec())
    errs, _ = ps.validate(spec)
    assert errs == [], errs
    assert ps.schema_id(spec) == ps.schema_id(ps.normalize({**_criteria_spec(), "display": {"tabs": _criteria_spec()["display"]["tabs"]}}))   # the layout never re-versions a dataset
    def broken(mutate):                      # normalize validates too and raises: either way, the messages
        s = _criteria_spec(); mutate(s["display"]["review"])
        try:
            return ps.validate(ps.normalize(s))[0]
        except ps.SpecError as e:
            return [str(e)]
    assert any("call must name an enum or boolean" in e for e in broken(lambda rv: rv["criteria"][0].update(call="c1_p")))
    assert any("probability must name a number" in e for e in broken(lambda rv: rv["criteria"][0].update(probability="c1")))
    assert any("reasoning must name a text" in e for e in broken(lambda rv: rv["criteria"][1].update(reasoning="c2_p")))
    assert any("overturn must name a enum" in e for e in broken(lambda rv: rv["criteria"][0].update(overturn="notes")))
    assert any("hidden: 'nope'" in e for e in broken(lambda rv: rv["criteria"][0].update(hidden=["nope"])))
    assert any("fields: 'nope'" in e for e in broken(lambda rv: rv.update(fields=["nope"])))
    assert any("sides must map" in e for e in broken(lambda rv: rv.update(sides={"left": "x"})))
    assert any("sides must map" in e for e in broken(lambda rv: rv.update(sides={"against": []})))
    assert any("blind must be" in e for e in broken(lambda rv: rv.update(blind="yes")))
    assert any("quotes must be" in e for e in broken(lambda rv: rv.update(quotes="random")))
    assert ps.validate(ps.normalize({**_criteria_spec(), "display": {**_criteria_spec()["display"], "review": {**_criteria_spec()["display"]["review"], "quotes": "mixed"}}}))[0] == []
    assert any("at least one criterion" in e for e in broken(lambda rv: rv.update(criteria=[])))
    assert any("'chain', 'criteria', 'evidence' or 'stages'" in e for e in broken(lambda rv: rv.update(layout="grid")))
ITEMS_TABLE = {"name": "items", "type": "table", "evidence": "none", "columns": [
    {"name": "n", "type": "integer"}, {"name": "page", "type": "integer"},
    {"name": "kind", "type": "enum", "options": ["passage", "table"]},
    {"name": "text", "type": "text", "verbatim": True}, {"name": "note", "type": "string"},
    {"name": "bears_on", "type": "list"}]}


def _with_items(d):
    d["entries"]["fields"].append(copy.deepcopy(ITEMS_TABLE))


def test_evidence_review_layout_is_accepted() -> None:
    """display.review {layout: evidence}: the reader's items — one row each of an entry table —
    are drawn first, the cells each bears on beneath; paper_fields narrows what is offered when
    no item bears on a study field. A text column not flagged verbatim is a warning, since it
    holds passages of the paper that public copies must cut."""
    doc = copy.deepcopy(GOOD); _with_items(doc)
    doc["display"]["review"] = {"layout": "evidence", "items": "items", "paper_fields": ["design"]}
    spec = ps.normalize(doc)
    errs, warns = ps.validate(spec)
    assert errs == [] and not any("verbatim" in w for w in warns)
    assert spec["display"]["review"] == {"layout": "evidence", "items": "items", "paper_fields": ["design"]}
    assert ps.schema_id(spec) == ps.schema_id(ps.normalize({**copy.deepcopy(doc), "display": {"tabs": doc["display"]["tabs"]}}))   # the layout never re-versions a dataset
    loose = copy.deepcopy(doc); loose["entries"]["fields"][-1]["columns"][3].pop("verbatim")
    assert any("verbatim" in w for w in ps.validate(ps.normalize(loose))[1])
    wrong = copy.deepcopy(doc); wrong["entries"]["fields"][-1]["columns"][0]["type"] = "string"
    try:
        errs = ps.validate(ps.normalize(wrong))[0]        # normalize validates too and raises
    except ps.SpecError as e:
        errs = e.errors
    assert any("column 'n'" in e for e in errs)


# ── allow_other on multi fields: the paper's own term beside the declared codes ──────────────────

def _multi_spec(open_: bool = True) -> dict:
    doc = copy.deepcopy(GOOD)
    tags = {"name": "tags", "type": "multi", "options": ["a", "b"], "evidence": "none"}
    col = {"name": "kinds", "type": "multi", "options": ["x"]}
    if open_:
        tags["allow_other"] = True; col["allow_other"] = True
    doc["entries"]["fields"].append(tags)
    doc["entries"]["fields"][2]["columns"].append(col)
    doc["display"]["tabs"][0]["fields"].append("tags")
    return doc


def test_allow_other_on_multi_accepts_free_terms() -> None:
    """A multi field (or table column) with allow_other takes a term of the paper's own next to
    the declared codes: the validator accepts the flag, the result check does not flag the term,
    the prompt says so, the UI grammar carries the flag — and the data contract changes, since what
    the data may contain changed."""
    spec = ps.normalize(_multi_spec())
    assert ps.validate(spec)[0] == []
    out = {"paper_metadata": {"title": "T"}, "samples": [{"sample_id": "s1", "tags": ["a", "zzz"],
                                                           "matrix": [{"a": 1, "kinds": ["q"]}], "records": []}], "evidence": []}
    codes = {(i["path"], i["code"]) for i in ps.validate_result(out, spec)}
    assert not any(c == "not_in_options" for _, c in codes), codes
    closed = ps.normalize(_multi_spec(False))
    codes = {(i["path"], i["code"]) for i in ps.validate_result(out, closed)}
    assert ("samples[0].tags", "not_in_options") in codes      # (table columns are not option-checked by validate_result)
    bad = copy.deepcopy(out); bad["samples"][0]["tags"] = "a"
    assert ("samples[0].tags", "not_list") in {(i["path"], i["code"]) for i in ps.validate_result(bad, spec)}
    prompt = ps.render_prompt(spec)
    line = next(ln for ln in prompt.splitlines() if "tags" in ln and "any of" in ln)
    assert "any of" in line and "or the paper's own term" in line, line
    assert ps.field_defs_for(spec)["field_types"]["tags"] == {"type": "multiselect", "options": ["a", "b"], "allow_other": True}
    assert ps.content_hash(spec) != ps.content_hash(closed)


# ── the staged review layout ─────────────────────────────────────────────────────────────────────

def _stages_doc(items_on: str = "entry") -> dict:
    """GOOD with the reader's items table (on the entry, or on the paper), a boolean on the child,
    and a staged review over the paper field, the entry fields and the child."""
    doc = copy.deepcopy(GOOD)
    items = copy.deepcopy(ITEMS_TABLE)
    if items_on == "paper":
        doc["paper"]["fields"].append(items)
    else:
        doc["entries"]["fields"].append(items); doc["display"]["tabs"][0]["fields"].append("items")
    doc["entries"]["children"][0]["fields"].append({"name": "is_ref", "type": "boolean"})
    doc["entries"]["children"][0]["fields"].append({"name": "row_id", "type": "string"})
    doc["display"]["review"] = {"layout": "stages", "items": "items", "stages": [
        {"id": "design", "label": "Design", "help": "Code the design from the items.", "paper_fields": ["design"]},
        {"id": "samples", "label": "Samples", "help": "One sample per group; add each.", "fields": ["sample_id", "n", "matrix"],
         "auto_id": {"field": "sample_id", "next": "S{n}"}},
        {"id": "effects", "label": "Effects", "help": "One row per effect.", "child": "records", "child_fields": ["var1", "is_ref", "row_id"],
         "auto_id": {"field": "row_id", "first": "C", "next": "T{n}"}},
        {"id": "sizes", "label": "Sizes", "help": "The estimate of each row.", "child": "records", "child_fields": ["es"],
         "copy_from_sibling": {"when": "is_ref", "fields": ["es"]}},
    ]}
    return doc


def test_stages_review_layout_is_accepted() -> None:
    """display.review {layout: stages}: the items table may sit on the entry or on the paper; a
    stage names the fields of one level; two stages may share a child; the layout never
    re-versions a dataset; a stage without help and a field in no stage are warnings."""
    for where in ("entry", "paper"):
        spec = ps.normalize(_stages_doc(where))
        errs, warns = ps.validate(spec)
        assert errs == [], errs
        assert warns == [], warns
        bare = copy.deepcopy(_stages_doc(where)); bare["display"].pop("review")
        assert ps.schema_id(spec) == ps.schema_id(ps.normalize(bare))
        assert spec["display"]["review"]["stages"][3]["copy_from_sibling"] == {"when": "is_ref", "fields": ["es"]}
        assert spec["display"]["review"]["stages"][1]["auto_id"] == {"field": "sample_id", "next": "S{n}"}
        assert spec["display"]["review"]["stages"][2]["auto_id"] == {"field": "row_id", "first": "C", "next": "T{n}"}
    doc = _stages_doc()
    doc["display"]["review"]["stages"][0].pop("help")
    doc["display"]["review"]["stages"][1]["fields"] = ["sample_id"]        # n and matrix in no stage
    _, warns = ps.validate(ps.normalize(doc))
    assert any("stages[0]: no help" in w for w in warns), warns
    assert any("'n' is in no stage" in w for w in warns) and any("'matrix' is in no stage" in w for w in warns), warns


def _stage_errors(mutate) -> list[str]:
    doc = _stages_doc(); mutate(doc["display"]["review"])
    try:
        return ps.validate(ps.normalize(doc))[0]
    except ps.SpecError as e:
        return e.errors


@pytest.mark.parametrize("label,mutate,needle", [
    ("no stages", lambda rv: rv.pop("stages"), "stages must list at least one stage"),
    ("empty stages", lambda rv: rv.update(stages=[]), "at least one stage"),
    ("unknown review key", lambda rv: rv.update(paper_fields=["design"]), "unknown key 'paper_fields'"),
    ("verify not entry or paper", lambda rv: rv.update(verify="never"), "verify must be 'entry'"),
    ("items not a table", lambda rv: rv.update(items="design"), "table field of the entry or the paper"),
    ("auto_id list on a plain entry stage", lambda rv: rv["stages"][1].update(auto_id=[{"field": "sample_id", "next": "S{n}"}]), "a list of them only on a stage with the entry's fields and a child's"),
    ("child without child_fields", lambda rv: rv["stages"][2].pop("child_fields"), "ONE level"),
    ("unknown stage key", lambda rv: rv["stages"][0].update(fields_of="x"), "unknown key 'fields_of'"),
    ("paper field unknown", lambda rv: rv["stages"][0].update(paper_fields=["zzz"]), "'zzz' is not a paper field"),
    ("entry field unknown", lambda rv: rv["stages"][1].update(fields=["zzz"]), "'zzz' is not an entry field"),
    ("entry field on a paper stage", lambda rv: rv["stages"][0].update(paper_fields=["n"]), "'n' is not a paper field"),
    ("child unknown", lambda rv: rv["stages"][2].update(child="zzz"), "children[0] must be"),
    ("child field unknown", lambda rv: rv["stages"][2].update(child_fields=["n"]), "'n' is not a field of 'records'"),
    ("empty field list", lambda rv: rv["stages"][1].update(fields=[]), "non-empty list"),
    ("items as a cell", lambda rv: rv["stages"][1].update(fields=["items"]), "drawn as evidence, not as a cell"),
    ("copy on an entry stage", lambda rv: rv["stages"][1].update(copy_from_sibling={"when": "is_ref", "fields": ["es"]}), "only applies to a child stage"),
    ("copy when not boolean", lambda rv: rv["stages"][3].update(copy_from_sibling={"when": "var1", "fields": ["es"]}), "needs 'when' (a boolean field"),
    ("copy field unknown", lambda rv: rv["stages"][3].update(copy_from_sibling={"when": "is_ref", "fields": ["zzz"]}), "needs 'when'"),
    ("duplicate id", lambda rv: rv["stages"][1].update(id="design"), "'design' is duplicated"),
    ("auto_id on a paper stage", lambda rv: rv["stages"][0].update(auto_id={"field": "design", "next": "D{n}"}), "auto_id only applies to an entry or child stage"),
    ("auto_id not an object", lambda rv: rv["stages"][1].update(auto_id="sample_id"), "auto_id must be an object"),
    ("auto_id unknown key", lambda rv: rv["stages"][1].update(auto_id={"field": "sample_id", "next": "S{n}", "step": 2}), "auto_id: unknown key 'step'"),
    ("auto_id field not a string field", lambda rv: rv["stages"][1].update(auto_id={"field": "n", "next": "S{n}"}), "auto_id.field must name a string field of the entry"),
    ("auto_id field of another level", lambda rv: rv["stages"][2].update(auto_id={"field": "sample_id", "next": "T{n}"}), "auto_id.field must name a string field of 'records'"),
    ("auto_id next without {n}", lambda rv: rv["stages"][1].update(auto_id={"field": "sample_id", "next": "S"}), "auto_id.next must be a string containing {n}"),
    ("auto_id first not a string", lambda rv: rv["stages"][2].update(auto_id={"field": "row_id", "first": 1, "next": "T{n}"}), "auto_id.first must be a string"),
    ("bad id", lambda rv: rv["stages"][1].update(id="2 b"), "id must match"),
    ("no label", lambda rv: rv["stages"][1].pop("label"), "label is required"),
    ("evidence other than none", lambda rv: rv["stages"][0].update(evidence="all"), "evidence must be 'items' (the default) or 'none'"),
    ("evidence a flag", lambda rv: rv["stages"][0].update(evidence=False), "evidence must be 'items' (the default) or 'none'"),
    ("sections not a list", lambda rv: rv["stages"][1].update(sections={"label": "A", "fields": ["n"]}), "sections must be a non-empty list"),
    ("sections empty", lambda rv: rv["stages"][1].update(sections=[]), "sections must be a non-empty list"),
    ("section unknown key", lambda rv: rv["stages"][1].update(sections=[{"label": "A", "fields": ["n"], "open": True}]), "sections[0]: unknown key 'open'"),
    ("section without label", lambda rv: rv["stages"][1].update(sections=[{"fields": ["n"]}]), "sections[0].label is required"),
    ("section help not a string", lambda rv: rv["stages"][1].update(sections=[{"label": "A", "help": 3, "fields": ["n"]}]), "sections[0].help must be a string"),
    ("section without fields", lambda rv: rv["stages"][1].update(sections=[{"label": "A", "fields": []}]), "sections[0].fields must be a non-empty list"),
    ("section field not of the stage", lambda rv: rv["stages"][1].update(sections=[{"label": "A", "fields": ["design"]}]), "'design' is not a paper or entry field of this stage"),
    ("section field of a child", lambda rv: rv["stages"][2].update(sections=[{"label": "A", "fields": ["var1"]}]), "'var1' is not a paper or entry field of this stage"),
    ("field in two sections", lambda rv: rv["stages"][1].update(sections=[{"label": "A", "fields": ["n"]}, {"label": "B", "fields": ["n", "sample_id"]}]), "'n' is already in another section"),
])
def test_stages_review_rejects(label, mutate, needle) -> None:
    errs = _stage_errors(mutate)
    assert errs, f"{label}: expected an error"
    assert any(needle in e for e in errs), f"{label}: {errs}"


def test_a_stage_may_show_no_evidence() -> None:
    """``evidence: "none"`` on a stage is accepted on any level and changes nothing else: the stage
    lists no items (a blind judgment); ``"items"`` spells out the default; the key never enters the
    data contract."""
    doc = _stages_doc()
    doc["display"]["review"]["stages"][0]["evidence"] = "none"
    doc["display"]["review"]["stages"][1]["evidence"] = "items"
    doc["display"]["review"]["stages"][2]["evidence"] = "none"
    spec = ps.normalize(doc)
    errs, warns = ps.validate(spec)
    assert not errs, errs
    assert spec["display"]["review"]["stages"][0]["evidence"] == "none" and spec["display"]["review"]["stages"][1]["evidence"] == "items"
    assert "evidence" not in spec["display"]["review"]["stages"][3]
    assert ps.schema_id(spec) == ps.schema_id(ps.normalize(_stages_doc()))


def test_a_stage_may_group_its_fields_in_sections() -> None:
    """``sections`` on a stage: labelled blocks of the stage's paper or entry fields, in order; a
    field in no section is fine (drawn after them); help is optional; the contract is unchanged."""
    doc = _stages_doc()
    doc["display"]["review"]["stages"][1]["sections"] = [{"label": "Identity", "fields": ["sample_id"]},
                                                         {"label": "Size", "help": "as the paper states it", "fields": ["n"]}]
    doc["display"]["review"]["stages"][0]["sections"] = [{"label": "Design", "fields": ["design"]}]
    spec = ps.normalize(doc)
    errs, _ = ps.validate(spec)
    assert not errs, errs
    assert [sc["label"] for sc in spec["display"]["review"]["stages"][1]["sections"]] == ["Identity", "Size"]
    assert ps.schema_id(spec) == ps.schema_id(ps.normalize(_stages_doc()))


def test_a_table_may_be_drawn_as_stacked_blocks() -> None:
    """``display: "stacked"`` and ``lead`` on a table field are presentation: accepted on a table
    (entry or paper level), the lead a column of it, and the schema id does not move."""
    doc = copy.deepcopy(GOOD)
    doc["entries"]["fields"][2].update(display="stacked", lead="a")
    spec = ps.normalize(doc)
    errs, _ = ps.validate(spec)
    assert not errs, errs
    assert spec["entries"]["fields"][2]["display"] == "stacked" and spec["entries"]["fields"][2]["lead"] == "a"
    assert ps.schema_id(spec) == ps.schema_id(ps.normalize(GOOD))
    plain = copy.deepcopy(GOOD); plain["entries"]["fields"][2]["display"] = "table"
    assert not ps.validate(ps.normalize(plain))[0]
    assert any("display must be 'table'" in e for e in _errors(lambda d: d["entries"]["fields"][2].update(display="grid")))
    assert any("lead must name a column" in e for e in _errors(lambda d: d["entries"]["fields"][2].update(display="stacked", lead="zzz")))
    assert any("display and lead only apply to table fields" in e for e in _errors(lambda d: d["paper"]["fields"][0].update(display="stacked")))
    assert any("display and lead only apply to table fields" in e for e in _errors(lambda d: d["entries"]["fields"][1].update(lead="n")))
    assert any("display and lead only apply to table fields" in e for e in _errors(lambda d: d["entries"]["fields"][2]["columns"][0].update(display="stacked")))


def test_a_stacked_table_may_draw_column_groups_on_one_line() -> None:
    """``inline: [[columns…], …]`` on a stacked table is presentation: each group's columns are
    drawn side by side inside every block. Accepted only on a table drawn as stacked blocks, the
    names columns of it other than the lead, each in one group; the schema id does not move, and
    a stored row takes the key from the live file as it takes ``display`` and ``lead``."""
    doc = copy.deepcopy(GOOD)
    doc["entries"]["fields"][2]["columns"] = [{"name": "a", "type": "number"}, {"name": "b", "type": "string"},
                                              {"name": "c", "type": "enum", "options": ["x", "y"]}]
    plain = ps.normalize(copy.deepcopy(doc))
    doc["entries"]["fields"][2].update(display="stacked", lead="a", inline=[["b", "c"]])
    spec = ps.normalize(doc)
    errs, _ = ps.validate(spec)
    assert not errs, errs
    assert spec["entries"]["fields"][2]["inline"] == [["b", "c"]]
    assert ps.schema_id(spec) == ps.schema_id(plain)
    assert ps.refreshed_spec(plain, spec)["entries"]["fields"][2]["inline"] == [["b", "c"]]

    def errs_of(mutate) -> list[str]:
        d = copy.deepcopy(doc)
        mutate(d)
        try:
            ps.normalize(d)
        except ps.SpecError as e:
            return e.errors
        return []
    only_stacked = "inline only applies to a table field drawn as stacked blocks"
    assert any(only_stacked in e for e in errs_of(lambda d: d["entries"]["fields"][2].pop("display")))
    assert any(only_stacked in e for e in errs_of(lambda d: d["entries"]["fields"][1].update(inline=[["a", "b"]])))
    assert any(only_stacked in e for e in errs_of(lambda d: d["entries"]["fields"][2]["columns"][1].update(inline=[["a", "b"]])))
    for bad in ([["b"]], [["b", "zzz"]], [["a", "b"]], "b,c", []):      # one name · not a column · the lead · not a list · empty
        assert any("inline must list groups of two or more of the table's columns other than the lead" in e
                   for e in errs_of(lambda d, bad=bad: d["entries"]["fields"][2].update(inline=bad))), bad
    assert any("names a column twice" in e for e in errs_of(lambda d: d["entries"]["fields"][2].update(inline=[["b", "c"], ["c", "b"]])))


def test_stages_review_entry_stage_may_carry_a_child() -> None:
    """A stage may name the entry's fields together with one child's (each entry's cells, then its
    rows): its auto_id is then a list, one per level, copy_from_sibling applies to the rows, and a
    field of neither level in auto_id is rejected."""
    doc = _stages_doc()
    rv = doc["display"]["review"]
    rv["stages"][1:3] = [{"id": "samples", "label": "Samples and effects", "help": "Each sample with its rows.",
                          "fields": ["sample_id", "n", "matrix"], "child": "records", "child_fields": ["var1", "is_ref", "row_id"],
                          "auto_id": [{"field": "sample_id", "next": "S{n}"}, {"field": "row_id", "first": "C", "next": "T{n}"}],
                          "copy_from_sibling": {"when": "is_ref", "fields": ["var1"]}}]
    spec = ps.normalize(doc)
    errs, warns = ps.validate(spec)
    assert errs == [] and warns == [], (errs, warns)
    assert spec["display"]["review"]["stages"][1]["auto_id"][1] == {"field": "row_id", "first": "C", "next": "T{n}"}
    bad = copy.deepcopy(doc); bad["display"]["review"]["stages"][1]["auto_id"] = [{"field": "es", "next": "E{n}"}]
    try:
        errs = ps.validate(ps.normalize(bad))[0]
    except ps.SpecError as e:
        errs = e.errors
    assert any("auto_id.field must name a string field of the entry or a string field of 'records'" in e for e in errs), errs


def test_stages_review_paper_table_with_child_and_accept_rows() -> None:
    """A stage may show a paper table over each entry's rows, with accept_rows: a table row's
    same-named columns become a child row, its id lands in the child's id field, the table row's
    verdict is set; the keys are checked against the table's columns and the child's fields."""
    doc = _stages_doc()
    doc["paper"]["fields"].append({"name": "model_rows", "type": "table", "columns": [
        {"name": "rid", "type": "string"}, {"name": "es", "type": "number"}, {"name": "sample_id", "type": "string"},
        {"name": "verdict", "type": "enum", "options": ["accepted", "wrong"]}]})
    rv = doc["display"]["review"]
    rv["stages"][3] = {"id": "sizes", "label": "Sizes", "help": "The model's rows over yours.", "paper_fields": ["model_rows"],
                       "child": "records", "child_fields": ["es", "row_id"],
                       "accept_rows": {"from": "model_rows", "child": "records", "id_column": "rid", "id_field": "row_id",
                                       "verdict_column": "verdict", "accepted": "accepted", "task_column": "sample_id"}}
    spec = ps.normalize(doc)
    errs, warns = ps.validate(spec)
    assert errs == [] and warns == [], (errs, warns)
    assert spec["display"]["review"]["stages"][3]["accept_rows"]["id_field"] == "row_id"
    # a lookup: one more value from another paper table, by the accepted row's key
    doc["paper"]["fields"].append({"name": "model_map", "type": "table", "columns": [{"name": "rid", "type": "string"}, {"name": "mine", "type": "string"}]})
    rv["stages"][3]["accept_rows"]["lookup"] = {"table": "model_map", "key_column": "rid", "take_column": "mine", "into_field": "var1"}
    rv["stages"][3]["paper_fields"].append("model_map")
    errs, warns = ps.validate(ps.normalize(doc))
    assert errs == [] and warns == [], (errs, warns)
    for label, bad_lk in [("table unknown", {"table": "zzz", "key_column": "rid", "take_column": "mine", "into_field": "var1"}),
                          ("key not in from", {"table": "model_map", "key_column": "mine", "take_column": "mine", "into_field": "var1"}),
                          ("into_field unknown", {"table": "model_map", "key_column": "rid", "take_column": "mine", "into_field": "zzz"})]:
        bad = copy.deepcopy(doc); bad["display"]["review"]["stages"][3]["accept_rows"]["lookup"] = bad_lk
        try:
            errs = ps.validate(ps.normalize(bad))[0]
        except ps.SpecError as e:
            errs = e.errors
        assert any("accept_rows.lookup needs" in e for e in errs), (label, errs)
    rv["stages"][3]["accept_rows"].pop("lookup")
    # the general form: children [{key, fields}], a lookup list with $entry, group_by, and match columns fed by the units
    doc2 = copy.deepcopy(doc); rv2 = doc2["display"]["review"]
    doc2["paper"]["fields"].append({"name": "model_units", "type": "table", "columns": [
        {"name": "rid", "type": "string"}, {"name": "mine_s", "type": "string"}, {"name": "mine_r", "type": "string"}]})
    rv2["stages"][2] = {"id": "effects", "label": "Effects", "help": "One row per effect.", "children": [{"key": "records", "fields": ["var1", "is_ref", "row_id"]}],
                       "auto_id": {"field": "row_id", "first": "C", "next": "T{n}", "first_values": {"is_ref": True, "var1": "control"}},
                       "link": [{"child": "records", "field": "var1", "value": "row_id", "label": "var1", "when": "is_ref", "skip_when": "is_ref"}],
                       "copy_from_sibling": {"child": "records", "when": "is_ref", "fields": ["var1"]}}
    rv2["stages"][3]["accept_rows"].update(group_by="sample_id", skip_fields=["es"], lookup=[
        {"table": "model_units", "key_column": "rid", "take_column": "mine_r", "into_field": "var1"},
        {"table": "model_units", "key_column": "rid", "take_column": "mine_s", "into_field": "$entry"}])
    rv2["stages"][3]["paper_fields"].remove("model_map"); rv2["stages"][3]["paper_fields"].append("model_map")
    rv2["stages"].insert(3, {"id": "match", "label": "Match", "help": "Yours against the model's.", "paper_fields": ["model_units"],
                            "match": {"table": "model_units", "columns": {"mine_s": {"from": "entry", "value": "sample_id", "label": "n"},
                                                                          "mine_r": {"from": "records", "value": "row_id", "label": "var1", "skip_when": "is_ref"}}}})
    spec = ps.normalize(doc2)
    errs, warns = ps.validate(spec)
    assert errs == [] and warns == [], (errs, warns)
    for label, mutate, needle in [
        ("match column unknown", lambda r: r["stages"][3]["match"]["columns"].update(zzz={"from": "entry", "value": "sample_id", "label": "n"}), "match.columns.zzz"),
        ("match from unknown", lambda r: r["stages"][3]["match"]["columns"]["mine_r"].update({"from": "zzz"}), "match.columns.mine_r"),
        ("match skip_when not boolean", lambda r: r["stages"][3]["match"]["columns"]["mine_r"].update(skip_when="var1"), "match.columns.mine_r"),
        ("match table not of the stage", lambda r: r["stages"][3].update(paper_fields=["design"]), "match needs table"),
        ("group_by unknown", lambda r: r["stages"][4]["accept_rows"].update(group_by="zzz"), "accept_rows needs from"),
        ("children child unknown", lambda r: r["stages"][2].update(children=[{"key": "zzz", "fields": ["var1"]}]), "children[0] must be"),
        ("children twice", lambda r: r["stages"][2].update(children=[{"key": "records", "fields": ["var1"]}, {"key": "records", "fields": ["es"]}]), "children[1] must be"),
        ("copy child not of the stage", lambda r: r["stages"][2]["copy_from_sibling"].update(child="zzz"), "copy_from_sibling needs"),
        ("first_values unknown field", lambda r: r["stages"][2]["auto_id"].update(first_values={"zzz": 1}), "first_values must map"),
        ("link field unknown", lambda r: r["stages"][2]["link"][0].update(field="zzz"), "link[0] needs"),
        ("link when not boolean", lambda r: r["stages"][2]["link"][0].update(when="var1"), "link[0] needs"),
        ("skip_fields unknown", lambda r: r["stages"][4]["accept_rows"].update(skip_fields=["zzz"]), "accept_rows needs from"),
    ]:
        bad = copy.deepcopy(doc2); mutate(bad["display"]["review"])
        try:
            errs = ps.validate(ps.normalize(bad))[0]
        except ps.SpecError as e:
            errs = e.errors
        assert any(needle in e for e in errs), (label, errs)
    for label, bad_ar, needle in [
        ("from not a table", dict(rv["stages"][3]["accept_rows"], **{"from": "design"}), "accept_rows needs from"),
        ("id_field not a string field", dict(rv["stages"][3]["accept_rows"], id_field="es"), "accept_rows needs from"),
        ("accepted not an option", dict(rv["stages"][3]["accept_rows"], accepted="ok"), "accept_rows needs from"),
        ("task_column unknown", dict(rv["stages"][3]["accept_rows"], task_column="zzz"), "accept_rows needs from"),
        ("unknown key", dict(rv["stages"][3]["accept_rows"], extra=1), "accept_rows needs from"),
    ]:
        bad = copy.deepcopy(doc); bad["display"]["review"]["stages"][3]["accept_rows"] = bad_ar
        try:
            errs = ps.validate(ps.normalize(bad))[0]
        except ps.SpecError as e:
            errs = e.errors
        assert any(needle in e for e in errs), (label, errs)


# ── option definitions: {value, label, help} ──────────────────────────────────────────────────────

def test_option_help_is_accepted_as_wording_only() -> None:
    """An option may carry ``help`` (the category's definition) on fields and on table columns:
    the validator takes it, the option helpers keep working, the UI grammar carries it, and the
    data contract is unchanged — a definition added to a category never re-versions a dataset."""
    plain = copy.deepcopy(GOOD)
    plain["paper"]["fields"][0]["options"] = [{"value": "rct", "label": "RCT"}, {"value": "obs", "label": "Observational"}]
    plain["entries"]["fields"][2]["columns"].append({"name": "kind", "type": "enum", "options": [{"value": "x", "label": "X"}]})
    helped = copy.deepcopy(plain)
    helped["paper"]["fields"][0]["options"][0]["help"] = "participants were randomly assigned"
    helped["entries"]["fields"][2]["columns"][1]["options"][0]["help"] = "the x kind"
    for doc in (plain, helped):
        spec = ps.normalize(doc)
        assert ps.validate(spec)[0] == []
    sp, sh = ps.normalize(plain), ps.normalize(helped)
    assert ps.content_hash(sp) == ps.content_hash(sh) and ps.schema_id(sp) == ps.schema_id(sh)
    design = sh["paper"]["fields"][0]
    assert ps._opt_values(design, {}, {}) == ["rct", "obs"]
    assert ps._opt_lines(design, {}, {}) == "rct = RCT, obs = Observational"
    doc_ = ps._options_doc(design, {}, {})
    assert doc_["items"][0] == {"value": "rct", "label": "RCT", "help": "participants were randomly assigned"} and "help" not in doc_["items"][1]
    assert ps.render_prompt(sp) == ps.render_prompt(sh)
    fh, fp = ps.field_defs_for(sh), ps.field_defs_for(sp)
    assert {k: v for k, v in fh.items() if k != "spec"} == {k: v for k, v in fp.items() if k != "spec"}   # the legacy grammar is unchanged
    assert fh["spec"]["paper"]["fields"][0]["options"][0]["help"] == "participants were randomly assigned"  # the UI's spec carries it


def test_sheet_lays_a_table_field_out_as_printed() -> None:
    """display.sheet: a table field of the entries drawn as the printed table — the row label and the
    printed text are the two columns it needs; the rest (row order, type, the coefficient an se row
    belongs to, the parsed number) is optional and must name columns of that table."""
    doc = copy.deepcopy(GOOD)
    doc["entries"]["fields"][2]["columns"] = [{"name": "a", "type": "number"}, {"name": "label", "type": "string"},
                                              {"name": "printed", "type": "string"}, {"name": "kind", "type": "enum", "options": ["coef", "se"]},
                                              {"name": "idx", "type": "integer"}, {"name": "of", "type": "integer"}]
    doc["entries"]["fields"].append({"name": "col", "type": "string"})
    doc["display"]["sheet"] = {"field": "matrix", "row_label": "label", "value": "printed", "row_type": "kind", "row_index": "idx",
                               "refers_to": "of", "numeric": "a", "column": "col", "group": ["sample_id"]}
    spec = ps.normalize(doc)
    errs, _ = ps.validate(spec)
    assert errs == [], errs
    assert spec["display"]["sheet"]["group"] == ["sample_id"]
    bare = copy.deepcopy(doc); del bare["display"]["sheet"]
    assert ps.schema_id(spec) == ps.schema_id(ps.normalize(bare))       # a layout never re-versions a dataset
    # the two tables presets declare it over their cells: one row per printed row, a column per regression
    # column, a table's panels stacked; the fields the table shows itself are left out of the card
    for pid in ("register-tables", "econ-regression-tables"):
        disp = presets.load_all()[pid]["display"]
        sh = disp["sheet"]
        assert sh["field"] == "cells" and sh["value"] == "raw_text" and sh["refers_to"] == "refers_to"
        assert sh["group"] == ["table_number"] and sh["panel"] == "panel" and sh["target"] == "target_regressors"
        assert disp["locate"]["cells"] == {"anchor_fields": ["row_label"]}
        assert [t["id"] for t in disp["tabs"]][:2] == ["cells", "spec"] and disp["tabs"][1]["fields"][:2] == ["outcome_variable", "target_regressors"]
        assert set(disp["hidden"]) == {"regression_id", "table_number", "table_title", "panel", "column", "column_label"}
    # hidden fields are in no tab without a warning; the layout keys never touch the schema id
    hid = copy.deepcopy(doc); hid["display"]["hidden"] = ["col"]; hid["display"]["sheet"]["panel"] = "col"
    errs, warns = ps.validate(ps.normalize(hid))
    assert errs == [] and not any("'col' is in no tab" in w for w in warns), (errs, warns)
    assert ps.schema_id(ps.normalize(hid)) == ps.schema_id(spec)
