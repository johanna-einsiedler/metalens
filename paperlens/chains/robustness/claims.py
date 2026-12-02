"""The claim chain's deterministic half, on plain dicts: the quote check against the paper's text,
the checks of a stated-claims answer and of a claim map, and the text of the claim-map request.

Ported from the stage scripts, same code, so a pass that runs inside Metalens and the stage
script that runs over the corpus agree on every annotation:

| here | stage script |
|---|---|
| ``norm``, ``n``, ``coverage``, ``segments``, ``verify_quote`` | s09 ``quotes.py`` |
| ``check_abstract``, ``validate_stated``, ``finalise_stated``, ``edge_line``, ``fingerprint`` | s09 ``stated.py`` (``check_abstract``, ``validate``, ``finalise``) |
| ``stated_block``, ``coefficient_rows``, ``results_block``, ``map_request``, ``validate_map`` | s10 ``mapping.py`` |

The stage scripts still hold their own copy (with the pydantic models, which this package may not
import); they are to call this module once the coder study no longer depends on them as they are.
``pages_norm`` is the paper's text, one string per PDF page, each through ``n``.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re

# ── quotes against the text (s09 quotes.py) ────────────────────────────────────────────────

MIN_RATIO = 0.85

# Quotes are transcribed from a rendered PDF, so these differences are the extractor being
# faithful, not wrong. Fold them before comparing.
_SUBS = [("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'), ("–", "-"), ("—", "-"), ("ﬁ", "fi"), ("ﬂ", "fl"),
         (" ", " "), ("−", "-")]
ELISION = r"\.\.\.|…|\[\.\.\.\]"


def norm(s: str) -> str:
    for a, b in _SUBS:
        s = s.replace(a, b)
    s = s.replace("-\n", "")                    # hyphenation across a line break
    return re.sub(r"[^a-z0-9 ]", " ", re.sub(r"\s+", " ", s).lower()).strip()


def n(s: str) -> str:
    """``norm``, then whitespace collapsed AGAIN: stripping punctuation leaves double spaces
    wherever the PDF had ", " or a line break after a hyphen."""
    return re.sub(r"\s+", " ", norm(s)).strip()


def pages_norm(pages: list[str]) -> list[str]:
    return [n(p or "") for p in pages]


def coverage(needle: str, hay: str) -> float:
    """Share of the QUOTE found in the best window of the page."""
    if not needle or not hay:
        return 0.0
    if needle in hay:
        return 1.0
    L, best = len(needle), 0.0
    for i in range(0, max(1, len(hay) - L + 1), max(1, L // 6)):
        w = hay[i:i + L + 40]
        m = difflib.SequenceMatcher(None, needle, w, autojunk=False)
        cov = sum(b.size for b in m.get_matching_blocks() if b.size >= 4) / L
        if cov > best:
            best = cov
        if best > 0.98:
            break
    return best


def segments(quote: str) -> list[str]:
    parts = [n(x) for x in re.split(ELISION, quote or "")]
    return [x for x in parts if len(x) >= 15] or ([n(quote or "")] if n(quote or "") else [])


def verify_quote(quote: str, pages_n: list[str]) -> tuple[bool, int | None, float]:
    """(verified, pdf_page, worst segment coverage)."""
    segs = segments(quote)
    if not segs:
        return False, None, 0.0
    hay = list(enumerate(pages_n)) + [(j, pages_n[j] + " " + pages_n[j + 1]) for j in range(len(pages_n) - 1)]
    worst, page = 1.0, None
    for i, seg in enumerate(segs):
        r, j = 0.0, None
        for jj, t in hay:
            c = coverage(seg, t)
            if c > r:
                r, j = c, jj
            if r >= 1.0:
                break
        worst = min(worst, r)
        if i == 0 and j is not None:
            page = j + 1
    return worst >= MIN_RATIO, page, round(worst, 3)


# ── stated claims (s09 stated.py) ──────────────────────────────────────────────────────────

SIGNS = ("+", "-", "0", "mixed")
TYPES = ("edge", "comparison", "not_causal")
SUPPORT = ("explicit", "assembled", "weak")
SOURCES = ("abstract", "introduction", "conclusion")
ABSTRACT_PAGES = 3          # the abstract must be printed within the first pages

COMPOUND = re.compile(r"\band\b|\bor\b|/|;|,")
EVENT_HEAD = re.compile(r"\b(?:arrival|birth|number|death|loss|presence|age|timing)\s+of\s+"
                        r"(?:the\s+|a\s+|an\s+)?[a-z-]+", re.I)
SCOPE_IN_VAR = re.compile(
    r"\b(?:of|for|among|in)\s+(?:the\s+)?(?:men|women|males?|females?|wage earners|self-employed|"
    r"workers|employees|individuals|mothers|fathers|parents|children|firms|households|spouses|"
    r"immigrants|natives|cohorts?|the\s+\d{4}s?|\d{4})\b", re.I)
PLACEHOLDER = re.compile(r"\b(?:the other|another|one (?:income )?(?:type|group|kind)|each other|either)\b", re.I)


def fingerprint(doc: dict) -> str:
    """What a claim map depends on: the claims' identity and content."""
    core = [[c.get("id"), c.get("type"), c.get("cause"), c.get("effect"), c.get("sign"),
             c.get("scope") or {}, c.get("qualifies") or []] for c in doc.get("claims") or []]
    return hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def edge_line(c: dict) -> str:
    if c.get("type") == "edge":
        arrow = {"+": "->+", "-": "->-", "0": "->0", "mixed": "->±"}.get(c.get("sign"), "->?")
        return f"{c.get('cause')} {arrow} {c.get('effect')}"
    if c.get("type") == "comparison":
        return f"[comparison of {', '.join(c.get('qualifies') or [])}] {c.get('relation') or c.get('statement')}"
    return f"[not causal] {c.get('statement')}"


