"""L3 stock feature engine: every feature is declared once in REGISTRY and calculated here.

Rules every feature follows
- Causal: the value at row t uses rows <= t only, so the whole panel can be calculated once and any row
  read as "what was known then" (tests/test_rotation_core.py checks this against panel.through(t)).
- Missing stays missing: a window with a missing day is unavailable (no filling, no zero), except where the
  spec says the feature is an average of the days present (min_count).
- Returns are log returns of NSE-adjusted daily returns; relative returns subtract the benchmark's log return.
- Role: "discovery" features may be aggregated into groups; "selection" features (peer-relative, entry,
  risk) are used only after group intelligence exists. No group score reads a selection feature, so the
  calculation graph has no loop (compute.py checks the declared graph).
- Intraday: "live" features use the provisional row; "lagged" ones (NSE end-of-day only: delivery) carry the
  last completed session's value on the provisional row and say so; "daily" ones are not shown intraday.
"""
from __future__ import annotations

from dataclasses import dataclass
import warnings

import numpy as np

from market_pulse.connectors.kite.history import monthly_expiry

from market_pulse.relative_strength import line as rs_line, relative

from .panel import reference as panel_reference, restated as panel_restated
from .settings import model


@dataclass(frozen=True)
class FeatureSpec:
    feature_id: str
    family: str          # F01..F07
    role: str            # discovery | selection | context
    kind: str            # signed | ratio | level | bounded01 | bounded11 | flag | raw
    horizon: str
    benchmark: str
    min_history: int     # sessions of returns needed
    direction: str       # higher_is_stronger | higher_is_riskier | activity | neutral
    intraday: str        # live | lagged | daily
    description: str
    version: int = 1
    floor: float = 0.0   # minimum robust scale (signed / ratio / level kinds)


def _spec(*args, **kw):
    s = FeatureSpec(*args, **kw)
    return s.feature_id, s


