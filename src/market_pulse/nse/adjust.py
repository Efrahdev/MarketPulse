"""Split- and bonus-adjusted daily history for the end-of-day strategy (tracker item 15, plan step A2).

The register of corporate actions is the one Atlas uses (intelligence/corporate_actions.py, REGISTER): explicit,
evidence-backed events, never inferred from prices. Returns come from the one price kernel
(market_pulse/price_kernel.py); this module restates levels and quantities with the kernel's rules.

- share_count (split, bonus): every row of the stock before the ex-date is restated in the share terms of the
  cut-off (default: the last day of the data). Prices (open, high, low, close, last, previous close, VWAP, near
  futures close, option walls) are multiplied by the price factor (1:2 split = 1/2); quantities (volume, delivery,
  open interest, futures volume, MWPL) are divided by it. Turnover, percentages and ratios do not change. On the
  ex-date the futures OI change is unknown (NSE may report it against the old share count), so it is left empty
  for that one day. An action after the cut-off is not applied: a replay sees the prices of its own day.
- complex (demerger and the like), and a basis break the kernel found (an unknown previous-close basis): the
  stock's rows before that day are dropped, so no look-back spans prices that cannot be compared. The stock
  starts again like a new listing.
- verified_extreme: a real price move, nothing to restate.

`unexplained(con)` lists previous-close jumps with no register entry, for the pipeline's checks.
"""
from __future__ import annotations

from datetime import date

import pandas as pd

from market_pulse import price_kernel
from market_pulse.intelligence.corporate_actions import REGISTER, Registry

PRICES = ("open", "high", "low", "close", "last", "prev_close", "vwap")
QUANTITIES = ("volume", "delivery_qty")
FNO_PRICES = ("near_close", "top_call_oi_strike", "top_put_oi_strike")
FNO_QUANTITIES = ("fut_oi_shares", "fut_oi_near_shares", "fut_oi_next_shares", "fut_oi_far_shares",
                  "fut_oi_change_shares", "fut_volume_shares", "call_oi_shares", "put_oi_shares", "mwpl_shares",
                  "combined_oi_shares")
TOLERANCE = 0.02  # a previous-close jump this large with no register entry is reported (intelligence/reference.py)


def register(path=REGISTER) -> Registry:
    """The register, read again only when its file changes (price_kernel.register)."""
    return price_kernel.register(path)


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


def _drop_before(frame, restart):
    if frame.empty or not restart:
        return frame
    days = pd.to_datetime(frame["trade_date"]).dt.date
    keep = pd.Series(True, index=frame.index)
    for symbol, day in restart.items():
        keep &= ~((frame["symbol"] == symbol) & (days < day))
    return frame[keep]


def _last_day(*frames):
    days = [pd.Timestamp(f["trade_date"].max()).date() for f in frames if not f.empty]
    return max(days) if days else date.max


def apply(eod: pd.DataFrame, fno: pd.DataFrame, registry: Registry | None = None, cutoff: date | None = None,
          breaks: dict | None = None):
    """(eod, fno) restated in the share terms of `cutoff` (default: the last day of the data). Rows keep their
    order and columns. `breaks`: {symbol: [days]} basis breaks from the price kernel (Returns.break_days)."""
    registry = registry or register()
    cutoff = cutoff or _last_day(eod, fno)
    events = tuple(e for e in registry.events if e.ex_date <= cutoff)
    restart = price_kernel.restart_dates(cutoff, registry, breaks)
    eod = _drop_before(eod, restart)
    fno = _drop_before(fno, restart)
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


def unrecorded_moves(con, sessions: int = 90, registry: Registry | None = None) -> list[tuple]:
    """(symbol, day, move) of F&O stocks over the last `sessions` analysis sessions whose move beyond 25% has no
    register entry: the price kernel keeps it out of every calculation (a split NSE did not re-base looks the same
    as a crash) until the register records it."""
    days = [r[0] for r in con.execute("""SELECT trade_date FROM ref.trading_day WHERE use_in_analysis
                                         ORDER BY trade_date DESC LIMIT ?""", [sessions]).fetchall()]
    if not days:
        return []
    symbols = [r[0] for r in con.execute("""
        SELECT DISTINCT symbol FROM clean.stock_eod_1d
        WHERE trade_date >= ? AND (is_fno OR symbol IN (SELECT DISTINCT symbol FROM clean.fno_stock_1d))
        ORDER BY symbol""", [min(days)]).fetchall()]
    k = price_kernel.load(con, symbols, min(days), max(days), registry or register())
    return [(k.symbols[j], k.sessions[i], float(k.move[i, j]))
            for i, j in zip(*((k.reason == "unverified_extreme").nonzero()))]
