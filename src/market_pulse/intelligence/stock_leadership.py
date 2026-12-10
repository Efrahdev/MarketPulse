"""Phase 3B research-only stock-relative return kernel; no live consumers."""
from dataclasses import dataclass
import numpy as np
from . import benchmarks as B, returns as R
from .temporal_groups import TemporalGroups

MODEL_VERSION = 'stock-relative-0.1-research'
HORIZONS = (5, 20, 60)


@dataclass(frozen=True, slots=True)
class Comparison:
    identity: np.ndarray
    intended: np.ndarray
    observed: np.ndarray
    coverage: np.ndarray
    benchmark: np.ndarray
    relative_log: np.ndarray
    horizon_log: dict


def _exclusive_sum(values):
    """Sum other columns without ever using the target's own value."""
    result = np.zeros_like(values)
    result[:, 1:] = np.cumsum(values[:, :-1], axis=1)
    result[:, :-1] += np.cumsum(values[:, :0:-1], axis=1)[:, ::-1]
    return result


def _group_matrix(group, level, shape):
    if not isinstance(group, TemporalGroups) or group.level != level:
        raise ValueError('Expected temporal ' + level + ' groups')
    m = np.asarray(group.matrix)
    if (m.ndim != 3 or m.dtype.kind != 'b' or
            (m.shape[0], m.shape[2]) != shape or m.shape[1] != len(group.ids)):
        raise ValueError('Invalid group axes')
    if len(set(group.ids)) != len(group.ids) or any(not isinstance(x, str) or not x for x in group.ids):
        raise ValueError('Invalid group identities')
    if np.any(m.sum(axis=1) > 1):
        raise ValueError('Ambiguous group membership')
    return group.interval_matrix


def _group_inputs(expected, observed, r, matrix, ids):
    shape = r.shape
    width = max((len(x) for x in ids), default=1)
    identity = np.full(shape, '', dtype=f'U{width}')
    intended = np.zeros(shape, dtype=np.int32)
    actual = np.zeros(shape, dtype=np.int32)
    total = np.zeros(shape)
    # Group membership is disjoint. Only targets assigned to this group receive its statistics.
    for g, gid in enumerate(ids):
        assigned = matrix[:, g, :]
        peers = expected & assigned
        valid = observed & assigned
        targets = peers
        identity[targets] = gid
        intended[targets] = (peers.sum(axis=1, keepdims=True) - peers)[targets]
        actual[targets] = (valid.sum(axis=1, keepdims=True) - valid)[targets]
        total[targets] = _exclusive_sum(np.where(valid, r, 0.0))[targets]
    return identity, intended, actual, total


def _horizons(daily, identity):
    # A daily rebalanced group may change constituents, but a change of
    # economic benchmark identity cannot be spliced across a horizon.
    run = np.zeros(identity.shape, dtype=np.int32)
    if len(run):
        run[0] = identity[0] != ''
    for t in range(1, len(run)):
        run[t] = np.where(identity[t] == '', 0,
                          np.where(identity[t] == identity[t-1], run[t-1] + 1, 1))
    return {h: np.where(run >= h, R.rolling_log_sum(daily, h), np.nan) for h in HORIZONS}


def _comparison(identity, intended, observed, total, target, min_peers):
    coverage = np.full(target.shape, np.nan)
    np.divide(observed, intended, out=coverage, where=intended > 0)
    benchmark = np.full(target.shape, np.nan)
    ok = (identity != '') & (intended >= min_peers) & (observed == intended)
    np.divide(total, intended, out=benchmark, where=ok)
    benchmark = np.where(R.valid_returns(benchmark), benchmark, np.nan)
    daily = R.relative_log_returns(target, benchmark)
    return Comparison(identity, intended, observed, coverage, benchmark, daily,
                      _horizons(daily, identity))