def check_abstract(abstract: str | None, pages_n: list[str] | None) -> tuple[str, float | None]:
    """('printed' | 'none' | 'unverified', coverage). The abstract the model returned must really
    be printed on the paper's first pages."""
    if not (abstract or "").strip():
        return "none", None
    if pages_n is None:
        return "printed", None
    front = " ".join(pages_n[:ABSTRACT_PAGES])
    sents = [n(s) for s in re.split(r"(?<=[.!?])\s+", abstract) if len(n(s)) >= 25]
    if not sents:
        sents = [n(abstract)]
    cov = min(coverage(s, front) for s in sents)
    return ("printed" if cov >= MIN_RATIO else "unverified"), round(cov, 3)


def validate_stated(doc: dict, pages_n: list[str] | None, abstract: str | None = None, source: str = "abstract") -> dict:
    """Annotates claims in place (quote_verified, pdf_page, flags); returns {problems, warnings}.
    With ``abstract`` given, every claim must be ANCHORED: it quotes an abstract sentence, and
    that quote is really in the abstract. With ``source`` introduction or conclusion (no abstract
    decided), every anchor must instead be a sentence found in the PDF."""
    problems, warnings = [], []
    abs_norm = n(abstract) if abstract else None
    allowed_sections = {"abstract", "introduction"} | ({source} if source in SOURCES else set())
    claims = doc.get("claims") or []
    ids = [c.get("id") for c in claims]
    if len(set(ids)) != len(ids):
        problems.append("duplicate claim ids")
    edge_ids = {c.get("id") for c in claims if c.get("type") == "edge"}
    seen: dict = {}
    for c in claims:
        cid = c.get("id") or "?"
        flags: list[str] = []
        if not re.fullmatch(r"S\d+", str(cid)):
            problems.append(f"{cid}: id is not S<n>")
        t = c.get("type")
        if t not in TYPES:
            problems.append(f"{cid}: type {t!r} not in {TYPES}")
        if c.get("support") not in SUPPORT:
            problems.append(f"{cid}: support {c.get('support')!r} not in {SUPPORT}")
        if t == "edge":
            if not (c.get("cause") or "").strip() or not (c.get("effect") or "").strip():
                problems.append(f"{cid}: an edge needs cause and effect")
            if c.get("sign") not in SIGNS:
                problems.append(f"{cid}: sign {c.get('sign')!r} not in {SIGNS}")
            for k in ("cause", "effect"):
                if COMPOUND.search(c.get(k) or ""):
                    flags.append(f"maybe_compound_{k}")
                if SCOPE_IN_VAR.search(EVENT_HEAD.sub(" ", c.get(k) or "")):
                    flags.append(f"scope_in_{k}")
                if PLACEHOLDER.search(c.get(k) or ""):
                    flags.append(f"placeholder_{k}")
            key = (norm(c.get("cause") or ""), norm(c.get("effect") or ""), c.get("sign"),
                   norm(json.dumps(c.get("scope") or {}, sort_keys=True)))
            if key in seen:
                warnings.append(f"{cid}: same cause/effect/sign/scope as {seen[key]}")
            seen[key] = cid
        if t == "comparison":
            q = c.get("qualifies") or []
            if not q:
                problems.append(f"{cid}: a comparison must name the edge(s) it qualifies")
            for x in q:
                if x not in edge_ids:
                    problems.append(f"{cid}: qualifies {x!r}, which is not an edge claim")
        if re.search(r"\d", c.get("statement") or ""):
            flags.append("number_in_statement")
        ev = c.get("evidence") or []
        if abs_norm is not None:
            aq = ((c.get("anchor") or {}).get("quote") or "").strip()
            if not aq:
                problems.append(f"{cid}: no abstract anchor -- the abstract decides which claims exist")
            else:
                cov = min(coverage(sg, abs_norm) for sg in segments(aq))
                c["anchor"]["in_abstract"] = cov >= MIN_RATIO
                c["anchor"]["coverage"] = round(cov, 3)
                if cov < MIN_RATIO:
                    problems.append(f"{cid}: the anchor is not a sentence of the abstract (coverage {cov:.2f})")
                if not any(e.get("section") == "abstract" and n(e.get("quote") or "") == n(aq) for e in ev):
                    ev.insert(0, {"quote": aq, "page": None, "section": "abstract", "role": "anchor"})
                    c["evidence"] = ev
        elif source in ("introduction", "conclusion"):
            aq = ((c.get("anchor") or {}).get("quote") or "").strip()
            if not aq:
                problems.append(f"{cid}: no anchor -- the {source} decides which claims exist")
            elif pages_n is not None:
                ok, page, ratio = verify_quote(aq, pages_n)
                c["anchor"]["in_source"], c["anchor"]["coverage"], c["anchor"]["pdf_page"] = ok, ratio, page
                if not ok:
                    problems.append(f"{cid}: the anchor is not found in the PDF (coverage {ratio:.2f})")
                if not any(n(e.get("quote") or "") == n(aq) for e in ev):
                    ev.insert(0, {"quote": aq, "page": None, "section": source, "role": "anchor"})
                    c["evidence"] = ev
        if not ev:
            problems.append(f"{cid}: no evidence")
        if c.get("support") == "assembled" and len(ev) < 2:
            warnings.append(f"{cid}: graded 'assembled' with a single quote")
        for e in ev:
            if e.get("section") not in allowed_sections:
                problems.append(f"{cid}: evidence section {e.get('section')!r} is outside {'/'.join(sorted(allowed_sections))}")
            if pages_n is not None:
                ok, page, ratio = verify_quote(e.get("quote") or "", pages_n)
                e["quote_verified"], e["pdf_page"], e["match_ratio"] = ok, page, ratio
                e["verified_in"] = "pdf" if ok else None
                if not ok and abs_norm is not None and e.get("section") == "abstract":
                    cov = coverage(n(e.get("quote") or ""), abs_norm)
                    if cov >= MIN_RATIO:
                        e["quote_verified"], e["match_ratio"], e["verified_in"] = True, round(cov, 3), "abstract"
                        ok = True
                if not ok:
                    flags.append("unverified_quote")
        c["flags"] = sorted(set(flags))
        for f in c["flags"]:
            warnings.append(f"{cid}: {f}")
    return {"problems": problems, "warnings": warnings}


