"""L+: frozen H20 peer-relative leadership (lane definition; rulebook section 2 and R3).

From the thesis (F07), on the audited kernel outputs (`stock_leadership`, `stock_ranking`):

  descriptive leader   the stock's H20 peer-cohort rank is known (at least 5 finite scores in its cohort,
                       cohort = sector | peer level) and >= 80 (tie midranks), and both its absolute and its
                       peer-relative 20-session log returns are positive;
  candidate (L+)       a descriptive leader that is eligible today and whose qualified daily scale is at least
                       20 bp: scale / sqrt(20) >= 0.0020, where scale = 1.4826 x MAD of the prior 60 daily
                       peer-relative logs x sqrt(20). Exactly 0.0020 qualifies; the comparison is the literal
                       floating-point expression, with no rounding allowance, so it matches the audited kernel
                       cell for cell (an earlier relative allowance of 1e-12 let a value just below 20 bp in).

The numerical guard (the kernel's eps) and this economic gate are separate layers: a score built on a tiny
scale (the thesis found 3,016.41 on one fixture) is descriptive but not reliable. An invalid score, rank or
scale makes L unknown, never "not a leader".

States per cell: "ineligible" (not eligible today), "positive", "not_positive" (known and fails a gate) and
"unknown" with its reason. A reliable scale below 20 bp is treated as unknown ("daily scale below 20 bp"), not
as a known non-leader; that choice must reconcile with the accepted Phase 5 counts (thesis C05: H20 known
25,724, positive 5,017 of 48,530 eligible cells) and is checked there before the engine is frozen.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

LIVE_INPUTS = ("stock.leadership_h20",)

HORIZON = 20
RANK_THRESHOLD = 80.0
MIN_DAILY_SCALE = 0.0020          # 20 bp, inclusive and exact: thesis F07 "scale/sqrt(20)>=0.002", no tolerance

POSITIVE, NOT_POSITIVE, UNKNOWN, INELIGIBLE = "positive", "not_positive", "unknown", "ineligible"


@dataclass
class Leadership:
    horizon: int
    state: np.ndarray            # [T, N] object: positive | not_positive | unknown | ineligible
    reason: np.ndarray           # [T, N] object: why unknown or not positive, None when positive
    score: np.ndarray            # robust horizon score
    percentile: np.ndarray       # peer-cohort midrank
    population: np.ndarray
    daily_scale: np.ndarray
    absolute_log: np.ndarray
    peer_log: np.ndarray
    descriptive_leader: np.ndarray   # [T, N] bool, before eligibility and the scale gate


def measure(run, horizon: int = HORIZON, *, scale_gate: bool = True) -> Leadership:
    """L state from a `rulebook.kernels.KernelRun`. `scale_gate=False` is the descriptive H60 variant."""
    rel = run.relative
    rk = run.ranking["rankings"]["peer"][horizon]
    pct, n = rk.percentile, rk.population
    a = rel["absolute_horizon_log"][horizon]
    u = rel["peer"].horizon_log[horizon]
    with np.errstate(invalid="ignore"):
        daily = rk.scale / np.sqrt(horizon)
    eligible = np.asarray(rel["eligible"], dtype=bool)
    shape = pct.shape
    state = np.full(shape, UNKNOWN, dtype=object)
    reason = np.full(shape, None, dtype=object)

    score_ok = np.isfinite(rk.score) & np.isfinite(daily)
    rank_ok = np.isfinite(pct)
    logs_ok = np.isfinite(a) & np.isfinite(u)
    with np.errstate(invalid="ignore"):
        leader = rank_ok & logs_ok & (pct >= RANK_THRESHOLD) & (a > 0) & (u > 0)
        scale_ok = daily >= MIN_DAILY_SCALE if scale_gate else np.isfinite(daily)

    known = eligible & score_ok & rank_ok & logs_ok & scale_ok
    reason[eligible & ~np.isfinite(rk.score)] = "no valid horizon score (identity run, history or scale)"
    reason[eligible & np.isfinite(rk.score) & ~rank_ok] = "peer cohort has fewer than 5 finite scores"
    reason[eligible & score_ok & rank_ok & ~logs_ok] = "absolute or peer-relative log unknown"
    if scale_gate:
        reason[eligible & score_ok & rank_ok & logs_ok & ~scale_ok] = "daily scale below 20 bp"
    state[known & leader] = POSITIVE
    state[known & ~leader] = NOT_POSITIVE
    with np.errstate(invalid="ignore"):
        why = np.where(pct < RANK_THRESHOLD, "rank below 80",
                       np.where(a <= 0, "absolute log not positive", "peer-relative log not positive"))
    reason[known & ~leader] = why[known & ~leader]
    state[~eligible] = INELIGIBLE
    reason[~eligible] = "not eligible today"
    return Leadership(horizon, state, reason, rk.score, pct, n, daily, a, u, leader)
