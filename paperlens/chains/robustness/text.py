"""The paper's page texts as the chain uses them: where a quotation or a table sits in the PDF.

``Pages`` is ``sync/export.py``'s ``Pdf`` over a list of page texts instead of a PDF file (no
PyMuPDF here: Metalens hands a pass and a compute the text layer it already extracted, and the
export can hand its own). A snippet counts as found on a page when one of its candidates (whole,
truncated, first or last eight words) is in the page's text, or when its alphanumeric core is
(hyphenation, line breaks and quote style ignored).
"""
from __future__ import annotations

import re

_NORM = {"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "ﬁ": "fi", "ﬂ": "fl",
         "ﬃ": "ffi", "ﬄ": "ffl", "−": "-", " ": " ", "­": ""}


def norm(text: str) -> str:
    """Metalens's own snippet normalisation (pdf_utils._normalize_snippet)."""
    for a, b in _NORM.items():
        text = text.replace(a, b)
    return " ".join(text.split())


def _core(t: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", t.lower())


def _candidates(q: str):
    yield q
    for k in (120, 80, 50):
        if len(q) > k:
            yield q[:k]
    w = q.split()
    if len(w) > 8:
        yield " ".join(w[:8])
        yield " ".join(w[-8:])


class Pages:
    def __init__(self, pages: list[str]):
        self.raw = [str(p or "") for p in pages]
        self.n = len(self.raw)
        self.texts = [norm(t) for t in self.raw]
        self.cores = [_core(t) for t in self.texts]

    def found(self, snippet, page: int | None) -> bool:
        if not snippet or not page or not 1 <= page <= self.n:
            return False
        q = norm(str(snippet)); t = self.texts[page - 1]
        if any(len(c) >= 3 and c in t for c in _candidates(q)):
            return True
        core = _core(q)
        return len(core) >= 12 and core[:60] in self.cores[page - 1]

    def find(self, snippet, prefer: int | None = None) -> int | None:
        order = ([prefer] if prefer and 1 <= prefer <= self.n else []) + [p for p in range(1, self.n + 1) if p != prefer]
        for p in order:
            if self.found(snippet, p):
                return p
        return None


def printed_number(s) -> int | None:
    m = re.search(r"\d+", str(s or ""))
    return int(m.group()) if m else None


def table_slug(table_number: str) -> str:
    """'Table A3' -> 'TA3'; 'Table 2' -> 'T2'. Used to build regression_id (s06 ``extract.py``)."""
    s = re.sub(r"(?i)\btable\b", "", str(table_number or ""))
    s = re.sub(r"[^A-Za-z0-9]", "", s)
    return f"T{s.upper()}" if s else "T?"


def cell_snippet(raw, pages: Pages, page: int | None) -> str:
    """The cell as printed, then without stars, then without parentheses: the first form found
    on the table's page."""
    s = norm(str(raw)); bare = re.sub(r"\*+$", "", s).strip()
    for v in (s, bare, bare.strip("()[] ").strip()):
        if v and pages.found(v, page):
            return v
    return bare or s


def _caption_pages(pages: Pages, table_number: str) -> list[int]:
    """The pages where the table's number opens a line, as a caption does ('TABLE 3—…',
    'Table 3:', 'Table 3.' or the number alone) — not where the text merely mentions it."""
    num = re.sub(r"\s+", r"\\s+", re.escape(norm(str(table_number or "")).strip()))
    if not num:
        return []
    pat = re.compile(rf"(?m)^\s*(?i:{num})(?:\s*[-:.]|\s*$|\s*\(|\s+[A-Z])")   # 'Table 3' never matches 'Table 30' or 'Table 3A'; a mention ('Table 3 shows') is not a caption
    return [i + 1 for i, t in enumerate(pages.raw) if pat.search(norm_lines(t))]


def norm_lines(text: str) -> str:
    """The page text with the dashes and quotes folded but its line breaks kept."""
    for a, b in _NORM.items():
        text = text.replace(a, b)
    return text


def locate_tables(pages: Pages, tables: list[dict]) -> dict[str, int | None]:
    """{table number: the PDF page it is printed on} for the tables of an inventory (or the
    regressions of an extraction: anything with ``table_number``, ``table_title``, ``page``).

    A table is where its caption is: the page whose text holds the title, among the pages where
    its number opens a line when there are several; else such a page alone. What is left is
    placed by the printed page number and the offset the located tables agree on."""
    at: dict[str, int | None] = {}
    seen: dict[str, dict] = {}
    for t in tables or []:
        num = str(t.get("table_number") or "").strip()
        if num and num not in seen:
            seen[num] = t
    for num, t in seen.items():
        caps = _caption_pages(pages, num)
        title = str(t.get("table_title") or "").strip()
        page = None
        if title:
            page = next((p for p in caps if pages.found(title, p)), None)
            if page is None and not caps:
                page = pages.find(title)
        if page is None and caps:
            page = caps[0]
        at[num] = page
    offsets = sorted(at[k] - printed_number(seen[k].get("page")) for k in at
                     if at[k] and printed_number(seen[k].get("page")) is not None and not str(seen[k].get("page") or "").startswith("pdf:"))
    off = offsets[len(offsets) // 2] if offsets else None
    for num, t in seen.items():
        if at[num] is None:
            raw = str(t.get("page") or "")
            k = printed_number(raw)
            guess = k if raw.startswith("pdf:") else (k + off if (k is not None and off is not None) else None)
            at[num] = guess if guess and 1 <= guess <= pages.n else None
    return at