REGISTRY = dict([
    # F01 relative performance
    _spec("rs_market_5", "F01", "discovery", "signed", "5 sessions", "universe equal weight", 5, "higher_is_stronger", "live",
          "5-session log return minus the universe equal-weight index", floor=0.002),
    _spec("rs_market_20", "F01", "discovery", "signed", "20 sessions", "universe equal weight", 20, "higher_is_stronger", "live",
          "20-session log return minus the universe equal-weight index", floor=0.004),
    _spec("rs_market_60", "F01", "discovery", "signed", "60 sessions", "universe equal weight", 60, "higher_is_stronger", "live",
          "60-session log return minus the universe equal-weight index", floor=0.008),
    _spec("rs_peer_5", "F01", "selection", "signed", "5 sessions", "leave-one-out peers", 5, "higher_is_stronger", "live",
          "5-session log return minus its peers (industry, else sector, else universe; the stock itself excluded)", floor=0.002),
    _spec("rs_peer_20", "F01", "selection", "signed", "20 sessions", "leave-one-out peers", 20, "higher_is_stronger", "live",
          "20-session log return minus its peers (industry, else sector, else universe; the stock itself excluded)", floor=0.004),
    _spec("vol_adj_rs_20", "F01", "discovery", "signed", "20 sessions", "universe equal weight", 20, "higher_is_stronger", "live",
          "20-session relative return divided by its own 20-session relative volatility", floor=0.05),
    # F02 momentum dynamics
    _spec("acceleration", "F02", "discovery", "signed", "5 vs 20 sessions", "universe equal weight", 20, "higher_is_stronger", "live",
          "Relative return of the last 5 sessions minus the 20-session pace over 5 sessions (rs5 - rs20/4)", floor=0.002),
    _spec("persistence_20", "F02", "discovery", "bounded01", "20 sessions", "universe equal weight", 20, "higher_is_stronger", "live",
          "Share of the last 20 sessions the stock beat the universe equal-weight index"),
    _spec("rel_breakout_20", "F02", "discovery", "flag", "20 sessions", "universe equal weight", 21, "higher_is_stronger", "live",
          "The relative-strength line is above its highest level of the previous 20 sessions"),
    _spec("rank_migration_5", "F02", "context", "raw", "5 sessions", "eligible stocks", 25, "higher_is_stronger", "live",
          "Change in the 20-session relative-return percentile over 5 sessions (points)"),
    # F03 absolute trend
    _spec("abs_ret_5", "F03", "discovery", "signed", "5 sessions", "none", 5, "higher_is_stronger", "live",
          "5-session log return", floor=0.003),
    _spec("abs_ret_20", "F03", "discovery", "signed", "20 sessions", "none", 20, "higher_is_stronger", "live",
          "20-session log return", floor=0.006),
    _spec("trend_structure", "F03", "selection", "bounded01", "20/50 sessions", "none", 20, "higher_is_stronger", "live",
          "Share of: price above its 20-session average, 20 above 50-session average, 20-session average rising"),
    _spec("trend_efficiency_20", "F03", "discovery", "bounded11", "20 sessions", "none", 20, "higher_is_stronger", "live",
          "Net 20-session move divided by the sum of daily moves (-1 to +1)"),
    _spec("downside_resilience_60", "F03", "discovery", "signed", "60 sessions", "universe equal weight", 20, "higher_is_stronger", "daily",
          "Average relative return on sessions when the universe fell (at least 8 such sessions)", floor=0.001),
    # F04 volume participation
    _spec("rvol", "F04", "discovery", "ratio", "1 session", "own previous 20 sessions", 10, "activity", "live",
          "Volume / median volume of the previous 20 sessions; intraday: through the same 15-minute slot", floor=0.1),
    _spec("directional_volume_10", "F04", "discovery", "bounded11", "10 sessions", "universe equal weight", 10, "higher_is_stronger", "live",
          "Turnover on outperforming sessions minus turnover on underperforming sessions, over total turnover"),
    _spec("participation_persistence_10", "F04", "discovery", "bounded11", "10 sessions", "universe equal weight", 10, "higher_is_stronger", "live",
          "(sessions outperforming on above-normal volume - sessions underperforming on above-normal volume) / 10"),
    _spec("turnover_migration", "F04", "discovery", "signed", "5 vs 20 sessions", "tracked universe turnover", 20, "activity", "live",
          "log(share of universe turnover over 5 sessions / share over 20 sessions)", floor=0.05),
    # F05 derivatives positioning (stock futures, all expiries added; NSE per-contract changes, so expiry roll-off never counts)
    _spec("oi_change_5", "F05", "context", "signed", "5 sessions", "none", 5, "activity", "live",
          "Change in combined futures OI (shares) over 5 sessions / OI 5 sessions ago", floor=0.01),
    _spec("oi_notional_change_5", "F05", "context", "raw", "5 sessions", "none", 5, "activity", "live",
          "Change in combined futures OI x adjusted price over 5 sessions (moves with price even when positions do not)"),
    _spec("price_oi_alignment_5", "F05", "discovery", "bounded11", "5 sessions", "none", 5, "higher_is_stronger", "live",
          "Mean of daily price-OI readings: long build-up +1, short covering +0.5, long unwinding -0.5, short build-up -1"),
    # F06 delivery participation (NSE end of day only)
    _spec("delivery_surprise", "F06", "context", "ratio", "1 session", "own previous 20 sessions", 10, "activity", "lagged",
          "Delivered value (delivery quantity x VWAP, an estimate) / its median of the previous 20 sessions", floor=0.1),
    _spec("directional_delivery_5", "F06", "discovery", "signed", "5 sessions", "universe equal weight", 5, "higher_is_stronger", "lagged",
          "Mean over 5 sessions of sign(relative return) x log(delivery surprise) when the surprise is above 1", floor=0.02),
    # F07 entry and risk
    _spec("atr_pct", "F07", "selection", "raw", "14 sessions", "none", 10, "neutral", "live",
          "Average true range as a share of price (NSE previous close, so splits never inflate it)"),
    _spec("volatility_20", "F07", "selection", "level", "20 sessions", "none", 15, "higher_is_riskier", "live",
          "Standard deviation of daily log returns over 20 sessions", floor=0.002),
    _spec("extension_atr", "F07", "selection", "raw", "20 sessions", "none", 20, "neutral", "live",
          "Distance of price above its 20-session average, in ATRs"),
    _spec("tightness_10", "F07", "selection", "raw", "10 sessions", "none", 20, "neutral", "live",
          "High-low range of the 10 sessions before today, in ATRs (small = tight base)"),
    _spec("invalidation_atr", "F07", "selection", "raw", "10 sessions", "none", 20, "neutral", "live",
          "Distance from price down to the 10-session low, in ATRs"),
    _spec("breakout_distance", "F07", "selection", "raw", "20 sessions", "none", 21, "neutral", "live",
          "Price / highest high of the previous 20 sessions - 1"),
    _spec("beta", "F07", "selection", "level", "60 sessions", "Nifty 500", 30, "higher_is_riskier", "daily",
          "OLS beta on Nifty 500 over up to 60 sessions (at least 30)", floor=0.05),
    _spec("gap_atr", "F07", "selection", "raw", "1 session", "none", 10, "neutral", "live",
          "Absolute opening gap today in ATRs"),
])

