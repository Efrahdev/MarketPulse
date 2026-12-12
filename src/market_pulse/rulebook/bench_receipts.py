"""Timing of the receipt-time restriction queries (Track B; research tool, never read by `live/`).

The nightly run checks restrictions for every row of its panel (universe.build calls the restriction rule once per
evening), so the cost per evening times the panel's length is what the 60-second budget must absorb. This tool
times `universe.restrict_from_db` either on a copy of the real research database (--db, opened read-only) or on a
synthetic database of a realistic size built in memory (default: 2,000 symbols, 1,500 sessions, daily security
lists, 150 surveillance entries a day, quarterly results meetings, 1% of band rows revised once).

It reports the time per evening for receipt-time selection (as_of="deadline") and for reading the stored rows as
they are (as_of="latest"), both recalculated, then receipt-time selection through the evidence snapshots (B.2): a
cold pass that calculates and stores each evening, and a warm pass that finds them. The projected panel cost is the
median per evening times the panel's length; on an ordinary night only the new or invalidated evenings are cold.
On a read-only database (--db) nothing is stored, so the warm pass equals the cold one.
"""
from __future__ import annotations

import datetime as dt
import json
import time

import numpy as np


def build(con, *, symbols=2000, sessions=1500, surveillance=150, revised=0.01, seed=1):
    """Fill an empty DuckDB connection with synthetic restriction inputs. Returns the session list."""
    from . import events, hashing, receipts
    con.execute("CREATE SCHEMA IF NOT EXISTS clean")
    con.execute("CREATE TABLE IF NOT EXISTS clean.stock_eod_1d (trade_date DATE, symbol VARCHAR, series VARCHAR)")
    events.apply(con)
    receipts.apply_revisions(con)
    start = dt.date(2020, 1, 1)
    days, d = [], start
    while len(days) < sessions:
        if d.weekday() < 5:
            days.append(d)
        d += dt.timedelta(days=1)
    con.execute("CREATE TEMP TABLE days AS SELECT * FROM (SELECT unnest(?::DATE[]) AS d)", [days])
    con.execute(f"CREATE TEMP TABLE syms AS SELECT 'S' || lpad(CAST(i AS VARCHAR), 5, '0') AS s, i "
                f"FROM range({symbols}) t(i)")
    # bars: every symbol trades every day (EQ)
    con.execute("INSERT INTO clean.stock_eod_1d SELECT d, s, 'EQ' FROM days, syms")
    # the security list, received the evening of its date at 20:00 IST
    con.execute("INSERT INTO rb.price_band SELECT d, s, 'EQ', CASE WHEN i % 50 = 0 THEN 5 ELSE 20 END, "
                "CAST(d AS TIMESTAMP) + INTERVAL 20 HOUR - INTERVAL 330 MINUTE FROM days, syms")
    con.execute(f"INSERT INTO rb.surveillance SELECT d, CASE WHEN i % 2 = 0 THEN 'asm' ELSE 'gsm' END, s, 'I', "
                f"CAST(d AS TIMESTAMP) + INTERVAL 20 HOUR - INTERVAL 330 MINUTE FROM days, syms "
                f"WHERE (i + day(d)) % {max(1, symbols // surveillance)} = 0")
    con.execute("INSERT INTO rb.capture SELECT src, repeat('0', 64 - length(CAST(epoch(d) AS VARCHAR))) || "
                "CAST(epoch(d) AS VARCHAR), 'f', d, d + INTERVAL 30 DAY, 1, CAST(d AS TIMESTAMP) + INTERVAL 14 HOUR "
                "FROM days, (VALUES ('asm'), ('gsm'), ('sec_list'), ('board_meetings')) v(src)")
    # quarterly results meetings, announced 10 days ahead
    con.execute("INSERT INTO rb.event SELECT s, 'results', d, d - INTERVAL 10 DAY, d - INTERVAL 10 DAY, 'r', 'f', "
                "CAST(d - INTERVAL 10 DAY AS TIMESTAMP) + INTERVAL 14 HOUR FROM days, syms "
                "WHERE (i + dayofyear(d)) % 63 = 0")
    # revisions: a share of band rows replaced the next morning; the old content goes to rb.revision
    rng = np.random.default_rng(seed)
    n = int(revised * symbols * sessions)
    pick = rng.choice(symbols * sessions, n, replace=False)
    con.execute("CREATE TEMP TABLE rev AS SELECT unnest(?::BIGINT[]) AS k", [pick.tolist()])
    con.execute("""INSERT INTO rb.revision
        SELECT 'rb.price_band', json_object('snapshot_date', b.snapshot_date, 'symbol', b.symbol, 'series', b.series),
               json_object('band_pct', b.band_pct), json_object('band_pct', 10.0), b.received_at,
               b.received_at + INTERVAL 13 HOUR, 'revised.csv'
        FROM rb.price_band b JOIN syms ON syms.s = b.symbol JOIN (SELECT d, row_number() OVER (ORDER BY d) - 1 AS di
                                                              FROM days) x ON x.d = b.snapshot_date
        WHERE (x.di * ? + syms.i) IN (SELECT k FROM rev)""", [symbols])
    con.execute("""UPDATE rb.price_band SET band_pct = 10.0, received_at = received_at + INTERVAL 13 HOUR
                   WHERE (snapshot_date, symbol, series) IN (
                     SELECT CAST(json_extract_string(row_key, '$.snapshot_date') AS DATE),
                            json_extract_string(row_key, '$.symbol'), json_extract_string(row_key, '$.series')
                     FROM rb.revision WHERE table_name = 'rb.price_band')""")
    del hashing
    return days


