"""The model calls of the paper-reading half, as Metalens passes.

| pass | pipeline stage | prompt | answer | reads |
|---|---|---|---|---|
| inventory | s06 `extract.py` (per-table mode) | `inventory.md` | `TableInventory`, and `paper` (the title, authors, year, journal and DOI the paper prints: Metalens's addition) | the paper |
| extract_tables | s06 `extract.py` (per-table mode): one call per regression table | `extract_table.md` | `{regressions, tables_failed}` — the `regressions` of a `PaperExtraction` | the paper, `inventory`, the pages of the table as images |
| stated_claims | s09 `stated.py` | `stated_claims_v2.md` + its adapter | the stated-claims file (`StatedClaims` + the checks) | the paper |
| claim_map | s10 `mapping.py` | `claim_map_v1.md` + its addendum | the claim-map file (`ClaimMap` + the checks) | the paper, `stated_claims`, `extract_tables` |

Not ported: `classify` (s05) and `leak_judge` (s14) belong to the re-estimation half, and
`extract_session` (the mode run 3 used) needs an agent with the Write tool; inside Metalens the
extraction is the per-table mode the API backend runs.

What differs from the stage scripts, and is therefore part of each pass's pin (the `metalens.*`
prompt files and `INPUTS_VERSION`): the pipeline hands the model the PDF as a file; a Metalens
pass hands it the PDF's text, page by page, FIRST in the message (so the calls on one paper share
their beginning, which the providers bill at their cached rate), then the stage's own prompt,
unchanged, then the JSON schema of the answer — in the text; the call asks for JSON, it does not
hand the schema to the provider to enforce. The per-table call also shows the model the page
the table is printed on and the next one as images. The answers have the stage scripts' shapes,
so the pipeline's own files can be supplied in place of a call.

A pass function takes the engine's ``ctx`` (``ctx.pages``, ``ctx.text()``, ``ctx.paper``,
``ctx.read(name)``, ``ctx.prompt(name)``, ``ctx.schema()``, ``ctx.call(system, user, schema,
max_tokens=…, pages=[…])``) and returns one JSON object. Nothing here imports the engine: the
pipeline imports this package without it.
"""
from __future__ import annotations

import json
import re

from . import claims as C
from . import text as X

INPUTS_VERSION = "3"            # what the code puts around the prompts: bump it when that changes
MAX_TABLES = 40                 # regression tables of one paper that get a call
TABLE_ATTEMPTS = 3              # as s06: an empty or failed answer for a table is asked for again
TABLE_CUTS = 2                  # … but an answer cut by the output cap only once: a third would cost as much and end the same
CALLS_TABLES = 10               # what a paper's tables are planned at (calls not made are given back)
STATED_PROTOCOL = "stated_claims_v2+ladder+test"
MAP_PROTOCOL = "claim_map_v1+estimand+pointer+derivation"


# ── the request ──────────────────────────────────────────────────────────────────────────────

