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
  context and as the market factor for beta (Nifty 500; the universe index where it is missing, labelled).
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


def interval_members(eligible, ret):
    """[T, N] stocks inside each return interval: eligible at the previous close, valid return today."""
    before = np.vstack([eligible[:1], eligible[:-1]])
    return before & ~np.isnan(ret)


def equal_weight(ret, members, matrix=None):
    """Equal-weight returns: [T] for the whole universe, or [T, G] with a [G, N] membership matrix."""
    r = np.where(members, ret, 0.0)
    if matrix is None:
        n = members.sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(n > 0, r.sum(axis=1) / n, np.nan)
    m = matrix.T.astype(float)
    n = members.astype(float) @ m
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n > 0, (r @ m) / n, np.nan)


def counts(members, matrix):
    return members.astype(float) @ matrix.T.astype(float)


def level(returns, base=100.0):
    """Index level from returns (a missing return leaves the level unchanged and is reported separately)."""
    growth = 1.0 + np.where(np.isnan(returns), 0.0, returns)
    return base * np.cumprod(growth, axis=0)


def cap_weights(raw, cap):
    """Proportional weights with no weight above `cap` (excess shared among the rest, repeated)."""
    w = np.asarray(raw, dtype=float)
    total = w.sum()
    if total <= 0 or len(w) == 0:
        return w
    w = w / total
    if cap * len(w) < 1.0 - 1e-12:  # cannot be capped: equal weights
        return np.full(len(w), 1.0 / len(w))
    for _ in range(len(w)):
        over = w > cap + 1e-12
        if not over.any():
            break
        excess = (w[over] - cap).sum()
        w[over] = cap
        free = ~over & (w < cap)
        if not free.any():
            break
        w[free] += excess * w[free] / w[free].sum()
    return w


def liquidity_weighted(sessions, ret, eligible, median_turnover, matrix, cap):
    """Monthly-rebalanced, capped, drifting liquidity-weighted returns [T, G] and an `uncappable` [G] flag."""
    T, N = ret.shape
    G = matrix.shape[0]
    out = np.full((T, G), np.nan)
    weights = np.zeros((G, N))
    uncappable = matrix.sum(axis=1) * cap < 1.0
    for t in range(1, T):
        new_month = sessions[t].month != sessions[t - 1].month
        for g in range(G):
            if new_month or weights[g].sum() == 0:  # rebalance with what was known at the previous close
                members = matrix[g] & eligible[t - 1] & ~np.isnan(median_turnover[t - 1])
                weights[g] = 0.0
                if members.any():
                    weights[g, members] = cap_weights(median_turnover[t - 1, members], cap)
        r = ret[t]
        ok = ~np.isnan(r)
        grown = np.where(ok, r, 0.0)
        for g in range(G):
            w = weights[g] * ok
            total = w.sum()
            if total > 0:
                out[t, g] = float(w @ grown) / total
                weights[g] = weights[g] * (1.0 + grown)  # buy and hold until the next rebalance
                weights[g] /= weights[g].sum()
    return out, uncappable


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
        group_of = np.argmax(matrix, axis=0)  # every stock is in exactly one group per level
        sums = (r @ matrix.T.astype(float))[:, group_of]
        ns = (m @ matrix.T.astype(float))[:, group_of]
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
    out = np.full(close.shape, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        out[1:] = close[1:] / close[:-1] - 1.0
    return out


def rolling_beta(ret, market, window, min_obs):
    """OLS beta of each stock on the market over the last `window` rows ending at t (rows <= t only)."""
    T, N = ret.shape
    beta = np.full((T, N), np.nan)
    for t in range(T):
        s = max(0, t + 1 - window)
        y = ret[s:t + 1]
        x = market[s:t + 1][:, None]
        ok = ~np.isnan(y) & ~np.isnan(x)
        n = ok.sum(axis=0)
        xs = np.where(ok, x, 0.0)
        ys = np.where(ok, y, 0.0)
        with np.errstate(invalid="ignore", divide="ignore"):
            mx = xs.sum(axis=0) / n
            my = ys.sum(axis=0) / n
            cov = (np.where(ok, (x - mx) * (y - my), 0.0)).sum(axis=0)
            var = (np.where(ok, (x - mx) ** 2, 0.0)).sum(axis=0)
            b = cov / var
        beta[t] = np.where((n >= min_obs) & (var > 0), b, np.nan)
    return beta


@dataclass
class Benchmarks:
    members: np.ndarray            # [T, N] interval membership
    market: np.ndarray             # [T] universe equal weight (relative-strength benchmark)
    market_source: str
    nifty500: np.ndarray           # [T]
    nifty50: np.ndarray            # [T]
    beta_market: np.ndarray        # [T] factor used for beta
    beta_market_source: list       # per session: "Nifty 500" | "universe equal weight"
    groups: dict                   # level -> Groups
    group_ew: dict                 # level -> [T, G]
    group_n: dict                  # level -> [T, G] members inside the interval
    group_lw: dict                 # level -> [T, G]
    group_lw_uncappable: dict
    universe_lw: np.ndarray        # [T]
    peer: np.ndarray               # [T, N]
    peer_level: np.ndarray         # [T, N]
    beta: np.ndarray               # [T, N]
    notes: list = field(default_factory=list)


def compute(panel, eligible, median_turnover, groups, settings=None):
    settings = settings or model()
    b = settings["benchmarks"]
    ret = panel.ret
    members = interval_members(eligible, ret)
    market = equal_weight(ret, members)
    nifty500 = index_returns(panel.index_close.get("Nifty 500", np.full(panel.T, np.nan)))
    nifty50 = index_returns(panel.index_close.get("Nifty 50", np.full(panel.T, np.nan)))
    factor = np.where(np.isnan(nifty500), market, nifty500)
    factor_source = ["Nifty 500" if not np.isnan(v) else "universe equal weight" for v in nifty500]
    group_ew, group_n, group_lw, uncappable = {}, {}, {}, {}
    for name, g in groups.items():
        group_ew[name] = equal_weight(ret, members, g.matrix)
        group_n[name] = counts(members, g.matrix)
        group_lw[name], uncappable[name] = liquidity_weighted(panel.sessions, ret, eligible, median_turnover,
                                                              g.matrix, b["liquidity_weight_cap"])
    universe_lw, _ = liquidity_weighted(panel.sessions, ret, eligible, median_turnover,
                                        np.ones((1, panel.N), dtype=bool), b["liquidity_weight_cap"])
    peer, peer_level = leave_one_out(ret, members, groups["industry"].matrix, groups["sector"].matrix,
                                     b["peer_min_members"])
    beta = rolling_beta(ret, factor, b["beta_lookback"], b["beta_min_history"])
    notes = []
    if panel.provisional and np.isnan(nifty500[-1]):
        notes.append("Nifty 500 has no intraday feed: beta uses the universe equal-weight index today")
    return Benchmarks(members, market, "universe equal weight", nifty500, nifty50, factor, factor_source,
                      groups, group_ew, group_n, group_lw, uncappable, universe_lw[:, 0], peer, peer_level,
                      beta, notes)
