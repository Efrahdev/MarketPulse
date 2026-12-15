"""L5 scores: Momentum (M), Emergence (E), Participation (P), Entry quality (Q), Risk (R), Data coverage (D).

Data coverage is the share of a stock's inputs that are present and fresh (times the calibration
bootstrap). It was called Confidence until 15 Dec 2026 (tracker item 18): it is not a win probability.

Weights and critical inputs: config/rotation_model.json ("weights", "critical"). A composite reweights
missing non-critical components and publishes Coverage (normalisation.weighted); a missing critical input
suppresses it. Each component is a 0-100 score from normalisation.py, so every composite is explainable as
sum of w (s - 50) / sum w (normalisation.contributions).

Stock scores
    M = rs_market 35% (20-session relative return) + rs_peer 20% (leave-one-out, selection) + acceleration 20%
        + persistence 15% + absolute trend 10% (mean of 20-session return score and trend structure)
    P = directional volume 30% + directional delivery 25% + price-OI alignment 25% + turnover migration 10%
        + participation persistence 10%   (discovery features only: groups may use it)
    Q = extension 30% + tightness 25% + invalidation distance 20% + trend structure 15% + liquidity 10%
    R = volatility 35% + extension 25% + beta 20% + event 20%   (higher = riskier)
Group scores (built from group evidence, aggregation.py; never from other groups' final scores)
    M = intensity 40% + breadth 25% + acceleration 15% + persistence 10% + diversity 10%
    E = acceleration 30% + breadth expansion 30% + current strength 15% + participation 15%
        + improvement persistence 10%
    P = the stock participation components averaged over members, with the group's own turnover migration
A score is not a probability: an emergence of 85 is not an 85% chance of leadership.
"""
from __future__ import annotations

import numpy as np

from . import normalisation as nz
from .features import REGISTRY
from .settings import model

STOCK_SCORED = tuple(k for k, s in REGISTRY.items() if s.kind in ("signed", "ratio", "level", "bounded01",
                                                                  "bounded11", "flag"))


def _ramp(x, full, zero):
    """100 at `full`, 0 at `zero`, linear between (either direction)."""
    with np.errstate(invalid="ignore"):
        return 100.0 * np.clip((x - zero) / (full - zero), 0.0, 1.0)


def entry_components(feats, median_turnover, settings):
    o = settings["opportunity"]
    v = feats.values
    e = v["extension_atr"]
    max_ext = o["max_extension_atr"]
    with np.errstate(invalid="ignore"):
        extension = np.where(e < 0, _ramp(e, 0.0, -2.0), np.where(e <= 1.5, 100.0, _ramp(e, 1.5, max_ext)))
        extension = np.where(np.isnan(e), np.nan, extension)
        t = v["tightness_10"]
        tightness = np.where(np.isnan(t), np.nan, _ramp(t, 3.0, 8.0))
        d = v["invalidation_atr"]
        invalidation = np.where(np.isnan(d), np.nan,
                                np.where(d < 0.5, 60.0, np.where(d <= 2.5, 100.0, _ramp(d, 2.5, 5.0))))
        floor = settings["eligibility"]["min_median_turnover_rs"]
        liquidity = np.where(np.isnan(median_turnover), np.nan,
                             100.0 * np.clip(np.log(np.maximum(median_turnover, 1.0) / floor) / np.log(20.0), 0.0, 1.0))
    return {"extension": extension, "tightness": tightness, "invalidation": invalidation,
            "trend_structure": 100.0 * v["trend_structure"], "liquidity": liquidity}


def risk_components(panel, feats, scores, settings):
    v = feats.values
    max_ext = settings["opportunity"]["max_extension_atr"]
    e = v["extension_atr"]
    with np.errstate(invalid="ignore"):
        extension = np.where(np.isnan(e), np.nan, 100.0 * np.clip(np.maximum(e, 0.0) / max_ext, 0.0, 1.0))
        gap = np.where(np.isnan(v["gap_atr"]), 0.0, np.clip(v["gap_atr"] * 25.0, 0.0, 100.0))
    near_expiry = (feats.days_to_expiry <= 1)[:, None] & panel.fno
    # the F&O ban is futures evidence, not a cash event risk (plan B2, 15 Dec 2026)
    event = np.maximum.reduce([np.where(near_expiry, 60.0, 0.0), gap])
    return {"volatility": scores["volatility_20"], "extension": extension, "beta": scores["beta"], "event": event}


