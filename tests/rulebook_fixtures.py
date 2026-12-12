"""Small synthetic NSE databases for the rulebook tests. Real schema (eod_schema.sql), made-up rows."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EOD_SCHEMA = ROOT / "src" / "market_pulse" / "nse" / "eod_schema.sql"

try:
    import duckdb
except ImportError:          # pragma: no cover - the tests skip without it
    duckdb = None


def fresh_db():
    con = duckdb.connect(":memory:")
    con.execute(EOD_SCHEMA.read_text(encoding="utf-8"))
    return con


def weekdays(start: date, count: int, skip=()):
    out, day = [], start
    while len(out) < count:
        if day.weekday() < 5 and day not in skip:
            out.append(day)
        day += timedelta(days=1)
    return out


def add_sessions(con, days, kind="regular", used=True):
    for d in days:
        con.execute("INSERT INTO ref.trading_day (trade_date, session_type, use_in_analysis) VALUES (?,?,?)",
                    [d, kind, used])


def add_bar(con, day, symbol, close, prev_close, *, open_=None, high=None, low=None, volume=100_000,
            delivery_qty=None, series="EQ", vwap=None, turnover=None):
    open_ = close if open_ is None else open_
    high = max(close, open_) if high is None else high
    low = min(close, open_) if low is None else low
    turnover = close * volume if turnover is None else turnover
    con.execute("""INSERT INTO clean.stock_eod_1d (trade_date, symbol, series, open, high, low, close, last,
                   prev_close, vwap, volume, turnover_rs, trades, delivery_qty, delivery_pct, is_fno)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                [day, symbol, series, open_, high, low, close, close, prev_close, vwap or close, volume,
                 turnover, 1000, delivery_qty, None, False])


def add_path(con, symbol, days, closes, start_prev=None):
    """Bars whose prev_close is the previous close (no corporate actions)."""
    prev = closes[0] if start_prev is None else start_prev
    for d, c in zip(days, closes):
        add_bar(con, d, symbol, c, prev)
        prev = c


def add_index(con, day, name, close):
    con.execute("INSERT INTO clean.index_eod_1d (trade_date, index_name, close) VALUES (?,?,?)",
                [day, name, close])
