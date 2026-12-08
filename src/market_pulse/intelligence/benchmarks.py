"""L2 benchmarks: return-based synthetic indices, leave-one-out peers and market beta.

Index returns are built from constituent returns with weights fixed before the return interval
(R_g,t = sum_i w_i,t-1 r_i,t; I_g,t = I_g,t-1 (1 + R_g,t)); share prices are never averaged.

- Equal weight (the discovery benchmark): members are the stocks eligible at the previous session's close
  with a valid return today, rebalanced daily to equal weights.
- Liquidity weight: weights from each member's median turnover over `liquidity_lookback` sessions, capped
  at `liquidity_weight_cap`, set at the first session of each month and then left to drift with returns
  (buy and hold). Groups with fewer than 1 / cap members cannot be capped and are equal weighted (labelled).
- Capitalisation weight: not built. No point-in-time market capitalisation exists in this app (labelled
  unavailable everywhere it would appear).
- Peer (leave one out): R_g,-i = (sum_j!=i r_j) / (n - 1) over the stock's industry when at least
  `peer_min_members` other members are valid, else its sector, else the tracked universe; the level used is
  recorded per stock and session.
- Market: the tracked universe equal-weight index is the relative-strength benchmark (it exists for every
  session and minute, and measures broadening leadership). Nifty 500 and Nifty 50 (NSE closes) are kept as
  context. Beta prefers Nifty 500 and falls back to the universe for a whole estimation window, labelled.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

from .settings import model

PEER_LEVELS = ("industry", "sector", "market")


@dataclass
class Groups:
    """Membership of every stock in every group of one level (macro, sector or industry)."""
    level: str
    ids: list           # group ids, e.g. "sector:capital-goods"
    names: list         # display names
    matrix: np.ndarray  # [G, N] bool
    parent: dict = field(default_factory=dict)   # group id -> parent group id

    def index(self, group_id):
        return self.ids.index(group_id)


@lru_cache(maxsize=4096)
def slug(text):
    out = "".join(ch.lower() if ch.isalnum() else "-" for ch in text)
    while "--" in out:
        out = out.replace("--", "-")
    return out.strip("-")


def build_groups(symbols, classification):
    """{level: Groups} for macro, sector and industry from {symbol: Classification}."""
    result = {}
    parents = {"macro": None, "sector": "macro", "industry": "sector"}
    for level, attribute in (("macro", "macro_sector"), ("sector", "sector"), ("industry", "industry")):
        names = sorted({getattr(classification[s], attribute) for s in symbols})
        ids = [f"{level}:{slug(n)}" for n in names]
        matrix = np.zeros((len(names), len(symbols)), dtype=bool)
        position = {n: g for g, n in enumerate(names)}
        parent = {}
        for j, s in enumerate(symbols):
            c = classification[s]
            g = position[getattr(c, attribute)]
            matrix[g, j] = True
            if parents[level]:
                upper = {"macro": c.macro_sector, "sector": c.sector}[parents[level]]
                parent[ids[g]] = f"{parents[level]}:{slug(upper)}"
        result[level] = Groups(level, ids, names, matrix, parent)
    return result


def valid_returns(ret):
    """Returns usable by the positive-price analytical model."""
    return np.isfinite(ret) & (ret > -1.0)


def prior_eligible(eligible):
    """Constituents known before the return interval."""
    before = np.zeros_like(eligible, dtype=bool)
    before[1:] = eligible[:-1]
    return before


def interval_members(eligible, ret):
    """Intended constituents with valid observed returns."""
    return prior_eligible(eligible) & valid_returns(ret)


def membership_coverage(expected, observed, matrix=None):
    """Observed fraction; NaN if no intended constituents."""
    if matrix is None:
        denominator = expected.sum(axis=1)
        numerator = observed.sum(axis=1)
    else:
        denominator = counts(expected, matrix)
        numerator = counts(observed, matrix)

    out = np.full(denominator.shape, np.nan, dtype=float)
    np.divide(numerator, denominator, out=out,
              where=denominator > 0)
    return out


def equal_weight(ret, members, matrix=None):
    """Equal-weight returns: [T] for the whole universe, or [T, G] with a [G, N] membership matrix."""
    r = np.where(members, ret, 0.0)
    if matrix is None:
        n = members.sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(n > 0, r.sum(axis=1) / n, np.nan)
    n = counts(members, matrix)
    total = counts(r, matrix)

    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n > 0, total / n, np.nan)


def counts(members, matrix):
    """Group reduction for [G,N] or interval-aligned [T,G,N]."""
    values = np.asarray(members, dtype=float)
    matrix = np.asarray(matrix)

    if values.ndim != 2:
        raise ValueError("Expected [T,N] values")

    if matrix.ndim == 2:
        if matrix.shape[1] != values.shape[1]:
            raise ValueError("Group symbol axis mismatch")
        return values @ matrix.T.astype(float)

    if matrix.ndim == 3:
        if (matrix.shape[0], matrix.shape[2]) != values.shape:
            raise ValueError("Temporal group axes mismatch")

        return np.einsum(
            "tn,tgn->tg", values, matrix,
            dtype=float, optimize=True
        )

    raise ValueError("Expected static or temporal group matrix")


def level(returns, base=100.0):
    """Strict cumulative index anchored before the first interval.

    A missing or invalid return breaks the cumulative chain.
    Subsequent returns cannot reconstruct the missing growth.
    """
    returns = np.asarray(returns, dtype=float)

    if not np.isfinite(base) or base <= 0:
        raise ValueError("Index base must be finite and positive")

    growth = np.where(
        valid_returns(returns), 1.0 + returns, np.nan
    )

    with np.errstate(over="ignore", invalid="ignore"):
        result = base * np.cumprod(growth, axis=0)

    return np.where(np.isfinite(result), result, np.nan)


def cap_weights(raw, cap):
    """Allocate capped proportional weights over positive liquidity.

    Equal-weight positive members when the cap is infeasible.
    Zero liquidity receives zero weight.
    """
    raw = np.asarray(raw, dtype=float)

    if raw.ndim != 1:
        raise ValueError("Liquidity must be one-dimensional")
    if not np.isfinite(cap) or not 0 < cap <= 1:
        raise ValueError("Weight cap must be in (0, 1]")
    if not np.isfinite(raw).all() or (raw < 0).any():
        raise ValueError("Liquidity must be finite and non-negative")

    w = np.zeros_like(raw)
    free = raw > 0
    n = int(free.sum())

    if n == 0:
        return w

    if cap * n < 1.0 - 1e-12:
        w[free] = 1.0 / n
        return w

    while free.any():
        positions = np.flatnonzero(free)
        remaining = 1.0 - w.sum()

        liquidity = raw[positions]
        scaled = liquidity / liquidity.max()
        proposed = remaining * scaled / scaled.sum()

        over = proposed > cap + 1e-12

        if not over.any():
            w[positions] = proposed
            break

        capped = positions[over]
        w[capped] = cap
        free[capped] = False

    return w


def liquidity_weighted(sessions, ret, eligible, median_turnover, matrix, cap):
    """Portfolio returns, fallback flags and coverage, all [T, G].

    Missing held returns suspend the portfolio until rebalancing.
    The cap applies at allocation, not subsequent drift.
    """
    T, N = ret.shape
    matrix = np.asarray(matrix)

    if matrix.ndim == 2:
        if matrix.shape[1] != N:
            raise ValueError("Group symbol axis mismatch")
        G = matrix.shape[0]
    elif matrix.ndim == 3:
        if (matrix.shape[0], matrix.shape[2]) != (T, N):
            raise ValueError("Temporal group axes mismatch")
        G = matrix.shape[1]
    else:
        raise ValueError("Invalid group matrix")

    out = np.full((T, G), np.nan)
    coverage = np.full((T, G), np.nan)
    weights = np.zeros((G, N))
    uncappable = np.zeros((T, G), dtype=bool)
    fallback = np.zeros(G, dtype=bool)
    broken = np.zeros(G, dtype=bool)

    for t in range(1, T):
        previous, current = sessions[t - 1], sessions[t]
        new_month = (
            (current.year, current.month)
            != (previous.year, previous.month)
        )

        liquidity = median_turnover[t - 1]
        valid_liquidity = np.isfinite(liquidity) & (liquidity > 0)

        for g in range(G):
            if new_month:
                broken[g] = False
                weights[g] = 0.0
                fallback[g] = False

            if not broken[g] and weights[g].sum() == 0:
                allocation_group = (
                    matrix[g] if matrix.ndim == 2
                    else matrix[t, g]
                )

                members = allocation_group & eligible[t - 1] & valid_liquidity
                n = int(members.sum())
                fallback[g] = n > 0 and n * cap < 1.0 - 1e-12

                if n:
                    weights[g, members] = cap_weights(
                        liquidity[members], cap
                    )

        uncappable[t] = fallback

        r = ret[t]
        ok = valid_returns(r)
        grown = np.where(ok, r, 0.0)

        for g in range(G):
            if broken[g]:
                continue

            held = weights[g] > 0

            if not held.any():
                continue

            if np.any(held & ~ok):
                coverage[t, g] = weights[g, ok].sum()
                broken[g] = True
                continue

            coverage[t, g] = 1.0
            out[t, g] = float(weights[g] @ grown)
            weights[g] *= 1.0 + grown
            weights[g] /= weights[g].sum()

    return out, uncappable, coverage


def leave_one_out(ret, members, industry, sector, min_peers):
    """Peer returns [T, N] and the level used [T, N] (0 industry, 1 sector, 2 market, -1 none)."""
    T, N = ret.shape
    r = np.where(members, ret, 0.0)
    m = members.astype(float)
    peer = np.full((T, N), np.nan)
    used = np.full((T, N), -1, dtype=np.int8)
    universe_sum, universe_n = r.sum(axis=1, keepdims=True), m.sum(axis=1, keepdims=True)
    candidates = []
    for k, matrix in enumerate((industry, sector)):
        matrix = np.asarray(matrix, dtype=bool)

        totals = counts(r, matrix)
        numbers = counts(m, matrix)

        if totals.shape[1] == 0:
            continue

        if matrix.ndim == 2:
            assigned = matrix.any(axis=0)[None, :]

            if (matrix.sum(axis=0) > 1).any():
                raise ValueError("Ambiguous peer classification")

            group_of = np.argmax(matrix, axis=0)
            sums = totals[:, group_of]
            ns = numbers[:, group_of]
        else:
            assigned = matrix.any(axis=1)

            if (matrix.sum(axis=1) > 1).any():
                raise ValueError("Ambiguous temporal peer classification")

            group_of = np.argmax(matrix, axis=1)
            sums = np.take_along_axis(totals, group_of, axis=1)
            ns = np.take_along_axis(numbers, group_of, axis=1)

        sums = np.where(assigned, sums, np.nan)
        ns = np.where(assigned, ns, np.nan)

        candidates.append((k, sums, ns))
    candidates.append((2, np.repeat(universe_sum, N, axis=1), np.repeat(universe_n, N, axis=1)))
    for k, sums, ns in reversed(candidates):  # finest level that qualifies wins: written last
        others = ns - m
        ok = others >= min_peers
        with np.errstate(invalid="ignore", divide="ignore"):
            value = (sums - r) / others
        peer = np.where(ok, value, peer)
        used = np.where(ok, k, used)
    return peer, used


def index_returns(close):
    """Simple returns from consecutive finite positive prices."""
    close = np.asarray(close, dtype=float)
    out = np.full(close.shape, np.nan)

    valid = np.isfinite(close) & (close > 0)
    pairs = valid[1:] & valid[:-1]

    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        values = close[1:] / close[:-1] - 1.0

    out[1:] = np.where(
        pairs & valid_returns(values), values, np.nan
    )

    return out


def rolling_beta(ret, market, window, min_obs):
    """OLS beta of each stock on the market over the last `window` rows ending at t (rows <= t only)."""
    T, N = ret.shape
    beta = np.full((T, N), np.nan)
    for t in range(T):
        s = max(0, t + 1 - window)
        y = ret[s:t + 1]
        x = market[s:t + 1][:, None]
        ok = valid_returns(y) & valid_returns(x)
        n = ok.sum(axis=0)
        xs = np.where(ok, x, 0.0)
        ys = np.where(ok, y, 0.0)
        with np.errstate(invalid="ignore", divide="ignore"):
            mx = xs.sum(axis=0) / n
            my = ys.sum(axis=0) / n
            cov = (np.where(ok, (x - mx) * (y - my), 0.0)).sum(axis=0)
            var = (np.where(ok, (x - mx) ** 2, 0.0)).sum(axis=0)
            b = cov / var
        beta[t] = np.where((n >= min_obs) & (var > 0) & np.isfinite(b), b, np.nan)
    return beta


BETA_NIFTY = "Nifty 500"
BETA_UNIVERSE = "universe equal weight"
BETA_UNAVAILABLE = "unavailable"


def beta_with_source(ret, primary, fallback, window, min_obs,
                     *, provisional=False):
    """Estimate beta against one market factor per series and window.

    Prefer Nifty 500. Use the universe only if the preferred
    estimate is unavailable. Never splice the two return series.
    Provisional observations never enter daily beta estimation.
    """
    end = max(0, len(ret) - int(provisional))

    preferred = rolling_beta(
        ret[:end], primary[:end], window, min_obs
    )
    alternative = rolling_beta(
        ret[:end], fallback[:end], window, min_obs
    )

    has_primary = np.isfinite(preferred)
    has_fallback = np.isfinite(alternative)

    beta = np.full(ret.shape, np.nan)
    source = np.full(ret.shape, BETA_UNAVAILABLE, dtype="U32")

    beta[:end] = np.where(
        has_primary, preferred,
        np.where(has_fallback, alternative, np.nan)
    )

    source[:end] = np.where(
        has_primary, BETA_NIFTY,
        np.where(has_fallback, BETA_UNIVERSE, BETA_UNAVAILABLE)
    )

    if provisional and end:
        beta[end:] = beta[end - 1]
        source[end:] = source[end - 1]

    return beta, source


def beta_factor(primary, fallback, source):
    """Select market returns matching each beta's recorded source."""
    return np.where(
        source == BETA_NIFTY,
        np.asarray(primary)[:, None],
        np.where(
            source == BETA_UNIVERSE,
            np.asarray(fallback)[:, None],
            np.nan
        )
    )


