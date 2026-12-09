"""Phase 2 research-only sector intelligence, version 0.1.

Inputs: accepted decimal returns on a complete analytical session axis;
point-in-time eligibility and current sector membership [T,G,N]. No DB or
production dependencies. Caller owns session alignment and reference provenance.
"""
from dataclasses import dataclass
import numpy as np
from . import benchmarks as B, returns as R

MODEL_VERSION = 'sector-regime-0.1'


@dataclass(frozen=True, slots=True)
class Parameters:
    min_group: int = 3
    min_market: int = 3
    benchmark_coverage: float = 1.0
    breadth_coverage: float = 0.8
    history: int = 60
    strength_deadband: float = 0.5
    acceleration_deadband: float = 0.5
    breadth_low: float = 0.4
    breadth_high: float = 0.6
    scale_floor: float = 1e-12

    def __post_init__(self):
        for n in (self.min_group, self.min_market, self.history):
            if isinstance(n, (bool, np.bool_)) or not isinstance(n, (int, np.integer)) or n < 2:
                raise ValueError('Counts and history must be integers >= 2')
        for x in (self.benchmark_coverage, self.breadth_coverage):
            if not np.isfinite(x) or not 0 < x <= 1:
                raise ValueError('Invalid coverage threshold')
        if not 0 <= self.breadth_low < 0.5 < self.breadth_high <= 1:
            raise ValueError('Invalid breadth thresholds')
        for x in (self.strength_deadband, self.acceleration_deadband, self.scale_floor):
            if not np.isfinite(x) or x <= 0:
                raise ValueError('Invalid positive threshold')


def _lag(x, k):
    out = np.full(x.shape, np.nan)
    if k < len(x):
        out[k:] = x[:-k]
    return out


def _prior_stats(x, history, exclusion):
    """Exactly history observations ending at t-exclusion, never target overlap."""
    x = np.asarray(x, dtype=float)
    mean = np.full(x.shape, np.nan)
    sd = np.full(x.shape, np.nan)
    if len(x) >= history:
        w = np.lib.stride_tricks.sliding_window_view(x, history, axis=0)
        valid = np.isfinite(w).all(axis=-1)
        with np.errstate(invalid='ignore', over='ignore'):
            mean[history-1:] = np.where(valid, w.mean(axis=-1), np.nan)
            sd[history-1:] = np.where(valid, w.std(axis=-1, ddof=1), np.nan)
    return _lag(mean, exclusion), _lag(sd, exclusion)


def _ratio(n, d):
    n, d = np.broadcast_arrays(n, d)
    out = np.full(n.shape, np.nan)
    np.divide(n, d, out=out, where=d > 0)
    return out


def _standardise(x, scale, floor):
    out = np.full(x.shape, np.nan)
    np.divide(x, scale, out=out, where=np.isfinite(scale) & (scale >= floor))
    return np.where(np.isfinite(out), out, np.nan)


def _breadth(stock_rs, eligible, matrix, p):
    observed = eligible & np.isfinite(stock_rs)
    expected_n = B.counts(eligible, matrix)
    valid_n = B.counts(observed, matrix)
    positive_n = B.counts(observed & (stock_rs > 0), matrix)
    coverage = _ratio(valid_n, expected_n)
    fraction = _ratio(positive_n, valid_n)
    usable = (valid_n >= p.min_group) & (coverage >= p.breadth_coverage)
    return np.where(usable, fraction, np.nan), expected_n, valid_n, positive_n, coverage


def classify(strength, acceleration, breadth, p):
    """Two-dimensional regime, with independent breadth confirmation.

    Neutral includes either dimension's closed deadband. Missing breadth
    prevents confirmation, not the strength/acceleration candidate.
    """
    s, a, b = np.broadcast_arrays(strength, acceleration, breadth)
    known = np.isfinite(s) & np.isfinite(a)
    state = np.full(s.shape, 'unavailable', dtype='U16')
    state[known] = 'neutral'
    strong, weak = s > p.strength_deadband, s < -p.strength_deadband
    up, down = a > p.acceleration_deadband, a < -p.acceleration_deadband
    for mask, name in ((weak & up, 'emerging'), (strong & up, 'leading'),
                       (strong & down, 'weakening'), (weak & down, 'lagging')):
        state[known & mask] = name
    confirm = np.full(s.shape, 'unavailable', dtype='U16')
    valid = known & np.isfinite(b) & (b >= 0) & (b <= 1)
    confirm[valid] = 'mixed'
    positive = (state == 'leading') | (state == 'emerging')
    negative = (state == 'lagging') | (state == 'weakening')
    confirm[valid & (state == 'neutral')] = 'not_applicable'
    confirm[valid & ((positive & (b >= p.breadth_high)) | (negative & (b <= p.breadth_low)))] = 'confirmed'
    confirm[valid & ((positive & (b <= p.breadth_low)) | (negative & (b >= p.breadth_high)))] = 'contradicted'
    return state, confirm


