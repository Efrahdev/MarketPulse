"""Stock card: click to usable card, first and repeat opens, with where the time goes. Reads only.

Uses the installed Chrome through the existing Playwright in the dev environment (installs nothing). Run it against
ISOLATED offline instances on a copy of the data (CLAUDE.md, Relative Strength: isolated QA), never the live dashboard:
ports 8766 and 8767 are refused unless --allow-production-port is given.

  python -B scripts/stock_card_timing.py --base http://127.0.0.1:8768 --compare-base http://127.0.0.1:8769 --runs 15

--base is the candidate, --compare-base the baseline; both are opened in alternating pairs, on the same symbols, in the
same order. Start both instances fresh just before the run, so their reply caches are empty.

Per run, in a fresh browser context (an empty browser cache):
  first open    a stock not opened before on that instance in this run: TECHM first, then other watchlist stocks
  repeat open   the same stock again, in a new tab of the same context (the server's caches are now warm)
Entry points:
  link          the address every stock name on the dashboard opens in a new tab ('#stock?day=…&sym=…');
                the click is the new tab's navigation start
  rs-row        Relative Strength › Stocks ranked › the row's Stock card button (only where the build has it: the
                candidate), on stocks shown on its first page, TECHM first when shown; the click is timed in the tab
                clicked, the card in the new tab it opens
A stock opened by one entry point is not used again by the next, so every first open is a first open on both instances.
Milestones, measured the same way on any build (an init script in the page; nothing is sent anywhere):
  painted       the stock card (#stock-card) is on the page
  usable        painted, and the stock's /api/oic, /api/oic_daily, /api/daily and stock-intel replies have arrived and
                nothing on the card still reads "Loading"
  full          the card drawn again from the day's full metrics (when the day first came as today's overview)
Split of each stock read (Server-Timing): wait (lane or shared build), lock, sql (database), json, py (calculation),
and network (the rest of the request as the browser saw it). Render tail: from the last of the four replies to usable.
p50 and p95 per milestone with the sample count. A JSON receipt goes under runtime/performance/stock_card/ (git-ignored).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rs_check import candidate_commit, refuse_production  # noqa: E402

READS = ("oic", "oic_daily", "daily", "intel")

# Runs in every page of the context before its own scripts. Only a stock page ('#stock?…sym=…') is watched.
PROBE = r"""(() => {
  const q = new URLSearchParams((location.hash.split('?')[1] || ''));
  const raw = (q.get('sym') || '').trim().toUpperCase();
  if (!location.hash.startsWith('#stock') || !raw) return;
  const now = () => performance.timeOrigin + performance.now();
  const P = window.__cardProbe = {sym: raw, origin: performance.timeOrigin, painted: null, usable: null, full: null,
                                  overview: false, fullDay: null, res: []};
  const esc = (s) => encodeURIComponent(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const want = {oic: new RegExp(`/api/oic\\?sym=${esc(raw)}&`), oic_daily: new RegExp(`/api/oic_daily\\?sym=${esc(raw)}&`),
                daily: new RegExp(`/api/daily\\?sym=${esc(raw)}&`), intel: new RegExp(`/api/rotation/stock-intel/${esc(raw)}\\?`)};
  const READS = ['oic', 'oic_daily', 'daily', 'intel'];
  const got = {};
  new PerformanceObserver((list) => {
    for (const e of list.getEntries()) {
      const name = e.name.replace(location.origin, '');
      if (!name.startsWith('/api/')) continue;
      const r = {name, start: P.origin + e.startTime, first_byte: P.origin + e.responseStart, end: P.origin + e.responseEnd,
                 server: Object.fromEntries((e.serverTiming || []).map((t) => [t.name, t.duration]))};
      P.res.push(r);
      for (const [k, re] of Object.entries(want)) if (re.test(name) && !got[k]) got[k] = r;
      if (name.startsWith('/api/day?')) { if (/overview=1/.test(name)) P.overview = true; else if (!P.fullDay) P.fullDay = r.end; }
    }
  }).observe({type: 'resource', buffered: true});
  let firstCard = null;
  const tick = () => {
    const card = document.getElementById('stock-card');
    if (card) {
      if (P.painted == null) { P.painted = now(); firstCard = card; }
      const frame = card.closest('.sc2-frame') || card;
      if (P.usable == null && READS.every((k) => got[k]) && !frame.textContent.includes('Loading')) {
        P.usable = now(); P.reads = Object.fromEntries(READS.map((k) => [k, got[k]]));
      }
      if (P.usable != null && P.full == null && (!P.overview || (P.fullDay && card !== firstCard))) P.full = now();
    }
    if (P.usable == null || P.full == null) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
})();"""


def percentile(values, share):
    """Nearest rank, as scripts/perf_baseline.py."""
    values = sorted(values)
    if not values:
        return None
    return values[max(0, min(len(values) - 1, -int(-share * len(values) // 1) - 1))]


def get_json(url):
    with urllib.request.urlopen(url, timeout=60) as reply:
        return json.loads(reply.read())


def plan(base, first):
    """The day key the dashboard opens and the stocks to open: `first` (TECHM), then other watchlist stocks, one per run."""
    meta = get_json(base + "/api/meta")
    days = [d for d in meta["days"] if d.get("dataset") != "demo"] or meta["days"]
    day = f"{days[0]['dataset']}|{days[0]['date']}"
    stocks = [row["symbol"] for row in get_json(base + "/api/watchlist") if not row.get("benchmark") and row.get("resolved")]
    picks = [first] + [s for s in stocks if s != first]
    return day, picks


def sample(base, label, kind, entry, probe, click):
    """One open's milestones and split, in milliseconds from the click."""
    if not probe or probe.get("usable") is None:
        return {"base": label, "kind": kind, "entry": entry, "ok": False, "probe": probe}
    out = {"base": label, "kind": kind, "entry": entry, "ok": True, "sym": probe["sym"], "overview_first": probe["overview"]}
    for name in ("painted", "usable", "full"):
        out[name] = round(probe[name] - click, 1) if probe.get(name) else None
    reads = probe.get("reads") or {}
    out["first_read_start"] = round(min(r["start"] for r in reads.values()) - click, 1)
    out["render_tail"] = round(probe["usable"] - max(r["end"] for r in reads.values()), 1)
    for name, r in reads.items():
        server = r.get("server") or {}
        total = server.get("total")
        seen = r["end"] - r["start"]
        out[f"{name}.request"] = round(seen, 1)
        for stage in ("wait", "lock", "sql", "json", "py", "total"):
            if stage in server:
                out[f"{name}.{stage}"] = round(server[stage], 1)
        if total is not None:
            out[f"{name}.network"] = round(max(0.0, seen - total), 1)
    return out


def open_link(context, base, day, sym):
    page = context.new_page()
    page.goto(f"{base}/#stock?day={quote(day, safe='|')}&sym={quote(sym)}", wait_until="commit")
    return page, page.evaluate("performance.timeOrigin")


RS_LABEL = " stock card in a new tab"


def rs_page(context, base):
    """Relative Strength with Stocks ranked showing, or None where the build has no Stock card buttons."""
    page = context.new_page()
    page.goto(f"{base}/#rotation", wait_until="domcontentloaded")
    try:
        page.locator(".rsx-a-seg button", has_text="Stocks").first.click(timeout=30000)
        page.locator(f'button[aria-label$="{RS_LABEL}"]').first.wait_for(state="visible", timeout=20000)
    except Exception:  # noqa: BLE001 - a build without the buttons
        page.close()
        return None
    return page


def rs_symbols(context, base):
    """The stocks whose Stock card button shows on Stocks ranked as it first opens, in row order."""
    page = rs_page(context, base)
    if page is None:
        return []
    labels = page.locator(f'button[aria-label$="{RS_LABEL}"]').evaluate_all("bs => bs.map(b => b.getAttribute('aria-label'))")
    page.close()
    return [label[len("Open "):-len(RS_LABEL)] for label in labels]


def open_rs_row(context, base, sym):
    """Relative Strength › Stocks ranked › Stock card on the stock's row: (new tab, click time), or (None, None)."""
    page = rs_page(context, base)
    if page is None:
        return None, None
    button = page.get_by_role("button", name=f"Open {sym}{RS_LABEL}")
    try:
        button.wait_for(state="visible", timeout=20000)
    except Exception:  # noqa: BLE001 - the row is not on the first page shown
        page.close()
        return None, None
    with context.expect_page() as opened:
        click = page.evaluate("performance.timeOrigin + performance.now()")
        button.click()
    tab = opened.value
    page.close()
    return tab, click


def measure(context, base, label, kind, entry, day, sym, timeout):
    if entry == "link":
        page, click = open_link(context, base, day, sym)
    else:
        page, click = open_rs_row(context, base, sym)
        if page is None:
            return None
    try:
        page.wait_for_function("window.__cardProbe && window.__cardProbe.usable != null", timeout=timeout)
        page.wait_for_function("window.__cardProbe.full != null", timeout=timeout)
    except Exception:  # noqa: BLE001 - recorded as a failed sample, never dropped
        pass
    probe = page.evaluate("window.__cardProbe || null")
    probe_card = page.evaluate("window.mpCardTiming || null")  # the candidate's own record (built, each read), if any
    page.close()
    out = sample(base, label, kind, entry, probe, click)
    if probe_card:
        out["card_records"] = probe_card
    return out


def summarise(samples):
    groups = defaultdict(list)
    for s in samples:
        groups[(s["base"], s["entry"], s["kind"])].append(s)
    rows = []
    for (base, entry, kind), items in sorted(groups.items()):
        good = [s for s in items if s["ok"]]
        names = sorted({k for s in good for k, v in s.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
                       | {"painted", "usable", "full"})  # a milestone never reached still shows, with n=0
        row = {"base": base, "entry": entry, "kind": kind, "n": len(items), "failed": len(items) - len(good)}
        for name in names:
            values = [s[name] for s in good if s.get(name) is not None]
            row[name] = {"n": len(values), "p50": percentile(values, .5), "p95": percentile(values, .95)}
        rows.append(row)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True, help="the isolated candidate instance, e.g. http://127.0.0.1:8768")
    ap.add_argument("--compare-base", default="", help="the isolated baseline instance, e.g. http://127.0.0.1:8769")
    ap.add_argument("--allow-production-port", action="store_true")
    ap.add_argument("--runs", type=int, default=15, help="first opens per instance and entry point (one stock each)")
    ap.add_argument("--symbol", default="TECHM", help="the first stock opened")
    ap.add_argument("--entries", default="rs-row,link", help="rs-row first, so TECHM is a first open there")
    ap.add_argument("--timeout", type=int, default=90000, help="milliseconds to wait for a usable card")
    ap.add_argument("--out", default="runtime/performance/stock_card")
    ap.add_argument("--channel", default="chrome")
    args = ap.parse_args()
    bases = [("candidate", args.base.rstrip("/"))]
    if args.compare_base:
        bases.append(("baseline", args.compare_base.rstrip("/")))
    for _, base in bases:
        refuse_production(base, args.allow_production_port)
    from playwright.sync_api import sync_playwright

    day, picks = plan(bases[0][1], args.symbol.upper())
    entries = [e.strip() for e in args.entries.split(",") if e.strip()]
    receipt = {"bases": dict(bases), "candidate_commit": candidate_commit(), "day": day, "symbols": picks,
               "entries": entries, "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "samples": []}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=args.channel, headless=True)
        opened = set()  # a stock opened on either instance is no longer a first open for that pair
        for entry in entries:
            if entry == "rs-row":
                probe_context = browser.new_context(viewport={"width": 1440, "height": 900})
                shown = rs_symbols(probe_context, bases[0][1])
                probe_context.close()
                first = args.symbol.upper()
                pool = ([first] if first in shown else []) + [sym for sym in shown if sym != first]
                if not shown:
                    print("rs-row: the candidate shows no Stock card buttons on Stocks ranked; skipped")
            else:
                pool = picks
            symbols = [sym for sym in pool if sym not in opened][:args.runs]
            for run, sym in enumerate(symbols):
                opened.add(sym)
                order = bases if run % 2 == 0 else bases[::-1]  # alternate which instance goes first
                for label, base in order:
                    context = browser.new_context(viewport={"width": 1440, "height": 900})
                    context.add_init_script(PROBE)
                    for kind in ("first", "repeat"):
                        s = measure(context, base, label, kind, entry, day, sym, args.timeout)
                        if s is None:
                            print(f"{label} {entry}: no Stock card button for {sym} on this build; skipped")
                            break
                        receipt["samples"].append(s)
                        print(f"{label:9} {entry:6} {kind:6} {sym:12} usable "
                              f"{s.get('usable', 'failed')} ms  painted {s.get('painted')}  full {s.get('full')}")
                    context.close()
        browser.close()
    receipt["summary"] = summarise(receipt["samples"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"stock_card_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print("\nclick to usable, ms (p50 / p95, n):")
    for row in receipt["summary"]:
        cells = [f"{name} {row[name]['p50']}/{row[name]['p95']} n={row[name]['n']}"
                 for name in ("painted", "usable", "full", "first_read_start", "render_tail") if name in row]
        print(f"  {row['base']:9} {row['entry']:6} {row['kind']:6} samples {row['n']} failed {row['failed']}: " + "; ".join(cells))
        for read in READS:
            stages = [f"{stage} {row[f'{read}.{stage}']['p50']}/{row[f'{read}.{stage}']['p95']}"
                      for stage in ("request", "wait", "sql", "py", "json", "network") if f"{read}.{stage}" in row]
            if stages:
                print(f"      {read:9} " + "; ".join(stages))
    print(f"\nreceipt: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
