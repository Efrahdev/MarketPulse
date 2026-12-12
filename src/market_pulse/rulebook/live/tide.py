"""Layer 1, the tide: the stress-regime cap of R6 (live).

Stress regime on the evening of session t: the Nifty 500 closes below its 200-session simple average (the 200
analysis sessions ending at t) AND its 20-session volatility is above its own 80th percentile of the past two
years. 20-session volatility = sample standard deviation (ddof 1) of the 20 daily log returns ending at t; the
percentile is taken, by linear interpolation, over the 500 values of that volatility on the 500 sessions before
t (today excluded, so today cannot raise its own bar). While stressed, allowed gross exposure is at most 30%.

Every window needs complete data; otherwise the regime is "unknown". An unknown regime cannot lift a risk cap,
so the portfolio applies the 30% cap on an unknown evening and logs why (`cap()`).
"""
from __future__ import annotations

import numpy as np

LIVE_INPUTS = ("tide.stress_regime",)

INDEX = "Nifty 500"
SMA = 200
VOL_WINDOW = 20
VOL_HISTORY = 500
VOL_QUANTILE = 0.80
STRESS_CAP = 0.30


def rolling_vol(close) -> np.ndarray:
    c = np.asarray(close, dtype=float)
    out = np.full(c.shape, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        lr = np.full(c.shape, np.nan)
        lr[1:] = np.log(c[1:] / c[:-1])
    for t in range(VOL_WINDOW, len(c)):
        w = lr[t - VOL_WINDOW + 1:t + 1]
        if np.isfinite(w).all():
            out[t] = np.std(w, ddof=1)
    return out


def stress_regime(close) -> dict:
    """[T] arrays: state ('stress' | 'calm' | 'unknown'), sma, vol, threshold, reason."""
    c = np.asarray(close, dtype=float)
    T = len(c)
    sma = np.full(T, np.nan)
    for t in range(SMA - 1, T):
        w = c[t - SMA + 1:t + 1]
        if np.isfinite(w).all():
            sma[t] = w.mean()
    vol = rolling_vol(c)
    thr = np.full(T, np.nan)
    for t in range(VOL_HISTORY, T):
        w = vol[t - VOL_HISTORY:t]
        if np.isfinite(w).all():
            thr[t] = np.quantile(w, VOL_QUANTILE, method="linear")
    state = np.full(T, "unknown", dtype=object)
    reason = np.full(T, None, dtype=object)
    for t in range(T):
        if not np.isfinite(c[t]):
            reason[t] = "no Nifty 500 close"
        elif not np.isfinite(sma[t]):
            reason[t] = "fewer than 200 complete sessions"
        elif not np.isfinite(vol[t]):
            reason[t] = "20-session volatility incomplete"
        elif not np.isfinite(thr[t]):
            reason[t] = "fewer than 500 complete volatility values"
        else:
            state[t] = "stress" if (c[t] < sma[t] and vol[t] > thr[t]) else "calm"
    return dict(state=state, sma=sma, vol=vol, threshold=thr, reason=reason)


def cap(state: str) -> tuple[float, str]:
    """(cap on gross exposure, why) for one evening's regime state."""
    if state == "calm":
        return 1.0, "calm"
    if state == "stress":
        return STRESS_CAP, "stress regime"
    return STRESS_CAP, "stress regime unknown: cap applied"


def load_index(con, sessions, name: str = INDEX) -> np.ndarray:
    """Index close on each of `sessions` (analysis sessions, oldest first); NaN where not published."""
    if not sessions:
        return np.zeros(0)
    rows = dict(con.execute("SELECT trade_date, close FROM clean.index_eod_1d WHERE index_name = ? "
                            "AND trade_date BETWEEN ? AND ?", [name, sessions[0], sessions[-1]]).fetchall())
    return np.array([rows.get(d, np.nan) if rows.get(d) is not None else np.nan for d in sessions], dtype=float)
