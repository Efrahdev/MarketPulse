"""H60 leadership (logged, never ranked): tells a new leader (H20 positive, H60 not) from an established one.

Same audited kernel and the same descriptive rule as L+ at horizon 60 (peer rank >= 80, positive absolute and
peer-relative 60-session logs, eligible today). No 20 bp gate: the thesis froze that gate for H20 only, and
this value is a label, not a candidate rule.
"""
from ..live import leadership

LENS = "stock.leadership_h60"
HORIZON = 60


def measure(run):
    return leadership.measure(run, HORIZON, scale_gate=False)


def maturity(h20, h60):
    """[T, N] object: 'new' (H20 positive, H60 known not positive), 'established' (both positive),
    'unknown' (H20 positive, H60 unknown or ineligible), None when H20 is not positive."""
    import numpy as np
    out = np.full(h20.state.shape, None, dtype=object)
    pos = h20.state == leadership.POSITIVE
    out[pos & (h60.state == leadership.POSITIVE)] = "established"
    out[pos & (h60.state == leadership.NOT_POSITIVE)] = "new"
    out[pos & np.isin(h60.state, (leadership.UNKNOWN, leadership.INELIGIBLE))] = "unknown"
    return out
