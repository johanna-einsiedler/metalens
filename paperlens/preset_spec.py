"""Declarative presets (format 2): load, validate, hash, and render.

ONE document describes an extraction task end to end — what to ask the model for, what
comes back, and how a coder verifies it:

  * ``meta``        — title / tagline / description / mode / hidden          (metadata)
  * ``prompt``      — the author's task instructions (+ typed ``${params}``) and which
                      structural sections the SYSTEM generates from the declaration
  * ``paper``       — fields extracted once per paper  → ``paper_metadata.<name>``
  * ``entries``     — the per-entry array (its key, fields, and one level of ``children``
                      sub-entry arrays)                                       (structure)
  * ``confidence``  — named groups with a scope (paper / entry / child) the model rates
  * ``display``     — tabs, layouts, triage: how the review UI lays the result out

File presets are ``paperlens/presets/<id>.json`` with a sibling ``<id>.prompt.md``
(``prompt.file``); DB presets store the identical *normalised* document (``prompt.file``
inlined into ``prompt.text``). Nothing in here touches the database.

The generated prompt sections and the review UI read the SAME declaration, so they can
no longer disagree — which is the whole point of the format.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import string
import sys
from pathlib import Path
from typing import Any

PRESETS_DIR = Path(__file__).parent / "presets"
FORMAT = 2

FIELD_TYPES = ("string", "text", "integer", "number", "boolean", "enum", "multi", "list", "table")
CODED_TYPES = frozenset({"enum", "multi", "boolean"})   # values the model assigns, not quotes
SCALAR_TYPES = ("string", "text", "integer", "number", "boolean", "enum", "multi", "list")
PARAM_TYPES = ("string", "text", "integer", "number", "boolean", "list", "table")
CONF_SCOPES = ("paper", "entry", "child")
GENERATED_SECTIONS = ("paper_metadata", "output_schema", "evidence", "confidence", "return_format")
# A follow-up preset reads earlier outputs instead of the paper (a workflow step with
# ``input.previous``): its prompt says ``${previous}``, and its generated sections are these
# (``evidence`` = the by-reference rules, ``previous`` = the earlier outputs, filled at run time).
FOLLOWUP_SECTIONS = ("output_schema", "evidence", "return_format", "previous")
EVIDENCE_BY_KIND = {          # what each kind of thing may declare
    "scalar": ("value", "row", "none"),
    "table": ("table", "row", "none"),
    "entries": ("row", "none"),
    "child": ("row", "table", "none"),
}
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,63}$")
# a field may not be called any of these — they are structural keys of the output
RESERVED_NAMES = frozenset({"evidence", "confidence", "extraction_confidence", "_table", "_value"})
# the entries array may not shadow a top-level structural key
RESERVED_ENTRY_KEYS = frozenset({"paper_metadata", "evidence", "confidence", "extraction_confidence",
                                 "metric", "notes", "schema_version"})
# always present in paper_metadata, whatever the preset declares
IDENTITY_FIELDS = (
    ("title", "string", "the full paper title verbatim (required — never an empty string)"),
    ("doi", "string", "the DOI (e.g. \"10.1037/abc.0000123\") if printed anywhere; else null"),
    ("year", "integer", "publication year as an integer; else null"),
    ("authors", "list", "the author list in printed order, one string per author; else null"),
    ("journal", "string", "the full venue / journal name; else null"),
)

_ALLOWED_KEYS = {
    "root": {"format", "id", "version", "meta", "prompt", "paper", "entries", "confidence", "display", "card"},
    "meta": {"title", "tagline", "description", "mode", "hidden", "brands", "source_url", "update",
             "authors", "keywords", "license", "related", "evaluated_with", "workflow", "part_of", "tested"},
    "prompt": {"file", "text", "params", "generate"},
    "param": {"type", "label", "help", "default", "columns", "numbered", "empty", "block"},
    "paper": {"fields"},
    "entries": {"key", "label", "help", "cardinality", "id_field", "title", "evidence", "fields", "children"},
    "child": {"key", "label", "help", "title", "evidence", "layout", "fields"},
    "field": {"name", "label", "type", "help", "required", "range", "options", "allow_other",
              "columns", "evidence", "confidence", "verbatim", "display", "lead", "inline"},
    "column": {"name", "label", "type", "help", "required", "range", "options", "allow_other", "verbatim"},
    "confidence": {"levels", "notes", "groups"},
    "group": {"id", "label", "scope", "help"},
    "display": {"tabs", "entries", "grid_rows", "triage", "paper_panel", "locate", "audit", "citation_flash", "analysis", "review",
                "inline_evidence", "sheet", "hidden"},
    # sheet: a table field of the entries drawn as the printed table it transcribes
    "sheet": {"field", "row_label", "row_index", "col_index", "column_label", "value", "row_type", "refers_to", "numeric", "stars",
              "column", "header", "caption", "group", "panel", "target"},
    "tab": {"id", "label", "fields"},
    # a stage of the staged review layout: the fields of ONE level, and what may be copied between rows
    "stage": {"id", "label", "help", "paper_fields", "fields", "child", "child_fields", "children", "copy_from_sibling", "auto_id", "accept_rows", "match", "link", "inline", "evidence", "sections"},
    "section": {"label", "help", "fields"},
    "link": {"child", "field", "value", "label", "when", "skip_when"},
    "stage_child": {"key", "fields"},
    "copy": {"when", "fields", "child"},
    "accept": {"from", "child", "id_column", "id_field", "verdict_column", "accepted", "task_column", "lookup", "group_by", "skip_fields"},
    "lookup": {"table", "key_column", "take_column", "into_field"},
    "match": {"table", "columns"},
    "match_col": {"from", "value", "label", "skip_when"},
    "auto_id": {"field", "first", "next", "first_values"},
    # the card: a curated preset's own documentation page, and who to credit for the preset
    "card": {"file", "text"},
    "author": {"family", "given", "orcid", "affiliation"},
    "related": {"kind", "title", "doi", "url", "id", "role"},
    "evaluated": {"model", "mode", "note"},
}
RUN_MODES = ("extraction", "agent", "import")

# what a card may relate the preset to (papers describing or using it, its preregistration,
# supplements, code, dashboards, a companion preset, its funding)
RELATED_KINDS = ("paper", "preregistration", "supplement", "repository", "dashboard", "website", "preset", "funding")
ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")


class SpecError(ValueError):
    """A preset document that failed validation; ``errors`` lists every problem."""

    def __init__(self, errors: list[str], preset_id: str | None = None):
        self.errors = list(errors)
        self.preset_id = preset_id
        head = f"preset {preset_id!r}: " if preset_id else "preset: "
        super().__init__(head + "; ".join(self.errors[:6]) + (" …" if len(self.errors) > 6 else ""))


# ── small helpers ─────────────────────────────────────────────────────────────

def format_key(name: str) -> str:
    """``factor_loadings`` → ``Factor Loadings`` (the label a field gets when it has none;
    mirrors grammar.js formatKey so the prompt and the UI agree)."""
    return re.sub(r"\b\w", lambda m: m.group(0).upper(), str(name).replace("_", " "))


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _read_sibling(name: str, base_dir: Path, *, what: str = "prompt.file") -> str:
    """Read a file next to the preset JSON, refusing anything outside the preset's own directory
    (a bundled preset's siblings live in ``PRESETS_DIR``; a preset loaded from
    ``PAPERLENS_PRESET_DIRS`` or a deposited bundle keeps its files beside it)."""
    candidate = (Path(base_dir) / name).resolve()
    try:
        candidate.relative_to(Path(base_dir).resolve())
    except ValueError:
        raise SpecError([f"{what} {name!r} is outside the preset's directory"])
    try:
        return candidate.read_text(encoding="utf-8")
    except OSError as e:
        raise SpecError([f"{what} {name!r} could not be read: {e}"])


def _collapse_blank_lines(text: str) -> str:
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip("\n") + "\n"


# ── loading / normalising ─────────────────────────────────────────────────────

def is_v2(doc: Any) -> bool:
    return isinstance(doc, dict) and doc.get("format") == FORMAT


def load_file(path: Path) -> dict:
    """Parse one ``<id>.json`` into a validated, normalised spec (prompt inlined)."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise SpecError([f"cannot read {Path(path).name}: {e}"])
    if not is_v2(doc):
        raise SpecError([f"{Path(path).name} is not a format-{FORMAT} preset"])
    return normalize(doc, base_dir=Path(path).parent)


def load_dir(directory: Path = PRESETS_DIR) -> dict[str, dict]:
    """Every valid format-2 preset directly under ``directory`` (sub-folders are not
    globbed). Invalid files are reported on stderr and skipped, never fatal."""
    out: dict[str, dict] = {}
    if not directory.is_dir():
        return out
    for path in sorted(directory.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"[presets] skipping {path.name}: {e}", file=sys.stderr, flush=True)
            continue
        if not is_v2(raw):
            continue                      # legacy files are the facade's business
        try:
            spec = normalize(raw, base_dir=path.parent)
        except SpecError as e:
            print(f"[presets] skipping {path.name}: {e}", file=sys.stderr, flush=True)
            continue
        if spec["id"] in out:
            print(f"[presets] duplicate id {spec['id']!r} in {path.name}; ignoring",
                  file=sys.stderr, flush=True)
            continue
        out[spec["id"]] = spec
    return out


def _default_evidence(field: dict) -> str:
    return "table" if field.get("type") == "table" else "value"


def _norm_field(f: dict, *, column: bool = False) -> dict:
    out = dict(f)
    out.setdefault("type", "string")
    out.setdefault("label", format_key(out.get("name", "")))
    out.setdefault("required", False)
    if not column:
        out.setdefault("evidence", _default_evidence(out))
        if out["type"] == "table":
            out["columns"] = [_norm_field(c, column=True) for c in (out.get("columns") or [])]
    return out


def normalize(doc: dict, base_dir: Path | None = None) -> dict:
    """Deep-copy, inline ``prompt.file``, fill every default, validate. Raises SpecError.
    The result is the ONE shape every other function in this module reads."""
    spec = copy.deepcopy(doc)
    spec.setdefault("version", 1)
    spec.setdefault("meta", {})
    spec["meta"].setdefault("mode", "extraction")
    spec["meta"].setdefault("hidden", False)
    prompt = spec.setdefault("prompt", {})
    if prompt.get("file") and not prompt.get("text"):
        if base_dir is None:
            raise SpecError([f"prompt.file {prompt['file']!r} given but no base directory to read it from"],
                            spec.get("id"))
        prompt["text"] = _read_sibling(prompt["file"], Path(base_dir))
    prompt.pop("file", None)
    card = spec.get("card")
    if isinstance(card, dict):                   # the card text travels like the prompt text
        if card.get("file") and not card.get("text"):
            if base_dir is None:
                raise SpecError([f"card.file {card['file']!r} given but no base directory to read it from"],
                                spec.get("id"))
            card["text"] = _read_sibling(card["file"], Path(base_dir), what="card.file")
        card.pop("file", None)
    prompt.setdefault("params", {})
    for pname, pdecl in list(prompt["params"].items()):
        if not isinstance(pdecl, dict):             # shorthand: a bare default value
            pdecl = {"default": pdecl}
        pdecl.setdefault("type", _param_type_from_default(pdecl.get("default")))
        pdecl.setdefault("label", format_key(pname))
        pdecl.setdefault("default", None)
        prompt["params"][pname] = pdecl
    prompt.setdefault("generate", list(GENERATED_SECTIONS))
    paper = spec.setdefault("paper", {})
    paper["fields"] = [_norm_field(f) for f in (paper.get("fields") or [])]
    entries = spec.setdefault("entries", {})
    if entries:
        entries.setdefault("label", format_key(entries.get("key", "entry")).rstrip("s") or "Entry")
        entries.setdefault("cardinality", "many")
        entries.setdefault("evidence", "row")
        entries["fields"] = [_norm_field(f) for f in (entries.get("fields") or [])]
        children = []
        for ch in entries.get("children") or []:
            ch = dict(ch)
            ch.setdefault("label", format_key(ch.get("key", "item")).rstrip("s") or "Item")
            ch.setdefault("evidence", "row")
            ch.setdefault("layout", "table")
            ch["fields"] = [_norm_field(f) for f in (ch.get("fields") or [])]
            children.append(ch)
        entries["children"] = children
    conf = spec.setdefault("confidence", {})
    conf.setdefault("levels", ["high", "medium", "low"])
    conf.setdefault("notes", True)
    conf["groups"] = [dict({"scope": "entry"}, **g) for g in (conf.get("groups") or [])]
    for g in conf["groups"]:
        g.setdefault("label", format_key(g.get("id", "")))
    display = spec.setdefault("display", {})
    display.setdefault("entries", "cards")
    display.setdefault("grid_rows", "entries")
    display.setdefault("triage", "declaration")
    display.setdefault("paper_panel", "open")
    errors, _warnings = validate(spec)
    if errors:
        raise SpecError(errors, spec.get("id"))
    return spec


def _param_type_from_default(v: Any) -> str:
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "number"
    if isinstance(v, list):
        return "table" if v and all(isinstance(x, dict) for x in v) else "list"
    return "string"


# ── validation ────────────────────────────────────────────────────────────────

def _validate_update_step(st, E, at: str) -> None:
    """One step of a preset's update process (``meta.update``) — also what a workflow's
    vocabulary / pages / crosscheck step must satisfy (``workflow_spec``)."""
    if not isinstance(st, dict) or st.get("type") not in ("crosscheck", "vocabulary", "pages"):
        E(f"{at}.type must be 'crosscheck', 'vocabulary' or 'pages'"); return
    extra = set(st) - {"type", "unit", "column", "group", "keyed_by", "label"}
    if extra:
        E(f"{at} has unknown keys {sorted(extra)}")
    if st["type"] == "vocabulary" and not (isinstance(st.get("column"), str) and st["column"]):
        E(f"{at}: a vocabulary step names its column")
    if st["type"] == "pages":
        if not (isinstance(st.get("group"), str) and st["group"]):
            E(f"{at}: a pages step names its group (design, theory, ...)")
        if not (isinstance(st.get("keyed_by"), str) and st["keyed_by"]):
            E(f"{at}: a pages step names keyed_by (the entries column whose values key the pages)")


def _validate_card(spec: dict, meta: dict, E, W) -> None:
    """The card metadata: authors, keywords, licence, related work and the card text. None
    of it enters the data contract; all of it is checked because a card is shown on a public
    page and deposited under a DOI, where a typo is permanent."""
    authors = meta.get("authors")
    if authors is not None:
        if not isinstance(authors, list):
            E("$.meta.authors must be a list of {family, given, orcid?, affiliation?} objects"); authors = None
        else:
            for i, a in enumerate(authors):
                at = f"$.meta.authors[{i}]"
                if not isinstance(a, dict):
                    E(f"{at} must be an object"); continue
                for k in a:
                    if k not in _ALLOWED_KEYS["author"]:
                        E(f"{at}: unknown key {k!r}")
                if not (isinstance(a.get("family"), str) and a["family"].strip()):
                    E(f"{at}.family is required")
                for k in ("given", "affiliation"):
                    if a.get(k) is not None and not isinstance(a[k], str):
                        E(f"{at}.{k} must be a string")
                orcid = a.get("orcid")
                if orcid is not None and not (isinstance(orcid, str) and ORCID_RE.match(orcid)):
                    E(f"{at}.orcid must look like 0000-0002-1825-0097")
    kws = meta.get("keywords")
    if kws is not None and not (isinstance(kws, list) and all(isinstance(k, str) and k.strip() for k in kws)):
        E("$.meta.keywords must be a list of non-empty strings")
    lic = meta.get("license")
    if lic is not None and not (isinstance(lic, str) and lic.strip()):
        E("$.meta.license must be an SPDX licence id such as CC-BY-4.0")
    related = meta.get("related")
    if related is not None:
        if not isinstance(related, list):
            E("$.meta.related must be a list of {kind, title, doi?, url?, id?, role?} objects")
        else:
            for i, r in enumerate(related):
                at = f"$.meta.related[{i}]"
                if not isinstance(r, dict):
                    E(f"{at} must be an object"); continue
                for k in r:
                    if k not in _ALLOWED_KEYS["related"]:
                        E(f"{at}: unknown key {k!r}")
                kind = r.get("kind")
                if kind not in RELATED_KINDS:
                    E(f"{at}.kind must be one of {', '.join(RELATED_KINDS)}")
                if not (isinstance(r.get("title"), str) and r["title"].strip()):
                    E(f"{at}.title is required")
                doi = r.get("doi")
                if doi is not None and not (isinstance(doi, str) and DOI_RE.match(doi)):
                    E(f"{at}.doi must be a bare DOI such as 10.31234/osf.io/dceqs_v1 (no https://doi.org/)")
                url = r.get("url")
                if url is not None and not (isinstance(url, str) and url.startswith(("http://", "https://"))):
                    E(f"{at}.url must be an http(s) URL")
                if kind == "preset" and not (isinstance(r.get("id"), str) and ID_RE.match(r["id"])):
                    E(f"{at}.id must name a preset when kind is 'preset'")
                if r.get("id") is not None and kind != "preset":
                    E(f"{at}.id only applies to kind 'preset'")
                if r.get("role") is not None and not isinstance(r["role"], str):
                    E(f"{at}.role must be a string")
    ev = meta.get("evaluated_with")
    if ev is not None:
        if not isinstance(ev, list):
            E("$.meta.evaluated_with must be a list of {model, mode?, note?} objects")
        else:
            for i, m in enumerate(ev):
                at = f"$.meta.evaluated_with[{i}]"
                if not isinstance(m, dict):
                    E(f"{at} must be an object"); continue
                for k in m:
                    if k not in _ALLOWED_KEYS["evaluated"]:
                        E(f"{at}: unknown key {k!r}")
                if not (isinstance(m.get("model"), str) and m["model"].strip()):
                    E(f"{at}.model is required (the model id as the provider names it)")
                if m.get("mode") is not None and m["mode"] not in RUN_MODES:
                    E(f"{at}.mode must be one of {', '.join(RUN_MODES)}")
                if m.get("note") is not None and not isinstance(m["note"], str):
                    E(f"{at}.note must be a string")
    card = spec.get("card")
    if card is not None:
        if not isinstance(card, dict):
            E('$.card must be an object: {"file": "<id>.card.md"} or {"text": "…"}')
        else:
            for k in card:
                if k not in _ALLOWED_KEYS["card"]:
                    E(f"$.card: unknown key {k!r}")
            if not (isinstance(card.get("text"), str) and card["text"].strip()):
                E("$.card.file or $.card.text must hold the card markdown (non-empty)")
    # a card is deposited under its authors and a licence
    if (card is not None or authors is not None) and not authors:
        E("$.meta.authors (at least one) is required when a preset carries a card")
    if (card is not None or authors) and not lic:
        E("$.meta.license is required when a preset carries a card (CC-BY-4.0 is the convention)")
    if (card is not None or authors) and not kws:
        W("$.meta.keywords: a card without keywords is hard to find in the inventory and on Zenodo")


