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


def measure(panel, delivery, z) -> Absorption:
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
    return Absorption(a1, a2, a3, a4, day, a20, _count(red_ok, k2), _count(green_weak, k2))
