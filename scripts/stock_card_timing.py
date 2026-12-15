"""Stock card: click to usable card, first and repeat opens, with where the time goes. Reads only.

Uses the installed Chrome through the existing Playwright in the dev environment (installs nothing). Run it against
ISOLATED offline instances on a copy of the data (CLAUDE.md, Relative Strength: isolated QA), never the live dashboard:
ports 8766 and 8767 are refused unless --allow-production-port is given.

  python -B scripts/stock_card_timing.py --base http://127.0.0.1:8768 --compare-base http://127.0.0.1:8769 --runs 15

--base is the candidate, --compare-base the baseline; both are opened in alternating pairs, on the same symbols, in the
same order. Start both instances fresh just before the run, so their reply caches are empty.

The repeat experiment (one stored day, chosen stocks, several repeats, a third arm that holds the stock's three reads
until the first paint on the candidate's server, the order before PR #49), one instance running at a time:

  python -B scripts/stock_card_timing.py --base http://127.0.0.1:8768 --day 2026-12-14 --entries link \
      --symbols HDFCBANK,TECHM,... --repeats 5 --defer-early
  (stop it, start the baseline alone on the same copy, then the same with --base http://127.0.0.1:8769
   --label baseline and no --defer-early)

Waits poll the page's own probe through page.evaluate, never page.wait_for_function, which needs eval and is refused
by the dashboard's Content-Security-Policy (left as it is). After each open the script reads the server's own record
of it (GET /api/perf: each reply's cache note and stages, and background waits), unless --no-server-log.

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
  headers       the last response headers of the stock's /api/oic, /api/oic_daily, /api/daily and stock-intel replies
                (the measure used in the Windows check; not usable by itself)
  usable        painted, those four replies have arrived and none of the stock's own placeholders is left (the three
                tiles' "Loading…" and "Loading the last 20 sessions…"). The Rotation group header is not counted: it
                follows the rotation workspace (its "Loading published group reading" is timed apart, as group)
  full          the card drawn again from the day's full metrics (when the day first came as today's overview)
  group         the Rotation group header shows its published reading
Before the paint: the page's own files loaded (HTML, styles, modules) up to /api/meta; /api/meta and the day asked,
held and answered, with the day's server stages (day store, sql, py) and size.
Split of each stock read: issued (when the page asked, from the click), queued (held in the browser before it was
sent: at most six connections per host), then Server-Timing wait (lane or shared build), lock, sql (database), json,
py (calculation), and network (the rest of the request as the browser saw it). Render tail: from the last of the four
replies to usable.
p50 and p95 per milestone with the sample count, then the slowest opens with the read that came
last and its split. A JSON receipt goes under runtime/performance/stock_card/ (git-ignored).
An open that fails (an exception, or no usable card within --timeout) is kept with its reason, the page's state (which
reads arrived, which placeholders were left), page errors and /api replies of 400 or more; any failure exits with 1.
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
  const P = window.__cardProbe = {sym: raw, origin: performance.timeOrigin, painted: null, usable: null, full: null, group: null,
                                  overview: false, fullDay: null, res: [], errors: []};
  const note = (kind, text) => { if (P.errors.length < 20) P.errors.push({kind, at: now(), text: String(text).slice(0, 300)}); };
  window.addEventListener('error', (e) => note('error', e.message || e.type));
  window.addEventListener('unhandledrejection', (e) => note('rejection', (e.reason && (e.reason.message || e.reason)) || 'rejected'));
  const esc = (s) => encodeURIComponent(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const want = {oic: new RegExp(`/api/oic\\?sym=${esc(raw)}&`), oic_daily: new RegExp(`/api/oic_daily\\?sym=${esc(raw)}&`),
                daily: new RegExp(`/api/daily\\?sym=${esc(raw)}&`), intel: new RegExp(`/api/rotation/stock-intel/${esc(raw)}\\?`)};
  const READS = ['oic', 'oic_daily', 'daily', 'intel'];
  const got = {};
  P.assets = [];
  if (window.__deferEarly === true) {
    // Experiment arm only (--defer-early): the stock's own three reads leave the page after the first paint, as
    // before PR #49, while the server is the candidate's. Nothing in the app changes; fetch is wrapped in this page.
    const real = window.fetch.bind(window), held = /^\/api\/(oic|oic_daily|daily)\?/;
    let release = null;
    const painted = new Promise((r) => { release = r; });
    P.release = release;
    P.deferred = 0;
    window.fetch = (input, init) => {
      const path = String(typeof input === 'string' ? input : input.url).replace(location.origin, '');
      if (P.painted == null && held.test(path)) { P.deferred += 1; return painted.then(() => real(input, init)); }
      return real(input, init);
    };
  }
  new PerformanceObserver((list) => {
    for (const e of list.getEntries()) {
      const name = e.name.replace(location.origin, '');
      if (!name.startsWith('/api/')) {
        if (P.assets.length < 200) P.assets.push({name, start: P.origin + e.startTime, end: P.origin + e.responseEnd});
        continue;
      }
      const r = {name, start: P.origin + e.startTime, request_start: e.requestStart ? P.origin + e.requestStart : null,
                 first_byte: P.origin + e.responseStart, end: P.origin + e.responseEnd, status: e.responseStatus || null,
                 size: e.encodedBodySize || null,
                 server: Object.fromEntries((e.serverTiming || []).map((t) => [t.name, t.duration]))};
      P.res.push(r);
      if (r.status >= 400) note('http', `${r.status} ${name}`);
      for (const [k, re] of Object.entries(want)) if (re.test(name) && !got[k]) got[k] = r;
      if (name.startsWith('/api/day?')) { if (/overview=1/.test(name)) P.overview = true; else if (!P.fullDay) P.fullDay = r.end; }
    }
  }).observe({type: 'resource', buffered: true});
  // Only the stock's own placeholders count: the Rotation group header has its own 'Loading published group reading',
  // which follows the rotation workspace, not the four stock reads (it is timed apart, as group).
  const PLACEHOLDERS = [['.sc2-intel-body', 'Loading…'], ['.si-h .bx-hs', 'Loading…']];
  const SESSIONS = 'Loading the last 20 sessions…', GROUP = 'Loading published group reading';
  const waitingOn = (frame) => {
    const left = [];
    for (const [sel, text] of PLACEHOLDERS) for (const el of frame.querySelectorAll(sel)) if (el.textContent.trim() === text) left.push(sel);
    if (frame.textContent.includes(SESSIONS)) left.push('20 sessions');
    return left;
  };
  const frameOf = (card) => card.closest('.sc2-frame') || card;
  window.__cardProbeState = () => {
    const card = document.getElementById('stock-card');
    return {card: !!card, reads: READS.filter((k) => got[k]), missing: READS.filter((k) => !got[k]),
            waiting_on: card ? waitingOn(frameOf(card)) : null, overview: P.overview, full_day: !!P.fullDay,
            api: P.res.length, errors: P.errors};
  };
  let firstCard = null;
  const tick = () => {
    const card = document.getElementById('stock-card');
    if (card) {
      if (P.painted == null) { P.painted = now(); firstCard = card; if (P.release) P.release(); }
      const frame = frameOf(card);
      if (P.usable == null && READS.every((k) => got[k]) && !waitingOn(frame).length) {
        P.usable = now(); P.reads = Object.fromEntries(READS.map((k) => [k, got[k]]));
      }
      if (P.group == null && !frame.textContent.includes(GROUP)) P.group = now();
      if (P.usable != null && P.full == null && (!P.overview || (P.fullDay && card !== firstCard))) P.full = now();
    }
    if (P.usable == null || P.full == null || P.group == null) requestAnimationFrame(tick);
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


def plan(base, first, day=None, symbols=None):
    """The day key the dashboard opens and the stocks to open. Day: --day when given (a stored session, e.g. the
    archive's 2026-12-14), else the newest real day. Stocks: --symbols when given, else `first` (TECHM), then the
    other watchlist stocks, one per run."""
    meta = get_json(base + "/api/meta")
    days = [d for d in meta["days"] if d.get("dataset") != "demo"] or meta["days"]
    if day:
        match = [d for d in days if day in (d["date"], f"{d['dataset']}|{d['date']}")]
        if not match:
            raise SystemExit(f"--day {day} is not a stored day on {base}; newest: "
                             + ", ".join(d["date"] for d in days[:5]))
        days = match
    key = f"{days[0]['dataset']}|{days[0]['date']}"
    if symbols:
        return key, symbols
    stocks = [row["symbol"] for row in get_json(base + "/api/watchlist") if not row.get("benchmark") and row.get("resolved")]
    return key, [first] + [s for s in stocks if s != first]


def server_view(base, click_ms):
    """What the server itself recorded during one open (GET /api/perf, read-only, asked after the tab closed): each
    /api reply with its cache note (hit, built, shared, disk), the shared stock build's note and its stages, and the
    background waits (admission) in the same window. Missing on a build without these notes."""
    since = max(1.0, time.time() - click_ms / 1000 + 1)
    out = {}
    for kind in ("request", "admission"):
        try:
            items = get_json(f"{base}/api/perf?raw={kind}&since={since:.1f}&limit=500")["items"]
        except Exception as exc:  # noqa: BLE001 - an older build or a busy server: say so, keep the sample
            out[kind] = {"error": said(exc)}
            continue
        items = [i for i in items if i["t"] >= click_ms / 1000 - 0.2]
        if kind == "request":
            out[kind] = [{"n": i["n"], "ms": i["ms"], **{k: v for k, v in (i.get("x") or {}).items() if k in
                          ("cache", "stock_data", "reply", "status", "bytes")},
                          "st": {k: v for k, v in (i.get("st") or {}).items() if v >= 1}}
                         for i in items if i["n"].startswith("/api/") and not i["n"].startswith("/api/perf")]
        else:
            totals = defaultdict(lambda: [0, 0.0])
            for i in items:
                totals[i["n"]][0] += 1
                totals[i["n"]][1] += i["ms"]
            out[kind] = {name: {"n": n, "ms": round(ms, 1)} for name, (n, ms) in totals.items()}
    return out


def sample(base, label, kind, entry, probe, click, reason=None, state=None):
    """One open's milestones and split, in milliseconds from the click. A failed open keeps why it failed."""
    if not probe or probe.get("usable") is None:
        why = reason or ("no probe on the page" if not probe else "usable not reached")
        out = {"base": label, "kind": kind, "entry": entry, "ok": False, "reason": why,
               "sym": (probe or {}).get("sym"), "state": state}
        if probe:
            for name in ("painted", "group"):
                out[name] = round(probe[name] - click, 1) if probe.get(name) else None
        return out
    out = {"base": label, "kind": kind, "entry": entry, "ok": True, "sym": probe["sym"], "overview_first": probe["overview"]}
    for name in ("painted", "usable", "full", "group"):
        out[name] = round(probe[name] - click, 1) if probe.get(name) else None
    reads = probe.get("reads") or {}
    out["first_read_start"] = round(min(r["start"] for r in reads.values()) - click, 1)
    # the measure Dot used on Windows: the last of the four replies' response headers, from the click
    last = max(reads, key=lambda k: reads[k]["first_byte"])
    out["headers"] = round(reads[last]["first_byte"] - click, 1)
    out["last_read"] = last
    out["render_tail"] = round(probe["usable"] - max(r["end"] for r in reads.values()), 1)
    for name, r in reads.items():
        server = r.get("server") or {}
        total = server.get("total")
        seen = r["end"] - r["start"]
        out[f"{name}.issued"] = round(r["start"] - click, 1)  # when the page asked, from the click
        if r.get("request_start"):
            out[f"{name}.queued"] = round(r["request_start"] - r["start"], 1)  # held in the browser (connection limit)
        out[f"{name}.request"] = round(seen, 1)
        for stage in ("wait", "lock", "sql", "json", "py", "total"):
            if stage in server:
                out[f"{name}.{stage}"] = round(server[stage], 1)
        if total is not None:
            out[f"{name}.network"] = round(max(0.0, seen - total), 1)
    # the two reads the first paint waits for: /api/meta, then the day (today's overview first, where it applies)
    for label_, test in (("meta", lambda n: n.startswith("/api/meta")), ("day", lambda n: n.startswith("/api/day?"))):
        r = next((r for r in probe.get("res") or [] if test(r["name"])), None)
        if r:
            out[f"boot.{label_}.issued"] = round(r["start"] - click, 1)
            if r.get("request_start"):
                out[f"boot.{label_}.queued"] = round(r["request_start"] - r["start"], 1)
            out[f"boot.{label_}.request"] = round(r["end"] - r["start"], 1)
            for stage in ("wait", "day store", "sql", "py", "json", "total"):
                if stage in (r.get("server") or {}):
                    out[f"boot.{label_}.{stage.replace(' ', '_')}"] = round(r["server"][stage], 1)
            if r.get("size"):
                out[f"boot.{label_}.kb"] = round(r["size"] / 1024, 1)
    meta = next((r for r in probe.get("res") or [] if r["name"].startswith("/api/meta")), None)
    before = [a for a in probe.get("assets") or [] if meta is None or a["start"] <= meta["start"]]
    if before:
        # the page itself (HTML, styles, the dashboard's modules) up to the moment it asked for /api/meta
        out["boot.page.files"] = len(before)
        out["boot.page.loaded"] = round(max(a["end"] for a in before) - click, 1)
    if probe.get("deferred") is not None:
        out["deferred_reads"] = probe["deferred"]
    if probe.get("errors"):
        out["errors"] = probe["errors"]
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


class WaitTimeout(Exception):
    """A milestone the page did not reach in time (a real timeout, not an error)."""


def said(exc):
    """An exception as its type and the first line of its message, kept on the sample."""
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text.splitlines()[0][:300]}" if text else type(exc).__name__


