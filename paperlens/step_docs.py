"""One step of a workflow, explained to a reader of the workflow's public page: what it does, how
it works, the prompt it sends to the model and the Python it runs — what the page shows under
the diagram when a step is clicked. Everything is read from the declaration and the registries
(presets, chains, checks, review templates); nothing here runs a step, and only code a workflow
names through a registry is ever shown."""
from __future__ import annotations

import inspect
import textwrap
from pathlib import Path

import psycopg

from . import chains, checks, presets, templates
from . import workflow_spec as ws

_REPO = Path(__file__).resolve().parent.parent          # the folder that holds the paperlens package
_TIMES = {1: "once", 2: "twice", 3: "three times", 4: "four times", 5: "five times"}
_SEVERITY = {"error": "an error", "warn": "a warning", "info": "a note"}

PURPOSE = {
    "audit": "It is an audit: how often the reviewers agree with the extraction is recorded and shown as the workflow's stamp.",
    "routed": "It covers only the papers a rule sent on as uncertain, so its results never count towards the stamp.",
    "monitor": "It is a monitor: a draw of each run's new papers that adds to the stamp and holds nothing.",
    "calibrate": "It measures how often the coders agree with each other on the same units.",
    "adjudicate": "It settles the units on which the coders of an earlier review disagreed.",
}
_DEFAULT_WHAT = {
    "extract": "Reads each paper into records with the fields the preset declares.",
    "agent": "Reads each paper into records with the fields the preset declares.",
    "review": "A person looks at the data before it counts as checked.",
    "release": "Makes a numbered version of the data that can be cited.",
    "derive": "Builds a table across all papers from the records.",
    "vocabulary": "Groups the wordings the papers use for the same thing into shared concepts.",
    "pages": "Writes a page of text per topic from the dataset's own records.",
    "crosscheck": "Checks two datasets that read the same papers against each other.",
    "loop": "Repeats an extraction for the papers a check still finds problems in.",
}


def _join(names: list[str]) -> str:
    names = [n for n in names if n]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else ""


def _sentence(text: str | None) -> str:
    """A help text as a sentence: its first letter raised, a full stop at the end."""
    t = " ".join(str(text or "").split())
    if not t:
        return ""
    return t[0].upper() + t[1:] + ("" if t[-1] in ".!?" else ".")


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text and not text[:2].isupper() else text


def _helpers(fn) -> list:
    """The functions of the same file that ``fn`` uses, directly or through one another, in the
    order the file defines them: a registered function is often a few lines that hand on to these."""
    mod = inspect.getmodule(fn)
    if mod is None:
        return []

    def names(code) -> set[str]:
        out = set(code.co_names)
        for c in code.co_consts:
            if inspect.iscode(c):
                out |= names(c)
        return out

    seen, queue = {fn}, [fn]
    while queue:
        for n in names(queue.pop().__code__):
            g = getattr(mod, n, None)
            if inspect.isfunction(g) and g.__module__ == mod.__name__ and g not in seen:
                seen.add(g); queue.append(g)
    return sorted(seen - {fn}, key=lambda g: g.__code__.co_firstlineno)


def _source(fn, title: str, *, note: str | None = None, source_url: str | None = None) -> dict | None:
    """A registered function's own source, then the functions of the same file it uses, with
    where they live in the repository. None when the source cannot be read (a lambda in a table,
    a built-in, a module shipped without its file)."""
    try:
        fn = inspect.unwrap(fn)
        if getattr(fn, "__name__", "") == "<lambda>":
            return None
        lines, start = inspect.getsourcelines(fn)
        path = Path(inspect.getsourcefile(fn) or "").resolve()
    except (OSError, TypeError):
        return None
    text = textwrap.dedent("".join(lines)).rstrip() + "\n"
    helpers = []
    for g in _helpers(fn):
        try:
            helpers.append(textwrap.dedent(inspect.getsource(g)).rstrip() + "\n")
        except (OSError, TypeError):
            continue
    if helpers:
        text += "\n\n# ── the functions of the same file it uses ──\n\n" + "\n\n".join(helpers)
    try:
        rel = path.relative_to(_REPO).as_posix()
    except ValueError:
        rel = None                                        # a chain installed beside the engine: no place in this repository
    return {"title": title, "name": f"{fn.__module__}.{getattr(fn, '__qualname__', fn.__name__)}", "note": note,
            "file": rel or path.name, "line": start, "n_helpers": len(helpers), "source": text,
            "url": f"{source_url.rstrip('/')}/blob/main/{rel}#L{start}" if source_url and rel else None}


