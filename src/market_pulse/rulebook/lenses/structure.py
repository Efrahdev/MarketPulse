"""Structure and price diagnostics (build plan 5.8 and 5.11, step 18). Logged, or C8 input (CR); never live.

All prices are put on one basis first: p * exp(-L), where L is the cumulative log corporate-action factor, so a
split never looks like a crash and nothing after t is read. Volumes use q * exp(L). Ratios and comparisons
inside any window are then the same as on the basis of the window's last session.

    CR_t      = mean TR(t-19..t) / mean TR(t-79..t-20),  TR = max(H-L, |H-C_prev|, |L-C_prev|)   (C8; no direction)
    ATR % rank = percentile of ATR20/close against its own previous 250 values; inside week = last completed
                week's range inside the week before
    dry-up    = down days in the last 20 with volume and delivery both under their own prior-60 medians
    shakeout  = close back above a broken 20-session low within 3 sessions, the break made on delivery under its
                own normal; stamped on the reclaim day only, so no look-ahead
    AVWAP     = turnover / volume since the 60-session low (average traded price since the anchor, not holders'
                cost), logged as ln(close / AVWAP)
    change of character = the first close above the prior 20-session high in the 60 sessions after a 60-session
                low (provisional parameters, stated)
    red-day resilience = share of Nifty 500 days below -1% in the last 60 on which the stock beat the market
    RS new high = the relative-strength line against the tracked market at a 250-session high while price is not
    decoupling = 20-session correlation with the sector below the 60-session one while the H20 market-relative
                log return is positive
    closing behaviour = closes in the top quarter of the range (CLV >= 0.75) on days with delivery above
                expected, over 20 sessions
    unfilled gaps = up and down gaps of the last 60 sessions not yet filled by t
Every number is NaN where unknown; flags are 1.0 / 0.0 / NaN.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .delivery import log_factor

CR_SHORT, CR_LONG = 20, 60
ATR_HISTORY = 250
SHAKEOUT_LOOKBACK, SHAKEOUT_RECLAIM = 20, 3
ANCHOR = 60
RED_DAY, RED_WINDOW = -0.01, 60
RS_WINDOW = 250
CLV_TOP, CLOSE_WINDOW = 0.75, 20
GAP_WINDOW = 60
CHOCH_HIGH, CHOCH_AFTER = 20, 60

LENS_IDS = ("structure.compression_ratio", "structure.atr_rank_inside_weeks", "structure.dry_up",
            "structure.shakeout", "structure.anchored_vwap", "structure.change_of_character",
            "stock.red_day_count", "stock.rs_line_new_high", "stock.decoupling", "intraday.closing_behaviour",
            "intraday.unfilled_gaps")


def basis_free(panel):
    L = log_factor(panel.factor)
    g = np.exp(-L)
    raw = panel.raw
    return dict(open=raw["open"] * g, high=raw["high"] * g, low=raw["low"] * g, close=raw["close"] * g,
                prev_close=raw["prev_close"] * g, volume=raw["volume"] / g, turnover=raw["turnover"], L=L)


def _window(x, w):
    """[T, N] -> view [T-w+1, N, w] of windows ending at rows w-1 .. T-1."""
    return sliding_window_view(x, w, axis=0)


def true_range(b):
    h, l, pc = b["high"], b["low"], b["prev_close"]
    with np.errstate(invalid="ignore"):
        return np.fmax.reduce([h - l, np.abs(h - pc), np.abs(l - pc)]) * np.where(
            np.isfinite(h) & np.isfinite(l) & np.isfinite(pc), 1.0, np.nan)


def compression_ratio(tr, short=CR_SHORT, long=CR_LONG):
    T, N = tr.shape
    out = np.full((T, N), np.nan)
    w = short + long
    if T < w:
        return out
    W = _window(tr, w)                            # windows ending at t = w-1 ..
    num = W[..., long:].mean(axis=-1)
    den = W[..., :long].mean(axis=-1)
    with np.errstate(invalid="ignore", divide="ignore"):
        out[w - 1:] = np.where(den > 0, num / den, np.nan)
    return out


def compression_before(cr, surprise, window=20):
    """Fix 4 (outside review): CR measured on the session just before the delivery window starts.

    The delivery window at t is the last `window` sessions with a known delivery surprise (the ED20 window). CR_t
    covers t-79..t, so it overlaps the very days whose delivery is judged; this value is CR at the session before
    the first of those days, so the compression is known to come first. A separate feature from CR_t, which
    still answers the joint question "compressed and accumulating now". NaN where the window or CR is unknown."""
    cr = np.asarray(cr, float)
    known = np.isfinite(np.asarray(surprise, float))
    T, N = cr.shape
    out = np.full((T, N), np.nan)
    t_all = np.arange(T)
    for j in range(N):
        rows = np.flatnonzero(known[:, j])
        if rows.size < window:
            continue
        k = np.searchsorted(rows, t_all, side="right")           # known rows <= t
        ok = k >= window
        start = rows[k[ok] - window]
        prev = start - 1
        good = prev >= 0
        tt = t_all[ok][good]
        out[tt, j] = cr[prev[good], j]
    return out


def own_percentile(x, history=ATR_HISTORY):
    """Mid-rank percentile of x_t against its own previous `history` values (all finite), 0..100."""
    T, N = x.shape
    out = np.full((T, N), np.nan)
    if T <= history:
        return out
    W = _window(x, history + 1)                   # last element is x_t
    past, cur = W[..., :-1], W[..., -1]
    ok = np.isfinite(W).all(axis=-1)
    below = (past < cur[..., None]).sum(axis=-1)
    equal = (past == cur[..., None]).sum(axis=-1)
    out[history:] = np.where(ok, 100.0 * (below + 0.5 * equal) / history, np.nan)
    return out


def _rolling_median_prior(x, w):
    """Median of x over rows t-w..t-1 (all finite), NaN otherwise."""
    T, N = x.shape
    out = np.full((T, N), np.nan)
    if T <= w:
        return out
    W = _window(x, w)[:-1]                        # windows ending at t-1 for t = w ..
    ok = np.isfinite(W).all(axis=-1)
    out[w:] = np.where(ok, np.median(W, axis=-1), np.nan)
    return out


@dataclass
class Structure:
    true_range: np.ndarray
    compression_ratio: np.ndarray
    atr_pct: np.ndarray
    atr_pct_rank: np.ndarray
    inside_week: np.ndarray
    dry_up_days: np.ndarray
    down_days: np.ndarray
    shakeout: np.ndarray
    avwap_distance: np.ndarray
    change_of_character: np.ndarray
    red_days: np.ndarray
    red_day_beats: np.ndarray
    red_day_share: np.ndarray
    rs_new_high: np.ndarray
    decoupling: np.ndarray
    strong_closes: np.ndarray
    unfilled_up_gaps: np.ndarray
    unfilled_down_gaps: np.ndarray


def _flag(cond, known):
    return np.where(known, cond.astype(float), np.nan)


def measure(panel, *, delivery=None, market_return=None, index_return=None, sector_return=None,
            h20_relative=None) -> Structure:
    """`delivery`: lenses.delivery.Delivery (for dry-up, shakeout and closing behaviour); market_return [T, N]
    the leave-one-out tracked market return; index_return [T] the Nifty 500 one-session return; sector_return
    [T, N] the leave-one-out sector return; h20_relative [T, N] the H20 market-relative log return."""
    b = basis_free(panel)
    T, N = b["close"].shape
    o, h, l, c, v = b["open"], b["high"], b["low"], b["close"], b["volume"]
    r = np.asarray(panel.ret, float)
    tr = true_range(b)
    cr = compression_ratio(tr)
    # ATR % and its own rank
    atr = np.full((T, N), np.nan)
    if T >= CR_SHORT:
        W = _window(tr, CR_SHORT)
        atr[CR_SHORT - 1:] = W.mean(axis=-1)
    with np.errstate(invalid="ignore", divide="ignore"):
        atr_pct = atr / c
    rank = own_percentile(atr_pct)
    inside = _inside_weeks(panel.sessions, h, l)
    # dry-up: down days with volume and delivery under their own prior-60 medians
    with np.errstate(divide="ignore", invalid="ignore"):
        lv = np.log(v)
    vol_norm = lv - _rolling_median_prior(lv, 60)
    dn = delivery.vs_own_normal if delivery is not None else np.full((T, N), np.nan)
    down = r < 0
    known_day = np.isfinite(r) & np.isfinite(vol_norm) & np.isfinite(dn)
    dry = down & (vol_norm < 0) & (dn < 0)
    dry_days = _rolling_count(dry, known_day, 20)
    down_days = _rolling_count(down, np.isfinite(r), 20)
    shake = _shakeout(l, c, dn)
    avwap = _avwap(l, c, v, b["turnover"])
    choch = _change_of_character(h, l, c)
    red_n, red_beat, red_share = _red_days(r, market_return, index_return)
    rs_hi = _rs_new_high(r, market_return, c)
    dec = _decoupling(r, sector_return, h20_relative)
    with np.errstate(invalid="ignore", divide="ignore"):
        clv = np.where(h > l, (c - l) / (h - l), np.nan)
    sur = delivery.surprise if delivery is not None else np.full((T, N), np.nan)
    strong = (clv >= CLV_TOP) & (sur > 0)
    strong_n = _rolling_count(strong, np.isfinite(clv) & np.isfinite(sur), CLOSE_WINDOW)
    up_g, dn_g = _unfilled_gaps(h, l)
    return Structure(tr, cr, atr_pct, rank, inside, dry_days, down_days, shake, avwap, choch, red_n, red_beat,
                     red_share, rs_hi, dec, strong_n, up_g, dn_g)


def _rolling_count(cond, known, w):
    T, N = cond.shape
    out = np.full((T, N), np.nan)
    if T < w:
        return out
    C = _window(np.where(known, cond, False).astype(float), w).sum(axis=-1)
    K = _window(known.astype(float), w).sum(axis=-1)
    out[w - 1:] = np.where(K == w, C, np.nan)
    return out


def _inside_weeks(sessions, h, l):
    """1.0 when the last completed week (before t's own week) sat inside the week before it."""
    T, N = h.shape
    weeks = [d.isocalendar()[:2] for d in sessions]
    starts = [0] + [t for t in range(1, T) if weeks[t] != weeks[t - 1]]
    bounds = list(zip(starts, starts[1:] + [T]))
    wh = np.array([np.max(h[a:z], axis=0) if np.isfinite(h[a:z]).all() else np.full(N, np.nan)
                   for a, z in bounds]) if bounds else np.empty((0, N))
    wl = np.array([np.min(l[a:z], axis=0) if np.isfinite(l[a:z]).all() else np.full(N, np.nan)
                   for a, z in bounds]) if bounds else np.empty((0, N))
    out = np.full((T, N), np.nan)
    for k, (a, z) in enumerate(bounds):
        if k < 2:
            continue
        p, q = k - 1, k - 2                       # last completed week and the one before it
        known = np.isfinite(wh[p]) & np.isfinite(wh[q])
        flag = (wh[p] <= wh[q]) & (wl[p] >= wl[q])
        out[a:z] = np.where(known, flag.astype(float), np.nan)
    return out


def _shakeout(l, c, dn):
    """Stamped at the reclaim session t: some break session k in t-3..t-1 had low_k under the minimum low of
    k-20..k-1 with delivery under its own normal, and t is the first close back above that broken level."""
    T, N = l.shape
    out = np.full((T, N), np.nan)
    w = SHAKEOUT_LOOKBACK
    if T <= w + 1:
        return out
    prior_min = np.full((T, N), np.nan)
    W = _window(l, w)[:-1]
    prior_min[w:] = np.where(np.isfinite(W).all(axis=-1), W.min(axis=-1), np.nan)
    with np.errstate(invalid="ignore"):
        brk = (l < prior_min) & (dn < 0)
    brk_known = np.isfinite(prior_min) & np.isfinite(l) & np.isfinite(dn)
    for t in range(w + SHAKEOUT_RECLAIM, T):
        res = np.zeros(N, dtype=bool)
        known = np.isfinite(c[t]).copy()
        for k in range(t - SHAKEOUT_RECLAIM, t):
            known &= brk_known[k] & np.isfinite(c[k])
            lvl = prior_min[k]
            first = c[t] > lvl
            for m in range(k + 1, t):             # not already reclaimed before t
                first &= ~(c[m] > lvl)
            res |= brk[k] & first
        out[t] = np.where(known, res.astype(float), np.nan)
    return out


def _cum(x):
    ok = np.isfinite(x)
    return (np.vstack([np.zeros((1, x.shape[1])), np.cumsum(np.where(ok, x, 0.0), axis=0)]),
            np.vstack([np.zeros((1, x.shape[1])), np.cumsum(ok, axis=0)]))


def _avwap(l, c, v, turnover):
    """ln(close_t / (turnover / volume summed from the 60-session low to t)); every day in the span known."""
    T, N = l.shape
    out = np.full((T, N), np.nan)
    if T < ANCHOR:
        return out
    CT, KT = _cum(turnover)
    CV, KV = _cum(v)
    cols = np.arange(N)
    W = _window(l, ANCHOR)
    ok_all = np.isfinite(W).all(axis=-1)
    a_all = np.argmin(np.where(np.isfinite(W), W, np.inf), axis=-1)
    for t in range(ANCHOR - 1, T):
        i = t - ANCHOR + 1
        a = a_all[i] + i
        n = t - a + 1
        tv = CT[t + 1, cols] - CT[a, cols]
        vv = CV[t + 1, cols] - CV[a, cols]
        full = (KT[t + 1, cols] - KT[a, cols] == n) & (KV[t + 1, cols] - KV[a, cols] == n)
        good = ok_all[i] & full & (vv > 0) & np.isfinite(c[t])
        with np.errstate(invalid="ignore", divide="ignore"):
            out[t] = np.where(good, np.log(c[t] / np.where(vv > 0, tv / np.where(vv > 0, vv, 1.0), np.nan)), np.nan)
    return out


def _change_of_character(h, l, c):
    """1.0 at t when t is the first close above the prior 20-session high since the 60-session low."""
    T, N = h.shape
    out = np.full((T, N), np.nan)
    if T < CHOCH_AFTER + CHOCH_HIGH:
        return out
    prior_high = np.full((T, N), np.nan)
    Wh = _window(h, CHOCH_HIGH)[:-1]
    prior_high[CHOCH_HIGH:] = np.where(np.isfinite(Wh).all(axis=-1), Wh.max(axis=-1), np.nan)
    with np.errstate(invalid="ignore"):
        brk = c > prior_high
    known = np.isfinite(c) & np.isfinite(prior_high)
    cnt = np.vstack([np.zeros((1, N)), np.cumsum(brk, axis=0)])       # cnt[k+1] = breaks in rows 0..k
    kn = np.vstack([np.zeros((1, N)), np.cumsum(known, axis=0)])
    cols = np.arange(N)
    Wl = _window(l, CHOCH_AFTER)
    okl = np.isfinite(Wl).all(axis=-1)
    low_at = np.argmin(np.where(np.isfinite(Wl), Wl, np.inf), axis=-1)
    for t in range(CHOCH_AFTER + CHOCH_HIGH - 1, T):
        i = t - CHOCH_AFTER + 1
        a = low_at[i] + i
        span = t - a                               # rows a+1 .. t
        all_known = (kn[t + 1, cols] - kn[a + 1, cols]) == span
        none_before = (cnt[t, cols] - cnt[a + 1, cols]) == 0           # no break in a+1 .. t-1
        res = brk[t] & none_before & (a < t)
        out[t] = np.where(okl[i] & all_known, res.astype(float), np.nan)
    return out


def _red_days(r, market, index):
    T, N = r.shape
    nan = np.full((T, N), np.nan)
    if market is None or index is None:
        return nan, nan.copy(), nan.copy()
    idx = np.asarray(index, float)
    red = (idx < RED_DAY)[:, None] & np.isfinite(idx)[:, None]
    beat = red & (r > market)
    known = np.isfinite(idx)[:, None] & (~red | (np.isfinite(r) & np.isfinite(market)))
    n = _rolling_count(np.broadcast_to(red, (T, N)).copy(), known, RED_WINDOW)
    k = _rolling_count(beat, known, RED_WINDOW)
    with np.errstate(invalid="ignore", divide="ignore"):
        share = np.where(n > 0, k / n, np.nan)
    return n, k, share


def _rs_new_high(r, market, c):
    T, N = r.shape
    out = np.full((T, N), np.nan)
    if market is None or T < RS_WINDOW:
        return out
    with np.errstate(invalid="ignore"):
        d = np.log1p(r) - np.log1p(market)
    W = _window(d, RS_WINDOW)                     # the 250 relative log returns ending at t
    ok = np.isfinite(W).all(axis=-1)
    rs = np.cumsum(np.where(np.isfinite(W), W, 0.0), axis=-1)          # RS line relative to t-250
    rs_high = rs[..., -1] >= rs[..., :-1].max(axis=-1) - 1e-15
    rs_high &= rs[..., -1] > 0                    # above its start as well
    Cw = _window(c, RS_WINDOW)
    okc = np.isfinite(Cw).all(axis=-1)
    price_high = Cw[..., -1] >= Cw[..., :-1].max(axis=-1)
    out[RS_WINDOW - 1:] = np.where(ok & okc, (rs_high & ~price_high).astype(float), np.nan)
    return out


def _corr(a, b):
    am, bm = a.mean(axis=-1, keepdims=True), b.mean(axis=-1, keepdims=True)
    da, db = a - am, b - bm
    den = np.sqrt((da * da).sum(axis=-1) * (db * db).sum(axis=-1))
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 0, (da * db).sum(axis=-1) / den, np.nan)


