"""Browser check for the Relative Strength tab (the old Rotation tab), through the real app entry point. Reads only.

Uses the installed Chrome through the existing Playwright in the dev environment (installs nothing). Run it against an
ISOLATED offline instance started from the candidate commit on a copy of the data, never the live dashboard: port
8766 and 8767 are refused unless --allow-production-port is given. --compare-base points at a second isolated instance running
the baseline (Atlas c2e6333 with the Home OI fix 2e493ad) on the same data copy; the Leadership migration card's
rendered layout and interactions, and the other tabs, are then compared with it (run after the close, when prices do
not move, or text differences are only timing).

  python -B scripts/rs_browser_check.py --base http://127.0.0.1:8768 --compare-base http://127.0.0.1:8769

Per viewport (1440, 1217, 390, 360 wide) and theme (dark, light), on /#rotation:
  nav says Relative Strength, not Rotation; the chart is drawn (populated real data is required)
  the dots are exactly the identities of the independent API join (scripts/rs_check.py), not just the same count
  axis titles (relative log return; Atlas R, H40), zero lines, provenance names the daily snapshot row
  5 sessions moves dots across only (every height unchanged); Stocks dots = the join; search focuses a stock
  hover, both ways: a chart sector dot lights its rail row, a rail row lights its chart dot
  rail: selection holds, drivers open, Explore group shows that sector's constituents and clears a stock outside it
  keyboard (arrows and Enter), touch on phones; labels on phones: drawn, inside the plot, not overlapping
  Open stock card opens the stock's page in a NEW tab (#stock?sym=...) and leaves this tab where it was
  no console error, no CSP violation, no failed /static/ asset, no horizontal overflow
Once per run:
  request count: one status and one prepared workspace per chart load, none repeated over 40 s once settled
  (two /api/version ticks), and every prepared workspace answered 200 (a cache hit: prepared=1 never builds)
  stale, failure, late and recovery, by intercepting this browser's own requests: a status naming another daily
  snapshot (refused, then drawn on the next tick once the real reply returns), a workspace not prepared (waiting,
  then drawn), a network failure (refused with its reason, then drawn), a delayed status (loading, then drawn)
  old links (#scan, /rotation?view=explorer, /rotation?view=radar&clock=daily, #rotation?v=candidates&sym=)
  Back and Forward within one session restore the stock, group, scope and horizon of each address
  reduced motion: dots do not animate
  timings, paired: --runs alternating opens of the candidate's and the baseline's Rotation tab to ready, p50/p95
With --compare-base: the Leadership migration card's rows (text, order, size), selection and drivers text, and
every other tab's text, are compared with the baseline.
Screenshots and a JSON receipt go under runtime/performance/relative_strength/browser/ (git-ignored).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rs_check import FAILS, candidate_commit, check, pct, python_join, refuse_production, slug_rule  # noqa: E402

VIEWPORTS = ((1440, 900), (1217, 900), (390, 844), (360, 780))
THEMES = ("dark", "light")
OTHER_TABS = ("pulse", "atlas", "sectors", "stocks", "setup")
READY = ".rs-panel .rs-dot, .rs-panel .rs-refused"
DRAWN = ".rs-panel .rs-dot"
RAIL_READY = ".orb-rail .orb-sector"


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


WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def shown_date(page, iso):
    """The provenance date as displayed: its <time datetime> must be the ISO session and its text must read as that
    day (weekday, day, month, year), whatever punctuation the browser's en-GB format adds (e.g. 'Tue, 8 Dec 2026')."""
    t = page.locator(".rs-panel .rs-prov time")
    if t.count() != 1:
        return False, "no <time> in the provenance"
    attr, text = t.get_attribute("datetime"), t.inner_text().strip()
    d = date.fromisoformat(iso)
    words = [str(int(w)) if w.isdigit() else w for w in re.findall(r"[A-Za-z]+|\d+", text)]
    ok = attr == iso and words == [WEEKDAYS[d.weekday()], str(d.day), MONTHS[d.month - 1], str(d.year)]
    return ok, f"datetime={attr!r} shown={text!r}"


def settle(page, ms=700):
    page.wait_for_timeout(ms)


