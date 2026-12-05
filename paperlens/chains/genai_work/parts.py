"""Parts of the chain as documents of their own: the study's design, the units of the estimates,
the estimates. Each is what a small workflow writes for a paper from the passes it ran — the
same assembly as the whole chain (``record.finish``, ``document.build``: the derived cells, the
canonical ids, every quote verified against the page text) over the passes there are, cut to
the fields the step's preset declares. A part reads each pass once; nothing here calls a model.

The three computes register here: ``part_design`` (the study, task and arm variables),
``part_units`` (tasks, arms, outcomes and one row per estimand) and ``part_estimates`` (the
units with one result row per estimate).
"""
from __future__ import annotations

import re

from . import document as D
from . import record as R
from . import taxonomy as T
from . import text as X

BIBLIO = ("title", "doi", "year", "authors", "journal")          # what the engine knows of the paper, kept on every part
_TASK_PATH = re.compile(r"^tasks\[\d+\](?:\.([A-Za-z_]\w*)(\[\d+\])?(?:\.([A-Za-z_]\w*))?)?$")
_PAPER_PATH = re.compile(r"^paper_metadata\.([A-Za-z_]\w*)")


def _names(fields) -> set[str]:
    return {f["name"] for f in fields or [] if isinstance(f, dict) and f.get("name")}


def _groups(preset: dict) -> set[str]:
    return {g["id"] for g in (preset.get("confidence") or {}).get("groups") or [] if isinstance(g, dict) and g.get("id")}


def _cut_row(row: dict, names: set[str], groups: set[str]) -> dict:
    out = {k: v for k, v in row.items() if k in names}
    conf = {g: c for g, c in (row.get("confidence") or {}).items() if g in groups}
    if conf:
        out["confidence"] = conf
    return out


def project(obj: dict, preset: dict) -> dict:
    """The document cut to a preset: the paper fields, the task fields and the child tables it
    declares, the confidence groups it has, and the evidence of what is kept (a quote of a field
    or a table the preset does not declare goes with it)."""
    paper_f = _names((preset.get("paper") or {}).get("fields"))
    ent = preset.get("entries") or {}
    task_f = _names(ent.get("fields"))
    kids = {c["key"]: _names(c.get("fields")) for c in ent.get("children") or [] if isinstance(c, dict) and c.get("key")}
    groups = _groups(preset)
    meta = obj.get("paper_metadata") or {}
    out_meta = {k: v for k, v in meta.items() if k in paper_f or k in BIBLIO}
    conf = {g: c for g, c in (meta.get("confidence") or {}).items() if g in groups}
    if conf:
        out_meta["confidence"] = conf
    tasks = []
    for t in obj.get("tasks") or []:
        row = _cut_row(t, task_f, groups)
        for key, names in kids.items():
            row[key] = [_cut_row(r, names, groups) for r in t.get(key) or []]
        tasks.append(row)

    def kept(path: str) -> bool:
        m = _PAPER_PATH.match(path or "")
        if m:
            return m.group(1) in paper_f
        m = _TASK_PATH.match(path or "")
        if not m:
            return False
        first, index, field = m.groups()
        if first is None:                       # the task itself
            return True
        if index is None:                       # a field of the task
            return first in task_f
        return first in kids and (field is None or field in kids[first])

    return {"paper_metadata": out_meta, "tasks": tasks, "evidence": [e for e in obj.get("evidence") or [] if kept(str(e.get("field") or ""))]}


def _variable(level: str, field: str) -> dict:
    return next(v for v in T.by_level(level) if v["field"] == field)


def estimand_rows(es: dict, task_id: str, at: str, pages: list[str]) -> tuple[list[dict], list[dict]]:
    """One row per estimand of a task — arm, reference arm, outcome, subgroup, horizon, where the
    paper reports it — named as the record's result rows name them, and the sentence that
    reports each as its evidence."""
    outs = {o.get("outcome_id"): o for o in es.get("outcomes") or []}
    contrast = _variable("result", "contrast_type")
    rows, evidence = [], []
    for e in es.get("estimands") or []:
        if e.get("task_id") != task_id:
            continue
        o = outs.get(e.get("outcome_id")) or {}
        j = len(rows)
        rows.append({"estimand_id": e.get("estimand_id"), "arm": e.get("arm_id"), "vs_arm": e.get("vs_arm_id"), "outcome": e.get("outcome_id"),
                     "measure": o.get("measure"), "subgroup": e.get("subgroup") or "full sample", "horizon": e.get("horizon"),
                     "contrast_type": D._other(R.cell("result", "contrast_type", e.get("contrast_type"), proposed=e.get("contrast_type_proposed")), contrast),  # noqa: SLF001
                     "reported_in": "; ".join(str(x) for x in e.get("exhibits") or [] if x) or None, "statement": e.get("statement")})
        if e.get("check") in X.FOUND and e.get("quote"):
            evidence.append({"snippet": " ".join(str(e["quote"]).split()), "page": X.actual_page(e["quote"], int(e.get("page") or 0), pages),
                             "source": "estimand", "field": f"{at}.estimands[{j}]"})
    return rows, evidence