def finalise_stated(doc: dict, pages_n: list[str]) -> dict:
    """The model's answer made into the stated-claims file: where the abstract came from, which
    section decided, and the checks (in place; returns ``doc``)."""
    src, cov = check_abstract(doc.get("abstract_text"), pages_n)
    doc["abstract_source"], doc["abstract_coverage"] = src, cov
    cs = doc.get("claim_source") or ("abstract" if src == "printed" and doc.get("claims") else None)
    doc["claim_source"] = cs
    problems_first: list[str] = []
    if cs not in SOURCES and doc.get("claims"):
        problems_first.append(f"claim_source {cs!r} is not one of {SOURCES}")
    if cs == "abstract" and src == "none":
        problems_first.append("claim_source is 'abstract' but no abstract text was returned")
    if src == "unverified":
        problems_first.append(f"abstract_text is not printed on the first {ABSTRACT_PAGES} pages (coverage {cov})")
    if cs == "abstract":
        doc["checks"] = validate_stated(doc, pages_n, doc.get("abstract_text"), source="abstract")
    else:
        # the introduction or the conclusion decided: anchors are checked against the PDF
        doc["checks"] = validate_stated(doc, pages_n, None, source=cs or "abstract")
    doc["checks"]["problems"] = problems_first + doc["checks"]["problems"]
    return doc


