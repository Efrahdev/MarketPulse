"""L1 universe membership: which tracked stocks may enter calculations on each session.

A stock is eligible on session t when all hold (config/rotation_model.json "eligibility"):
  - it is in config/universe.json and NSE published a valid close for it (quality.panel_checks);
  - price >= min_price;
  - median turnover of the previous `liquidity_lookback` completed sessions (at least `min_history` of them)
    >= min_median_turnover_rs (sessions before t only: today's turnover cannot make a stock eligible today);
  - at least `min_history` valid sessions up to t.
Every rule uses only rows <= t, so membership on a past session is what was knowable then.
"""
from __future__ import annotations

import warnings

import numpy as np

from .settings import model

REASONS = ("eligible", "no_valid_close", "price_below_minimum", "turnover_below_minimum", "short_history")


def trailing_median(values, window, *, include_current=False, min_count=None):
    """Median of the `window` rows before t (or ending at t), per column; NaN with too few values."""
    T, N = values.shape
    out = np.full((T, N), np.nan)
    min_count = min_count or max(1, window // 2)
    for t in range(T):
        end = t + 1 if include_current else t
        start = max(0, end - window)
        if end - start <= 0:
            continue
        block = values[start:end]
        enough = np.sum(~np.isnan(block), axis=0) >= min_count
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            med = np.nanmedian(block, axis=0)
        out[t] = np.where(enough, med, np.nan)
    return out


def membership(panel, valid, settings=None):
    """(eligible [T, N] bool, reason [T, N] index into REASONS, median turnover [T, N])."""
    settings = settings or model()
    rules = settings["eligibility"]
    lookback = settings["benchmarks"]["liquidity_lookback"]
    turnover = panel.turnover.copy()
    if panel.provisional:
        turnover[-1] = np.nan  # a part-day turnover never enters a full-day median
    # median of up to `lookback` previous sessions, at least `min_history` of them
    median_turnover = trailing_median(turnover, lookback, min_count=rules["min_history"])
    history = np.cumsum(valid, axis=0)
    with np.errstate(invalid="ignore"):
        price_ok = panel.close >= rules["min_price"]
        liquid = median_turnover >= rules["min_median_turnover_rs"]
    seasoned = history >= rules["min_history"]
    reason = np.zeros(valid.shape, dtype=np.int8)
    reason[~seasoned] = 4
    reason[~liquid] = 3
    reason[~price_ok] = 2
    reason[~valid] = 1
    eligible = reason == 0
    return eligible, reason, median_turnover


def store(conn, panel, eligible, reason, sessions=None):
    """Write membership rows for `sessions` (default: every completed session in the panel)."""
    from .reference import configured_universe
    configured = set(configured_universe())
    rows = []
    for i, day in enumerate(panel.sessions):
        if panel.provisional and i == panel.T - 1:
            continue
        if sessions is not None and day not in sessions:
            continue
        for j, symbol in enumerate(panel.symbols):
            rows.append((day, symbol, symbol in configured, not np.isnan(panel.close[i, j]), bool(panel.fno[i, j]),
                         bool(eligible[i, j]), REASONS[reason[i, j]]))
    if not rows:
        return 0
    days = sorted({r[0] for r in rows})
    conn.execute("DELETE FROM intel.universe_membership WHERE trade_date IN (SELECT unnest(?::DATE[]))", [days])
    cols = [list(c) for c in zip(*rows)]
    conn.execute("""INSERT INTO intel.universe_membership
        SELECT unnest(?::DATE[]), unnest(?::VARCHAR[]), unnest(?::BOOLEAN[]), unnest(?::BOOLEAN[]),
               unnest(?::BOOLEAN[]), unnest(?::BOOLEAN[]), unnest(?::VARCHAR[])""", cols)
    return len(rows)
