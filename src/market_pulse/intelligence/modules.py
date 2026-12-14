"""Section 14 modules and the market regime view. All read group evidence and stock features; none feeds
back into the M, E or P scores (they are context, divergence warnings and research leads).

- Propagation (14.1): is leadership spreading from the first leaders into more members and industries?
- Resilience (14.2): relative return on sessions the market fell, with and without the group's beta.
- Migration (14.3): rank trail of 20-session relative strength and of turnover share; a rank gain is
  "supported" only with positive relative return and breadth (ranks are relative: one group's gain is
  another's loss, which is not proof of money moving between them).
- Divergence (14.4): warnings that fire independently of momentum.
- Thematic (14.5, experimental): clusters of stocks whose market-residual returns move together across
  sector boundaries. Correlation does not prove a common driver.
- Market regime (24.1): trend, breadth, equal vs cap-weighted, volatility (India VIX), concentration and
  aggregate futures positioning. The regime label is a provisional rule, not a forecast.
"""
from __future__ import annotations

import numpy as np

from .benchmarks import beta_with_source, beta_factor
from .features import lag, percentile_rank, window_mean, window_sum


def propagation(ev, feats, eligible, t, child=None):
    """Per group at row t: new entrants into the outperforming set over 5 sessions (fixed cohort), members
    leaving it, how many of the top three leaders 5 sessions ago still outperform, and (for a sector) the
    share of its industries with breadth above 50%."""
    rs = feats.values["rs_market_20"]
    out = []
    for g in range(len(ev.ids)):
        current = ev.matrix_at(t)[g] & eligible[t]

        if ev.matrix.ndim == 3 and t >= 5:
            current = (
                current
                & ev.matrix_at(t - 5)[g]
                & eligible[t - 5]
            )

        cols = np.flatnonzero(current)
        row = {"new_entrants_5": None, "leavers_5": None, "leaders_persisting": None, "cohort": 0}
        if t >= 5 and cols.size:
            now, then = rs[t, cols], rs[t - 5, cols]
            ok = (
                np.isfinite(now) & np.isfinite(then)
                if ev.matrix.ndim == 3
                else ~np.isnan(now) & ~np.isnan(then)
            )
            row["cohort"] = int(ok.sum())
            row["new_entrants_5"] = int(((now > 0) & (then <= 0) & ok).sum())
            row["leavers_5"] = int(((now <= 0) & (then > 0) & ok).sum())
            ranked = cols[ok][np.argsort(-then[ok])][:3]
            if ranked.size:
                row["leaders_persisting"] = f"{int((rs[t, ranked] > 0).sum())} of {ranked.size}"
            if row["cohort"]:
                row["spread_rate"] = round(row["new_entrants_5"] / row["cohort"], 3)
        if child is not None:
            kids = [k for k, gid in enumerate(child.ids) if child.parent_at(t).get(gid) == ev.ids[g]]
            b = [child.values["breadth_20"][t, k] for k in kids if not np.isnan(child.values["breadth_20"][t, k])]
            if b:
                row["industries_participating"] = f"{sum(x > 0.5 for x in b)} of {len(b)}"
        out.append(row)
    return out


def resilience(ev, bench, window=60, min_days=8):
    """[T, G] mean relative return on market-down sessions, raw and after the group's own beta."""
    ew = ev.values["daily_return"]
    down = (bench.market < 0)[:, None]
    with np.errstate(invalid="ignore"):
        rel = np.log1p(ew) - np.log1p(bench.market)[:, None]
    raw = window_mean(np.where(down, rel, np.nan), window, min_days)
    beta, source = beta_with_source(
        ew, bench.beta_market, bench.market,
        window, 30, provisional=bench.provisional
    )
    factor = beta_factor(bench.beta_market, bench.market, source)
    resid = ew - beta * factor
    adjusted = window_mean(np.where(down, resid, np.nan), window, min_days)
    return raw, adjusted, beta