def _build(ctx, *, estimates: bool, design: bool) -> tuple[dict, dict, dict]:
    """The chain's document from the passes this part ran (an absent pass is an empty one), the
    finished record it was built from, and the normalised page texts."""
    ex, es = ctx.read("exhibits"), ctx.read("estimands")
    em = ctx.read("estimates") if estimates else {}
    de = ctx.read("design") if design else {}
    P = X.Pages(ctx.pages)
    fin = R.finish(ex, es, em, de, P)
    paper = {k: ctx.paper.get(k) for k in (*BIBLIO, "peer_reviewed")}
    obj = D.build(paper, fin, None, None, P.pages)
    obj.pop("_record_chain", None)              # one reading of each pass: nothing for the readings to agree on
    # a task's own quote: the whole chain takes it from the design pass; without one, the sentence
    # the estimand pass names the task with stands for the row
    cited = {e.get("field") for e in obj["evidence"]}
    for i, ta in enumerate(fin["passes"]["estimands"].get("tasks") or []):
        if f"tasks[{i}]" not in cited and i < len(obj["tasks"]) and ta.get("check") in X.FOUND and ta.get("quote"):
            obj["evidence"].append({"snippet": " ".join(str(ta["quote"]).split()), "page": X.actual_page(ta["quote"], int(ta.get("page") or 0), P.pages),
                                    "source": "task", "field": f"tasks[{i}]"})
    return obj, fin, P.pages


def _log(ctx, fin: dict, what: str) -> None:
    rec = fin["record"]
    ctx.log(f"{what}: {len(rec['tasks'])} tasks, {sum(len(t['arms']) for t in rec['tasks'])} arms, {sum(len(t['outcomes']) for t in rec['tasks'])} outcomes, "
            f"{sum(len(t['results']) for t in rec['tasks'])} rows; quotes {len(fin['quotes']) - fin['quotes_failed']}/{len(fin['quotes'])} found")


def part_design(ctx) -> dict:
    """The study's design: the study variables, each task's category and each arm's sample and
    AI, every cell with its quote (pass d over the units of pass a)."""
    obj, fin, _pages = _build(ctx, estimates=False, design=True)
    _log(ctx, fin, "design")
    return project(obj, ctx.preset)


def part_units(ctx) -> dict:
    """The units of the estimates: the tasks, the arms of each, the outcomes, and one row per
    estimand (task × arm × reference × outcome × subgroup × horizon) with its sentence."""
    obj, fin, pages = _build(ctx, estimates=False, design=False)
    es = fin["passes"]["estimands"]
    for i, (t, task) in enumerate(zip(obj["tasks"], fin["record"]["tasks"])):
        t["estimands"], ev = estimand_rows(es, task.get("task_id"), f"tasks[{i}]", pages)
        obj["evidence"].extend(ev)
    _log(ctx, fin, f"units ({len(es.get('estimands') or [])} estimands)")
    return project(obj, ctx.preset)


def part_estimates(ctx) -> dict:
    """The estimates: the units with one reference row and one contrast row per estimate, the
    numbers as printed, each with the cell and the sentence it was read from."""
    obj, fin, _pages = _build(ctx, estimates=True, design=False)
    _log(ctx, fin, "estimates")
    return project(obj, ctx.preset)


def registrations() -> dict[str, dict]:
    base = {"kind": "compute", "produces": "document"}
    return {
        "part_design": {**base, "label": "The study's design as a document", "reads": ["exhibits", "estimands", "design"], "fn": part_design},
        "part_units": {**base, "label": "The units of the estimates as a document", "reads": ["exhibits", "estimands"], "fn": part_units},
        "part_estimates": {**base, "label": "The estimates as a document", "reads": ["exhibits", "estimands", "estimates"], "fn": part_estimates},
    }