DISCOVERY = tuple(k for k, s in REGISTRY.items() if s.role == "discovery")


def _finite(x):
    return np.where(np.isfinite(x), x, np.nan)


def window_sum(x, h):
    """Sum of the last h rows ending at t; NaN when any of them is missing or fewer than h rows exist."""
    x = _finite(x)
    T = x.shape[0]
    filled = np.where(np.isnan(x), 0.0, x)
    c = np.cumsum(filled, axis=0)
    m = np.cumsum(np.isnan(x), axis=0)
    out = np.full(x.shape, np.nan)
    if T < h:
        return out
    s = c[h - 1:].copy()
    s[1:] -= c[:-h]
    miss = m[h - 1:].copy()
    miss[1:] -= m[:-h]
    out[h - 1:] = np.where(miss == 0, s, np.nan)
    return out


def window_mean(x, h, min_count):
    """Mean of the values present in the last h rows ending at t (at least min_count of them)."""
    x = _finite(x)
    T = x.shape[0]
    filled = np.where(np.isnan(x), 0.0, x)
    c = np.cumsum(filled, axis=0)
    n = np.cumsum(~np.isnan(x), axis=0)
    out = np.full(x.shape, np.nan)
    for t in range(T):
        s = t - h
        total = c[t] - (c[s] if s >= 0 else 0.0)
        count = n[t] - (n[s] if s >= 0 else 0)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[t] = np.where(count >= min_count, total / count, np.nan)
    return out


def window_reduce(x, h, func, *, include_current=True, min_count=None):
    """Rolling max/min/median/std (rows t-h+1..t, or t-h..t-1 with include_current=False)."""
    T = x.shape[0]
    out = np.full(x.shape, np.nan)
    min_count = min_count or h
    for t in range(T):
        end = t + 1 if include_current else t
        start = end - h
        if start < 0:
            continue
        block = x[start:end]
        enough = np.sum(~np.isnan(block), axis=0) >= min_count
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            value = func(block, axis=0)
        out[t] = np.where(enough, value, np.nan)
    return out


def lag(x, k=1):
    out = np.full(x.shape, np.nan)
    if k < x.shape[0]:
        out[k:] = x[:-k]
    return out


def percentile_rank(x, mask):
    """Cross-sectional percentile (0-100, ties averaged) among `mask` per row; NaN outside."""
    out = np.full(x.shape, np.nan)
    for t in range(x.shape[0]):
        ok = mask[t] & ~np.isnan(x[t])
        n = ok.sum()
        if n == 0:
            continue
        values = x[t, ok]
        order = values.argsort(kind="mergesort")
        ranks = np.empty(n)
        ranks[order] = np.arange(n)
        # average ties
        sorted_values = values[order]
        i = 0
        while i < n:
            k = i
            while k + 1 < n and sorted_values[k + 1] == sorted_values[i]:
                k += 1
            if k > i:
                ranks[order[i:k + 1]] = (i + k) / 2
            i = k + 1
        out[t, ok] = 100.0 * ranks / (n - 1) if n > 1 else 50.0
    return out


@dataclass
class Features:
    values: dict              # feature id -> [T, N]
    lr: np.ndarray            # daily log returns [T, N]
    rel: np.ndarray           # daily log relative returns vs the market benchmark [T, N]
    market_lr: np.ndarray     # [T]
    quadrant: np.ndarray      # [T, N] today's price-OI reading (-1, -0.5, 0, 0.5, 1; NaN when unknown)
    delivery_class: np.ndarray  # [T, N] 0 normal, 1 abnormal & outperforming, 2 abnormal & underperforming, 3 abnormal flat
    adjusted_close: np.ndarray
    sma20: np.ndarray
    high20_prev: np.ndarray
    low10: np.ndarray
    turnover_effective: np.ndarray  # turnover with the provisional row time-adjusted
    days_to_expiry: np.ndarray      # [T] regular days to the next stock futures expiry
    lagged: set                     # feature ids carried from the last completed session on the provisional row


def _days_to_expiry(sessions):
    from .availability import regular_day
    out = np.zeros(len(sessions), dtype=int)
    for t, day in enumerate(sessions):
        expiry = monthly_expiry(day.year, day.month)
        if expiry < day:
            year, month = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
            expiry = monthly_expiry(year, month)
        n, d = 0, day
        from datetime import timedelta
        while d < expiry:
            d += timedelta(days=1)
            n += regular_day(d)
        out[t] = n
    return out


