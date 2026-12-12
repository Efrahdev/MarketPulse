"""Weighted participation (build plan 5.12) and industry clusters (step 22). Logged; feed challengers C5 and C6.

The frozen recipe from the Phase 5B/5C research record, reused unchanged and computed with the accepted Phase 4D
calibration kernel (`intelligence.participation.calibrate`, H20 mid-rank percentile against the previous 20
qualified opportunities, both components required, no recalibration):

    S_OI     = 0.5 P20(signed OI change in shares) + 0.5 P20(signed proportional OI change dO / O_{t-1})
    S_D      = 0.5 P20(delivered shares D_t) + 0.5 P20(dF_t),  dF_t = 100 (F_t - F_{t-1}),  F = D / V
    combined = 0.5 S_OI + 0.5 S_D                  (four measurements at 25% each)
    delivery-only = S_D, OI-only = S_OI

An average of percentiles is a score, not a percentile. C5 and C6 rank on it within the day's universe. The
three overlap heavily and are never counted as separate votes.

Comparability: OI is total shares over all expiries, so the session after an expiry (the roster changes) is
not an OI opportunity, and its change is structurally unavailable, never zero. A corporate action starts a
new unit epoch for that stock (kernel status UNIT_RESET) until 20 comparable opportunities have passed.
Delivery needs D <= V and V > 0; dF needs the previous session qualified too.

Industry clusters: the same footprint across one industry is one industry fact. For each industry and day
the lens reports members with a known footprint, members showing it, their share, and the one-sided binomial
probability of at least that many when each member shows it at the day's universe rate. Every member carries
its industry's values; nothing is summed across members into a stock score.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from market_pulse.intelligence import participation as kernel

WINDOW = 20
WEIGHT = 0.5
MIN_INDUSTRY = 3

LENS_IDS = ("oi.weighted_participation", "sector.clusters")


@dataclass
class Participation:
    oi_share_pct: np.ndarray
    oi_prop_pct: np.ndarray
    delivery_qty_pct: np.ndarray
    delivery_frac_change_pct: np.ndarray
    oi_only: np.ndarray
    delivery_only: np.ndarray
    combined: np.ndarray
    oi_status: np.ndarray            # kernel Status of the share-change component
    delivery_status: np.ndarray


def epochs(factor) -> np.ndarray:
    """[T,N] unit epoch: increases at each corporate-action factor."""
    f = np.asarray(factor, float)
    event = np.isfinite(f) & (f != 1.0)
    return np.cumsum(event, axis=0).astype(np.int64)


def post_expiry(sessions, expiries) -> np.ndarray:
    """[T] True on the first session after a stock-futures expiry (the OI roster changes)."""
    ex = set(expiries)
    out = np.zeros(len(sessions), bool)
    for t in range(1, len(sessions)):
        out[t] = sessions[t - 1] in ex
    return out


def measure(panel, oi=None, expiries=(), eligible=None) -> Participation:
    T, N = panel.T, panel.N
    ep = epochs(panel.factor)
    elig = np.ones((T, N), bool) if eligible is None else np.asarray(eligible, bool)
    D = np.asarray(panel.raw["delivery_qty"], float)
    V = np.asarray(panel.raw["volume"], float)
    with np.errstate(invalid="ignore", divide="ignore"):
        okd = np.isfinite(D) & np.isfinite(V) & (V > 0) & (D >= 0) & (D <= V)
        Dq = np.where(okd, D, np.nan)
        F = np.where(okd, D / V, np.nan)
    dF = np.full((T, N), np.nan)
    dF[1:] = 100.0 * (F[1:] - F[:-1])
    dF[1:][ep[1:] != ep[:-1]] = np.nan                       # no change across a corporate action
    cq = kernel.calibrate(Dq, elig, epoch=ep, windows=(WINDOW,), ratio=True)[WINDOW]
    cf = kernel.calibrate(dF, elig, epoch=ep, windows=(WINDOW,), ratio=False)[WINDOW]
    s_d = WEIGHT * cq["percentile"] + (1 - WEIGHT) * cf["percentile"]   # NaN unless both are valid
    if oi is None:
        nan = np.full((T, N), np.nan)
        return Participation(nan, nan.copy(), cq["percentile"], cf["percentile"], nan.copy(), s_d, nan.copy(),
                             np.full((T, N), kernel.Status.STRUCTURAL, np.uint8), cq["status"])
    O = np.asarray(oi, float)
    dO = np.full((T, N), np.nan)
    dO[1:] = O[1:] - O[:-1]
    with np.errstate(invalid="ignore", divide="ignore"):
        prop = np.full((T, N), np.nan)
        prop[1:] = np.where(O[:-1] > 0, dO[1:] / O[:-1], np.nan)
    opp = ~post_expiry(panel.sessions, expiries)
    opp[0] = False                                           # the first row has no opening endpoint
    fo = elig & np.isfinite(O)
    co = kernel.calibrate(dO, fo, epoch=ep, opportunity=opp, interval=True, windows=(WINDOW,), ratio=False)[WINDOW]
    cp = kernel.calibrate(prop, fo, epoch=ep, opportunity=opp, interval=True, windows=(WINDOW,), ratio=False)[WINDOW]
    s_oi = WEIGHT * co["percentile"] + (1 - WEIGHT) * cp["percentile"]
    combined = WEIGHT * s_oi + (1 - WEIGHT) * s_d
    return Participation(co["percentile"], cp["percentile"], cq["percentile"], cf["percentile"], s_oi, s_d,
                         combined, co["status"], cq["status"])


def rank_today(score_row, universe_row) -> np.ndarray:
    """Cross-sectional mid-rank percentile (0-100] of a score within the day's universe; NaN outside it."""
    x = np.asarray(score_row, float)
    u = np.asarray(universe_row, bool) & np.isfinite(x)
    out = np.full(x.shape, np.nan)
    v = x[u]
    if v.size == 0:
        return out
    below = (v[None, :] < v[:, None]).sum(axis=1)
    eq = (v[None, :] == v[:, None]).sum(axis=1)
    out[u] = 100.0 * (below + 0.5 * eq) / v.size
    return out