def migration(ev, eligible_groups, t, trail=8):
    """Rank trail (percentile of 20-session relative return among the level's groups) and turnover-share
    trail for the last `trail` sessions up to t."""
    pct = percentile_rank(ev.values["rs_20"], eligible_groups)
    start = max(0, t - trail + 1)
    out = []
    for g in range(len(ev.ids)):
        ranks = [None if np.isnan(x) else round(float(x), 1) for x in pct[start:t + 1, g]]
        shares = [None if np.isnan(x) else round(100 * float(x), 2) for x in ev.values["turnover_share"][start:t + 1, g]]
        gain = None
        known = [r for r in ranks if r is not None]
        if len(known) >= 2:
            gain = round(known[-1] - known[0], 1)
        rs20, b = ev.values["rs_20"][t, g], ev.values["breadth_20"][t, g]
        supported = bool(gain is not None and gain > 0 and rs20 > 0 and b >= 0.5)
        out.append({"rank_trail": ranks, "turnover_share_trail_pct": shares, "rank_change": gain,
                    "supported": supported})
    return out, pct


DIVERGENCE_RULES = {
    "PRICE_UP_BREADTH_CONTRACTING": "Group index up over 5 sessions while breadth fell 10+ points",
    "OI_UP_PRICE_WEAK": "Futures OI up 3%+ over 5 sessions while the group underperformed",
    "WEIGHTED_UP_MEDIAN_DOWN": "Liquidity-weighted index up while the median member's relative strength fell",
    "ACTIVITY_WITHOUT_PROGRESS": "Turnover share rising sharply with no price progress",
    "CONCENTRATION_RISING": "Fewer stocks carry the gain: effective contributors down 30%+ in 5 sessions",
}


def divergence(ev, t):
    v = ev.values
    out = []
    for g in range(len(ev.ids)):
        flags = []

        def at(name, k=0):
            if t - k < 0:
                return np.nan
            return v[name][t - k, g]
        with np.errstate(invalid="ignore"):
            if at("abs_5") > 0 and at("breadth_change_5") <= -10:
                flags.append("PRICE_UP_BREADTH_CONTRACTING")
            if at("oi_change_5") > 0.03 and at("rs_5") < 0:
                flags.append("OI_UP_PRICE_WEAK")
            if at("lw_abs_5") > 0 and at("median_rs_20") - at("median_rs_20", 5) < 0:
                flags.append("WEIGHTED_UP_MEDIAN_DOWN")
            if at("turnover_migration") > 0.15 and abs(at("abs_5")) < 0.005:
                flags.append("ACTIVITY_WITHOUT_PROGRESS")
            before = at("n_eff", 5)
            if before > 0 and at("n_eff") < 0.7 * before and at("rs_20") > 0:
                flags.append("CONCENTRATION_RISING")
        out.append(flags)
    return out


def thematic(feats, bench, eligible, sectors, symbols, t, window=60, min_obs=40, threshold=0.6):
    """Experimental: groups of 3+ stocks across 2+ sectors whose market-residual daily returns correlate
    at `threshold` or more over the last `window` sessions (at least `min_obs` shared sessions)."""
    start = max(0, t + 1 - window)
    r = np.expm1(feats.lr[start:t + 1])
    beta = bench.beta[t]
    cols = np.flatnonzero(eligible[t] & ~np.isnan(beta))
    if r.shape[0] < min_obs or cols.size < 3:
        return {"status": "unavailable", "reason": f"needs {min_obs} sessions of returns", "clusters": []}
    factor = beta_factor(
        bench.beta_market[start:t + 1],
        bench.market[start:t + 1],
        bench.beta_market_source[t, cols]
    )
    resid = r[:, cols] - beta[cols] * factor
    ok = ~np.isnan(resid)
    full = ok.sum(axis=0) >= min_obs
    cols, resid = cols[full], resid[:, full]
    resid = np.where(np.isnan(resid), np.nanmean(resid, axis=0), resid)  # pairwise means only for the correlation
    with np.errstate(invalid="ignore", divide="ignore"):
        corr = np.corrcoef(resid.T)
    np.fill_diagonal(corr, 0.0)
    adjacency = corr >= threshold
    seen, clusters = set(), []
    for start_node in range(len(cols)):
        if start_node in seen or not adjacency[start_node].any():
            continue
        stack, comp = [start_node], []
        while stack:
            k = stack.pop()
            if k in seen:
                continue
            seen.add(k)
            comp.append(k)
            stack.extend(np.flatnonzero(adjacency[k]).tolist())
        names = {sectors[cols[k]] for k in comp}
        if len(comp) >= 3 and len(names) >= 2:
            sub = corr[np.ix_(comp, comp)]
            mean_corr = float(sub[np.triu_indices(len(comp), 1)].mean())
            rs = feats.values["rs_market_20"][t, cols[comp]]
            clusters.append({"members": [symbols[cols[k]] for k in comp], "sectors": sorted(names),
                             "mean_residual_correlation": round(mean_corr, 3),
                             "mean_rs_20_pct": None if np.all(np.isnan(rs)) else round(100 * float(np.nanmean(rs)), 2)})
    clusters.sort(key=lambda c: (-len(c["members"]), -c["mean_residual_correlation"]))
    return {"status": "experimental", "window": int(r.shape[0]), "threshold": threshold, "clusters": clusters[:12]}