def plain_schema(schema: dict | None) -> dict | None:
    """The answer's JSON schema as the providers take it: every ``$ref`` written out, the
    ``title`` and ``default`` annotations of the pydantic rendering dropped."""
    if not isinstance(schema, dict):
        return None
    defs = schema.get("$defs") or {}

    def go(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return go(defs.get(str(node["$ref"]).rsplit("/", 1)[-1]) or {})
            return {k: go(v) for k, v in node.items() if k not in ("title", "default", "$defs")}
        if isinstance(node, list):
            return [go(x) for x in node]
        return node
    return go(schema)


PAPER_SCHEMA = {"type": "object", "description": "what the paper prints about itself", "properties": {
    "title": {"type": ["string", "null"]}, "authors": {"type": "array", "items": {"type": "string"}}, "year": {"type": ["integer", "null"]},
    "journal": {"type": ["string", "null"]}, "doi": {"type": ["string", "null"]}}}


def paper_identity(raw) -> dict:
    """The model's ``paper`` object, kept only where it is plausible: a title, names, a year, a
    journal, a DOI of the form 10.x/y."""
    p = raw if isinstance(raw, dict) else {}
    out: dict = {}
    title = " ".join(str(p.get("title") or "").split())
    if 3 <= len(title) <= 400:
        out["title"] = title
    authors = [" ".join(str(a).split()) for a in (p.get("authors") or []) if isinstance(a, str) and a.strip()][:60] if isinstance(p.get("authors"), list) else []
    if authors:
        out["authors"] = authors
    if isinstance(p.get("year"), int) and not isinstance(p.get("year"), bool) and 1800 <= p["year"] <= 2100:
        out["year"] = p["year"]
    journal = " ".join(str(p.get("journal") or "").split())
    if 2 <= len(journal) <= 200:
        out["journal"] = journal
    m = re.search(r"10\.\d{4,9}/[^\s\"<>]+", str(p.get("doi") or ""))
    if m:
        out["doi"] = m.group(0).rstrip(".,;)")
    return out


def message(ctx, task: str, schema: dict | None) -> str:
    """The paper's text, the note on how it is given, the stage's prompt, the schema."""
    return (ctx.text() + ctx.prompt("paper") + task + ctx.prompt("answer")
            + "```json\n" + json.dumps(schema, ensure_ascii=False, separators=(",", ":")) + "\n```\n")


def _cut(exc: Exception) -> bool:
    return type(exc).__name__ == "Truncated"


def ask(ctx, task: str, *, need: str, max_tokens: int | None = None, pages: list[int] | None = None, tries: int = 2, schema: dict | None = None) -> dict:
    """One answer to the stage's prompt: a JSON object that holds the list ``need`` (the tables,
    the regressions, the claims). The schema is given in the text, not as a parameter of the
    call: enforced by the provider it made the first model tried leave the optional lists out or
    repeat a string up to the output cap (run of 2 Dec 2026). An answer that is not such an
    object is asked for again; one cut by the output cap is raised as it is."""
    system = ctx.prompt("system")
    user = message(ctx, task, schema or plain_schema(ctx.schema()))
    kw = {"pages": pages} if pages else {}
    last = "no answer"
    for _ in range(max(1, tries)):
        try:
            ans = ctx.call(system, user, None, max_tokens=max_tokens, **kw)
        except ValueError as exc:                                  # not a JSON object
            last = str(exc)[:120]
            continue
        if not isinstance(ans.get(need), list):
            last = f"the answer has no list {need!r}"
            continue
        return ans
    raise RuntimeError(f"bad answer ({last})")


def paper_key(ctx) -> str:
    """What stands for the article id inside a regression id: the PDF's file name when it reads
    like one (``aer_102_2_12.pdf``), else ``p`` and the first ten characters of the PDF's hash."""
    stem = re.sub(r"\.pdf$", "", str((ctx.paper or {}).get("filename") or ""), flags=re.I)
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,39}", stem) and "::" not in stem:
        return stem
    return "p" + str(getattr(ctx, "pdf_sha256", "") or "")[:10]


# ── the passes ───────────────────────────────────────────────────────────────────────────────

def inventory(ctx) -> dict:
    """Every numbered table of the paper, with the PDF page its caption is on (``pdf_page``),
    and what the paper prints about itself (``paper``: title, authors, year, journal, DOI) — the
    stage's answer has no such field; a paper that arrives as a bare PDF has no other source."""
    schema = plain_schema(ctx.schema()) or {"type": "object", "properties": {}}
    schema = {**schema, "properties": {**(schema.get("properties") or {}), "paper": PAPER_SCHEMA}}
    out = ask(ctx, ctx.prompt("task") + ctx.prompt("identity"), need="tables", max_tokens=ctx.max_tokens, schema=schema)
    tables = [t for t in out.get("tables") or [] if isinstance(t, dict) and str(t.get("table_number") or "").strip()]
    at = X.locate_tables(X.Pages(ctx.pages), tables)
    for t in tables:
        t["pdf_page"] = at.get(str(t["table_number"]).strip())
    return {"tables": tables, "paper": paper_identity(out.get("paper"))}