def reconcile(scores: Participation, panel, frozen: dict, tol=1e-9) -> dict:
    """Compare with frozen Phase 4D/5C values exported from Arhaan's branch: {(date, symbol): {name: value}}
    with names among oi_only, delivery_only, combined. Returns counts and the first mismatches."""
    index = {d: t for t, d in enumerate(panel.sessions)}
    sym = np.array(panel.symbol, dtype=object)
    checked, bad = 0, []
    for (d, s), values in frozen.items():
        t = index.get(d)
        if t is None:
            continue
        js = np.flatnonzero(sym[t] == s)
        if not js.size:
            continue
        for name, want in values.items():
            got = getattr(scores, name)[t, js[0]]
            checked += 1
            both_nan = want is None and not np.isfinite(got)
            if not both_nan and (want is None or not np.isfinite(got) or abs(got - want) > tol):
                bad.append((d, s, name, want, None if not np.isfinite(got) else float(got)))
    return {"checked": checked, "mismatches": len(bad), "first": bad[:20], "identical": checked > 0 and not bad}


@dataclass
class Clusters:
    known: np.ndarray        # [T,N] members of the stock's industry with a known footprint that day
    showing: np.ndarray
    share: np.ndarray
    tail_p: np.ndarray       # P(X >= showing | known, universe rate)


def clusters(flag, industry, universe=None) -> Clusters:
    """Industry footprint clusters for a [T,N] flag (1/0, NaN unknown) and [T,N] industry labels."""
    f = np.asarray(flag, float)
    T, N = f.shape
    ind = np.asarray(industry, dtype=object)
    uni = np.ones((T, N), bool) if universe is None else np.asarray(universe, bool)
    out = [np.full((T, N), np.nan) for _ in range(4)]
    for t in range(T):
        ok = uni[t] & np.isfinite(f[t]) & np.array([x is not None for x in ind[t]])
        if not ok.any():
            continue
        rate = f[t][ok].mean()
        groups, members = {}, {}
        for j in range(N):
            if uni[t, j] and ind[t, j] is not None:
                members.setdefault(ind[t, j], []).append(j)
                if ok[j]:
                    groups.setdefault(ind[t, j], []).append(j)
        for g, js in groups.items():
            n, k = len(js), int(f[t, js].sum())
            if n < MIN_INDUSTRY:
                continue
            p = binomial_tail(k, n, rate)
            for arr, v in zip(out, (n, k, k / n, p)):
                arr[t, members[g]] = v
    return Clusters(*out)


def binomial_tail(k, n, p):
    """P(X >= k) for X ~ Binomial(n, p)."""
    if k <= 0:
        return 1.0
    if p <= 0:
        return 0.0
    if p >= 1:
        return 1.0
    return float(sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1)))
