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

  python scripts/rvol_trace.py --backup --contracts [--db PATH] [--date YYYY-MM-DD]
      Also print the exact differences between RVOL contract 1 (the current metric) and contract 2 (the opt-in
      forming-bucket contract, 15 Dec 2026) on the stored data: every scan of the stored sessions whose value
      contract 2 leaves blank (a short bucket after its slot ended), and, for each scan of the day whose buckets are
      whole from 09:15, how a forming bucket of 1, 5, 10 or 14 minutes would be compared under each contract (the
      reference with and without the day's own volume). Nothing is invented: the second part compares the two
      references, which depend only on stored whole buckets.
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


def backup(db_path, day, contracts=False):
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
    if contracts:
        contract_differences(buckets, ids, day)


def contract_differences(buckets, ids, day, minutes=(1, 5, 10, 14)):
    """RVOL contract 1 against contract 2 on stored buckets (read-only; see the module notes)."""
    from statistics import median
    from market_pulse.web import market_view
    days = sorted({d for (_, d) in buckets if d <= day})
    after = history_open(day + timedelta(days=1))

    def view(contract, walk_days):
        data = market_view.DashboardData.__new__(market_view.DashboardData)
        data.day, data.now, data.slot = day, after, None
        data.include_open_slot, data.compact_history = False, False
        data.delivery, data.eod = {}, defaultdict(dict)
        data.candles, data.yardsticks, data.intraday, data.points = defaultdict(dict), defaultdict(dict), {}, {}
        data.rolls, data.past_states = set(), {}
        data.days, data.cycle_start = walk_days, walk_days[0]
        return data

    original = market_view.rvol_contract
    blanked, forming, scans = Counter(), defaultdict(list), 0
    try:
        for identity in ids:
            item = {"symbol": identity.split(":", 1)[1], "cash": identity}
            runs = []
            for contract in (1, 2):
                market_view.rvol_contract = lambda contract=contract: contract
                data = view(contract, days)
                data.fill_stock(item, buckets, [])
                runs.append(data.intraday)
            for key, snaps in runs[0].items():
                for slot, snap in snaps.items():
                    scans += 1
                    other = runs[1][key][slot]["rvol"]
                    if snap["rvol"] is not None and other is None:
                        blanked["this day" if key[1] == day else "earlier days"] += 1
                    elif snap["rvol"] != other:
                        raise AssertionError(f"unexpected difference {identity} {key[1]} {slot}")
            earlier = [d for d in days if d < day]
            if not earlier:
                continue
            market_view.rvol_contract = original
            data = view(1, earlier)
            data.fill_stock(item, buckets, [], days=earlier, boundary=day)
            past = data.past_states[item["symbol"]][9]
            today = {b.slot: b for b in buckets.get((identity, day), ())}
            last = market_view.expected_slots(day) - 1
            cumulative = 0
            for s in range(1, last + 1):
                b = today.get(s - 1)
                if b is None or b.volume is None or b.minutes != market_view.INTERVAL:
                    break
                cumulative += b.volume
                with_today = {**past, s - 1: [*past.get(s - 1, []), cumulative]}
                for m in minutes:
                    one = market_view.rvol_reference(with_today, s, m, s == last)
                    two = market_view.rvol_reference(past, s, m, s == last)
                    if one and two:
                        forming[m].append(one / two)   # RVOL 2 / RVOL 1 for the same forming volume
                    elif one or two:
                        forming[m, "defined under one contract only"].append(1)
    finally:
        market_view.rvol_contract = original
    print(f"RVOL contract 1 vs 2 on stored data ({len(ids)} stocks, {len(days)} sessions, {scans} scans)")
    print(f"  short bucket after its slot ended, value under 1, blank under 2: {dict(blanked) or 0}")
    print("  forming bucket (minutes so far): scans compared, changed by more than 1%, RVOL 2 / RVOL 1 min, median, max")
    for m in minutes:
        r = sorted(forming[m])
        if r:
            moved = sum(abs(x - 1) > 0.01 for x in r)
            print(f"  {m:2d} min: {len(r):6d}  {moved:6d}  {r[0]:.4f}  {median(r):.4f}  {r[-1]:.4f}"
                  f"  (defined under one only: {len(forming[m, 'defined under one contract only'])})")
    return blanked, forming


def history_open(day):
    from market_pulse.connectors.kite import history
    return history.session_time(day, history.OPEN)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--base", help="a running copy, e.g. http://127.0.0.1:8766 (GET only)")
    mode.add_argument("--backup", action="store_true", help="read the newest verified nightly backup")
    parser.add_argument("--db", help="a backup or a copy (never the live file)")
    parser.add_argument("--date", help="YYYY-MM-DD (default: today on --base, the newest stored day on --backup)")
    parser.add_argument("--contracts", action="store_true", help="with --backup: RVOL contract 1 against 2 (15 Dec 2026)")
    args = parser.parse_args(argv)
    if args.base:
        live(args.base, args.date)
    else:
        backup(args.db, args.date, args.contracts)


if __name__ == "__main__":
    main()