def check_callable(reg: dict):
    """The function a registered check runs: ``source`` (``module:function``) where the table
    holds only a deferring lambda, else its ``fn``."""
    src = reg.get("source")
    if isinstance(src, str) and ":" in src:
        import importlib
        mod, _, name = src.partition(":")
        return getattr(importlib.import_module(mod), name, None)
    return reg.get("fn")


def _settings(params: dict | None) -> str | None:
    items = [f"{k} = {v}" for k, v in (params or {}).items() if isinstance(v, (int, float, str, bool))]
    return f"Settings: {', '.join(items)}." if items else None


def _preset_info(conn, pin: str | None, can_read) -> dict | None:
    if not pin:
        return None
    base = ws.preset_base(pin)
    meta = presets.get(base, conn) if can_read(base) else None
    meta = meta if isinstance(meta, dict) else {}
    return {"id": base, "pin": pin, "title": meta.get("title") or base, "url": f"/preset?id={base}",
            "tagline": meta.get("tagline") or meta.get("description"), "readable": bool(meta)}


def _extract(conn, st: dict, name, can_read) -> dict:
    preset = _preset_info(conn, st.get("preset"), can_read)
    into = f" in the {st['dataset']} dataset" if st.get("dataset") else ""
    prompts: list[dict] = []
    if st.get("source") == "supplied":
        how = ["No model is called in this step.",
               "The records are made elsewhere and uploaded together with the PDF.",
               f"They are checked against the preset's fields and stored{into}."]
    else:
        k = int(st.get("k") or 1)
        previous = list((st.get("input") or {}).get("previous") or [])
        how = [f"The model reads the answers of {_join([name(p) for p in previous])} instead of the paper, with the preset's prompt."
               if previous else f"Each paper's PDF is sent to the model with the preset's prompt{'' if k == 1 else ', ' + _TIMES.get(k, f'{k} times')}."]
        if k > 1:
            ident = _join(list((st.get("vote") or {}).get("identity") or []))
            how.append(f"The {k} readings are merged into one by a vote{f': entries are matched on {ident}' if ident else ''}, and each field is filled by its rule.")
        how.append(f"The answer is checked against the preset's fields and stored as the paper's records{into}.")
        text = presets.prompt_for(preset["id"], conn=conn) if preset and preset["readable"] else None
        if text:
            prompts.append({"title": "Prompt", "note": "the preset's prompt as it is now, with its default settings", "text": text})
    return {"what": (preset or {}).get("tagline"), "how": how, "prompts": prompts, "code": [], "preset": preset}


def _pass(st: dict, name, source_url) -> dict:
    code = str(st.get("pass") or "").partition("@")[0]
    e = chains.get(code) or {}
    reads = [name(r) for r in st.get("reads") or []]
    prompts = []
    for pname, rel in (e.get("prompts") or {}).items():
        if str(rel).endswith(".json"):                    # the shape of an answer, pinned with the prompts; not a prompt
            continue
        try:
            prompts.append({"title": f"Prompt: {pname.replace('_', ' ')}", "note": None, "text": chains.prompt_text(code, pname)})
        except (KeyError, OSError):
            continue
    calls = int(e.get("calls_per_paper") or 1)
    k = int(st.get("k") or 1)
    how = ["It runs once per paper" + (f", after {_join(reads)}, whose results it reads." if reads else "."),
           f"The code builds the request from the paper's text{' and those results' if reads else ''}, calls the model"
           f"{'' if calls == 1 else ' several times'} with the prompt{'s' if len(prompts) > 1 else ''} below and stores the answer"
           f"{'' if calls == 1 else f' ({calls} calls per paper are planned)'}."]
    out_code = [c for c in [_source(e.get("fn"), f"Python: {code}", source_url=source_url)] if c] if e else []
    if k > 1:
        m = chains.get(str(st.get("match") or "")) if st.get("match") else None
        how.append(f"Each paper is read {_TIMES.get(k, f'{k} times')}." + (f" The readings are then combined: {_lower_first(m['label'])}." if m else ""))
        if m:
            src = _source(m.get("fn"), f"Python: {m['id']}", note="combines the readings", source_url=source_url)
            if src:
                out_code.append(src)
    how.append("A result made earlier from the same paper, prompt and model is used again without a new call.")
    return {"what": e.get("label"), "how": how, "prompts": prompts, "code": out_code, "preset": None}


