"""Research laboratory (25, 26): replay, forward outcomes, model competition, ablation, signal outcomes.

Everything here reads a daily compute.Result, i.e. the same functions the live engine uses; the value of a
score at session t was computed from data available then (replay = the stored generation of each session).
Forward returns are OUTCOMES: they are computed here only to judge earlier scores and never enter a
feature, score, state or signal.

Statistics are honest about sample size: with overlapping h-session forward returns, only every h-th
session is an independent observation, and the report says how many there are. Nothing here is evidence
that the method works until enough independent sessions exist (walk-forward needs adaptive_min_sessions).
"""
from __future__ import annotations

import numpy as np

from . import normalisation as nz
from .features import window_sum
from .settings import model


def forward(log_rel, h):
    """[T, K] sum of log relative returns over t+1..t+h (NaN when the window is incomplete)."""
    T = log_rel.shape[0]
    out = np.full(log_rel.shape, np.nan)
    s = window_sum(log_rel, h)
    if T > h:
        out[: T - h] = s[h:]
    return out


def spearman(a, b):
    ok = ~np.isnan(a) & ~np.isnan(b)
    if ok.sum() < 5:
        return np.nan
    ra = np.argsort(np.argsort(a[ok])).astype(float)
    rb = np.argsort(np.argsort(b[ok])).astype(float)
    if ra.std() == 0 or rb.std() == 0:
        return np.nan
    return float(np.corrcoef(ra, rb)[0, 1])


def evaluate(score, fwd, h, cost_pct):
    """Information coefficient by date, its mean over independent dates (every h-th), top-minus-bottom
    tercile spread, and the spread net of a round-trip cost."""
    T = score.shape[0]
    ics = np.array([spearman(score[t], fwd[t]) for t in range(T)])
    ok = np.flatnonzero(~np.isnan(ics))
    if ok.size == 0:
        return {"dates": 0, "independent_dates": 0}
    independent = ok[::h] if ok.size else ok
    spreads = []
    for t in ok:
        x, y = score[t], fwd[t]
        m = ~np.isnan(x) & ~np.isnan(y)
        if m.sum() < 6:
            continue
        q = np.quantile(x[m], [1 / 3, 2 / 3])
        top, bottom = y[m][x[m] >= q[1]], y[m][x[m] <= q[0]]
        if top.size and bottom.size:
            spreads.append(np.expm1(top.mean()) - np.expm1(bottom.mean()))
    ind = ics[independent]
    t_stat = float(ind.mean() / (ind.std(ddof=1) / np.sqrt(ind.size))) if ind.size > 2 and ind.std(ddof=1) > 0 else None
    spread = float(np.mean(spreads)) if spreads else None
    return {"dates": int(ok.size), "independent_dates": int(independent.size),
            "mean_ic": round(float(np.nanmean(ics)), 3), "mean_ic_independent": round(float(ind.mean()), 3),
            "t_stat_independent": None if t_stat is None else round(t_stat, 2),
            "top_minus_bottom_tercile_pct": None if spread is None else round(100 * spread, 2),
            "net_of_cost_pct": None if spread is None else round(100 * spread - cost_pct, 2)}


def variants(result, level, settings):
    """Group scores [T, G] of the competing models V0..V4 (V5 gated)."""
    sc = result.group[level]
    w = settings["weights"]
    parts_e = sc["_parts"]["emergence"]
    v0 = np.nanmean(np.stack([sc["rs_5"], sc["rs_20"]]), axis=0)
    v1, _ = nz.weighted({"rs": sc["rs_20"], "persistence": sc["persistence"]}, {"rs": 0.6, "persistence": 0.4})
    e_no_p, _ = nz.weighted({k: v for k, v in parts_e.items() if k != "participation"},
                            {k: v for k, v in w["group_emergence"].items() if k != "participation"},
                            settings["critical"]["group_emergence"])
    v2 = 0.5 * sc["momentum"] + 0.5 * e_no_p
    v3 = 0.5 * sc["momentum"] + 0.5 * sc["emergence"]
    out = {"V0": v0, "V1": v1, "V2": v2, "V3": v3}
    for key in out:
        out[key] = np.where(sc["thin"], np.nan, out[key])
    return out


def ablation(result, level, settings):
    """V3 with one evidence family removed (its weight shared by the rest)."""
    sc = result.group[level]
    w = settings["weights"]
    pm, pe, pp = sc["_parts"]["momentum"], sc["_parts"]["emergence"], sc["_parts"]["participation"]
    out = {}
    for family, drop_p in (("volume", "directional_volume"), ("oi", "price_oi"), ("delivery", "delivery")):
        parts = {k: v for k, v in pp.items() if k != drop_p}
        weights = {k: v for k, v in w["participation"].items() if k != drop_p}
        crit = [c for c in settings["critical"]["participation"] if c != drop_p]
        p, _ = nz.weighted(parts, weights, crit)
        e, _ = nz.weighted({**pe, "participation": p}, w["group_emergence"], settings["critical"]["group_emergence"])
        out[f"without_{family}"] = 0.5 * sc["momentum"] + 0.5 * e
    m_nb, _ = nz.weighted({k: v for k, v in pm.items() if k != "breadth"},
                          {k: v for k, v in w["group_momentum"].items() if k != "breadth"}, ["intensity"])
    e_nb, _ = nz.weighted({k: v for k, v in pe.items() if k != "breadth_expansion"},
                          {k: v for k, v in w["group_emergence"].items() if k != "breadth_expansion"}, ["acceleration"])
    out["without_breadth"] = 0.5 * m_nb + 0.5 * e_nb
    for key in out:
        out[key] = np.where(sc["thin"], np.nan, out[key])
    return out


