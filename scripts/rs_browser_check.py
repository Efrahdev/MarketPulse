"""Browser check for the Relative Strength tab (the old Rotation tab), through the real app entry point. Reads only.

Uses the installed Chrome through the existing Playwright in the dev environment (installs nothing). Run it against an
ISOLATED offline instance started from the candidate commit on a copy of the data, never the live dashboard: port
8766 and 8767 are refused unless --allow-production-port is given. --compare-base points at a second isolated instance running
the baseline (Atlas c2e6333 with the Home OI fix 2e493ad) on the same data copy; the Leadership migration card's
rendered layout and interactions, and the other tabs, are then compared with it (run after the close, when prices do
not move, or text differences are only timing).

  python -B scripts/rs_browser_check.py --base http://127.0.0.1:8768 --compare-base http://127.0.0.1:8769

Per viewport (1440, 1280, 1217, 390, 360, 320 wide) and theme (dark, light), on /#rotation:
  nav says Relative Strength, not Rotation; the chart is drawn (populated real data is required)
  the dots are exactly the identities of the independent API join (scripts/rs_check.py), not just the same count
  axis titles (relative log return; Atlas R, H40), zero lines, provenance names the daily snapshot row
  5 sessions moves dots across only (every height unchanged); Stocks dots = the join; search focuses a stock
  hover, both ways: a chart sector dot lights its rail row, a rail row lights its chart dot
  rail: selection holds, drivers open, Explore group shows that sector's constituents and clears a stock outside it
  keyboard (arrows and Enter), touch on phones; labels on phones: drawn, inside the plot, not overlapping
  Open stock card opens the stock's page in a NEW tab (#stock?sym=...) and leaves this tab where it was
  no console error, no CSP violation, no failed /static/ asset, no horizontal overflow
Per viewport and layout (A plot-first, B comparison-led, #rotation?lay=a|b), 15 Dec 2026:
  Leadership migration to the right on desktop, below at 1050 px and narrower; phones stack context, rankings, chart,
  pinned comparison; no page-wide horizontal overflow; RS 20D and RS 5D sort on the numbers, N/A last both ways,
  aria-sort follows, Enter flips; pins from the ledger and the chart (P) fill the comparison with log pp differences;
  the shared theme button repaints the workspace, the table, the tooltip and the card together with no reload, no
  request and no reset of order, sort or pins; a reload keeps the theme, sort and pins
  the app theme wins over a contradicting system theme (both ways, desktop and phone)
Once per run:
  request count: one status and one prepared workspace per chart load, none repeated over 40 s once settled
  (two /api/version ticks), and every prepared workspace answered 200 (a cache hit: prepared=1 never builds)
  stale, failure, late and recovery, by intercepting this browser's own requests: a status naming another daily
  snapshot (refused, then drawn on the next tick once the real reply returns), a workspace not prepared (waiting,
  then drawn), a network failure (refused with its reason, then drawn), a delayed status (loading, then drawn)
  old links (#scan, /rotation?view=explorer, /rotation?view=radar&clock=daily, #rotation?v=candidates&sym=)
  Back and Forward within one session restore the stock, group, scope and horizon of each address
  reduced motion: dots do not animate
  rapid date switching with /api/day answers held and released newest-request first: no dot on a day before the
  freeze, no dot off the freeze's positions, in any animation frame
  every non-2xx response is recorded with its address; expected are only the prepared workspace's 503 {prepared: false}
  and a busy /api/day 503 that the app's own retries turn into a 200 for the same day within 3 tries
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

VIEWPORTS = ((1440, 900), (1280, 800), (1217, 900), (390, 844), (360, 780), (320, 640))
THEMES = ("dark", "light")
OTHER_TABS = ("pulse", "atlas", "sectors", "stocks", "setup")
READY = ".rsx-a .rsx-dot, .rsx-a .rsx-gate-refused"
DRAWN = ".rsx-a .rsx-dot"
RAIL_READY = ".orb-rail .orb-sector"


# luminance of the first non-transparent background up the tree, and of the text, for the workspace and the card
LOOK = """() => { const lum = (c) => { const m = (c.match(/[\\d.]+/g) || []).map(Number);
        if (m.length < 3 || m[3] === 0) return null; const [r, g, b] = m.slice(0, 3).map(v => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; });
        return .2126 * r + .7152 * g + .0722 * b; };
    const bgOf = (n) => { let bg = null; for (; n && bg === null; n = n.parentElement) bg = lum(getComputedStyle(n).backgroundColor); return bg; };
    const f = document.querySelector('.rsx-a'), rail = document.querySelector('.orb-rail'), t = f.querySelector('h2'), kids = [...f.children].map(n => n.className);
    const row = rail && rail.querySelector('.orb-sector');
    return {bg: bgOf(f), ink: lum(getComputedStyle(f).color), rail_bg: rail ? bgOf(rail) : null, rail_ink: row ? lum(getComputedStyle(row).color) : null,
            ledger_bg: bgOf(f.querySelector('.rsv-table td') || f), title: t.innerText, cut: t.scrollWidth > t.clientWidth + 1,
            take_first: kids.indexOf('rsx-a-take') < kids.indexOf('rsx-a-meta'), html: document.documentElement.className}; }"""


def get_json(url):
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def dots(page):
    """key -> (x, y) of every drawn dot, from its transform."""
    return page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.rsx-a .rsx-dot')].map(c => {
        const m = /translate\\(([-\\d.]+)px,\\s*([-\\d.]+)px\\)/.exec(c.style.transform) || [];
        return [c.dataset.key, [+m[1], +m[2]]]; }))""")


WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def shown_date(page, iso):
    """The provenance date as displayed: its <time datetime> must be the ISO session and its text must read as that
    day (weekday, day, month, year), whatever punctuation the browser's en-GB format adds (e.g. 'Tue, 8 Dec 2026')."""
    t = page.locator(".rsx-a .rsx-prov-btn time")   # Field: the chart-data clock (the dashboard day is a second, separate date)
    if t.count() != 1:
        return False, "no chart-data <time> in the provenance"
    attr, text = t.get_attribute("datetime"), t.inner_text().strip()
    d = date.fromisoformat(iso)
    words = [str(int(w)) if w.isdigit() else w for w in re.findall(r"[A-Za-z]+|\d+", text)]
    ok = attr == iso and words == [WEEKDAYS[d.weekday()], str(d.day), MONTHS[d.month - 1], str(d.year)]
    return ok, f"datetime={attr!r} shown={text!r}"


def focused(page):
    """The name of the focused point in Field's inspector, or '' when nothing is focused (the inspector then lists the
    furthest-ahead names, so its whole text is not a test of focus)."""
    n = page.locator(".rsx-a .rsx-a-insp-name")
    return n.inner_text().strip() if n.count() else ""


def settle(page, ms=700):
    page.wait_for_timeout(ms)


def rail_rows(page):
    return page.evaluate("""() => [...document.querySelectorAll('.orb-rail .orb-sector')].map(b => {
        const r = b.getBoundingClientRect(); return {id: b.dataset.railGroup, text: b.innerText.trim(),
        w: Math.round(r.width), h: Math.round(r.height), pressed: b.getAttribute('aria-pressed')}; })""")


def labels_ok(page):
    """Phone labels: drawn, inside the plot, no two overlapping."""
    return page.evaluate("""() => { const svg = document.querySelector('.rsx-a .rsx-svg'); if (!svg) return {n: 0};
        const box = svg.getBoundingClientRect(), ls = [...svg.querySelectorAll('.rsx-lab')].filter(t => t.textContent.trim())
            .map(t => t.getBoundingClientRect());
        const inside = ls.every(r => r.left >= box.left - 1 && r.right <= box.right + 1 && r.top >= box.top - 1 && r.bottom <= box.bottom + 1);
        let overlap = 0; for (let i = 0; i < ls.length; i++) for (let j = i + 1; j < ls.length; j++) {
            const a = ls[i], b = ls[j]; if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) overlap++; }
        return {n: ls.length, inside, overlap}; }""")


def watch(page):
    """Every page error, console error (with the address Chrome names for it) and non-2xx response (with its address),
    kept apart so a console line can be matched to the response that caused it."""
    seen = {"pageerrors": [], "console": [], "http": []}
    page.on("pageerror", lambda e: seen["pageerrors"].append(str(e)))
    page.on("console", lambda m: seen["console"].append({"text": m.text, "url": (m.location or {}).get("url") or ""}) if m.type == "error" else None)

    def response(r):
        if r.status < 400:
            return
        row = {"status": r.status, "method": r.request.method, "url": r.url, "expected": False}
        # The one non-2xx the app asks for on purpose: the prepared workspace answers 503 {"prepared": false} while
        # Rotation is still preparing that reading; the chart says "still preparing" and draws on a later tick.
        if r.status == 503 and "/api/rotation/workspace" in r.url and "prepared=1" in r.url:
            try:
                body = r.json()
            except Exception:  # noqa: BLE001 - an unreadable body stays unexpected
                body = None
            row["prepared"] = body.get("prepared") if isinstance(body, dict) else None
            row["expected"] = row["prepared"] is False
        # The dashboard's own day read: the server's unchanged busy branch (shared_reads.ReadBusy: the one dashboard
        # lane is taken, e.g. by a cold build) answers 503, and app.js asks again after 1, 2 and 4 s. Such a 503 is
        # expected only if this view later gets a 200 for the same day within that retry budget (sort_errors).
        elif r.status == 503 and "/api/day?" in r.url:
            try:
                body = r.json()
            except Exception:  # noqa: BLE001
                body = None
            row["busy"] = isinstance(body, dict) and "retry" in str(body.get("error", "")).lower()
        seen["http"].append(row)

    def ok_day(r):
        if "/api/day?" in r.url and r.status == 200:
            seen["day_ok"].append(day_of(r.url))
    seen["day_ok"] = []
    page.on("response", ok_day)
    page.on("response", response)
    return seen


def day_of(url):
    """(dataset, date) of a /api/day address."""
    q = dict(re.findall(r"[?&](dataset|date)=([^&]+)", url))
    return q.get("dataset"), q.get("date")


DAY_RETRIES = 3   # app.js HISTORY_RETRY_GAPS: 1, 2 and 4 s


