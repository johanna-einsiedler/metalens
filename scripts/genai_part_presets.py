#!/usr/bin/env python3
"""Write the three part presets of the GenAI-at-work chain — the study's design, the units of
the estimates, the estimates — from the whole contract (``genai-work-extraction.json``): each
is a cut of its fields, word for word, so a part's data reads like the same fields of a whole
record. And the workflow each runs as: the chain's own pass steps up to that part, each read
once, at the pins the chain names (``genai-work-chain.json``), then the compute that writes
the document. Re-run after the contract or a pass pin changes; ``tests/test_genai_parts.py``
fails while a file here differs from what this script writes.

    .venv/bin/python scripts/genai_part_presets.py          # write the three files
    .venv/bin/python scripts/genai_part_presets.py --check  # exit 1 when a file is out of date
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRESETS = ROOT / "paperlens" / "presets"
WORKFLOWS = ROOT / "paperlens" / "workflows"
WHOLE = "genai-work-extraction"
CHAIN = "genai-work-chain"

TASK_HEAD = ["task_id", "task_name", "task_description"]
ARMS_OF_UNITS = ["arm_id", "arm_label", "is_baseline", "control_type", "sample_population", "n_arm", "arm_description", "treatment"]   # what the estimand pass says of an arm
STUDY = ["scale", "research_design", "identification_strategy", "experimental_design", "unit_of_analysis", "data_source", "period_start_year",
         "period_start_month", "period_end_year", "period_end_month", "sample_size", "preregistered", "incentivized", "focus_topic",
         "focus_topic_secondary", "focus_dimension", "study_notes"]
ALL = None                                     # every field of the child, as the whole contract has it

ESTIMANDS = {"key": "estimands", "label": "Estimand", "evidence": "row", "title": "{estimand_id}",
             "help": "one per task × arm × reference arm × outcome × subgroup × horizon the paper reports a result for, with the sentence that reports it",
             "own": [{"name": "estimand_id", "type": "string", "label": "Estimand id", "help": "the id the reading gave the estimand", "evidence": "row"}],
             "from_results": ["arm", "vs_arm", "outcome", "measure", "subgroup", "horizon", "contrast_type"],
             "tail": [{"name": "reported_in", "type": "string", "label": "Reported in", "help": "the tables and figures that report a result for it", "evidence": "row"},
                      {"name": "statement", "type": "text", "label": "In words", "evidence": "row",
                       "help": "the estimand in one sentence: the task, the arm against its reference arm, the outcome, the subgroup and the horizon"}]}

PARTS = {
    "genai-work-design": {
        "title": "GenAI at work — study design",
        "tagline": "The design of a study of generative AI at work: the study variables, each task's category and each arm's sample and AI, every value with its quote.",
        "description": "One entry per task the participants performed. The paper carries the study's design variables (scale, research and identification design, "
                       "unit of analysis, data source, period, sample size, preregistration, incentives, focus); each task its category, occupation group, "
                       "structure and embodiment; each arm its sample, its size, the AI it used and the AI's role. Every value is backed by a quote that is "
                       "checked against the page text. Three steps of the GenAI-at-work workflow, each read once: the tables and figures as printed, the "
                       "units, then the design variables.",
        "keywords": ["generative AI", "work", "study design", "experiments", "evidence synthesis"],
        "paper": STUDY, "task": [*TASK_HEAD, "task_label", "soc_major_group", "task_structure", "task_embodiment", "task_notes"],
        "children": {"arms": ("-", ["compared_with"])}, "grid_rows": "arms",
        "passes": ["exhibits", "estimands", "design"], "role": "design", "fn": "genai_work.part_design", "step_label": "Study design",
        "step_help": "the study's design variables, each task's category and each arm's sample and AI from the readings, every value with its quote verified against the page text",
    },
    "genai-work-units": {
        "title": "GenAI at work — units of the estimates",
        "tagline": "What a study of generative AI at work estimates: its tasks, the arms of each, the outcomes, and one row per estimand with its subgroup and horizon.",
        "description": "One entry per task the participants performed, with its arms (the reference arm first), the outcomes it is scored on and one row per "
                       "estimand: a task, an arm against its reference arm, an outcome, a subgroup and a horizon, with the sentence of the paper that reports "
                       "it and the tables and figures where its result is printed. No number is read here. Two steps of the GenAI-at-work workflow, each read "
                       "once: the tables and figures as printed, then the units.",
        "keywords": ["generative AI", "work", "estimands", "experiments", "evidence synthesis"],
        "paper": [], "task": TASK_HEAD,
        "children": {"arms": ("+", ARMS_OF_UNITS), "outcomes": ALL, "estimands": ESTIMANDS}, "grid_rows": "estimands",
        "passes": ["exhibits", "estimands"], "role": "units", "fn": "genai_work.part_units", "step_label": "Units of the estimates",
        "step_help": "the tasks, the arms of each, the outcomes and one row per estimand from the reading, with canonical ids and every quote verified against the page text",
    },
    "genai-work-estimates": {
        "title": "GenAI at work — estimates",
        "tagline": "The estimates of a study of generative AI at work: one row per arm, measure, subgroup and horizon, the numbers as printed, each with the cell and the sentence it was read from.",
        "description": "One entry per task the participants performed, with its arms, its outcomes and its result rows: one row per estimate (and one for the "
                       "reference arm's printed statistics) with the effect, its standard error, interval and p-value, the sample sizes, means and standard "
                       "deviations as the paper prints them, the table or figure they come from and the sentence that states the result. Every number is "
                       "checked against its quote and the quote against the page text. Three steps of the GenAI-at-work workflow, each read once: the tables "
                       "and figures as printed, the units, then the estimates.",
        "keywords": ["generative AI", "work", "effect sizes", "experiments", "evidence synthesis"],
        "paper": [], "task": TASK_HEAD,
        "children": {"arms": ("+", ARMS_OF_UNITS), "outcomes": ALL, "results": ALL}, "grid_rows": "results",
        "passes": ["exhibits", "estimands", "estimates"], "role": "estimates", "fn": "genai_work.part_estimates", "step_label": "Estimates",
        "step_help": "the units with one reference row and one contrast row per estimate from the readings: the derived cells, the canonical ids, every number checked against its quote and every quote against the page text",
    },
}
TAB_LABEL = {"arms": "Arms", "outcomes": "Outcomes", "results": "Results", "estimands": "Estimands"}
DOC_STEP = "document"                          # the step that writes a part's document (a pass step may carry the part's own name)
# a pass step of a part: the chain's step at the chain's pin, read once (no second reading, no matcher)
PASS_HELP = {
    "exhibits": "every table and figure transcribed as printed — captions, panels, headers, rows, the figures' numbers — and the numbers of the text; read once",
    "estimands": "the tasks, the arms of each (the reference arm first), the outcomes and one estimand per task × arm × reference × outcome × subgroup × horizon, each with its sentence; read once",
    "estimates": "every estimate of every estimand read from the exhibits with its numbers as printed, its cell, its role and the sentence that states it; a long list asked in parts; read once",
    "design": "the study's design variables, each task's category and complexity descriptions, each arm's sample and AI, every cell with its quote; read once",
}


def _pick(fields: list[dict], names: list[str], what: str) -> list[dict]:
    by = {f["name"]: f for f in fields}
    missing = [n for n in names if n not in by]
    if missing:
        raise SystemExit(f"{WHOLE}: no {what} field {', '.join(missing)} (the whole contract changed: update scripts/genai_part_presets.py)")
    return [copy.deepcopy(by[n]) for n in names]


def _child(whole: dict, key: str, rule) -> dict:
    if isinstance(rule, dict):                                     # the estimands table: its own fields around the result rows' unit columns
        results = next(c for c in whole["entries"]["children"] if c["key"] == "results")
        taken = [{k: v for k, v in f.items() if k != "confidence"} for f in _pick(results["fields"], rule["from_results"], "result")]   # a unit has no confidence of its own
        fields = [*copy.deepcopy(rule["own"]), *taken, *copy.deepcopy(rule["tail"])]
        return {**{k: rule[k] for k in ("key", "label", "help", "title", "evidence")}, "fields": fields}
    src = next(c for c in whole["entries"]["children"] if c["key"] == key)
    out = {k: copy.deepcopy(v) for k, v in src.items() if k != "fields"}
    if rule is ALL:
        out["fields"] = copy.deepcopy(src["fields"])
    elif rule[0] == "+":
        out["fields"] = _pick(src["fields"], rule[1], key)
    else:
        _pick(src["fields"], rule[1], key)                         # the fields left out must exist
        out["fields"] = [copy.deepcopy(f) for f in src["fields"] if f["name"] not in rule[1]]
    return out


def build(pid: str, whole: dict, authors: list[dict]) -> dict:
    part = PARTS[pid]
    paper = _pick(whole["paper"]["fields"], part["paper"], "paper")
    ent = {k: copy.deepcopy(v) for k, v in whole["entries"].items() if k not in ("fields", "children")}
    children = [_child(whole, key, rule) for key, rule in part["children"].items()]
    ent["help"] = "one per distinct task the participants performed, with its " + ", ".join(
        {"arms": "arms (the reference arm included)", "outcomes": "outcomes", "results": "result rows", "estimands": "estimands"}[c["key"]] for c in children)
    ent["fields"] = _pick(whole["entries"]["fields"], part["task"], "task")
    ent["children"] = children
    used = {f.get("confidence") for f in [*paper, *ent["fields"], *(f for c in children for f in c["fields"])] if f.get("confidence")}
    conf = copy.deepcopy(whole["confidence"])
    conf["groups"] = [g for g in conf.get("groups") or [] if g["id"] in used]
    tabs = [{"id": c["key"], "label": TAB_LABEL[c["key"]], "fields": [c["key"]]} for c in reversed(children)]
    tabs.append({"id": "task", "label": "Task", "fields": list(part["task"])})
    display = {"tabs": tabs, "entries": "cards", "grid_rows": part["grid_rows"], "triage": whole["display"].get("triage"),
               "paper_panel": "open" if paper else "collapsed"}
    locate = {k: v for k, v in (whole["display"].get("locate") or {}).items() if k in part["children"]}
    if "estimands" in part["children"]:
        locate["estimands"] = {"anchor_fields": ["measure", "subgroup"]}
    if locate:
        display["locate"] = locate
    return {"format": 2, "id": pid, "version": 1,
            "meta": {"title": part["title"], "tagline": part["tagline"], "description": part["description"], "mode": "import", "hidden": False,
                     "brands": ["metalens"], "workflow": pid, "part_of": [CHAIN], "authors": copy.deepcopy(authors), "keywords": part["keywords"],
                     "license": "CC-BY-4.0"},
            "card": {"file": f"{pid}.card.md"},
            "prompt": {"text": "", "params": {}},
            "paper": {"fields": paper}, "entries": ent, "confidence": conf, "display": display}


def workflow(pid: str, preset: dict, chain: dict) -> dict:
    """The workflow a part runs as: the chain's pass steps it needs, in the chain's order and at
    the chain's pins, each read once; the compute that writes the part's document under the
    part's preset; the contract check; the release."""
    sys.path.insert(0, str(ROOT))
    from paperlens import preset_spec as ps  # noqa: PLC0415
    part = PARTS[pid]
    by = {st["id"]: st for st in chain["steps"]}
    steps = []
    for name in part["passes"]:
        src = by[name]
        steps.append({"id": name, "kind": "pass", "label": src["label"], "pass": src["pass"],
                      **({"reads": [r for r in src["reads"] if r in part["passes"]]} if src.get("reads") else {}), "help": PASS_HELP[name]})
    steps.append({"id": DOC_STEP, "kind": "compute", "label": part["step_label"], "fn": part["fn"], "reads": list(part["passes"]),
                  "preset": ps.schema_id(ps.normalize(copy.deepcopy(preset))), "dataset": part["role"], "help": part["step_help"]})
    steps.append({"id": "contract", "kind": "check", "label": "Contract check", "check": "schema", "over": [DOC_STEP], "on_fail": "note", "severity": "error",
                  "help": "the declared fields, types and options of the document re-checked on the values as stored"})
    steps.append({"id": "release", "kind": "release", "label": "Release", "gate": [DOC_STEP]})
    meta = preset["meta"]
    return {"format": 1, "id": pid, "version": 1,
            "meta": {"title": meta["title"], "tagline": meta["tagline"], "hidden": True, "brands": list(meta["brands"]),
                     "authors": copy.deepcopy(meta["authors"]), "keywords": list(meta["keywords"]), "license": meta["license"],
                     "description": f"What the preset {pid} runs for a paper: {len(part['passes'])} steps of the GenAI-at-work workflow ({CHAIN}), each read once, "
                                    "then the document assembled from them in code. Not listed among the workflows: it is reached through its preset."},
            "dataset": copy.deepcopy(chain["dataset"]), "steps": steps}


def render() -> dict[Path, str]:
    whole = json.loads((PRESETS / f"{WHOLE}.json").read_text(encoding="utf-8"))
    chain = json.loads((WORKFLOWS / f"{CHAIN}.json").read_text(encoding="utf-8"))
    authors = (chain.get("meta") or {}).get("authors") or []
    out: dict[Path, str] = {}
    for pid in PARTS:
        preset = build(pid, whole, authors)
        out[PRESETS / f"{pid}.json"] = json.dumps(preset, indent=2, ensure_ascii=False) + "\n"
        card = PRESETS / f"{pid}.card.md"                           # the pin is over the contract, the card is not part of it
        out[WORKFLOWS / f"{pid}.json"] = json.dumps(workflow(pid, {**preset, "card": {"text": card.read_text(encoding="utf-8") if card.exists() else "-"}}, chain),
                                                    indent=2, ensure_ascii=False) + "\n"
    return out


def main() -> int:
    check = "--check" in sys.argv[1:]
    stale = []
    for path, text in render().items():
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(path.name)
        else:
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)}")
    if stale:
        print("out of date: " + ", ".join(stale) + " (run scripts/genai_part_presets.py)")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
