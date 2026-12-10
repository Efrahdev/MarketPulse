"""Phase 3C research: causal robust stock leadership, no live consumers."""
from dataclasses import dataclass
import numpy as np
from . import rolling_statistics as RS, stock_leadership as S

MODEL_VERSION = 'stock-ranking-0.1-research'
LEVELS = ('market', 'sector', 'industry', 'peer')
HISTORY = 60
MIN_POPULATION = 5


@dataclass(frozen=True, slots=True)
class Ranking:
    score: np.ndarray
    scale: np.ndarray
    sd_score: np.ndarray
    percentile: np.ndarray
    population: np.ndarray
    cohort: np.ndarray


def identity_run(identity):
    run = np.zeros(identity.shape, dtype=np.int32)
    for t in range(len(run)):
        run[t] = np.where(identity[t] == '', 0, 1)
        if t:
            run[t] += np.where(identity[t] == identity[t-1],
                               run[t-1], 0) * (identity[t] != '')
    return run


def normalise(comparison, h, run):
    daily = comparison.relative_log
    raw = comparison.horizon_log[h]
    valid = np.isfinite(raw) & (run >= HISTORY + h)
    mad = 1.4826 * RS.rolling(daily, HISTORY, 'mad', exclude=h)
    sd = RS.rolling(daily, HISTORY, 'std', exclude=h, ddof=1)
    # Numerical zero guard only, not a fitted economic volatility floor.
    def scaled(s):
        scale = np.where(valid & np.isfinite(s) &
                         (s > np.finfo(float).eps), s * np.sqrt(h), np.nan)
        score = np.full(raw.shape, np.nan)
        np.divide(raw, scale, out=score, where=np.isfinite(scale))
        return scale, score
    scale, score = scaled(mad)
    _, sd_score = scaled(sd)
    return scale, score, sd_score


def percentiles(score, cohort):
    result = np.full(score.shape, np.nan)
    population = np.zeros(score.shape, dtype=np.int32)
    for t in range(len(score)):
        for group in np.unique(cohort[t]):
            if not group:
                continue
            ix = np.flatnonzero((cohort[t] == group) & np.isfinite(score[t]))
            n = len(ix)
            population[t, ix] = n
            if n < MIN_POPULATION:
                continue
            values = score[t, ix]
            # Midrank of exact ties; endpoints 0 and 100 for distinct extrema.
            ordered = np.sort(values)
            left = np.searchsorted(ordered, values, side='left')
            right = np.searchsorted(ordered, values, side='right')
            result[t, ix] = 100.0 * (left + right - 1) / (2 * (n - 1))
    return result, population


def compute(relative):
    if relative.get('model_version') != S.MODEL_VERSION:
        raise ValueError('Unexpected stock relative model')
    sector = relative['sector'].identity
    peer = relative['peer_level']
    cohorts = {
        'market': relative['market'].identity,
        'sector': sector,
        'industry': relative['industry'].identity,
        'peer': np.where((sector != '') & (peer != 'unavailable'),
                         np.char.add(np.char.add(sector, '|'), peer), ''),
    }
    result = {}
    for level in LEVELS:
        c = relative[level]
        run = identity_run(c.identity)
        result[level] = {}
        for h in S.HORIZONS:
            scale, score, sd = normalise(c, h, run)
            pct, n = percentiles(score, cohorts[level])
            result[level][h] = Ranking(score, scale, sd, pct, n, cohorts[level])
    states = {}
    for h in S.HORIZONS:
        p = result['peer'][h].percentile
        a = relative['absolute_horizon_log'][h]
        u = relative['peer'].horizon_log[h]
        m = relative['market'].horizon_log[h]
        s = relative['sector'].horizon_log[h]
        i = relative['industry'].horizon_log[h]
        known = np.isfinite(p) & np.isfinite(a) & np.isfinite(u)
        leader = known & (p >= 80) & (a > 0) & (u > 0)
        full_known = (np.isfinite(m) & np.isfinite(s) & np.isfinite(i)
                      & (peer == 'industry'))
        full = leader & full_known & (m > 0) & (s > 0) & (i > 0)
        states[h] = np.select([~known, full, leader & ~full_known, leader],
                              ['unavailable', 'full_hierarchy',
                               'peer_leader_hierarchy_unavailable', 'peer_leader'],
                              default='not_leader')
    return dict(model_version=MODEL_VERSION, rankings=result, states=states)