def validate(spec: dict) -> tuple[list[str], list[str]]:
    """Every problem at once, path-prefixed. Returns (errors, warnings); errors block
    save and run, warnings are advice for the author."""
    errs: list[str] = []
    warns: list[str] = []
    E, W = errs.append, warns.append

    def unknown(obj: dict, kind: str, at: str) -> None:
        for k in obj:
            if k not in _ALLOWED_KEYS[kind]:
                E(f"{at}: unknown key {k!r}")

    if not isinstance(spec, dict):
        return ["preset must be a JSON object"], []
    unknown(spec, "root", "$")
    if spec.get("format") != FORMAT:
        E(f"$.format must be {FORMAT}")
    pid = spec.get("id")
    if not isinstance(pid, str) or not ID_RE.match(pid):
        E("$.id must match ^[a-z][a-z0-9-]{1,63}$ (no '@')")
    if not isinstance(spec.get("version", 1), int) or spec.get("version", 1) < 1:
        E("$.version must be a positive integer")

    meta = spec.get("meta")
    if not isinstance(meta, dict):
        E("$.meta must be an object"); meta = {}
    else:
        unknown(meta, "meta", "$.meta")
        if not (isinstance(meta.get("title"), str) and meta["title"].strip()):
            E("$.meta.title is required")
        if meta.get("mode") not in ("extraction", "summarize", "import"):
            E("$.meta.mode must be 'extraction' or 'summarize'")
        if not isinstance(meta.get("hidden", False), bool):
            E("$.meta.hidden must be a boolean")
        # one sentence on how the method was tested and what came out, shown on its tile and at
        # the top of its page; absent = "not yet tested". The detail is the card's Verification.
        if not isinstance(meta.get("tested", ""), str):
            E("$.meta.tested must be a string")
        # which product surfaces list the preset; empty / absent = every brand
        brands = meta.get("brands", [])
        if not (isinstance(brands, list) and all(isinstance(b, str) and b for b in brands)):
            E("$.meta.brands must be a list of brand ids")
        su = meta.get("source_url")
        if su is not None and not (isinstance(su, str) and su.startswith(("http://", "https://"))):
            E("$.meta.source_url must be an http(s) URL (where the pipeline that produces this data lives)")
        # A preset whose records a WORKFLOW makes from a PDF (pass steps, then a compute that writes
        # the document): it has no prompt of its own — the prompts are the passes' — yet it is run
        # here, so the extraction picker offers it and runs that workflow.
        wf = meta.get("workflow")
        if wf is not None:
            if not (isinstance(wf, str) and ID_RE.match(wf)):
                E("$.meta.workflow must be the id of the workflow that makes this preset's records from a PDF")
            elif meta.get("mode") != "import":
                E("$.meta.workflow only applies when meta.mode is \"import\": the workflow's steps hold the prompts, the preset none")
        po = meta.get("part_of")
        if po is not None and not (isinstance(po, list) and all(isinstance(x, str) and ID_RE.match(x) for x in po)):
            E("$.meta.part_of must be a list of workflow ids (the listed workflows this preset is a part of)")
        # The declared UPDATE PROCESS: what happens when the dataset grows. Steps are run
        # owner-triggered, each yielding a reviewable draft; the preset only declares the
        # SHAPES (which column feeds which step), the dataset holds the state.
        up = meta.get("update", [])
        if not isinstance(up, list):
            E("$.meta.update must be a list of steps")
        else:
            for i, st in enumerate(up):
                _validate_update_step(st, E, f"$.meta.update[{i}]")

    _validate_card(spec, meta, E, W)

    prompt = spec.get("prompt")
    params: dict = {}
    if not isinstance(prompt, dict):
        E("$.prompt must be an object"); prompt = {}
    else:
        unknown(prompt, "prompt", "$.prompt")
        if meta.get("mode") == "import":
            if (prompt.get("text") or "").strip():
                E("$.prompt must be empty when meta.mode is \"import\": the data is produced outside "
                  "Metalens, and a prompt here would suggest it made the records")
        elif not (isinstance(prompt.get("text"), str) and prompt["text"].strip()):
            E("$.prompt.text (or prompt.file) is required and must not be empty")
        params = prompt.get("params") or {}
        if not isinstance(params, dict):
            E("$.prompt.params must be an object"); params = {}
        for pname, pdecl in params.items():
            at = f"$.prompt.params.{pname}"
            if not NAME_RE.match(str(pname)):
                E(f"{at}: parameter names must match ^[A-Za-z_][A-Za-z0-9_]*$")
            if not isinstance(pdecl, dict):
                E(f"{at}: must be an object"); continue
            unknown(pdecl, "param", at)
            if pdecl.get("type") not in PARAM_TYPES:
                E(f"{at}.type must be one of {', '.join(PARAM_TYPES)}")
            if pdecl.get("type") == "table":
                cols = pdecl.get("columns")
                if not (isinstance(cols, list) and cols and all(isinstance(c, str) for c in cols)):
                    E(f"{at}.columns is required for a table parameter")
        gen = prompt.get("generate", list(GENERATED_SECTIONS))
        if not isinstance(gen, list) or any(g not in GENERATED_SECTIONS for g in gen):
            E(f"$.prompt.generate may only contain {', '.join(GENERATED_SECTIONS)}")
        elif "output_schema" not in gen:
            W("$.prompt.generate: the output schema is not generated — the prompt text must spell out "
              "the JSON structure itself, and only a person keeps it in step with the declaration")
        # every ${x} in the author text must be a param or a generated section
        if isinstance(prompt.get("text"), str):
            allowed = set(GENERATED_SECTIONS) | (set(FOLLOWUP_SECTIONS) if "previous" in _placeholders(prompt["text"]) else set())
            for ident in _placeholders(prompt["text"]):
                if ident not in params and ident not in allowed:
                    E(f"$.prompt.text references ${{{ident}}}, which is neither a declared "
                      f"parameter nor a generated section")
            if "previous" in _placeholders(prompt["text"]) and meta.get("mode") == "import":
                E("$.prompt.text: an import preset has no prompt, so it cannot read ${previous}")

    # fields ------------------------------------------------------------------
    seen: dict[str, str] = {}   # name -> where

    def check_field(f: Any, at: str, *, kind: str, column: bool = False) -> None:
        if not isinstance(f, dict):
            E(f"{at}: must be an object"); return
        unknown(f, "column" if column else "field", at)
        name = f.get("name")
        if not isinstance(name, str) or not NAME_RE.match(name):
            E(f"{at}.name must match ^[A-Za-z_][A-Za-z0-9_]*$ (no '.', '[' or spaces)")
            name = None
        elif name in RESERVED_NAMES:
            E(f"{at}.name {name!r} is reserved")
        ftype = f.get("type", "string")
        if ftype not in FIELD_TYPES:
            E(f"{at}.type must be one of {', '.join(FIELD_TYPES)}")
        if column and ftype == "table":
            E(f"{at}: a table column cannot itself be a table")
        opts = f.get("options")
        if ftype in ("enum", "multi"):
            if isinstance(opts, str):
                m = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", opts)
                if not m or m.group(1) not in params:
                    E(f"{at}.options: '${{param}}' must name a declared parameter")
                elif params[m.group(1)].get("type") not in ("list", "table"):
                    E(f"{at}.options: parameter {m.group(1)!r} must be a list or table")
            elif not (isinstance(opts, list) and opts):
                E(f"{at}.options is required (non-empty) for type {ftype}")
            else:
                vals = [o.get("value") if isinstance(o, dict) else o for o in opts]
                if any(isinstance(v, (dict, list)) or v is None for v in vals):
                    E(f"{at}.options entries must be scalars or {{value, label, help?}} objects")
                # help: the category's definition, shown to the coder on hover; wording, not contract
                if any(isinstance(o, dict) and "help" in o and not isinstance(o["help"], str) for o in opts):
                    E(f"{at}.options: help must be a string (the category's definition)")
                if len({json.dumps(v) for v in vals}) != len(vals):
                    E(f"{at}.options must be unique")
        elif opts is not None:
            E(f"{at}.options only applies to enum / multi fields")
        if f.get("allow_other") and ftype not in ("enum", "multi"):
            E(f"{at}.allow_other only applies to enum / multi fields")
        if "verbatim" in f:                               # the value IS a quotation of the paper: cut in public copies
            if not isinstance(f["verbatim"], bool):
                E(f"{at}.verbatim must be true or false")
            elif f["verbatim"] and ftype not in ("string", "text", "list"):
                E(f"{at}.verbatim only applies to string, text or list fields")
        rng = f.get("range")
        if rng is not None:
            if ftype not in ("integer", "number"):
                E(f"{at}.range only applies to integer / number fields")
            elif not (isinstance(rng, list) and len(rng) == 2 and all(isinstance(x, (int, float)) for x in rng)
                      and rng[0] < rng[1]):
                E(f"{at}.range must be [min, max] with min < max")
        if ftype == "table":
            cols = f.get("columns")
            if not (isinstance(cols, list) and cols):
                E(f"{at}.columns is required (non-empty) for a table field")
            else:
                cnames: set[str] = set()
                for ci, c in enumerate(cols):
                    check_field(c, f"{at}.columns[{ci}]", kind="scalar", column=True)
                    if isinstance(c, dict) and isinstance(c.get("name"), str):
                        if c["name"] in cnames:
                            E(f"{at}.columns: duplicate column {c['name']!r}")
                        cnames.add(c["name"])
        elif f.get("columns") is not None:
            E(f"{at}.columns only applies to table fields")
        if "display" in f or "lead" in f:                 # how a table is drawn: rows, or one block per row headed by `lead`
            if column or ftype != "table":
                E(f"{at}: display and lead only apply to table fields")
            else:
                if f.get("display") not in (None, "table", "stacked"):
                    E(f"{at}.display must be 'table' (rows, the default) or 'stacked' (one block per row)")
                cnames_ = [c.get("name") for c in (f.get("columns") or []) if isinstance(c, dict)]
                if "lead" in f and f["lead"] not in cnames_:
                    E(f"{at}.lead must name a column of the table (the one drawn as each block's head)")
        if "inline" in f:                                 # groups of a stacked table's columns drawn on one line inside every block
            if column or ftype != "table" or f.get("display") != "stacked":
                E(f"{at}.inline only applies to a table field drawn as stacked blocks (display: 'stacked')")
            else:
                cnames_ = [c.get("name") for c in (f.get("columns") or []) if isinstance(c, dict)]
                head = f.get("lead", cnames_[0] if cnames_ else None)
                il = f["inline"]
                names_ = [n for g in il for n in g] if isinstance(il, list) and all(isinstance(g, list) for g in il) else []
                if (not isinstance(il, list) or not il
                        or any(not isinstance(g, list) or len(g) < 2 or any(not isinstance(n, str) or n not in cnames_ or n == head for n in g) for g in il)):
                    E(f"{at}.inline must list groups of two or more of the table's columns other than the lead (drawn on one line inside every block)")
                elif len(set(names_)) != len(names_):
                    E(f"{at}.inline names a column twice — a column belongs to one group")
        if not column:
            ev = f.get("evidence", _default_evidence(f))
            allowed = EVIDENCE_BY_KIND["table" if ftype == "table" else "scalar"]
            if ev not in allowed:
                E(f"{at}.evidence must be one of {', '.join(allowed)} for a {ftype} field")
            if f.get("required") and ev == "none":
                W(f"{at}: required but evidence 'none' — a coder cannot verify it")
            if name and name not in seen:
                seen[name] = at
            elif name:
                E(f"{at}.name {name!r} is already used at {seen[name]}")
            if "required" in f and not isinstance(f["required"], bool):
                E(f"{at}.required must be a boolean")

    paper = spec.get("paper") or {}
    if not isinstance(paper, dict):
        E("$.paper must be an object"); paper = {}
    else:
        unknown(paper, "paper", "$.paper")
    for i, f in enumerate(paper.get("fields") or []):
        check_field(f, f"$.paper.fields[{i}]", kind="scalar")
        if isinstance(f, dict) and f.get("name") in {n for n, _t, _h in IDENTITY_FIELDS}:
            E(f"$.paper.fields[{i}]: {f['name']!r} is always present in paper_metadata — do not redeclare it")

    entries = spec.get("entries") or {}
    child_keys: list[str] = []
    child_tables: dict[str, set[str]] = {}   # child key -> its table fields (grid_rows targets)
    entry_field_names: list[str] = []
    table_fields: set[str] = set()
    if meta.get("mode") in ("extraction", "summarize", "import") and not entries:
        E("$.entries is required")
    if entries:
        if not isinstance(entries, dict):
            E("$.entries must be an object"); entries = {}
        else:
            unknown(entries, "entries", "$.entries")
            key = entries.get("key")
            if not isinstance(key, str) or not NAME_RE.match(key):
                E("$.entries.key must match ^[A-Za-z_][A-Za-z0-9_]*$")
            elif key in RESERVED_ENTRY_KEYS:
                E(f"$.entries.key {key!r} is a reserved top-level key")
            if entries.get("cardinality", "many") not in ("many", "one"):
                E("$.entries.cardinality must be 'many' or 'one'")
            if entries.get("evidence", "row") not in EVIDENCE_BY_KIND["entries"]:
                E("$.entries.evidence must be 'row' or 'none'")
            for i, f in enumerate(entries.get("fields") or []):
                check_field(f, f"$.entries.fields[{i}]", kind="scalar")
                if isinstance(f, dict) and isinstance(f.get("name"), str):
                    entry_field_names.append(f["name"])
                    if f.get("type") == "table":
                        table_fields.add(f["name"])
            for ci, ch in enumerate(entries.get("children") or []):
                at = f"$.entries.children[{ci}]"
                if not isinstance(ch, dict):
                    E(f"{at}: must be an object"); continue
                unknown(ch, "child", at)
                ckey = ch.get("key")
                if not isinstance(ckey, str) or not NAME_RE.match(ckey):
                    E(f"{at}.key must match ^[A-Za-z_][A-Za-z0-9_]*$"); ckey = None
                elif ckey in RESERVED_NAMES:
                    E(f"{at}.key {ckey!r} is reserved")
                elif ckey in seen:
                    E(f"{at}.key {ckey!r} collides with a field declared at {seen[ckey]}")
                else:
                    seen[ckey] = at; child_keys.append(ckey)
                if ch.get("evidence", "row") not in EVIDENCE_BY_KIND["child"]:
                    E(f"{at}.evidence must be one of row, table, none")
                if ch.get("layout", "table") not in ("table", "cards"):
                    E(f"{at}.layout must be 'table' or 'cards'")
                if "children" in ch:
                    E(f"{at}: children may not nest (one level only)")
                if not ch.get("fields"):
                    E(f"{at}.fields must not be empty")
                for i, f in enumerate(ch.get("fields") or []):
                    check_field(f, f"{at}.fields[{i}]", kind="scalar")
                    if isinstance(f, dict) and f.get("type") == "table":
                        table_fields.add(f["name"])
                        if ckey:
                            child_tables.setdefault(ckey, set()).add(f["name"])
                if ch.get("title"):
                    for ph in _title_placeholders(ch["title"]):
                        if ph != "#" and ph not in {f.get("name") for f in ch.get("fields") or [] if isinstance(f, dict)}:
                            E(f"{at}.title references {{{ph}}}, not a field of this child")
            if entries.get("id_field") is not None:
                idf = entries["id_field"]
                match = next((f for f in entries.get("fields") or []
                              if isinstance(f, dict) and f.get("name") == idf), None)
                if match is None:
                    E("$.entries.id_field must name a declared entry field")
                elif match.get("type") not in ("string", "integer"):
                    E("$.entries.id_field must be a string or integer field")
            if entries.get("title"):
                for ph in _title_placeholders(entries["title"]):
                    if ph != "#" and ph not in entry_field_names:
                        E(f"$.entries.title references {{{ph}}}, not an entry field")

    # confidence ---------------------------------------------------------------
    conf = spec.get("confidence") or {}
    group_scope: dict[str, str] = {}
    if not isinstance(conf, dict):
        E("$.confidence must be an object"); conf = {}
    else:
        unknown(conf, "confidence", "$.confidence")
        levels = conf.get("levels", ["high", "medium", "low"])
        if not (isinstance(levels, list) and len(levels) >= 2 and all(isinstance(x, str) for x in levels)
                and len(set(levels)) == len(levels)):
            E("$.confidence.levels must be a list of at least two distinct strings")
        if not isinstance(conf.get("notes", True), bool):
            E("$.confidence.notes must be a boolean")
        for gi, g in enumerate(conf.get("groups") or []):
            at = f"$.confidence.groups[{gi}]"
            if not isinstance(g, dict):
                E(f"{at}: must be an object"); continue
            unknown(g, "group", at)
            gid = g.get("id")
            if not isinstance(gid, str) or not NAME_RE.match(gid):
                E(f"{at}.id must match ^[A-Za-z_][A-Za-z0-9_]*$"); continue
            if gid in group_scope:
                E(f"{at}.id {gid!r} is duplicated")
            scope = g.get("scope", "entry")
            if scope not in CONF_SCOPES:
                E(f"{at}.scope must be one of {', '.join(CONF_SCOPES)}")
            group_scope[gid] = scope

    # field -> group references must exist, and the group must be rated at or ABOVE the
    # field's level: a per-entry rating may cover that entry's sub-entry fields (MASEMiner
    # rates "effect sizes" once per sample across its records); a per-sub-entry rating
    # cannot cover an entry field, and a paper-level rating covers paper fields only.
    _may_cover = {"paper": {"paper"}, "entry": {"entry", "child"}, "child": {"child"}}

    def check_refs(fields: list, at: str, level: str, child_key: str | None = None) -> None:
        for i, f in enumerate(fields or []):
            if not isinstance(f, dict) or f.get("confidence") is None:
                continue
            gid = f["confidence"]
            if gid not in group_scope:
                E(f"{at}[{i}].confidence {gid!r} is not a declared group"); continue
            if level not in _may_cover.get(group_scope[gid], set()):
                E(f"{at}[{i}].confidence {gid!r} has scope {group_scope[gid]!r}, which cannot "
                  f"cover a {level}-level field")
            if group_scope[gid] == "child":
                child_of_group.setdefault(gid, set()).add(child_key)

    child_of_group: dict[str, set] = {}
    check_refs(paper.get("fields") or [], "$.paper.fields", "paper")
    check_refs(entries.get("fields") or [] if isinstance(entries, dict) else [], "$.entries.fields", "entry")
    for ci, ch in enumerate((entries.get("children") or []) if isinstance(entries, dict) else []):
        if isinstance(ch, dict):
            check_refs(ch.get("fields") or [], f"$.entries.children[{ci}].fields", "child", ch.get("key"))
    for gid, chs in child_of_group.items():
        if len(chs) > 1:
            E(f"$.confidence.groups: child-scope group {gid!r} is referenced from several children")
    referenced = {f.get("confidence") for fs in ([paper.get("fields") or []]
                  + [entries.get("fields") or []] + [ch.get("fields") or [] for ch in (entries.get("children") or [])])
                  for f in fs if isinstance(f, dict)} if isinstance(entries, dict) else set()
    for gid in group_scope:
        if gid not in referenced:
            W(f"$.confidence.groups: group {gid!r} is not referenced by any field")
    if entries and not group_scope:
        W("$.confidence: no groups declared — the model will not rate its own extraction")

    # display ------------------------------------------------------------------
    display = spec.get("display") or {}
    if not isinstance(display, dict):
        E("$.display must be an object"); display = {}
    else:
        unknown(display, "display", "$.display")
        # locate: how a click on a NUMBER inside a table field is pinpointed when the table is
        # cited as a whole. {"<table field>": {"anchor_column": <column>, "anchor_param": <list param>}}:
        # the number is searched on the printed row of the text params[anchor_param][row[anchor_column]-1]
        # (e.g. the item wording); without an anchor, on the cited page.
        # analysis: how the dataset is laid out for dashboards — {"default_unit": "<unit>", "roles":
        # {column: [roles]}, "derived": [{name, label, formula, unit, inputs{…}, when?, flip?}]}
        # review: a layout the workspace draws INSTEAD of the generic card — "chain" reads each entry
        # as cause → effect with a sign, its quotes, and the child results that carry it
        # "criteria" reads each entry as a list of yes/no calls — one row per criterion with the call, the
        # model's probability and, under it, the reasoning and the quotes for and against
        # "evidence" draws the reader's numbered items first — passages and tables, one row each of a
        # TABLE field on the entry or the paper — and under each item the cells it bears on: a coder
        # reads a quote, then labels what it supports. Evidence rows name their item in `source`
        # ("item 7 (table)").
        # "stages" codes the paper in an ordered sequence of stages (study design, tasks, arms, …):
        # each opens with its instruction, then the items that bear on its fields, then the cells of
        # ONE level — paper fields, every entry's fields (with "add"), or one child's rows per entry.
        rv = display.get("review")
        if rv is not None:
            if not isinstance(rv, dict) or rv.get("layout") not in ("chain", "criteria", "evidence", "stages"):
                E("$.display.review must be an object with layout 'chain', 'criteria', 'evidence' or 'stages'")
            elif rv["layout"] == "criteria":
                _validate_criteria_review(rv, spec, E)
            elif rv["layout"] == "evidence":
                _validate_evidence_review(rv, spec, E, W)
            elif rv["layout"] == "stages":
                _validate_stages_review(rv, spec, E, W)
            else:
                enames = {f.get("name") for f in ((spec.get("entries") or {}).get("fields") or []) if isinstance(f, dict)}
                kids = {c.get("key"): {f.get("name") for f in (c.get("fields") or []) if isinstance(f, dict)}
                        for c in ((spec.get("entries") or {}).get("children") or []) if isinstance(c, dict)}
                edge = rv.get("edge") if isinstance(rv.get("edge"), dict) else {}
                for k in ("from", "to", "sign"):
                    if edge.get(k) not in enames:
                        E(f"$.display.review.edge.{k} must name an entry field")
                for k in ("support", "notes", "statement", "magnitude"):
                    if rv.get(k) is not None and rv[k] not in enames:
                        E(f"$.display.review.{k} must name an entry field")
                con = rv.get("constructs")
                if con is not None and (not isinstance(con, dict) or any(con.get(k) is not None and con[k] not in enames for k in ("from", "to", "basis", "note"))):
                    E("$.display.review.constructs needs entry fields: from, to (the construct each end indicates), basis, note")
                for n in rv.get("scope") or []:
                    if n not in enames:
                        E(f"$.display.review.scope: {n!r} is not an entry field")
                for q in rv.get("quotes") or []:
                    if not isinstance(q, dict) or q.get("field") not in enames:
                        E("$.display.review.quotes: each item needs an entry field ({label, field})")
                res = rv.get("results")
                if res is not None:
                    if not isinstance(res, dict) or res.get("child") not in kids:
                        E("$.display.review.results.child must name a child of the entries")
                    else:
                        cf = kids[res["child"]]
                        for k in ("value", "se", "row", "cause", "effect", "why", "role", "sign_consistent", "cause_relation", "effect_relation", "subgroup", "horizon", "estimand", "value_from"):
                            if res.get(k) is not None and res[k] not in cf:
                                E(f"$.display.review.results.{k} must name a field of {res['child']}")
                        for n in res.get("exhibit") or []:
                            if n not in cf:
                                E(f"$.display.review.results.exhibit: {n!r} is not a field of {res['child']}")
                qual = rv.get("qualifies")
                if qual is not None and (not isinstance(qual, dict) or any(qual.get(k) is not None and qual[k] not in enames for k in ("field", "text", "moderator", "type"))):
                    E("$.display.review.qualifies needs entry fields: field (the list of claim ids), text, moderator, type")
        ana = display.get("analysis")
        if ana is not None:
            if not isinstance(ana, dict) or set(ana) - {"default_unit", "roles", "derived", "default_dashboard", "units", "complete"}:
                E("$.display.analysis must be an object with default_unit / roles / derived / default_dashboard / units / complete")
            elif ana.get("complete") is not None and not (isinstance(ana["complete"], dict) and ana["complete"].get("unit") and isinstance(ana["complete"].get("columns"), list) and ana["complete"]["columns"]):
                E("$.display.analysis.complete needs 'unit' (the row unit it is checked on) and 'columns' (what a row must have to be analysed)")
            elif ana.get("units") is not None and not (isinstance(ana["units"], dict) and ana["units"].get("by") and isinstance(ana["units"].get("columns"), list)):
                E("$.display.analysis.units needs 'by' (the column that names the metric or unit) and 'columns' (the measures it applies to)")
            else:
                for di, dv in enumerate(ana.get("derived") or []):
                    if not isinstance(dv, dict) or dv.get("formula") not in ("r_ci_fisher", "hedges_g") \
                            or not isinstance(dv.get("inputs"), dict) or not dv.get("name") or not dv.get("unit"):
                        E(f"$.display.analysis.derived[{di}] needs name, unit, inputs and a known formula (r_ci_fisher, hedges_g)")
        if display.get("citation_flash") is not None and not isinstance(display.get("citation_flash"), bool):
            E("$.display.citation_flash must be true or false")
        # inline_evidence: under each field, its confidence note and its quotes (source · page), not only
        # as PDF highlights — for presets whose reviewer judges a call against the model's reading
        if display.get("inline_evidence") is not None and not isinstance(display.get("inline_evidence"), bool):
            E("$.display.inline_evidence must be true or false")
        # sheet: a TABLE field of the entries drawn as the printed table it transcribes — one row per
        # printed row (row_label, in row_index order) with the cell's printed text (value) in it, and
        # one column per entry of the same table: the entries whose `group` fields agree (table number,
        # panel), headed by `column` (the column label as the paper prints it) over `header` (its
        # outcome). row_type, refers_to, numeric and stars name the columns that explain a cell —
        # a standard-error row sits under the coefficient it refers to — and that follow a correction
        # of the printed text. The generic typed table stays one click away for the other columns.
        # `panel` names the field whose values split one table into blocks drawn stacked, as printed
        # (Panel A above Panel B, the columns aligned by their label): `group` then names the table only.
        sh = display.get("sheet")
        if sh is not None:
            if not isinstance(sh, dict):
                E("$.display.sheet must be an object: {field, row_label, value, …}")
            else:
                unknown(sh, "sheet", "$.display.sheet")
                efields = {f.get("name"): f for f in ((spec.get("entries") or {}).get("fields") or []) if isinstance(f, dict)}
                tf = efields.get(sh.get("field")) if isinstance(sh.get("field"), str) else None
                if not tf or tf.get("type") != "table":
                    E("$.display.sheet.field must name a table field of the entries"); tf = None
                cols = [c if isinstance(c, str) else (c or {}).get("name") for c in ((tf or {}).get("columns") or [])]
                for k in ("row_label", "value"):
                    if tf is not None and sh.get(k) not in cols:
                        E(f"$.display.sheet.{k} must name a column of {sh.get('field')}")
                for k in ("row_index", "col_index", "column_label", "row_type", "refers_to", "numeric", "stars"):
                    if sh.get(k) is not None and (tf is None or sh[k] not in cols):
                        E(f"$.display.sheet.{k} must name a column of {sh.get('field')}")
                for k in ("column", "header", "caption", "panel"):
                    if sh.get(k) is not None and (sh[k] not in efields or efields[sh[k]].get("type") == "table"):
                        E(f"$.display.sheet.{k} must name a scalar entry field")
                # target: the entry field naming the rows a column is about (its target regressors) — a table
                # with a column named as sheet.row_index, or a list of row labels as printed
                tg = sh.get("target")
                if tg is not None:
                    tf2 = efields.get(tg) or {}
                    tcols = [c if isinstance(c, str) else (c or {}).get("name") for c in (tf2.get("columns") or [])]
                    if not (tf2.get("type") == "list" or (tf2.get("type") == "table" and sh.get("row_index") and sh.get("row_index") in tcols)):
                        E("$.display.sheet.target must name a list of row labels, or a table with a column named as sheet.row_index")
                grp = sh.get("group")
                if grp is not None and (not isinstance(grp, list) or any(g not in efields for g in grp)):
                    E("$.display.sheet.group must list entry fields (those that name the table: table number, panel)")
        # hidden: entry fields the review card leaves out — identifiers, or what a sheet already shows
        # (table number, panel, column label); they stay in the data, the grid and every export
        hid = display.get("hidden")
        if hid is not None:
            enames = {f.get("name") for f in ((spec.get("entries") or {}).get("fields") or []) if isinstance(f, dict)}
            if not isinstance(hid, list) or any(h not in enames for h in hid):
                E("$.display.hidden must list entry fields")
        aud = display.get("audit")      # {"<table field>": {"key": [columns that identify a row]}} for the audit report
        if aud is not None:
            if not isinstance(aud, dict):
                E("$.display.audit must be an object keyed by table field name")
            else:
                tnames = {f.get("name"): f for f in _all_fields(spec) if isinstance(f, dict) and f.get("type") == "table"}
                for tname, rule in aud.items():
                    cols = [c if isinstance(c, str) else (c or {}).get("name") for c in ((tnames.get(tname) or {}).get("columns") or [])]
                    if tname not in tnames:
                        E(f"$.display.audit.{tname}: not a table field")
                    elif not isinstance(rule, dict) or not isinstance(rule.get("key"), list) or any(k not in cols for k in rule["key"]):
                        E(f"$.display.audit.{tname}.key must list columns of {tname}")
        loc = display.get("locate")
        if loc is not None:
            if not isinstance(loc, dict):
                E("$.display.locate must be an object keyed by table field name")
            else:
                tables = {f.get("name"): f for f in _all_fields(spec) if isinstance(f, dict) and f.get("type") == "table"}
                kids = {c.get("key"): c for c in ((spec.get("entries") or {}).get("children") or []) if isinstance(c, dict)}
                pdecls = ((spec.get("prompt") or {}).get("params") or {})
                for tname, rule in loc.items():
                    at = f"$.display.locate.{tname}"
                    if tname not in tables and tname not in kids:
                        E(f"{at}: not a table field or sub-entry list"); continue
                    if not isinstance(rule, dict) or set(rule) - {"anchor_column", "anchor_param", "anchor_fields"}:
                        E(f"{at} must be an object with anchor_column / anchor_param / anchor_fields"); continue
                    src = tables.get(tname) or {}
                    cols = [c if isinstance(c, str) else (c or {}).get("name") for c in (src.get("columns") or kids.get(tname, {}).get("fields") or [])]
                    af = rule.get("anchor_fields")
                    if af is not None and (not isinstance(af, list) or any(a not in cols for a in af)):
                        E(f"{at}.anchor_fields must list columns / fields of {tname}")
                    if rule.get("anchor_column") is not None and rule["anchor_column"] not in cols:
                        E(f"{at}.anchor_column must be a column of {tname}")
                    if rule.get("anchor_param") is not None and (pdecls.get(rule["anchor_param"]) or {}).get("type") != "list":
                        E(f"{at}.anchor_param must name a list parameter")
        if display.get("entries", "cards") not in ("cards", "table"):
            E("$.display.entries must be 'cards' or 'table'")
        if display.get("triage", "declaration") not in ("declaration", "low_confidence_first", "checks_first", "contested_first"):
            E("$.display.triage must be 'declaration', 'low_confidence_first', 'checks_first' or 'contested_first'")
        if display.get("paper_panel", "open") not in ("open", "collapsed"):
            E("$.display.paper_panel must be 'open' or 'collapsed'")
        gr = display.get("grid_rows", "entries")
        gck, _, gtk = str(gr).partition(".")
        if gr != "entries" and (gck not in child_keys or (gtk and gtk not in child_tables.get(gck, set()))):
            E("$.display.grid_rows must be 'entries', a child key, or '<child>.<table field>'")
        placeable = set(entry_field_names) | set(child_keys)
        placed: dict[str, str] = {}
        tab_ids: set[str] = set()
        for ti, t in enumerate(display.get("tabs") or []):
            at = f"$.display.tabs[{ti}]"
            if not isinstance(t, dict):
                E(f"{at}: must be an object"); continue
            unknown(t, "tab", at)
            tid = t.get("id")
            if not isinstance(tid, str) or not NAME_RE.match(tid):
                E(f"{at}.id must match ^[A-Za-z_][A-Za-z0-9_]*$")
            elif tid in tab_ids:
                E(f"{at}.id {tid!r} is duplicated")
            else:
                tab_ids.add(tid)
            if not (isinstance(t.get("label"), str) and t["label"].strip()):
                E(f"{at}.label is required")
            for fname in t.get("fields") or []:
                if fname not in placeable:
                    E(f"{at}.fields: {fname!r} is not an entry field or child key")
                elif fname in placed:
                    W(f"{at}.fields: {fname!r} is also in tab {placed[fname]!r}")
                else:
                    placed[fname] = tid or "?"
        if display.get("tabs"):
            hidden = set(display.get("hidden") or []) if isinstance(display.get("hidden"), list) else set()
            for fname in placeable - set(placed) - hidden:
                W(f"$.display.tabs: {fname!r} is in no tab (it will show under 'Other')")
    return errs, warns