def compute(accepted, eligible, matrix, *, params=None, provisional=False):
    """Return arrays indexed by completed session and sector.

    `accepted` must already be continuity validated; invalid returns must
    be NaN. Matrix is *current*, not interval-shifted membership. This
    research calculation rejects provisional rows. No implicit gap filling.
    """
    p = params if params is not None else Parameters()
    if provisional:
        raise ValueError('Completed sessions only; intraday clock is separate')
    r = np.asarray(accepted, dtype=float)
    e, m = np.asarray(eligible), np.asarray(matrix)
    if r.ndim != 2 or e.shape != r.shape or e.dtype.kind != 'b':
        raise ValueError('Invalid stock/time or eligibility axis')
    t, n = r.shape
    if m.ndim != 3 or m.dtype.kind != 'b' or (m.shape[0], m.shape[2]) != (t, n):
        raise ValueError('Expected current temporal membership [T,G,N]')
    if np.any(m.sum(axis=1) > 1):
        raise ValueError('Ambiguous sector membership')
    if np.any(~np.isnan(r) & ~R.valid_returns(r)):
        raise ValueError('Accepted returns must be valid or NaN')
    interval = np.zeros_like(m)
    interval[1:] = m[:-1]
    expected = B.prior_eligible(e)
    observed = B.interval_members(e, r)
    group_n = B.counts(observed, interval)
    group_expected = B.counts(expected, interval)
    market_n = observed.sum(axis=1)
    market_expected = expected.sum(axis=1)
    gc = B.membership_coverage(expected, observed, interval)
    mc = B.membership_coverage(expected, observed)
    with np.errstate(over="ignore", invalid="ignore"):
        raw_group = B.equal_weight(r, observed, interval)
        raw_market = B.equal_weight(r, observed)
    raw_group = np.where(R.valid_returns(raw_group), raw_group, np.nan)
    raw_market = np.where(R.valid_returns(raw_market), raw_market, np.nan)
    group = np.where((group_n >= p.min_group) & (gc >= p.benchmark_coverage), raw_group, np.nan)
    market = np.where((market_n >= p.min_market) & (mc >= p.benchmark_coverage), raw_market, np.nan)
    daily = R.relative_log_returns(group, market[:, None])
    out = dict(group_return=group, market_return=market, raw_group_return=raw_group,
               raw_market_return=raw_market, group_expected=group_expected,
               group_observed=group_n, market_expected=market_expected,
               market_observed=market_n, group_coverage=gc, market_coverage=mc,
               daily_relative_log=daily)
    stock_daily = R.relative_log_returns(np.where(expected, r, np.nan), market[:, None])
    stock_rs = {}
    for h in (5, 20, 60):
        rs = R.rolling_log_sum(daily, h)
        _, sd = _prior_stats(daily, p.history, h)
        out[f'rs_{h}'] = rs
        out[f'prior_vol_{h}'] = sd
        out[f'strength_{h}'] = _standardise(rs, sd * np.sqrt(h), p.scale_floor)
        if h in (5, 20):
            sr = R.rolling_log_sum(stock_daily, h)
            stock_rs[h] = sr
            for key, value in zip(('breadth','breadth_expected','breadth_observed','breadth_positive','breadth_coverage'), _breadth(sr,e,m,p)):
                out[f'{key}_{h}'] = value
    rs5 = out['rs_5']
    accel = (rs5 - _lag(rs5, 5)) / 5.0
    mean, sd = _prior_stats(accel, p.history, 10)
    out['acceleration'] = accel
    out['acceleration_prior_mean'] = mean
    out['acceleration_prior_sd'] = sd
    # Scale around economic zero (improving vs worsening), not historical mean.
    out['acceleration_scaled'] = _standardise(accel, sd, p.scale_floor)
    sr = stock_rs[5]
    old_rs = _lag(sr, 5)
    old_e = np.zeros_like(e)
    old_m = np.zeros_like(m)
    old_e[5:] = e[:-5]
    old_m[5:] = m[:-5]
    common = m & old_m
    intended = e & old_e
    cohort = intended & np.isfinite(sr) & np.isfinite(old_rs)
    count = B.counts(cohort, common)
    expected_count = B.counts(intended, common)
    cov = _ratio(count, expected_count)
    change = _ratio(B.counts(cohort & (sr > 0), common) - B.counts(cohort & (old_rs > 0), common), count)
    out['breadth_change_5'] = np.where((count >= p.min_group) & (cov >= p.breadth_coverage), change, np.nan)
    out['breadth_change_cohort_n'] = count
    out['breadth_change_cohort_coverage'] = cov
    out['regime'], out['breadth_confirmation'] = classify(out['strength_20'], out['acceleration_scaled'], out['breadth_5'], p)
    return out
