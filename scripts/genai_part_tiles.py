#!/usr/bin/env python3
"""Draw the pictures of the three part presets of the GenAI chain: paperlens/static/tiles/presets/
genai-work-{design,units,estimates}.png, 1200 × 628, in the look of the other preset pictures —
on the left the unit of an entry, on the right a card with the steps the preset runs (its readings,
then the code that writes the record) and two lines of what comes out.

    python3 scripts/genai_part_tiles.py                    # the three
    python3 scripts/genai_part_tiles.py genai-work-units   # one

A developer's tool like ``scripts/workflow_tiles.py``, whose drawing it uses (Playwright with
Chromium, the fonts of a Mac); the PNGs it writes are committed. The readings on a card are read
from the preset's workflow file; the rest of a picture is composed by hand in TILES.
"""
from __future__ import annotations

import html
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow_tiles as wt  # noqa: E402

OUT = wt.STATIC / "tiles" / "presets"

# id → (the sign on the left, the header of the card, two lines of what comes out: (text, value, highlighted))
TILES = {
    "genai-work-design": ("n", "STUDY DESIGN", [("arm B · AI tool", "GPT-4", False), ("arm B · n", "262", True)]),
    "genai-work-units": ("×", "UNITS OF THE ESTIMATES", [("AI vs. none · quality", "full sample", False), ("AI vs. none · quality", "novices", True)]),
    "genai-work-estimates": ("Δ", "ESTIMATES", [("Table 2, col (1) · AI vs. none", "0.138***", False), ("Table 2, col (1) · novices", "0.212***", True)]),
}


def steps(pid: str) -> list[tuple[str, str]]:
    """(kind, word under it) of what the preset runs for a paper: its readings, then the record."""
    spec = json.loads((wt.ROOT / "paperlens" / "workflows" / f"{pid}.json").read_text(encoding="utf-8"))
    return [("pass", st["id"]) for st in spec["steps"] if st.get("kind") == "pass"] + [("compute", "record")]


def flow(pid: str) -> str:
    s, gap, y0 = 88, 89, 232
    sts = steps(pid)
    x0 = 465 + (632 - (len(sts) * s + (len(sts) - 1) * gap)) / 2
    out = []
    for i, (kind, word) in enumerate(sts):
        x = x0 + i * (s + gap)
        out.append(wt.node(x, y0, s, kind))
        if i:
            out.append(wt.arrow([(x - gap + 4, y0 + s / 2), (x - 9, y0 + s / 2)]))
        out.append(wt.label(x + s / 2, y0 + s + 28, word))
    return "".join(out)


def svg(pid: str) -> str:
    sign, head, lines = TILES[pid]
    rows = []
    for i, (text, value, hi) in enumerate(lines):
        y = 478 + 37 * i
        if hi:
            rows.append(f'<rect x="{1097 - 13.3 * len(value) - 8}" y="{y - 22}" width="{13.3 * len(value) + 14}" height="30" rx="3" fill="{wt.PEACH}"/>')
        rows.append(f'<text x="465" y="{y}" font-family="{wt.MONO}" font-size="21" fill="{wt.GREY}">↳ {html.escape(text)}</text>'
                    f'<text x="1097" y="{y}" text-anchor="end" font-family="{wt.MONO}" font-size="22" font-weight="700" fill="{wt.NAVY}">{html.escape(value)}</text>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{wt.W}" height="{wt.H}" viewBox="0 0 {wt.W} {wt.H}">
  <defs><marker id="ah" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{wt.MID}"/></marker></defs>
  <rect width="{wt.W}" height="{wt.H}" fill="{wt.BG}"/>
  <text x="56" y="304" font-family="{wt.SERIF}" font-size="118" font-weight="700" font-style="italic" fill="{wt.TEAL}">{html.escape(sign)}</text>
  <text x="58" y="375" font-family="{wt.SANS}" font-size="20" font-weight="700" letter-spacing="2.6" fill="{wt.TEAL}">ONE ENTRY PER</text>
  <text x="57" y="438" font-family="{wt.SERIF}" font-size="46" font-weight="700" fill="{wt.NAVY}">task</text>
  <rect x="421" y="69" width="720" height="491" rx="15" fill="#ffffff" stroke="{wt.BORDER}" stroke-width="2"/>
  <text x="465" y="124" font-family="{wt.SANS}" font-size="20" font-weight="700" letter-spacing="2.6" fill="{wt.GREY}">{html.escape(head)}</text>
  <rect x="465" y="151" width="632" height="2" fill="{wt.NAVY}"/>
  {flow(pid)}
  <rect x="465" y="436" width="632" height="2" fill="{wt.BAR}"/>
  {"".join(rows)}
  <rect y="{wt.H - 2}" width="{wt.W}" height="2" fill="{wt.BORDER}"/>
</svg>'''


def main(argv: list[str]) -> int:
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": wt.W, "height": wt.H})
        for pid in argv or list(TILES):
            page.set_content(f'<html><body style="margin:0;background:{wt.BG}">{svg(pid)}</body></html>')
            page.screenshot(path=str(OUT / f"{pid}.png"), clip={"x": 0, "y": 0, "width": wt.W, "height": wt.H})
            print(f"{pid} -> {OUT / (pid + '.png')}")
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