def _placeholders(text: str) -> list[str]:
    return sorted({m.group(1) or m.group(2) for m in
                   re.finditer(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)", text)})


def _title_placeholders(tpl: str) -> list[str]:
    return re.findall(r"\{([A-Za-z_#][A-Za-z0-9_]*)\}", tpl or "")


# ── indexes over a normalised spec ────────────────────────────────────────────

def entries_key(spec: dict) -> str | None:
    return (spec.get("entries") or {}).get("key")


def _all_fields(spec: dict) -> list:
    """Every declared field: paper, entry and sub-entry level."""
    ent = spec.get("entries") or {}
    out = list(((spec.get("paper") or {}).get("fields")) or []) + list(ent.get("fields") or [])
    for ch in ent.get("children") or []:
        if isinstance(ch, dict):
            out += list(ch.get("fields") or [])
    return out


def field_index(spec: dict) -> dict[str, dict]:
    """name → {"scope": paper|entry|child, "field": {...}, "child": key|None}; child keys
    map to {"scope": "child_key", "child": {...}}."""
    idx: dict[str, dict] = {}
    for f in (spec.get("paper") or {}).get("fields") or []:
        idx[f["name"]] = {"scope": "paper", "field": f, "child": None}
    ent = spec.get("entries") or {}
    for f in ent.get("fields") or []:
        idx[f["name"]] = {"scope": "entry", "field": f, "child": None}
    for ch in ent.get("children") or []:
        idx[ch["key"]] = {"scope": "child_key", "field": None, "child": ch}
        for f in ch.get("fields") or []:
            idx[f["name"]] = {"scope": "child", "field": f, "child": ch["key"]}
    return idx


def groups_by_scope(spec: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {s: [] for s in CONF_SCOPES}
    for g in (spec.get("confidence") or {}).get("groups") or []:
        out[g.get("scope", "entry")].append(g)
    return out


def fields_of_group(spec: dict, gid: str) -> list[str]:
    names = []
    idx = field_index(spec)
    for name, info in idx.items():
        f = info.get("field")
        if f is not None and f.get("confidence") == gid:
            names.append(name if info["scope"] != "child" else f"{info['child']}[].{name}")
    return names


# ── paths ─────────────────────────────────────────────────────────────────────

_SEG = re.compile(r"\.?([A-Za-z_][A-Za-z0-9_]*)(?:\[(\d+)\])?")


def parse_path(path: str | None, spec: dict | None = None, key: str | None = None) -> dict | None:
    """Understand an absolute evidence / confidence path.

    Returns ``{"scope", "entry_index", "child_key", "child_index", "table_key", "row_index",
    "field", "valid"}`` or None for a non-path string. ``scope`` is one of ``paper``
    (``paper_metadata[.field]``), ``entries`` (the whole array), ``entry`` (``key[i]…``),
    ``child`` (``key[i].child[j]…``). Legacy ``key._table[i]`` is accepted. A spec makes
    the child-vs-table distinction exact; without one a bracketed segment after the entry
    is read as a child when it carries a further field, else as a table row.
    """
    if not isinstance(path, str) or not path.strip():
        return None
    p = path.strip().replace("._table[", "[")
    segs = []
    pos = 0
    while pos < len(p):
        m = _SEG.match(p, pos)
        if not m:
            return None
        segs.append((m.group(1), int(m.group(2)) if m.group(2) is not None else None))
        pos = m.end()
    if not segs:
        return None
    idx = field_index(spec) if spec else {}
    ekey = key or (entries_key(spec) if spec else None)
    out = {"scope": None, "entry_index": None, "child_key": None, "child_index": None,
           "table_key": None, "row_index": None, "field": None, "valid": True}
    head, hidx = segs[0]
    if head == "paper_metadata":
        out["scope"] = "paper"
        if len(segs) > 1:
            out["field"] = segs[1][0]
        return out
    if ekey and head != ekey:
        out["valid"] = False
    if hidx is None:
        out["scope"] = "entries"
        out["valid"] = out["valid"] and len(segs) == 1
        return out
    out["scope"] = "entry"
    out["entry_index"] = hidx
    rest = segs[1:]
    if not rest:
        return out
    name, nidx = rest[0]
    rest = rest[1:]
    info = idx.get(name)
    is_child = (info or {}).get("scope") == "child_key" if info else (
        nidx is not None and len(rest) > 0)
    if is_child:
        out["scope"] = "child"; out["child_key"] = name; out["child_index"] = nidx
        if not rest:
            return out
        name, nidx = rest[0]
        rest = rest[1:]
        info = idx.get(name)
    if nidx is not None or ((info or {}).get("field") or {}).get("type") == "table":
        out["table_key"] = name; out["row_index"] = nidx
        if rest:
            out["valid"] = False   # nothing may follow a table row
        return out
    out["field"] = name
    if rest:
        out["valid"] = False       # deeper than the grammar allows
    return out


# ── hashing / identity ────────────────────────────────────────────────────────

_WORDING_KEYS = ("label", "help", "title")
# Publication policy, not shape: a field declared `verbatim` holds a quotation of the paper, which
# public copies cut to 200 characters (paperlens/quotes.py). Flagging a field never re-versions data.
_POLICY_KEYS = ("verbatim",)
_DISPLAY_KEYS = ("display", "lead", "inline")        # how a table is drawn: presentation, not data


def data_contract(spec: dict) -> dict:
    """The part of a preset that decides what the DATA looks like: paper / entries /
    confidence — minus wording (labels, help, titles), which a preset may polish without
    changing the shape of what it extracts."""
    def strip(node):
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if k not in _WORDING_KEYS and k not in _POLICY_KEYS and k not in _DISPLAY_KEYS}
        if isinstance(node, list):
            return [strip(x) for x in node]
        return node
    return {"paper": strip(spec.get("paper") or {}),
            "entries": strip(spec.get("entries") or {}),
            "confidence": strip(spec.get("confidence") or {})}


# ── refreshing a stored row's wording from the preset file ─────────────────────────────────────
# A schema row is addressed by its contract hash and never rewritten in shape; its wording (labels,
# help, titles, option help, stage help), its version and its display block are not the contract,
# so a preset file with the SAME schema id may bring them up to date on rows minted from an older
# copy of the file — the tooltips, the auto ids and every layout change then reach what a coder
# already imported.
_REFRESH_WORDING = ("label", "help", "title", "tagline", "description", "display", "lead", "inline")


def merge_wording(stored, live):
    """``stored`` with every wording key taken from ``live`` where the two run in parallel (the
    same dict keys, lists of the same length — which they do when the contract hashes agree);
    anything else stays as stored."""
    if isinstance(stored, dict) and isinstance(live, dict):
        out = {}
        for k, v in stored.items():
            if k in _REFRESH_WORDING:
                out[k] = live[k] if k in live else v
            elif k in live:
                out[k] = merge_wording(v, live[k])
            else:
                out[k] = v
        for k in _REFRESH_WORDING:                    # wording the file gives and the row lacked (option help, say)
            if k in live and k not in stored:
                out[k] = live[k]
        return out
    if isinstance(stored, list) and isinstance(live, list) and len(stored) == len(live):
        return [merge_wording(a, b) for a, b in zip(stored, live)]
    return stored


def refreshed_spec(stored: dict, live: dict) -> dict | None:
    """The stored spec with the live file's wording, version and display — or None when the
    live file has a different contract (then nothing may change) or a different id."""
    if not (isinstance(stored, dict) and isinstance(live, dict)) or stored.get("id") != live.get("id"):
        return None
    if content_hash(stored) != content_hash(live):
        return None
    out = merge_wording(stored, live)
    if "version" in live:
        out["version"] = live["version"]
    if "display" in live:
        out["display"] = copy.deepcopy(live["display"])
    if content_hash(out) != content_hash(stored):     # a wording merge cannot move the contract; belt and braces
        return None
    return out


def content_hash(spec: dict) -> str:
    return hashlib.sha256(canonical_json(data_contract(spec)).encode("utf-8")).hexdigest()


def schema_id(spec: dict) -> str:
    return f"{spec['id']}@{content_hash(spec)[:8]}"


def label(spec: dict) -> str:
    return f"{spec['meta']['title']} v{spec.get('version', 1)} ({content_hash(spec)[:8]})"


# ── the card: a curated preset's documentation and credits ───────────────────

def runs_as(spec: dict) -> str | None:
    """The workflow that makes this preset's records from a PDF (``meta.workflow``), if it names
    one: such a preset is run in Metalens although it carries no prompt."""
    wf = (spec.get("meta") or {}).get("workflow")
    return wf if isinstance(wf, str) and wf else None


def made_elsewhere(spec: dict) -> bool:
    """An import schema in the strict sense: its records are produced outside Metalens."""
    return (spec.get("meta") or {}).get("mode") == "import" and not runs_as(spec)


def has_card(spec: dict) -> bool:
    """A curated preset is one that carries a card — the condition for being listed in the
    public inventory and released under its own DOI. Personal presets never qualify."""
    return bool(((spec.get("card") or {}).get("text") or "").strip())


def card_meta(spec: dict) -> dict:
    m = spec.get("meta") or {}
    return {"authors": list(m.get("authors") or []), "keywords": list(m.get("keywords") or []),
            "license": m.get("license"), "related": list(m.get("related") or []),
            "evaluated_with": list(m.get("evaluated_with") or []),
            "text": (spec.get("card") or {}).get("text")}


def author_name(a: dict) -> str:
    """``Given Family``, for display."""
    return " ".join(x for x in (str(a.get("given") or "").strip(), str(a.get("family") or "").strip()) if x)


def _initials(given: str) -> str:
    return " ".join("-".join(p[0] + "." for p in tok.split("-") if p) for tok in given.split())


def authors_apa(authors: list[dict] | None) -> str:
    """``Schroeders, U., Gnambs, T., & Einsiedler, J.`` — the author list of a citation."""
    names = []
    for a in authors or []:
        fam = str(a.get("family") or "").strip()
        ini = _initials(str(a.get("given") or ""))
        names.append(f"{fam}, {ini}" if ini else fam)
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + f", & {names[-1]}"


# ── parameters ────────────────────────────────────────────────────────────────

def resolve_params(spec: dict, overrides: dict | None = None) -> dict:
    """Declared defaults with the run's values merged over them; undeclared names are
    ignored (the MASEM builder sends a few historical ones)."""
    decl = (spec.get("prompt") or {}).get("params") or {}
    out = {name: copy.deepcopy(d.get("default")) for name, d in decl.items()}
    for name, val in (overrides or {}).items():
        if name in decl and val is not None and val != "" and val != []:
            out[name] = val
    return out


_DEFAULT_CODE_LABELS = {"r": "Correlation", "or": "Odds ratios", "rr": "Risk ratios",
                        "hr": "Hazard ratios", "smd": "Standardised mean difference",
                        "d": "Cohen's d", "g": "Hedges' g"}


def _param_codes(decl: dict, value: Any) -> list[str]:
    """The option codes a list/table parameter contributes to an ``options: "${p}"`` field."""
    if not isinstance(value, list):
        return []
    if decl.get("type") == "table":
        col = (decl.get("columns") or ["code"])[0]
        return [str(r.get(col)) for r in value if isinstance(r, dict) and r.get(col) not in (None, "")]
    return [str(x) for x in value if x not in (None, "")]


def render_param(decl: dict, value: Any) -> str:
    """Typed rendering of one parameter for substitution into the author text; ``empty``
    is the text shown when the value renders to nothing."""
    out = _render_param(decl, value)
    return out if out else str(decl.get("empty") or "")


def _render_param(decl: dict, value: Any) -> str:
    ptype = decl.get("type", "string")
    if value is None:
        return ""
    if ptype in ("string", "text") and decl.get("block"):
        # an optional paragraph on a line of its own: blank lines around it when given, nothing
        # at all when empty, so the default prompt keeps its exact text
        text = str(value).strip()
        return f"\n{text}\n" if text else ""
    if ptype == "list":
        items = [str(x).strip() for x in (value if isinstance(value, list) else [value]) if str(x).strip()]
        if decl.get("numbered"):
            return "\n".join(f"{i}: {t}" for i, t in enumerate(items, 1))
        return "\n".join(f"- {t}" for t in items)
    if ptype == "table":
        cols = decl.get("columns") or ["code", "label"]
        lines = []
        for row in (value if isinstance(value, list) else []):
            if isinstance(row, str):                       # a bare code
                lines.append(f'- "{row}" = {_DEFAULT_CODE_LABELS.get(row.lower(), row)}')
                continue
            if not isinstance(row, dict):
                continue
            head = str(row.get(cols[0], "")).strip()
            if not head:
                continue
            second = str(row.get(cols[1], "") or "").strip() if len(cols) > 1 else ""
            if not second and len(cols) > 1:
                second = _DEFAULT_CODE_LABELS.get(head.lower(), "")
            line = f'- "{head}"' + (f" = {second}" if second else "")
            for extra in cols[2:]:
                v = row.get(extra)
                if isinstance(v, list) and v:
                    line += f"  ({extra}: " + ", ".join(f'"{x}"' for x in v) + ")"
                elif v not in (None, "", []):
                    line += f" — {v}"
            lines.append(line)
        return "\n".join(lines)
    if ptype == "boolean":
        return "yes" if value else "no"
    return str(value)


# ── the generated prompt ──────────────────────────────────────────────────────

def _opt_values(f: dict, params: dict, decl: dict) -> list[Any] | None:
    opts = f.get("options")
    if isinstance(opts, str):
        m = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", opts)
        if not m:
            return None
        codes = _param_codes(decl.get(m.group(1), {}), params.get(m.group(1)))
        return codes or None
    if isinstance(opts, list):
        return [o.get("value") if isinstance(o, dict) else o for o in opts]
    return None


def _opt_lines(f: dict, params: dict, decl: dict) -> str:
    """``1 = journal article, 2 = book`` for labelled options; ``a | b | c`` otherwise."""
    opts = f.get("options")
    if isinstance(opts, list) and any(isinstance(o, dict) for o in opts):
        return ", ".join(f"{o.get('value')} = {o.get('label', o.get('value'))}" if isinstance(o, dict) else str(o)
                         for o in opts)
    vals = _opt_values(f, params, decl)
    if vals is None:
        return "the codes listed in the task instructions"
    return " | ".join(str(v) for v in vals)


def _token(f: dict, params: dict, decl: dict) -> Any:
    """The placeholder that stands for a field's value in the output skeleton."""
    t = f.get("type", "string")
    nullable = "" if f.get("required") else "|null"
    if t == "string":
        return "string" + nullable
    if t == "text":
        return "markdown string" + nullable
    if t == "integer":
        rng = f.get("range")
        return "integer" + (f" [{rng[0]}, {rng[1]}]" if rng else "") + nullable
    if t == "number":
        rng = f.get("range")
        return "number" + (f" [{rng[0]}, {rng[1]}]" if rng else "") + nullable
    if t == "boolean":
        return "true|false" + nullable
    if t == "enum":
        vals = _opt_values(f, params, decl)
        core = "|".join(str(v) for v in vals) if vals else "code"
        return core + nullable
    if t == "multi":
        vals = _opt_values(f, params, decl)
        return ["|".join(str(v) for v in vals) if vals else "code"]
    if t == "list":
        return ["string"]
    if t == "table":
        return [{c["name"]: _token(c, params, decl) for c in f.get("columns") or []}]
    return "string" + nullable


def derive_output_schema(spec: dict, params: dict | None = None) -> dict:
    """The JSON skeleton (type tokens in place of values) the model must return."""
    params = params if params is not None else resolve_params(spec)
    decl = (spec.get("prompt") or {}).get("params") or {}
    pm: dict[str, Any] = {}
    for name, ftype, _help in IDENTITY_FIELDS:
        pm[name] = "string" if name == "title" else ("integer|null" if ftype == "integer" else
                                                     (["string"] if ftype == "list" else "string|null"))
    for f in (spec.get("paper") or {}).get("fields") or []:
        pm[f["name"]] = _token(f, params, decl)
    pgroups = groups_by_scope(spec)["paper"]
    if pgroups:
        pm["confidence"] = _conf_token(spec, pgroups)
    out: dict[str, Any] = {"paper_metadata": pm}
    ent = spec.get("entries") or {}
    if ent:
        el: dict[str, Any] = {}
        for f in ent.get("fields") or []:
            el[f["name"]] = _token(f, params, decl)
        cgroups = groups_by_scope(spec)["child"]
        for ch in ent.get("children") or []:
            row = {f["name"]: _token(f, params, decl) for f in ch.get("fields") or []}
            mine = [g for g in cgroups if ch["key"] in {n.split("[]")[0] for n in fields_of_group(spec, g["id"])}]
            if mine:
                row["confidence"] = _conf_token(spec, mine)
            el[ch["key"]] = [row]
        egroups = groups_by_scope(spec)["entry"]
        if egroups:
            el["confidence"] = _conf_token(spec, egroups)
        out[ent["key"]] = [el]
    out["evidence"] = [{"snippet": "verbatim text", "page": 1, "source": "Table 2 or null",
                        "field": _example_path(spec)}]
    return out


def _conf_token(spec: dict, groups: list[dict]) -> dict:
    lv = "|".join((spec.get("confidence") or {}).get("levels") or [])
    return {g["id"]: {"level": lv, "notes": "string"} for g in groups}


def _example_path(spec: dict) -> str:
    ent = spec.get("entries") or {}
    key = ent.get("key", "records")
    for ch in ent.get("children") or []:
        for f in ch.get("fields") or []:
            if f.get("evidence") == "value":
                return f"{key}[0].{ch['key']}[0].{f['name']}"
    for f in ent.get("fields") or []:
        if f.get("evidence") == "value":
            return f"{key}[0].{f['name']}"
    return f"{key}[0]"


def _field_line(f: dict, params: dict, decl: dict) -> str:
    t = f.get("type", "string")
    if t in ("enum", "multi"):
        kind = ("one of " if t == "enum" else "any of ") + _opt_lines(f, params, decl)
        if f.get("allow_other"):
            kind += ", or the paper's own term"
        if t == "multi":
            kind = "array; " + kind
    elif t == "table":
        kind = "table: one object per row, with the columns listed underneath"
    elif t == "list":
        kind = "array of strings"
    elif t == "text":
        kind = "markdown text"
    else:
        kind = t
        if f.get("range"):
            kind += f" in [{f['range'][0]}, {f['range'][1]}]"
    if f.get("required"):
        kind += ", required"
    elif t not in ("multi", "list", "table"):
        kind += " or null"
    desc = f.get("label") or format_key(f["name"])
    if f.get("help"):
        desc += f" — {f['help']}"
    line = f"- {f['name']} ({kind}): {desc}"
    if t == "table":                      # a column carries the same label / help / options as a field
        line += "".join("\n    " + _field_line(c, params, decl).replace("\n", "\n    ")
                        for c in f.get("columns") or [])
    return line


def _q(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def generated_sections(spec: dict, params: dict | None = None) -> dict[str, str]:
    """Each generated section's text, keyed by section name (whether or not it is
    enabled — the caller picks)."""
    params = params if params is not None else resolve_params(spec)
    decl = (spec.get("prompt") or {}).get("params") or {}
    ent = spec.get("entries") or {}
    key = ent.get("key", "records")
    elabel = ent.get("label", "entry")
    gb = groups_by_scope(spec)
    out: dict[str, str] = {}

    # PAPER METADATA ---------------------------------------------------------
    lines = ["# PAPER METADATA (generated)", "",
             'Populate "paper_metadata" from the title page / front matter / running header:']
    for name, ftype, help_ in IDENTITY_FIELDS:
        lines.append(f"- {name}: {help_}")
    pf = (spec.get("paper") or {}).get("fields") or []
    if pf:
        lines += ["", "Also extract these paper-level fields (once per paper):"]
        lines += [_field_line(f, params, decl) for f in pf]
    out["paper_metadata"] = "\n".join(lines)

    # OUTPUT SCHEMA -----------------------------------------------------------
    skel = derive_output_schema(spec, params)
    top_keys = ", ".join(_q(k) for k in skel)
    lines = ["# OUTPUT SCHEMA (generated — follow exactly)", "",
             f"Return exactly ONE JSON object with these top-level keys and no others: {top_keys}.",
             "Types are shown as placeholders; \"a|b\" means one of those values.", "",
             json.dumps(skel, indent=2, ensure_ascii=False), ""]
    if ent:
        if ent.get("cardinality") == "one":
            lines.append(f'"{key}" holds exactly ONE element — the {elabel}'
                         + (f" ({ent['help']})" if ent.get("help") else "") + ".")
        else:
            lines.append(f'One element of "{key}" per {elabel}'
                         + (f" — {ent['help']}" if ent.get("help") else "")
                         + f'. Return "{key}": [] if the paper reports none.')
        if ent.get("id_field"):
            lines.append(f'"{ent["id_field"]}" identifies each {elabel} and must be unique within the paper.')
        for ch in ent.get("children") or []:
            lines.append(f'"{key}[].{ch["key"]}" holds one element per {ch.get("label", ch["key"])}'
                         + (f" — {ch['help']}" if ch.get("help") else "") + "; [] when none.")
        lines += ["", "FIELDS"]
        if ent.get("fields"):
            lines.append(f"{key}[]:")
            lines += [_field_line(f, params, decl) for f in ent["fields"]]
        for ch in ent.get("children") or []:
            lines.append(f"{key}[].{ch['key']}[]:")
            lines += [_field_line(f, params, decl) for f in ch.get("fields") or []]
    lines += ["", "Use JSON numbers for integer/number fields (never strings); use null when a "
              "value is not reported. Allowed values are exact and case-sensitive."]
    out["output_schema"] = "\n".join(lines)

    # EVIDENCE ----------------------------------------------------------------
    lines = ["# EVIDENCE (generated)", "",
             'Provide a top-level "evidence" array. Each item has EXACTLY these four keys:',
             '  "snippet" — verbatim text from the PDF, character-for-character (no paraphrase, no ellipses)',
             '  "page"    — the 1-indexed PDF page number as an INTEGER (never a printed journal page)',
             '  "source"  — the table / figure / section id (e.g. "Table 2") or null',
             '  "field"   — an absolute JSON path into the object above (see PATHS); when ONE quote',
             '              supports SEVERAL values, give a LIST of paths here instead of repeating the item', "",
             "PATHS (i, j, r are 0-based indices)",
             "  paper_metadata.<field>"]
    if ent:
        lines += [f"  {key}[i]                         the {elabel} as a whole (identification)",
                  f"  {key}[i].<field>"]
        for ch in ent.get("children") or []:
            lines += [f"  {key}[i].{ch['key']}[j]               one {ch.get('label', ch['key'])}",
                      f"  {key}[i].{ch['key']}[j].<field>"]
        lines.append(f"  {key}[i].<table field>[r]        one row of a table field")
        if any(f.get("type") == "table" for ch in ent.get("children") or [] for f in ch.get("fields") or []):
            lines.append(f"  {key}[i].<child>[j].<table field>[r]   one row of a table field inside a {', '.join(ch.get('label', ch['key']) for ch in ent.get('children') or [])}")
        lines.append(f"Never omit the {key}[i] prefix — an unindexed path cannot be linked to its value.")
    lines += ["", "REQUIRED COVERAGE"]
    idx = field_index(spec)
    val_paths, row_lines, table_paths, none_paths = [], [], [], []
    table_row_paths: list[str] = []      # table fields cited per row (evidence: "row")
    ftype_of: dict[str, str] = {}      # path -> field type (coded fields get a different rule)
    for f in pf:
        p = f"paper_metadata.{f['name']}"
        ftype_of[p] = f.get("type", "string")
        (val_paths if f.get("evidence") == "value" else table_paths if f.get("evidence") == "table"
         else none_paths).append(p)
        if f.get("type") == "table" and f.get("evidence") == "row":
            table_row_paths.append(p + "[r]")
    if ent:
        if ent.get("evidence") == "row":
            row_lines.append(f'- one item identifying each {elabel}: field "{key}[i]"')
        for f in ent.get("fields") or []:
            p = f"{key}[i].{f['name']}"
            ftype_of[p] = f.get("type", "string")
            ev = f.get("evidence")
            (val_paths if ev == "value" else table_paths if ev == "table"
             else none_paths if ev == "none" else []).append(p)
            if f.get("type") == "table" and f.get("evidence") == "row":
                table_row_paths.append(p + "[r]")
        for ch in ent.get("children") or []:
            cp = f"{key}[i].{ch['key']}[j]"
            if ch.get("evidence") == "row":
                row_lines.append(f'- one item per {ch.get("label", ch["key"])}: field "{cp}"')
            elif ch.get("evidence") == "table":
                table_paths.append(f"{key}[i].{ch['key']}")
            for f in ch.get("fields") or []:
                p = f"{cp}.{f['name']}"
                ftype_of[p] = f.get("type", "string")
                ev = f.get("evidence")
                (val_paths if ev == "value" else table_paths if ev == "table"
                 else none_paths if ev == "none" else []).append(p)
                if f.get("type") == "table" and f.get("evidence") == "row":
                    table_row_paths.append(p + "[r]")
    lines += row_lines
    # A number or a name can be quoted verbatim; a coded category (enum / multi / boolean) is
    # the model's judgement, so the citation is the passage that justifies the code.
    literal = [p for p in val_paths if ftype_of.get(p) not in CODED_TYPES]
    coded = [p for p in val_paths if ftype_of.get(p) in CODED_TYPES]
    if literal:
        lines.append("- one item per non-null value of: " + ", ".join(literal)
                     + " — the snippet must contain that value verbatim")
    if coded:
        lines.append("- one item per non-null value of: " + ", ".join(coded)
                     + " — coded categories: quote the passage that justifies the code "
                       "(the snippet need not contain the code itself)")
    if table_row_paths:
        lines.append("- one item per row of: " + ", ".join(table_row_paths)
                     + " — the line of the source table (or the sentence) that carries that row's values")
    if table_paths:
        lines.append("- one item per table or block (its caption or header row) for: " + ", ".join(table_paths))
    if none_paths:
        lines.append("- no item is needed for: " + ", ".join(none_paths))
    inst = []
    if ent:
        inst.append(f"every {elabel} i")
        inst += [f"every {ch.get('label', ch['key'])} j" for ch in ent.get("children") or []]
    if table_row_paths:
        inst.append("every row r")
    if inst:
        lines.append("Coverage is per instance — " + ", ".join(inst)
                     + " — the same rules for the last one as for the first; never stop after the first instance.")
    lines += ['When one quote supports several values, cite it ONCE with all their paths in "field" (a list); '
              "never skip a path because its quote was already used. Omit an item rather than invent a "
              "quote; never cite a path that does not exist in your output."]
    out["evidence"] = "\n".join(lines)

    # CONFIDENCE --------------------------------------------------------------
    levels = (spec.get("confidence") or {}).get("levels") or []
    lv = " | ".join(f'"{x}"' for x in levels)
    lines = ["# CONFIDENCE (generated)", ""]
    def _group_lines(groups: list[dict]) -> list[str]:
        gl = []
        for g in groups:
            covers = ", ".join(fields_of_group(spec, g["id"])) or "the fields of this group"
            gl.append(f'  "{g["id"]}" — {g.get("label", g["id"])}: covers {covers}'
                      + (f"; {g['help']}" if g.get("help") else ""))
        return gl
    if gb["paper"]:
        lines.append('Add a "confidence" object to "paper_metadata" with EXACTLY these keys:')
        lines += _group_lines(gb["paper"])
    if gb["entry"]:
        lines.append(f'For EACH element of "{key}", add a "confidence" object with EXACTLY these keys:')
        lines += _group_lines(gb["entry"])
    if gb["child"]:
        by_child: dict[str, list[dict]] = {}
        for g in gb["child"]:
            ck = next(iter({n.split("[]")[0] for n in fields_of_group(spec, g["id"])}), None)
            by_child.setdefault(ck or "?", []).append(g)
        for ck, gs in by_child.items():
            lines.append(f'For EACH element of "{key}[].{ck}", add a "confidence" object with EXACTLY these keys:')
            lines += _group_lines(gs)
    notes = (spec.get("confidence") or {}).get("notes", True)
    lines += [f'Each value is {{"level": <one of {lv}>, "notes": {"string" if notes else "string or null"}}}.',
              '"level" reflects how reliably the values match the paper, not how complete the data is. '
              'Be conservative: prefer the next-lower level when in doubt.',
              'Emit every key even when a category was not extractable (then the lowest level, and say why in "notes").']
    out["confidence"] = "\n".join(lines)

    # RETURN FORMAT -----------------------------------------------------------
    out["return_format"] = "\n".join([
        "# RETURN FORMAT (generated)", "",
        "Return EXACTLY ONE top-level JSON object — JSON only: no markdown fences, no prose before or "
        "after, no comments, no trailing commas. It must parse with json.loads.",
        "Before returning, check: every evidence \"field\" path exists in your output; required fields "
        "are non-null; allowed values come from the listed set; numbers are JSON numbers."])
    return out


def render_prompt(spec: dict, params: dict | None = None) -> str:
    """The final prompt: the author's text with ``${params}`` substituted, plus the enabled
    generated sections (substituted in place where the text says ``${section}``, else
    appended in the fixed order). A follow-up preset (its text reads ``${previous}``) keeps
    that placeholder literal here; ``render_followup`` fills it at run time."""
    if is_followup(spec):
        return render_followup(spec, params, "${previous}")
    return _render_prompt(spec, params)


# ── follow-up presets: a prompt that reads earlier outputs instead of the paper ───────────

def is_followup(spec: dict) -> bool:
    """A preset whose prompt reads ``${previous}``: it runs as a workflow step with
    ``input.previous`` over another step's runs, cites their outputs by reference and never
    sees the PDF."""
    text = ((spec or {}).get("prompt") or {}).get("text")
    return isinstance(text, str) and "previous" in _placeholders(text)


def followup_sections(spec: dict, params: dict | None = None) -> dict[str, str]:
    """The generated sections of a follow-up preset: its output schema (no paper metadata, no
    confidence — those come from the runs), the by-reference evidence rules and the return
    format. ``previous`` is filled by the caller with the earlier outputs."""
    params = params if params is not None else resolve_params(spec)
    decl = (spec.get("prompt") or {}).get("params") or {}
    ent = spec.get("entries") or {}
    key = ent.get("key", "records")
    elabel = ent.get("label", "entry")
    skel = derive_output_schema(spec, params)
    skel.pop("paper_metadata", None)
    for el in skel.get(key) or []:
        if isinstance(el, dict):
            el.pop("confidence", None)
            for ch in ent.get("children") or []:
                for row in el.get(ch["key"]) or []:
                    if isinstance(row, dict):
                        row.pop("confidence", None)
    example = _example_path(spec)
    skel["evidence"] = [{"ref": f"r1.{example}", "field": example}]
    lines = ["# OUTPUT SCHEMA (generated — follow exactly)", "",
             (f"Return exactly ONE JSON object with these top-level keys and no others: "
              f"{', '.join(_q(k_) for k_ in skel)}."),
             "Types are shown as placeholders; \"a|b\" means one of those values.", "",
             json.dumps(skel, indent=2, ensure_ascii=False), "",
             f'One element of "{key}" per {elabel}' + (f" — {ent['help']}" if ent.get("help") else "") + ".",
             "", "FIELDS"]
    if ent.get("fields"):
        lines.append(f"{key}[]:")
        lines += [_field_line(f, params, decl) for f in ent["fields"]]
    for ch in ent.get("children") or []:
        lines.append(f"{key}[].{ch['key']}[]:")
        lines += [_field_line(f, params, decl) for f in ch.get("fields") or []]
    lines += ["", ("Use JSON numbers for integer/number fields (never strings); use null when a value "
                   "is not reported. Allowed values are exact and case-sensitive.")]
    out = {"output_schema": "\n".join(lines)}
    out["evidence"] = "\n".join([
        "# EVIDENCE (generated — by reference)", "",
        ("You have not read the paper; the earlier runs did. Provide a top-level \"evidence\" array "
         "whose items have EXACTLY these two keys:"),
        '  "ref"   — where the supporting value sits in an earlier output: "<source>.<key>[i]" for a',
        '            whole entry, "<source>.<key>[i].<field>" for one value, "<source>.<key>[i].<child>[j].<field>"',
        "            for a value of a sub-entry. <source> is r1, r2, … for the runs.",
        "            A LIST of refs when several earlier entries support one value.",
        f'  "field" — the path in YOUR output the ref supports ("{key}[i]" or "{key}[i].<field>", same grammar, no source).',
        "",
        "Never write \"snippet\" or \"page\": quotes are inherited from the referenced entries, and an item",
        "that quotes directly is dropped. Cite every entry of your output at least once — an entry-level ref",
        "inherits every quote of that earlier entry — and cite per value where the runs disagree. Never cite",
        "a ref that does not exist above; never invent an entry no earlier output supports."])
    out["return_format"] = "\n".join([
        "# RETURN FORMAT (generated)", "",
        ("Return EXACTLY ONE top-level JSON object — JSON only: no markdown fences, no prose before or "
         "after, no comments, no trailing commas. It must parse with json.loads."),
        ("Before returning, check: every evidence \"field\" path exists in your output and every \"ref\" exists "
         "in the earlier outputs; required fields are non-null; allowed values come from the listed set; "
         "numbers are JSON numbers.")])
    out["previous"] = ""
    return out


def render_followup(spec: dict, params: dict | None, previous_text: str) -> str:
    """A follow-up preset's prompt: the author's text with ``${params}`` and the follow-up
    sections substituted (``${previous}`` = the earlier outputs), unreferenced sections
    appended in the fixed order."""
    params = resolve_params(spec, params) if params is not None else resolve_params(spec)
    decl = (spec.get("prompt") or {}).get("params") or {}
    text = (spec.get("prompt") or {}).get("text") or ""
    sections = followup_sections(spec, params)
    sections["previous"] = previous_text
    used = set(_placeholders(text))
    sub = {name: render_param(decl[name], params.get(name)) for name in decl}
    for s_ in FOLLOWUP_SECTIONS:
        sub[s_] = sections[s_]
    body = string.Template(text).safe_substitute(sub)
    tail = [sections[s_] for s_ in FOLLOWUP_SECTIONS if s_ not in used and s_ != "previous"]
    if tail:
        body = body.rstrip() + "\n\n---\n\n" + "\n\n---\n\n".join(tail)
    return _collapse_blank_lines(body)


# Markers around a substituted parameter while the prompt is rendered for segments_of: private-use
# code points, placed around the value's non-blank core only, so blank-line collapsing sees the
# same newlines as in a plain render and the segments join to exactly render_prompt's text.
_MARK_OPEN, _MARK_MID, _MARK_CLOSE = "\ue000", "\ue001", "\ue002"
_MARK_RE = re.compile("\ue000([gde])([^\ue001]*)\ue001([^\ue002]*)\ue002", re.S)
_MARK_STRIP = {0xE000: None, 0xE001: None, 0xE002: None}


def _marked(text: str, name: str, kind: str) -> str:
    core = text.strip()
    if not core:
        return text
    lead = text[:len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()):]
    return f"{lead}{_MARK_OPEN}{kind}{name}{_MARK_MID}{core.translate(_MARK_STRIP)}{_MARK_CLOSE}{trail}"


def render_prompt_segments(spec: dict, params: dict | None = None,
                           given: Any = ()) -> list[dict]:
    """The rendered prompt cut into what the template says and what a parameter inserted, for
    the builder's colour-coded preview. Each segment is ``{"text", "kind"}``:

      * ``template`` — the author's text and the generated sections, the same in every run; a
        parameter's ``empty`` text (shown while the parameter is empty) is template text too
        and carries ``param``/``label``, so the preview can say which entry replaces it;
      * ``param`` — a parameter's rendered value, with ``param``, ``label`` and ``given``:
        true when the value came from the caller (``given`` names them), false when it is the
        preset's own default (an example, until the user fills the field in).

    ``"".join(s["text"] for s in segments) == render_prompt(spec, params)``."""
    decl = (spec.get("prompt") or {}).get("params") or {}
    text = _render_prompt(spec, params, given=set(given or ()))
    out: list[dict] = []

    def add(seg: dict) -> None:
        if not seg["text"]:
            return
        if out and seg["kind"] == "template" and out[-1]["kind"] == "template" \
                and "param" not in seg and "param" not in out[-1]:
            out[-1]["text"] += seg["text"]
        else:
            out.append(seg)

    pos = 0
    for m in _MARK_RE.finditer(text):
        add({"text": text[pos:m.start()], "kind": "template"})
        kind, name, core = m.group(1), m.group(2), m.group(3)
        label = (decl.get(name) or {}).get("label") or name
        if kind == "e":
            add({"text": core, "kind": "template", "param": name, "label": label})
        else:
            add({"text": core, "kind": "param", "param": name, "label": label, "given": kind == "g"})
        pos = m.end()
    add({"text": text[pos:], "kind": "template"})
    return out


def given_params(spec: dict, overrides: dict | None) -> list[str]:
    """The declared parameters a caller actually set: the names resolve_params lets through."""
    decl = (spec.get("prompt") or {}).get("params") or {}
    return [n for n, v in (overrides or {}).items()
            if n in decl and v is not None and v != "" and v != []]


def _render_prompt(spec: dict, params: dict | None = None, *, given: set | None = None) -> str:
    """render_prompt; with ``given`` (a set of parameter names) each substituted value is wrapped
    in markers for render_prompt_segments: kind ``g`` given, ``d`` the declared default, ``e`` the
    parameter's ``empty`` text."""
    params = resolve_params(spec, params) if params is not None else resolve_params(spec)
    prompt = spec.get("prompt") or {}
    decl = prompt.get("params") or {}
    enabled = [s for s in GENERATED_SECTIONS if s in (prompt.get("generate") or [])]
    if any(gb for gb in groups_by_scope(spec).values()) is False:
        enabled = [s for s in enabled if s != "confidence"]
    if not any(groups_by_scope(spec).values()):
        enabled = [s for s in enabled if s != "confidence"]
    sections = generated_sections(spec, params)
    text = prompt.get("text") or ""
    used = set(_placeholders(text))
    if given is None:
        sub = {name: render_param(decl[name], params.get(name)) for name in decl}
    else:
        sub = {}
        for name in decl:
            val = _render_param(decl[name], params.get(name))
            if val:
                sub[name] = _marked(val, name, "g" if name in given else "d")
            else:
                sub[name] = _marked(str(decl[name].get("empty") or ""), name, "e")
    for s in GENERATED_SECTIONS:
        sub[s] = sections[s] if s in enabled else ""
    body = string.Template(text).safe_substitute(sub)
    tail = [sections[s] for s in enabled if s not in used]
    if tail:
        body = body.rstrip() + "\n\n---\n\n" + "\n\n---\n\n".join(tail)
    return _collapse_blank_lines(body)


# ── post-extraction validation ────────────────────────────────────────────────

_MAGNITUDE_NUM = re.compile(r"-?\d+(?:[.,]\d+)?")


def _magnitude_issues(spec: dict, entry: dict, at: str) -> list[dict]:
    """The paper states a magnitude ("earnings decline by 2 percent") and the extracted estimates
    are all something else. Usually right and confusing: the stated number is a different quantity
    (the fifth year, not the pooled effect), so it belongs to its own estimand. Flag it so the
    reviewer sees the discrepancy instead of comparing two numbers by eye and distrusting both."""
    rv = ((spec.get("display") or {}).get("review") or {})
    res, mag_field = rv.get("results") or {}, rv.get("magnitude")
    if not mag_field or not res.get("value"):
        return []
    text = entry.get(mag_field)
    if not isinstance(text, str) or not text.strip():
        return []
    # years and counts are not magnitudes ("2 percent in 2019", "N = 12,410")
    stated = [v for v in (abs(float(m.group(0).replace(",", "."))) for m in _MAGNITUDE_NUM.finditer(text))
              if v and not (1900 <= v <= 2100) and v < 1000]
    rows = entry.get(res["child"]) if isinstance(entry.get(res["child"]), list) else []
    got = [abs(float(r[res["value"]])) for r in rows
           if isinstance(r, dict) and isinstance(r.get(res["value"]), (int, float)) and not isinstance(r.get(res["value"]), bool)]
    if not stated or not got:
        return []
    # EVERY number the sentence states should be reproduced by some estimate: an abstract that
    # quotes 2 and 3 percent against estimates of 1.5 and 2.0 is two claims about two quantities,
    # and one coincidental match must not hide the other's absence. The scales 1 / 100 are both
    # tried, because a paper says "2 percent" for an estimate printed as 0.02 or as 2.
    near = lambda a, b: abs(a - b) <= max(5e-3, 0.05 * max(a, b))   # noqa: E731
    missing = [s for s in stated if not any(near(s, g) or near(s, g * 100) or near(s, g / 100) for g in got)]
    if not missing:
        return []
    return [{"path": f"{at}.{mag_field}", "code": "magnitude_unmatched",
             "message": f"the paper states {text!r} but no extracted estimate reproduces "
                        + (f"{missing[0]:g}" if len(missing) == 1 else ", ".join(f"{m:g}" for m in missing))
                        + " — if that is a different quantity (another horizon, another subgroup), give it its own estimand"}]


def _estimand_issues(spec: dict, child: dict, rows: list, at: str) -> list[dict]:
    """A preset whose review declares an ``estimand`` and a ``role`` states an invariant: several
    rows may estimate the same quantity, but exactly ONE of them is the preferred estimate. Two
    "main" rows for one estimand means either the estimand key is too coarse (two different
    quantities under one key) or the preferred estimate was not chosen — both need a human."""
    res = (((spec.get("display") or {}).get("review") or {}).get("results") or {})
    if res.get("child") != child.get("key") or not res.get("estimand") or not res.get("role"):
        return []
    seen: dict[str, int] = {}
    out = []
    for j, row in enumerate(rows):
        if not isinstance(row, dict) or row.get(res["role"]) != "main":
            continue
        key = str(row.get(res["estimand"]) or "").strip()
        if not key:
            continue
        if key in seen:
            out.append({"path": f"{at}.{child['key']}[{j}]", "code": "duplicate_main",
                        "message": f"a second preferred estimate for {key!r} (the first is row {seen[key]}): split the estimand or make one of them supporting"})
        else:
            seen[key] = j
    return out


def validate_result(obj: dict, spec: dict, params: dict | None = None) -> list[dict]:
    """What the model got structurally wrong, for triage — never blocks persistence.
    Each issue: ``{"path", "code", "message"}``."""
    issues: list[dict] = []
    if not isinstance(obj, dict):
        return [{"path": "$", "code": "not_object", "message": "result is not a JSON object"}]
    params = params if params is not None else resolve_params(spec)
    decl = (spec.get("prompt") or {}).get("params") or {}
    idx = field_index(spec)
    ent = spec.get("entries") or {}
    key = ent.get("key")
    gen = (spec.get("prompt") or {}).get("generate")
    gen = list(GENERATED_SECTIONS) if gen is None else gen
    # A frozen prompt (no generated sections) asks for confidence the old way — a per-entry
    # ``extraction_confidence`` block keyed by the same group names — and states its own
    # evidence rules, so per-value coverage is not something it was asked for.
    legacy_conf_ok = "confidence" not in gen
    coverage = "evidence" in gen

    def rated(node: dict, gid: str) -> bool:
        if isinstance(node.get("confidence"), dict) and gid in node["confidence"]:
            return True
        return legacy_conf_ok and isinstance(node.get("extraction_confidence"), dict) and gid in node["extraction_confidence"]

    def check_fields(node: dict, fields: list[dict], at: str) -> None:
        for f in fields:
            p = f"{at}.{f['name']}"
            v = node.get(f["name"])
            if v is None:
                if f.get("required"):
                    issues.append({"path": p, "code": "missing_required", "message": "required field is null or absent"})
                continue
            t = f.get("type")
            if t in ("integer", "number") and not (isinstance(v, (int, float)) and not isinstance(v, bool)):
                issues.append({"path": p, "code": "not_number", "message": f"expected a JSON number, got {type(v).__name__}"})
            elif t in ("integer", "number") and f.get("range") and not (f["range"][0] <= v <= f["range"][1]):
                issues.append({"path": p, "code": "out_of_range", "message": f"{v} outside [{f['range'][0]}, {f['range'][1]}]"})
            elif t == "enum" and not f.get("allow_other"):
                vals = _opt_values(f, params, decl)
                if vals and v not in vals and str(v) not in [str(x) for x in vals]:
                    issues.append({"path": p, "code": "not_in_options", "message": f"{v!r} is not an allowed value"})
            elif t == "multi":
                vals = _opt_values(f, params, decl)
                if not isinstance(v, list):
                    issues.append({"path": p, "code": "not_list", "message": "expected an array"})
                elif vals and not f.get("allow_other"):      # with allow_other a term of the paper's own is a value
                    for x in v:
                        if x not in vals and str(x) not in [str(o) for o in vals]:
                            issues.append({"path": p, "code": "not_in_options", "message": f"{x!r} is not an allowed value"})
            elif t == "table" and not isinstance(v, list):
                issues.append({"path": p, "code": "not_table", "message": "expected an array of row objects"})

    pm = obj.get("paper_metadata")
    if isinstance(pm, dict):
        check_fields(pm, (spec.get("paper") or {}).get("fields") or [], "paper_metadata")
        if not pm.get("title"):
            issues.append({"path": "paper_metadata.title", "code": "missing_required", "message": "title is empty"})
    else:
        issues.append({"path": "paper_metadata", "code": "missing", "message": "no paper_metadata object"})
    for gid in [g["id"] for g in groups_by_scope(spec)["paper"]]:
        if not (isinstance(pm, dict) and isinstance(pm.get("confidence"), dict) and gid in pm["confidence"]):
            issues.append({"path": "paper_metadata.confidence." + gid, "code": "missing_confidence", "message": "no rating"})

    arr = obj.get(key) if key else None
    if key and not isinstance(arr, list):
        issues.append({"path": key, "code": "missing", "message": f'no "{key}" array'})
        arr = []
    egroups = [g["id"] for g in groups_by_scope(spec)["entry"]]
    for i, el in enumerate(arr or []):
        at = f"{key}[{i}]"
        if not isinstance(el, dict):
            issues.append({"path": at, "code": "not_object", "message": "entry is not an object"}); continue
        check_fields(el, ent.get("fields") or [], at)
        for gid in egroups:
            if not rated(el, gid):
                issues.append({"path": f"{at}.confidence.{gid}", "code": "missing_confidence", "message": "no rating"})
        issues += _magnitude_issues(spec, el, at)
        for ch in ent.get("children") or []:
            rows = el.get(ch["key"])
            if rows is None:
                continue
            if not isinstance(rows, list):
                issues.append({"path": f"{at}.{ch['key']}", "code": "not_list", "message": "expected an array"}); continue
            issues += _estimand_issues(spec, ch, rows, at)
            cgroups = [g["id"] for g in groups_by_scope(spec)["child"]
                       if ch["key"] in {n.split("[]")[0] for n in fields_of_group(spec, g["id"])}]
            for j, row in enumerate(rows):
                cat = f"{at}.{ch['key']}[{j}]"
                if not isinstance(row, dict):
                    issues.append({"path": cat, "code": "not_object", "message": "sub-entry is not an object"}); continue
                check_fields(row, ch.get("fields") or [], cat)
                for gid in cgroups:
                    if not rated(row, gid):
                        issues.append({"path": f"{cat}.confidence.{gid}", "code": "missing_confidence", "message": "no rating"})

    # evidence: every path must parse and exist; every 'value' field wants an item
    cited: set[str] = set()
    ev = obj.get("evidence")
    if isinstance(ev, list):
        for n, item in enumerate(ev):
            if not isinstance(item, dict):
                continue
            fps = item.get("field")
            if fps is None and isinstance(item.get("fields"), list):
                fps = item["fields"]
            for fp in (fps if isinstance(fps, list) else [fps]):   # a list = one quote reused for several values
                info = parse_path(fp, spec)
                if info is None or not info["valid"]:
                    issues.append({"path": f"evidence[{n}].field", "code": "bad_path", "message": f"{fp!r} is not a valid path"})
                    continue
                if _path_exists(obj, fp, key):
                    cited.add(_norm_path(fp))
                else:
                    issues.append({"path": f"evidence[{n}].field", "code": "dangling_path", "message": f"{fp!r} does not exist in the output"})
            if not isinstance(item.get("page"), int):
                issues.append({"path": f"evidence[{n}].page", "code": "bad_page", "message": "page must be an integer"})
    if coverage:
        for p in _value_paths(obj, spec):
            if _norm_path(p) not in cited:
                issues.append({"path": p, "code": "uncited_value", "message": "value has no evidence item"})
        for p, what in _row_paths(obj, spec):
            if _norm_path(p) not in cited:
                issues.append({"path": p, "code": "uncited_row", "message": f"{what} has no evidence item"})
    return issues


def _row_paths(obj: dict, spec: dict) -> list[tuple[str, str]]:
    """Every present instance that declares ``evidence: row`` — the entry itself, a sub-entry,
    a table row — with a word for what it is. These want one identifying item each."""
    out: list[tuple[str, str]] = []

    def table_rows(node: dict, fields: list[dict], at: str) -> None:
        for f in fields:
            if f.get("type") == "table" and f.get("evidence") == "row" and isinstance(node.get(f["name"]), list):
                out.extend((f"{at}.{f['name']}[{r}]", f"{f.get('label') or f['name']} row") for r in range(len(node[f["name"]])))

    pm = obj.get("paper_metadata")
    if isinstance(pm, dict):
        table_rows(pm, (spec.get("paper") or {}).get("fields") or [], "paper_metadata")
    ent = spec.get("entries") or {}
    key = ent.get("key")
    arr = obj.get(key) if key else None
    if isinstance(arr, dict):
        arr = arr.get("_table")
    for i, el in enumerate(arr or []):
        if not isinstance(el, dict):
            continue
        at = f"{key}[{i}]"
        if ent.get("evidence") == "row":
            out.append((at, ent.get("label") or key))
        table_rows(el, ent.get("fields") or [], at)
        for ch in ent.get("children") or []:
            for j, row in enumerate(el.get(ch["key"]) or []):
                if not isinstance(row, dict):
                    continue
                cat = f"{at}.{ch['key']}[{j}]"
                if ch.get("evidence") == "row":
                    out.append((cat, ch.get("label") or ch["key"]))
                table_rows(row, ch.get("fields") or [], cat)
    return out


def _norm_path(p: str) -> str:
    return (p or "").strip().replace("._table[", "[")


def _path_exists(obj: dict, path: str, key: str | None) -> bool:
    p = _norm_path(path)
    node: Any = obj
    pos = 0
    while pos < len(p):
        m = _SEG.match(p, pos)
        if not m:
            return False
        name, i = m.group(1), m.group(2)
        if not isinstance(node, dict) or name not in node:
            return False
        node = node[name]
        if isinstance(node, dict) and isinstance(node.get("_table"), list):
            node = node["_table"]
        if i is not None:
            if not isinstance(node, list) or int(i) >= len(node):
                return False
            node = node[int(i)]
        pos = m.end()
    return True


def _value_paths(obj: dict, spec: dict) -> list[str]:
    """Every present, non-null value whose field declares ``evidence: value``."""
    out: list[str] = []
    pm = obj.get("paper_metadata")
    if isinstance(pm, dict):
        for f in (spec.get("paper") or {}).get("fields") or []:
            if f.get("evidence") == "value" and pm.get(f["name"]) is not None:
                out.append(f"paper_metadata.{f['name']}")
    ent = spec.get("entries") or {}
    key = ent.get("key")
    arr = obj.get(key) if key else None
    if isinstance(arr, dict):
        arr = arr.get("_table")
    for i, el in enumerate(arr or []):
        if not isinstance(el, dict):
            continue
        for f in ent.get("fields") or []:
            if f.get("evidence") == "value" and el.get(f["name"]) is not None:
                out.append(f"{key}[{i}].{f['name']}")
        for ch in ent.get("children") or []:
            for j, row in enumerate(el.get(ch["key"]) or []):
                if not isinstance(row, dict):
                    continue
                for f in ch.get("fields") or []:
                    if f.get("evidence") == "value" and row.get(f["name"]) is not None:
                        out.append(f"{key}[{i}].{ch['key']}[{j}].{f['name']}")
    return out


# ── the schema row ────────────────────────────────────────────────────────────

EVIDENCE_ITEM_COLUMNS = {"n": ("integer",), "page": ("integer",), "kind": ("enum", "string"),
                         "text": ("text", "string"), "bears_on": ("list",)}


def _items_table(rv: dict, spec: dict, E, W) -> tuple[str | None, dict | None]:
    """The reader's items table ``rv["items"]`` names: a TABLE field of the entry or of the paper,
    one row per item with ``n`` (its number), ``page``, ``kind`` (passage | table), ``text`` (the
    passage verbatim, or a table as markdown) and ``bears_on`` (the fields it supports); ``note`` is
    optional. Rows, not a text block: the workspace reads them without parsing, a coder can edit
    them, and the text column is flagged verbatim so public copies cut it to a quotation. On the
    paper, the items are the paper's pooled evidence and a document may carry no entry at all (a
    blind coding starts empty). Returns (where, field): ("entry" | "paper", the field), or (None,
    None) after the error."""
    efields = {f.get("name"): f for f in ((spec.get("entries") or {}).get("fields") or []) if isinstance(f, dict)}
    pfields = {f.get("name"): f for f in ((spec.get("paper") or {}).get("fields") or []) if isinstance(f, dict)}
    name = rv.get("items")
    where, items = ("entry", efields[name]) if name in efields else ("paper", pfields[name]) if name in pfields else (None, None)
    if items is None or items.get("type") != "table":
        E("$.display.review.items must name a table field of the entry or the paper that holds the reader's items (one row per item)")
        return None, None
    cols = {c.get("name"): c for c in (items.get("columns") or []) if isinstance(c, dict)}
    for cname, types in EVIDENCE_ITEM_COLUMNS.items():
        if cname not in cols:
            E(f"$.display.review.items: the table {name!r} needs a column {cname!r} ({' or '.join(types)})")
        elif cols[cname].get("type") not in types:
            E(f"$.display.review.items: column {cname!r} of {name!r} must be {' or '.join(types)}, not {cols[cname].get('type')!r}")
    if "text" in cols and cols["text"].get("verbatim") is not True:
        W(f"$.display.review.items: column 'text' of {name!r} holds passages of the paper; flag it verbatim so public copies cut it")
    return where, items


def _validate_evidence_review(rv: dict, spec: dict, E, W) -> None:
    """display.review.layout "evidence": ``items`` names the reader's items table (see
    ``_items_table``); ``paper_fields`` narrows the study fields offered when no item bears on
    them."""
    pnames = {f.get("name") for f in ((spec.get("paper") or {}).get("fields") or []) if isinstance(f, dict)}
    for k in sorted(set(rv) - {"layout", "items", "paper_fields"}):
        E(f"$.display.review: unknown key {k!r} (an evidence review takes items and paper_fields)")
    _items_table(rv, spec, E, W)
    pf = rv.get("paper_fields")
    if pf is not None and (not isinstance(pf, list) or any(n not in pnames for n in pf)):
        E("$.display.review.paper_fields must list paper fields (those offered when no item bears on them)")


def _validate_stages_review(rv: dict, spec: dict, E, W) -> None:
    """display.review.layout "stages": ``items`` names the reader's items table (see
    ``_items_table``) and ``stages`` the ordered stages a coder works through. Each stage is
    ``{id, label, help, …}`` naming the fields of one level — ``paper_fields``, ``fields`` (of the
    entry) or ``child`` + ``child_fields`` (of that child) — or several together: the paper's
    cells, then each entry's cells, then its rows under them. A stage with a paper table and a
    child may carry ``accept_rows: {from, child, id_column, id_field, verdict_column, accepted,
    task_column?}``: every row of the table ``from`` gets a "＋ row" button that copies its
    same-named columns into a new row of ``child`` under the entry the ``task_column`` names
    (the only entry, or one the coder picks), writes the row's ``id_column`` into the new row's
    ``id_field`` and sets the table row's ``verdict_column`` to ``accepted`` — the model's
    estimates verified into the coder's rows, never retyped. Its optional ``lookup: {table,
    key_column, take_column, into_field}`` takes one more value from another paper table: the row
    of ``table`` whose ``key_column`` equals the accepted row's, its ``take_column`` written into
    the child's ``into_field`` (the coder's outcome id from the alignment, say). A stage with a child may carry
    ``copy_from_sibling: {when, fields}``: a row's button copies the
    listed fields from the sibling row whose boolean ``when`` field is true (the reference arm's
    sample, say). An entry or child stage may carry ``auto_id: {field, first?, next}`` — a list of
    them, one per level, on a stage with the entry's fields and a child's — what "add" writes into
    ``field`` (a string field of that level): ``first`` when no sibling has a value there, else
    ``next`` with ``{n}`` the smallest number not yet used (``{"field": "arm_id", "first": "C",
    "next": "T{n}"}`` gives C, T1, T2 …). A stage may carry ``evidence: "none"``: it shows no
    evidence items — no list, no "other evidence" fold, none of them lit in the PDF — so the coder
    judges from the paper itself (a blind judgment); the page tags of a paper table's rows still
    open the PDF. A stage may carry ``sections: [{label, help?, fields}]``: its paper and entry
    fields are drawn in labelled blocks, stacked, in that order (a field in no section comes after
    them as today; ``inline`` pairs still apply inside a block). A table field may say ``display:
    "stacked"`` (with ``lead`` naming the column drawn as each block's head, the first by default):
    one block per row — the row's page tag and the head's first line, the rest of the head as a
    paragraph, then the other columns as label-and-control lines — instead of a table; the cells,
    the "＋ row" and the "✕" are the table's own. Such a table may say ``inline: [[column names…], …]``:
    each group's columns are drawn on one line inside every block (a text or string column takes
    the remaining width). The workspace shows a stage in its left panel — the instruction, the items whose
    bears_on meets its fields as one bare list (page and quote) with a cursor over them, then its
    cells (once), then a "next" button — and the PDF column, collapsed to a strip until opened
    (two fifths of the window by default), follows the cursor to the current item's page while
    open; a paper-level items table is placed under every entry. The items table is never a cell.
    A field in no stage is reachable only from the Fields view: a warning."""
    pfields = {f.get("name"): f for f in ((spec.get("paper") or {}).get("fields") or []) if isinstance(f, dict)}
    ent = spec.get("entries") or {}
    efields = {f.get("name"): f for f in (ent.get("fields") or []) if isinstance(f, dict)}
    kids = {c.get("key"): {f.get("name"): f for f in (c.get("fields") or []) if isinstance(f, dict)}
            for c in (ent.get("children") or []) if isinstance(c, dict)}
    for k in sorted(set(rv) - {"layout", "items", "stages", "verify"}):
        E(f"$.display.review: unknown key {k!r} (a staged review takes items, stages and verify)")
    if rv.get("verify") not in (None, "entry", "paper"):
        E("$.display.review.verify must be 'entry' (each entry verified or flagged, the default) or 'paper' (the coder builds the entries: no per-entry verdict, one 'done' for the paper)")
    _items_table(rv, spec, E, W)
    stages = rv.get("stages")
    if not isinstance(stages, list) or not stages:
        E("$.display.review.stages must list at least one stage ({id, label, help, paper_fields | fields | child + child_fields})")
        return
    seen: set[str] = set()
    covered: set[str] = set()
    for i, st in enumerate(stages):
        at = f"$.display.review.stages[{i}]"
        if not isinstance(st, dict):
            E(f"{at} must be an object"); continue
        for k in st:
            if k not in _ALLOWED_KEYS["stage"]:
                E(f"{at}: unknown key {k!r}")
        sid = st.get("id")
        if not isinstance(sid, str) or not NAME_RE.match(sid):
            E(f"{at}.id must match ^[A-Za-z_][A-Za-z0-9_]*$")
        elif sid in seen:
            E(f"{at}.id {sid!r} is duplicated")
        else:
            seen.add(sid)
        if not (isinstance(st.get("label"), str) and st["label"].strip()):
            E(f"{at}.label is required")
        if not (isinstance(st.get("help"), str) and st["help"].strip()):
            W(f"{at}: no help — the coder gets no instruction at the top of the stage")
        if st.get("evidence") not in (None, "items", "none"):
            E(f"{at}.evidence must be 'items' (the default) or 'none' (the stage lists no evidence items, folds none away and lights none in the PDF — the coder judges from the paper)")
        levels = [k for k in ("paper_fields", "fields", "child", "children") if st.get(k) is not None]
        if not levels or (st.get("child") is None) != (st.get("child_fields") is None) or (st.get("child") is not None and st.get("children") is not None):
            E(f"{at} must name fields of at least ONE level (paper_fields; fields, the entry; child + child_fields, or children: [{{key, fields}}]), alone or together")
            continue
        kidspec = list(st.get("children") or []) + ([{"key": st["child"], "fields": st["child_fields"]}] if st.get("child") is not None else [])
        ok, kid_keys = True, []
        for j, kd in enumerate(kidspec):
            if not isinstance(kd, dict) or set(kd) - _ALLOWED_KEYS["stage_child"] or kd.get("key") not in kids or kd.get("key") in kid_keys:
                E(f"{at}.children[{j}] must be {{key: a child of the entries, fields: [...]}}, each child once"); ok = False
                continue
            kid_keys.append(kd["key"])
        if not ok:
            continue
        both = st.get("fields") is not None and bool(kid_keys)        # the entry's cells, then its rows
        level = "child" if kid_keys else levels[0]                    # where the rows, auto ids and copies live
        ck = kid_keys[0] if len(kid_keys) == 1 else None
        parts = []                                                     # (key, names, known, what) per level named
        if st.get("paper_fields") is not None:
            parts.append(("paper_fields", st["paper_fields"], pfields, "a paper field"))
        if st.get("fields") is not None:
            parts.append(("fields", st["fields"], efields, "an entry field"))
        for j, kd in enumerate(kidspec):
            parts.append(("child_fields" if st.get("child") is not None else f"children[{j}].fields", kd["fields"], kids[kd["key"]], f"a field of {kd['key']!r}"))
        for key, names, known, what in parts:
            if not isinstance(names, list) or not names:
                E(f"{at}.{key} must be a non-empty list of field names"); ok = False
                continue
            for n in names:
                if n not in known:
                    E(f"{at}.{key}: {n!r} is not {what}")
                elif n == rv.get("items"):
                    E(f"{at}: the items table {n!r} is drawn as evidence, not as a cell")
                else:
                    covered.add(n)
        if not ok:
            continue
        ai = st.get("auto_id")
        if ai is not None:
            homes = ([(efields, "a string field of the entry")] if st.get("fields") is not None else []) \
                + [(kids[k], f"a string field of {k!r}") for k in kid_keys]
            many = both or len(kid_keys) > 1
            if not homes:
                E(f"{at}.auto_id only applies to an entry or child stage")
            elif not isinstance(ai, (dict, list)) or (isinstance(ai, list) and not many):
                E(f"{at}.auto_id must be an object {{field, first?, next}}" + (" — a list of them only on a stage with the entry's fields and a child's" if isinstance(ai, list) else ""))
            else:
                for a in (ai if isinstance(ai, list) else [ai]):
                    if not isinstance(a, dict):
                        E(f"{at}.auto_id must be an object {{field, first?, next}} (or a list of them)"); continue
                    for k in sorted(set(a) - _ALLOWED_KEYS["auto_id"]):
                        E(f"{at}.auto_id: unknown key {k!r}")
                    if not any((known.get(a.get("field")) or {}).get("type") == "string" for known, _ in homes):
                        E(f"{at}.auto_id.field must name " + " or ".join(w for _, w in homes))
                    if not isinstance(a.get("next"), str) or "{n}" not in a["next"]:
                        E(f"{at}.auto_id.next must be a string containing {{n}}")
                    if "first" in a and not isinstance(a["first"], str):
                        E(f"{at}.auto_id.first must be a string")
                    fv = a.get("first_values")
                    if fv is not None and (not isinstance(fv, dict) or not fv or any(not any(k in known for known, _ in homes) for k in fv)):
                        E(f"{at}.auto_id.first_values must map fields of the stage's levels to the values the first row starts with")
        ar = st.get("accept_rows")
        if ar is not None:
            tbl = pfields.get(ar.get("from")) if isinstance(ar, dict) else None
            cols = {c.get("name"): c for c in (tbl.get("columns") or []) if isinstance(c, dict)} if tbl and tbl.get("type") == "table" else None
            kid = kids.get(ar.get("child")) if isinstance(ar, dict) else None
            vcol = (cols or {}).get((ar or {}).get("verdict_column")) if isinstance(ar, dict) else None
            vopts = [o.get("value") if isinstance(o, dict) else o for o in ((vcol or {}).get("options") or [])] if isinstance(vcol, dict) else []
            if (not isinstance(ar, dict) or set(ar) - _ALLOWED_KEYS["accept"] or cols is None or kid is None
                    or ar.get("id_column") not in cols or (kid.get(ar.get("id_field")) or {}).get("type") != "string"
                    or (vcol or {}).get("type") != "enum" or ar.get("accepted") not in vopts
                    or ("task_column" in ar and ar["task_column"] not in cols) or ("group_by" in ar and ar["group_by"] not in cols)
                    or ("skip_fields" in ar and (not isinstance(ar["skip_fields"], list) or any(n not in kid for n in ar["skip_fields"])))):
                E(f"{at}.accept_rows needs from (a paper table field) with id_column, verdict_column (an enum column), accepted (one of its options) and, "
                  f"when given, task_column and group_by (columns of it); child with id_field (a string field of it)")
            elif ar.get("child") not in kid_keys:
                E(f"{at}.accept_rows.child must be a child of the stage")
            lk = ar.get("lookup") if isinstance(ar, dict) else None
            if lk is not None:
                for l1 in (lk if isinstance(lk, list) else [lk]):
                    lt = pfields.get(l1.get("table")) if isinstance(l1, dict) else None
                    lcols = {c.get("name") for c in (lt.get("columns") or []) if isinstance(c, dict)} if lt and lt.get("type") == "table" else set()
                    if (not isinstance(l1, dict) or set(l1) - _ALLOWED_KEYS["lookup"] or not lcols
                            or l1.get("key_column") not in lcols or l1.get("take_column") not in lcols
                            or (cols is None or l1.get("key_column") not in cols)
                            or (kid is None or (l1.get("into_field") != "$entry" and l1.get("into_field") not in kid))):
                        E(f"{at}.accept_rows.lookup needs table (a paper table field) with key_column (also a column of from) and take_column, "
                          f"and into_field (a field of the child, or $entry for the entry the row goes under)")
        lks = st.get("link")
        if lks is not None:
            for j, lk in enumerate(lks if isinstance(lks, list) else [None]):
                kd = kids.get(lk.get("child")) if isinstance(lk, dict) else None
                if (not isinstance(lk, dict) or set(lk) - _ALLOWED_KEYS["link"] or kd is None or lk.get("child") not in kid_keys
                        or any(lk.get(k) not in kd for k in ("field", "value", "label"))
                        or any(k in lk and (kd.get(lk[k]) or {}).get("type") != "boolean" for k in ("when", "skip_when"))):
                    E(f"{at}.link[{j}] needs child (a child of the stage), field, value and label (fields of it) and, when given, when and skip_when (boolean fields of it)")
        _validate_sections_inline(st, set(st.get("paper_fields") or []) | set(st.get("fields") or []), E, at)   # inline groups, sections
        mt = st.get("match")
        if mt is not None:
            tbl = pfields.get(mt.get("table")) if isinstance(mt, dict) else None
            mcols = {c.get("name") for c in (tbl.get("columns") or []) if isinstance(c, dict)} if tbl and tbl.get("type") == "table" else None
            if (not isinstance(mt, dict) or set(mt) - _ALLOWED_KEYS["match"] or mcols is None or mt.get("table") not in (st.get("paper_fields") or [])
                    or not isinstance(mt.get("columns"), dict) or not mt["columns"]):
                E(f"{at}.match needs table (a paper table field of the stage) and columns {{column: {{from, value, label}}}}")
            else:
                for cn, mc in mt["columns"].items():
                    lvl = mc.get("from") if isinstance(mc, dict) else None
                    known = efields if lvl == "entry" else kids.get(lvl)
                    if (cn not in mcols or not isinstance(mc, dict) or set(mc) - _ALLOWED_KEYS["match_col"] or known is None
                            or mc.get("value") not in known or mc.get("label") not in known
                            or ("skip_when" in mc and (known.get(mc["skip_when"]) or {}).get("type") != "boolean")):
                        E(f"{at}.match.columns.{cn}: must be a column of the table, with from ('entry' or a child of the entries), its value and label fields, and skip_when a boolean field of it when given")
        cs = st.get("copy_from_sibling")
        if cs is not None:
            ck2 = cs.get("child") if isinstance(cs, dict) and cs.get("child") else ck
            if ck2 is None:
                E(f"{at}.copy_from_sibling only applies to a child stage (one with child + child_fields, or children with its child named)")
            elif (not isinstance(cs, dict) or set(cs) - _ALLOWED_KEYS["copy"] or ck2 not in kids or ck2 not in kid_keys
                  or (kids[ck2].get(cs.get("when")) or {}).get("type") != "boolean"
                  or not isinstance(cs.get("fields"), list) or not cs["fields"]
                  or any(n not in kids[ck2] for n in cs["fields"])):
                E(f"{at}.copy_from_sibling needs 'when' (a boolean field of {ck2!r}) and 'fields' (fields of {ck2!r})")
    declared = [n for n in pfields] + [n for n in efields] + [n for ch in kids.values() for n in ch]
    for n in declared:
        if n not in covered and n != rv.get("items"):
            W(f"$.display.review.stages: {n!r} is in no stage (reachable only from the Fields view)")


def _validate_sections_inline(obj: dict, own: set, E, at: str) -> None:
    """The ``inline`` and ``sections`` grammar a stage and a template's block share: ``inline``
    lists groups of two or more of the stage's own fields drawn on one line; ``sections`` lists
    ``{label, help?, fields}`` blocks, each field of the stage in at most one."""
    il = obj.get("inline")                                             # groups of fields drawn on one line
    if il is not None:
        if (not isinstance(il, list) or not il
                or any(not isinstance(g, list) or len(g) < 2 or any(not isinstance(n, str) or n not in own for n in g) for g in il)):
            E(f"{at}.inline must list groups of two or more of the stage's paper or entry fields (drawn on one line)")
    secs = obj.get("sections")                                         # sub-panels: the stage's fields in labelled blocks
    if secs is not None:
        placed: set[str] = set()
        if not isinstance(secs, list) or not secs:
            E(f"{at}.sections must be a non-empty list of {{label, help?, fields}}")
        for j, sc in enumerate(secs if isinstance(secs, list) else []):
            sat = f"{at}.sections[{j}]"
            if not isinstance(sc, dict):
                E(f"{sat} must be an object {{label, help?, fields}}"); continue
            for k in sorted(set(sc) - _ALLOWED_KEYS["section"]):
                E(f"{sat}: unknown key {k!r}")
            if not (isinstance(sc.get("label"), str) and sc["label"].strip()):
                E(f"{sat}.label is required")
            if "help" in sc and not isinstance(sc["help"], str):
                E(f"{sat}.help must be a string")
            names = sc.get("fields")
            if not isinstance(names, list) or not names or any(not isinstance(n, str) for n in names):
                E(f"{sat}.fields must be a non-empty list of the stage's paper or entry fields"); continue
            for n in names:
                if n not in own:
                    E(f"{sat}.fields: {n!r} is not a paper or entry field of this stage")
                elif n in placed:
                    E(f"{sat}.fields: {n!r} is already in another section")
                placed.add(n)


def _validate_criteria_review(rv: dict, spec: dict, E) -> None:
    """display.review.layout "criteria": ``criteria`` lists, per criterion, the entry field holding
    the call (enum or boolean) and, optionally, the fields holding the model's probability (number),
    its reasoning (text) and why a reviewer changed the call (enum), plus ``hidden`` fields the row
    stands for (passages kept as text, say); ``sides`` maps "for"/"against" to the evidence source
    labels (default supporting / contradictory + questioning), each a string or a list; ``fields`` lists what
    follows the criteria; ``blind`` hides the model's probability, reasoning and the why-changed field
    until the coder has made the call; ``quotes: "mixed"`` lists a criterion's quotes without sides, in
    one fixed random order, so nothing about the model's reading shows."""
    enames = {f.get("name"): f for f in ((spec.get("entries") or {}).get("fields") or []) if isinstance(f, dict)}
    crit = rv.get("criteria")
    if not isinstance(crit, list) or not crit:
        E("$.display.review.criteria must list at least one criterion ({call, probability?, reasoning?, overturn?, hidden?})")
        crit = []
    for i, c in enumerate(crit):
        at = f"$.display.review.criteria[{i}]"
        if not isinstance(c, dict):
            E(f"{at} must be an object"); continue
        if (enames.get(c.get("call")) or {}).get("type") not in ("enum", "boolean"):
            E(f"{at}.call must name an enum or boolean entry field")
        for k, types in (("probability", ("number", "integer")), ("reasoning", ("text", "string")), ("overturn", ("enum",))):
            if c.get(k) is not None and (enames.get(c[k]) or {}).get("type") not in types:
                E(f"{at}.{k} must name a {' or '.join(types)} entry field")
        for n in c.get("hidden") or []:
            if n not in enames:
                E(f"{at}.hidden: {n!r} is not an entry field")
    for n in rv.get("fields") or []:
        if n not in enames:
            E(f"$.display.review.fields: {n!r} is not an entry field")
    sides = rv.get("sides")
    ok_label = lambda v: (isinstance(v, str) and v.strip()) or (isinstance(v, list) and v and all(isinstance(x, str) and x.strip() for x in v))   # noqa: E731
    if sides is not None and (not isinstance(sides, dict) or not set(sides) <= {"for", "against"} or not all(ok_label(v) for v in sides.values())):
        E("$.display.review.sides must map 'for' and/or 'against' to an evidence source label or a list of them")
    if rv.get("quotes") is not None and rv["quotes"] not in ("sides", "mixed"):
        E("$.display.review.quotes must be 'sides' (for and against, labelled) or 'mixed' (one unlabelled list in a fixed random order)")
    if rv.get("blind") is not None and not isinstance(rv["blind"], bool):
        E("$.display.review.blind must be true or false (the coder calls first; the model's probability and reasoning show after)")


def field_defs_for(spec: dict) -> dict:
    """What goes into ``schema.field_defs`` for a format-2 preset: the spec itself plus
    the legacy keys the current review UI still reads (``sub_views``, ``field_types``,
    ``render_hints``, …) synthesised from it — so old and new front-ends both work."""
    ent = spec.get("entries") or {}
    entry_names = [f["name"] for f in ent.get("fields") or []]
    child_keys = [ch["key"] for ch in ent.get("children") or []]
    placeable = entry_names + child_keys
    tabs = (spec.get("display") or {}).get("tabs") or []
    if not tabs:
        tabs = [{"id": "details", "label": "Details", "fields": placeable}]
    placed = {n for t in tabs for n in t.get("fields") or []}
    rest = [n for n in placeable if n not in placed]
    sub_views = []
    for t in tabs:
        names = list(t.get("fields") or [])
        groups = sorted({(f.get("confidence")) for f in ent.get("fields") or []
                         if f["name"] in names and f.get("confidence")}
                        | {f.get("confidence") for ch in ent.get("children") or [] if ch["key"] in names
                           for f in ch.get("fields") or [] if f.get("confidence")})
        sub_views.append({"id": t["id"], "label": t["label"], "include_keys": names,
                          "evidence_keys": [n for n in names if n in entry_names or n in child_keys],
                          "confidence_keys": groups})
    if rest:
        sub_views.append({"id": "_other", "label": "Other", "include_keys": rest,
                          "evidence_keys": rest, "confidence_keys": []})
    field_types: dict[str, dict] = {}
    for f in ent.get("fields") or []:
        if f.get("type") in ("enum", "multi") and isinstance(f.get("options"), list):
            field_types[f["name"]] = {
                "type": "select" if f["type"] == "enum" else "multiselect",
                "options": [o.get("value") if isinstance(o, dict) else o for o in f["options"]],
                "allow_other": bool(f.get("allow_other"))}
        elif f.get("type") in ("integer", "number"):
            field_types[f["name"]] = {"type": "number"}
    render_hints: dict[str, dict] = {}
    for ch in ent.get("children") or []:
        if ch.get("layout") == "cards":
            scalars = [f["name"] for f in ch.get("fields") or [] if f.get("type") in SCALAR_TYPES]
            tables = [f["name"] for f in ch.get("fields") or [] if f.get("type") == "table"]
            render_hints[ch["key"]] = {"as": "cards", "header": scalars[:2], "table": tables[0] if tables else None}
    groups = [g["id"] for g in (spec.get("confidence") or {}).get("groups") or []]
    return {
        "format": FORMAT,
        "preset_id": spec["id"],
        "title": spec["meta"].get("title"),
        "tagline": spec["meta"].get("tagline"),
        "mode": spec["meta"].get("mode"),
        "source_url": spec["meta"].get("source_url"),
        "schema_version": content_hash(spec)[:8],
        "hash": content_hash(spec),
        "schema_id": schema_id(spec),
        "label": label(spec),
        "data_sources": [],
        "sub_views": sub_views,
        "field_types": field_types,
        "render_hints": render_hints,
        "evidence_keys": sorted(set(placeable)),
        "confidence_keys": groups,
        "core_keys": placeable,
        "spec": spec,
    }


# ── documentation for people: the card's Fields section and the bundle's fields.md ──
# One source, two renderings (the page draws the structure; the deposit gets the markdown),
# so the documentation of a preset can never drift from its declaration.

EVIDENCE_TEXT = {
    "value": "quoted — the snippet must contain the value verbatim (coded categories: the passage that justifies the code)",
    "row": "identified — one quotation per entry or row",
    "table": "cited as a block — the caption or header row",
    "none": "no quotation required",
}


def _type_text(f: dict) -> str:
    t = f.get("type", "string")
    if t == "string":
        return "text"
    if t == "text":
        return "free text (markdown)"
    if t in ("integer", "number"):
        rng = f.get("range")
        return t + (f" in [{rng[0]}, {rng[1]}]" if rng else "")
    if t == "boolean":
        return "yes / no"
    if t == "enum":
        return "one of the options"
    if t == "multi":
        return "any of the options"
    if t == "list":
        return "list of strings"
    if t == "table":
        return f"table, {len(f.get('columns') or [])} columns"
    return t


def _code_label(pdecl: dict, value: Any, code: str) -> str | None:
    if pdecl.get("type") == "table" and isinstance(value, list):
        cols = pdecl.get("columns") or ["code", "label"]
        for row in value:
            if isinstance(row, dict) and str(row.get(cols[0])) == code:
                second = row.get(cols[1]) if len(cols) > 1 else None
                if second not in (None, ""):
                    return str(second)
    return _DEFAULT_CODE_LABELS.get(code.lower())


def _options_doc(f: dict, params: dict, decl: dict) -> dict | None:
    opts = f.get("options")
    if isinstance(opts, str):
        m = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", opts)
        if not m:
            return None
        pname = m.group(1)
        pdecl = decl.get(pname, {})
        codes = _param_codes(pdecl, params.get(pname))
        return {"kind": "param", "param": pname, "param_label": pdecl.get("label") or format_key(pname),
                "items": [{"value": c, "label": _code_label(pdecl, params.get(pname), c)} for c in codes],
                "empty": pdecl.get("empty")}
    if isinstance(opts, list):
        return {"kind": "fixed", "items": [{"value": o.get("value"), "label": o.get("label"), **({"help": o["help"]} if isinstance(o.get("help"), str) else {})}
                                            if isinstance(o, dict) else {"value": o, "label": None} for o in opts]}
    return None


def _field_doc(f: dict, path: str, params: dict, decl: dict, groups: dict) -> dict:
    gid = f.get("confidence")
    ev = f.get("evidence")
    d = {"name": f["name"], "path": path, "label": f.get("label") or format_key(f["name"]),
         "type": f.get("type", "string"), "type_text": _type_text(f), "required": bool(f.get("required")),
         "help": f.get("help"), "options": _options_doc(f, params, decl), "allow_other": bool(f.get("allow_other")),
         "range": f.get("range"), "evidence": ev, "evidence_text": EVIDENCE_TEXT.get(ev) if ev else None,
         "confidence": gid, "confidence_label": (groups.get(gid) or {}).get("label") if gid else None,
         "verbatim": bool(f.get("verbatim"))}
    if f.get("type") == "table":
        d["columns"] = [_field_doc(c, f"{path}[r].{c['name']}", params, decl, groups) for c in f.get("columns") or []]
    return d


def field_docs(spec: dict, params: dict | None = None) -> dict:
    """Every declared field, documented for people: identity fields, paper-level fields, the
    entries and their sub-entries (table columns nested), the parameters and what they feed,
    the confidence groups and what they cover, and the evidence legend."""
    params = params if params is not None else resolve_params(spec)
    decl = (spec.get("prompt") or {}).get("params") or {}
    groups = {g["id"]: g for g in (spec.get("confidence") or {}).get("groups") or []}
    ent = spec.get("entries") or {}
    key = ent.get("key")
    identity = [{"name": n, "type": t, "help": h} for n, t, h in IDENTITY_FIELDS]
    paper = [_field_doc(f, f"paper_metadata.{f['name']}", params, decl, groups)
             for f in (spec.get("paper") or {}).get("fields") or []]
    entries = None
    children: list[dict] = []
    if ent:
        entries = {"key": key, "label": ent.get("label"), "help": ent.get("help"), "cardinality": ent.get("cardinality"),
                   "id_field": ent.get("id_field"), "title": ent.get("title"), "evidence": ent.get("evidence"),
                   "evidence_text": EVIDENCE_TEXT.get(ent.get("evidence")),
                   "fields": [_field_doc(f, f"{key}[i].{f['name']}", params, decl, groups) for f in ent.get("fields") or []]}
        for ch in ent.get("children") or []:
            children.append({"key": ch["key"], "label": ch.get("label"), "help": ch.get("help"), "layout": ch.get("layout"),
                             "evidence": ch.get("evidence"), "evidence_text": EVIDENCE_TEXT.get(ch.get("evidence")),
                             "fields": [_field_doc(f, f"{key}[i].{ch['key']}[j].{f['name']}", params, decl, groups)
                                        for f in ch.get("fields") or []]})
    every = list(paper) + list((entries or {}).get("fields") or []) + [f for ch in children for f in ch["fields"]]
    text = (spec.get("prompt") or {}).get("text") or ""
    pdocs = []
    for name, d in decl.items():
        used_by = [fd["path"] for fd in every if (fd.get("options") or {}).get("param") == name]
        if f"${{{name}}}" in text:
            used_by.append("the prompt text")
        default = d.get("default")
        pdocs.append({"name": name, "label": d.get("label") or format_key(name), "type": d.get("type"), "help": d.get("help"),
                      "default": default, "default_text": render_param(d, default) if default not in (None, "", []) else None,
                      "empty_text": d.get("empty"), "used_by": used_by})
    conf = spec.get("confidence") or {}
    cgroups = [{"id": g["id"], "label": g.get("label"), "scope": g.get("scope"), "help": g.get("help"),
                "covers": fields_of_group(spec, g["id"])} for g in conf.get("groups") or []]
    counts = {"fields": len(every), "required": sum(1 for d in every if d["required"]),
              "tables": sum(1 for d in every if d["type"] == "table"),
              "columns": sum(len(d.get("columns") or []) for d in every),
              "children": len(children), "params": len(decl)}
    return {"schema_id": schema_id(spec), "identity": identity, "paper": paper, "entries": entries, "children": children,
            "params": pdocs, "confidence": {"levels": conf.get("levels"), "notes": conf.get("notes"), "groups": cgroups},
            "evidence_legend": dict(EVIDENCE_TEXT), "counts": counts}


def _md_cell(s: Any) -> str:
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ").strip()


def _opt_text(o: dict) -> str:
    return f"{o['value']} = {o['label']}" if o.get("label") else str(o["value"])


def _md_meaning(d: dict, extra: list) -> str:
    meaning = d["label"] or ""
    if d.get("help"):
        meaning += f" — {d['help']}"
    if d.get("verbatim"):
        meaning += " · a quotation of the paper: public copies show at most 200 characters"
    opts = d.get("options")
    if opts:
        if opts["kind"] == "param":
            meaning += f" · codes from the **{opts['param_label']}** parameter, set per run"
            if opts["items"]:
                meaning += " · default: " + "; ".join(_opt_text(o) for o in opts["items"])
            elif opts.get("empty"):
                meaning += f" · no default ({opts['empty']})"
        elif len(opts["items"]) <= 8:
            meaning += " · " + "; ".join(_opt_text(o) for o in opts["items"])
        else:
            extra.append((d["name"], opts["items"]))
            meaning += f" · {len(opts['items'])} options, listed below"
    if d.get("allow_other"):
        meaning += " · or the paper's own term"
    return meaning


def _md_fields(rows: list[dict], *, columns: bool = False) -> list[str]:
    extra: list = []
    if columns:
        lines = ["| Column | Type | Required | Meaning |", "|:--|:--|:--|:--|"]
        for d in rows:
            lines.append(f"| `{_md_cell(d['name'])}` | {_md_cell(d['type_text'])} | {'yes' if d['required'] else ''} | {_md_cell(_md_meaning(d, extra))} |")
    else:
        lines = ["| Field | Type | Required | Evidence | Confidence | Meaning |", "|:--|:--|:--|:--|:--|:--|"]
        for d in rows:
            ev = (d.get("evidence_text") or "").split(" — ")[0]
            lines.append(f"| `{_md_cell(d['name'])}` | {_md_cell(d['type_text'])} | {'yes' if d['required'] else ''} | {_md_cell(ev)} | "
                         f"{_md_cell(d.get('confidence_label') or '')} | {_md_cell(_md_meaning(d, extra))} |")
    for name, items in extra:
        lines += ["", f"Options of `{name}`:", ""] + [f"- {_opt_text(o)}" for o in items]
    for d in rows:
        if d.get("columns"):
            lines += ["", f"### Columns of {d['label']} (`{d['name']}`)", ""] + _md_fields(d["columns"], columns=True)
    return lines


def fields_markdown(spec: dict, params: dict | None = None) -> str:
    """``field_docs`` as markdown with pipe tables — the deposited ``fields.md``."""
    doc = field_docs(spec, params)
    title = (spec.get("meta") or {}).get("title") or spec["id"]
    L = [f"# Fields — {title} (`{doc['schema_id']}`)", "",
         "Every value this preset extracts: its type, whether it is required, the evidence policy and the "
         "confidence group it is rated under. Paths follow the evidence grammar (`paper_metadata.<field>`, "
         "`<entries>[i].<field>`, `<entries>[i].<child>[j].<field>`, `<table>[r].<column>`), so a row here "
         "matches a cell in a release's `evidence.json`.", "",
         "## Identity fields", "", "Always extracted, whatever the preset declares (`paper_metadata`):", ""]
    L += [f"- `{i['name']}` ({i['type']}) — {i['help']}" for i in doc["identity"]]
    if doc["paper"]:
        L += ["", "## Paper-level fields", "", "Once per paper, in `paper_metadata`:", ""] + _md_fields(doc["paper"])
    e = doc["entries"]
    if e:
        L += ["", f"## {e['label']} (`{e['key']}`)", ""]
        intro = f"One `{e['key']}` element per {e['label'].lower()}" if e.get("cardinality") != "one" else f"Exactly one {e['label'].lower()}"
        if e.get("help"):
            intro += f" — {e['help']}"
        bits = []
        if e.get("id_field"):
            bits.append(f"identified by `{e['id_field']}`")
        if e.get("evidence_text"):
            bits.append(f"evidence: {e['evidence_text']}")
        L += [intro + "." + (" " + "; ".join(bits).capitalize() + "." if bits else ""), ""] + _md_fields(e["fields"])
        for ch in doc["children"]:
            L += ["", f"## {ch['label']} (`{ch['key']}`, inside each {e['label'].lower()})", ""]
            lead = f"Zero or more per {e['label'].lower()}"
            if ch.get("help"):
                lead += f" — {ch['help']}"
            if ch.get("evidence_text"):
                lead += f". Evidence: {ch['evidence_text']}"
            L += [lead + ".", ""] + _md_fields(ch["fields"])
    if doc["params"]:
        L += ["", "## Parameters", "", "Set per run; the defaults are what the inventory documents.", "",
              "| Parameter | Type | Default | Used by | Meaning |", "|:--|:--|:--|:--|:--|"]
        for p in doc["params"]:
            default = p["default_text"] if p["default_text"] else (f"none ({p['empty_text']})" if p.get("empty_text") else "none")
            L.append(f"| `{p['name']}` | {_md_cell(p['type'])} | {_md_cell(default)} | {_md_cell(', '.join(p['used_by']) or '—')} | "
                     f"{_md_cell(p['label'] + (' — ' + p['help'] if p.get('help') else ''))} |")
    conf = doc["confidence"]
    if conf["groups"]:
        L += ["", "## Confidence ratings", "",
              f"The model rates its confidence per group on the levels {', '.join(conf['levels'] or [])}"
              + (", with a note" if conf.get("notes") else "") + ":", ""]
        for g in conf["groups"]:
            covers = ", ".join(f"`{c}`" for c in g["covers"]) or "—"
            L.append(f"- **{g['label']}** (`{g['id']}`, per {g['scope']}): {g['help'] + ' — ' if g.get('help') else ''}covers {covers}")
    L += ["", "## Evidence policy", "", "What a coder sees next to each value in the review screen:", ""]
    L += [f"- **{k}**: {v}" for k, v in doc["evidence_legend"].items()]
    return "\n".join(L) + "\n"