def wait_until(page, expression, timeout_ms, every_ms=50):
    """Poll `expression` with page.evaluate until it is true.

    Not page.wait_for_function: that compiles its predicate inside the page, which the dashboard's
    Content-Security-Policy (no 'unsafe-eval') refuses with an EvalError, and the CSP stays as it is. page.evaluate runs
    through the browser's debugging protocol and needs no eval. The milestones' times come from the page probe itself
    (performance.now() at the frame), so the poll interval does not change them."""
    deadline = time.monotonic() + timeout_ms / 1000
    while True:
        if page.evaluate(expression):
            return
        if time.monotonic() >= deadline:
            raise WaitTimeout(expression)
        page.wait_for_timeout(every_ms)


def measure(context, base, label, kind, entry, day, sym, timeout, server_log=False):
    """One open. Never raises: an exception or a timeout becomes a failed sample with its reason and the page's state."""
    seen = []  # page errors, console errors and failed /api replies, as the browser reported them
    page = click = None
    hook = lambda opened: watch(opened, seen)  # noqa: E731 - every page this open makes, from its first request
    context.on("page", hook)
    try:
        if entry == "link":
            page, click = open_link(context, base, day, sym)
        else:
            page, click = open_rs_row(context, base, sym)
            if page is None:
                return None
        reason = full_error = None
        try:
            wait_until(page, "!!(window.__cardProbe && window.__cardProbe.usable != null)", timeout)
        except WaitTimeout:
            reason = f"usable not reached in {timeout} ms"
        except Exception as exc:  # noqa: BLE001 - kept as a failed sample with its real exception, never dropped
            reason = said(exc)
        if reason is None:
            try:
                wait_until(page, "!!(window.__cardProbe && window.__cardProbe.full != null)", timeout)
            except WaitTimeout:
                pass  # usable stands; full is reported as not reached (None)
            except Exception as exc:  # noqa: BLE001
                full_error = said(exc)
        probe = page.evaluate("window.__cardProbe || null")
        state = page.evaluate("window.__cardProbeState ? window.__cardProbeState() : null") if reason else None
        records = page.evaluate("window.mpCardTiming || null")  # the candidate's own record (built, each read), if any
        out = sample(base, label, kind, entry, probe, click, reason, state)
        if full_error:
            out["full_error"] = full_error
    except Exception as exc:  # noqa: BLE001 - the open itself failed: report it rather than an empty result
        out = {"base": label, "kind": kind, "entry": entry, "ok": False, "sym": sym,
               "reason": said(exc)}
        records = None
    finally:
        context.remove_listener("page", hook)
        if page is not None:
            try:
                page.close()
            except Exception:  # noqa: BLE001 - the page is already gone
                pass
    out["sym"] = out.get("sym") or sym
    if server_log and click is not None:
        out["server"] = server_view(base, click)
    if seen:
        out["browser"] = seen[:20]
    if records:
        out["card_records"] = records
    return out