def _decoupling(r, sector, h20):
    T, N = r.shape
    out = np.full((T, N), np.nan)
    if sector is None or h20 is None or T < 60:
        return out
    Ra, Sa = _window(r, 60), _window(np.asarray(sector, float), 60)
    ok = np.isfinite(Ra).all(axis=-1) & np.isfinite(Sa).all(axis=-1)
    c60 = _corr(Ra, Sa)
    c20 = _corr(Ra[..., -20:], Sa[..., -20:])
    hh = np.asarray(h20, float)[59:]
    known = ok & np.isfinite(c60) & np.isfinite(c20) & np.isfinite(hh)
    out[59:] = np.where(known, ((c20 < c60) & (hh > 0)).astype(float), np.nan)
    return out


def _unfilled_gaps(h, l):
    """Counts at t of up gaps (low_k > high_k-1) and down gaps (high_k < low_k-1) made in the last 60 sessions
    and not filled by any later session up to t."""
    T, N = h.shape
    up = np.full((T, N), np.nan)
    dn = np.full((T, N), np.nan)
    gap_up = np.zeros((T, N), bool)
    gap_dn = np.zeros((T, N), bool)
    gap_up[1:] = l[1:] > h[:-1]
    gap_dn[1:] = h[1:] < l[:-1]
    for t in range(GAP_WINDOW, T):
        lo = t - GAP_WINDOW + 1
        ok = np.isfinite(h[lo - 1:t + 1]).all(axis=0) & np.isfinite(l[lo - 1:t + 1]).all(axis=0)
        cu = np.zeros(N)
        cd = np.zeros(N)
        for k in range(lo, t + 1):
            if k < t:
                later_low = l[k + 1:t + 1].min(axis=0)
                later_high = h[k + 1:t + 1].max(axis=0)
            else:
                later_low = np.full(N, np.inf)
                later_high = np.full(N, -np.inf)
            cu += gap_up[k] & (later_low > h[k - 1])
            cd += gap_dn[k] & (later_high < l[k - 1])
        up[t] = np.where(ok, cu, np.nan)
        dn[t] = np.where(ok, cd, np.nan)
    return up, dn
