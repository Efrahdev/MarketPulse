"""L4 bottom-up aggregation: group evidence is built from constituent evidence, never from final scores of
other groups.

For each level (market, macro sector, sector, industry) and session the engine keeps the sufficient
statistics of the discovery features of the valid members (count, sum, sum of squares), which add up
exactly from industry to sector to market (tests check the roll-up), plus the non-additive measures
calculated from the members themselves (breadth, leadership concentration, top contributors).

Membership: the classification as of the snapshot session; members are the stocks eligible that session.
A member is valid for a feature when its value exists. Coverage = valid / eligible members.

Breadth change uses a fixed cohort: the members valid both today and k sessions ago. A group can never
gain breadth because weak members stopped reporting or left.

Leadership concentration (10.4): each member's contribution to the group's mean 20-session relative return
is c_i = rs_i / n. q_i = max(c_i, 0) / sum max(c_j, 0); N_eff = 1 / sum q_i^2 = (sum c+)^2 / sum (c+)^2;
zero when nobody contributes positively. Diversity = N_eff / valid members (0..1).

Group index features (relative strength, acceleration, persistence) are calculated on the group's
equal-weight index (benchmarks.py), an explicitly constructed group portfolio, with the same functions as
the stock features.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .benchmarks import Groups
from .features import lag, window_mean, window_sum
from .panel import restated

ADDITIVE = ("rs_market_5", "rs_market_20", "acceleration", "abs_ret_20", "directional_volume_10")


@dataclass
class Evidence:
    level: str
    ids: list
    names: list
    parent: dict
    matrix: np.ndarray        # [G, N]
    values: dict              # measure -> [T, G]
    stats: dict               # feature -> {"n", "sum", "sumsq"} each [T, G]
    top: list = field(default_factory=list)
    parents: tuple | None = None

    def matrix_at(self, t):
        return self.matrix[t] if self.matrix.ndim == 3 else self.matrix

    def parent_at(self, t):
        return self.parents[t] if self.parents is not None else self.parent


def _reduce(x, m):
    """Reduce [T,N] through static [N,G] or temporal [T,N,G]."""
    if m.ndim == 2:
        return x @ m

    if m.ndim == 3:
        return np.einsum(
            "tn,tng->tg", x, m,
            dtype=float, optimize=True
        )

    raise ValueError("Invalid aggregation membership matrix")


def _group_sum(x, valid, m):
    return _reduce(np.where(valid, x, 0.0), m)


def effective_contributors(c, valid, m):
    """N_eff = 1 / sum(q^2), q_i = max(c_i, 0) / sum max(c_j, 0), per row and group ([T, N] @ [N, G]).
    Equal to (sum c+)^2 / sum (c+)^2; zero when no member contributes positively (10.4)."""
    pos = np.where(valid, np.maximum(c, 0.0), 0.0)
    s1 = _reduce(pos, m)
    s2 = _reduce(pos * pos, m)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(s2 > 0, s1 * s1 / s2, 0.0)


def build(level, groups: Groups, panel, bench, feats, stock_scores, eligible, *, top_rows=(-1,)):
    """Evidence for one level. `groups` may be the one-group market level."""
    m = np.swapaxes(groups.matrix, -1, -2).astype(float)
    T, G = panel.T, len(groups.ids)
    fv = feats.values
    out = {}
    n_eligible = _reduce(eligible.astype(float), m)
    out["eligible_members"] = n_eligible
    rs20 = fv["rs_market_20"]
    valid20 = eligible & ~np.isnan(rs20)
    n_valid = _reduce(valid20.astype(float), m)
    out["valid_members"] = n_valid
    with np.errstate(invalid="ignore", divide="ignore"):
        out["coverage"] = np.where(n_eligible > 0, n_valid / n_eligible, np.nan)
    stats = {}
    for name in ADDITIVE:
        x = fv[name]
        ok = eligible & ~np.isnan(x)
        stats[name] = {"n": _reduce(ok.astype(float), m), "sum": _group_sum(x, ok, m), "sumsq": _group_sum(x * x, ok, m)}

    def share(mask_true, base):
        cnt = _reduce((base & mask_true).astype(float), m)
        den = _reduce(base.astype(float), m)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(den > 0, cnt / den, np.nan), cnt

    def mean_of(x, base):
        ok = base & ~np.isnan(x)
        den = _reduce(ok.astype(float), m)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(den > 0, _group_sum(x, ok, m) / den, np.nan)

    # intensity: mean member strength score (equal stock); the equal-industry version is added by compute
    out["intensity"] = mean_of(stock_scores["rs_market_20"], valid20)
    out["mean_rs_20"] = mean_of(rs20, valid20)
    out["breadth_20"], out["outperforming_20"] = share(rs20 > 0, valid20)
    v5 = eligible & ~np.isnan(fv["rs_market_5"])
    out["breadth_5"], _ = share(fv["rs_market_5"] > 0, v5)
    va = eligible & ~np.isnan(fv["acceleration"])
    out["breadth_acceleration"], _ = share(fv["acceleration"] > 0, va)
    vabs = eligible & ~np.isnan(fv["abs_ret_20"])
    out["breadth_absolute"], _ = share(fv["abs_ret_20"] > 0, vabs)
    vb = eligible & ~np.isnan(fv["rel_breakout_20"])
    out["breadth_breakout"], _ = share(fv["rel_breakout_20"] > 0.5, vb)
    p = stock_scores["participation"]
    vp = eligible & ~np.isnan(p)
    out["breadth_participation"], _ = share(p > 50, vp)
    # breadth change on a fixed cohort (members valid today and 5 sessions ago)
    for k in (5,):
        before = lag(rs20, k)
        if groups.matrix.ndim == 2:
            # Preserve the existing legacy calculation during migration.
            cohort = valid20 & ~np.isnan(before)
            now_share, _ = share(rs20 > 0, cohort)
            then_share, _ = share(before > 0, cohort)
            den = _reduce(cohort.astype(float), m)
        else:
            previous_valid = np.zeros_like(eligible, dtype=bool)
            previous_valid[k:] = eligible[:-k] & np.isfinite(rs20[:-k])

            previous_matrix = np.zeros_like(groups.matrix)
            previous_matrix[k:] = groups.matrix[:-k]

            common_matrix = groups.matrix & previous_matrix
            common_m = np.swapaxes(common_matrix, -1, -2)

            cohort = (
                eligible & np.isfinite(rs20) & previous_valid
            )

            den = _reduce(cohort.astype(float), common_m)
            now = _reduce(
                (cohort & (rs20 > 0)).astype(float), common_m
            )
            then = _reduce(
                (cohort & (before > 0)).astype(float), common_m
            )

            now_share = np.full(den.shape, np.nan)
            then_share = np.full(den.shape, np.nan)

            np.divide(now, den, out=now_share, where=den > 0)
            np.divide(then, den, out=then_share, where=den > 0)

        out[f"breadth_change_{k}"] = (now_share - then_share) * 100.0
        out[f"breadth_cohort_{k}"] = den          # members in the fixed cohort (plan B4: leave-one-out confirmation)
    # concentration
    neff = effective_contributors(rs20, valid20, m)
    out["n_eff"] = np.where(n_valid > 0, neff, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        out["diversity"] = np.where(n_valid > 0, neff / n_valid, np.nan)
    # members' median 20-session relative return (non-additive: from the members themselves)
    med = np.full((T, G), np.nan)
    for g in range(G):
        if groups.matrix.ndim == 2:
            cols = groups.matrix[g]
            block = np.where(valid20[:, cols], rs20[:, cols], np.nan)
        else:
            block = np.where(
                valid20 & groups.matrix[:, g, :],
                rs20, np.nan
            )
        has = (~np.isnan(block)).any(axis=1)
        if has.any():
            med[has, g] = np.nanmedian(block[has], axis=1)
    out["median_rs_20"] = med
    # group index features
    if level == "market":
        ew = bench.market[:, None]
        lw = bench.universe_lw[:, None]
    else:
        ew = bench.group_ew[level]
        lw = bench.group_lw[level]
    with np.errstate(invalid="ignore"):
        g_lr = np.log1p(ew)
        lw_lr = np.log1p(lw)
        g_rel = g_lr - feats.market_lr[:, None]
    for h in (5, 20, 60):
        out[f"rs_{h}"] = window_sum(g_rel, h)
    out["abs_5"] = window_sum(g_lr, 5)
    out["abs_20"] = window_sum(g_lr, 20)
    out["lw_abs_5"] = window_sum(lw_lr, 5)
    out["lw_rs_20"] = window_sum(lw_lr - feats.market_lr[:, None], 20)
    out["acceleration"] = out["rs_5"] - out["rs_20"] * 5.0 / 20.0
    beat = np.where(np.isnan(g_rel), np.nan, (g_rel > 0).astype(float))
    out["persistence_20"] = window_sum(beat, 20) / 20.0
    rose = np.where(np.isnan(out["rs_20"]) | np.isnan(lag(out["rs_20"])), np.nan,
                    (out["rs_20"] > lag(out["rs_20"])).astype(float))
    out["improvement_persistence_5"] = window_sum(rose, 5) / 5.0
    out["index_level"] = 100.0 * np.cumprod(1.0 + np.where(np.isnan(ew), 0.0, ew), axis=0)
    out["daily_return"] = ew
    out["lw_daily_return"] = lw
    # participation evidence: member component scores averaged; turnover share migration of the group
    for name in ("directional_volume", "delivery", "price_oi", "participation_persistence"):
        out[f"p_{name}"] = mean_of(stock_scores[f"p_{name}"], eligible)
    turnover = feats.turnover_effective
    tot = np.where(eligible & ~np.isnan(turnover), turnover, 0.0)
    group_turnover = _reduce(tot, m)
    universe = tot.sum(axis=1, keepdims=True)
    with np.errstate(invalid="ignore", divide="ignore"):
        share_t = np.where(universe > 0, group_turnover / universe, np.nan)
        out["turnover_share"] = share_t
        out["turnover_migration"] = np.log(window_mean(share_t, 5, 4) / window_mean(share_t, 20, 15))
    out["total_turnover"] = group_turnover
    delivered = panel.delivery_qty * panel.vwap
    out["delivered_value"] = _reduce(np.where(eligible & ~np.isnan(delivered), delivered, 0.0), m)
    notional = panel.fut_oi * panel.close
    out["oi_notional"] = _reduce(np.where(eligible & ~np.isnan(notional), notional, 0.0), m)
    fut_oi, fut_change = restated(panel, "fut_oi"), restated(panel, "fut_oi_change")  # one share basis
    has = eligible & ~np.isnan(fut_change) & ~np.isnan(fut_oi)
    oi = np.where(has, fut_oi, 0.0)
    chg = np.where(has, fut_change, 0.0)
    reporting = _reduce(has.astype(float), m)
    daily_change = np.where(reporting > 0, _reduce(chg, m), np.nan)  # a session with no futures data stays missing
    with np.errstate(invalid="ignore", divide="ignore"):
        base = lag(np.where(reporting > 0, _reduce(oi, m), np.nan), 5)
        out["oi_change_5"] = window_sum(daily_change, 5) / base
    out["price_up_oi_up_share"], _ = share(feats.quadrant == 1.0, eligible & ~np.isnan(feats.quadrant))
    out["price_down_oi_up_share"], _ = share(feats.quadrant == -1.0, eligible & ~np.isnan(feats.quadrant))
    temporal = groups.matrix.ndim == 3

    parent = (
        dict(groups.parent_at(-1)) if T else {}
    ) if temporal else dict(groups.parent)

    ev = Evidence(
        level, list(groups.ids), list(groups.names),
        parent, groups.matrix, out, stats,
        parents=groups.parents if temporal else None
    )

    for row in top_rows:
        ev.top.append(top_contributors(
            ev.matrix_at(row), rs20[row],
            valid20[row], n_valid[row]
        ))
    return ev


def top_contributors(matrix, rs, valid, n_valid, k=5):
    """Per group: the k members with the largest contribution c_i = rs_i / n (positive and negative)."""
    result = []
    for g in range(matrix.shape[0]):
        cols = np.flatnonzero(matrix[g] & valid)
        n = n_valid[g]
        if n <= 0:
            result.append([])
            continue
        c = rs[cols] / n
        order = np.argsort(-c)
        result.append([(int(cols[i]), float(c[i])) for i in order[:k]] +
                      [(int(cols[i]), float(c[i])) for i in order[::-1][:2] if c[i] < 0 and i not in order[:k]])
    return result


def market_groups(N):
    return Groups("market", ["market:universe"], ["Tracked universe"], np.ones((1, N), dtype=bool), {})
