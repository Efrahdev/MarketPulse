"""Absorption proxy, "effort against result" (build plan 5.9, step 19). Logged; Arhaan's review priority 1.

Nothing divides by the price change. Four components per session k, each against the stock's own prior 60
sessions (k-60..k-1), are stored separately:

    a1_k = ln D_k - ln D_hat_k                              delivery surprise (lenses.delivery, smeared fit)
    a2_k = ln TV_k - median(ln TV)_{k-60..k-1}              traded value against its own normal
    a3_k = |r_k| / (1.4826 * MAD(r)_{k-60..k-1})             size of the move in typical days
    a4_k = z_k                                              the conditional residual Z of the H40 kernel

    A20_t = sum over k = t-19..t of 1[a1_k > 0] * 1[a3_k < 1] * 1[a4_k >= 0]

In words: days with more delivery than expected, a move smaller than one typical day, and no worse than the
model predicted. The cut-offs are a sign and one typical day, not tuned numbers. A20 needs all three known on
all 20 days, otherwise it is unknown.

Fix 2 (outside review, 12 Dec 2026): a close-to-close move cannot see a day that gapped and then gave the gap
back, so the day is also split into four separate measurements (logs, on NSE's adjusted previous close, so a split
is not a gap):

    gap_k = ln O_k - ln C_{k-1}      move_k = ln C_k - ln O_k      range_k = ln H_k - ln L_k      r_k = gap_k + move_k
    each also as a robust z against its own prior 60 sessions (median and 1.4826 x MAD), and

    displacement M_k = ln(max(H_k, C_{k-1})) - ln(min(L_k, C_{k-1}))     (log true range: the gap is inside it)

and the conditional displacement residual, the primary absorption measure of the review:

    ln M_j = b0 + b1 a2_j + b2 ln medTR_j + b3 mkt_j + e_j        OLS over the 60 sessions j = k-60..k-1
        a2_j    = traded value against its own normal (effort, above)
        medTR_j = median displacement over j-20..j-1 (the stock's own recent volatility)
        mkt_j   = |m_j| / median |m| over j-60..j-1, m the Nifty 500 log return (how much the market moved);
                  dropped, and said so, when no market series is passed
    D_k  = (fitted ln M_k - ln M_k) / s,  s the fit's residual standard deviation (60 - p degrees of freedom)
    D20  = sum of D_k over the last 20 sessions (signed; needs all 20)
    AB20 = days in the last 20 with effort above normal (a2 > 0) and less displacement than expected (D > 0)

Positive D means the stock moved less than its own recent behaviour, the effort that day and the market's move
would predict. The coefficients use only sessions before k, so D_k is known at k's close. The stock's own
intercept takes in its liquidity level; a day with no displacement at all (locked at a band) is unknown, not
"absorbed". A20 is kept unchanged beside it as a challenger.

Also here, as part of the proxy, `delivery.red_green_close`: over 20 sessions, red days with delivery above
expected that closed in the upper half of their range (off the low), and green days with delivery above
expected that closed in the lower half (weak). The half-range cut is the midpoint, stated.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

WINDOW, NORMAL = 20, 60
MAD_SCALE = 1.4826

LENS_IDS = ("structure.absorption_proxy", "delivery.red_green_close")


@dataclass
class Absorption:
    a1: np.ndarray
    a2: np.ndarray
    a3: np.ndarray
    a4: np.ndarray
    day: np.ndarray            # 1.0 / 0.0 / NaN: the A20 condition on that session
    a20: np.ndarray
    red_off_low: np.ndarray    # count over 20
    green_weak: np.ndarray     # count over 20
    gap: np.ndarray = None     # fix 2: the four measurements, their robust z, and the displacement residual
    move: np.ndarray = None
    range_: np.ndarray = None
    logret: np.ndarray = None
    z_gap: np.ndarray = None
    z_move: np.ndarray = None
    z_range: np.ndarray = None
    displacement: np.ndarray = None
    d: np.ndarray = None
    d20: np.ndarray = None
    ab20: np.ndarray = None
    d_notes: tuple = ()


def _prior(x, w=NORMAL):
    """(median, MAD scale) of x over rows t-w..t-1, all finite; NaN otherwise."""
    T, N = x.shape
    med = np.full((T, N), np.nan)
    mad = np.full((T, N), np.nan)
    if T <= w:
        return med, mad
    W = sliding_window_view(x, w, axis=0)[:-1]
    ok = np.isfinite(W).all(axis=-1)
    m = np.median(W, axis=-1)
    s = MAD_SCALE * np.median(np.abs(W - m[..., None]), axis=-1)
    med[w:] = np.where(ok, m, np.nan)
    mad[w:] = np.where(ok, s, np.nan)
    return med, mad


def _count(cond, known, w=WINDOW):
    T, N = cond.shape
    out = np.full((T, N), np.nan)
    if T < w:
        return out
    C = sliding_window_view(np.where(known, cond, False).astype(float), w, axis=0).sum(axis=-1)
    K = sliding_window_view(known.astype(float), w, axis=0).sum(axis=-1)
    out[w - 1:] = np.where(K == w, C, np.nan)
    return out


def _robust_z(x, w=NORMAL):
    med, mad = _prior(x, w)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(mad > 0, (x - med) / mad, np.nan)


def _lagged_median(x, w):
    """median of x over rows t-w..t-1 (all finite), NaN otherwise."""
    med, _ = _prior(x, w)
    return med


def _rolling_sum(x, w):
    """sum over rows t-w..t-1 (x already zero where unusable); NaN rows before w."""
    T = x.shape[0]
    c = np.concatenate([np.zeros((1,) + x.shape[1:]), np.cumsum(x, axis=0)], axis=0)
    out = np.full(x.shape, np.nan)
    if T > w:
        out[w:] = c[w:T] - c[0:T - w]
    return out


def displacement_residual(y, X, w=NORMAL):
    """Rolling OLS of y on [1, X...] over rows t-w..t-1 for every column, predicted at t.

    y [T, N]; X list of [T, N]. Returns (residual z = (fitted - y) / s, s). Unknown unless all w fitting rows and
    row t are finite. A regressor that does not vary inside the window is dropped (minimum-norm least squares on
    the column-scaled normal equations); row t must lie in the span of the fitting rows, or the prediction is
    unknown. Degrees of freedom are w minus the rank. Built from rolling sums of cross-products, so the cost is
    linear in T x N."""
    T, N = y.shape
    Z = [np.ones((T, N))] + [np.asarray(x, float) for x in X]
    p = len(Z)
    ok = np.isfinite(y)
    for x in Z:
        ok &= np.isfinite(x)
    yz = np.where(ok, y, 0.0)
    Zz = [np.where(ok, x, 0.0) for x in Z]
    cnt = _rolling_sum(ok.astype(float), w)
    A = np.empty((T, N, p, p))
    b = np.empty((T, N, p))
    for i in range(p):
        b[..., i] = _rolling_sum(Zz[i] * yz, w)
        for j in range(i, p):
            A[..., i, j] = A[..., j, i] = _rolling_sum(Zz[i] * Zz[j], w)
    yy = _rolling_sum(yz * yz, w)
    usable = (cnt == w) & ok
    out = np.full((T, N), np.nan)
    sd = np.full((T, N), np.nan)
    if not usable.any():
        return out, sd
    Au, bu = A[usable], b[usable]
    xt = np.stack([x[usable] for x in Z], axis=-1)
    scale = np.sqrt(np.maximum(np.einsum("kii->ki", Au), 1e-300))       # column norms: rank and pinv scale-free
    An = Au / (scale[:, :, None] * scale[:, None, :])
    pinv = np.linalg.pinv(An, rcond=1e-10, hermitian=True)
    beta = np.einsum("kij,kj->ki", pinv, bu / scale) / scale
    rank = np.linalg.matrix_rank(An, tol=1e-10, hermitian=True)
    # a regressor with no variation in the window is dropped (minimum-norm fit); the prediction at t is still
    # defined when row t lies in the span of the fitting rows, which is checked, otherwise unknown
    xn = xt / scale
    proj = np.einsum("kij,kjl,kl->ki", An, pinv, xn)
    identified = np.linalg.norm(xn - proj, axis=1) <= 1e-8 * np.maximum(np.linalg.norm(xn, axis=1), 1.0)
    sse = yy[usable] - np.einsum("ki,ki->k", beta, bu)
    dof = w - rank
    s = np.sqrt(np.maximum(sse, 0.0) / np.maximum(dof, 1))
    fit = np.einsum("ki,ki->k", xt, beta)
    with np.errstate(divide="ignore", invalid="ignore"):
        zres = np.where((s > 0) & identified & (dof > 0), (fit - y[usable]) / s, np.nan)
    out[usable] = zres
    sd[usable] = np.where(np.isfinite(zres), s, np.nan)
    return out, sd


def measure(panel, delivery, z, market="Nifty 500") -> Absorption:
    """`delivery`: lenses.delivery.Delivery; `z`: [T, N] conditional residual Z (KernelRun.resilience['z'])."""
    r = np.asarray(panel.ret, float)
    tv = np.asarray(panel.raw["turnover"], float)
    with np.errstate(divide="ignore", invalid="ignore"):
        ltv = np.where(tv > 0, np.log(tv), np.nan)
    a1 = np.asarray(delivery.surprise, float)
    med_tv, _ = _prior(ltv)
    a2 = ltv - med_tv
    med_r, mad_r = _prior(r)
    with np.errstate(divide="ignore", invalid="ignore"):
        a3 = np.where(mad_r > 0, np.abs(r) / mad_r, np.nan)
    a4 = np.asarray(z, float)
    known = np.isfinite(a1) & np.isfinite(a3) & np.isfinite(a4)
    with np.errstate(invalid="ignore"):
        cond = (a1 > 0) & (a3 < 1) & (a4 >= 0)
    day = np.where(known, cond.astype(float), np.nan)
    a20 = _count(cond, known)
    h, l, c = (np.asarray(panel.raw[k], float) for k in ("high", "low", "close"))
    with np.errstate(invalid="ignore", divide="ignore"):
        clv = np.where(h > l, (c - l) / (h - l), np.nan)
        heavy = a1 > 0
        red_ok = (r < 0) & heavy & (clv >= 0.5)
        green_weak = (r > 0) & heavy & (clv < 0.5)
    k2 = np.isfinite(r) & np.isfinite(a1) & np.isfinite(clv)

    # fix 2: gap, move, range, and the conditional displacement residual
    o, pc = (np.asarray(panel.raw[k], float) for k in ("open", "prev_close"))
    with np.errstate(invalid="ignore", divide="ignore"):
        lg = lambda x: np.where(x > 0, np.log(x), np.nan)   # noqa: E731
        lo, lh, ll, lc, lpc = lg(o), lg(h), lg(l), lg(c), lg(pc)
        one_session = np.isfinite(r)                        # pit: the previous analysis session traded
        gap = np.where(one_session, lo - lpc, np.nan)
        move = lc - lo
        rng_ = lh - ll
        logret = gap + move
        disp = np.where(one_session, np.maximum(lh, lpc) - np.minimum(ll, lpc), np.nan)
        ldisp = np.where(disp > 0, np.log(disp), np.nan)     # zero displacement (locked): unknown
        med_tr = _lagged_median(disp, WINDOW)
        lmed_tr = np.where(med_tr > 0, np.log(med_tr), np.nan)
    X = [a2, lmed_tr]
    notes = []
    mret = panel.index_ret.get(market) if getattr(panel, "index_ret", None) else None
    if mret is None:
        notes.append(f"no {market} series: the displacement fit leaves the market term out")
    else:
        with np.errstate(invalid="ignore", divide="ignore"):
            am = np.abs(np.log1p(np.asarray(mret, float)))
            mscale = _lagged_median(am[:, None], NORMAL)[:, 0]
            mkt = np.where(mscale > 0, am / mscale, np.nan)
        X.append(np.repeat(mkt[:, None], panel.N, axis=1))
    d, _ = displacement_residual(ldisp, X)
    known_d = np.isfinite(d)
    d20 = np.full(d.shape, np.nan)
    if d.shape[0] >= WINDOW:
        Wd = sliding_window_view(d, WINDOW, axis=0)
        d20[WINDOW - 1:] = np.where(np.isfinite(Wd).all(axis=-1), np.nansum(Wd, axis=-1), np.nan)
    with np.errstate(invalid="ignore"):
        ab_day = (a2 > 0) & (d > 0)
    ab20 = _count(ab_day, known_d & np.isfinite(a2))
    return Absorption(a1, a2, a3, a4, day, a20, _count(red_ok, k2), _count(green_weak, k2),
                      gap, move, rng_, logret, _robust_z(gap), _robust_z(move), _robust_z(rng_), disp, d, d20, ab20,
                      tuple(notes))
