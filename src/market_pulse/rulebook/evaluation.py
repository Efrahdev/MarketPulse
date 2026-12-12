"""Historical strategy evaluation of a replay `Result`: net returns, costs, drawdown, capital use, benchmarks.

Research only. Everything here is computed from the replay's own records (equity per session, fills, exposure)
and the benchmark curves the replay built on the same sessions; nothing is re-simulated. A replay is evidence,
not proof: these figures carry the replay's biases (`Result.biases`: survivorship, restriction lists assumed
clear, proxy opens, no dividends, no interest on cash).

Definitions (sessions are the replay's evening rows; daily return r_k = E_k / E_{k-1} - 1):
  net                 the equity curve itself: after Zerodha charges and 0.05% slippage on every fill.
  costs               charges = sum of each fill's charges; slippage = the price paid away from the open,
                      value x s / (1 + s) for a buy and value x s / (1 - s) for a sell (s = costs.SLIPPAGE).
  costs_added_back    equity plus the cumulative costs paid up to each session. It does not compound the saved
                      costs and keeps the same trades, so it understates a true zero-cost run slightly; the
                      gap between its CAGR and the net CAGR is the reported cost drag.
  cost_per_year       total costs / mean equity / years, as a share of capital.
  drawdown            1 - E_k / running peak. Episodes start when the curve leaves a peak and end when it
                      regains it (or stay open at the end). Reported: the deepest, its peak, trough and recovery
                      dates, the longest time under water in sessions and calendar days, and Calmar = CAGR /
                      max drawdown.
  capital use         exposure = invested value / equity at each evening's close (the replay's own series),
                      with its mean, median, 10th and 90th percentiles, the share of sessions under half
                      invested, and the mean gap between the exposure the rules allowed and the exposure held.
  benchmarks          for each benchmark curve B on the same sessions: its CAGR and max drawdown, the excess
                      CAGR (strategy minus benchmark), daily active return a_k = r_k - b_k, tracking error =
                      sd(a) x sqrt(sessions per year), information ratio = mean(a) x sessions per year /
                      tracking error, beta = cov(r, b) / var(b), correlation, and up / down capture = mean r on
                      sessions with b > 0 (b < 0) divided by mean b on those sessions.
Annualisation uses the observed sessions per calendar year of the replay, as `replay.statistics` does.
"""
from __future__ import annotations

import math

import numpy as np

from .live import costs as C


def _cagr(curve, sessions) -> float:
    days = (sessions[-1] - sessions[0]).days
    if days <= 0 or curve[0] <= 0 or not math.isfinite(curve[-1]):
        return float("nan")
    return float((curve[-1] / curve[0]) ** (365.25 / days) - 1)


def _per_year(sessions) -> float:
    years = (sessions[-1] - sessions[0]).days / 365.25
    return len(sessions) / years if years > 0 else float("nan")


def slippage(fill) -> float:
    """Rupees paid away from the open on one fill."""
    if fill.shares <= 0:
        return 0.0
    s = C.SLIPPAGE
    return fill.value * s / (1 + s) if fill.side == "buy" else fill.value * s / (1 - s)


def drawdowns(curve, sessions) -> dict:
    c = np.asarray(curve, float)
    if c.size == 0:
        return {"max_drawdown": 0.0, "episodes": 0}
    peak = np.maximum.accumulate(c)
    dd = 1 - c / peak
    episodes, k = [], 0
    while k < len(c):
        if dd[k] <= 0:
            k += 1
            continue
        start = k - 1                                    # the peak the curve left
        end = k
        while end < len(c) and dd[end] > 0:
            end += 1
        trough = start + 1 + int(np.argmax(dd[start + 1:end]))
        recovered = end if end < len(c) else None
        episodes.append((start, trough, recovered, float(dd[trough])))
        k = end
    if not episodes:
        return {"max_drawdown": 0.0, "episodes": 0, "longest_underwater_sessions": 0,
                "longest_underwater_days": 0, "underwater_share": 0.0}
    worst = max(episodes, key=lambda e: e[3])
    last = len(c) - 1

    def length(e):
        stop = e[2] if e[2] is not None else last
        return stop - e[0], (sessions[stop] - sessions[e[0]]).days

    longest = max(episodes, key=lambda e: length(e)[0])
    return {
        "max_drawdown": worst[3],
        "peak_on": sessions[worst[0]].isoformat(),
        "trough_on": sessions[worst[1]].isoformat(),
        "recovered_on": sessions[worst[2]].isoformat() if worst[2] is not None else None,
        "episodes": len(episodes),
        "longest_underwater_sessions": length(longest)[0],
        "longest_underwater_days": length(longest)[1],
        "longest_underwater_from": sessions[longest[0]].isoformat(),
        "still_under_water": episodes[-1][2] is None,
        "underwater_share": float((dd > 0).mean()),
    }


