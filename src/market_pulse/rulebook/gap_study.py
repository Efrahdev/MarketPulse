"""How many observed overnight gaps R5 should require (Track B; research only, never read by `live/`).

R5 sizes a buy so that a stressed overnight gap loses at most 0.5% of the book; the stressed loss is the larger of
8% and the 99th percentile of the last 500 adverse gaps, plus 0.3%. Review 3 added a count rule (MIN_GAP_OBSERVATIONS,
provisionally 450 of 500). The reviewer's point: with 450 to 500 observations the empirical Q99 rests on about the
five largest adverse gaps, and the 50 missing gaps may be exactly the dangerous ones (suspensions, halts, stress).
So the threshold should be chosen by the quality of the risk estimate, not by how many stocks it lets through.

For each threshold in THRESHOLDS this study measures, over every stock-evening with a 500-session span:

  qualified         how many stock-evenings meet the count (the eligibility cost, reported, not the criterion);
  floor_binds       the share where the Q99 is below R5's 8% floor, so the count cannot change the size at all;
  tail_support      how many observations lie at or beyond the Q99 (about 1% of the count: the estimate's base);
  leave_k_out       how far the stressed loss falls when the k largest adverse gaps are removed (k = 1, 2, 3):
                    the estimate's dependence on single events;
  hidden_risk       the worst case the threshold allows: from windows with every gap observed, remove the
                    (500 - threshold) most adverse gaps, as if missingness had fallen exactly on the dangerous days,
                    and measure how far the stressed loss falls and how far the position size rises;
  stress_missing    among the stock-evenings that qualify with gaps missing: the share of missing gaps that fall on
                    market stress days (the index's worst 5% of daily returns in the window) against the 5% expected
                    if missingness were unrelated to stress.

Each figure is a distribution over stock-evenings (median, 90th percentile, maximum). The study reads only gaps
known by each evening (the window ends at the evening). Nothing here changes the engine: the result goes to Arhaan
with a recommendation, and a new threshold would be a new engine version.
"""
from __future__ import annotations

import numpy as np

from .live import sizing as SZ

THRESHOLDS = (450, 475, 490, 500)
LEAVE_OUT = (1, 2, 3)
STRESS_SHARE = 0.05


def _stats(x) -> dict:
    x = np.asarray([v for v in x if np.isfinite(v)], float)
    if not x.size:
        return {"n": 0, "median": None, "p90": None, "max": None}
    return {"n": int(x.size), "median": float(np.median(x)), "p90": float(np.quantile(x, 0.9)),
            "max": float(x.max())}


def _loss(adverse: np.ndarray) -> float:
    """R5's stressed loss from a set of adverse gaps (positive numbers are losses)."""
    tail = float(np.quantile(adverse, SZ.GAP_QUANTILE, method="linear"))
    return max(SZ.LOSS_FLOOR, tail) + SZ.COST_ALLOWANCE


def _stress_days(index_ret: np.ndarray, end: int) -> np.ndarray:
    """[GAP_WINDOW] bool: the window's market stress days, the worst STRESS_SHARE of index daily returns."""
    w = np.asarray(index_ret[max(0, end - SZ.GAP_WINDOW + 1):end + 1], float)
    out = np.zeros(SZ.GAP_WINDOW, bool)
    ok = np.isfinite(w)
    if ok.sum() < 20:
        return out
    cut = np.quantile(w[ok], STRESS_SHARE)
    out[SZ.GAP_WINDOW - w.size:] = ok & (w <= cut)
    return out


