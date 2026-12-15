"""Small, exact statistics shared by the app's odds and the backtest's evidence ledger (tracker items 16 and 26).

Pure maths with no data access, so the live app and `backtest/` can both import it without either importing the
other. numpy and the standard library only (the app ships without scipy).

- `beta_cdf` / `beta_ppf`: the regularised incomplete beta function and its inverse (continued fraction, then
  bisection), accurate to about 1e-10, which is far finer than any count of trades can justify.
- `jeffreys_interval(k, n)`: the interval for a hit rate after k hits in n independent cases, from the
  Beta(k + 1/2, n - k + 1/2) posterior. It behaves well at 0 and n hits, where the textbook normal interval
  collapses to a single point.
- `spearman`: rank correlation of two vectors, ignoring pairs with a missing value.
- `bootstrap_mean_ci`: a percentile interval for a mean, resampling whole observations with a fixed seed.
"""
from __future__ import annotations

import math

import numpy as np


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (modified Lentz)."""
    tiny, eps = 1e-300, 3e-16
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def beta_cdf(x: float, a: float, b: float) -> float:
    """P(X <= x) for X ~ Beta(a, b), a and b > 0."""
    if a <= 0 or b <= 0:
        raise ValueError("beta parameters must be positive")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    ln_front = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    front = math.exp(ln_front)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def beta_ppf(q: float, a: float, b: float) -> float:
    """The x with beta_cdf(x, a, b) = q (bisection: monotone, always converges)."""
    if not 0.0 <= q <= 1.0:
        raise ValueError("q must be within [0, 1]")
    if q == 0.0:
        return 0.0
    if q == 1.0:
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if beta_cdf(mid, a, b) < q:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-12:
            break
    return 0.5 * (lo + hi)


def jeffreys_interval(k: float, n: float, level: float = 0.90) -> tuple[float, float]:
    """Equal-tailed Jeffreys interval for a hit rate: k hits in n independent cases (k may be fractional when
    cases are weighted). By convention the lower end is 0 when k = 0 and the upper end is 1 when k = n."""
    if n <= 0:
        return (0.0, 1.0)
    if not 0 <= k <= n:
        raise ValueError("hits must be between 0 and the number of cases")
    tail = (1.0 - level) / 2.0
    a, b = k + 0.5, n - k + 0.5
    lo = 0.0 if k == 0 else beta_ppf(tail, a, b)
    hi = 1.0 if k == n else beta_ppf(1.0 - tail, a, b)
    return (lo, hi)


def spearman(a, b, min_pairs: int = 5) -> float:
    """Spearman rank correlation over pairs where both values exist; NaN below `min_pairs` or with no spread.
    Ties take their average rank."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    ok = ~np.isnan(a) & ~np.isnan(b)
    if ok.sum() < min_pairs:
        return float("nan")
    ra, rb = rank(a[ok]), rank(b[ok])
    if ra.std() == 0 or rb.std() == 0:
        return float("nan")
    return float(np.corrcoef(ra, rb)[0, 1])


def rank(x: np.ndarray) -> np.ndarray:
    """0-based ranks; tied values share their average rank."""
    _, inverse, counts = np.unique(x, return_inverse=True, return_counts=True)
    return (np.cumsum(counts) - (counts + 1) / 2.0)[inverse]


def bootstrap_mean_ci(values, level: float = 0.90, draws: int = 2000, seed: int = 7) -> tuple[float, float] | None:
    """Percentile interval for the mean of independent observations; None with fewer than 3."""
    v = np.asarray([x for x in values if x is not None and not math.isnan(x)], dtype=float)
    if v.size < 3:
        return None
    rng = np.random.default_rng(seed)
    means = v[rng.integers(0, v.size, size=(draws, v.size))].mean(axis=1)
    tail = (1.0 - level) / 2.0
    return (float(np.quantile(means, tail)), float(np.quantile(means, 1.0 - tail)))
