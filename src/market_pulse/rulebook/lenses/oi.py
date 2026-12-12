"""Open-interest lenses (build plan 5.10, step 20). C9 input or logged; never in the live path. F&O stocks only.

All OI is in shares, summed over every live expiry, so lot-size revisions and the monthly roll do not create
false moves. Shares are put on one basis with q * exp(L) (L = cumulative log corporate-action factor), so a
split that doubles OI shares is not a build-up. Prices use p * exp(-L).

    Daily state from the underlying's return and the OI change, named for what is observed (fix 6, outside review,
    12 Dec 2026: "long build-up" and the like are market conventions that guess who traded; aggregate OI cannot
    say). price_up_oi_up (rising-price expansion), price_down_oi_up (falling-price expansion), price_up_oi_down
    (rising-price contraction), price_down_oi_down (falling-price contraction), flat (both known, either one
    exactly unchanged: no direction established), None (unknown: insufficient qualified data). The conventional
    names are kept only as a lookup for display (CONVENTIONAL). Expiry days, lot-revision days and ban days are
    flagged.
    N20_t  = rising-price expansion days - falling-price expansion days over t-19..t  (all 20 known)
    SM_t   = ln(O_t / O_s0) - mean over the previous 3 series of ln(O_{s-j, k} / O_{s-j, 0}), where s0 is the
             first session of the current series and k the sessions since it (C9 needs SM > 0, ranks by N20)
    U20, D20 = sums of the stock's returns over the last 20 sessions on OI-rising and on OI-falling days
             (two sums, never a ratio)
    next-month share, series-matched = next-month OI / total OI on the k-th session, minus the same k's mean
             over the previous 3 series
    crowding = OI percentile against the prior 250 sessions (mid-rank), MWPL used %, ban flag
    HI10   = sum of OI changes over the sum of futures volume (shares), 10 sessions
    OI-expansion price reference = sum of P_k max(dO_k, 0) / sum of max(dO_k, 0) over 60 sessions, logged as
             ln(close / reference): the prices at which net OI grew, not anyone's cost; no rule uses it
A series runs from the session after one stock-futures expiry to the next expiry, inclusive.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .delivery import log_factor

COUNT_WINDOW, QUALITY_WINDOW, INTENSITY_WINDOW, REFERENCE_WINDOW, CROWD_HISTORY = 20, 20, 10, 60, 250
PREVIOUS_SERIES = 3
LB, SB, SC, LU = "price_up_oi_up", "price_down_oi_up", "price_up_oi_down", "price_down_oi_down"
FLAT = "flat"
CONVENTIONAL = {LB: "long build-up", SB: "short build-up", SC: "short covering", LU: "long unwinding"}

LENS_IDS = ("oi.buildup_class", "oi.positioning_count_20", "oi.series_matched_change", "oi.quality_of_move",
            "oi.next_month_share", "oi.crowding", "oi.holding_intensity_10", "oi.expansion_price_reference")


@dataclass
class Futures:
    """Per-session F&O inputs on the panel's rows and columns (NaN where the stock had no futures)."""
    oi: np.ndarray             # total futures OI, shares, all expiries
    oi_next: np.ndarray        # next-month OI, shares
    volume: np.ndarray         # futures volume, shares
    lot: np.ndarray            # lot size
    mwpl_used: np.ndarray      # %
    ban: np.ndarray            # bool
    expiries: tuple            # stock-futures expiry dates, sorted


@dataclass
class OI:
    change: np.ndarray
    cls: np.ndarray            # object: LB / SB / SC / LU / None
    expiry_day: np.ndarray     # [T] bool
    lot_revision: np.ndarray   # bool
    ban: np.ndarray            # bool
    n20: np.ndarray
    series_day: np.ndarray     # [T] k, sessions since the series start (0 = first session); -1 unknown
    sm: np.ndarray
    up_sum: np.ndarray         # U20
    down_sum: np.ndarray       # D20
    next_share_matched: np.ndarray
    oi_percentile: np.ndarray
    mwpl_used: np.ndarray
    hi10: np.ndarray
    reference_distance: np.ndarray