def measure(con, sessions, *, evenings=40, universe=500, panel_length=1500) -> dict:
    """Time the restriction rule on `evenings` evenings spread over the sessions, for `universe` symbols each."""
    from . import universe as U
    syms = [r[0] for r in con.execute("SELECT DISTINCT symbol FROM rb.price_band ORDER BY symbol LIMIT ?",
                                      [universe]).fetchall()]
    picks = [sessions[k] for k in np.linspace(10, len(sessions) - 10, evenings).astype(int)]
    out = {}
    runs = (("deadline", "deadline", False), ("latest", "latest", False),
            ("deadline_snapshot_cold", "deadline", True), ("deadline_snapshot_warm", "deadline", True))
    for name, mode, snap in runs:
        t_setup = time.perf_counter()
        r = U.restrict_from_db(con, sessions, unknown="block", as_of=mode, snapshots=snap)
        times = []
        for d in picks:
            t0 = time.perf_counter()
            r(d, syms)
            times.append(time.perf_counter() - t0)
        times = np.asarray(times)
        setup = times[0]                       # the first call also reads the watermarks and stored snapshots
        out[name] = {"evenings": len(picks), "median_seconds": float(np.median(times)),
                     "p90_seconds": float(np.quantile(times, 0.9)), "max_seconds": float(times.max()),
                     "first_call_seconds": float(setup),
                     "projected_panel_seconds": float(np.median(times) * panel_length),
                     **({"snapshots": r.stats()} if snap else {})}
        del t_setup
    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
              for t in ("rb.price_band", "rb.surveillance", "rb.event", "rb.revision")}
    return {"rows": counts, "universe": universe, "panel_length": panel_length, "timing": out}


def main(argv=None):
    import argparse

    import duckdb
    ap = argparse.ArgumentParser(description="Time the receipt-time restriction queries")
    ap.add_argument("--db", help="a copy of the research database (opened read-only); default: synthetic")
    ap.add_argument("--symbols", type=int, default=2000)
    ap.add_argument("--sessions", type=int, default=1500)
    ap.add_argument("--evenings", type=int, default=40)
    ap.add_argument("--universe", type=int, default=500)
    a = ap.parse_args(argv)
    if a.db:
        con = duckdb.connect(a.db, read_only=True)
        days = [r[0] for r in con.execute("SELECT DISTINCT trade_date FROM clean.stock_eod_1d ORDER BY 1").fetchall()]
    else:
        con = duckdb.connect()
        t0 = time.perf_counter()
        days = build(con, symbols=a.symbols, sessions=a.sessions)
        print(f"built in {time.perf_counter() - t0:.1f} s")
    print(json.dumps(measure(con, days, evenings=a.evenings, universe=a.universe, panel_length=len(days)), indent=2))


if __name__ == "__main__":
    main()
