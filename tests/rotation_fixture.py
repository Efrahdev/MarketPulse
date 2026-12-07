"""Synthetic NSE end-of-day data for the rotation tests: the real tracked universe and taxonomy, made-up prices.

Sector drifts change half-way through, so leadership rotates; volumes keep every stock above the liquidity
gate; half of the stocks have futures. Nothing here touches the real database.
"""
from datetime import date, time
from pathlib import Path
import sys

import duckdb
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.connectors.kite.history import monthly_expiry
from market_pulse.intelligence import availability, reference
from market_pulse.nse import settings as nse_settings

END = date(2026, 12, 4)          # a Friday; the next regular session is Monday 7 December
SESSIONS = 40


def sessions(end=END, count=SESSIONS):
    days = [end]
    while len(days) < count:
        days.append(availability.previous_session(days[-1]))
    return days[::-1]


def _schema(db):
    for key in ("schema_sql", "strategy_schema_sql"):
        db.execute(nse_settings.path(key).read_text(encoding="utf-8"))


def database(path=":memory:", end=END, count=SESSIONS, seed=7):
    db = duckdb.connect(path)
    _schema(db)
    days = sessions(end, count)
    symbols = list(reference.configured_universe())
    tax = reference.taxonomy()
    sectors = sorted({tax[s].sector for s in symbols})
    rng = np.random.default_rng(seed)
    first = {s: rng.normal(0, 0.004) for s in sectors}
    second = {s: rng.normal(0, 0.004) for s in sectors}
    T, N = len(days), len(symbols)
    drift = np.array([[first[tax[s].sector] if t < T // 2 else second[tax[s].sector] for s in symbols]
                      for t in range(T)])
    market = rng.normal(0.0005, 0.008, size=(T, 1))
    ret = market + drift + rng.normal(0, 0.012, size=(T, N))
    start = rng.uniform(100, 2000, size=N)
    close = start * np.cumprod(1 + ret, axis=0)
    prev = np.vstack([start, close[:-1]])
    open_ = prev * (1 + rng.normal(0, 0.003, size=(T, N)))
    high = np.maximum(open_, close) * (1 + rng.uniform(0, 0.01, size=(T, N)))
    low = np.minimum(open_, close) * (1 - rng.uniform(0, 0.01, size=(T, N)))
    volume = np.round(rng.lognormal(np.log(1.5e6), 0.3, size=(T, N)))
    vwap = (high + low + close) / 3
    delivery_pct = rng.uniform(30, 60, size=(T, N))
    fno = np.arange(N) % 2 == 0
    oi = np.round(rng.uniform(5e6, 2e7, size=N) * np.cumprod(1 + rng.normal(0, 0.02, size=(T, N)), axis=0))
    oi_change = np.vstack([np.zeros((1, N)), np.diff(oi, axis=0)])
    rows = {k: [] for k in ("d", "s", "o", "h", "l", "c", "pc", "vw", "v", "t", "n", "dq", "dp", "f")}
    fut = {k: [] for k in ("d", "s", "oi", "ch", "fv", "nc", "b", "ro")}
    for t, day in enumerate(days):
        for j, s in enumerate(symbols):
            for key, value in (("d", day), ("s", s), ("o", open_[t, j]), ("h", high[t, j]), ("l", low[t, j]),
                               ("c", close[t, j]), ("pc", prev[t, j]), ("vw", vwap[t, j]), ("v", int(volume[t, j])),
                               ("t", float(volume[t, j] * vwap[t, j])), ("n", int(volume[t, j] // 50)),
                               ("dq", int(volume[t, j] * delivery_pct[t, j] / 100)), ("dp", delivery_pct[t, j]),
                               ("f", bool(fno[j]))):
                rows[key].append(value)
            if fno[j]:
                for key, value in (("d", day), ("s", s), ("oi", int(oi[t, j])), ("ch", int(oi_change[t, j])),
                                   ("fv", int(volume[t, j] * 0.6)), ("nc", close[t, j] * 1.004), ("b", 0.4),
                                   ("ro", 10.0)):
                    fut[key].append(value)
    db.execute("""INSERT INTO clean.stock_eod_1d (trade_date, symbol, series, open, high, low, close, prev_close, vwap,
                    volume, turnover_rs, trades, delivery_qty, delivery_pct, is_fno)
        SELECT unnest(?::DATE[]), unnest(?::VARCHAR[]), 'EQ', unnest(?::DOUBLE[]), unnest(?::DOUBLE[]),
               unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::DOUBLE[]),
               unnest(?::BIGINT[]), unnest(?::DOUBLE[]), unnest(?::BIGINT[]), unnest(?::BIGINT[]),
               unnest(?::DOUBLE[]), unnest(?::BOOLEAN[])""",
               [rows[k] for k in ("d", "s", "o", "h", "l", "c", "pc", "vw", "v", "t", "n", "dq", "dp", "f")])
    db.execute("""INSERT INTO clean.fno_stock_1d (trade_date, symbol, fut_oi_shares, fut_oi_change_shares,
                    fut_volume_shares, near_close, near_basis_pct, rollover_pct)
        SELECT unnest(?::DATE[]), unnest(?::VARCHAR[]), unnest(?::BIGINT[]), unnest(?::BIGINT[]),
               unnest(?::BIGINT[]), unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::DOUBLE[])""",
               [fut[k] for k in ("d", "s", "oi", "ch", "fv", "nc", "b", "ro")])
    level = 20000 * np.cumprod(1 + ret.mean(axis=1))
    for t, day in enumerate(days):
        for name, value in (("Nifty 500", level[t]), ("Nifty 50", level[t] * 1.2), ("India VIX", 14.0)):
            db.execute("INSERT INTO clean.index_eod_1d (trade_date, index_name, close) VALUES (?,?,?)",
                       [day, name, float(value)])
        db.execute("""INSERT INTO ref.trading_day (trade_date, session_type, use_in_analysis, day_seq, is_stock_expiry)
                      VALUES (?, 'regular', TRUE, ?, ?)""", [day, t + 1, day == monthly_expiry(day.year, day.month)])
    return db


def intraday_reader(seed=11):
    """A provisional-row reader with made-up readings (stands in for Kite buckets)."""
    rng = np.random.default_rng(seed)

    def read(conn, panel, session, as_of):
        N = panel.N
        last = panel.close[-1]
        close = last * (1 + rng.normal(0, 0.01, N))
        values = {"open": last, "high": np.maximum(last, close) * 1.002, "low": np.minimum(last, close) * 0.998,
                  "close": close, "volume": panel.volume[-1] * 0.4, "vwap": (last + close) / 2,
                  "fut_oi": panel.fut_oi[-1] * 1.01, "fut_oi_change": panel.fut_oi[-1] * 0.01,
                  "fut_volume": panel.fut_volume[-1] * 0.4, "fut_near_close": close * 1.004}
        values["turnover"] = values["volume"] * values["vwap"]
        values["_index"] = {"Nifty 50": float(panel.index_close["Nifty 50"][-1] * 1.003)}
        values["_expiry"] = False
        rvol = np.ones(N)
        return values, rvol, {"stocks": N, "priced": N, "volume_through_last_slot": N, "futures_oi": N, "slot": 8}
    return read


def at(day, hour, minute):
    return availability.at(day, time(hour, minute))