def series_index(sessions, expiries):
    """([T] series number, [T] day in series): series j holds the sessions after expiry j-1 up to expiry j."""
    sid = np.full(len(sessions), -1)
    day = np.full(len(sessions), -1)
    ex = sorted(expiries)
    if not ex:
        return sid, day
    j = 0
    for t, d in enumerate(sessions):
        while j < len(ex) and ex[j] < d:
            j += 1
        if j >= len(ex):
            break
        sid[t] = j
    first = {}
    for t in range(len(sessions)):
        if sid[t] < 0:
            continue
        if sid[t] not in first:
            # the series' first session is in the panel only if the row before lies on or before the last expiry
            prev = ex[sid[t] - 1] if sid[t] > 0 else None
            first[sid[t]] = t if (prev is not None and t > 0 and sessions[t - 1] <= prev) else None
        if first[sid[t]] is not None:
            day[t] = t - first[sid[t]]
    return sid, day


def _count(cond, known, w):
    T, N = cond.shape
    out = np.full((T, N), np.nan)
    if T < w:
        return out
    C = sliding_window_view(np.where(known, cond, False).astype(float), w, axis=0).sum(axis=-1)
    K = sliding_window_view(known.astype(float), w, axis=0).sum(axis=-1)
    out[w - 1:] = np.where(K == w, C, np.nan)
    return out


def _sum(x, w):
    T, N = x.shape
    out = np.full((T, N), np.nan)
    if T < w:
        return out
    W = sliding_window_view(x, w, axis=0)
    out[w - 1:] = np.where(np.isfinite(W).all(axis=-1), W.sum(axis=-1), np.nan)
    return out