def _benchmark(r, b, per_year) -> dict:
    ok = np.isfinite(r) & np.isfinite(b)
    r, b = r[ok], b[ok]
    out = {"sessions_compared": int(r.size)}
    if r.size < 3:
        return out
    a = r - b
    te = float(np.std(a, ddof=1) * math.sqrt(per_year))
    vb = float(np.var(b, ddof=1))
    out.update({
        "tracking_error": te,
        "information_ratio": float(np.mean(a) * per_year / te) if te > 0 else float("nan"),
        "beta": float(np.cov(r, b, ddof=1)[0, 1] / vb) if vb > 0 else float("nan"),
        "correlation": float(np.corrcoef(r, b)[0, 1]) if vb > 0 and np.std(r) > 0 else float("nan"),
    })
    for name, mask in (("up_capture", b > 0), ("down_capture", b < 0)):
        out[name] = float(r[mask].mean() / b[mask].mean()) if mask.any() and b[mask].mean() != 0 else float("nan")
    return out


def evaluate(res, start_capital: float) -> dict:
    """The evaluation block for one replay `Result` (see the module notes for every definition)."""
    sessions, e = list(res.sessions), np.asarray(res.equity, float)
    if len(e) < 2:
        return {"sessions": len(e), "note": "too few sessions to evaluate"}
    per_year = _per_year(sessions)
    years = (sessions[-1] - sessions[0]).days / 365.25
    index = {d: k for k, d in enumerate(sessions)}
    paid = np.zeros(len(e))
    charges = slip = 0.0
    for f in res.fills:
        if f.shares <= 0:
            continue
        cost = f.charges + slippage(f)
        charges += f.charges
        slip += slippage(f)
        k = index.get(f.day)
        if k is None:                                    # a fill on the open after the last evening
            continue
        paid[k] += cost
    added_back = e + np.cumsum(paid)
    net_cagr, gross_cagr = _cagr(e, sessions), _cagr(added_back, sessions)
    dd = drawdowns(e, sessions)
    r = e[1:] / e[:-1] - 1
    x = np.asarray(res.exposure, float)
    allowed = np.asarray(res.allowed, float)
    out = {
        "sessions": len(e), "years": years, "start_capital": float(start_capital),
        "returns": {
            "total_net": float(e[-1] / e[0] - 1),
            "cagr_net": net_cagr,
            "cagr_costs_added_back": gross_cagr,
            "cost_drag_cagr": gross_cagr - net_cagr,
            "volatility": float(np.std(r, ddof=1) * math.sqrt(per_year)) if r.size > 2 else float("nan"),
            "best_session": float(r.max()), "worst_session": float(r.min()),
        },
        "costs": {
            "charges": charges, "slippage": slip, "total": charges + slip,
            "share_of_start_capital": (charges + slip) / start_capital if start_capital else float("nan"),
            "cost_per_year": (charges + slip) / float(np.mean(e)) / years if years > 0 else float("nan"),
        },
        "drawdown": dd,
        "calmar": net_cagr / dd["max_drawdown"] if dd["max_drawdown"] > 0 else float("nan"),
        "capital_use": {
            "mean_exposure": float(np.mean(x)), "median_exposure": float(np.median(x)),
            "p10_exposure": float(np.percentile(x, 10)), "p90_exposure": float(np.percentile(x, 90)),
            "share_under_half_invested": float((x < 0.5).mean()),
            "mean_unused_allowance": float(np.mean(np.maximum(allowed - x, 0))) if allowed.size == x.size
            else float("nan"),
        },
        "benchmarks": {},
    }
    for name, curve in res.benchmark.items():
        c = np.asarray(curve, float)
        if c.size != len(e):
            continue
        b = c[1:] / c[:-1] - 1
        bc = _cagr(c, sessions)
        out["benchmarks"][name] = {"cagr": bc, "max_drawdown": drawdowns(c, sessions)["max_drawdown"],
                                   "excess_cagr": net_cagr - bc, **_benchmark(r, b, per_year)}
    out["note"] = ("evidence, not proof: carries the replay's biases (see biases); costs_added_back keeps the "
                   "same trades and does not compound the saved costs")
    return out
