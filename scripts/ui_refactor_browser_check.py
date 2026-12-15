"""Browser check for the owner's visual refactor brief (15 Dec 2026). Reads only; run against an offline preview.

Uses the installed Chrome through an existing Playwright in the dev environment (installs nothing). For desktop and
narrow viewports in both themes it opens the real app and records:
  Home   four cards on the left, the third the compact Price card and the fourth OI . RVOL; exactly one PD strip
         with four items; the strip's height against a card header; the (i) notes open, are formatted, close on Esc
         and hand focus back, and Esc on a note does not reset Home
  Atlas  Sectors by stage lists every published sector with no inner scroll either way; on desktop its top and
         bottom edges match the map's; the expand button opens a dialog of about 90% of the viewport, Esc and Close
         shut it and focus returns to the button; the map and Sectors by stage (i) notes, opened inside a selected
         sector and then a selected stock, close on Esc, hand focus back and leave the sector and stock selected,
         and Esc with no note open still steps out (stock, then sectors)
  Type   computed family, size, weight, line height and letter spacing of headings, chrome, labels and numbers on
         Home, Atlas, Relative Strength, Sectors, Stocks and Setup, and which installed font actually renders them
         (from Chrome's own font report)
  Price  the compact Price card draws only NIFTY 50's own 15-minute candles (or says plainly that they are
         unavailable): no median line, badge or legend
  Parity with --compare <main preview>: Home's readings (badges, legends, PD % and changes) and
         Atlas's sector list and drift read the same on this branch and on main, over the same offline data copy;
         and time to a drawn Home and a drawn Atlas (median of 5 loads each) is within 10% + 50 ms of main's
It writes full-page screenshots, the expanded map, and a JSON receipt under runtime/performance/ui-refactor/
(git-ignored).

  .\\.venv\\Scripts\\python.exe -B scripts\\ui_refactor_browser_check.py --base http://127.0.0.1:<branch preview port> ^
      --compare http://127.0.0.1:<main preview port>
The live app (8766) and the Control Centre (8767) are refused. Exit 0 when every check passes, 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from urllib.parse import urlparse

VIEWPORTS = ((1440, 900), (1920, 1080), (390, 844))
THEMES = ("dark", "light")
TABS = ("rotation", "sectors", "stocks", "setup")
FAILS = []

# Elements whose type is recorded. "host" selectors are looked up inside Home's shadow root.
PAGE_TYPE = {
    "brand": ".tabbar .brand-n", "nav": ".tabbar .navl", "rail time": "#rail .ri-t", "rail chip": "#rail .rchip",
    "page heading": "#main h1",
}
HOME_TYPE = {
    "home heading": ".sector-title", "card title": ".card-title", "card badge": ".status-chip",
    "legend number": ".legend-item strong", "pd label": ".pd-label", "pd value": ".pd-value", "pd change": ".pd-delta",
    "axis number": "svg text.pulse-axis-number", "price tag": "svg text.price-tag", "sector row": ".sector-name",
}
ATLAS_TYPE = {
    "atlas heading": ".atlas .rhead h1", "atlas section": ".atlas .sh h2", "sector card": ".atlas .lr .nm",
    "drift": ".atlas .lr .dir b", "map label": ".atlas .field .lbl",
}

STYLE_JS = """([sel, inHost]) => {
  const root = inHost ? document.querySelector('.approved-pulse-host')?.shadowRoot : document;
  const el = root && root.querySelector(sel); if (!el) return null;
  const s = getComputedStyle(el);
  return {family: s.fontFamily, size: s.fontSize, weight: s.fontWeight, lineHeight: s.lineHeight,
          letterSpacing: s.letterSpacing, numeric: s.fontVariantNumeric, text: (el.textContent || '').trim().slice(0, 40)};
}"""


def check(ok, message):
    print(("PASS: " if ok else "FAIL: ") + message, flush=True)
    if not ok:
        FAILS.append(message)


def rendered_fonts(page, cdp, sel, in_host):
    """Chrome's own answer to which installed font drew the element's text (CSS.getPlatformFontsForNode)."""
    expr = ("(document.querySelector('.approved-pulse-host')?.shadowRoot || document)" if in_host else "document") \
        + f".querySelector({json.dumps(sel)})"
    try:
        obj = cdp.send("Runtime.evaluate", {"expression": expr})["result"]
        if "objectId" not in obj:
            return None
        cdp.send("DOM.getDocument", {"depth": -1, "pierce": True})
        node = cdp.send("DOM.requestNode", {"objectId": obj["objectId"]})["nodeId"]
        fonts = cdp.send("CSS.getPlatformFontsForNode", {"nodeId": node})["fonts"]
        return [{"font": f["familyName"], "glyphs": f["glyphCount"], "file": f.get("isCustomFont")} for f in fonts]
    except Exception as e:  # noqa: BLE001 - a missing node or a text-less element is reported, not fatal
        return f"unavailable: {e}"


def record_type(page, cdp, table, in_host):
    out = {}
    for name, sel in table.items():
        st = page.evaluate(STYLE_JS, [sel, in_host])
        if st is not None:
            st["renders"] = rendered_fonts(page, cdp, sel, in_host)
        out[name] = st
    return out


def check_note(page, tag, button_js, pop_js, label):
    """Open an (i) note by keyboard, check its formatting, close it with Esc, and check focus comes back."""
    page.evaluate(f"({button_js}).focus()")
    page.keyboard.press("Enter")
    page.wait_for_timeout(150)
    info = page.evaluate(f"""() => {{ const p = {pop_js}, b = {button_js};
      const open = !!p && p.matches(':popover-open'); const r = p && p.getBoundingClientRect();
      return {{open, expanded: b.getAttribute('aria-expanded'), rich: !!p && !!p.querySelector('h4, b, u, li'),
        inView: !!r && r.left >= 0 && r.top >= 0 && r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1}}; }}""")
    check(info["open"], f"{tag}: {label} opens from the keyboard")
    check(info["expanded"] == "true", f"{tag}: {label} button reports aria-expanded=true while open")
    check(info["rich"], f"{tag}: {label} uses headings, bold, underline or lists")
    check(info["inView"], f"{tag}: {label} stays inside the viewport")
    page.keyboard.press("Escape")
    page.wait_for_timeout(150)
    after = page.evaluate(f"""() => {{ let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
      return {{closed: !({pop_js}).matches(':popover-open'), focus: a === ({button_js})}}; }}""")
    check(after["closed"], f"{tag}: {label} closes on Esc")
    check(after["focus"], f"{tag}: focus returns to the {label} button after Esc")
    # the same note opened from a button scrolled to the bottom edge, then followed through a further scroll: still inside
    page.evaluate(f"() => {{ const b = {button_js}; b.scrollIntoView({{block: 'end'}}); b.focus({{preventScroll: true}}); }}")
    page.keyboard.press("Enter")
    page.wait_for_timeout(150)
    edge = page.evaluate(f"() => {{ const r = ({pop_js}).getBoundingClientRect(); return r.left >= 0 && r.top >= 0 && r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1; }}")
    check(edge, f"{tag}: {label} stays inside the viewport when opened from a button at the bottom edge")
    page.evaluate("() => window.scrollBy(0, 120)")
    page.wait_for_timeout(150)
    moved = page.evaluate(f"""() => {{ const p = {pop_js}, r = p.getBoundingClientRect();
      return !p.matches(':popover-open') || (r.left >= 0 && r.top >= 0 && r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1); }}""")
    check(moved, f"{tag}: {label} stays inside the viewport after the page scrolls while it is open")
    page.keyboard.press("Escape")
    page.wait_for_timeout(150)
    page.evaluate("() => window.scrollTo(0, 0)")


HOME_READY = "() => { const r = document.querySelector('.approved-pulse-host')?.shadowRoot; return !!(r && r.querySelector('#plotMomentum svg *') && r.querySelector('#sectorBody *')); }"
# Readings shown on both main and this branch. Main's PD levels were rows in a card; here they are the strip.
READINGS_JS = """() => { const r = document.querySelector('.approved-pulse-host').shadowRoot, t = id => r.getElementById(id)?.textContent.trim() ?? null;
  const ids = ['momBadge','lgRose','lgFell','lgAD','lgStreak','partBadge','lgAdded','lgReduced','lgOiUp','convBadge','lgOi','lgRvol','locBadge','sectorSummarySub'];
  const out = Object.fromEntries(ids.map(id => [id, t(id)]));
  const pct = [...r.querySelectorAll('.level-pct, .pd-value')].map(e => e.textContent.trim());
  const chg = [...r.querySelectorAll('.level-right .delta-pill, .pd-delta')].map(e => e.textContent.trim().replace(/^\\((.*)\\)$/, '$1'));
  out.pd = pct.map((p, i) => p + ' ' + chg[i]);
  out.sectors = [...r.querySelectorAll('.sector-name')].slice(0, 40).map(e => e.textContent.trim());
  return out; }"""
# What is selected on the Atlas map: the crumb names the sector; a pressed stock point and the stock panel name the stock.
ATLAS_SEL_JS = """() => ({crumb: document.querySelector('.atlas #crumb').innerText.trim(),
  stock: [...document.querySelectorAll(".atlas #field .pt[data-kind='stk'][aria-pressed='true']")].map(n => n.dataset.id).join(','),
  panel: !document.querySelector('.atlas #pickSec').hidden})"""
ATLAS_JS = "() => [...document.querySelectorAll('.atlas #ladder .lr')].map(r => (r.querySelector('.nm')?.textContent.trim() || '') + ' | ' + (r.querySelector('.dir b')?.textContent.trim() || ''))"


def timed_load(browser, url, ready, n=5):
    """Median milliseconds from navigation to the view being drawn, over n fresh loads (a cold first load is dropped)."""
    times = []
    for i in range(n + 1):
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.goto(url, wait_until="commit")
        page.wait_for_function(ready, timeout=60000)
        ms = page.evaluate("() => performance.now()")
        if i:
            times.append(ms)
        ctx.close()
    times.sort()
    return round(times[len(times) // 2], 1), [round(t, 1) for t in times]


OI_SUMMARY_JS = "() => document.querySelector('.approved-pulse-host')?.shadowRoot?.getElementById('sectorSummarySub')?.textContent.trim() ?? ''"


def settle_oi_summary(page, timeout_s=60):
    """Wait until the Home OI summary has finished loading: not empty, not a 'Waiting for ...' line, and the same text
    on three reads 400 ms apart. Returns the settled text (or the last text and False if it never settled)."""
    last, same, end = None, 0, time.monotonic() + timeout_s
    while time.monotonic() < end:
        txt = page.evaluate(OI_SUMMARY_JS)
        done = bool(txt) and not txt.startswith("Waiting")
        same = same + 1 if done and txt == last else (1 if done else 0)
        last = txt
        if same >= 3:
            return {"text": txt, "settled": True}
        page.wait_for_timeout(400)
    return {"text": last, "settled": False}


def parity(browser, base, main_url):
    """Numbers and timings on this branch against main, both previews reading the same offline data copy."""
    out = {}
    for name, url in (("branch", base), ("main", main_url)):
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.goto(url + "/#pulse", wait_until="domcontentloaded")
        page.wait_for_function(HOME_READY, timeout=60000)
        out.setdefault("oi_summary_settled", {})[name] = settle_oi_summary(page)
        home = page.evaluate(READINGS_JS)
        page.goto(url + "/#atlas", wait_until="domcontentloaded")
        page.locator(".atlas #ladder .lr").first.wait_for(timeout=60000)
        page.wait_for_timeout(600)
        out[name] = {"home": home, "atlas": page.evaluate(ATLAS_JS)}
        ctx.close()
        out[name]["home_ms"] = timed_load(browser, url + "/#pulse", HOME_READY)
        out[name]["atlas_ms"] = timed_load(browser, url + "/#atlas", "() => !!document.querySelector('.atlas #ladder .lr')")
    b, m = out["branch"], out["main"]
    for name, st in out["oi_summary_settled"].items():
        check(st["settled"], f"parity: the {name} OI summary finished loading before it was compared ({st['text']!r})")
    for key in m["home"]:
        check(b["home"][key] == m["home"][key], f"parity: Home {key} reads the same on main and the branch ({m['home'][key]!r} vs {b['home'][key]!r})")
    check(b["atlas"] == m["atlas"], f"parity: Atlas lists the same sectors with the same drift ({len(m['atlas'])} vs {len(b['atlas'])})")
    for view in ("home_ms", "atlas_ms"):
        bm, mm = b[view][0], m[view][0]
        check(bm <= mm * 1.10 + 50, f"parity: time to a drawn {view[:-3]} {bm} ms on the branch against {mm} ms on main (median of 5)")
    return out


def main():
    from playwright.sync_api import sync_playwright
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True, help="the offline preview, for example http://127.0.0.1:8890")
    ap.add_argument("--out", default="runtime/performance/ui-refactor")
    ap.add_argument("--channel", default="chrome")
    ap.add_argument("--compare", help="a main preview over the same offline data copy, for numeric and latency parity")
    args = ap.parse_args()
    if any(urlparse(u).port in (8766, 8767) for u in (args.base, args.compare) if u):
        raise SystemExit("Refused: 8766 is the live app and 8767 the Control Centre. Use an offline preview port.")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    receipt = {"base": args.base, "compare": args.compare, "runs": []}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=args.channel, headless=True)
        for (w, h) in VIEWPORTS:
            for theme in THEMES:
                tag = f"{w}x{h}-{theme}"
                ctx = browser.new_context(viewport={"width": w, "height": h})
                ctx.add_init_script(f"try{{localStorage.setItem('sp3.theme', JSON.stringify('{theme}'))}}catch(e){{}}")
                page = ctx.new_page()
                cdp = ctx.new_cdp_session(page)
                cdp.send("DOM.enable")
                cdp.send("CSS.enable")
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
                run = {"view": tag}

                # ---------------------------------------------------------------- Home
                page.goto(args.base + "/#pulse", wait_until="domcontentloaded")
                page.wait_for_function("() => document.querySelector('.approved-pulse-host')?.shadowRoot?.querySelector('#pdItems .pd-item')", timeout=60000)
                page.wait_for_timeout(600)
                home = page.evaluate("""() => { const r = document.querySelector('.approved-pulse-host').shadowRoot;
                  const cards = [...r.querySelectorAll('#syncStack > .vital-card, #syncStack .vital-card')];
                  const strip = r.querySelectorAll('.pd-strip'), head = r.querySelector('.vital-card .card-head');
                  return {cards: cards.map(c => [...c.classList].find(k => k.startsWith('band-'))),
                    strips: strip.length, items: r.querySelectorAll('#pdItems .pd-item').length,
                    stripH: strip[0]?.getBoundingClientRect().height, headH: head?.getBoundingClientRect().height,
                    itemText: [...r.querySelectorAll('#pdItems .pd-item')].map(i => i.innerText.replace(/\\s+/g, ' ')),
                    pricePlot: r.querySelector('#plotPrice')?.getBoundingClientRect().height,
                    decorative: r.querySelectorAll('.pd-strip svg, .pd-strip .level-track, .pd-strip .level-fill').length}; }""")
                run["home"] = home
                check(len(home["cards"]) == 4, f"{tag}: Home has four cards on the left ({home['cards']})")
                check(home["cards"][2:4] == ["band-price", "band-oirvol"], f"{tag}: third card is Price, fourth is OI . RVOL")
                check(home["strips"] == 1 and home["items"] == 4, f"{tag}: exactly one PD strip with four items")
                check(home["decorative"] == 0, f"{tag}: the PD strip has no bars or graphics")
                check(all("(" in t and "%" in t or "—" in t for t in home["itemText"]), f"{tag}: each PD item shows label, % and (change) {home['itemText']}")
                price = page.evaluate("""() => { const r = document.querySelector('.approved-pulse-host').shadowRoot, card = r.querySelector('.band-price');
                  return {candles: r.querySelectorAll('#plotPrice .idx-candle').length, unavailable: (r.querySelector('#plotPrice text')?.textContent || '').includes('candles unavailable'),
                    lines: r.querySelectorAll('#plotPrice polyline, #plotPrice polygon').length, legend: card.querySelectorAll('.card-legend, .status-chip').length,
                    sub: card.querySelector('.card-sub')?.textContent.trim()}; }""")
                run["price"] = price
                check(price["candles"] > 0 or price["unavailable"], f"{tag}: Price card draws NIFTY 50 candles, or says they are unavailable {price}")
                check(price["lines"] == 0 and price["legend"] == 0, f"{tag}: Price card has no median line, badge or legend {price}")
                run["home_type"] = record_type(page, cdp, HOME_TYPE, True)
                run["chrome_type"] = record_type(page, cdp, PAGE_TYPE, False)
                run["fonts_loaded"] = page.evaluate("""async () => { await document.fonts.ready;
                  return {mpDigits: document.fonts.check("12px 'MP Digits'", '0123456789'), rubik: document.fonts.check('12px Rubik', 'Ag'),
                    faces: [...document.fonts].map(f => f.family + ' ' + f.status)}; }""")
                host = "document.querySelector('.approved-pulse-host').shadowRoot"
                search_before = page.evaluate(f"() => {host}.querySelector('#sectorSearch').value")
                check_note(page, tag, f"{host}.querySelector('#pdInfoSlot .pulse-info-btn')", f"{host}.querySelector('#pd-strip-info')", "PD strip note")
                check(page.evaluate(f"() => {host}.querySelector('#sectorSearch').value") == search_before, f"{tag}: Esc on a note leaves Home's search as it was")
                check_note(page, tag, f"{host}.querySelector('#footInfoSlot .pulse-info-btn')", f"{host}.querySelector('#pulse-chart-help')", "chart help note")
                page.screenshot(path=str(out / f"home-{tag}.png"), full_page=True)

                # ---------------------------------------------------------------- Atlas
                page.goto(args.base + "/#atlas", wait_until="domcontentloaded")
                page.locator(".atlas #ladder .lr").first.wait_for(timeout=60000)
                page.wait_for_timeout(600)
                atlas = page.evaluate("""() => { const lad = document.querySelector('.atlas #ladder'), s = getComputedStyle(lad);
                  const f = document.querySelector('.atlas #fwrap').getBoundingClientRect(), a = document.querySelector('.atlas .stagep').getBoundingClientRect();
                  const rows = [...lad.querySelectorAll('.lr')], lr = lad.getBoundingClientRect();
                  return {rows: rows.length, overflowX: s.overflowX, overflowY: s.overflowY,
                    scrollV: lad.scrollHeight - lad.clientHeight, scrollH: lad.scrollWidth - lad.clientWidth,
                    allInside: rows.every(r => { const b = r.getBoundingClientRect(); return b.left >= lr.left - 1 && b.right <= lr.right + 1 && b.bottom <= lr.bottom + 1; }),
                    topDiff: Math.abs(f.top - a.top), bottomDiff: Math.abs(f.bottom - a.bottom), side: f.right <= a.left + 1,
                    pageOverflow: document.scrollingElement.scrollWidth - innerWidth}; }""")
                run["atlas"] = atlas
                published = page.evaluate("async () => (await (await fetch('/api/rotation/atlas')).json()).sectors?.length ?? null")
                check(published is None or atlas["rows"] == published, f"{tag}: Sectors by stage lists all {published} published sectors ({atlas['rows']})")
                check(atlas["scrollV"] <= 1 and atlas["scrollH"] <= 1 and atlas["overflowY"] == "visible", f"{tag}: Sectors by stage has no inner scroll (v {atlas['scrollV']}, h {atlas['scrollH']}, {atlas['overflowY']})")
                check(atlas["allInside"], f"{tag}: every sector card sits inside the panel")
                if w >= 1200:
                    check(atlas["side"] and atlas["topDiff"] <= 2 and atlas["bottomDiff"] <= 2, f"{tag}: map and Sectors by stage share top and bottom edges (top {atlas['topDiff']:.1f}px, bottom {atlas['bottomDiff']:.1f}px)")
                check(atlas["pageOverflow"] <= 1, f"{tag}: no horizontal page overflow ({atlas['pageOverflow']}px)")
                run["atlas_type"] = record_type(page, cdp, ATLAS_TYPE, False)
                page.screenshot(path=str(out / f"atlas-{tag}.png"), full_page=True)
                crumb = page.inner_text(".atlas #crumb")
                check_note(page, tag, "document.querySelector('.atlas #fInfo .pulse-info-btn')", "document.getElementById('atlas-map-info')", "map note")
                check(page.inner_text(".atlas #crumb") == crumb, f"{tag}: Esc on the map note does not leave the current view")
                # Esc on an open note inside a selected sector, then inside a selected stock: only the note closes
                page.focus(".atlas #field .pt[data-kind='sec']")
                page.keyboard.press("Enter")
                page.wait_for_timeout(300)
                stk = page.evaluate("() => !!document.querySelector(\".atlas #field .pt[data-kind='stk']\")")
                check(bool(page.inner_text(".atlas #crumb").strip()) and stk, f"{tag}: Enter on a sector opens its stocks")
                for level in ("sector", "stock"):
                    if level == "stock":
                        page.focus(".atlas #field .pt[data-kind='stk']")
                        page.keyboard.press("Enter")
                        page.wait_for_timeout(300)
                    picked = page.evaluate(ATLAS_SEL_JS)
                    check(level == "sector" or picked["stock"], f"{tag}: Enter on a stock selects it {picked}")
                    for label, btn, pop in (("map note", "#fInfo", "atlas-map-info"), ("Sectors by stage note", "#ladInfo", "atlas-ladder-info")):
                        check_note(page, tag, f"document.querySelector('.atlas {btn} .pulse-info-btn')", f"document.getElementById('{pop}')", f"{label} in a selected {level}")
                        now = page.evaluate(ATLAS_SEL_JS)
                        check(now == picked, f"{tag}: Esc on the {label} keeps the selected {level} ({picked} -> {now})")
                page.keyboard.press("Escape")       # with no note open, Esc still steps out: stock first, then sectors
                page.wait_for_timeout(300)
                out1 = page.evaluate(ATLAS_SEL_JS)
                check(not out1["stock"] and out1["crumb"] == picked["crumb"], f"{tag}: Esc with no note open clears the stock and keeps the sector {out1}")
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)
                check(page.inner_text(".atlas #crumb") == crumb, f"{tag}: a second Esc goes back to all sectors")
                # expand by keyboard, close by Esc; then by click, close by the Close button
                page.focus(".atlas #fExpand")
                page.keyboard.press("Enter")
                page.wait_for_timeout(300)
                dlg = page.evaluate("""() => { const d = document.getElementById('radarDlg'), r = d.getBoundingClientRect();
                  return {open: d.open, modal: d.matches(':modal'), w: r.width / innerWidth, h: r.height / innerHeight,
                    mapInside: d.contains(document.getElementById('field')), focus: document.activeElement?.id,
                    fieldH: document.getElementById('field').getBoundingClientRect().height}; }""")
                run["expanded"] = dlg
                check(dlg["open"] and dlg["modal"], f"{tag}: the expand button opens a modal dialog")
                check(0.85 <= dlg["w"] <= 0.95 and 0.85 <= dlg["h"] <= 0.95, f"{tag}: the dialog is about 90% of the viewport ({dlg['w']:.2f} x {dlg['h']:.2f})")
                check(dlg["mapInside"] and dlg["fieldH"] > 200, f"{tag}: the map is drawn inside the dialog")
                check(dlg["focus"] == "radarX", f"{tag}: focus moves to Close when the dialog opens")
                page.screenshot(path=str(out / f"atlas-expanded-{tag}.png"))
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)
                back = page.evaluate("() => ({open: document.getElementById('radarDlg').open, focus: document.activeElement?.id, home: !!document.querySelector('.atlas .rgrid #fwrap'), crumb: document.querySelector('.atlas #crumb').innerText})")
                check(not back["open"] and back["focus"] == "fExpand" and back["home"], f"{tag}: Esc closes the dialog, returns focus and puts the map back {back}")
                check(back["crumb"] == crumb, f"{tag}: Esc on the dialog does not also go back to sectors")
                page.click(".atlas #fExpand")
                page.click("#radarX")
                page.wait_for_timeout(200)
                check(not page.evaluate("document.getElementById('radarDlg').open"), f"{tag}: Close shuts the dialog")
                # E inside the expanded map goes to Evidence and shuts the dialog; R comes back to the map in place
                page.focus(".atlas #fExpand")
                page.keyboard.press("Enter")
                page.wait_for_timeout(300)
                page.keyboard.press("e")
                page.wait_for_timeout(400)
                evs = page.evaluate("() => ({open: document.getElementById('radarDlg').open, ev: !document.querySelector('.atlas #vEv').hidden, home: !!document.querySelector('.atlas .rgrid #fwrap')})")
                check(not evs["open"] and evs["ev"] and evs["home"], f"{tag}: E in the expanded map opens Evidence with the dialog shut and the map back in place {evs}")
                page.keyboard.press("r")
                page.wait_for_timeout(400)
                check(page.evaluate("() => !document.querySelector('.atlas #vRot').hidden"), f"{tag}: R returns to the map")

                # ---------------------------------------------------------------- other tabs: headings and numbers
                run["tabs"] = {}
                for t in TABS:
                    page.goto(args.base + "/#" + t, wait_until="domcontentloaded")
                    page.wait_for_timeout(2500)
                    run["tabs"][t] = record_type(page, cdp, {"heading": "#main h1", "number": "#main .num, #main td.r, #main .mono"}, False)
                    page.screenshot(path=str(out / f"{t}-{tag}.png"))
                check(not errors, f"{tag}: no console errors {errors[:3]}")
                run["errors"] = errors[:5]
                receipt["runs"].append(run)
                print(json.dumps({k: run[k] for k in ("view", "home", "atlas", "expanded")}), flush=True)
                ctx.close()
        if args.compare:
            receipt["parity"] = parity(browser, args.base, args.compare)
        browser.close()
    receipt["failures"] = FAILS
    (out / "receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(f"{'FAILED ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}; receipt in {out / 'receipt.json'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