def measure(panel, fut: Futures) -> OI:
    T, N = panel.T, panel.N
    L = log_factor(panel.factor)
    g = np.exp(L)
    O = np.asarray(fut.oi, float) * g
    Onext = np.asarray(fut.oi_next, float) * g
    FV = np.asarray(fut.volume, float) * g
    r = np.asarray(panel.ret, float)
    price = np.asarray(panel.raw["close"], float) * np.exp(-L)
    dO = np.full((T, N), np.nan)
    dO[1:] = O[1:] - O[:-1]
    cls = np.full((T, N), None, dtype=object)
    with np.errstate(invalid="ignore"):
        cls[np.isfinite(dO) & np.isfinite(r) & ((dO == 0) | (r == 0))] = FLAT
        cls[(dO > 0) & (r > 0)] = LB
        cls[(dO > 0) & (r < 0)] = SB
        cls[(dO < 0) & (r > 0)] = SC
        cls[(dO < 0) & (r < 0)] = LU
    known = np.isfinite(dO) & np.isfinite(r)
    n20 = _count(cls == LB, known, COUNT_WINDOW) - _count(cls == SB, known, COUNT_WINDOW)
    expiry_set = set(fut.expiries)
    expiry_day = np.array([d in expiry_set for d in panel.sessions])
    lot = np.asarray(fut.lot, float)
    lot_rev = np.zeros((T, N), bool)
    with np.errstate(invalid="ignore"):
        lot_rev[1:] = np.isfinite(lot[1:]) & np.isfinite(lot[:-1]) & (lot[1:] != lot[:-1])
    # series-matched change and next-month share
    sid, day = series_index(panel.sessions, fut.expiries)
    sm = np.full((T, N), np.nan)
    nsm = np.full((T, N), np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        lnO = np.where(O > 0, np.log(O), np.nan)
        share = np.where(O > 0, Onext / O, np.nan)
    start_row = {}
    for t in range(T):
        if day[t] == 0:
            start_row[sid[t]] = t
    for t in range(T):
        k, s = day[t], sid[t]
        if k < 0 or s not in start_row:
            continue
        cur = lnO[t] - lnO[start_row[s]]
        hist, hshare = [], []
        for j in range(1, PREVIOUS_SERIES + 1):
            sj = s - j
            if sj not in start_row:
                break
            a = start_row[sj]
            if a + k >= T or sid[a + k] != sj:      # previous series shorter than k sessions
                break
            hist.append(lnO[a + k] - lnO[a])
            hshare.append(share[a + k])
        if len(hist) == PREVIOUS_SERIES:
            sm[t] = cur - np.mean(hist, axis=0)
            nsm[t] = share[t] - np.mean(hshare, axis=0)
    with np.errstate(invalid="ignore"):
        up = np.where(np.isfinite(dO) & np.isfinite(r), np.where(dO > 0, r, 0.0), np.nan)
        dn = np.where(np.isfinite(dO) & np.isfinite(r), np.where(dO < 0, r, 0.0), np.nan)
    U20, D20 = _sum(up, QUALITY_WINDOW), _sum(dn, QUALITY_WINDOW)
    # crowding: OI against its own prior 250 sessions
    pct = np.full((T, N), np.nan)
    if T > CROWD_HISTORY:
        W = sliding_window_view(O, CROWD_HISTORY + 1, axis=0)
        past, cur = W[..., :-1], W[..., -1]
        ok = np.isfinite(W).all(axis=-1)
        below = (past < cur[..., None]).sum(axis=-1)
        eq = (past == cur[..., None]).sum(axis=-1)
        pct[CROWD_HISTORY:] = np.where(ok, 100.0 * (below + 0.5 * eq) / CROWD_HISTORY, np.nan)
    sdo, sfv = _sum(dO, INTENSITY_WINDOW), _sum(FV, INTENSITY_WINDOW)
    with np.errstate(invalid="ignore", divide="ignore"):
        hi10 = np.where(sfv > 0, sdo / sfv, np.nan)
        pos = np.where(np.isfinite(dO), np.maximum(dO, 0.0), np.nan)
    num, den = _sum(price * pos, REFERENCE_WINDOW), _sum(pos, REFERENCE_WINDOW)
    with np.errstate(invalid="ignore", divide="ignore"):
        ref = np.where(den > 0, num / den, np.nan)
        dist = np.where(ref > 0, np.log(price / ref), np.nan)
    return OI(dO, cls, expiry_day, lot_rev, np.asarray(fut.ban, bool), n20, day, sm, U20, D20, nsm, pct,
              np.asarray(fut.mwpl_used, float), hi10, dist)


def load(con, panel) -> Futures:
    """Futures inputs from clean.fno_stock_1d and clean.futures_1d (research database)."""
    T, N = panel.T, panel.N
    nan = lambda: np.full((T, N), np.nan)  # noqa: E731
    oi, nxt, vol, lot, mw = nan(), nan(), nan(), nan(), nan()
    ban = np.zeros((T, N), bool)
    rows = con.execute(
        "SELECT trade_date, symbol, fut_oi_shares, fut_oi_next_shares, fut_volume_shares, lot_size, "
        "mwpl_used_pct, in_ban FROM clean.fno_stock_1d WHERE trade_date BETWEEN ? AND ?",
        [panel.sessions[0], panel.sessions[-1]]).fetchall()
    index = {d: t for t, d in enumerate(panel.sessions)}
    sym = np.array(panel.symbol, dtype=object)
    col = [{s: j for j, s in enumerate(sym[t]) if s} for t in range(T)]
    for d, s, o, n, v, ls, m, b in rows:
        t = index.get(d)
        j = col[t].get(s) if t is not None else None
        if j is None:
            continue
        oi[t, j] = o if o is not None else np.nan
        nxt[t, j] = n if n is not None else np.nan
        vol[t, j] = v if v is not None else np.nan
        lot[t, j] = ls if ls is not None else np.nan
        mw[t, j] = m if m is not None else np.nan
        ban[t, j] = bool(b)
    # the published calendar holds the running series' expiry before it happens; traded expiries fill any gap
    ex = tuple(sorted(d for (d,) in con.execute(
        "SELECT expiry_date FROM ref.fo_expiry WHERE underlying_type = 'stock' "
        "UNION SELECT DISTINCT expiry_date FROM clean.futures_1d WHERE underlying_type = 'stock'").fetchall()))
    return Futures(oi, nxt, vol, lot, mw, ban, ex)
