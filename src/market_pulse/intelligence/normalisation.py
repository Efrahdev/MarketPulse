"""L3 normalisation: one scoring contract for every feature, calibrated point in time.

Three representations are kept for every scored feature: the raw value, the score (0-100) and the
cross-sectional percentile. They are not interchangeable: in a falling market the top-ranked stock still
has a high percentile, but its score stays below 50 when its relative return is negative.

    signed  (relative returns, acceleration)  z = x / max(s, floor);  S = 50 + 50 tanh(z / 2)
            s = 1.4826 x median|x| over EARLIER sessions only (robust scale; zero stays exactly 50)
    ratio   (relative volume, delivery surprise)  the same on log(x): a ratio of 1 (normal) scores 50,
            and a high score means unusual activity, not bullishness
    level   (volatility, beta)  centred on the historical median: z = (x - median) / max(s, floor)
    bounded01  (breadth, persistence: shares 0..1)  S = 100 x
    bounded11  (directional balances -1..+1)       S = 50 + 50 x
    flag       (yes/no)  S = 100 x

Calibration uses the pooled values of eligible entities over the previous `calibration_window` sessions,
never the session being scored. Until `calibration_min_sessions` earlier sessions exist the scale comes from
the session's own cross-section, and the snapshot labels the feature `cross_section`. Parameters are stored
with every snapshot, so any published score can be recomputed exactly.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from .settings import model

ROBUST = 1.4826
SCALED = ("signed", "ratio", "level")


@dataclass(frozen=True)
class Calibration:
    method: str        # history | cross_section | none
    sessions: int      # earlier sessions in the pool
    center: float
    scale: float

    def as_dict(self):
        return asdict(self)


def transform(x, kind):
    if kind == "ratio":
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(x > 0, np.log(x), np.nan)
    return x


def calibrate(values, mask, t, kind, floor=0.0, settings=None):
    """Calibration for scoring row t of `values` [T, K] (K stocks or groups)."""
    settings = settings or model()
    n = settings["normalisation"]
    if kind not in SCALED:
        return Calibration("fixed", 0, 0.0, 1.0)
    x = transform(values, kind)
    start = max(0, t - n["calibration_window"])
    pool = x[start:t]
    keep = mask[start:t] & ~np.isnan(pool)
    sessions = int(keep.any(axis=1).sum())
    method = "history"
    sample = pool[keep]
    if sessions < n["calibration_min_sessions"]:
        method = "cross_section"
        today = mask[t] & ~np.isnan(x[t])
        sample = x[t][today]
    if sample.size == 0:
        return Calibration("none", sessions, 0.0, float("nan"))
    center = float(np.median(sample)) if kind == "level" else 0.0
    scale = ROBUST * float(np.median(np.abs(sample - center)))
    return Calibration(method, sessions, center, max(scale, floor) if floor else scale)


def score(x, kind, cal=None, divisor=None):
    """Scores 0-100 for raw values `x` (any shape) of one feature."""
    divisor = divisor or model()["normalisation"]["tanh_divisor"]
    x = np.asarray(x, dtype=float)
    if kind in SCALED:
        if cal is None or not np.isfinite(cal.scale) or cal.scale <= 0:
            return np.full(x.shape, np.nan)
        z = (transform(x, kind) - cal.center) / cal.scale
        return 50.0 + 50.0 * np.tanh(z / divisor)
    if kind in ("bounded01", "flag"):
        return 100.0 * np.clip(x, 0.0, 1.0)
    if kind == "bounded11":
        return 50.0 + 50.0 * np.clip(x, -1.0, 1.0)
    return np.full(x.shape, np.nan)  # raw: not scored


def score_row(values, mask, t, kind, floor=0.0, settings=None):
    """(scores [K] for row t, calibration)."""
    cal = calibrate(values, mask, t, kind, floor, settings)
    return score(values[t], kind, cal), cal


def score_all(values, mask, kind, floor=0.0, settings=None):
    """Scores for every row, each calibrated only on rows before it (replay). Returns ([T, K], [Calibration])."""
    T = values.shape[0]
    out = np.full(values.shape, np.nan)
    cals = []
    for t in range(T):
        out[t], cal = score_row(values, mask, t, kind, floor, settings)
        cals.append(cal)
    return out, cals


def weighted(components, weights, critical=()):
    """Missing-data policy for composites (11.2): S = sum(w s) / sum(w) over available components.

    `components`: {name: array}; returns (score, coverage = available weight / total weight). A missing
    critical component suppresses the score (NaN) instead of being replaced."""
    names = list(weights)
    shape = np.shape(next(iter(components.values())))
    total = sum(weights[k] for k in names)
    num = np.zeros(shape)
    den = np.zeros(shape)
    suppressed = np.zeros(shape, dtype=bool)
    for k in names:
        s = np.asarray(components.get(k, np.full(shape, np.nan)), dtype=float)
        ok = ~np.isnan(s)
        num += np.where(ok, weights[k] * s, 0.0)
        den += np.where(ok, weights[k], 0.0)
        if k in critical:
            suppressed |= ~ok
    with np.errstate(invalid="ignore", divide="ignore"):
        value = np.where((den > 0) & ~suppressed, num / den, np.nan)
    return value, den / total


def contributions(components, weights, index):
    """Explanation: each component's signed contribution w (s - 50) / sum(w over available) at one index.
    The contributions add up to (score - 50)."""
    available = {k: float(np.asarray(components[k])[index]) for k in weights
                 if k in components and not np.isnan(np.asarray(components[k])[index])}
    den = sum(weights[k] for k in available)
    if den == 0:
        return {}
    return {k: weights[k] * (s - 50.0) / den for k, s in available.items()}
