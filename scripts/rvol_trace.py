"""Trace Home OI & RVOL from the stored minutes to the dashboard payload (read-only).

Two modes, both read-only:

  python scripts/rvol_trace.py --base http://127.0.0.1:8766 [--date YYYY-MM-DD]
      GET /api/day (the full day, as the Home tab loads it) and print, for every scan of the day, how many F&O
      stocks have an RVOL and an OI %, and the market medians the OI & RVOL card draws (rvol_med, oi_med).
      Nothing is written; the app's database is not opened.

  python scripts/rvol_trace.py --backup [--db PATH] [--date YYYY-MM-DD]
      Read the newest verified nightly backup (storage/research.py, never the live file) and print, for every
      15-minute bucket of the day, how many stocks have it whole, short (fewer than 15 minutes), with a volume the
      feed could not count, or missing, and the sources of its minutes. Then the RVOL count per scan as the app
      computes it (market_view.fill_stock) beside the scans whose buckets are all whole from 09:15: there the
      legacy value is kept unchanged; any other scan with RVOL got a coverage-matched value after a gap
      (market_view.rvol_recovered, 15 Dec 2026).

The first mode answers "what does the page get"; the second answers "why".
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from pathlib import Path
import sys
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _get(base, path):
    with urlopen(Request(base.rstrip("/") + path, headers={"Accept": "application/json"}), timeout=120) as reply:
        return json.load(reply), reply.headers.get("Server-Timing")


def live(base, day):
    meta, _ = _get(base, "/api/meta")
    day = day or meta["today_ist"]
    payload, timing = _get(base, f"/api/day?dataset=live&date={day}")
    print(f"/api/day {day}: {len(payload.get('scans', []))} scans, Server-Timing {timing}")
    series = payload.get("groups", {}).get("market", {}).get("fo", {}).get("series", [])
    stocks = [s for s in payload.get("stocks", []) if s.get("klass") == "stock"]
    print("scan   time   forming  stocks  with RVOL  with OI %  rvol_med  oi_med")
    for t, scan in enumerate(payload.get("scans", [])):
        here = [s for s in stocks if s["pres"][t]]
        rv = sum(s["m"].get("rvol_pct", [None] * (t + 1))[t] is not None for s in here)
        oi = sum(s["m"].get("oi_pct", [None] * (t + 1))[t] is not None for s in here)
        g = series[t] if t < len(series) else {}
        print(f"{t:4d}   {scan.get('time', '?'):5s}  {str(scan.get('forming', False)):7s}  {len(here):6d}  {rv:9d}  {oi:9d}"
              f"  {g.get('rvol_med')!s:>8}  {g.get('oi_med')!s:>6}")


def backup(db_path, day):
    from market_pulse.connectors.kite import history
    from market_pulse.storage import research
    from market_pulse.web import market_view

    db = research.connect(db_path)
    try:
        if day is None:
            day = db.execute("""SELECT max(bar_start)::DATE FROM market.bars_1m WHERE closed""").fetchone()[0]
        day = date.fromisoformat(str(day))
        ids = [r[0] for r in db.execute("""
            SELECT DISTINCT instrument_id FROM market.bars_1m
            WHERE bar_start >= ? AND bar_start < ? AND instrument_id LIKE 'NSE:%' AND instrument_id NOT LIKE 'NSE:NIFTY%'
            ORDER BY 1""", [history.session_time(day, history.OPEN), history.session_time(day + timedelta(days=1), history.OPEN)]).fetchall()]
        start = history.session_time(day - timedelta(days=45), history.OPEN)
        end = history.session_time(day + timedelta(days=1), history.OPEN)
        buckets = market_view.read_buckets(db, ids, start, end)
        sources = db.execute("""
            WITH p AS (SELECT instrument_id, bar_start, source, volume FROM market.bars_1m
                       WHERE bar_start >= ? AND bar_start < ? AND closed AND instrument_id IN (SELECT unnest(?::VARCHAR[]))
                       """ + history.PREFERRED_CANDLES + """)
            SELECT (epoch(bar_start)::BIGINT + 19800) // 900 % 96 - 37 AS slot, source, count(*), count(*) - count(volume)
            FROM p GROUP BY ALL ORDER BY 1, 2""",
            [history.session_time(day, history.OPEN), end, ids]).fetchall()
    finally:
        db.close()
    slots = market_view.expected_slots(day)
    state = defaultdict(Counter)
    for identity in ids:
        today = {b.slot: b for b in buckets.get((identity, day), ())}
        for s in range(slots):
            b = today.get(s)
            state[s]["missing" if b is None else "volume unknown" if b.volume is None else
                     "short" if b.minutes < market_view.INTERVAL else "whole"] += 1
    by_source = defaultdict(list)
    for s, source, n, null_volume in sources:
        by_source[s].append(f"{source} {n} min" + (f" ({null_volume} volume unknown)" if null_volume else ""))
    print(f"Backup day {day}: {len(ids)} cash instruments")
    print("bucket  ends   whole  short  vol?  missing  minutes by source")
    for s in range(slots):
        c = state[s]
        print(f"{s:6d}  {market_view.slot_end(day, s):%H:%M}  {c['whole']:5d}  {c['short']:5d}  {c['volume unknown']:4d}"
              f"  {c['missing']:7d}  {'; '.join(by_source.get(s, []))}")

    # RVOL per scan as the app computes it, beside the whole chain from 09:15 (where the legacy value is kept).
    data = market_view.DashboardData.__new__(market_view.DashboardData)
    data.day, data.now, data.slot = day, history.session_time(day + timedelta(days=1), history.OPEN), None
    data.include_open_slot, data.compact_history = True, True
    data.delivery, data.eod = {}, defaultdict(dict)
    data.candles, data.yardsticks, data.intraday, data.points = defaultdict(dict), defaultdict(dict), {}, {}
    data.rolls, data.past_states = set(), {}
    data.days = sorted({d for (_, d) in buckets if d <= day})
    data.cycle_start = data.days[0]
    now_rule, chain = Counter(), Counter()
    for identity in ids:
        symbol = identity.split(":", 1)[1]
        data.fill_stock({"symbol": symbol, "cash": identity}, buckets, [])
        for s, snap in data.intraday.get((symbol, day), {}).items():
            now_rule[s] += snap["rvol"] is not None
        today = {b.slot: b for b in buckets.get((identity, day), ())}
        for s in range(slots):
            if all(b in today and today[b].volume is not None and today[b].minutes == market_view.INTERVAL for b in range(s + 1)):
                chain[s] += 1
    print("scan  ends   RVOL now  whole chain from 09:15 (legacy value kept; the rest of RVOL now is recovered)")
    for s in range(slots):
        print(f"{s:4d}  {market_view.slot_end(day, s):%H:%M}  {now_rule[s]:8d}  {chain[s]:8d}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--base", help="a running copy, e.g. http://127.0.0.1:8766 (GET only)")
    mode.add_argument("--backup", action="store_true", help="read the newest verified nightly backup")
    parser.add_argument("--db", help="a backup or a copy (never the live file)")
    parser.add_argument("--date", help="YYYY-MM-DD (default: today on --base, the newest stored day on --backup)")
    args = parser.parse_args(argv)
    if args.base:
        live(args.base, args.date)
    else:
        backup(args.db, args.date)


if __name__ == "__main__":
    main()