def stock_scores(panel, feats, eligible, median_turnover, settings=None, rows=None):
    """Scores [T, N] for the requested rows (default all), each row calibrated on earlier rows only.
    Returns (scores, calibrations {feature: {row: Calibration}})."""
    settings = settings or model()
    T = panel.T
    rows = range(T) if rows is None else rows
    w = settings["weights"]
    crit = settings["critical"]
    s, cals = {}, {}
    for fid in STOCK_SCORED:
        spec = REGISTRY[fid]
        x = feats.values[fid]
        out = np.full(x.shape, np.nan)
        cals[fid] = {}
        for t in rows:
            out[t], cal = nz.score_row(x, eligible, t, spec.kind, spec.floor, settings)
            cals[fid][t] = cal
        s[fid] = out
    s["p_directional_volume"] = s["directional_volume_10"]
    s["p_delivery"] = s["directional_delivery_5"]
    s["p_price_oi"] = s["price_oi_alignment_5"]
    s["p_turnover_migration"] = s["turnover_migration"]
    s["p_participation_persistence"] = s["participation_persistence_10"]
    p_parts = {"directional_volume": s["p_directional_volume"], "delivery": s["p_delivery"],
               "price_oi": s["p_price_oi"], "turnover_migration": s["p_turnover_migration"],
               "persistence": s["p_participation_persistence"]}
    s["participation"], s["participation_coverage"] = nz.weighted(p_parts, w["participation"], crit["participation"])
    with np.errstate(invalid="ignore"):
        absolute = np.nanmean(np.stack([s["abs_ret_20"], s["trend_structure"]]), axis=0) \
            if T else np.zeros((0, panel.N))
    m_parts = {"rs_market": s["rs_market_20"], "rs_peer": s["rs_peer_20"], "acceleration": s["acceleration"],
               "persistence": s["persistence_20"], "absolute_trend": absolute}
    s["momentum"], s["momentum_coverage"] = nz.weighted(m_parts, w["stock_momentum"], crit["stock_momentum"])
    q_parts = entry_components(feats, median_turnover, settings)
    s["entry_quality"], s["entry_coverage"] = nz.weighted(q_parts, w["entry_quality"])
    r_parts = risk_components(panel, feats, s, settings)
    s["risk"], s["risk_coverage"] = nz.weighted(r_parts, w["risk"])
    parts = {"momentum": m_parts, "participation": p_parts, "entry_quality": q_parts, "risk": r_parts}
    s["_parts"] = parts
    ok = eligible.astype(float)
    freshness = np.ones(T)
    if panel.provisional and T:
        freshness[-1] = 0.9
    bootstrap = np.ones(T)
    for t in rows:
        if cals["rs_market_20"][t].method != "history":
            bootstrap[t] = 0.85
    s["data_coverage"] = 100.0 * ok * np.nan_to_num(s["momentum_coverage"]) * freshness[:, None] * bootstrap[:, None]
    for key in ("momentum", "participation", "entry_quality", "risk"):
        s[key] = np.where(eligible, s[key], np.nan)
    return s, cals


GROUP_KINDS = {"acceleration": ("signed", 0.002), "breadth_change_5": ("signed", 2.0), "rs_5": ("signed", 0.002),
               "turnover_migration": ("signed", 0.02), "rs_20": ("signed", 0.004)}


def thin_mask(ev, settings):
    t = settings["taxonomy"]
    minimum = t["min_industry_members"] if ev.level == "industry" else t["min_group_members"]
    return ev.values["valid_members"] < minimum


def group_scores(ev, provisional=False, settings=None, rows=None, bootstrap_rows=None):
    """Scores [T, G] for one level. Thin groups (too few valid members) get no scores."""
    settings = settings or model()
    w = settings["weights"]
    crit = settings["critical"]
    v = ev.values
    T, G = v["intensity"].shape
    rows = range(T) if rows is None else rows
    thin = thin_mask(ev, settings)
    usable = ~thin & ~np.isnan(v["intensity"])
    s, cals = {}, {}
    for name, (kind, floor) in GROUP_KINDS.items():
        out = np.full((T, G), np.nan)
        cals[name] = {}
        for t in rows:
            out[t], cal = nz.score_row(v[name], usable, t, kind, floor, settings)
            cals[name][t] = cal
        s[name] = out
    s["intensity"] = v["intensity"]
    s["breadth"] = 100.0 * v["breadth_20"]
    s["persistence"] = 100.0 * v["persistence_20"]
    s["diversity"] = 100.0 * v["diversity"]
    s["breadth_expansion"] = s["breadth_change_5"]
    s["current_strength"] = s["rs_5"]
    s["improvement_persistence"] = 100.0 * v["improvement_persistence_5"]
    p_parts = {"directional_volume": v["p_directional_volume"], "delivery": v["p_delivery"],
               "price_oi": v["p_price_oi"], "turnover_migration": s["turnover_migration"],
               "persistence": v["p_participation_persistence"]}
    s["participation"], s["participation_coverage"] = nz.weighted(p_parts, w["participation"], crit["participation"])
    m_parts = {"intensity": s["intensity"], "breadth": s["breadth"], "acceleration": s["acceleration"],
               "persistence": s["persistence"], "diversity": s["diversity"]}
    s["momentum"], s["momentum_coverage"] = nz.weighted(m_parts, w["group_momentum"], crit["group_momentum"])
    e_parts = {"acceleration": s["acceleration"], "breadth_expansion": s["breadth_expansion"],
               "current_strength": s["current_strength"], "participation": s["participation"],
               "improvement_persistence": s["improvement_persistence"]}
    s["emergence"], s["emergence_coverage"] = nz.weighted(e_parts, w["group_emergence"], crit["group_emergence"])
    for key in ("momentum", "emergence", "participation"):
        s[key] = np.where(thin, np.nan, s[key])
    freshness = np.ones(T)
    if provisional and T:
        freshness[-1] = 0.9
    calibration = np.ones(T)
    for t in rows:
        if cals["acceleration"][t].method != "history" or (bootstrap_rows is not None and t in bootstrap_rows):
            calibration[t] = 0.85
    coverage = np.nan_to_num(v["coverage"]) * np.nan_to_num(s["momentum_coverage"])
    s["data_coverage"] = np.where(thin, np.nan, 100.0 * coverage * freshness[:, None] * calibration[:, None])
    s["thin"] = thin
    s["_parts"] = {"momentum": m_parts, "emergence": e_parts, "participation": p_parts}
    return s, cals
