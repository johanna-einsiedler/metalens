#!/usr/bin/env python3
"""Draw the pictures of the Workflows page: paperlens/static/tiles/workflows/<id>.png, 1200 × 628,
in the look of the preset pictures (static/tiles/presets) — on the left what the workflow makes of a
paper, on the right a card with its steps as a small flow (the icons of static/step_icons.js) and
two lines of what comes out.

    python3 scripts/workflow_tiles.py            # every picture below
    python3 scripts/workflow_tiles.py econ-chain # one

A developer's tool, not part of the app: it needs Playwright with Chromium (``pip install
playwright && playwright install chromium``) and the fonts of a Mac (Charter, Helvetica Neue,
Menlo); the PNGs it writes are committed. The step count on a card is read from the workflow's
file; everything else of a picture is composed by hand in TILES.
"""
from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "paperlens" / "static"
OUT = STATIC / "tiles" / "workflows"
W, H = 1200, 628

BG, NAVY, TEAL, MID, LIGHT, LIGHTER = "#f8f7f5", "#13304d", "#2f7a80", "#7fb0b8", "#bcd5da", "#ecf4f6"
ORANGE, PEACH, GREY, BAR, BORDER = "#e8853a", "#fbe1cc", "#7a8a99", "#e4e8ec", "#d7dce1"
SANS = "'Helvetica Neue', Helvetica, Arial, sans-serif"
SERIF = "Charter, 'Iowan Old Style', Georgia, serif"
MONO = "Menlo, 'SF Mono', Consolas, monospace"


def icon_paths() -> dict[str, str]:
    """The drawings of static/step_icons.js, read from the file so a picture never has its own."""
    src = (STATIC / "step_icons.js").read_text(encoding="utf-8")
    out = dict(re.findall(r"^\s+(\w+): '(.*)',\s*$", src, flags=re.M))
    out.setdefault("agent", out["extract"])
    return out


ICONS = icon_paths()
# how a kind of step is drawn: (fill, border, icon colour)
STYLE = {"extract": (LIGHTER, LIGHT, NAVY), "pass": (LIGHTER, LIGHT, NAVY), "compute": ("#ffffff", LIGHT, TEAL), "check": ("#ffffff", LIGHT, TEAL),
         "review": (PEACH, ORANGE, NAVY), "release": (NAVY, NAVY, "#ffffff")}


def node(x: float, y: float, size: float, kind: str, *, stack: int = 0) -> str:
    """A step: a rounded square with its kind's icon; ``stack`` draws that many more behind it."""
    fill, border, ink = STYLE[kind]
    r = size * 0.2
    back = "".join(f'<rect x="{x + 7 * k}" y="{y - 7 * k}" width="{size}" height="{size}" rx="{r}" fill="{fill}" stroke="{border}" stroke-width="2.5"/>'
                   for k in range(stack, 0, -1))
    s = size * 0.5 / 16
    ic = (f'<g transform="translate({x + size * 0.25},{y + size * 0.25}) scale({s})" fill="none" stroke="{ink}" stroke-width="{1.7 if size >= 60 else 2}" '
          f'stroke-linecap="round" stroke-linejoin="round">{ICONS[kind]}</g>')
    return f'{back}<rect x="{x}" y="{y}" width="{size}" height="{size}" rx="{r}" fill="{fill}" stroke="{border}" stroke-width="2.5"/>{ic}'


def arrow(points: list[tuple[float, float]]) -> str:
    d = "M" + " L".join(f"{x},{y}" for x, y in points)
    return f'<path d="{d}" fill="none" stroke="{MID}" stroke-width="3" stroke-linejoin="round" marker-end="url(#ah)"/>'


def label(cx: float, y: float, text: str) -> str:
    return f'<text x="{cx}" y="{y}" text-anchor="middle" font-family="{SANS}" font-size="17" font-weight="500" fill="{GREY}">{html.escape(text)}</text>'


def flow_econ() -> str:
    s, m, y0 = 72, 44, 246
    xs = [478, 634, 764, 894, 1024]
    out = [node(xs[0] + 54 * c, 233 + 54 * r, m, "pass") for r in range(2) for c in range(2)]              # the four readings
    out += [node(xs[1], 200, s, "extract"), node(xs[1], 292, s, "extract"),
            f'<path d="M{xs[1] + s / 2},{200 + s + 3} V{292 - 3}" stroke="{ORANGE}" stroke-width="3.5" stroke-dasharray="1 7" stroke-linecap="round"/>',   # the link between the two datasets
            arrow([(xs[0] + 102, 274), (xs[0] + 129, 274), (xs[0] + 129, 236), (xs[1] - 9, 236)]),
            arrow([(xs[0] + 102, 290), (xs[0] + 129, 290), (xs[0] + 129, 328), (xs[1] - 9, 328)]),
            arrow([(xs[1] + s + 4, 236), (xs[1] + s + 29, 236), (xs[1] + s + 29, 274), (xs[2] - 9, 274)]),
            arrow([(xs[1] + s + 4, 328), (xs[1] + s + 29, 328), (xs[1] + s + 29, 290), (xs[2] - 9, 290)])]
    for i, kind in ((2, "check"), (3, "review"), (4, "release")):
        out.append(node(xs[i], y0, s, kind, stack=2 if kind == "check" else 0))
        if i > 2:
            out.append(arrow([(xs[i - 1] + s + (18 if i == 3 else 4), 282), (xs[i] - 9, 282)]))
    out += [label(xs[0] + 49, 360, "four readings"), label(xs[1] + s / 2, 192, "tables"), label(xs[1] + s / 2, 390, "claims")]
    out += [label(xs[i] + s / 2, y0 + s + 26, t) for i, t in ((2, "checks"), (3, "review"), (4, "release"))]
    return "".join(out)


