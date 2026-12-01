#!/usr/bin/env python3
"""Browser check of two things a coder reported on the regression-tables review: cells typed into the
table inventory came back empty, and a column whose header another column of the table also carries
was missing from the sheet.

    python3 scripts/ui_check_inventory.py --url http://127.0.0.1:8019 --doc <doc id> --session <X-Session-Id> [--shot /tmp/inventory]

Seed: one paper under econ-regression-tables in one anonymous session, with a table inventory of two
rows and a Table 3 of two panels whose columns are named OLS, OLS, IV, OLS (Panel A, first
coefficients 1.100 … 1.400, outcomes "Outcome A1" … "Outcome A4") and OLS, OLS, IV (Panel B, 2.100 …
2.300). Checks, on a connection with 0.8 s of latency: a cell typed into a new inventory row and
"＋ row" clicked at once — the cell stays; cells typed one after the other all reach the server and
are there after a reload; a row removed right after a cell above it was typed — the edit stays and
the right row goes; every row has an id of its own. Then the sheet: all four columns stand side by
side, each with its own values in both panels, each heading opens its own column, and a value typed
into the fourth lands on the fourth. Needs the system python with playwright installed; prints a
check list and exits non-zero on a failure.
"""
import argparse
import json
import sys

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("playwright is not installed for this python; skipped")
    sys.exit(0)

