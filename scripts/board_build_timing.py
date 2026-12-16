"""How long today's full board takes to build, with and without the kept walk, on a backup (read-only).

Today's board (/api/day, full) walks up to 100 sessions per stock to carry each stock's running values (previous
close, OI, volume and addition averages) into today. The kept walk (market_view.PastFold) keeps that walk over the
earlier sessions between builds, so a rebuild walks today only. It was documented on 7 Dec but only /api/strategy
passed it; /api/day, /api/market and /api/scan get it from 16 Dec 2026. This script measures the difference on real
data, outside the app, and checks the replies are byte for byte the same:

  full     a build with no kept walk (what every 5-minute rebuild cost before)
  first    the first build with a kept walk (the walk is done once and kept)
  kept     the next build, which walks today only (what each rebuild costs now)

    python -I scripts/board_build_timing.py                 the newest verified backup, its last session
    python -I scripts/board_build_timing.py --backup <copy.duckdb> --day 2026-12-16 --repeat 3

It opens the database read-only through storage/research.py (never the live file) and writes nothing.
"""
import argparse
from datetime import datetime, time
from pathlib import Path
import json
import statistics
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.connectors.kite import history  # noqa: E402
from market_pulse.storage import research  # noqa: E402
from market_pulse.web import legacy_view  # noqa: E402
from market_pulse.web.market_view import DashboardData, MarketHistory, PastFold, watchlist  # noqa: E402
from market_pulse.web.server import list_instruments  # noqa: E402


def build(conn, listing, day, now, cache, fold=None):
    started = perf_counter()
    data = DashboardData(conn, listing, day, now, include_open_slot=True, compact_history=True,
                         market_history=cache, past_fold=fold)
    walked = perf_counter() - started
    body = legacy_view.day_data("/api/day", data, "")
    return walked, perf_counter() - started, json.dumps(body, default=str, allow_nan=False)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backup", help="a backup copy (default: the newest verified nightly backup)")
    ap.add_argument("--day", help="YYYY-MM-DD (default: the newest session with minutes)")
    ap.add_argument("--repeat", type=int, default=3)
    args = ap.parse_args()
    conn = research.connect(args.backup)
    if args.day:
        day = datetime.strptime(args.day, "%Y-%m-%d").date()
    else:
        day = conn.execute("SELECT max(CAST(timezone('Asia/Kolkata', bar_start) AS DATE)) FROM market.bars_1m").fetchone()[0]
    now = history.session_time(day, time(15, 40))       # just after that session's close: it is "today"
    listing = watchlist(list_instruments(conn))
    print(f"Session {day}, {len(listing)} instruments in the watchlist, {args.repeat} rounds.")
    cache = MarketHistory(None)
    build(conn, listing, day, now, cache)                # fill the kept sessions once, as the running app has them
    results = {"full": [], "first": [], "kept": []}
    same = True
    for _ in range(args.repeat):
        walk, total, reference = build(conn, listing, day, now, cache)
        results["full"].append((walk, total))
        fold = PastFold()
        walk, total, first = build(conn, listing, day, now, cache, fold)
        results["first"].append((walk, total))
        walk, total, kept = build(conn, listing, day, now, cache, fold)
        results["kept"].append((walk, total))
        same = same and first == reference and kept == reference and fold.hits == 1
    for name, rows in results.items():
        walks, totals = [r[0] for r in rows], [r[1] for r in rows]
        print(f"  {name:6s} walk median {statistics.median(walks):6.2f} s  (all {', '.join(f'{x:.2f}' for x in walks)}); "
              f"with the reply {statistics.median(totals):6.2f} s")
    print("Replies identical with and without the kept walk:", "yes" if same else "NO")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