def flow_chain() -> str:
    s, m = 72, 44
    out = [node(478 + 54 * c, 206 + 54 * r, m, "pass") for r in range(3) for c in range(2)]
    out += [arrow([(584, 282), (631, 282)]), node(640, 246, s, "compute"), arrow([(716, 282), (753, 282)]),
            node(762, 246, s, "check", stack=1), arrow([(845, 282), (889, 282)])]
    out += [node(898, 206 + 54 * r, m, "review") for r in range(3)]
    out += [arrow([(946, 282), (1005, 282)]), node(1014, 246, s, "release")]
    out += [label(527, 396, "six readings"), label(676, 344, "record"), label(798, 344, "checks"), label(920, 396, "reviews"), label(1050, 344, "release")]
    return "".join(out)


def flow_four() -> str:
    s, y0 = 88, 232
    xs = [478, 655, 832, 1009]
    out = []
    for i, kind in enumerate(["extract", "check", "review", "release"]):
        out.append(node(xs[i], y0, s, kind))
        if i:
            out.append(arrow([(xs[i - 1] + s + 4, y0 + s / 2), (xs[i] - 9, y0 + s / 2)]))
        out.append(label(xs[i] + s / 2, y0 + s + 28, kind))
    return "".join(out)


# id → (the word on the left, the flow, two lines of what comes out: (text, value, highlighted))
TILES = {
    "econ-chain": ("tables & claims", flow_econ, [("Table 3, col (2)", "0.118**", False), ("claim → Table 3, col (2)", "linked", True)]),
    "genai-work-chain": ("a living review", flow_chain, [("Table 2, col (1) · AI vs. none", "0.138***", False), ("read twice, matched", "agree", True)]),
    "masem": ("correlations", flow_four, [("r (ANX, DEP)", ".52", False), ("r (ANX, GAM)", ".18", True)]),
    "masem-indirect": ("factor loadings", flow_four, [("item 3 → F1", ".71", True), ("r (F1, F2)", ".34", False)]),
}


def svg(wid: str) -> str:
    word, flow, lines = TILES[wid]
    n_steps = len(json.loads((ROOT / "paperlens" / "workflows" / f"{wid}.json").read_text(encoding="utf-8"))["steps"])
    size = 46 if len(word) <= 13 else 41                                     # the left column holds about 330 px
    rows = []
    for i, (text, value, hi) in enumerate(lines):
        y = 478 + 37 * i
        if hi:
            rows.append(f'<rect x="{1097 - 13.3 * len(value) - 8}" y="{y - 22}" width="{13.3 * len(value) + 14}" height="30" rx="3" fill="{PEACH}"/>')
        rows.append(f'<text x="465" y="{y}" font-family="{MONO}" font-size="21" fill="{GREY}">↳ {html.escape(text)}</text>'
                    f'<text x="1097" y="{y}" text-anchor="end" font-family="{MONO}" font-size="22" font-weight="700" fill="{NAVY}">{html.escape(value)}</text>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
  <defs><marker id="ah" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{MID}"/></marker></defs>
  <rect width="{W}" height="{H}" fill="{BG}"/>
  <g stroke="{TEAL}" stroke-width="10" fill="none" stroke-linecap="round">
    <circle cx="74" cy="262" r="15"/><path d="M92,262 H110"/><circle cx="128" cy="262" r="15"/><path d="M146,262 H164"/>
    <circle cx="186" cy="262" r="20" fill="{TEAL}"/></g>
  <text x="58" y="375" font-family="{SANS}" font-size="20" font-weight="700" letter-spacing="2.6" fill="{TEAL}">FROM PAPER TO</text>
  <text x="57" y="438" font-family="{SERIF}" font-size="{size}" font-weight="700" fill="{NAVY}">{html.escape(word)}</text>
  <rect x="421" y="69" width="720" height="491" rx="15" fill="#ffffff" stroke="{BORDER}" stroke-width="2"/>
  <text x="465" y="124" font-family="{SANS}" font-size="20" font-weight="700" letter-spacing="2.6" fill="{GREY}">WORKFLOW · {n_steps} STEPS</text>
  <rect x="465" y="151" width="632" height="2" fill="{NAVY}"/>
  {flow()}
  <rect x="465" y="436" width="632" height="2" fill="{BAR}"/>
  {"".join(rows)}
  <rect y="{H - 2}" width="{W}" height="2" fill="{BORDER}"/>
</svg>'''


def main(argv: list[str]) -> int:
    from playwright.sync_api import sync_playwright
    ids = argv or list(TILES)
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
        for wid in ids:
            page.set_content(f'<html><body style="margin:0;background:{BG}">{svg(wid)}</body></html>')
            page.screenshot(path=str(OUT / f"{wid}.png"), clip={"x": 0, "y": 0, "width": W, "height": H})
            print(f"{wid} -> {OUT / (wid + '.png')}")
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