@dataclass
class Benchmarks:
    members: np.ndarray            # [T, N] interval membership
    market: np.ndarray             # [T] universe equal weight (relative-strength benchmark)
    market_source: str
    nifty500: np.ndarray           # [T]
    nifty50: np.ndarray            # [T]
    beta_market: np.ndarray        # [T] preferred Nifty 500 returns
    beta_market_source: np.ndarray # [T, N] estimation source per stock
    groups: dict                   # level -> Groups
    group_ew: dict                 # level -> [T, G]
    group_n: dict                  # level -> [T, G] members inside the interval
    group_lw: dict                 # level -> [T, G]
    group_lw_uncappable: dict      # level -> [T, G] fallback flags
    universe_lw: np.ndarray        # [T]
    peer: np.ndarray               # [T, N]
    peer_level: np.ndarray         # [T, N]
    beta: np.ndarray               # [T, N]
    notes: list = field(default_factory=list)
    provisional: bool = False
    market_ew_coverage: np.ndarray | None = None
    group_ew_coverage: dict = field(default_factory=dict)
    group_lw_coverage: dict = field(default_factory=dict)
    universe_lw_coverage: np.ndarray | None = None
    universe_lw_uncappable: np.ndarray | None = None


def compute(panel, eligible, median_turnover, groups, settings=None):
    settings = settings or model()
    b = settings["benchmarks"]
    ret = panel.ret
    expected = prior_eligible(eligible)
    members = interval_members(eligible, ret)
    market_coverage = membership_coverage(expected, members)
    market = equal_weight(ret, members)
    nifty500 = index_returns(panel.index_close.get("Nifty 500", np.full(panel.T, np.nan)))
    nifty50 = index_returns(panel.index_close.get("Nifty 50", np.full(panel.T, np.nan)))
    factor = nifty500
    group_ew, group_n, group_lw, uncappable = {}, {}, {}, {}
    ew_coverage, lw_coverage = {}, {}
    interval_groups = {}

    for name, g in groups.items():
        matrix = (
            g.interval_matrix if g.matrix.ndim == 3
            else g.matrix
        )

        interval_groups[name] = matrix

        group_ew[name] = equal_weight(ret, members, matrix)
        group_n[name] = counts(members, matrix)

        ew_coverage[name] = membership_coverage(
            expected, members, matrix
        )

        group_lw[name], uncappable[name], lw_coverage[name] = liquidity_weighted(
            panel.sessions, ret, eligible, median_turnover,
            matrix, b["liquidity_weight_cap"]
        )
    universe_lw, universe_flags, universe_coverage = liquidity_weighted(panel.sessions, ret, eligible, median_turnover,
                                        np.ones((1, panel.N), dtype=bool), b["liquidity_weight_cap"])
    peer, peer_level = leave_one_out(
        ret, members, interval_groups["industry"],
        interval_groups["sector"], b["peer_min_members"]
    )
    beta, factor_source = beta_with_source(
        ret, factor, market,
        b["beta_lookback"], b["beta_min_history"],
        provisional=panel.provisional
    )
    notes = []
    if panel.provisional:
        notes.append("Daily beta is frozen at the last completed session")
    return Benchmarks(members, market, "universe equal weight", nifty500, nifty50, factor, factor_source,
                      groups, group_ew, group_n, group_lw, uncappable, universe_lw[:, 0], peer, peer_level,
                      beta, notes, provisional=panel.provisional,
                      market_ew_coverage=market_coverage,
                      group_ew_coverage=ew_coverage,
                      group_lw_coverage=lw_coverage,
                      universe_lw_coverage=universe_coverage[:, 0],
                      universe_lw_uncappable=universe_flags[:, 0])