def sort_errors(seen):
    """(errors, expected): a console "Failed to load resource" line is expected only when it matches, by address or by
    being the only candidate, a recorded expected response; everything else is an error, with its address."""
    for r in seen["http"]:
        if r.get("busy") and day_of(r["url"]) in seen.get("day_ok", []):
            n = sum(1 for x in seen["http"] if x.get("busy") and day_of(x["url"]) == day_of(r["url"]))
            r["expected"] = n <= DAY_RETRIES
            r["why"] = f"busy day read, answered 200 after {n} retr{'y' if n == 1 else 'ies'} (budget {DAY_RETRIES})"
    pending = [r["url"] for r in seen["http"] if r["expected"]]
    errors, expected = list(seen["pageerrors"]), [r for r in seen["http"] if r["expected"]]
    for c in seen["console"]:
        hit = c["url"] if c["url"] in pending else (pending[0] if not c["url"] and len(pending) == 1 else None)
        if c["text"].startswith("Failed to load resource") and hit:
            pending.remove(hit)
            continue
        errors.append(c["text"] + (f" [{c['url']}]" if c["url"] else " [no address given]"))
    errors += [f"{r['status']} {r['method']} {r['url']}" for r in seen["http"] if not r["expected"]]
    return errors, expected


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
            ctx.add_init_script(f"try{{if(!sessionStorage.getItem('rs-check-theme')){{sessionStorage.setItem('rs-check-theme','1');localStorage.setItem('sp3.theme', JSON.stringify('{theme}'))}}}}catch(e){{}}")   # once per tab, so a reload keeps a theme the page switched
            ctx.add_init_script("""window.__csp=[];document.addEventListener('securitypolicyviolation',
                e=>window.__csp.push(e.violatedDirective+' '+e.blockedURI));""")
            return ctx

        for (w, hgt) in VIEWPORTS:
            phone = w < 700
            for theme in THEMES:
                tag = f"{w}x{hgt}-{theme}"
                ctx = context(w, hgt, theme, has_touch=phone, is_mobile=phone)
                page = ctx.new_page()
                assets = []
                seen = watch(page)
                errors = seen["pageerrors"]   # live view for the NotFoundError check; the full sort is at the end
                page.on("response", lambda r: assets.append([r.status, r.url]) if "/static/" in r.url and not r.ok else None)
                page.on("requestfailed", lambda r: assets.append([r.failure, r.url]) if "/static/" in r.url else None)
                t0 = time.perf_counter()
                page.goto(args.base + "/#rotation", wait_until="domcontentloaded")
                page.locator(DRAWN).first.wait_for(timeout=60000)
                # the dashboard's own day loads after the first paint: wait until the chart is ready on that day
                # (search enabled), so later steps never race a re-render. The default day is the newest stored day.
                page.wait_for_function("() => { const s = document.querySelector('.rsx-a .rsx-a-search-input'); return s && !s.disabled; }", timeout=60000)
                run = {"view": tag, "cold_ms": round((time.perf_counter() - t0) * 1000),
                       "dashboard_day": page.evaluate("() => document.getElementById('daySel')?.value || null")}
                nav = page.evaluate("[...document.querySelectorAll('nav a')].map(a => a.textContent.trim())")
                check(nav.count("Relative Strength") >= 1 and "Rotation" not in nav, f"{tag}: nav says Relative Strength, not Rotation ({nav})")
                check(page.locator(".orb-rail").count() == 1, f"{tag}: one Leadership migration card")
                # day and night (15 Dec 2026): the workspace AND the Leadership migration card follow the dashboard theme;
                # the title is never cut; the takeaway comes before the provenance
                look = page.evaluate(LOOK)
                dark = theme == "dark"
                follows = lambda bg, ink: bg is not None and (bg < 0.2 if dark else bg > 0.6) and (ink > bg) == dark
                check(follows(look["bg"], look["ink"]), f"{tag}: the workspace is drawn in the {theme} theme {look}")
                check(follows(look["rail_bg"], look["rail_ink"]), f"{tag}: the Leadership migration card is drawn in the {theme} theme {look}")
                check("relative strength" in look["title"].lower() and not look["cut"], f"{tag}: the title is shown whole ({look['title']!r})")
                check(look["take_first"], f"{tag}: the plain-language takeaway comes before the provenance")
                if phone:
                    below = page.evaluate("""() => { const a = document.querySelector('.rsx-a').getBoundingClientRect(),
                        b = document.querySelector('.orb-rail').getBoundingClientRect(); return b.top >= a.bottom - 1; }""")
                    check(below, f"{tag}: the card stacks below the chart")
                drawn = set(dots(page))
                check(drawn == want["sectors:20"], f"{tag}: sector dots are exactly the {len(want['sectors:20'])} identities of the API join "
                      f"(missing {sorted(want['sectors:20'] - drawn)[:5]}, extra {sorted(drawn - want['sectors:20'])[:5]})")
                prov = page.inner_text(".rsx-a .rsx-prov")
                ok, said = shown_date(page, fz)
                check(f"daily snapshot {snap}" in prov and ok, f"{tag}: provenance shows {fz} and daily snapshot {snap} ({said}; {prov[:140]!r})")
                day = (run["dashboard_day"] or "|").split("|")[1]
                if day and day != fz:
                    check(page.locator(".rsx-a .rsx-prov-lead").count() == 1, f"{tag}: the dashboard day {day} differs from the freeze {fz} and the chart says so")
                html = page.inner_html(".rsx-a .rsx-plot")
                check("relative log return" in html.lower() and ("Atlas R, H40" in html or (phone and "Atlas R" in html)), f"{tag}: both axis titles drawn (relative log return; Atlas R, H40)")
                check(page.locator(".rsx-a .rsx-zero").count() >= 2, f"{tag}: both zero lines drawn")
                if phone:
                    lab = labels_ok(page)
                    check(lab["n"] > 0 and lab["inside"] and lab["overlap"] == 0, f"{tag}: phone labels drawn inside the plot without overlap {lab}")
                if not phone:
                    # hover, chart to rail: a sector dot lights its rail row
                    gid = plotted_sectors[0]
                    dot = page.locator(f".rsx-a .rsx-dot[data-key='sector:{gid}']")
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
                    lit = page.evaluate("() => [...document.querySelectorAll('.rsx-a .rsx-dot.orb-hover')].map(c => c.dataset.group)")
                    check(lit == ([rid] if rid in expect["sectors:20"]["points"] else []), f"{tag}: hovering the {rid} rail row lights its chart dot ({lit})")
                    page.mouse.move(0, 0)
                before = dots(page)
                page.locator(".rsx-a").get_by_role("button", name="5 sessions", exact=True).click()
                settle(page)
                after = dots(page)
                check(set(after) == want["sectors:5"] and all(abs(before[k][1] - after[k][1]) < 0.01 for k in before if k in after),
                      f"{tag}: 5 sessions moves dots across only, same identities as the join")
                check("hz=5" in page.url, f"{tag}: the address carries hz=5")
                page.locator(".rsx-a").get_by_role("button", name="Stocks", exact=True).click()
                settle(page)
                drawn = set(dots(page))
                check(drawn == want["stocks:5"], f"{tag}: stock dots are exactly the {len(want['stocks:5'])} identities of the join "
                      f"(missing {sorted(want['stocks:5'] - drawn)[:5]}, extra {sorted(drawn - want['stocks:5'])[:5]})")
                page.fill(".rsx-a .rsx-a-search-input", some_stock)
                page.press(".rsx-a .rsx-a-search-input", "Enter")
                try:
                    page.wait_for_function("""s => { const i = document.querySelector('.rsx-a .rsx-a-insp-name');
                        return i && i.textContent === s && document.querySelectorAll('.rsx-a circle.rsx-on').length === 1; }""",
                                           arg=some_stock, timeout=5000)
                except Exception:  # noqa: BLE001 - reported by the checks below
                    pass
                check(some_stock in page.inner_text(".rsx-a .rsx-a-insp"), f"{tag}: search focuses {some_stock} and shows its inspector")
                check(page.locator(".rsx-a circle.rsx-on").count() == 1, f"{tag}: exactly one dot is focused")
                check("could not be drawn" not in page.inner_text("main") and not any("NotFoundError" in e for e in errors),
                      f"{tag}: Enter leaves the tab drawn, with no NotFoundError (Windows Chrome, 704c969)")
                # Open stock card: a NEW tab on that stock's page; this tab stays
                here = page.url
                with ctx.expect_page(timeout=15000) as new:
                    page.locator(".rsx-a").get_by_role("button", name="Open stock card", exact=True).click()
                tab = new.value
                tab.wait_for_load_state("domcontentloaded")
                check(re.search(r"#stock\?.*sym=" + re.escape(some_stock), tab.url) is not None and page.url == here,
                      f"{tag}: Open stock card opens {some_stock}'s page in a new tab ({tab.url.split('/')[-1]}) and this tab stays")
                tab.close()
                # rail: select a sector whose members exclude the focused stock, drivers, Explore group
                page.locator(".rsx-a").get_by_role("button", name="Sectors", exact=True).click()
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
                check(page.locator(".rsx-a .rsx-in").count() > 0 or "not on this chart" in page.inner_text(".rsx-a").lower(),
                      f"{tag}: the group's constituents are highlighted")
                # keyboard: focus must survive redraws (an answer arriving between focusing and the keys); Windows
                # Chrome on 5e587fe lost it, so the keys went to the page and no dot was focused (7 of 8 views)
                page.locator(".rsx-a .rsx-svg").focus()
                settle(page, 500)
                on_svg = "() => !!document.activeElement && document.activeElement.classList.contains('rsx-svg')"
                kb = {"focused_before_keys": page.evaluate(on_svg)}
                page.keyboard.press("ArrowRight")
                page.keyboard.press("Enter")
                try:
                    page.wait_for_function("() => document.querySelectorAll('.rsx-a circle.rsx-on').length === 1", timeout=3000)
                except Exception:  # noqa: BLE001 - reported by the check below
                    pass
                settle(page, 300)
                kb.update(on=page.locator(".rsx-a circle.rsx-on").count(), focused_after=page.evaluate(on_svg),
                          active=page.evaluate("() => { const a = document.activeElement; return a ? a.tagName + '.' + (a.getAttribute('class') || '') : null; }"))
                run["keyboard"] = kb
                check(kb["focused_before_keys"], f"{tag}: the chart keeps keyboard focus across a redraw ({kb['active']})")
                check(kb["on"] == 1 and kb["focused_after"], f"{tag}: arrows and Enter focus one dot and the chart keeps focus {kb}")
                page.keyboard.press("Escape")
                if phone:
                    box = page.locator(DRAWN).first.bounding_box()
                    if box:
                        page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                        settle(page, 300)
                        check(page.locator(".rsx-a .rsx-a-insp-name").count() == 1, f"{tag}: a tap opens the inspector")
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
                        page.wait_for_function("""() => { const p = document.querySelector('.rsx-a .rsx-a-stage');
                            return p && p.hidden && !!document.querySelector('.rsx-a .rsx-gate-refused'); }""", timeout=5000)
                    except Exception:  # noqa: BLE001 - reported by the check below
                        pass
                    run["withdraw_ms"] = round((time.perf_counter() - t1) * 1000)
                    check(page.locator(".rsx-a .rsx-gate-refused").count() == 1 and run["withdraw_ms"] < 2000,
                          f"{tag}: picking {older} withdraws the chart at once ({run['withdraw_ms']} ms)")
                    try:
                        page.wait_for_function("k => decodeURIComponent(location.hash).includes('day=' + k)", arg=older, timeout=60000)
                    except Exception:  # noqa: BLE001
                        pass
                    check(("day=" + older) in unquote(page.url) and page.locator(".rsx-a .rsx-jump").count() == 1,
                          f"{tag}: once {older} has loaded the address carries it and Show is offered")
                    t1 = time.perf_counter()
                    page.locator(".rsx-a .rsx-jump").click()
                    try:
                        page.wait_for_function("""() => { const p = document.querySelector('.rsx-a .rsx-a-stage');
                            return p && !p.hidden && document.querySelectorAll('.rsx-a .rsx-dot').length > 0; }""", timeout=5000)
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
                words = page.inner_text(".rsx-a")
                check(re.search(r"\bnull\b", words) is None, f"{tag}: no 'null' in the chart's text")
                page.goto(args.base + "/#rotation?sc=sectors", wait_until="domcontentloaded")
                page.locator(DRAWN).first.wait_for(timeout=60000)
                settle(page)
                page.screenshot(path=str(out / f"rs-{tag}.png"), full_page=True)
                page.locator(".rsx-a").get_by_role("button", name="Stocks", exact=True).click()
                settle(page)
                page.screenshot(path=str(out / f"rs-{tag}-stocks.png"), full_page=True)
                csp = page.evaluate("window.__csp || []")
                errors, expected = sort_errors(seen)
                run["non_2xx"] = seen["http"]
                run["expected_non_2xx"] = expected
                check(not errors, f"{tag}: no console errors and no unexpected non-2xx response {errors[:3]}")
                check(not csp, f"{tag}: no content security policy violations {csp[:3]}")
                check(not assets, f"{tag}: every /static/ asset loaded {assets[:3]}")
                run.update(errors=errors[:5], csp=csp[:5], assets=assets[:5])
                receipt["runs"].append(run)
                print(json.dumps(run), flush=True)
                ctx.close()

        # ---- layouts A and B (15 Dec 2026): placement, phone order and overflow at every width; sorting on the numbers
        # with N/A last and keyboard-operable headers; pins from the ledger and from the chart; the shared theme switch
        # repaints everything at once with no reload, no request and no reset; a reload keeps the theme, sort and pins;
        # the app theme wins over a contradicting operating-system theme
        receipt["layouts"] = lay_runs = []
        ready_js = "() => { const s = document.querySelector('.rsx-a .rsx-a-search-input'); return s && !s.disabled; }"
        geo_js = """() => { const r = (s) => { const n = document.querySelector(s); if (!n) return null; const b = n.getBoundingClientRect();
                return {l: b.left, r: b.right, t: b.top, b: b.bottom}; };
            return {desk: r('.rsx-a'), rail: r('.orb-rail'), glance: r('.rsv-glance'), ledger: r('.rsv-ledger'), chart: r('.rsv-chart'), cmp: r('.rsv-cmp'),
                    over: document.scrollingElement.scrollWidth - window.innerWidth}; }"""
        col_js = """k => [...document.querySelectorAll('.rsv-ledger-table tbody tr.rsv-row')].map(tr => {
                const c = tr.querySelector('td.rsv-c-' + k); const t = c ? c.innerText.trim() : '';
                return t.startsWith('N/A') ? null : parseFloat(t.replace('\\u2212', '-').replace('%', '')); })"""
        aria_js = "k => document.querySelector('.rsv-ledger-table th.rsv-c-' + k)?.getAttribute('aria-sort')"

        def ordered(vals, desc):
            fin = [v for v in vals if v is not None]
            nulls_last = all(v is None for v in vals[len(fin):])
            mono = all((a >= b) if desc else (a <= b) for a, b in zip(fin, fin[1:]))
            return nulls_last and mono

        for (w, hgt) in VIEWPORTS:
            phone, wide = w < 761, w > 1050
            for lay in ("a", "b"):
                tag = f"{w}x{hgt}-layout-{lay}"
                ctx = context(w, hgt, "dark", has_touch=w < 700, is_mobile=w < 700)
                page = ctx.new_page()
                api = []
                page.on("request", lambda r: api.append(r.url) if "/api/rotation" in r.url or "/api/day" in r.url else None)
                page.goto(args.base + f"/#rotation?sc=stocks&lay={lay}", wait_until="domcontentloaded")
                page.locator(DRAWN).first.wait_for(timeout=60000)
                page.wait_for_function(ready_js, timeout=60000)
                settle(page)
                run = {"view": tag}
                check(page.locator(f".rsx-a.rsv-{lay}").count() == 1, f"{tag}: layout {lay.upper()} is drawn from the address")
                g = page.evaluate(geo_js)
                run["geometry"] = g
                check(g["over"] <= 1, f"{tag}: no page-wide horizontal overflow ({g['over']}px)")
                if wide:
                    check(g["rail"]["l"] >= g["desk"]["r"] - 1 and g["rail"]["t"] < g["desk"]["b"], f"{tag}: Leadership migration sits to the right")
                else:
                    check(g["rail"]["t"] >= g["desk"]["b"] - 1, f"{tag}: Leadership migration stacks below the workspace")
                if phone:
                    order = [g[k]["t"] for k in ("glance", "ledger", "chart", "cmp")]
                    check(order == sorted(order), f"{tag}: phones stack context, rankings, chart, pinned comparison ({order})")
                elif lay == "a":
                    check(g["chart"]["t"] < g["ledger"]["t"], f"{tag}: A puts the chart first")
                elif w >= 1240:
                    check(abs(g["ledger"]["t"] - g["chart"]["t"]) < 4 and g["ledger"]["r"] <= g["chart"]["l"] + 1, f"{tag}: B sets the ledger beside the chart")
                # sorting: RS 20D descending by default; RS 5D press, then again; N/A last both ways; aria-sort follows
                check(page.evaluate(aria_js, "rs20") == "descending" and ordered(page.evaluate(col_js, "rs20"), True), f"{tag}: ranked by RS 20D, highest first, N/A last")
                btn = page.locator(".rsv-ledger-table th.rsv-c-rs5 button.rsv-sort")
                btn.click()
                check(page.evaluate(aria_js, "rs5") == "descending" and ordered(page.evaluate(col_js, "rs5"), True), f"{tag}: RS 5D descending, N/A last")
                btn.focus()
                page.keyboard.press("Enter")
                check(page.evaluate(aria_js, "rs5") == "ascending" and ordered(page.evaluate(col_js, "rs5"), False), f"{tag}: Enter flips to ascending, N/A still last")
                box = btn.bounding_box()
                if w < 700:
                    check(box and box["height"] >= 39, f"{tag}: the sort header is touch-sized ({box})")
                # pins: two from the ledger, one from the chart (keyboard P); the comparison lists them, the chart outlines them
                pins = page.locator(".rsv-ledger-table .rsv-pin")
                pins.nth(0).click()
                pins.nth(1).click()
                page.locator(".rsx-a .rsx-svg").focus()
                page.keyboard.press("ArrowRight")
                page.keyboard.press("p")
                settle(page, 300)
                n_cmp = page.locator(".rsv-cmp-table tbody tr.rsv-row").count()
                check(n_cmp in (2, 3), f"{tag}: pinned from the ledger and the chart, compared side by side ({n_cmp})")
                check(page.locator(".rsv-cmp-table .rsv-diff").count() > 0 and "log pp" in page.inner_text(".rsv-cmp"), f"{tag}: differences in log pp, not as % returns")
                before = {"ids": page.evaluate("() => [...document.querySelectorAll('.rsv-ledger-table tbody tr.rsv-row')].map(r => r.dataset.id)"),
                          "pins": page.evaluate("() => [...document.querySelectorAll('.rsv-cmp-table tbody tr.rsv-row')].map(r => r.dataset.id)"),
                          "sort": page.evaluate(aria_js, "rs5")}
                page.screenshot(path=str(out / f"rs-{tag}-dark.png"), full_page=True)
                # the shared theme button: repaint, no reload, no request, nothing reset
                n_api = len(api)
                page.evaluate("() => { window.__noReload = true; }")
                t0 = time.perf_counter()
                page.locator("#themeBtn").click()
                page.wait_for_function("() => document.documentElement.classList.contains('mp-light')", timeout=3000)
                run["theme_switch_ms"] = round((time.perf_counter() - t0) * 1000)
                look = page.evaluate(LOOK)
                check(look["bg"] > 0.6 and look["rail_bg"] > 0.6 and look["ledger_bg"] > 0.6 and look["ink"] < look["bg"],
                      f"{tag}: one press turns the workspace, the table and the card light together {look}")
                after = {"ids": page.evaluate("() => [...document.querySelectorAll('.rsv-ledger-table tbody tr.rsv-row')].map(r => r.dataset.id)"),
                         "pins": page.evaluate("() => [...document.querySelectorAll('.rsv-cmp-table tbody tr.rsv-row')].map(r => r.dataset.id)"),
                         "sort": page.evaluate(aria_js, "rs5")}
                check(after == before and page.evaluate("() => window.__noReload === true"), f"{tag}: the theme switch keeps order, sort and pins, without a reload")
                check(len(api) == n_api, f"{tag}: the theme switch asks the server for nothing ({api[n_api:]})")
                if not w < 700:
                    page.locator(".rsx-a .rsx-dot").first.hover(force=True)
                    settle(page, 150)
                    tip = page.evaluate("() => { const t = document.querySelector('.rsx-a .rsx-tag'); return t && !t.hidden ? getComputedStyle(t).backgroundColor : null; }")
                    check(tip is None or tip in ("rgb(255, 255, 255)",), f"{tag}: the tooltip follows the light theme ({tip})")
                page.screenshot(path=str(out / f"rs-{tag}-light.png"), full_page=True)
                page.reload(wait_until="domcontentloaded")
                page.locator(DRAWN).first.wait_for(timeout=60000)
                page.wait_for_function(ready_js, timeout=60000)
                settle(page)
                kept = {"ids": page.evaluate("() => [...document.querySelectorAll('.rsv-ledger-table tbody tr.rsv-row')].map(r => r.dataset.id)"),
                        "pins": page.evaluate("() => [...document.querySelectorAll('.rsv-cmp-table tbody tr.rsv-row')].map(r => r.dataset.id)"),
                        "sort": page.evaluate(aria_js, "rs5")}
                check("mp-light" in page.evaluate("document.documentElement.className") and kept == before, f"{tag}: a reload keeps the light theme, the sort and the pins")
                lay_runs.append(run)
                print(json.dumps(run)[:400], flush=True)
                ctx.close()
        # the app theme governs when the operating system says the opposite, at a desktop and a phone width
        for (w, hgt) in ((1440, 900), (390, 844)):
            for os_theme, app_theme in (("dark", "light"), ("light", "dark")):
                tag = f"{w}x{hgt}-os-{os_theme}-app-{app_theme}"
                ctx = context(w, hgt, app_theme, color_scheme=os_theme, has_touch=w < 700, is_mobile=w < 700)
                page = ctx.new_page()
                page.goto(args.base + "/#rotation", wait_until="domcontentloaded")
                page.locator(DRAWN).first.wait_for(timeout=60000)
                settle(page)
                look = page.evaluate(LOOK)
                dark = app_theme == "dark"
                ok = all(v is not None and (v < 0.2 if dark else v > 0.6) for v in (look["bg"], look["rail_bg"], look["ledger_bg"]))
                check(ok and ("mp-" + app_theme) in look["html"], f"{tag}: the app's {app_theme} theme wins over the system's {os_theme} {look}")
                page.screenshot(path=str(out / f"rs-{tag}.png"), full_page=True)
                lay_runs.append({"view": tag, "look": look})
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
        # One status, or two when the Rotation stream's first report lands while the first status is in flight: by
        # design (rs-evidence.js) an answer to a question asked before the latest event is discarded and asked once
        # more, so a delayed reply never pairs with newer evidence. Exactly one prepared workspace either way.
        check(count(at_ready, "/atlas/status") in (1, 2) and count(at_ready, "prepared=1") == 1,
              f"one status (two if the stream's first report crossed it) and one prepared workspace per chart load ({at_ready})")
        check(all(c == 200 for c, u in seen if "prepared=1" in u), "every prepared workspace answered 200: a cache hit (prepared=1 never builds)")
        check(seen == at_ready, f"nothing repeated over 40 s once settled (no retry loop): {seen[len(at_ready):]}")
        receipt["requests"] = {"at_ready": at_ready, "after_40s": seen}
        ctx.close()

        # ---- rapid date switching with the dashboard's day responses held back (Windows Chrome, 704c969 and 5e587fe):
        # pick an older day, the freeze, the older day again and the newest day in quick succession while every
        # /api/day answer for those days is held, then release the answers newest-request first (the stale ones land
        # last). At every step and in every animation frame: no dot while the picker shows a day before the freeze,
        # and every dot shown sits exactly where the freeze puts it (no old coordinates survive or come back).
        receipt["rapid_switch"] = rs = {"steps": []}
        ctx = context(1440, 900, "light")
        page = ctx.new_page()
        seen = watch(page)
        page.goto(args.base + "/#rotation", wait_until="domcontentloaded")
        page.locator(DRAWN).first.wait_for(timeout=60000)
        page.wait_for_function("() => { const s = document.querySelector('.rsx-a .rsx-a-search-input'); return s && !s.disabled; }", timeout=60000)
        settle(page, 1000)
        base = dots(page)
        days = page.evaluate("() => [...document.querySelectorAll('#daySel option')].map(o => o.value)")
        newest = page.eval_on_selector("#daySel", "s => s.value")
        fz_key = next((k for k in days if k.endswith("|" + fz) and not k.startswith("demo|")), None)
        older = next((k for k in days if "|" in k and not k.startswith("demo|") and k.split("|")[1] < fz), None)
        if not (fz_key and older and base):
            rs["skipped"] = "no stored day before the freeze, or no freeze day, on this data"
            check(False, f"rapid switching: needs a stored day before the freeze and the freeze day ({rs['skipped']})")
        else:
            held = []
            picks = {k.split("|")[1] for k in (older, fz_key, newest)}

            def hold(route):
                date = (re.search(r"[?&]date=([0-9-]+)", route.request.url) or [None, None])[1]
                if date in picks:
                    held.append(route)
                else:
                    route.continue_()
            page.route("**/api/day?*", hold)
            page.evaluate("""a => { const M = window.__rsMon = {frames: 0, early: 0, moved: 0, samples: []};
                const tick = () => { M.frames++;
                    const d = (document.getElementById('daySel')?.value || '').split('|')[1] || '';
                    const ds = [...document.querySelectorAll('.rsx-a .rsx-dot')];
                    if (d && d < a.fz && ds.length) { M.early++; if (M.samples.length < 8) M.samples.push({day: d, dots: ds.length}); }
                    for (const c of ds) { const m = /translate\\(([-\\d.]+)px,\\s*([-\\d.]+)px\\)/.exec(c.style.transform), b = a.base[c.dataset.key];
                        if (!m || !b || Math.abs(+m[1] - b[0]) > 0.5 || Math.abs(+m[2] - b[1]) > 0.5) {
                            M.moved++; if (M.samples.length < 8) M.samples.push({day: d, key: c.dataset.key, at: m && [+m[1], +m[2]], base: b || null}); break; } }
                    if (!M.stop) requestAnimationFrame(tick); };
                requestAnimationFrame(tick); }""", {"fz": fz, "base": base})

            def state_now():
                return page.evaluate("""() => { const p = document.querySelector('.rsx-a .rsx-a-stage');
                    return {picker: document.getElementById('daySel').value, hidden: !p || p.hidden,
                            refused: document.querySelectorAll('.rsx-a .rsx-gate-refused').length,
                            dots: document.querySelectorAll('.rsx-a .rsx-dot').length, hash: decodeURIComponent(location.hash)}; }""")

            def same_as_base():
                now = dots(page)
                return set(now) == set(base) and all(abs(now[k][0] - base[k][0]) <= 0.5 and abs(now[k][1] - base[k][1]) <= 0.5 for k in now)

            def expect_for(key, label):
                st = state_now()
                if key.split("|")[1] < fz:
                    ok = st["picker"] == key and st["dots"] == 0 and st["refused"] >= 1
                else:
                    try:
                        page.wait_for_function("() => document.querySelectorAll('.rsx-a .rsx-dot').length > 0", timeout=2000)
                    except Exception:  # noqa: BLE001 - reported below
                        pass
                    st = state_now()
                    ok = st["picker"] == key and st["dots"] > 0 and not st["hidden"] and same_as_base()
                rs["steps"].append({"step": label, "held": len(held), **st, "ok": ok})
                check(ok, f"rapid switching, {label}: the chart matches the picked day {key} ({st['dots']} dots, refused={st['refused']})")

            for i, key in enumerate((older, fz_key, older, newest)):
                before = len(held)
                page.select_option("#daySel", key)
                t_end = time.perf_counter() + 5
                while len(held) == before and time.perf_counter() < t_end:   # the day request reaches the route
                    page.wait_for_timeout(25)
                expect_for(key, f"pick {i + 1} ({key.split('|')[1]}), answers held")
            rs["held_requests"] = [r.request.url.split("/api/")[-1] for r in held]
            check(len(held) >= 3, f"rapid switching: the day answers were held ({len(held)} held)")
            for j, route in enumerate(reversed(held)):
                route.continue_()
                settle(page, 400)
                expect_for(newest, f"answer {j + 1} of {len(held)} released (newest request first)")
            page.unroute("**/api/day?*")
            try:
                page.wait_for_function("k => decodeURIComponent(location.hash).includes('day=' + k)", arg=newest, timeout=15000)
            except Exception:  # noqa: BLE001
                pass
            settle(page, 800)
            final = state_now()
            mon = page.evaluate("() => { const M = window.__rsMon; M.stop = true; return M; }")
            errors, expected = sort_errors(seen)
            rs.update(final=final, monitor=mon, errors=errors[:5], expected_non_2xx=expected)
            check(final["picker"] == newest and ("day=" + newest) in final["hash"] and final["dots"] > 0 and same_as_base(),
                  f"rapid switching: ends on {newest} in the picker and the address, drawn at the freeze's own positions")
            check(mon["frames"] > 10 and mon["early"] == 0 and mon["moved"] == 0,
                  f"rapid switching: in {mon['frames']} frames no dot on a day before the freeze and none off its freeze position {mon['samples'][:3]}")
            check(not errors, f"rapid switching: no console errors and no unexpected non-2xx response {errors[:3]}")
        ctx.close()

        # ---- stale, failure, late and recovery, by intercepting this browser's own requests
        receipt["scenarios"] = {}

        def scenario(name, pattern, handler, expect, kind):
            """kind 'refused': a refusal (.rsx-gate-refused) that says why; kind 'waiting': the legitimate waiting state
            (.rsx-gate-loading, no refusal), e.g. Rotation still preparing. Either way nothing is drawn, then it recovers."""
            ctx2 = context(1440, 900, "light")
            pg = ctx2.new_page()
            pg.route(pattern, handler)
            pg.goto(args.base + "/#rotation", wait_until="domcontentloaded")
            try:
                pg.wait_for_function("""re => document.querySelectorAll('.rsx-a .rsx-dot').length > 0
                    || new RegExp(re, 'i').test(document.querySelector('.rsx-a .rsx-gate')?.innerText || '')""", arg=expect, timeout=60000)
            except Exception:  # noqa: BLE001 - reported by the check below
                pass
            settle(pg, 1500)
            text = pg.inner_text(".rsx-a .rsx-gate") if pg.locator(".rsx-a .rsx-gate").count() else ""
            refused = pg.locator(".rsx-a .rsx-gate-refused").count()
            receipt["scenarios"][name] = {"text": text.strip()[:300], "refused": refused, "dots": pg.locator(DRAWN).count()}
            shape = refused >= 1 if kind == "refused" else refused == 0 and pg.locator(".rsx-a .rsx-gate-loading").count() >= 1
            check(pg.locator(DRAWN).count() == 0 and shape and re.search(expect, text, re.IGNORECASE) is not None,
                  f"{name}: nothing drawn, it says why ({kind}: {text.strip()[:120]!r})")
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
        # The product has two correct refusals here, depending on which arrives first: the status and workspace name
        # different daily snapshots ("...daily snapshot (N) is not the one the Atlas map was built for (M)..."), or the
        # stream's daily snapshot is newer than the one the status names ("The daily Rotation data changed ... withdrawn
        # until ..."). Both refuse and draw nothing; the receipt keeps which one was shown.
        scenario("stale: the status names another daily snapshot", "**/api/rotation/atlas/status", other_snapshot,
                 r"daily snapshot .* is not the one the Atlas map was built for|daily Rotation data changed .* withdrawn", "refused")
        # 503 {"prepared": false} is Rotation still preparing: the product waits ("still preparing", no refusal) and
        # draws on a later tick; the old check waited for a refusal that is never shown and timed out (harness fault)
        scenario("not prepared", "**/api/rotation/workspace?*prepared=1*",
                 lambda route: route.fulfill(status=503, json={"error": "This reading is not prepared yet.", "prepared": False}),
                 r"still preparing", "waiting")
        scenario("failure: the workspace request fails", "**/api/rotation/workspace?*prepared=1*", lambda route: route.abort(), "rotation", "refused")

        def late(route):
            time.sleep(4)
            route.continue_()
        ctx2 = context(1440, 900, "light")
        pg = ctx2.new_page()
        pg.route("**/api/rotation/atlas/status", late)
        pg.goto(args.base + "/#rotation", wait_until="domcontentloaded")
        pg.locator(".rsx-a .rsx-gate, " + DRAWN).first.wait_for(timeout=60000)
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
            check(page.locator(".rsx-a").count() == 1 and page.locator(".orb-rail").count() == 1, f"{path} lands on Relative Strength ({page.url.split('/')[-1]})")
        page.goto(args.base + f"/#rotation?v=candidates&sym={some_stock}", wait_until="domcontentloaded")
        page.locator(DRAWN).first.wait_for(timeout=60000)
        settle(page, 300)
        check(some_stock == focused(page), f"#rotation?v=candidates&sym={some_stock} lands on that stock in focus")
        hop = lambda frag: (page.evaluate("f => { location.hash = f; }", frag), settle(page, 500))
        state = lambda: page.evaluate("() => location.hash")
        hop(f"rotation?sc=stocks&g={plotted_sectors[0]}&sym={some_stock}&hz=5")
        a = (state(), focused(page))
        hop(f"rotation?sc=sectors&g={plotted_sectors[-1]}")
        check(page.locator(".rsx-a circle.rsx-on").count() <= 1 and some_stock != focused(page), "Forward to an address without a stock shows no stock")
        page.go_back()
        settle(page, 600)
        check(state() == a[0] and some_stock == focused(page), f"Back restores {a[0]} with {some_stock} in focus")
        check(page.get_by_role("button", name="5 sessions", exact=True).get_attribute("aria-pressed") == "true", "Back restores 5 sessions")
        page.go_forward()
        settle(page, 600)
        check(some_stock != focused(page)
              and page.get_by_role("button", name="20 sessions", exact=True).get_attribute("aria-pressed") == "true",
              "Forward again clears the stock and returns the horizon to 20 sessions")
        ctx.close()

        # ---- reduced motion
        ctx = context(1440, 900, "light", reduced_motion="reduce")
        page = ctx.new_page()
        page.goto(args.base + "/#rotation", wait_until="domcontentloaded")
        page.locator(DRAWN).first.wait_for(timeout=60000)
        dur = page.evaluate("getComputedStyle(document.querySelector('.rsx-a .rsx-dot')).transitionDuration")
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
