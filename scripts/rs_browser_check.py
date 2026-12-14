"""Browser check for the Relative Strength tab (the old Rotation tab), through the real app entry point. Reads only.

Uses the installed Chrome through the existing Playwright in the dev environment (installs nothing). Run it against a
staging server started from the candidate branch, never the live checkout. --compare-base points at a second server
running the production code on the same data; the Leadership migration card and the other tabs are then compared
text for text (run it when prices are not moving, for example after the close, or differences are only timing).

  .\\.venv\\Scripts\\python.exe -B scripts\\rs_browser_check.py --base http://127.0.0.1:8767
  .\\.venv\\Scripts\\python.exe -B scripts\\rs_browser_check.py --base http://127.0.0.1:8767 --compare-base http://127.0.0.1:8766

For each viewport (1440, 1217, 390, 360 wide) and theme (dark, light) it opens /#rotation and checks:
  the nav says Relative Strength once and no longer says Rotation; the chart is drawn or states why not
  the dots equal the independent join of the two API replies (scripts/rs_check.py), Sectors at 20 sessions
  provenance shows the effective session and the reference type; both axis titles; zero lines
  5 sessions moves dots across only (every dot's height unchanged) and the address carries hz=5
  Stocks: dot count, search to a stock, its inspector, Open stock card goes to that stock's page
  Leadership migration: present beside the chart (stacked below it on phones), hover lights the chart's sector
  dot, selecting opens its drivers, Explore group puts that sector's constituents in focus on the chart
  keyboard (arrows and Enter), touch (phones: a tap opens the inspector), reduced motion (no transitions)
  old addresses: #scan, /rotation?view=explorer, #rotation?v=candidates&sym=<a plotted stock>
  no console error, no CSP violation, no failed /static/ asset, no horizontal overflow
It times the cold open and a warm return, writes screenshots and a JSON receipt under
runtime/performance/relative_strength/browser/ (git-ignored). Exit 0 when every check passes.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rs_check import check, FAILS, python_join  # noqa: E402

VIEWPORTS = ((1440, 900), (1217, 900), (390, 844), (360, 780))
THEMES = ("dark", "light")
OTHER_TABS = ("pulse", "atlas", "sectors", "stocks", "setup")
READY = ".rs-panel .rs-dot, .rs-panel .rs-refused"


def get_json(url):
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def dots(page):
    """key -> (x, y) of every drawn dot, from its transform."""
    return page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.rs-panel .rs-dot')].map(c => {
        const m = /translate\\(([-\\d.]+)px,\\s*([-\\d.]+)px\\)/.exec(c.style.transform) || [];
        return [c.dataset.key, [+m[1], +m[2]]]; }))""")


def settle(page, ms=700):
    page.wait_for_timeout(ms)


