"""L6 stock selection after sector discovery: independent setups and a gated ranking (17.1, 17.2).

Gates, in order (a failed gate is shown with its reason; a high momentum score never overrides one):
  1. data valid and eligible (universe.py)          2. risk below `max_risk`
  3. data coverage at least `min_data_coverage`        4. at least one setup qualifies
The F&O ban is not a gate: cash is the execution instrument and the ban stops only fresh futures positions
(plan B2, 15 Dec 2026). Selection shows it as a futures flag.
Then the ranking score (research configuration, config "weights.opportunity"):
  Opportunity = (context 30% + leadership 30% + entry quality 25% + participation 15%) / available weight
                - risk_penalty x max(0, risk - 50)
  context = mean of the stock's industry (or, when thin, sector) momentum and emergence: the group context
  enters once, at this weight; leadership is the stock's own momentum score.

Setups (provisional rules, each with its own level and holding idea):
  breakout       M >= 60, a tight base (tightness <= 5 ATR), price at or above the previous 20-session high,
                 relative volume >= 1.2. Level: the previous 20-session high.
  pullback       20-session relative return > 0, M >= 60, trend structure >= 2/3, price between -1 and
                 +pullback_max_atr ATRs of its 20-session average after a down 5 sessions, stop within 2.5 ATR.
  emerging       its group's emergence >= 60, stock acceleration score >= 60, 5-session relative return > 0,
                 participation >= 50, not extended (<= 1.5 ATR above the average).
  resilience     downside resilience score >= 60 and a positive 5-session return with positive acceleration.
Research signals and watchlists only: nothing here places orders.
"""
from __future__ import annotations

import numpy as np

from .settings import model

GATES = {"max_risk": 80.0, "min_data_coverage": 50.0}


def setups(feats, ss, group_context_e, t):
    v = feats.values
    o = model()["opportunity"]
    with np.errstate(invalid="ignore"):
        breakout = ((ss["momentum"][t] >= 60) & (v["tightness_10"][t] <= 5.0) &
                    (v["breakout_distance"][t] >= 0) & (v["rvol"][t] >= 1.2))
        e = v["extension_atr"][t]
        pullback = ((v["rs_market_20"][t] > 0) & (ss["momentum"][t] >= 60) & (v["trend_structure"][t] >= 2 / 3 - 1e-9) &
                    (e >= -1.0) & (e <= o["pullback_max_atr"]) & (v["abs_ret_5"][t] < 0) &
                    (v["invalidation_atr"][t] <= 2.5))
        emerging = ((group_context_e >= 60) & (ss["acceleration"][t] >= 60) & (v["rs_market_5"][t] > 0) &
                    (ss["participation"][t] >= 50) & (e <= 1.5))
        resilience = ((ss["downside_resilience_60"][t] >= 60) & (v["abs_ret_5"][t] > 0) & (v["acceleration"][t] > 0))
    adj = feats.adjusted_close[t]
    factor = np.where(np.isnan(adj), np.nan, 1.0)
    return {
        "breakout": breakout, "pullback": pullback, "emerging": emerging, "resilience": resilience,
        "levels": {"breakout_level_adj": feats.high20_prev[t] * factor, "invalidation_adj": feats.low10[t] * factor,
                   "average_20_adj": feats.sma20[t] * factor},
    }


def rank(panel, eligible, valid, feats, ss, context_m, context_e, t, settings=None):
    """Per stock: (opportunity or NaN, setups list, failed gate or None, components)."""
    settings = settings or model()
    w = settings["weights"]["opportunity"]
    found = setups(feats, ss, context_e, t)
    names = ("breakout", "pullback", "emerging", "resilience")
    with np.errstate(invalid="ignore"):
        context = np.nanmean(np.stack([context_m, context_e]), axis=0) if len(context_m) else context_m
    parts = {"context": context, "leadership": ss["momentum"][t], "entry_quality": ss["entry_quality"][t],
             "participation": ss["participation"][t]}
    num = np.zeros(panel.N)
    den = np.zeros(panel.N)
    for k in ("context", "leadership", "entry_quality", "participation"):
        x = parts[k]
        ok = ~np.isnan(x)
        num += np.where(ok, w[k] * x, 0.0)
        den += np.where(ok, w[k], 0.0)
    risk = ss["risk"][t]
    with np.errstate(invalid="ignore", divide="ignore"):
        base = np.where(den > 0, num / den, np.nan)
        score = base - w["risk_penalty"] * np.maximum(0.0, np.nan_to_num(risk) - 50.0)
    out = []
    for j in range(panel.N):
        kinds = [n for n in names if bool(found[n][j])]
        gate = None
        if not (eligible[t, j] and valid[t, j]):
            gate = "not eligible or invalid data"
        elif not np.isnan(risk[j]) and risk[j] >= GATES["max_risk"]:
            gate = f"risk {risk[j]:.0f} >= {GATES['max_risk']:.0f}"
        elif not (ss["data_coverage"][t, j] >= GATES["min_data_coverage"]):
            gate = "data coverage below %d" % GATES["min_data_coverage"]
        elif not kinds:
            gate = "no qualifying setup"
        value = float(score[j]) if gate is None and not np.isnan(score[j]) else None
        out.append({"opportunity": value, "setups": kinds, "gate": gate,
                    "components": {k: None if np.isnan(parts[k][j]) else round(float(parts[k][j]), 1) for k in parts},
                    "levels": {k: None if np.isnan(x[j]) else round(float(x[j]), 2) for k, x in found["levels"].items()}})
    return out