def study(gaps: np.ndarray, index_ret: np.ndarray, rows=None, thresholds=THRESHOLDS, step: int = 1) -> dict:
    """The study over [T, N] overnight gaps and [T] index daily returns, for the evenings in `rows` (default: every
    row with 500 sessions before it), every `step`-th evening."""
    g = np.asarray(gaps, float)
    T, N = g.shape
    rows = range(SZ.GAP_WINDOW - 1, T, step) if rows is None else rows
    per = {k: {"qualified": 0, "floor": 0, "support": [], "loo": {j: [] for j in LEAVE_OUT}, "hidden_loss": [],
               "hidden_size": [], "missing": 0, "missing_on_stress": 0} for k in thresholds}
    spans = 0
    for t in rows:
        stress = _stress_days(index_ret, t)
        for j in range(N):
            w = g[t - SZ.GAP_WINDOW + 1:t + 1, j] if t >= SZ.GAP_WINDOW - 1 else g[:t + 1, j]
            if SZ.gap_history(w) < SZ.GAP_WINDOW:
                continue
            spans += 1
            known = np.isfinite(w)
            n = int(known.sum())
            adverse = np.sort(-w[known])
            full = n == SZ.GAP_WINDOW
            base = _loss(adverse) if n else np.nan
            for k in thresholds:
                r = per[k]
                if full and k < SZ.GAP_WINDOW:
                    cut = adverse[:k]                 # keep the k least adverse: the 500 - k worst went missing
                    hidden = _loss(cut)
                    r["hidden_loss"].append((base - hidden) / base)
                    r["hidden_size"].append(base / hidden - 1.0)      # stressed-risk amount is 1 / loss
                if n < k:
                    continue
                r["qualified"] += 1
                q = np.quantile(adverse, SZ.GAP_QUANTILE, method="linear")
                r["support"].append(int((adverse >= q).sum()))
                r["floor"] += int(q < SZ.LOSS_FLOOR)
                for m in LEAVE_OUT:
                    if n - m > 1:
                        r["loo"][m].append((base - _loss(adverse[:-m])) / base)
                miss = ~known
                if miss.any():
                    r["missing"] += int(miss.sum())
                    r["missing_on_stress"] += int((miss & stress).sum())
    out = {"stock_evenings_with_span": spans, "stress_share_expected": STRESS_SHARE, "thresholds": {}}
    for k in thresholds:
        r = per[k]
        out["thresholds"][k] = {
            "qualified": r["qualified"],
            "qualified_share": r["qualified"] / spans if spans else None,
            "floor_binds_share": r["floor"] / r["qualified"] if r["qualified"] else None,
            "tail_support": _stats(r["support"]),
            "leave_k_out_loss_drop": {m: _stats(v) for m, v in r["loo"].items()},
            "hidden_risk_loss_drop": _stats(r["hidden_loss"]) if k < SZ.GAP_WINDOW else None,
            "hidden_risk_size_increase": _stats(r["hidden_size"]) if k < SZ.GAP_WINDOW else None,
            "missing_gaps": r["missing"],
            "missing_on_stress_share": (r["missing_on_stress"] / r["missing"]) if r["missing"] else None,
        }
    out["note"] = ("loss drops and size increases are fractions; hidden risk is the worst case each threshold "
                   "allows (missing gaps falling on the most adverse days); a stress share well above 5% means "
                   "missingness clusters in stress and a lower count hides risk")
    return out


def index_returns(panel, name: str | None = None) -> np.ndarray:
    """[T] daily log returns of the panel's index (the first one when no name is given)."""
    closes = panel.index_close
    if not closes:
        return np.full(panel.T, np.nan)
    c = np.asarray(closes[name] if name else next(iter(closes.values())), float)
    out = np.full(c.shape, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        out[1:] = np.log(c[1:] / c[:-1])
    return out


# ---------------------------------------------------------------- command line (runs on Arhaan's PC)
def main(argv=None):
    import argparse
    import datetime as dt
    import json
    from pathlib import Path

    import duckdb

    from . import pit
    from .live import tide
    ap = argparse.ArgumentParser(description="R5 gap-count threshold study (research only)")
    ap.add_argument("--db", default="data/research/rulebook.duckdb")
    ap.add_argument("--as-of", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--sessions", type=int, default=1500)
    ap.add_argument("--step", type=int, default=5, help="study every n-th evening (speed)")
    ap.add_argument("--out", default="runtime/rulebook/gap_study.json")
    a = ap.parse_args(argv)
    con = duckdb.connect(a.db, read_only=True)
    panel = pit.load(con, a.as_of, a.sessions)
    gaps = SZ.overnight_gaps(panel.raw["open"], panel.raw["prev_close"])
    rep = study(gaps, index_returns(panel, tide.INDEX if tide.INDEX in panel.index_close else None),
                step=a.step)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(rep, indent=2), encoding="utf-8")
    print(json.dumps(rep["thresholds"], indent=2))


if __name__ == "__main__":
    main()