def compute(panel, bench, eligible, median_turnover, settings=None):
    settings = settings or model()
    T, N = panel.T, panel.N
    v = {}
    with np.errstate(invalid="ignore", divide="ignore"):
        lr = np.log1p(panel.ret)
        market_lr = np.log1p(bench.market)
    # The one relative-strength kernel (market_pulse/relative_strength.py), shared with the Short-term strategy.
    rel = relative(panel.ret, bench.market)
    peer_rel = relative(panel.ret, bench.peer)
    for h in (5, 20, 60):
        v[f"rs_market_{h}"] = window_sum(rel, h)
    for h in (5, 20):
        v[f"rs_peer_{h}"] = window_sum(peer_rel, h)
        v[f"abs_ret_{h}"] = window_sum(lr, h)
    rel_sd = window_reduce(rel, 20, np.nanstd, min_count=20)
    with np.errstate(invalid="ignore", divide="ignore"):
        v["vol_adj_rs_20"] = np.where(rel_sd > 0, v["rs_market_20"] / (rel_sd * np.sqrt(20)), np.nan)
    v["acceleration"] = v["rs_market_5"] - v["rs_market_20"] * 5.0 / 20.0
    beat = np.where(np.isnan(rel), np.nan, (rel > 0).astype(float))
    v["persistence_20"] = window_sum(beat, 20) / 20.0
    line = rs_line(rel)
    line_ok = window_sum(np.where(np.isnan(rel), np.nan, 0.0), 21) == 0  # 21 complete returns
    previous_high = window_reduce(line, 20, np.max, include_current=False)
    v["rel_breakout_20"] = np.where(line_ok, (line > previous_high).astype(float), np.nan)
    pct20 = percentile_rank(v["rs_market_20"], eligible)
    v["rank_migration_5"] = pct20 - lag(pct20, 5)
    # absolute trend
    adj = panel.adjusted_close()
    sma20 = window_reduce(adj, 20, np.mean)
    sma50 = window_reduce(adj, 50, np.mean)
    parts = [np.where(np.isnan(sma20) | np.isnan(adj), np.nan, (adj > sma20).astype(float)),
             np.where(np.isnan(sma50) | np.isnan(sma20), np.nan, (sma20 > sma50).astype(float)),
             np.where(np.isnan(lag(sma20, 5)) | np.isnan(sma20), np.nan, (sma20 > lag(sma20, 5)).astype(float))]
    stack = np.stack(parts)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        ts = np.nanmean(stack, axis=0)
    v["trend_structure"] = np.where(np.isnan(sma20), np.nan, ts)
    with np.errstate(invalid="ignore", divide="ignore"):
        v["trend_efficiency_20"] = window_sum(lr, 20) / window_sum(np.abs(lr), 20)
    down = np.where((market_lr < 0)[:, None] & ~np.isnan(rel), rel, np.nan)
    v["downside_resilience_60"] = window_mean(down, 60, 8)
    # volume participation
    shares = panel_restated(panel, "volume")  # in the last session's share terms: a split does not double the volume
    volume = shares.copy()
    if panel.provisional:
        volume[-1] = np.nan
    vol_med = window_reduce(volume, 20, np.nanmedian, include_current=False, min_count=10)
    with np.errstate(invalid="ignore", divide="ignore"):
        rvol = np.where(vol_med > 0, shares / vol_med, np.nan)
    turnover_eff = panel.turnover.copy()
    if panel.provisional:
        tadj = panel.rvol_time_adjusted if panel.rvol_time_adjusted is not None else np.full(N, np.nan)
        rvol[-1] = tadj
        turnover_eff[-1] = tadj * median_turnover[-1]  # today's turnover scaled to a full session
    v["rvol"] = rvol
    sign = np.sign(rel)
    signed_turnover = np.where(np.isnan(rel) | np.isnan(turnover_eff), np.nan, sign * turnover_eff)
    plain_turnover = np.where(np.isnan(signed_turnover), np.nan, turnover_eff)
    with np.errstate(invalid="ignore", divide="ignore"):
        num = window_mean(signed_turnover, 10, 8)
        den = window_mean(plain_turnover, 10, 8)
        v["directional_volume_10"] = np.where(den > 0, num / den, np.nan)
    heavy = rvol >= 1.0
    day = np.where(np.isnan(rel) | np.isnan(rvol), np.nan, np.where(heavy, np.sign(rel), 0.0))
    v["participation_persistence_10"] = window_sum(day, 10) / 10.0
    universe_turnover = np.nansum(np.where(eligible, turnover_eff, np.nan), axis=1)
    universe_turnover = np.where(universe_turnover > 0, universe_turnover, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        share = turnover_eff / universe_turnover[:, None]
        v["turnover_migration"] = np.log(window_mean(share, 5, 4) / window_mean(share, 20, 15))
    # derivatives
    oi = panel_restated(panel, "fut_oi")
    change = panel_restated(panel, "fut_oi_change")  # missing on a share-count ex-date
    with np.errstate(invalid="ignore", divide="ignore"):
        v["oi_change_5"] = window_sum(change, 5) / lag(oi, 5)
        v["oi_notional_change_5"] = (oi * adj) / (lag(oi, 5) * lag(adj, 5)) - 1.0
        oi_move = change / lag(oi, 1)
    threshold = settings["participation"]["oi_move_pct"] / 100.0
    quadrant = np.full((T, N), np.nan)
    known = ~np.isnan(oi_move) & ~np.isnan(panel.ret)
    up, down_price = panel.ret > 0, panel.ret < 0
    quadrant[known] = 0.0
    quadrant[known & up & (oi_move > threshold)] = 1.0
    quadrant[known & down_price & (oi_move > threshold)] = -1.0
    quadrant[known & up & (oi_move < -threshold)] = 0.5
    quadrant[known & down_price & (oi_move < -threshold)] = -0.5
    v["price_oi_alignment_5"] = window_mean(quadrant, 5, 4)
    # delivery (end of day only)
    delivered = panel.delivery_qty * panel.vwap
    dv_med = window_reduce(delivered, 20, np.nanmedian, include_current=False, min_count=10)
    with np.errstate(invalid="ignore", divide="ignore"):
        surprise = np.where(dv_med > 0, delivered / dv_med, np.nan)
    v["delivery_surprise"] = surprise
    with np.errstate(invalid="ignore", divide="ignore"):
        lift = np.clip(np.log(surprise), 0.0, 2.0)
    v["directional_delivery_5"] = window_mean(np.where(np.isnan(rel), np.nan, np.sign(rel) * lift), 5, 4)
    abnormal = surprise >= settings["participation"]["delivery_surprise_ratio"]
    flat_band = 0.5 * rel_sd
    delivery_class = np.where(np.isnan(surprise), np.nan, 0.0)
    with np.errstate(invalid="ignore"):
        delivery_class = np.where(abnormal & (rel > flat_band), 1.0, delivery_class)
        delivery_class = np.where(abnormal & (rel < -flat_band), 2.0, delivery_class)
        delivery_class = np.where(abnormal & (np.abs(rel) <= flat_band), 3.0, delivery_class)
    # entry and risk
    with np.errstate(invalid="ignore", divide="ignore"):
        base = panel_reference(panel)  # the previous close in the row's own share terms (price kernel)
        tr = (np.fmax(panel.high, base) - np.fmin(panel.low, base)) / base
        factor = adj / panel.close
    atr = window_reduce(tr, 14, np.nanmean, min_count=10)
    v["atr_pct"] = atr
    v["volatility_20"] = window_reduce(lr, 20, np.nanstd, min_count=15)
    hi_adj, lo_adj = panel.high * factor, panel.low * factor
    with np.errstate(invalid="ignore", divide="ignore"):
        v["extension_atr"] = (adj / sma20 - 1.0) / atr
        base_hi = window_reduce(hi_adj, 10, np.max, include_current=False)
        base_lo = window_reduce(lo_adj, 10, np.min, include_current=False)
        v["tightness_10"] = (base_hi - base_lo) / adj / atr
        low10 = window_reduce(lo_adj, 10, np.min)
        v["invalidation_atr"] = (adj / low10 - 1.0) / atr
        high20_prev = window_reduce(hi_adj, 20, np.max, include_current=False)
        v["breakout_distance"] = adj / high20_prev - 1.0
        v["gap_atr"] = np.abs(panel.open / base - 1.0) / atr
    v["beta"] = bench.beta
    lagged = set()
    if panel.provisional and T > 1:
        for fid, spec in REGISTRY.items():
            if spec.intraday == "lagged":
                v[fid][-1] = v[fid][-2]
                lagged.add(fid)
        delivery_class[-1] = delivery_class[-2]
    return Features(v, lr, rel, market_lr, quadrant, delivery_class, adj, sma20, high20_prev, low10,
                    turnover_eff, _days_to_expiry(panel.sessions), lagged)