def watch(page, seen):
    """Page errors, console errors and /api replies of 400 or more, kept on the sample."""
    page.on("pageerror", lambda exc: seen.append(f"pageerror: {str(exc)[:300]}"))
    page.on("console", lambda msg: msg.type == "error" and seen.append(f"console: {msg.text[:300]}"))
    page.on("response", lambda r: r.status >= 400 and "/api/" in r.url and seen.append(f"http {r.status}: {r.url[:200]}"))
    page.on("requestfailed", lambda r: "/api/" in r.url and seen.append(f"failed: {r.url[:200]} {r.failure or ''}"))


MILESTONES = ("painted", "headers", "usable", "full", "group")
STAGES = ("issued", "queued", "request", "wait", "sql", "py", "json", "network")
BOOT = ("boot.page.loaded", "boot.meta.issued", "boot.meta.request", "boot.day.issued", "boot.day.request",
        "boot.day.day_store", "boot.day.sql", "boot.day.py", "boot.day.kb")


def slowest(samples, count=5):
    """The slowest usable opens per instance, entry and kind: which read came last and where its time went."""
    groups = defaultdict(list)
    for s in samples:
        if s["ok"]:
            groups[(s["base"], s["entry"], s["kind"])].append(s)
    rows = []
    for key, items in sorted(groups.items()):
        for s in sorted(items, key=lambda x: -x["usable"])[:count]:
            last = s["last_read"]
            rows.append({"base": key[0], "entry": key[1], "kind": key[2], "sym": s["sym"], "usable": s["usable"],
                         "headers": s["headers"], "painted": s.get("painted"), "render_tail": s["render_tail"],
                         "last_read": last, **{f"last.{st}": s.get(f"{last}.{st}") for st in STAGES},
                         **{k: v for k, v in s.items() if k.startswith("boot.")}})
    return rows