T = "table_inventory"
LATENCY = 800
VIEW = """async (doc) => (await (await fetch(`/api/documents/${doc}/view`, {headers: {'X-Session-Id': localStorage.getItem('paperlens_sid')}})).json())"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8019")
    ap.add_argument("--doc", required=True, help="the tables document id")
    ap.add_argument("--session", required=True)
    ap.add_argument("--shot", default="/tmp/inventory")
    a = ap.parse_args()
    fails: list[str] = []

    def check(cond, what):
        print(("  ok  " if cond else "  FAIL") + " " + what)
        if not cond:
            fails.append(what)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1900, "height": 1200})
        ctx.add_init_script(f"localStorage.setItem('paperlens_sid', {a.session!r});")
        page = ctx.new_page()
        errors: list[str] = []
        dialogs: list[str] = []
        saves: list[dict] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
        page.on("request", lambda r: saves.append(json.loads(r.post_data or "{}")) if r.method == "PATCH" and r.url.endswith("/paper") else None)

        def inventory():
            return page.evaluate(VIEW, a.doc)["paper_metadata"][T]

        def open_paper():
            page.goto(f"{a.url}/workspace?doc={a.doc}")
            page.wait_for_selector(".sheet table.sh-t", timeout=30000)
            page.locator(".rnav .rnav-tab", has_text="Paper").first.click()
            page.wait_for_selector(".rv-addrow", timeout=10000)

        def slow(ms):
            cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": ms, "downloadThroughput": -1, "uploadThroughput": -1})

        def cell(i, col):
            return page.locator(f'.rv-editable[data-path="{T}[{i}].{col}"]')

        # ── the table inventory ──
        open_paper()
        cdp = ctx.new_cdp_session(page)
        cdp.send("Network.enable")
        slow(LATENCY)
        n0 = len(inventory())
        page.locator(".rv-addrow").first.click()
        cell(n0, "table_number").wait_for(timeout=10000)
        cell(n0, "table_number").click(); page.keyboard.type("Table 9")
        page.locator(".rv-addrow").first.click()                 # the blur saves the cell; the click adds a row
        cell(n0 + 1, "table_number").wait_for(timeout=10000)
        shown = cell(n0, "table_number").inner_text().strip()
        check(shown == "Table 9", f'a cell typed just before "+ row" is still there once the row is added (shows {shown!r})')
        cell(n0 + 1, "table_number").click(); page.keyboard.type("Table 10")
        cell(n0 + 1, "table_title").click(); page.keyboard.type("Robustness")
        cell(n0 + 1, "page").click(); page.keyboard.type("31")
        cell(n0, "page").click(); page.keyboard.type("29")
        page.locator(".rnav").first.click()                      # leave the last cell
        page.wait_for_timeout(LATENCY * 8)
        rows = inventory()
        got = [(r.get("table_number"), r.get("table_title"), r.get("page")) for r in rows[n0:]]
        check(len(rows) == n0 + 2, f"two rows were added ({len(rows) - n0})")
        check(got == [("Table 9", None, "29"), ("Table 10", "Robustness", "31")], f"every cell typed one after the other is on the server ({got})")
        check(all(r.get("_rid") for r in rows) and len({r["_rid"] for r in rows}) == len(rows), "every row has an id of its own")
        kinds = ["patch" if s.get("patch") else "fields" for s in saves]
        check(kinds.count("fields") == 2 and kinds.count("patch") == 5, f"a row travels as the table, a cell on its own ({kinds})")
        slow(0)
        open_paper()
        seen = [cell(n0, "table_number").inner_text().strip(), cell(n0, "page").inner_text().strip(), cell(n0 + 1, "table_number").inner_text().strip(),
                cell(n0 + 1, "table_title").inner_text().strip(), cell(n0 + 1, "page").inner_text().strip()]
        check(seen == ["Table 9", "29", "Table 10", "Robustness", "31"], f"after a reload the page shows them ({seen})")
        cell(0, "page").click(); page.keyboard.press("ControlOrMeta+a"); page.keyboard.type("99")
        page.locator(f'.rv-rowdel[data-path="{T}"][data-row="{n0}"]').click()
        page.wait_for_timeout(1500)
        rows = inventory()
        check(len(rows) == n0 + 1 and rows[0].get("page") == "99" and rows[n0].get("table_number") == "Table 10",
              f"a row removed right after a cell was typed: the edit stays, the right row goes ({[(r.get('table_number'), r.get('page')) for r in rows]})")
        check(not [d for d in dialogs if "Remove this row" not in d], f"no save failed ({dialogs})")
        page.screenshot(path=f"{a.shot}-inventory.png")

        # ── the sheet of a table that prints a header more than once ──
        page.goto(f"{a.url}/workspace?doc={a.doc}")
        page.wait_for_selector(".sheet table.sh-t", timeout=30000)
        heads = page.locator(".sh-t thead tr").first.locator("th.sh-col")
        names = [t.strip() for t in heads.all_inner_texts()]
        check(names == ["OLS", "OLS", "IV", "OLS"], f"every column of the table is on the sheet, same header or not ({names})")
        trs = page.locator(".sh-t tbody tr.sh-row")
        vals = [[t.strip() for t in trs.nth(i).locator("td.sh-cell").all_inner_texts()] for i in range(trs.count())]
        firsts = [r for r in vals if r and r[0] in ("1.100", "2.100")]
        check(firsts == [["1.100", "1.200", "1.300", "1.400"], ["2.100", "2.200", "2.300", ""]], f"each column holds its own values, panel by panel ({firsts})")

        def tinted():
            return [i for i in range(heads.count()) if "sh-me" in (heads.nth(i).get_attribute("class") or "")]
        check(tinted() == [0], f"one column is tinted, the open one ({tinted()})")
        if heads.count() == 4:
            for k, want in ((1, "Outcome A2"), (3, "Outcome A4"), (2, "Outcome A3")):
                heads.nth(k).click(position={"x": 3, "y": 3})
                page.wait_for_timeout(300)
                check(tinted() == [k] and want in page.locator(".tc-col").inner_text(), f"heading {k + 1} opens its own column ({want}; tinted {tinted()})")
            c4 = trs.first.locator("td.sh-cell .sh-val").nth(3)
            c4.click(); page.keyboard.press("ControlOrMeta+a"); page.keyboard.type("1.444"); page.locator(".sh-cap").first.click()
            page.wait_for_timeout(800)
            recs = {r["field_values"]["regression_id"]: r["field_values"]["cells"][0]["raw_text"] for r in page.evaluate(VIEW, a.doc)["records"]}
            fourth = [k for k in recs if recs[k] == "1.444"]
            check(len(fourth) == 1 and sorted(recs.values())[:3] == ["1.100", "1.200", "1.300"], f"a value typed into the fourth column lands on the fourth column ({recs})")
        page.screenshot(path=f"{a.shot}-sheet.png")
        check(not errors, f"no script error ({errors})")
        browser.close()
    print("FAILED" if fails else "PASSED", len(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