def rail_rows(page):
    return page.evaluate("""() => [...document.querySelectorAll('.orb-rail .orb-sector')].map(b => {
        const r = b.getBoundingClientRect(); return {id: b.dataset.railGroup, text: b.innerText.trim(),
        w: Math.round(r.width), h: Math.round(r.height), pressed: b.getAttribute('aria-pressed')}; })""")


def labels_ok(page):
    """Phone labels: drawn, inside the plot, no two overlapping."""
    return page.evaluate("""() => { const svg = document.querySelector('.rs-panel .rs-svg'); if (!svg) return {n: 0};
        const box = svg.getBoundingClientRect(), ls = [...svg.querySelectorAll('.rs-lab')].filter(t => t.textContent.trim())
            .map(t => t.getBoundingClientRect());
        const inside = ls.every(r => r.left >= box.left - 1 && r.right <= box.right + 1 && r.top >= box.top - 1 && r.bottom <= box.bottom + 1);
        let overlap = 0; for (let i = 0; i < ls.length; i++) for (let j = i + 1; j < ls.length; j++) {
            const a = ls[i], b = ls[j]; if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) overlap++; }
        return {n: ls.length, inside, overlap}; }""")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True)
    ap.add_argument("--compare-base", default="")
    ap.add_argument("--allow-production-port", action="store_true")
    ap.add_argument("--runs", type=int, default=10, help="paired cold opens for the timing comparison")
    ap.add_argument("--out", default="runtime/performance/relative_strength/browser")
    ap.add_argument("--channel", default="chrome")
    args = ap.parse_args()
    refuse_production(args.base, args.allow_production_port)
    if args.compare_base:
        refuse_production(args.compare_base, args.allow_production_port)
    from playwright.sync_api import sync_playwright
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    code, P = get_json(args.base + "/api/rotation/atlas")
    if not check(code == 200, f"the Atlas map is served ({code})"):
        return 1
    fz = P["freezes"][-1]["session"]
    _, st = get_json(args.base + "/api/rotation/atlas/status")
    snap = ((st.get("atlas") or {}).get("target") or {}).get("daily_snapshot_id")
    wc, R = get_json(args.base + f"/api/rotation/workspace?clock=daily&date={fz}&prepared=1")
    if not check(wc == 200 and (R.get("meta") or {}).get("snapshot_id") == snap and snap,
                 f"the prepared workspace for {fz} is the daily snapshot the map was built for ({wc}, {snap})"):
        return 1
    sectors, stocks, expect = python_join(P, R)
    if not check(all(len(v["points"]) > 0 for v in expect.values()), "every layer has plotted points on this data (populated real data)"):
        return 1
    want = {k: {("sector:" if k.startswith("sectors") else "stock:") + i for i in v["points"]} for k, v in expect.items()}
    # a stock plotted at both horizons, so the 5-session search must also focus exactly one dot
    both = sorted(set(expect["stocks:20"]["points"]) & set(expect["stocks:5"]["points"]))
    if not check(bool(both), "a stock is plotted at both horizons"):
        return 1
    some_stock = both[0]
    plotted_sectors = sorted(expect["sectors:20"]["points"])
    receipt = {"base": args.base, "compare_base": args.compare_base, "candidate_commit": candidate_commit(), "freeze": fz,
               "daily_snapshot_id": snap, "runs": [], "expected": {k: len(v["points"]) for k, v in expect.items()}}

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
                page.locator(DRAWN).first.wait_for(timeout=60000)
                # the dashboard's own day loads after the first paint: wait until the chart is ready on that day
                # (search enabled), so later steps never race a re-render. The default day is the newest stored day.
                page.wait_for_function("() => { const s = document.querySelector('.rs-panel .rs-search'); return s && !s.disabled; }", timeout=60000)
                run = {"view": tag, "cold_ms": round((time.perf_counter() - t0) * 1000),
                       "dashboard_day": page.evaluate("() => document.getElementById('daySel')?.value || null")}
                nav = page.evaluate("[...document.querySelectorAll('nav a')].map(a => a.textContent.trim())")
                check(nav.count("Relative Strength") >= 1 and "Rotation" not in nav, f"{tag}: nav says Relative Strength, not Rotation ({nav})")
                check(page.locator(".orb-rail").count() == 1, f"{tag}: one Leadership migration card")
                if phone:
                    below = page.evaluate("""() => { const a = document.querySelector('.rs-panel').getBoundingClientRect(),
                        b = document.querySelector('.orb-rail').getBoundingClientRect(); return b.top >= a.bottom - 1; }""")
                    check(below, f"{tag}: the card stacks below the chart")
                drawn = set(dots(page))
                check(drawn == want["sectors:20"], f"{tag}: sector dots are exactly the {len(want['sectors:20'])} identities of the API join "
                      f"(missing {sorted(want['sectors:20'] - drawn)[:5]}, extra {sorted(drawn - want['sectors:20'])[:5]})")
                prov = page.inner_text(".rs-panel .rs-prov")
                ok, said = shown_date(page, fz)
                check(f"daily snapshot {snap}" in prov and ok, f"{tag}: provenance shows {fz} and daily snapshot {snap} ({said}; {prov[:140]!r})")
                day = (run["dashboard_day"] or "|").split("|")[1]
                if day and day != fz:
                    check(page.locator(".rs-panel .rs-lead").count() == 1, f"{tag}: the dashboard day {day} differs from the freeze {fz} and the chart says so")
                html = page.inner_html(".rs-panel .rs-plot")
                check("Relative log return" in html and "Atlas R, H40" in html, f"{tag}: both axis titles drawn (relative log return; Atlas R, H40)")
                check(page.locator(".rs-panel .rs-zero").count() >= 2, f"{tag}: both zero lines drawn")
                if phone:
                    lab = labels_ok(page)
                    check(lab["n"] > 0 and lab["inside"] and lab["overlap"] == 0, f"{tag}: phone labels drawn inside the plot without overlap {lab}")
                if not phone:
                    # hover, chart to rail: a sector dot lights its rail row
                    gid = plotted_sectors[0]
                    dot = page.locator(f".rs-panel .rs-dot[data-key='sector:{gid}']")
                    dot.hover(force=True)
                    settle(page, 200)
                    lit = page.evaluate("() => [...document.querySelectorAll('.orb-rail .orb-sector.orb-hover')].map(b => b.dataset.railGroup)")
                    on_rail = page.locator(f".orb-rail button.orb-sector[data-rail-group='{gid}']").count() == 1
                    check(lit == ([gid] if on_rail else []) and (on_rail or not lit), f"{tag}: hovering the {gid} dot lights its rail row ({lit})")
                    page.mouse.move(0, 0)
                    settle(page, 200)
                    # hover, rail to chart: a rail row lights its chart dot
                    row = page.locator(".orb-rail button.orb-sector").first
                    rid = row.get_attribute("data-rail-group")
                    row.hover()
                    settle(page, 200)
                    lit = page.evaluate("() => [...document.querySelectorAll('.rs-panel .rs-dot.orb-hover')].map(c => c.dataset.group)")
                    check(lit == ([rid] if rid in expect["sectors:20"]["points"] else []), f"{tag}: hovering the {rid} rail row lights its chart dot ({lit})")
                    page.mouse.move(0, 0)
                before = dots(page)
                page.locator(".rs-panel").get_by_role("button", name="5 sessions", exact=True).click()
                settle(page)
                after = dots(page)
                check(set(after) == want["sectors:5"] and all(abs(before[k][1] - after[k][1]) < 0.01 for k in before if k in after),
                      f"{tag}: 5 sessions moves dots across only, same identities as the join")
                check("hz=5" in page.url, f"{tag}: the address carries hz=5")
                page.locator(".rs-panel").get_by_role("button", name="Stocks", exact=True).click()
                settle(page)
                drawn = set(dots(page))
                check(drawn == want["stocks:5"], f"{tag}: stock dots are exactly the {len(want['stocks:5'])} identities of the join "
                      f"(missing {sorted(want['stocks:5'] - drawn)[:5]}, extra {sorted(drawn - want['stocks:5'])[:5]})")
                page.fill(".rs-panel .rs-search", some_stock)
                page.press(".rs-panel .rs-search", "Enter")
                try:
                    page.wait_for_function("""s => { const i = document.querySelector('.rs-panel .rs-inspect .rs-card-head strong');
                        return i && i.textContent === s && document.querySelectorAll('.rs-panel .rs-on').length === 1; }""",
                                           arg=some_stock, timeout=5000)
                except Exception:  # noqa: BLE001 - reported by the checks below
                    pass
                check(some_stock in page.inner_text(".rs-panel .rs-inspect"), f"{tag}: search focuses {some_stock} and shows its inspector")
                check(page.locator(".rs-panel .rs-on").count() == 1, f"{tag}: exactly one dot is focused")
                check("could not be drawn" not in page.inner_text("main") and not any("NotFoundError" in e for e in errors),
                      f"{tag}: Enter leaves the tab drawn, with no NotFoundError (Windows Chrome, 704c969)")
                # Open stock card: a NEW tab on that stock's page; this tab stays
                here = page.url
                with ctx.expect_page(timeout=15000) as new:
                    page.locator(".rs-panel").get_by_role("button", name="Open stock card", exact=True).click()
                tab = new.value
                tab.wait_for_load_state("domcontentloaded")
                check(re.search(r"#stock\?.*sym=" + re.escape(some_stock), tab.url) is not None and page.url == here,
                      f"{tag}: Open stock card opens {some_stock}'s page in a new tab ({tab.url.split('/')[-1]}) and this tab stays")
                tab.close()
                # rail: select a sector whose members exclude the focused stock, drivers, Explore group
                page.locator(".rs-panel").get_by_role("button", name="Sectors", exact=True).click()
                settle(page, 300)
                own = "sector:" + slug_rule()(stocks[some_stock]["sector"] or "")
                other = next((g for g in plotted_sectors if g != own
                              and page.locator(f".orb-rail button.orb-sector[data-rail-group='{g}']").count()), None)
                first = page.locator(f".orb-rail button.orb-sector[data-rail-group='{other}']") if other else page.locator(".orb-rail button.orb-sector").first
                gid = first.get_attribute("data-rail-group")
                first.click()
                settle(page, 300)
                check(page.locator(f".orb-rail button.orb-sector[data-rail-group='{gid}']").get_attribute("aria-pressed") == "true", f"{tag}: rail selection holds")
                page.locator(".orb-rail .orb-drivers").first.wait_for(timeout=30000)
                page.get_by_role("button", name="Explore group →").first.click()
                settle(page)
                frag = page.url.split("#")[-1]
                check("sc=stocks" in frag and ("g=" + gid.replace(":", "%3A") in frag or "g=" + gid in frag),
                      f"{tag}: Explore group goes to the chart's Stocks with {gid} in focus ({frag})")
                check("sym=" + some_stock not in frag, f"{tag}: Explore group cleared {some_stock}, which is outside {gid}")
                check(page.locator(".rs-panel .rs-in").count() > 0 or "not on this chart" in page.inner_text(".rs-panel").lower(),
                      f"{tag}: the group's constituents are highlighted")
                page.locator(".rs-panel .rs-svg").focus()
                page.keyboard.press("ArrowRight")
                page.keyboard.press("Enter")
                settle(page, 300)
                check(page.locator(".rs-panel .rs-on").count() == 1, f"{tag}: arrows and Enter focus a dot")
                page.keyboard.press("Escape")
                if phone:
                    box = page.locator(DRAWN).first.bounding_box()
                    if box:
                        page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                        settle(page, 300)
                        check(page.inner_text(".rs-panel .rs-inspect").strip() != "", f"{tag}: a tap opens the inspector")
                overflow = page.evaluate("document.scrollingElement.scrollWidth - window.innerWidth")
                check(overflow <= 1, f"{tag}: no horizontal overflow ({overflow}px)")
                # the dashboard date (Windows Chrome, 704c969): a stored day before the freeze withdraws the chart as soon as
                # it is picked, not after the day has loaded; Show draws the freeze at once with no second click; the address
                # follows each loaded day; the card's clock is unchanged; no "null" anywhere in the chart's text
                days = page.evaluate("() => [...document.querySelectorAll('#daySel option')].map(o => o.value)")
                fz_key = next((k for k in days if k.endswith("|" + fz) and not k.startswith("demo|")), None)
                older = next((k for k in days if "|" in k and not k.startswith("demo|") and k.split("|")[1] < fz), None)
                clock = lambda: page.evaluate("() => document.querySelector('.orb-rail select[aria-label=\"Leadership migration clock\"]')?.value || null")
                if fz_key and older:
                    clk0 = clock()
                    t1 = time.perf_counter()
                    page.select_option("#daySel", older)
                    try:
                        page.wait_for_function("""() => { const p = document.querySelector('.rs-panel .rs-plot');
                            return p && p.hidden && !!document.querySelector('.rs-panel .rs-refused'); }""", timeout=5000)
                    except Exception:  # noqa: BLE001 - reported by the check below
                        pass
                    run["withdraw_ms"] = round((time.perf_counter() - t1) * 1000)
                    check(page.locator(".rs-panel .rs-refused").count() == 1 and run["withdraw_ms"] < 2000,
                          f"{tag}: picking {older} withdraws the chart at once ({run['withdraw_ms']} ms)")
                    try:
                        page.wait_for_function("k => decodeURIComponent(location.hash).includes('day=' + k)", arg=older, timeout=60000)
                    except Exception:  # noqa: BLE001
                        pass
                    check(("day=" + older) in unquote(page.url) and page.locator(".rs-panel .rs-jump").count() == 1,
                          f"{tag}: once {older} has loaded the address carries it and Show is offered")
                    t1 = time.perf_counter()
                    page.locator(".rs-panel .rs-jump").click()
                    try:
                        page.wait_for_function("""() => { const p = document.querySelector('.rs-panel .rs-plot');
                            return p && !p.hidden && document.querySelectorAll('.rs-panel .rs-dot').length > 0; }""", timeout=5000)
                    except Exception:  # noqa: BLE001
                        pass
                    run["show_ms"] = round((time.perf_counter() - t1) * 1000)
                    check(page.locator(DRAWN).count() > 0 and page.eval_on_selector("#daySel", "s => s.value") == fz_key and run["show_ms"] < 2000,
                          f"{tag}: one click on Show draws {fz} at once ({run['show_ms']} ms)")
                    try:
                        page.wait_for_function("k => decodeURIComponent(location.hash).includes('day=' + k)", arg=fz_key, timeout=60000)
                    except Exception:  # noqa: BLE001
                        pass
                    check(("day=" + fz_key) in unquote(page.url), f"{tag}: the address follows Show to {fz_key}")
                    check(clock() == clk0, f"{tag}: the Leadership migration clock is unchanged ({clk0} -> {clock()})")
                else:
                    run["date_check"] = "skipped: no stored day before the freeze"
                words = page.inner_text(".rs-panel")
                check(re.search(r"\bnull\b", words) is None, f"{tag}: no 'null' in the chart's text")
                page.goto(args.base + "/#rotation?sc=sectors", wait_until="domcontentloaded")
                page.locator(DRAWN).first.wait_for(timeout=60000)
                settle(page)
                page.screenshot(path=str(out / f"rs-{tag}.png"), full_page=True)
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

        # ---- request count and cache hits: one status and one prepared workspace per load, nothing repeated once settled
        ctx = context(1440, 900, "light")
        page = ctx.new_page()
        seen = []
        page.on("response", lambda r: seen.append([r.status, r.url.split(r.url.split("/api/")[0])[-1] if "/api/" in r.url else r.url])
                if "/api/rotation/atlas" in r.url or "prepared=1" in r.url else None)
        page.goto(args.base + "/#rotation", wait_until="domcontentloaded")
        page.locator(DRAWN).first.wait_for(timeout=60000)
        settle(page, 1000)
        at_ready = list(seen)
        page.wait_for_timeout(40000)
        count = lambda rows, part: sum(1 for _, u in rows if part in u)
        check(count(at_ready, "/atlas/status") == 1 and count(at_ready, "prepared=1") == 1,
              f"one status and one prepared workspace per chart load ({at_ready})")
        check(all(c == 200 for c, u in seen if "prepared=1" in u), "every prepared workspace answered 200: a cache hit (prepared=1 never builds)")
        check(seen == at_ready, f"nothing repeated over 40 s once settled (no retry loop): {seen[len(at_ready):]}")
        receipt["requests"] = {"at_ready": at_ready, "after_40s": seen}
        ctx.close()

        # ---- stale, failure, late and recovery, by intercepting this browser's own requests
        def scenario(name, pattern, handler, expect_text):
            ctx2 = context(1440, 900, "light")
            pg = ctx2.new_page()
            pg.route(pattern, handler)
            pg.goto(args.base + "/#rotation", wait_until="domcontentloaded")
            pg.locator(READY).first.wait_for(timeout=60000)
            settle(pg, 1500)
            text = pg.inner_text(".rs-panel .rs-state") if pg.locator(".rs-panel .rs-state").count() else ""
            check(pg.locator(DRAWN).count() == 0 and expect_text.lower() in text.lower(), f"{name}: nothing drawn, it says why ({text.strip()[:120]!r})")
            pg.unroute(pattern)
            t = time.perf_counter()
            pg.locator(DRAWN).first.wait_for(timeout=45000)
            check(set(dots(pg)) == want["sectors:20"], f"{name}: recovers on the existing tick once the real reply returns ({(time.perf_counter() - t):.0f} s)")
            ctx2.close()

        def other_snapshot(route):
            resp = route.fetch()
            body = resp.json()
            body["atlas"]["target"]["daily_snapshot_id"] = snap + 1
            route.fulfill(response=resp, json=body)
        scenario("stale: the status names another daily snapshot", "**/api/rotation/atlas/status", other_snapshot, "snapshot")
        scenario("not prepared", "**/api/rotation/workspace?*prepared=1*",
                 lambda route: route.fulfill(status=503, json={"error": "This reading is not prepared yet.", "prepared": False}), "preparing")
        scenario("failure: the workspace request fails", "**/api/rotation/workspace?*prepared=1*", lambda route: route.abort(), "rotation")

        def late(route):
            time.sleep(4)
            route.continue_()
        ctx2 = context(1440, 900, "light")
        pg = ctx2.new_page()
        pg.route("**/api/rotation/atlas/status", late)
        pg.goto(args.base + "/#rotation", wait_until="domcontentloaded")
        pg.locator(".rs-panel .rs-state, " + DRAWN).first.wait_for(timeout=60000)
        check(pg.locator(DRAWN).count() == 0, "late: while the status is delayed nothing is drawn")
        pg.locator(DRAWN).first.wait_for(timeout=30000)
        check(set(dots(pg)) == want["sectors:20"], "late: the delayed reply is checked like any other, then drawn")
        ctx2.close()

        # ---- old links and Back/Forward within one session
        ctx = context(1440, 900, "light")
        page = ctx.new_page()
        for path in ("/#scan", "/rotation?view=explorer", "/rotation?view=radar&clock=daily"):
            page.goto(args.base + path, wait_until="domcontentloaded")
            page.locator(DRAWN).first.wait_for(timeout=60000)
            check(page.locator(".rs-panel").count() == 1 and page.locator(".orb-rail").count() == 1, f"{path} lands on Relative Strength ({page.url.split('/')[-1]})")
        page.goto(args.base + f"/#rotation?v=candidates&sym={some_stock}", wait_until="domcontentloaded")
        page.locator(DRAWN).first.wait_for(timeout=60000)
        settle(page, 300)
        check(some_stock in page.inner_text(".rs-panel .rs-inspect"), f"#rotation?v=candidates&sym={some_stock} lands on that stock in focus")
        hop = lambda frag: (page.evaluate("f => { location.hash = f; }", frag), settle(page, 500))
        state = lambda: page.evaluate("() => location.hash")
        hop(f"rotation?sc=stocks&g={plotted_sectors[0]}&sym={some_stock}&hz=5")
        a = (state(), page.inner_text(".rs-panel .rs-inspect"))
        hop(f"rotation?sc=sectors&g={plotted_sectors[-1]}")
        check(page.locator(".rs-panel .rs-on").count() <= 1 and some_stock not in page.inner_text(".rs-panel .rs-inspect"), "Forward to an address without a stock shows no stock")
        page.go_back()
        settle(page, 600)
        check(state() == a[0] and some_stock in page.inner_text(".rs-panel .rs-inspect"), f"Back restores {a[0]} with {some_stock} in focus")
        check(page.get_by_role("button", name="5 sessions", exact=True).get_attribute("aria-pressed") == "true", "Back restores 5 sessions")
        page.go_forward()
        settle(page, 600)
        check(some_stock not in page.inner_text(".rs-panel .rs-inspect")
              and page.get_by_role("button", name="20 sessions", exact=True).get_attribute("aria-pressed") == "true",
              "Forward again clears the stock and returns the horizon to 20 sessions")
        ctx.close()

        # ---- reduced motion
        ctx = context(1440, 900, "light", reduced_motion="reduce")
        page = ctx.new_page()
        page.goto(args.base + "/#rotation", wait_until="domcontentloaded")
        page.locator(DRAWN).first.wait_for(timeout=60000)
        dur = page.evaluate("getComputedStyle(document.querySelector('.rs-panel .rs-dot')).transitionDuration")
        check(dur in ("0s", ""), f"reduced motion: dots do not animate ({dur})")
        ctx.close()

        # ---- paired timings: candidate and baseline Rotation tab, alternating, to ready
        pairs = {"candidate": [], "baseline": []}
        sides = [("candidate", args.base, DRAWN)] + ([("baseline", args.compare_base, RAIL_READY)] if args.compare_base else [])
        for i in range(args.runs):
            for name, base, sel in (sides if i % 2 == 0 else sides[::-1]):
                ctx = context(1440, 900, "light")
                page = ctx.new_page()
                t0 = time.perf_counter()
                page.goto(base + "/#rotation", wait_until="domcontentloaded")
                page.locator(sel).first.wait_for(timeout=60000)
                pairs[name].append((time.perf_counter() - t0) * 1000)
                ctx.close()
        stat = lambda xs: {"n": len(xs), "p50_ms": round(pct(xs, .5)), "p95_ms": round(pct(xs, .95))} if xs else None
        receipt["timings"] = {k: stat(v) for k, v in pairs.items()}
        if args.compare_base:
            receipt["timings"]["paired_candidate_minus_baseline"] = stat([a - b for a, b in zip(pairs["candidate"], pairs["baseline"])])
        print("Timings:", json.dumps(receipt["timings"]))

        # ---- the card's rendered layout and interactions, and the other tabs, against the baseline
        if args.compare_base:
            parity = {}
            got = []
            for base in (args.base, args.compare_base):
                ctx = context(1440, 900, "light")
                page = ctx.new_page()
                page.goto(base + "/#rotation", wait_until="networkidle")
                page.locator(RAIL_READY).first.wait_for(timeout=60000)
                settle(page, 1500)
                rows = rail_rows(page)
                card = page.evaluate("() => { const r = document.querySelector('.orb-rail').getBoundingClientRect(); return {w: Math.round(r.width)}; }")
                sel = rows[0]["id"] if rows else None
                page.locator(f".orb-rail button.orb-sector[data-rail-group='{sel}']").click()
                page.locator(".orb-rail .orb-drivers").first.wait_for(timeout=30000)
                drivers = page.inner_text(".orb-rail .orb-drivers")
                pressed = rail_rows(page)
                got.append({"rows": rows, "card": card, "drivers": drivers, "pressed": [r["id"] for r in pressed if r["pressed"] == "true"]})
                ctx.close()
            a, b = got
            parity["rail_rows"] = [(r["id"], r["text"], r["h"]) for r in a["rows"]] == [(r["id"], r["text"], r["h"]) for r in b["rows"]]
            check(parity["rail_rows"], f"Leadership migration card: rows, order, text and row heights identical to the baseline ({len(a['rows'])} rows)")
            parity["rail_width"] = abs(a["card"]["w"] - b["card"]["w"]) <= 1
            check(parity["rail_width"], f"Leadership migration card width identical ({a['card']['w']} vs {b['card']['w']} px)")
            parity["rail_selection"] = a["pressed"] == b["pressed"] and a["drivers"] == b["drivers"]
            check(parity["rail_selection"], "selecting the first row: same selection and same drivers text as the baseline")
            for tab in OTHER_TABS:
                texts = []
                for base in (args.base, args.compare_base):
                    ctx = context(1440, 900, "light")
                    page = ctx.new_page()
                    page.goto(base + "/#" + tab, wait_until="networkidle")
                    page.wait_for_timeout(1500)
                    texts.append(page.inner_text("main") if page.locator("main").count() else "")
                    ctx.close()
                parity[tab] = texts[0] == texts[1]
                if not parity[tab]:
                    x, y = texts[0].splitlines(), texts[1].splitlines()
                    d = next(((i, p, q) for i, (p, q) in enumerate(zip(x, y)) if p != q), (min(len(x), len(y)), "", ""))
                    print(f"   first difference on {tab} at line {d[0]}: {d[1]!r} vs {d[2]!r}")
                check(parity[tab], f"#{tab} tab: text identical to the baseline")
            receipt["parity"] = parity
        browser.close()
    receipt["failures"] = FAILS
    (out / "receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(f"{'FAILED ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}; receipt in {out / 'receipt.json'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