# ── the claim map (s10 mapping.py) ─────────────────────────────────────────────────────────

ROLES = ("main", "supporting", "robustness", "heterogeneity")
T_REL = ("direct", "proxy", "assignment")
O_REL = ("direct", "proxy")
MAX_ROWS_SHOWN = 15
MAX_REGRESSIONS = 400


def stated_block(stated: dict) -> str:
    out = []
    for c in stated.get("claims") or []:
        if c.get("type") not in ("edge", "comparison"):
            continue
        scope = " · ".join(f"{k}: {v}" for k, v in (c.get("scope") or {}).items() if v) or "—"
        head = f"- **{c['id']}** [{c['type']}] {edge_line(c)}"
        if c.get("type") == "comparison":
            head += f"  (moderator: {c.get('moderator')})"
        out.append(head)
        out.append(f"  statement: {c.get('statement')}")
        out.append(f"  scope: {scope}")
        for e in (c.get("evidence") or [])[:3]:
            out.append(f"  evidence [{e.get('section')} p.{e.get('page') or '?'}]: \"{(e.get('quote') or '')[:260]}\"")
    return "\n".join(out)


def coefficient_rows(reg: dict) -> list[dict]:
    """The rows a match may name: coefficient rows; or, in a column that has none, its other
    numeric rows (effects per dollar, marginal effects)."""
    cells = reg.get("cells") or []
    coefs = [c for c in cells if c.get("row_type") == "coefficient"]
    if coefs:
        return coefs
    return [c for c in cells if c.get("row_type") in ("statistic_other", "t_stat", "p_value")
            and c.get("numeric_value") is not None and not c.get("is_string")]


def results_block(extraction: dict) -> str:
    """The index from regression id to table, column, outcome, sample and its coefficient rows."""
    out, current = [], None
    for r in extraction.get("regressions") or []:
        head = f"{r.get('table_number')} — {r.get('table_title')}  (p. {r.get('page')})"
        if head != current:
            out.append(f"\n### {head}")
            current = head
        loc = f"panel {r['panel']}, col {r.get('column')}" if r.get("panel") else f"col {r.get('column')}"
        spec = r.get("spec") or {}
        bits = [f"outcome: {r.get('outcome_variable')}", f"model: {spec.get('model_type')}"]
        if spec.get("iv"):
            bits.append("IV")
        if spec.get("fixed_effects"):
            bits.append("FE: " + "+".join(spec["fixed_effects"]))
        if spec.get("controls"):
            bits.append(f"{len(spec['controls'])} controls")
        nobs = next((c.get("numeric_value") for c in r.get("cells") or [] if c.get("row_type") == "statistic_n_obs"), None)
        if nobs is not None:
            bits.append(f"N = {nobs:g}")
        if spec.get("sample_restrictions"):
            s = spec["sample_restrictions"]
            bits.append("sample: " + (s if len(s) <= 160 else s[:160] + "…"))
        out.append(f"- `{r['regression_id']}` [{loc}] " + "; ".join(bits))
        rows = coefficient_rows(r)
        shown = rows[:MAX_ROWS_SHOWN]
        line = "; ".join(f"[{c['row_index']}] \"{(c.get('row_label') or '').strip()[:60]}\" = {(c.get('raw_text') or '').strip()}" for c in shown)
        if len(rows) > len(shown):
            line += f"; … {len(rows) - len(shown)} more coefficient rows"
        out.append(f"  rows: {line or '(no coefficient rows extracted)'}")
    return "\n".join(out).strip()


def map_request(core: str, stated: dict, extraction: dict) -> str:
    """The claim-map request: the protocol and its addendum (``core``), then A the stated claims
    and B the extracted results."""
    k = len(extraction.get("regressions") or [])
    return (core + "\n\n## A. Stated claims\n\n" + stated_block(stated)
            + f"\n\n## B. Extracted results ({k} regression columns)\n\n" + results_block(extraction))