def extract_tables(ctx) -> dict:
    """One call per regression table of the inventory; the regressions of all of them."""
    inv = ctx.read("inventory")
    art = paper_key(ctx)
    pages = X.Pages(ctx.pages)
    stubs = [t for t in inv.get("tables") or [] if isinstance(t, dict) and t.get("is_regression_table")]
    at = X.locate_tables(pages, inv.get("tables") or [])               # a supplied inventory carries no pdf_page
    regressions: list[dict] = []
    failed: dict[str, str] = {}
    done: list[dict] = []
    for stub in stubs[:MAX_TABLES]:
        num = str(stub.get("table_number") or "").strip()
        slug = X.table_slug(num)
        p = at.get(num)
        shown = [q for q in (p, p + 1) if 1 <= q <= pages.n] if p else []
        task = (ctx.prompt("task").replace("{TABLE_NUMBER}", num).replace("{TABLE_TITLE}", str(stub.get("table_title") or ""))
                .replace("{PAGE}", str(stub.get("page") or "")).replace("{ARTID}", art).replace("{TABLE_SLUG}", slug))
        if shown:
            task += ctx.prompt("images")
        got, why, cuts = None, "no answer", 0
        for attempt in range(1, TABLE_ATTEMPTS + 1):
            try:
                ans = ask(ctx, task, need="regressions", max_tokens=ctx.max_tokens, pages=shown, tries=1)
            except Exception as exc:                                    # noqa: BLE001 - one table's failure costs that table, not the paper
                why = "the answer was cut by the output cap" if _cut(exc) else str(exc)[:160]
                ctx.log(f"{num}: attempt {attempt} failed ({why})")
                cuts += _cut(exc)
                if cuts >= TABLE_CUTS:
                    break
                continue
            rs = [r for r in ans.get("regressions") or [] if isinstance(r, dict)]
            # the inventory said this table reports regressions, so an empty answer is a silent
            # truncation far more often than a finding: ask again before believing it
            if ans.get("is_regression_table", True) and not rs and attempt < TABLE_ATTEMPTS:
                why = "the inventory expected regressions, the answer had none"
                ctx.log(f"{num}: {why}; asked again")
                continue
            got = ans
            break
        if got is None:
            failed[num] = why
            continue
        rs = [r for r in got.get("regressions") or [] if isinstance(r, dict)]
        for r in rs:
            rid = str(r.get("regression_id") or "")
            if not rid.startswith(art + "::"):
                rid = f"{art}::{rid.split('::', 1)[1]}" if rid.count("::") >= 3 else f"{art}::{rid or slug + '::_::C?'}"
            r["regression_id"] = rid
            for k in ("table_number", "table_title", "page"):
                if not r.get(k):
                    r[k] = stub.get(k)
        regressions.extend(rs)
        done.append({"table_number": num, "is_regression_table": bool(got.get("is_regression_table", True)), "n_regressions": len(rs),
                     "pdf_page": p, "pages_shown": shown})
    for stub in stubs[MAX_TABLES:]:
        failed[str(stub.get("table_number") or "")] = f"beyond the first {MAX_TABLES} regression tables of a paper"
    return {"artid": art, "regressions": regressions, "tables_failed": sorted(failed), "failures": failed, "tables": done,
            "paper": inv.get("paper") if isinstance(inv.get("paper"), dict) else {}}


def stated_claims(ctx) -> dict:
    """What the paper says it found: the abstract decides, the introduction refines; then the
    stage's own checks (anchors against the abstract, every quotation against the paper)."""
    doc = ask(ctx, ctx.prompt("task") + ctx.prompt("adapter"), need="claims", max_tokens=ctx.max_tokens)
    doc["claims"] = [c for c in doc.get("claims") or [] if isinstance(c, dict)]
    for c in doc["claims"]:
        c["evidence"] = [e for e in c.get("evidence") or [] if isinstance(e, dict)]
        if not isinstance(c.get("anchor"), dict):
            c["anchor"] = None
    doc["protocol"] = STATED_PROTOCOL
    return C.finalise_stated(doc, C.pages_norm(ctx.pages))