def leadership_events(result, level, settings):
    """[T, G] bool: a future leadership event per 26.1 (top quartile of next-h relative return, positive,
    and breadth at t+h >= event_min_breadth). Outcome label only."""
    r = settings["research"]
    h = r["event_horizon"]
    ev = result.evidence[level]
    rel = np.log1p(ev.values["daily_return"]) - result.feats.market_lr[:, None]
    fwd = forward(rel, h)
    T, G = fwd.shape
    breadth_later = np.full((T, G), np.nan)
    if T > h:
        breadth_later[: T - h] = ev.values["breadth_20"][h:]
    events = np.zeros((T, G), dtype=bool)
    known = np.zeros(T, dtype=bool)
    usable = ~result.group[level]["thin"]
    for t in range(T):
        ok = usable[t] & ~np.isnan(fwd[t])
        if ok.sum() < 4:
            continue
        known[t] = True
        cut = np.quantile(fwd[t][ok], 1 - r["event_top_quantile"])
        events[t] = ok & (fwd[t] >= cut) & (fwd[t] > 0) & (breadth_later[t] >= r["event_min_breadth"])
    return events, known


def signal_outcomes(result, level, settings, h_list):
    ev = result.evidence[level]
    rel = np.log1p(ev.values["daily_return"]) - result.feats.market_lr[:, None]
    sessions = result.inputs.panel.sessions
    fwds = {h: forward(rel, h) for h in h_list}
    events, known = leadership_events(result, level, settings)
    horizon = settings["research"]["event_horizon"]
    out, hits, judged = [], 0, 0
    for s in result.signals.get(level, []):
        g = ev.ids.index(s.group_id)
        item = {"group_id": s.group_id, "name": ev.names[g], "opened": sessions[s.opened].isoformat(),
                "status": s.status, "confirmed": sessions[s.confirmed].isoformat() if s.confirmed is not None else None,
                "closed": sessions[s.closed].isoformat() if s.closed is not None else None, "reason": s.reason}
        for h in h_list:
            item[f"excess_{h}_from_open_pct"] = None if np.isnan(fwds[h][s.opened, g]) else round(100 * float(np.expm1(fwds[h][s.opened, g])), 2)
            if s.confirmed is not None:
                x = fwds[h][s.confirmed, g]
                item[f"excess_{h}_from_confirm_pct"] = None if np.isnan(x) else round(100 * float(np.expm1(x)), 2)
        window = [k for k in range(s.opened, min(len(sessions), s.opened + horizon)) if known[k]]
        if window:
            judged += 1
            hit = bool(any(events[k, g] for k in window))
            hits += hit
            item["became_leadership_event"] = hit
        out.append(item)
    # recall: events whose group had a watch opened in the `horizon` sessions before
    opened = {(ev.ids.index(s.group_id), s.opened) for s in result.signals.get(level, [])}
    found = total = 0
    for t in range(len(sessions)):
        for g in np.flatnonzero(events[t]):
            total += 1
            found += any((g, k) in opened for k in range(max(0, t - horizon), t + 1))
    return {"signals": out, "precision": round(hits / judged, 3) if judged else None, "judged": judged,
            "recall": round(found / total, 3) if total else None, "events": int(total)}


def run(result, settings=None):
    settings = settings or model()
    r = settings["research"]
    hs = r["forward_horizons"]
    T = result.inputs.panel.T
    report = {"sessions": T, "first": result.inputs.panel.sessions[0].isoformat(),
              "last": result.inputs.panel.sessions[-1].isoformat(),
              "caution": "Sample too small for conclusions: forward windows overlap, sessions are correlated. "
                         "Engineering correctness and predictive usefulness are separate tests.",
              "levels": {}}
    for level in ("sector", "industry"):
        ev = result.evidence[level]
        rel = np.log1p(ev.values["daily_return"]) - result.feats.market_lr[:, None]
        fw = {h: forward(rel, h) for h in hs}
        comp = {}
        for name, score in {**variants(result, level, settings), **ablation(result, level, settings)}.items():
            comp[name] = {f"h{h}": evaluate(score, fw[h], h, r["round_trip_cost_pct"]) for h in hs}
        comp["V4"] = {"status": "unavailable", "reason": "needs FPI fortnightly files (institutional.py)"}
        comp["V5"] = {"status": "gated", "reason": f"needs {r['adaptive_min_sessions']} sessions; have {T}"}
        report["levels"][level] = {"models": comp, "signals": signal_outcomes(result, level, settings, hs)}
    # stock level: does the stock momentum score rank next-h relative returns?
    rel = result.feats.rel
    stock = {}
    for h in hs:
        fwd = forward(rel, h)
        score = np.where(result.eligible, result.stock["momentum"], np.nan)
        stock[f"h{h}"] = evaluate(score, fwd, h, r["round_trip_cost_pct"])
    report["stocks"] = {"momentum": stock}
    report["walk_forward"] = {"status": "unavailable" if T < r["adaptive_min_sessions"] else "pending",
                              "reason": f"walk-forward with purged folds needs {r['adaptive_min_sessions']} sessions"}
    report["event_definition"] = (f"Top {int(100 * r['event_top_quantile'])}% of next {r['event_horizon']}-session "
                                  f"relative returns among its level, positive, and breadth >= "
                                  f"{int(100 * r['event_min_breadth'])}% at the end")
    return report