def _compute(conn, st: dict, name, can_read, source_url) -> dict:
    e = chains.get(str(st.get("fn") or "")) or {}
    reads = [name(r) for r in st.get("reads") or []]
    preset = _preset_info(conn, st.get("preset"), can_read)
    how = ["It is code without a model call and runs once per paper."]
    if reads:
        how.append(f"It reads the results of {_join(reads)}.")
    if preset:
        into = f" in the {st['dataset']} dataset" if st.get("dataset") else ""
        how.append(f"It writes one document per paper{into}, with the fields the preset {preset['title']} declares.")
    elif st.get("edits"):
        how.append(f"It changes {_join(list(st.get('writes') or [])) or 'fields'} on the documents of {name(st['edits'])}. Every change is logged, like a person's correction.")
    how += [s for s in [_settings(st.get("params"))] if s]
    src = _source(e.get("fn"), f"Python: {st.get('fn')}", source_url=source_url) if e else None
    return {"what": e.get("label"), "how": how, "prompts": [], "code": [src] if src else [], "preset": preset}


def check_text(st: dict) -> str | None:
    """A check step in two sentences: the registered check's description (else its label)."""
    reg = checks.REGISTRY.get(st.get("check")) or {}
    return reg.get("description") or (_sentence(reg.get("label")) or None)


def _check(st: dict, name, source_url) -> dict:
    reg = checks.REGISTRY.get(st.get("check")) or {}
    over = [name(o) for o in st.get("over") or []]
    sev = _SEVERITY.get(st.get("severity") or "error", "an error")
    how = [f"It is code without a model call and runs over {_join(over) or 'the records'}."]
    if reg.get("needs_companion"):
        how.append("It also reads the tables dataset of the same papers.")
    how.append({"flag": f"A finding that is at least {sev} puts the record in front of a reviewer before the release.",
                "fail": f"A finding that is at least {sev} stops the run."}.get(
                    st.get("on_fail"), "What it finds is noted on the record for the reviewer to see. It holds nothing and changes no value."))
    how += [s for s in [_settings(st.get("params"))] if s]
    fn = check_callable(reg) if reg else None
    src = _source(fn, f"Python: {st.get('check')}", source_url=source_url) if fn else None
    out = {"what": check_text(st), "contains": checks.contains(st), "how": how, "prompts": [], "code": [src] if src else [], "preset": None}
    rules = (st.get("params") or {}).get("rules") if st.get("check") == "rules" else None
    if rules:
        out["rules"] = rules
    return out


def _review(st: dict, name) -> dict:
    rv = ws.review_of(st)
    paper = rv.get("unit") == "paper"
    things = "papers" if paper else "records"
    filt = " that meets the step's filter" if rv.get("where") else ""
    if rv.get("unit") == "row":
        table = rv.get("table") or "a table"
        per = int(rv.get("per_paper") or 1)
        among = " among those that meet the step's filter" if rv.get("where") else ""
        who = (f"For each paper, {'one row' if per == 1 else f'{per} rows'} of its {table} table {'is' if per == 1 else 'are'} drawn at random{among} and shown to a person."
               if rv.get("mode") == "sample" else f"A person looks at every row of the {table} table{filt}.")
    elif rv.get("mode") == "sample":
        size = f"{rv['n']} {things}" if rv.get("n") is not None else f"{round(100 * (rv.get('share') or 0))}% of the {things}"
        strata = _join(list(rv.get("stratify") or []))
        who = f"A person looks at a random sample of {size}{f', spread across {strata}' if strata else ''}."
    else:
        who = f"A person looks at every {'paper' if paper else 'record'}{filt}."
    how = [who]
    over = [name(o) for o in st.get("over") or []]
    if len(over) > 1:
        how.append(f"The data of {_join(over)} are shown together, paper by paper.")
    elif over:
        how.append(f"What is reviewed is the data of {over[0]}.")
    n = rv.get("coders")
    if n:
        how.append("Each paper goes to one coder." if n == 1 else f"Each paper goes to {n} coders.")
    tpl = templates.get(rv.get("template")) if rv.get("template") else None
    if rv.get("template"):
        title = ((tpl or {}).get("meta") or {}).get("title") or rv["template"]
        how.append(f"What the coder is asked comes from the review template {title}.")
    if rv.get("purpose") in PURPOSE:
        how.append(PURPOSE[rv["purpose"]])
    how.append({"next": "The run waits here until this review is done.",
                "none": "It holds nothing: the run and the release go on."}.get(rv.get("blocks"), "The release waits until this review is done."))
    return {"what": None, "how": how, "prompts": [], "code": [], "preset": None}