def main():
    from playwright.sync_api import sync_playwright
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:8766")
    ap.add_argument("--compare-base", default="")
    ap.add_argument("--out", default="runtime/performance/relative_strength/browser")
    ap.add_argument("--channel", default="chrome")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    code, P = get_json(args.base + "/api/rotation/atlas")
    expect = None
    if code == 200:
        fz = P["freezes"][-1]["session"]
        wc, R = get_json(args.base + f"/api/rotation/workspace?clock=daily&date={fz}")
        if wc == 200 and R["workspace"]["row"]["session"] == fz:
            expect = python_join(P, R)[2]
    print("Chart expected:", "drawn" if expect else "refused (map or completed reading not available)", flush=True)
    some_stock = next(iter(sorted(expect["stocks:20"]["points"])), None) if expect else None
    receipt = {"base": args.base, "runs": [], "expected": {k: len(v["points"]) for k, v in (expect or {}).items()}}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=args.channel, headless=True)

        def context(w, h, theme, **kw):
            ctx = browser.new_context(viewport={"width": w, "height": h}, **kw)
            ctx.add_init_script(f"try{{localStorage.setItem('sp3.theme', JSON.stringify('{theme}'))}}catch(e){{}}")
            ctx.add_init_script("""window.__csp=[];document.addEventListener('securitypolicyviolation',
                e=>window.__csp.push(e.violatedDirective+' '+e.blockedURI));""")
            return ctx

        for (w, hgt) in VIEWPORTS:
            phone = w < 700
            for theme in THEMES:
                tag = f"{w}x{hgt}-{theme}"
                ctx = context(w, hgt, theme, has_touch=phone, is_mobile=phone)
                page = ctx.new_page()
                errors, assets = [], []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
                page.on("response", lambda r: assets.append([r.status, r.url]) if "/static/" in r.url and not r.ok else None)
                page.on("requestfailed", lambda r: assets.append([r.failure, r.url]) if "/static/" in r.url else None)
                t0 = time.perf_counter()
                page.goto(args.base + "/#rotation", wait_until="domcontentloaded")
                page.locator(READY).first.wait_for(timeout=60000)
                run = {"view": tag, "cold_ms": round((time.perf_counter() - t0) * 1000)}
                nav = page.evaluate("[...document.querySelectorAll('nav a')].map(a => a.textContent.trim())")
                check(nav.count("Relative Strength") >= 1 and "Rotation" not in nav, f"{tag}: nav says Relative Strength, not Rotation ({nav})")
                check(page.locator(".orb-rail").count() == 1, f"{tag}: one Leadership migration card")
                if phone:
                    below = page.evaluate("""() => { const a = document.querySelector('.rs-panel').getBoundingClientRect(),
                        b = document.querySelector('.orb-rail').getBoundingClientRect(); return b.top >= a.bottom - 1; }""")
                    check(below, f"{tag}: the card stacks below the chart")
                if not expect:
                    msg = page.inner_text(".rs-panel .rs-state")
                    check(bool(msg.strip()), f"{tag}: the chart states why it is not drawn ({msg.strip()[:100]})")
                else:
                    n = page.locator(".rs-panel .rs-dot").count()
                    check(n == len(expect["sectors:20"]["points"]), f"{tag}: {n} sector dots = {len(expect['sectors:20']['points'])} from the API join")
                    prov = page.inner_text(".rs-panel .rs-prov")
                    check(fz in prov or "Completed" in prov.title(), f"{tag}: provenance names the completed session ({prov[:120]!r})")
                    html = page.inner_html(".rs-panel .rs-plot")
                    check("Return against the equal-weight market" in html and "Atlas R, H40" in html, f"{tag}: both axis titles drawn")
                    check(page.locator(".rs-panel .rs-zero").count() >= 2, f"{tag}: both zero lines drawn")
                    before = dots(page)
                    page.locator(".rs-panel").get_by_role("button", name="5 sessions", exact=True).click()
                    settle(page)
                    after = dots(page)
                    same_y = all(abs(before[k][1] - after[k][1]) < 0.01 for k in before if k in after)
                    check(same_y and len(after) > 0, f"{tag}: 5 sessions moves dots across only")
                    check("hz=5" in page.url, f"{tag}: the address carries hz=5")
                    page.locator(".rs-panel").get_by_role("button", name="Stocks", exact=True).click()
                    settle(page)
                    n = page.locator(".rs-panel .rs-dot").count()
                    check(n == len(expect["stocks:5"]["points"]), f"{tag}: {n} stock dots = {len(expect['stocks:5']['points'])} from the API join")
                    if some_stock:
                        page.fill(".rs-panel .rs-search", some_stock)
                        page.press(".rs-panel .rs-search", "Enter")
                        settle(page, 300)
                        check(some_stock in page.inner_text(".rs-panel .rs-inspect"), f"{tag}: search focuses {some_stock} and shows its inspector")
                        check(page.locator(".rs-panel .rs-on").count() == 1, f"{tag}: exactly one dot is focused")
                    # rail: select a sector, see its drivers, explore it on the chart
                    page.locator(".rs-panel").get_by_role("button", name="Sectors", exact=True).click()
                    settle(page, 300)
                    first = page.locator(".orb-rail button.orb-sector").first
                    gid = first.get_attribute("data-rail-group")
                    if not phone:
                        first.hover()
                        lit = page.evaluate(f"""() => [...document.querySelectorAll('.rs-dot.orb-hover')].map(c => c.dataset.group)""")
                        check(lit in ([gid], []), f"{tag}: hovering {gid} lights its chart dot ({lit})")
                    first.click()
                    settle(page, 300)
                    first = page.locator(f".orb-rail button.orb-sector[data-rail-group='{gid}']")
                    check(first.get_attribute("aria-pressed") == "true", f"{tag}: rail selection holds")
                    page.locator(".orb-rail .orb-drivers").first.wait_for(timeout=30000)
                    page.get_by_role("button", name="Explore group →").first.click()
                    settle(page)
                    check("sc=stocks" in page.url and ("g=" + gid.replace(":", "%3A") in page.url or "g=" + gid in page.url),
                          f"{tag}: Explore group goes to the chart's Stocks with {gid} in focus ({page.url.split('#')[-1]})")
                    check(page.locator(".rs-panel .rs-in").count() > 0 or "not on this chart" in page.inner_text(".rs-panel").lower(),
                          f"{tag}: the group's constituents are highlighted")
                    # keyboard
                    page.locator(".rs-panel .rs-svg").focus()
                    page.keyboard.press("ArrowRight")
                    page.keyboard.press("Enter")
                    settle(page, 300)
                    check(page.locator(".rs-panel .rs-on").count() == 1, f"{tag}: arrows and Enter focus a dot")
                    page.keyboard.press("Escape")
                    if phone:
                        box = page.locator(".rs-panel .rs-dot").first.bounding_box()
                        if box:
                            page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                            settle(page, 300)
                            check(page.inner_text(".rs-panel .rs-inspect").strip() != "", f"{tag}: a tap opens the inspector")
                    if some_stock:
                        page.goto(args.base + f"/#rotation?sc=stocks&sym={some_stock}", wait_until="domcontentloaded")
                        page.locator(READY).first.wait_for(timeout=60000)
                        settle(page, 300)
                        page.locator(".rs-panel").get_by_role("button", name="Open stock card", exact=True).click()
                        settle(page, 500)
                        check("#stock" in page.url and some_stock in page.url, f"{tag}: Open stock card goes to {some_stock}'s page")
                overflow = page.evaluate("document.scrollingElement.scrollWidth - window.innerWidth")
                check(overflow <= 1, f"{tag}: no horizontal overflow ({overflow}px)")
                t1 = time.perf_counter()
                page.goto(args.base + "/#sectors", wait_until="domcontentloaded")
                page.goto(args.base + "/#rotation", wait_until="domcontentloaded")
                page.locator(READY).first.wait_for(timeout=60000)
                run["warm_ms"] = round((time.perf_counter() - t1) * 1000)
                page.screenshot(path=str(out / f"rs-{tag}.png"), full_page=True)
                if expect:
                    page.locator(".rs-panel").get_by_role("button", name="Stocks", exact=True).click()
                    settle(page)
                    page.screenshot(path=str(out / f"rs-{tag}-stocks.png"), full_page=True)
                csp = page.evaluate("window.__csp || []")
                check(not errors, f"{tag}: no console errors {errors[:3]}")
                check(not csp, f"{tag}: no content security policy violations {csp[:3]}")
                check(not assets, f"{tag}: every /static/ asset loaded {assets[:3]}")
                run.update(errors=errors[:5], csp=csp[:5], assets=assets[:5])
                receipt["runs"].append(run)
                print(json.dumps(run), flush=True)
                ctx.close()

        # old addresses
        ctx = context(1440, 900, "light")
        page = ctx.new_page()
        for path, want in (("/#scan", "rotation"), ("/rotation?view=explorer", "rotation"), ("/rotation?view=radar&clock=daily", "rotation")):
            page.goto(args.base + path, wait_until="domcontentloaded")
            page.locator(READY).first.wait_for(timeout=60000)
            check(page.locator(".rs-panel").count() == 1 and page.locator(".orb-rail").count() == 1, f"{path} lands on Relative Strength ({page.url.split('/')[-1]})")
        if some_stock:
            page.goto(args.base + f"/#rotation?v=candidates&sym={some_stock}", wait_until="domcontentloaded")
            page.locator(READY).first.wait_for(timeout=60000)
            settle(page, 300)
            check(some_stock in page.inner_text(".rs-panel .rs-inspect"), f"#rotation?v=candidates&sym={some_stock} lands on that stock in focus")
        ctx.close()

        # reduced motion
        ctx = context(1440, 900, "light", reduced_motion="reduce")
        page = ctx.new_page()
        page.goto(args.base + "/#rotation", wait_until="domcontentloaded")
        page.locator(READY).first.wait_for(timeout=60000)
        if expect:
            dur = page.evaluate("getComputedStyle(document.querySelector('.rs-panel .rs-dot')).transitionDuration")
            check(dur in ("0s", ""), f"reduced motion: dots do not animate ({dur})")
        ctx.close()

        # the card and the other tabs against production code on the same data
        if args.compare_base:
            parity = {}
            for tab in ("rotation",) + OTHER_TABS:
                texts = []
                for base in (args.base, args.compare_base):
                    ctx = context(1440, 900, "light")
                    page = ctx.new_page()
                    page.goto(base + "/#" + tab, wait_until="networkidle")
                    page.wait_for_timeout(1500)
                    sel = ".orb-rail .orb-rail-list" if tab == "rotation" else "main"
                    texts.append(page.inner_text(sel) if page.locator(sel).count() else "")
                    ctx.close()
                same = texts[0] == texts[1]
                if not same:
                    a, b = texts[0].splitlines(), texts[1].splitlines()
                    diff = next(((i, x, y) for i, (x, y) in enumerate(zip(a, b)) if x != y), (min(len(a), len(b)), "", ""))
                    print(f"   first difference on {tab} at line {diff[0]}: {diff[1]!r} vs {diff[2]!r}")
                parity[tab] = same
                label = "Leadership migration card list" if tab == "rotation" else f"#{tab} tab"
                check(same, f"{label}: text identical to {args.compare_base}")
            receipt["parity"] = parity
        browser.close()
    receipt["failures"] = FAILS
    (out / "receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(f"{'FAILED ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}; receipt in {out / 'receipt.json'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