def summarise(samples):
    groups = defaultdict(list)
    for s in samples:
        groups[(s["base"], s["entry"], s["kind"])].append(s)
    rows = []
    for (base, entry, kind), items in sorted(groups.items()):
        good = [s for s in items if s["ok"]]
        names = sorted({k for s in good for k, v in s.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
                       | set(MILESTONES))  # a milestone never reached still shows, with n=0
        row = {"base": base, "entry": entry, "kind": kind, "n": len(items), "failed": len(items) - len(good)}
        for name in names:
            values = [s[name] for s in good if s.get(name) is not None]
            row[name] = {"n": len(values), "p50": percentile(values, .5), "p95": percentile(values, .95)}
        rows.append(row)
    return rows


def report(receipt):
    """The summary, the slowest opens and every failed open with its reason, on the console."""
    failed = [x for x in receipt["samples"] if not x["ok"]]
    print("\nfrom the click, ms (p50 / p95, n):")
    for row in receipt["summary"]:
        cells = [f"{name} {row[name]['p50']}/{row[name]['p95']} n={row[name]['n']}"
                 for name in MILESTONES + ("first_read_start", "render_tail") if name in row]
        print(f"  {row['base']:18} {row['entry']:6} {row['kind']:6} samples {row['n']} failed {row['failed']}: " + "; ".join(cells))
        for read in READS:
            stages = [f"{stage} {row[f'{read}.{stage}']['p50']}/{row[f'{read}.{stage}']['p95']}"
                      for stage in STAGES if f"{read}.{stage}" in row]
            if stages:
                print(f"      {read:9} " + "; ".join(stages))
        boot = [f"{name[5:]} {row[name]['p50']}/{row[name]['p95']}" for name in BOOT if name in row and row[name]["n"]]
        if boot:
            print("      before the paint: " + "; ".join(boot))
    print("\nslowest usable opens (the read that came last, and its split):")
    for row in receipt["slowest"]:
        split = "; ".join(f"{st} {row[f'last.{st}']}" for st in STAGES if row.get(f"last.{st}") is not None)
        print(f"  {row['base']:9} {row['entry']:6} {row['kind']:6} {row['sym']:12} usable {row['usable']} headers {row['headers']} "
              f"painted {row['painted']} tail {row['render_tail']} | last {row['last_read']}: {split}")
        boot = "; ".join(f"{k[5:]} {v}" for k, v in row.items() if k.startswith("boot.") and v is not None)
        if boot:
            print(f"      before the paint: {boot}")
    if failed:
        print(f"\n{len(failed)} open(s) failed:")
        for x in failed:
            state = x.get("state") or {}
            detail = (f" | card {state.get('card')}, missing {state.get('missing')}, waiting on {state.get('waiting_on')}"
                      if state else "")
            print(f"  {x['base']:9} {x['entry']:6} {x['kind']:6} {x.get('sym') or '':12} {x['reason']}{detail}")
            for line in (x.get("browser") or [])[:5] + [f"{e['kind']}: {e['text']}" for e in state.get("errors") or []][:5]:
                print(f"      {line}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True, help="the isolated candidate instance, e.g. http://127.0.0.1:8768")
    ap.add_argument("--compare-base", default="", help="the isolated baseline instance, e.g. http://127.0.0.1:8769")
    ap.add_argument("--label", default="candidate", help="the name of --base in the results (baseline, when it is)")
    ap.add_argument("--allow-production-port", action="store_true")
    ap.add_argument("--runs", type=int, default=15, help="stocks per entry point (one first open each)")
    ap.add_argument("--symbol", default="TECHM", help="the first stock opened")
    ap.add_argument("--symbols", default="", help="exactly these stocks, in this order (overrides --symbol)")
    ap.add_argument("--day", default="", help="the stored day to open, e.g. 2026-12-14 (default: the newest)")
    ap.add_argument("--repeats", type=int, default=1, help="repeat opens after each first open, same browser context")
    ap.add_argument("--defer-early", action="store_true",
                    help="add the arm candidate-deferred: the candidate server, with the stock's three reads held in "
                         "the page until the first paint (the order before PR #49); right after the candidate's opens")
    ap.add_argument("--no-server-log", action="store_true", help="skip reading /api/perf after each open")
    ap.add_argument("--entries", default="rs-row,link", help="rs-row first, so TECHM is a first open there")
    ap.add_argument("--timeout", type=int, default=90000, help="milliseconds to wait for a usable card")
    ap.add_argument("--out", default="runtime/performance/stock_card")
    ap.add_argument("--channel", default="chrome")
    args = ap.parse_args()
    candidate = [(args.label, args.base.rstrip("/"), False)]
    if args.defer_early:
        candidate.append((f"{args.label}-deferred", args.base.rstrip("/"), True))
    units = [candidate]  # the deferred arm always follows the candidate's own opens, so its server is as warm
    if args.compare_base:
        units.append([("baseline", args.compare_base.rstrip("/"), False)])
    for unit in units:
        for _, base, _ in unit:
            refuse_production(base, args.allow_production_port)
    from playwright.sync_api import sync_playwright

    symbols = [x.strip().upper() for x in args.symbols.split(",") if x.strip()]
    day, picks = plan(args.base.rstrip("/"), args.symbol.upper(), args.day, symbols)
    entries = [e.strip() for e in args.entries.split(",") if e.strip()]
    receipt = {"bases": {label: base for unit in units for label, base, _ in unit}, "candidate_commit": candidate_commit(),
               "day": day, "symbols": picks, "entries": entries, "repeats": args.repeats, "defer_early": args.defer_early,
               "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "samples": []}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=args.channel, headless=True)
        opened = set()  # a stock opened on either instance is no longer a first open for that pair
        for entry in entries:
            if entry == "rs-row":
                probe_context = browser.new_context(viewport={"width": 1440, "height": 900})
                shown = rs_symbols(probe_context, args.base.rstrip("/"))
                probe_context.close()
                first = args.symbol.upper()
                pool = ([first] if first in shown else []) + [sym for sym in shown if sym != first]
                if symbols:
                    pool = [sym for sym in symbols if sym in shown]
                if not shown:
                    print("rs-row: the candidate shows no Stock card buttons on Stocks ranked; skipped")
            else:
                pool = picks
            chosen = [sym for sym in pool if sym not in opened][:args.runs]
            for run, sym in enumerate(chosen):
                opened.add(sym)
                order = [arm for unit in (units if run % 2 == 0 else units[::-1]) for arm in unit]  # alternate
                for label, base, defer in order:
                    context = browser.new_context(viewport={"width": 1440, "height": 900})
                    if defer:
                        context.add_init_script("window.__deferEarly = true;")
                    context.add_init_script(PROBE)
                    # the deferred arm's server already served this stock: its first open is a warm-up, not a first
                    kinds = ["warmup" if defer else "first"] + ["repeat"] * args.repeats
                    for kind in kinds:
                        s = measure(context, base, label, kind, entry, day, sym, args.timeout,
                                    server_log=not args.no_server_log)
                        if s is None:
                            print(f"{label} {entry}: no Stock card button for {sym} on this build; skipped")
                            break
                        receipt["samples"].append(s)
                        shown = (f"usable {s['usable']} ms  headers {s['headers']}  painted {s.get('painted')}  "
                                 f"meta asked {s.get('boot.meta.issued')}  day {s.get('boot.day.request')}  "
                                 f"last {s['last_read']}") if s["ok"] else f"FAILED: {s['reason']}"
                        print(f"{label:18} {entry:6} {kind:6} {sym:12} {shown}")
                    context.close()
        browser.close()
    receipt["summary"] = summarise(receipt["samples"])
    receipt["slowest"] = slowest(receipt["samples"])
    failed = [x for x in receipt["samples"] if not x["ok"]]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"stock_card_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    report(receipt)
    print(f"\nreceipt: {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
