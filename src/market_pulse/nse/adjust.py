"""Split- and bonus-adjusted daily history for the end-of-day strategy (tracker item 15).

The register of corporate actions is the one Atlas uses (intelligence/corporate_actions.py, REGISTER): explicit,
evidence-backed events, never inferred from prices.

- share_count (split, bonus): every row of the stock before the ex-date is restated in today's share terms.
  Prices (open, high, low, close, last, previous close, VWAP, near futures close, option walls) are multiplied by
  the price factor (1:2 split = 1/2); quantities (volume, delivery, open interest, futures volume, MWPL) are
  divided by it. Turnover, percentages and ratios do not change. On the ex-date the futures OI change is unknown
  (NSE may report it against the old share count), so it is left empty for that one day.
- complex (demerger and the like): the stock's rows before the ex-date are dropped, so no look-back spans an
  action that cannot be restated. The stock starts again like a new listing.
- verified_extreme: a real price move, nothing to restate.

`unexplained(con)` lists previous-close jumps with no register entry, for the pipeline's checks.
"""
from __future__ import annotations

from datetime import date
from functools import lru_cache

import pandas as pd

from market_pulse.intelligence.corporate_actions import REGISTER, Registry

PRICES = ("open", "high", "low", "close", "last", "prev_close", "vwap")
QUANTITIES = ("volume", "delivery_qty")
FNO_PRICES = ("near_close", "top_call_oi_strike", "top_put_oi_strike")
FNO_QUANTITIES = ("fut_oi_shares", "fut_oi_near_shares", "fut_oi_next_shares", "fut_oi_far_shares",
                  "fut_oi_change_shares", "fut_volume_shares", "call_oi_shares", "put_oi_shares", "mwpl_shares",
                  "combined_oi_shares")
TOLERANCE = 0.02  # a previous-close jump this large with no register entry is reported (intelligence/reference.py)


def register(path=REGISTER) -> Registry:
    """The register, read again only when its file changes."""
    stat = path.stat()
    return _load(str(path), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=4)
def _load(path, _mtime, _size):
    return Registry.load(path)


def share_count_events(registry: Registry | None = None) -> dict:
    """symbol -> [(ex_date, price factor)] for splits and bonuses."""
    out = {}
    for e in (registry or register()).events:
        if e.kind == "share_count":
            out.setdefault(e.symbol, []).append((e.ex_date, e.factor))
    return out


def complex_dates(registry: Registry | None = None) -> dict:
    """symbol -> latest ex-date of an action that cannot be restated (rows before it are not comparable)."""
    out = {}
    for e in (registry or register()).events:
        if e.kind == "complex":
            out[e.symbol] = max(out.get(e.symbol, e.ex_date), e.ex_date)
    return out


def factor_on(events, day) -> float:
    """Price factor of one row: the product of the factors of later ex-dates (`events` from share_count_events)."""
    f = 1.0
    for ex_date, factor in events:
        if day < ex_date:
            f *= factor
    return f


def factors(frame: pd.DataFrame, events) -> pd.Series:
    """Price factor of each row (1 = none): the product of the share-count factors of later ex-dates."""
    out = pd.Series(1.0, index=frame.index)
    if frame.empty:
        return out
    days = pd.to_datetime(frame["trade_date"]).dt.date
    for e in events:
        if e.kind == "share_count":
            out[(frame["symbol"] == e.symbol) & (days < e.ex_date)] *= e.factor
    return out


def _restate(frame, f, prices, quantities):
    frame = frame.copy()
    for col in prices:
        if col in frame:
            frame[col] = frame[col].astype(float) * f
    for col in quantities:
        if col in frame:
            frame[col] = frame[col].astype(float) / f
    return frame


def _drop_before_complex(frame, events):
    if frame.empty:
        return frame
    days = pd.to_datetime(frame["trade_date"]).dt.date
    keep = pd.Series(True, index=frame.index)
    for e in events:
        if e.kind == "complex":
            keep &= ~((frame["symbol"] == e.symbol) & (days < e.ex_date))
    return frame[keep]


def apply(eod: pd.DataFrame, fno: pd.DataFrame, registry: Registry | None = None):
    """(eod, fno) restated in today's share terms. Rows keep their order and columns."""
    events = (registry or register()).events
    eod = _drop_before_complex(eod, events)
    fno = _drop_before_complex(fno, events)
    eod = _restate(eod, factors(eod, events), PRICES, QUANTITIES)
    fno = _restate(fno, factors(fno, events), FNO_PRICES, FNO_QUANTITIES)
    if not fno.empty:
        days = pd.to_datetime(fno["trade_date"]).dt.date
        for e in events:
            if e.kind == "share_count":
                fno.loc[(fno["symbol"] == e.symbol) & (days == e.ex_date), "fut_oi_change_shares"] = float("nan")
    return eod, fno


def unexplained(con, registry: Registry | None = None, since: date | None = None) -> list[tuple]:
    """(symbol, ex_date, NSE previous close, stored close) where NSE's previous close differs from the stored
    close of the session before by more than TOLERANCE and the register has no event that day."""
    known = {(e.symbol, e.ex_date) for e in (registry or register()).events}
    rows = con.execute(f"""
        WITH sessions AS (
            SELECT trade_date, lag(trade_date) OVER (ORDER BY trade_date) AS before
            FROM (SELECT DISTINCT trade_date FROM clean.stock_eod_1d)),
        rows AS (
            SELECT symbol, trade_date, prev_close,
                   lag(close) OVER (PARTITION BY symbol ORDER BY trade_date) AS stored,
                   lag(trade_date) OVER (PARTITION BY symbol ORDER BY trade_date) AS stored_day
            FROM clean.stock_eod_1d
            WHERE is_fno OR symbol IN (SELECT DISTINCT symbol FROM clean.fno_stock_1d))
        SELECT symbol, trade_date, prev_close, stored FROM rows JOIN sessions USING (trade_date)
        WHERE stored_day = before AND stored > 0 AND prev_close > 0 AND abs(prev_close / stored - 1) > {TOLERANCE}
          AND trade_date >= ?
        ORDER BY trade_date, symbol""", [since or date.min]).fetchall()
    return [r for r in rows if (r[0], r[1]) not in known]
