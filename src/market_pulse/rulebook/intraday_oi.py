"""Intraday OI capture for the deferred intraday lenses (build plan 5.13 last paragraph, step 28).

The Kite collector already stores minute bars with open interest for each stock's two nearest futures in
market.bars_1m (live ticks and Kite history, one preferred row per minute as in history.PREFERRED_CANDLES).
This module turns a session's minute OI into one row per underlying in rb.intraday_oi, in shares summed over
the contracts, so a lot revision or the roll is not a build-up:

    oi_first       OI at each contract's first print of the session, summed
    oi_1430        OI as of 14:30 (each contract's last print in a bar starting before 14:30), summed
    oi_close       OI at each contract's last print of the session, summed
    usable         every contract printed OI in the first 15 minutes, in the 15 minutes before 14:30 and in the
                   last 15 minutes (an availability check, not a tuned number)
    expiry_day     a contract expired that session: the next morning's set of contracts differs

The lens waits for history. Late carry (OI added after 14:30 that is still open at the next morning's first
print, as a share of the day's OI change) is only computed once an underlying has MIN_SESSIONS usable sessions
before t; until then every value is unknown with the count so far. Its definition, kept bounded:

    late_add   = oi_close(t) - oi_1430(t)
    held       = clip(oi_first(t+1) - oi_1430(t), 0, late_add)       contracts the same at t and t+1
    late_carry = held / (oi_close(t) - oi_close(t-1))                 only when the day added OI and late_add > 0;
                 0 when the day added OI but nothing was added late; unknown otherwise (a fall in OI has no
                 share to give, and a ratio on a near-zero change would be noise)

Unusual weekly additions and morning-against-afternoon behaviour need the same history and stay deferred.
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass

DDL = """
CREATE SCHEMA IF NOT EXISTS rb;
CREATE TABLE IF NOT EXISTS rb.intraday_oi (
    underlying VARCHAR NOT NULL,
    session DATE NOT NULL,
    contracts VARCHAR NOT NULL,          -- instrument ids, sorted, comma separated
    oi_first BIGINT, oi_1430 BIGINT, oi_close BIGINT,
    minutes INTEGER NOT NULL,            -- minutes with an OI print on the nearest contract
    usable BOOLEAN NOT NULL,
    expiry_day BOOLEAN NOT NULL,
    captured_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (underlying, session)
);
"""
INDEX_UNDERLYINGS = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SENSEX", "BANKEX")
OPEN, LATE, CLOSE = dt.time(9, 15), dt.time(14, 30), dt.time(15, 30)
EDGE_MINUTES = 15
MIN_SESSIONS = 60
DEFERRED = ("intraday.late_carry", "intraday.unusual_weekly_additions", "intraday.morning_vs_afternoon")


def apply(con):
    con.execute(DDL)


def _minutes(con, session: dt.date):
    """(underlying, instrument_id, expiry, local minute, OI) for every stock-futures bar with OI that session."""
    return con.execute("""
        WITH b AS (
            SELECT instrument_id, timezone('Asia/Kolkata', bar_start) AS t, open_interest
            FROM market.bars_1m
            WHERE timezone('Asia/Kolkata', bar_start)::DATE = ? AND open_interest IS NOT NULL
            QUALIFY row_number() OVER (PARTITION BY instrument_id, bar_start ORDER BY
                CASE source WHEN 'kite_historical' THEN 0 WHEN 'kite_websocket' THEN 1 ELSE 2 END,
                last_observed_at DESC NULLS LAST) = 1)
        SELECT u.underlying, b.instrument_id, i.expiry, b.t, b.open_interest
        FROM b JOIN market.instruments i USING (instrument_id)
               JOIN market.instrument_underlying u USING (instrument_id)
        WHERE i.instrument_type = 'FUT' AND i.expiry IS NOT NULL AND i.expiry >= ?
        ORDER BY u.underlying, b.instrument_id, b.t""", [session, session]).fetchall()


def _at(d, hh_mm):
    return dt.datetime.combine(d, hh_mm)


def summarise(session: dt.date, rows, close: dt.time = CLOSE):
    """Rows of (underlying, instrument, expiry, local datetime, oi) -> {underlying: dict} for rb.intraday_oi."""
    by = {}
    for und, inst, expiry, t, oi in rows:
        if und in INDEX_UNDERLYINGS:
            continue
        t = t.replace(tzinfo=None) if getattr(t, "tzinfo", None) else t
        by.setdefault(und, {}).setdefault(inst, {"expiry": expiry, "prints": []})["prints"].append((t, int(oi)))
    start, late, end = _at(session, OPEN), _at(session, LATE), _at(session, close)
    edge = dt.timedelta(minutes=EDGE_MINUTES)
    out = {}
    for und, contracts in by.items():
        first = at1430 = last = 0
        usable, expiry_day = True, False
        near = min(contracts, key=lambda k: contracts[k]["expiry"])
        for inst, c in contracts.items():
            p = sorted(c["prints"])
            before = [oi for t, oi in p if t < late]
            first += p[0][1]
            last += p[-1][1]
            at1430 += before[-1] if before else p[0][1]
            ok_open = p[0][0] < start + edge
            ok_late = any(late - edge <= t < late for t, _ in p)
            ok_close = p[-1][0] >= end - edge
            usable &= bool(before) and ok_open and ok_late and ok_close
            expiry_day |= c["expiry"] == session
        out[und] = {"underlying": und, "session": session, "contracts": ",".join(sorted(contracts)),
                    "oi_first": first, "oi_1430": at1430, "oi_close": last,
                    "minutes": len({t for t, _ in contracts[near]["prints"]}), "usable": usable,
                    "expiry_day": expiry_day}
    return out


def capture(app_con, store_con, session: dt.date, at: dt.datetime | None = None, close: dt.time = CLOSE) -> int:
    """Summarise one session from the app database into rb.intraday_oi (replaces that session's rows)."""
    apply(store_con)
    rows = summarise(session, _minutes(app_con, session), close)
    at = at or dt.datetime.now(dt.timezone.utc)
    store_con.execute("DELETE FROM rb.intraday_oi WHERE session = ?", [session])
    if rows:
        store_con.executemany("INSERT INTO rb.intraday_oi VALUES (?,?,?,?,?,?,?,?,?,?)",
                              [(r["underlying"], session, r["contracts"], r["oi_first"], r["oi_1430"],
                                r["oi_close"], r["minutes"], r["usable"], r["expiry_day"], at) for r in rows.values()])
    return len(rows)


@dataclass
class LateCarry:
    session: dt.date
    value: float | None
    reason: str | None       # None when known


def late_carry(history) -> list:
    """history: one underlying's rb.intraday_oi rows (dicts) in session order. One LateCarry per row; t needs t-1
    and t+1, the same contracts at t and t+1, a usable day, no expiry, and MIN_SESSIONS usable sessions before t."""
    out, usable_before = [], 0
    for k, r in enumerate(history):
        prev = history[k - 1] if k > 0 else None
        nxt = history[k + 1] if k + 1 < len(history) else None
        reason = None
        if usable_before < MIN_SESSIONS:
            reason = f"deferred: {usable_before} of {MIN_SESSIONS} usable sessions of minute OI before this day"
        elif not r["usable"]:
            reason = "minute OI incomplete this day"
        elif r["expiry_day"]:
            reason = "expiry day: the contracts change overnight"
        elif prev is None or nxt is None:
            reason = "needs the previous close and the next morning's first print"
        elif nxt["contracts"] != r["contracts"] or not nxt["usable"]:
            reason = "next morning's contracts differ or are incomplete"
        value = None
        if reason is None:
            change = r["oi_close"] - prev["oi_close"]
            add = r["oi_close"] - r["oi_1430"]
            if change <= 0:
                reason = "the day did not add OI"
            elif add <= 0:
                value = 0.0
            else:
                held = min(max(nxt["oi_first"] - r["oi_1430"], 0), add)
                value = held / change
                if not math.isfinite(value):
                    value, reason = None, "not a number"
        out.append(LateCarry(r["session"], value, reason))
        usable_before += bool(r["usable"])
    return out


def status(store_con, as_of: dt.date | None = None) -> dict:
    """How far the capture has got: usable sessions per underlying and whether the lens may start."""
    apply(store_con)
    q = "SELECT underlying, count(*) FILTER (WHERE usable), min(session), max(session) FROM rb.intraday_oi"
    args = []
    if as_of is not None:
        q += " WHERE session <= ?"
        args.append(as_of)
    rows = store_con.execute(q + " GROUP BY underlying", args).fetchall()
    counts = sorted(r[1] for r in rows)
    return {"underlyings": len(rows), "first": min((r[2] for r in rows), default=None),
            "last": max((r[3] for r in rows), default=None),
            "median_usable_sessions": counts[len(counts) // 2] if counts else 0,
            "ready": sum(c >= MIN_SESSIONS for c in counts), "needs": MIN_SESSIONS, "deferred_lenses": list(DEFERRED)}


def history_of(store_con, underlying: str, through: dt.date | None = None) -> list:
    cols = ("underlying", "session", "contracts", "oi_first", "oi_1430", "oi_close", "minutes", "usable", "expiry_day")
    q = f"SELECT {', '.join(cols)} FROM rb.intraday_oi WHERE underlying = ?"
    args = [underlying]
    if through is not None:
        q += " AND session <= ?"
        args.append(through)
    return [dict(zip(cols, r)) for r in store_con.execute(q + " ORDER BY session", args).fetchall()]


def main(argv=None):
    """Copy sessions of minute OI from the app database into the research database (run with the app stopped,
    or from the nightly run, which already holds the app's connection)."""
    import argparse
    import json

    import duckdb
    ap = argparse.ArgumentParser(description="Intraday OI capture for the deferred intraday lenses")
    ap.add_argument("--app-db", default="data/database/market_pulse.duckdb")
    ap.add_argument("--db", default="data/research/rulebook.duckdb")
    ap.add_argument("--from", dest="start", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--to", dest="end", type=dt.date.fromisoformat, required=True)
    a = ap.parse_args(argv)
    app = duckdb.connect(a.app_db, read_only=True)
    store = duckdb.connect(a.db)
    days = [d[0] for d in app.execute(
        "SELECT DISTINCT timezone('Asia/Kolkata', bar_start)::DATE FROM market.bars_1m "
        "WHERE timezone('Asia/Kolkata', bar_start)::DATE BETWEEN ? AND ? ORDER BY 1", [a.start, a.end]).fetchall()]
    for d in days:
        capture(app, store, d)
    print(json.dumps(status(store), default=str, indent=2))


if __name__ == "__main__":
    main()
