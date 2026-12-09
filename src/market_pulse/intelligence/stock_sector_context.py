"""Phase 3D: indexed research context; no composite and no stock-slot cube."""
from dataclasses import dataclass
import numpy as np
from . import stock_leadership as S, stock_ranking as K

MODEL_VERSION = 'stock-sector-context-0.1-research'


@dataclass(frozen=True, slots=True)
class Context:
    sector_index: np.ndarray
    stock_source_index: np.ndarray
    sector_ids: tuple


def assemble(relative, ranking, integrated, *, sector_ids, sector_codes, eligible):
    """Shared session/stock axes are verified by the caller against report identities.

    Intraday session d uses stock close d-1 and membership d-1. The stock's
    evaluated peer identity may be older (d-2); preserve both, flag changes.
    """
    if relative['model_version'] != S.MODEL_VERSION or ranking['model_version'] != K.MODEL_VERSION:
        raise ValueError('Unexpected stock engine version')
    ids = tuple(sector_ids)
    codes, e = np.asarray(sector_codes), np.asarray(eligible)
    shape = relative['sector'].identity.shape
    if (not ids or len(set(ids)) != len(ids) or codes.shape != shape or
            e.shape != shape or e.dtype.kind != 'b' or codes.dtype.kind not in 'iu' or
            np.any((codes < -1) | (codes >= len(ids)))):
        raise ValueError('Invalid context axes')
    if not np.array_equal(relative['eligible'], e):
        raise ValueError('Stock eligibility mismatch')
    D, N = shape
    source = np.arange(D) - 1
    if not np.array_equal(integrated['daily_source_index'], source):
        raise ValueError('Sector source row mismatch')
    if integrated['daily']['regime'].shape != (D, len(ids)):
        raise ValueError('Sector daily axis mismatch')
    clock = integrated['clock_available']
    if clock.ndim != 2 or clock.shape[0] != D or integrated['joint']['state'].shape != (*clock.shape, len(ids)):
        raise ValueError('Sector slot axis mismatch')
    for h in S.HORIZONS:
        if ranking['states'][h].shape != shape or ranking['rankings']['peer'][h].score.shape != shape:
            raise ValueError('Stock ranking axis mismatch')
    index = np.full(shape, -1, dtype=np.int32)
    index[1:] = np.where(e[:-1], codes[:-1], -1)
    index.setflags(write=False)
    source.setflags(write=False)
    return Context(index, source, ids)


def snapshot(context, relative, ranking, integrated, day, slot):
    """One completed intraday checkpoint. Sector fields are gathered only here."""
    D, N = context.sector_index.shape
    clock = integrated['clock_available']
    if not (0 <= day < D and 0 <= slot < clock.shape[1]) or not clock[day, slot]:
        raise ValueError('Unavailable checkpoint')
    src = int(context.stock_source_index[day])
    index = context.sector_index[day]
    known = index >= 0
    ids = np.asarray(context.sector_ids)
    sector_id = np.full(N, '', dtype=ids.dtype)
    sector_id[known] = ids[index[known]]

    def gather(values):
        v = np.asarray(values)
        numeric = v.dtype.kind in 'fiu'
        out = np.full(N, np.nan if numeric else 'unavailable', dtype=float if numeric else 'U32')
        out[known] = v[index[known]]
        return out

    def stock(values, missing):
        return values[src].copy() if src >= 0 else np.full(N, missing, dtype=values.dtype)

    benchmark_sector = stock(relative['sector'].identity, '')
    alignment = np.full(N, 'unavailable', dtype='U16')
    comparable = known & (benchmark_sector != '')
    alignment[comparable] = np.where(sector_id[comparable] == benchmark_sector[comparable], 'same', 'changed')
    readings = {}
    for h in S.HORIZONS:
        peer = ranking['rankings']['peer'][h]
        readings[h] = dict(state=stock(ranking['states'][h], 'unavailable'),
                           score=stock(peer.score, np.nan), percentile=stock(peer.percentile, np.nan),
                           population=stock(peer.population, 0),
                           absolute=stock(relative['absolute_horizon_log'][h], np.nan),
                           **{level: stock(relative[level].horizon_log[h], np.nan) for level in K.LEVELS})
    return dict(stock_source_index=src, context_eligible=stock(relative['eligible'], False), sector_id=sector_id, stock_benchmark_sector=benchmark_sector,
                alignment=alignment, peer_level=stock(relative['peer_level'], 'unavailable'),
                peer_identity=stock(relative['peer'].identity, ''),
                peer_intended=stock(relative['peer'].intended, 0), peer_observed=stock(relative['peer'].observed, 0),
                peer_coverage=stock(relative['peer'].coverage, np.nan),
                fallback_reason=stock(relative['fallback_reason'], 'unavailable'),
                stock_provenance=str(relative['interval_provenance'][src]) if src>=0 else 'unknown',
                sector_provenance=str(integrated['reference_provenance'][day]),
                readings=readings, sector_regime=gather(integrated['daily']['regime'][day]),
                sector_strength_20=gather(integrated['daily']['strength_20'][day]),
                sector_impulse=gather(integrated['intraday']['impulse'][day,slot]),
                sector_behaviour=gather(integrated['joint']['behaviour'][day,slot]),
                sector_joint_state=gather(integrated['joint']['state'][day,slot]))