def validate_map(doc: dict, stated: dict, extraction: dict, pages_n: list[str] | None) -> dict:
    problems, warnings = [], []
    regs = {r["regression_id"]: r for r in extraction.get("regressions") or []}
    stated_by_id = {c["id"]: c for c in stated.get("claims") or []}
    want = {c["id"] for c in stated.get("claims") or [] if c.get("type") in ("edge", "comparison")}
    got = [c.get("id") for c in doc.get("claims") or []]
    for x in sorted(want - set(got)):
        problems.append(f"{x}: stated claim not mapped")
    for x in sorted(set(got) - want):
        problems.append(f"{x}: not an edge/comparison claim of this paper")
    if len(got) != len(set(got)):
        problems.append("a stated claim is mapped twice")
    for c in doc.get("claims") or []:
        cid = c.get("id")
        ms = c.get("matches") or []
        if not ms and not (c.get("unmatched_reason") or "").strip():
            problems.append(f"{cid}: no match and no unmatched_reason")
        seen, mains = set(), {}
        for m in ms:
            rid, row = m.get("regression_id"), m.get("target_row")
            reg = regs.get(rid)
            if reg is None:
                problems.append(f"{cid}: match {rid!r} is not an extracted regression of this paper")
            elif row is None:
                problems.append(f"{cid}: {rid} has no target_row — a match names a coefficient")
            elif row not in {x["row_index"] for x in coefficient_rows(reg)}:
                problems.append(f"{cid}: {rid} row {row} is not a coefficient row of that column")
            elif not any(x.get("row_type") == "coefficient" for x in reg.get("cells") or []):
                warnings.append(f"{cid}: {rid} row {row} is not typed as a coefficient (column has no coefficient rows)")
            if (rid, row) in seen:
                warnings.append(f"{cid}: {rid} row {row} matched twice")
            seen.add((rid, row))
            if m.get("role") not in ROLES:
                problems.append(f"{cid}: role {m.get('role')!r} not in {ROLES}")
            if m.get("treatment_relation") not in T_REL + (None,):
                problems.append(f"{cid}: treatment_relation {m.get('treatment_relation')!r}")
            if m.get("outcome_relation") not in O_REL + (None,):
                problems.append(f"{cid}: outcome_relation {m.get('outcome_relation')!r}")
            est = m.get("estimand") or ""
            parts = est.split("/")
            if len(parts) != 3 or parts[0] != cid or not all(p.strip() for p in parts):
                problems.append(f"{cid}: estimand {est!r} is not '{cid}/<subgroup>/<horizon>'")
            if m.get("role") == "main":
                if est in mains:
                    problems.append(f"{cid}: two 'main' rows for estimand {est!r} ({mains[est]} and {rid})")
                mains[est] = rid
            if m.get("sign_consistent") is False:
                warnings.append(f"{cid}: {rid} tests the claim and DISAGREES in sign")
            pt = m.get("pointed_to") or "none"
            if pt not in ("number", "reference", "none"):
                problems.append(f"{cid}: pointed_to {pt!r}")
            if pt != "none" and m.get("role") != "main":
                warnings.append(f"{cid}: {rid} is pointed to but its role is {m.get('role')}")
            if pt != "none" and not (m.get("pointer_quote") or "").strip():
                problems.append(f"{cid}: {rid} pointed_to={pt} without a pointer_quote")
            if pt == "number" and not re.search(r"\d", m.get("pointer_quote") or ""):
                problems.append(f"{cid}: {rid} pointed_to=number but the quote has no number")
            if pt != "none" and pages_n is not None and (m.get("pointer_quote") or "").strip():
                ok, page, ratio = verify_quote(m["pointer_quote"], pages_n)
                m["pointer_quote_verified"], m["pointer_pdf_page"], m["pointer_match_ratio"] = ok, page, ratio
                if not ok:
                    warnings.append(f"{cid}: {rid} pointer quote not found in the PDF")
        ests = {m.get("estimand") for m in ms}
        for e in sorted(x for x in ests if x and x not in mains):
            warnings.append(f"{cid}: estimand {e!r} has matches but no 'main'")
        if (stated_by_id.get(cid) or {}).get("magnitude_stated") and ms and not any(m.get("pointed_to") == "number" for m in ms):
            warnings.append(f"{cid}: states a magnitude but no main is pointed to by number")
        if not c.get("introduction_evidence"):
            warnings.append(f"{cid}: no introduction evidence")
        for e in c.get("introduction_evidence") or []:
            if e.get("section") not in ("abstract", "introduction", "body"):
                problems.append(f"{cid}: evidence section {e.get('section')!r}")
            if pages_n is not None:
                ok, page, ratio = verify_quote(e.get("quote") or "", pages_n)
                e["quote_verified"], e["pdf_page"], e["match_ratio"] = ok, page, ratio
                if not ok:
                    warnings.append(f"{cid}: unverified quote")
    return {"problems": problems, "warnings": warnings}