def regime(panel, bench, feats, market_ev, sector_ev, eligible, t):
    """The market overview at row t (24.1). The label is a provisional rule."""
    v = market_ev.values

    def g(name):
        x = v[name][t, 0]
        return None if np.isnan(x) else float(x)
    above = feats.adjusted_close[t] > feats.sma20[t]
    ok = eligible[t] & ~np.isnan(feats.sma20[t])
    pct_above = float(above[ok].mean()) if ok.any() else None
    n50 = window_sum(np.log1p(bench.nifty50), 20)[t]
    n500 = window_sum(np.log1p(bench.nifty500), 20)[t]
    ew20 = window_sum(np.log1p(bench.market), 20)[t]
    lw20 = window_sum(np.log1p(bench.universe_lw), 20)[t]
    vix = panel.index_close.get("India VIX")
    vix_now = None if vix is None or np.isnan(vix[t]) else float(vix[t])
    vix_change = None
    if vix is not None and t >= 20 and not np.isnan(vix[t]) and not np.isnan(vix[t - 20]):
        vix_change = float(vix[t] / vix[t - 20] - 1)
    sector_abs = sector_ev.values["abs_20"][t]
    sector_ok = ~np.isnan(sector_abs)
    positive = np.maximum(np.where(sector_ok, sector_abs, 0.0), 0.0)
    neff = float(positive.sum() ** 2 / (positive ** 2).sum()) if (positive ** 2).sum() > 0 else 0.0
    breadth_abs = g("breadth_absolute")
    label = "Mixed"
    if not np.isnan(ew20) and breadth_abs is not None:
        if ew20 > 0 and breadth_abs >= 0.6:
            label = "Broad advance"
        elif ew20 < 0 and breadth_abs <= 0.4:
            label = "Broad decline"
        elif not np.isnan(n50) and n50 > 0 and breadth_abs < 0.5:
            label = "Narrow advance"

    def pct(x):
        return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(100 * float(np.expm1(x)), 2)
    return {
        "label": label,
        "label_rule": "Broad advance: equal-weight 20-session return > 0 and 60%+ stocks up; Broad decline: < 0 and "
                      "40% or fewer up; Narrow advance: Nifty 50 up with under 50% of stocks up; else Mixed",
        "return_20_pct": {"universe_equal_weight": pct(ew20), "universe_liquidity_weight": pct(lw20),
                          "nifty_50": pct(n50), "nifty_500": pct(n500)},
        "equal_minus_nifty50_20_pp": None if np.isnan(ew20) or np.isnan(n50) else round(100 * (np.expm1(ew20) - np.expm1(n50)), 2),
        "breadth_absolute_20_pct": None if breadth_abs is None else round(100 * breadth_abs, 1),
        "above_20_session_average_pct": None if pct_above is None else round(100 * pct_above, 1),
        "sectors_up_20": f"{int((sector_abs[sector_ok] > 0).sum())} of {int(sector_ok.sum())}",
        "sector_concentration_n_eff": round(neff, 2),
        "india_vix": vix_now, "india_vix_change_20_pct": None if vix_change is None else round(100 * vix_change, 1),
        "futures": {"oi_change_5_pct": None if g("oi_change_5") is None else round(100 * g("oi_change_5"), 2),
                    "price_up_oi_up_share_pct": None if g("price_up_oi_up_share") is None else round(100 * g("price_up_oi_up_share"), 1),
                    "price_down_oi_up_share_pct": None if g("price_down_oi_up_share") is None else round(100 * g("price_down_oi_up_share"), 1)},
    }
