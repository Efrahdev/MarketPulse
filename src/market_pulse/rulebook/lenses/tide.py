"""Layer 1 logged tide lenses (never decide the order sheet).

  tide.breadth_50dma       share of the universe whose adjusted close is above its 50-session average
  tide.fno_breadth         the same for F&O stocks, above the 50- and the 200-session average
  tide.new_highs_lows      stocks at a 250-session closing high minus stocks at a 250-session closing low
  tide.india_vix           India VIX close and its percentile among the previous 500 sessions
  tide.fii_index_futures   FII index-futures long ratio: longs / (longs + shorts) in contracts (unit-free, so a
                           lot-size change does not bias it)

Every average and extreme needs a complete window; a stock without one is left out of both numerator and
denominator, and the denominator is returned with the share.
"""
from __future__ import annotations

import numpy as np

LENSES = ("tide.breadth_50dma", "tide.fno_breadth", "tide.new_highs_lows", "tide.india_vix",
          "tide.fii_index_futures")


def rolling_mean(x, w):
    x = np.asarray(x, dtype=float)
    out = np.full(x.shape, np.nan)
    for t in range(w - 1, len(x)):
        block = x[t - w + 1:t + 1]
        ok = np.isfinite(block).all(axis=0)
        out[t, ok] = block[:, ok].mean(axis=0)
    return out


def breadth(adj_close, mask, window=50):
    """([T] share above the average, [T] denominator)."""
    avg = rolling_mean(adj_close, window)
    ok = mask & np.isfinite(avg) & np.isfinite(adj_close)
    with np.errstate(invalid="ignore"):
        above = ok & (adj_close > avg)
    n = ok.sum(axis=1)
    share = np.where(n > 0, above.sum(axis=1) / np.maximum(n, 1), np.nan)
    return share, n


def new_highs_lows(adj_close, mask, window=250):
    c = np.asarray(adj_close, dtype=float)
    T, N = c.shape
    net = np.full(T, np.nan)
    n = np.zeros(T, dtype=int)
    for t in range(window - 1, T):
        block = c[t - window + 1:t + 1]
        ok = mask[t] & np.isfinite(block).all(axis=0)
        if not ok.any():
            continue
        hi = block[:, ok].max(axis=0)
        lo = block[:, ok].min(axis=0)
        net[t] = int((c[t, ok] >= hi).sum()) - int((c[t, ok] <= lo).sum())
        n[t] = int(ok.sum())
    return net, n


def own_percentile(x, history=500):
    """100 x (count strictly below + half the ties) / history over the previous `history` values."""
    x = np.asarray(x, dtype=float)
    out = np.full(x.shape, np.nan)
    for t in range(history, len(x)):
        w = x[t - history:t]
        if np.isfinite(w).all() and np.isfinite(x[t]):
            out[t] = 100.0 * ((w < x[t]).sum() + 0.5 * (w == x[t]).sum()) / history
    return out


def fii_long_ratio(con, sessions):
    rows = {d: (lo, sh) for d, lo, sh in con.execute(
        "SELECT trade_date, long_contracts, short_contracts FROM clean.participant_position_1d "
        "WHERE participant = 'FII' AND measure = 'oi' AND instrument = 'future_index' "
        "AND trade_date BETWEEN ? AND ?", [sessions[0], sessions[-1]]).fetchall()} if sessions else {}
    out = np.full(len(sessions), np.nan)
    for i, d in enumerate(sessions):
        lo, sh = rows.get(d, (None, None))
        if lo is not None and sh is not None and lo + sh > 0:
            out[i] = lo / (lo + sh)
    return out