def compute(accepted, eligible, industry, sector, *, provenance, min_peers=3,
            provisional=False):
    """Completed analytical sessions; current eligibility and temporal groups.

    All three stock benchmarks exclude the target. The inclusive tracked
    market is retained separately for Phase 2 reconciliation. Fallback is
    structural (unknown industry or insufficient intended industry peers),
    never caused by missing returns. No market substitution for peer strength.
    """
    if provisional:
        raise ValueError('Completed sessions only')
    if isinstance(min_peers, (bool, np.bool_)) or not isinstance(min_peers, (int, np.integer)) or min_peers < 3:
        raise ValueError('At least three other peers required')
    r, e = np.asarray(accepted, dtype=float), np.asarray(eligible)
    if r.ndim != 2 or not all(r.shape) or e.shape != r.shape or e.dtype.kind != 'b':
        raise ValueError('Invalid return/eligibility axes')
    if np.any(~np.isnan(r) & ~R.valid_returns(r)):
        raise ValueError('Accepted returns must be valid or NaN')
    p = np.asarray(provenance)
    if p.shape != (len(r),) or not np.isin(p, ('verified', 'assumed', 'unknown')).all():
        raise ValueError('Invalid reference provenance')
    if np.any(e[p == 'unknown']):
        raise ValueError('Unknown membership cannot be eligible')
    im = _group_matrix(industry, 'industry', r.shape)
    sm = _group_matrix(sector, 'sector', r.shape)
    if np.any(im.any(axis=1) & ~sm.any(axis=1)):
        raise ValueError('Industry without sector')
    # An industry must be nested inside one sector per observation.
    for g in range(im.shape[1]):
        if np.any(np.sum(np.any(sm & im[:, g:g+1], axis=2), axis=1) > 1):
            raise ValueError('Industry spans multiple sectors')
    expected = B.prior_eligible(e)
    observed = B.interval_members(e, r)
    target = np.where(expected, r, np.nan)
    mi = np.where(expected, 'market:tracked-loo', '')
    mn = np.where(expected, expected.sum(axis=1, keepdims=True) - expected, 0)
    mv = np.where(expected, observed.sum(axis=1, keepdims=True) - observed, 0)
    mt = _exclusive_sum(np.where(observed, r, 0.0))
    market = _comparison(mi, mn, mv, mt, target, min_peers)
    si, sn, sv, st = _group_inputs(expected, observed, r, sm, sector.ids)
    sec = _comparison(si, sn, sv, st, target, min_peers)
    ii, ni, vi, ti = _group_inputs(expected, observed, r, im, industry.ids)
    # Include parent identity so a parent-sector transition breaks the horizon.
    lineage = np.where(ii != '', np.char.add(np.char.add(ii, '|'), si), '')
    ind = _comparison(lineage, ni, vi, ti, target, min_peers)
    use_ind = (ii != '') & (ni >= min_peers)
    use_sec = ~use_ind & (si != '') & (sn >= min_peers)
    peer_id = np.where(use_ind, lineage, np.where(use_sec, si, ''))
    peer = _comparison(peer_id, np.where(use_ind, ni, np.where(use_sec, sn, 0)),
                       np.where(use_ind, vi, np.where(use_sec, sv, 0)),
                       np.where(use_ind, ti, np.where(use_sec, st, 0.0)), target, min_peers)
    reason = np.select([~expected, use_ind, use_sec & (ii == ''), use_sec,
                        si == ''], ['ineligible', 'industry', 'industry_unknown',
                                    'industry_too_small', 'sector_unknown'],
                       default='sector_too_small')
    full_n = expected.sum(axis=1)
    full_valid = observed.sum(axis=1)
    inclusive = B.equal_weight(r, observed)
    inclusive = np.where((full_n >= 3) & (full_n == full_valid) &
                         R.valid_returns(inclusive), inclusive, np.nan)
    absolute = R.log_returns(target)
    tracked_relative = R.relative_log_returns(target, inclusive[:, None])
    return dict(model_version=MODEL_VERSION, market=market, sector=sec, industry=ind,
                peer=peer, fallback_reason=reason,
                peer_level=np.where(use_ind, 'industry', np.where(use_sec, 'sector', 'unavailable')),
                interval_provenance=np.concatenate((['unknown'], p[:-1])),
                eligible=e.copy(), interval_eligible=expected,
                tracked_market_return=inclusive,
                tracked_market_relative_log=tracked_relative,
                tracked_market_horizon_log={h: R.rolling_log_sum(tracked_relative, h) for h in HORIZONS},
                absolute_log=absolute,
                absolute_horizon_log={h: R.rolling_log_sum(absolute, h) for h in HORIZONS})


def from_research(inputs, validated, settings=None):
    """Reuse Phase 2D's accepted alignment and canonical reference timeline."""
    from . import sector_replay, temporal_groups
    eligible, _, sector = sector_replay.align(inputs, validated, settings)
    timeline = inputs.reference_timeline
    industry = temporal_groups.build(timeline)['industry']
    return compute(validated.analytical, eligible, industry, sector,
                   provenance=timeline.provenance, provisional=inputs.panel.provisional)
