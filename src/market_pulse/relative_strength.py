"""One relative-strength kernel for the whole app (tracker item 13; benchmark chosen by Arhaan on 14 Dec 2026).

Every number called relative strength (RS5, RS20, RS60, peer RS, the RS line, red-day resilience) is built here:

    r      = close / NSE previous close - 1        (NSE's previous close is already split-adjusted)
    rel_t  = log(1 + r_stock,t) - log(1 + r_bench,t)
    RS_h   = rel_(t-h+1) + ... + rel_t             (missing if any of the h days is missing)

The benchmark is one of two, both equal weight and rebalanced daily:
- market: the stocks that were in the F&O universe at the previous session's close and have a valid return
  today (intelligence/benchmarks.py `equal_weight`, `interval_members`);
- peers: the same over the stock's industry, else its sector, else the market, the stock itself left out
  (`benchmarks.leave_one_out`).

The rotation engine (intelligence/features.py: the RS5/RS20 columns of OI, All Stocks and the Relative Strength
tab) and the Short-term strategy (nse/signals.py) both call these functions, so one stock on one day has one RS20
everywhere. Nifty 50 is shown as context only, never as an RS benchmark. Atlas L and R come from the approved
Atlas rulebook (pinned) and are labelled "Peer strength" and "Resilience", not RS.
"""
from __future__ import annotations

import numpy as np

from market_pulse.intelligence.benchmarks import equal_weight, interval_members, leave_one_out

BENCHMARK = "equal-weight F&O market"


def market(ret, eligible):
    """[T] equal-weight market return from [T, N] returns and [T, N] universe membership at each close."""
    return equal_weight(ret, interval_members(eligible, ret))


def sector_returns(ret, eligible, matrix):
    """[T, G] equal-weight return of each group ([G, N] membership)."""
    return equal_weight(ret, interval_members(eligible, ret), matrix)


def peers(ret, eligible, industry, sector, min_peers):
    """[T, N] leave-one-out peer return and the level used (0 industry, 1 sector, 2 market, -1 none)."""
    return leave_one_out(ret, interval_members(eligible, ret), industry, sector, min_peers)


def relative(ret, bench):
    """Daily log relative return of [T, N] (or [T, G]) returns against a [T] or same-shaped benchmark."""
    bench = np.asarray(bench, dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.log1p(ret) - np.log1p(bench[:, None] if bench.ndim == 1 else bench)


def rs(rel, h):
    """RS over h sessions: the sum of the last h daily log relative returns."""
    from market_pulse.intelligence.features import window_sum  # features imports this module
    return window_sum(rel, h)


def line(rel):
    """The RS line: cumulative log relative return (a missing day adds nothing)."""
    return np.cumsum(np.where(np.isnan(rel), 0.0, rel), axis=0)