def claim_map(ctx) -> dict:
    """From what the paper says to what its tables show: for every stated edge or comparison the
    regression columns that test it, each with the coefficient row, the estimand and whether the
    text points to it; then the stage's own checks."""
    stated = ctx.read("stated_claims")
    extraction = ctx.read("extract_tables")
    regs = extraction.get("regressions") or []
    want = [c for c in stated.get("claims") or [] if c.get("type") in ("edge", "comparison")]
    head = {"protocol": MAP_PROTOCOL, "stated_fingerprint": C.fingerprint(stated), "n_results": len(regs)}
    if not want:
        return {**head, "claims": [], "not_applicable": "the paper states no edge or comparison claim to map", "checks": {"problems": [], "warnings": []}}
    if not regs:
        claims = [{"id": c["id"], "introduction_evidence": [], "matches": [], "confidence": None,
                   "unmatched_reason": "no regression table was extracted from this paper"} for c in want]
    else:
        if len(regs) > C.MAX_REGRESSIONS:
            raise ValueError(f"{len(regs)} regressions; a paper above {C.MAX_REGRESSIONS} needs the result list in slices, which is not built")
        ans = ask(ctx, C.map_request(ctx.prompt("task") + ctx.prompt("addendum"), stated, extraction), need="claims", max_tokens=ctx.max_tokens)
        claims = [c for c in ans.get("claims") or [] if isinstance(c, dict)]
        for c in claims:
            c["matches"] = [m for m in c.get("matches") or [] if isinstance(m, dict)]
            c["introduction_evidence"] = [e for e in c.get("introduction_evidence") or [] if isinstance(e, dict)]
    doc = {**head, "claims": claims}
    doc["checks"] = C.validate_map(doc, stated, extraction, C.pages_norm(ctx.pages))
    return doc


def registrations() -> dict[str, dict]:
    around = {"system": "prompts/metalens.system.md", "paper": "prompts/metalens.paper_as_text.md", "answer": "prompts/metalens.answer.md"}
    base = {"kind": "pass", "k_ok": False, "inputs_version": INPUTS_VERSION, "calls_per_paper": 1}
    return {
        "inventory": {**base, "label": "Table inventory", "prompts": {**around, "task": "prompts/inventory.md", "identity": "prompts/metalens.paper_identity.md"},
                      "schema": "schemas/inventory.schema.json", "max_tokens": 8_000, "fn": inventory},
        "extract_tables": {**base, "label": "Regression tables, one call per table",
                           "prompts": {**around, "task": "prompts/extract_table.md", "images": "prompts/metalens.table_images.md"},
                           "schema": "schemas/extract_table.schema.json", "reads": ["inventory"], "ids": ["regressions[].regression_id"],
                           "calls_per_paper": CALLS_TABLES, "max_tokens": 60_000, "fn": extract_tables},
        "stated_claims": {**base, "label": "Stated claims", "prompts": {**around, "task": "prompts/stated_claims_v2.md", "adapter": "prompts/stated_claims_v2.adapter.md"},
                          "schema": "schemas/stated_claims.schema.json", "ids": ["claims[].id"], "max_tokens": 16_000, "fn": stated_claims},
        "claim_map": {**base, "label": "Claims to regression results", "prompts": {**around, "task": "prompts/claim_map_v1.md", "addendum": "prompts/claim_map_v1.addendum.md"},
                      "schema": "schemas/claim_map.schema.json", "reads": ["stated_claims", "extract_tables"],
                      "refs": [{"path": "claims[].id", "to": "stated_claims:claims[].id"},
                               {"path": "claims[].matches[].regression_id", "to": "extract_tables:regressions[].regression_id"}],
                      "max_tokens": 32_000, "fn": claim_map},
    }
