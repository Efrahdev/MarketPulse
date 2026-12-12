"""Delivery lenses (build plan 5.7, step 17). Logged, or challenger C8 input; never in the live path.

Expected delivery for session k: a log-log fit of delivered on traded quantity over the 60 qualified sessions
before k, back-transformed with Duan's smearing factor (the mean of exp(residual)) so it is unbiased:

    ln D_j = a + b ln V_j + e_j   (j = the 60 qualified sessions before k)
    D_hat_k = exp(a + b ln V_k) * mean_j exp(e_j)

A session is qualified when delivery and volume are published and positive, it is not a bulk or block deal day
for the stock, and it is not an index rebalance day. Quantities inside every window are restated on the basis of
the window's last session (a split after that session is not known yet), so the value at t never depends on rows
after t.

    ED20_t      = sum over the last 20 qualified sessions of max(D_k - D_hat_k, 0) / free-float shares at t
                  (excess delivered turnover; it can pass 100%; it is not shares accumulated or still held;
                  unknown until a point-in-time free-float source exists)
    ED20 fallback = the same sum / median delivered quantity of the 60 qualified sessions before t
                  (a separately named lens, never swapped in for ED20)
    vs own normal = ln D_t - median ln D over the 60 qualified sessions before t
    delivery %    = D_t / V_t (logged, never ranked)
    contamination = deal day or index rebalance day (data-hygiene flag)
    volume without delivery = robust z of ln V_t against its prior 60 qualified sessions, with the delivery
                  surprise ln D_t - ln D_hat_t beside it; flagged when z > 3 and the surprise is not positive
                  (provisional, stated parameter; no intent label)
Fix 3 (outside review, 12 Dec 2026). A positive-part sum grows on pure noise: residuals of +1, -1, +1, -1, +1, -1
sum to 0 but their positive parts sum to 3. So beside ED20:

    expected delivery is capped at the traded volume (D_hat_k <= V_k; delivery cannot exceed volume), and the
                  number of capped sessions is counted
    signed sum    = sum over the last 20 qualified sessions of (D_k - D_hat_k), on the basis of t; ED20 signed (over
                  free float) and its fallback (over the median delivered quantity) are logged under their own names
    percentiles   = mid-rank of ED20 and of the ED20 fallback against their own previous 250 values (how unusual this
                  much positive excess is for this stock, which a raw level cannot say)
    persistence   = qualified sessions in the last 20 with delivery above expected
    concentration = the largest single session's share of the positive excess over the last 20 (1 = one day did it)
    median baseline (versioned separately): D_med_k = V_k x median(D/V) over the 60 qualified sessions before k
                  (a ratio, so splits do not move it), with its own surprise and its own fallback ED20
Zero delivery, zero or unknown volume and delivery above volume are not qualified sessions (unchanged).
Duan's smearing makes exp(residual) average to one inside the fit window; it is not an unbiased conditional
estimate for every residual distribution, which is one reason the median baseline is kept beside it.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

FIT_WINDOW = 60
SUM_WINDOW = 20
MAD_SCALE = 1.4826
VOLUME_Z = 3.0
PCT_HISTORY = 250

LENS_IDS = ("delivery.ed20", "delivery.vs_own_normal", "delivery.pct", "delivery.contamination",
            "events.deals_short_selling", "quality.volume_without_delivery")


def log_factor(factor):
    """[T, N] cumulative log of corporate-action factors; a quantity at row j restated on the basis of row k
    is q_j / exp(L_k - L_j)."""
    f = np.where(np.isfinite(factor) & (factor > 0), factor, 1.0)
    return np.cumsum(np.log(f), axis=0)


def qualified(delivery, volume, deal_day=None, rebalance_day=None):
    q = np.isfinite(delivery) & np.isfinite(volume) & (delivery > 0) & (volume > 0) & (delivery <= volume)
    if deal_day is not None:
        q &= ~np.asarray(deal_day, bool)
    if rebalance_day is not None:
        q &= ~np.asarray(rebalance_day, bool)[:, None]
    return q


def expected_delivery(delivery, volume, qual, factor, window=FIT_WINDOW):
    """[T, N] D_hat at each session on that session's own basis (NaN without `window` qualified sessions before
    it or where V_t is unknown)."""
    T, N = delivery.shape
    L = log_factor(factor)
    out = np.full((T, N), np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        u_all = np.log(volume) + L                # basis-free: within a window a common shift of -L_k
        w_all = np.log(delivery) + L
    for j in range(N):
        rows = np.flatnonzero(qual[:, j])
        if rows.size < window:
            continue
        u, w = u_all[rows, j], w_all[rows, j]
        U = sliding_window_view(u, window)        # window m covers qualified rows m .. m+window-1
        W = sliding_window_view(w, window)
        um, wm = U.mean(axis=1), W.mean(axis=1)
        du, dw = U - um[:, None], W - wm[:, None]
        sxx = (du * du).sum(axis=1)
        b = np.where(sxx > 0, (du * dw).sum(axis=1) / np.where(sxx > 0, sxx, 1.0), np.nan)
        a = wm - b * um
        resid = W - (a[:, None] + b[:, None] * U)
        smear = np.exp(resid).mean(axis=1)
        # fit m serves every session k after its last qualified row and up to the next qualified row
        last = rows[window - 1:]
        nxt = np.r_[rows[window:], T - 1 + 1]
        for m in range(len(last)):
            ks = np.arange(last[m] + 1, min(nxt[m] + 1, T))
            if not ks.size or not np.isfinite(b[m]):
                continue
            uk = u_all[ks, j]
            ok = np.isfinite(uk)
            ks, uk = ks[ok], uk[ok]
            out[ks, j] = np.exp(a[m] + b[m] * uk - L[ks, j]) * smear[m]
    return out


@dataclass
class Delivery:
    expected: np.ndarray
    surprise: np.ndarray          # ln D - ln D_hat on qualified sessions
    excess_sum: np.ndarray        # numerator of ED20 on the basis of t
    ed20: np.ndarray
    ed20_reason: np.ndarray
    ed20_fallback: np.ndarray
    vs_own_normal: np.ndarray
    pct: np.ndarray
    contamination: np.ndarray     # bool
    volume_z: np.ndarray
    volume_without_delivery: np.ndarray   # 1.0 / 0.0 / NaN
    short_sold_share: np.ndarray  # short-sold quantity / volume
    capped: np.ndarray = None             # fix 3: bool, D_hat was above V and was capped at V
    signed_sum: np.ndarray = None         # sum of (D - D_hat) over the last 20 qualified sessions, basis t
    ed20_signed: np.ndarray = None
    ed20_signed_fallback: np.ndarray = None
    ed20_pct: np.ndarray = None
    ed20_fallback_pct: np.ndarray = None
    persistence: np.ndarray = None        # count of positive residuals in the last 20 qualified sessions
    concentration: np.ndarray = None      # largest day's share of the positive excess
    expected_median: np.ndarray = None    # the median-ratio baseline
    surprise_median: np.ndarray = None
    ed20_fallback_median: np.ndarray = None


def measure(panel, *, deal_day=None, rebalance_day=None, free_float=None, short_sold=None,
            fit_window=FIT_WINDOW, sum_window=SUM_WINDOW) -> Delivery:
    """Every delivery lens on a rulebook.pit.Panel. deal_day [T, N] bool, rebalance_day [T] bool,
    free_float [T, N] shares known at t (NaN unknown), short_sold [T, N] shares sold short on that session."""
    D = np.asarray(panel.raw["delivery_qty"], float)
    V = np.asarray(panel.raw["volume"], float)
    T, N = D.shape
    qual = qualified(D, V, deal_day, rebalance_day)
    L = log_factor(panel.factor)
    dhat = expected_delivery(D, V, qual, panel.factor, fit_window)
    with np.errstate(invalid="ignore"):
        capped = np.isfinite(dhat) & np.isfinite(V) & (dhat > V)
    dhat = np.where(capped, V, dhat)
    with np.errstate(divide="ignore", invalid="ignore"):
        surprise = np.where(qual & np.isfinite(dhat), np.log(D) - np.log(dhat), np.nan)
        lnD, lnV = np.log(D), np.log(V)
    excess = np.where(np.isfinite(surprise), np.maximum(D - dhat, 0.0), np.nan)
    signed = np.where(np.isfinite(surprise), D - dhat, np.nan)
    num = np.full((T, N), np.nan)
    sgn = np.full((T, N), np.nan)
    pers = np.full((T, N), np.nan)
    conc = np.full((T, N), np.nan)
    sfb = np.full((T, N), np.nan)
    dmed = np.full((T, N), np.nan)
    fbm = np.full((T, N), np.nan)
    fb = np.full((T, N), np.nan)
    normal = np.full((T, N), np.nan)
    vz = np.full((T, N), np.nan)
    t_all = np.arange(T)
    for j in range(N):
        rows = np.flatnonzero(qual[:, j])
        if rows.size < min(sum_window, fit_window):
            continue
        Lq = L[rows, j]
        # ED20 numerator on the basis of t: exp(-L_t) * sum of excess_q * exp(L_q) over the last 20 qualified
        e = excess[rows, j] * np.exp(Lq)
        good = np.isfinite(e)
        S = np.r_[0.0, np.cumsum(np.where(good, e, 0.0))]
        G = np.r_[0, np.cumsum(good)]
        k = np.searchsorted(rows, t_all, side="right")            # qualified rows <= t
        ok = (k >= sum_window)
        kk = k[ok]
        full = (G[kk] - G[kk - sum_window]) == sum_window
        tt = t_all[ok][full]
        num[tt, j] = (S[kk[full]] - S[kk[full] - sum_window]) * np.exp(-L[tt, j])
        # fix 3: signed sum, persistence and concentration over the same 20 qualified sessions
        sg = signed[rows, j] * np.exp(Lq)
        Ws, We = sliding_window_view(sg, sum_window), sliding_window_view(e, sum_window)
        wok = np.isfinite(Ws).all(axis=1)
        m20 = kk[full] - sum_window                                # window index: qualified rows m .. m+19
        sgn[tt, j] = np.where(wok[m20], Ws[m20].sum(axis=1) * np.exp(-L[tt, j]), np.nan)
        pers[tt, j] = np.where(wok[m20], (Ws[m20] > 0).sum(axis=1), np.nan)
        tot = We[m20].sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            conc[tt, j] = np.where(wok[m20] & (tot > 0), We[m20].max(axis=1) / np.where(tot > 0, tot, 1.0), np.nan)
        # prior 60 qualified sessions strictly before t, all on a basis-free scale
        if rows.size < fit_window:
            continue
        lnd = lnD[rows, j] + Lq
        lnv = lnV[rows, j] + Lq
        Wd, Wv = sliding_window_view(lnd, fit_window), sliding_window_view(lnv, fit_window)
        med_d = np.median(Wd, axis=1)                 # window m = qualified rows m .. m+59
        med_v = np.median(Wv, axis=1)
        mad_v = MAD_SCALE * np.median(np.abs(Wv - med_v[:, None]), axis=1)
        kp = np.searchsorted(rows, t_all, side="left")             # qualified rows < t
        ok = kp >= fit_window
        m = kp[ok] - fit_window
        tt = t_all[ok]
        base = np.exp(med_d[m] - L[tt, j])                        # median delivered quantity, basis t
        fb[tt, j] = np.where(np.isfinite(num[tt, j]) & (base > 0), num[tt, j] / base, np.nan)
        sfb[tt, j] = np.where(np.isfinite(sgn[tt, j]) & (base > 0), sgn[tt, j] / base, np.nan)
        # fix 3: the median-ratio baseline, D_med_t = V_t x median(D/V) of the 60 qualified sessions before t
        rho = D[rows, j] / V[rows, j]
        med_rho = np.median(sliding_window_view(rho, fit_window), axis=1)
        dmed[tt, j] = V[tt, j] * med_rho[m]
        mexcess = np.where(qual[:, j] & np.isfinite(dmed[:, j]), np.maximum(D[:, j] - dmed[:, j], 0.0), np.nan)
        me = mexcess[rows] * np.exp(Lq)
        Wm = sliding_window_view(me, sum_window)
        okm = np.isfinite(Wm).all(axis=1)
        k20 = np.searchsorted(rows, t_all, side="right")
        has = k20 >= sum_window
        t20 = t_all[has]
        mm = k20[has] - sum_window
        msum = np.where(okm[mm], Wm[mm].sum(axis=1) * np.exp(-L[t20, j]), np.nan)
        kb = np.searchsorted(rows, t20, side="left")
        bok = kb >= fit_window
        b2 = np.full(t20.shape, np.nan)
        b2[bok] = np.exp(med_d[kb[bok] - fit_window] - L[t20[bok], j])
        fbm[t20, j] = np.where(np.isfinite(msum) & (b2 > 0), msum / b2, np.nan)
        q = qual[tt, j]
        normal[tt[q], j] = lnD[tt[q], j] + L[tt[q], j] - med_d[m[q]]
        mv, sv = med_v[m[q]], mad_v[m[q]]
        z = np.where(sv > 0, (lnV[tt[q], j] + L[tt[q], j] - mv) / np.where(sv > 0, sv, 1.0), np.nan)
        vz[tt[q], j] = z
    ff = np.full((T, N), np.nan) if free_float is None else np.asarray(free_float, float)
    with np.errstate(divide="ignore", invalid="ignore"):
        ed20 = np.where(np.isfinite(ff) & (ff > 0), num / ff, np.nan)
    reason = np.full((T, N), None, dtype=object)
    reason[~(np.isfinite(ff) & (ff > 0))] = "no point-in-time free float"
    reason[np.isnan(num) & (reason == None)] = "fewer than 20 qualified sessions with expected delivery"  # noqa
    pct = np.where(np.isfinite(D) & np.isfinite(V) & (V > 0), D / np.where(V > 0, V, 1.0), np.nan)
    contam = np.zeros((T, N), dtype=bool)
    if deal_day is not None:
        contam |= np.asarray(deal_day, bool)
    if rebalance_day is not None:
        contam |= np.asarray(rebalance_day, bool)[:, None]
    vwd = np.where(np.isfinite(vz) & np.isfinite(surprise),
                   ((vz > VOLUME_Z) & (surprise <= 0)).astype(float), np.nan)
    ss = np.full((T, N), np.nan)
    if short_sold is not None:                # the file listing session t's short sales arrives with t+1
        with np.errstate(divide="ignore", invalid="ignore"):
            ss[1:] = np.where(np.isfinite(V[:-1]) & (V[:-1] > 0), np.asarray(short_sold, float)[:-1] / V[:-1],
                              np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        ed20_signed = np.where(np.isfinite(ff) & (ff > 0), sgn / ff, np.nan)
        smed = np.where(qual & np.isfinite(dmed) & (dmed > 0), np.log(D) - np.log(dmed), np.nan)
    from .structure import own_percentile                  # local import: structure imports this module
    return Delivery(dhat, surprise, num, ed20, reason, fb, normal, pct, contam, vz, vwd, ss,
                    capped, sgn, ed20_signed, sfb, own_percentile(ed20, PCT_HISTORY),
                    own_percentile(fb, PCT_HISTORY), pers, conc, dmed, smed, fbm)


# ---------------------------------------------------------------- loaders (research database)
def deal_days(con, panel) -> np.ndarray:
    """[T, N] True where a bulk or block deal was printed for the stock that session (raw.bulk_block_deals)."""
    T, N = panel.T, panel.N
    out = np.zeros((T, N), dtype=bool)
    try:
        rows = con.execute("SELECT DISTINCT deal_date, symbol FROM raw.bulk_block_deals "
                           "WHERE deal_date BETWEEN ? AND ?", [panel.sessions[0], panel.sessions[-1]]).fetchall()
    except Exception:
        return out
    index = {d: t for t, d in enumerate(panel.sessions)}
    sym = np.array(panel.symbol, dtype=object)
    for d, s in rows:
        t = index.get(d)
        if t is None:
            continue
        out[t] |= sym[t] == s
    return out


def short_sold(con, panel) -> np.ndarray:
    """[T, N] shares sold short on each session, keyed by its own trade date. The file of day D lists the trades
    of the day before, so `measure` reads row t only from the evening of t+1."""
    T, N = panel.T, panel.N
    out = np.full((T, N), np.nan)
    try:
        rows = con.execute("SELECT trade_date, symbol_name, quantity FROM raw.short_selling_1d "
                           "WHERE trade_date BETWEEN ? AND ?", [panel.sessions[0], panel.sessions[-1]]).fetchall()
    except Exception:
        return out
    index = {d: t for t, d in enumerate(panel.sessions)}
    sym = np.array(panel.symbol, dtype=object)
    for d, s, q in rows:
        t = index.get(d)
        if t is None:
            continue
        out[t][sym[t] == s] = float(q)
    return out