def _derive(st: dict, name) -> dict:
    over = st.get("over")
    how = [f"It builds one table across all papers from the records of {name(over) if isinstance(over, str) else 'the dataset'}."]
    prompts = []
    for c in st.get("calls") or []:
        if not isinstance(c, dict):
            continue
        if c.get("kind") == "llm":
            how.append(f"A model call ({c.get('id')}) with the prompt below.")
            text = (c.get("prompt") or {}).get("text") if isinstance(c.get("prompt"), dict) else None
            if text:
                prompts.append({"title": f"Prompt: {c.get('id')}", "note": None, "text": text})
        else:
            by = _join(list(c.get("by") or []))
            how.append(f"A fixed rule without a model ({c.get('id')}: {c.get('op') or c.get('kind')}{f' by {by}' if by else ''}).")
    how.append("The result is a draft. It becomes part of the data when a person has reviewed and committed it.")
    return {"what": None, "how": how, "prompts": prompts, "code": [], "preset": None}


def _other(st: dict, name) -> dict:
    kind = st.get("kind")
    if kind == "release":
        gate = [name(g) for g in st.get("gate") or []]
        how = ["A release freezes the data as it is, under a version number."]
        if gate:
            how.append(f"It waits until {gate[0]} is up to date and its reviews are done." if len(gate) == 1
                       else f"It waits until {_join(gate)} are up to date and every review among them is done.")
    elif kind == "vocabulary":
        how = [f"A model call proposes concepts for the distinct values of {st.get('column') or 'a column'}.",
               "The owner reviews and commits them; from then on every value is mapped to its concept by a fixed rule."]
    elif kind == "pages":
        how = [f"One model call per page writes it from the records that belong to its topic ({st.get('group') or 'the group'}, by {st.get('keyed_by') or 'its key'}).",
               "Every section lists the records it was written from, and an update is reviewed as a change to the page before."]
    elif kind == "crosscheck":
        how = ["Every table result a claim cites is looked up in the transcribed regression tables of the same paper.",
               "The printed coefficient must agree; where it does not, the claim is marked for the reviewer."]
    elif kind == "loop":
        until = (st.get("until") or {}).get("check")
        how = [f"After {_join([name(s) for s in st.get('steps') or []]) or 'its steps'} ran, the findings of {name(until) if until else 'its check'} are read.",
               f"For the papers it still finds problems in, the extraction runs again with the findings added to the prompt, at most {st.get('max_iterations') or 1} times."]
    else:
        how = []
    return {"what": None, "how": how, "prompts": [], "code": [], "preset": None}


def describe(conn: psycopg.Connection, spec: dict, step_id: str, *, can_read_preset=None, source_url: str | None = None) -> dict | None:
    """``{id, kind, label, what, how: [sentence], prompts: [{title, note, text}], code: [{title,
    name, note, file, line, source, url}], preset: {id, pin, title, url} | None, contains?, rules?}``
    (``contains``: what a check looks at, one line each) for one
    step of ``spec``; None when it has no such step. ``can_read_preset(preset_id)`` says whether
    the viewer may read a preset (a private personal preset shows no prompt); ``source_url`` is
    the repository the code links point into."""
    steps = ws.steps_by_id(spec)
    st = steps.get(step_id)
    if st is None:
        return None
    can_read = can_read_preset or (lambda _pid: True)
    name = lambda sid: (steps.get(sid) or {}).get("label") or str(sid)   # noqa: E731
    kind = st.get("kind")
    if kind in ("extract", "agent"):
        body = _extract(conn, st, name, can_read)
    elif kind == "pass":
        body = _pass(st, name, source_url)
    elif kind == "compute":
        body = _compute(conn, st, name, can_read, source_url)
    elif kind == "check":
        body = _check(st, name, source_url)
    elif kind == "review":
        body = _review(st, name)
    elif kind == "derive":
        body = _derive(st, name)
    else:
        body = _other(st, name)
    # what it does: a check's registered description first (written for a reader), else the
    # workflow's own words about the step, else what its preset or its code says, else the kind's
    what = body["what"] if kind == "check" and body["what"] else (st.get("help") or body["what"] or _DEFAULT_WHAT.get(kind))
    return {"id": st["id"], "kind": kind, "label": st.get("label") or st["id"], "what": _sentence(what), **{k: v for k, v in body.items() if k != "what"}}
