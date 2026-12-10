"""Causal participation research; no database access or trading decisions."""
from __future__ import annotations
from enum import IntEnum
import numpy as np

MODEL_VERSION = 'participation-0.1-research'

class Status(IntEnum):
    AVAILABLE = 0
    INELIGIBLE = 1
    STRUCTURAL = 2
    WARMUP = 3
    CURRENT_MISSING = 4
    HISTORY_MISSING = 5
    UNIT_RESET = 6


def calibrate(current, eligible, *, history=None, opportunity=None,
              epoch=None, windows=(20, 40), ratio=True, interval=False):
    """Fixed previous opportunities, complete history, no current-row fit.

    history may be a stricter retrospective source qualification, but row s
    must be knowable by the time any later row t uses it. current is never
    masked by information from the future. interval requires eligibility
    from the opening endpoint of the earliest calibration interval.
    """
    x = np.asarray(current, dtype=float)
    e = np.asarray(eligible, dtype=bool)
    h = x if history is None else np.asarray(history, dtype=float)
    if x.ndim != 2 or e.shape != x.shape or h.shape != x.shape:
        raise ValueError('aligned two-dimensional arrays required')
    T, N = x.shape
    op = np.ones(T, bool) if opportunity is None else np.asarray(opportunity, bool)
    ep = np.zeros(x.shape, dtype=np.int64) if epoch is None else np.asarray(epoch)
    if op.shape != (T,) or ep.shape != x.shape or ep.dtype.kind not in 'iu':
        raise ValueError('invalid opportunity or epoch axes')
    if np.any(ep[1:] < ep[:-1]):
        raise ValueError('epoch must be nondecreasing')
    if interval and T and op[0]:
        raise ValueError('first row cannot be an interval opportunity')
    positions = np.flatnonzero(op)
    out = {}
    for w in windows:
        if not isinstance(w, int) or w < 1 or w > 32767 or w in out:
            raise ValueError('invalid or duplicate history window')
        p = np.full(x.shape, np.nan)
        r = np.full(x.shape, np.nan)
        m = np.full(x.shape, np.nan)
        support = np.zeros(x.shape, np.int16)
        status = np.full(x.shape, Status.STRUCTURAL, np.uint8)
        status[~e] = Status.INELIGIBLE
        for k, t in enumerate(positions):
            active = e[t]
            status[t, active] = Status.WARMUP
            if k < w:
                continue
            prior = positions[k-w:k]
            start = int(prior[0]) - int(interval)
            if start < 0:
                raise ValueError('missing opening endpoint')
            hist = h[prior]
            valid = np.isfinite(hist)
            now = np.isfinite(x[t])
            if ratio:
                valid &= hist >= 0
                now &= x[t] >= 0
            count = valid.sum(axis=0)
            support[t] = count
            continuous = e[start:t+1].all(axis=0)
            same_units = ep[start] == ep[t]
            status[t, active] = Status.HISTORY_MISSING
            status[t, active & ~continuous] = Status.INELIGIBLE
            status[t, active & continuous & ~same_units] = Status.UNIT_RESET
            status[t, active & continuous & same_units & ~now] = Status.CURRENT_MISSING
            ok = active & continuous & same_units & now & (count == w)
            if not ok.any():
                continue
            v = hist[:, ok]
            cur = x[t, ok]
            p[t, ok] = 100*((v < cur).sum(axis=0)+.5*(v == cur).sum(axis=0))/w
            med = np.median(v, axis=0)
            m[t, ok] = med
            if ratio:
                rr = np.full(med.shape, np.nan)
                with np.errstate(over='ignore', divide='ignore', invalid='ignore'):
                    np.divide(cur, med, out=rr, where=med > 0)
                rr[~np.isfinite(rr)] = np.nan
                r[t, ok] = rr
            status[t, ok] = Status.AVAILABLE
        out[w] = dict(percentile=p, median=m, ratio=r, support=support, status=status)
    return out


def minute_history(prefixes, official):
    """Ex-post checks for PRIOR baseline rows only; never mask current replay.

    Any contradiction at any supplied clock quarantines that stock-day across
    clocks. No official comparison means unqualified, not a confirmed defect.
    This does not establish matching exchange counting conventions.
    """
    full = np.asarray(official, dtype=float)
    if full.ndim != 2 or not prefixes:
        raise ValueError('invalid minute inputs')
    known = np.isfinite(full) & (full > 0)
    bad = np.zeros(full.shape, bool)
    data = {}
    for key, val in prefixes.items():
        x = np.asarray(val, dtype=float)
        if x.shape != full.shape:
            raise ValueError('minute axis mismatch')
        bad |= known & np.isfinite(x) & (x > full)
        data[key] = x
    qualified = {k: np.where(known & ~bad & np.isfinite(x) & (x >= 0), x, np.nan)
                 for k, x in data.items()}
    return qualified, bad, known


def available_at(policy_time, *, mode, received_at=None, validated_at=None):
    """Operational caller must supply times for the exact accepted version."""
    def aware(t):
        return t is not None and t.utcoffset() is not None
    if not aware(policy_time):
        raise ValueError('timezone-aware policy time required')
    if mode == 'historical_assumed':
        return policy_time
    if mode != 'operational':
        raise ValueError('unknown availability mode')
    if not aware(received_at) or not aware(validated_at):
        return None
    if validated_at < received_at:
        raise ValueError('validation precedes receipt')
    return max(policy_time, received_at, validated_at)
