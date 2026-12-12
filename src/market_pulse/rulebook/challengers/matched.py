"""Matched comparisons for logged lenses (build plan 5.14, step 24). Research only; replaces random-day tests.

For every flagged stock-day (i, t) the controls are the unflagged stocks on the same date with the same sector,
the same liquidity tercile (20-session median traded value within the day's universe), the same 60-session
volatility tercile and the same lane state. Everything used to match is known at t's close.

Outcome: the net log return from the open of t+1 to the open of t+1+h, h in (5, 10, 20, 60), on split-free
opens, less one round trip of Zerodha charges and slippage on a Rs 1 lakh trade (the same for both sides of the
comparison, so it only puts the levels on a net footing). Dividends are not credited.

    pair effect   e_it = y_it - mean of y over its matched controls
    date effect   d_t  = mean of e_it over the flagged pairs on date t
    estimate      mean of d_t over dates with at least one matched pair (each date counts once)

Standard error: a moving-block bootstrap over the session sequence with blocks of h sessions (overlapping
windows and same-day signals are not independent), B = 2000 draws, fixed seed. The effective number of
independent dates is var(d) / SE^2, the number of independent dates that would give the same precision.
p-values are two-sided from the bootstrap distribution centred on zero, and adjusted across every lens and
horizon in the report by Benjamini-Hochberg. The minimum detectable effect at 5% and 80% power is 2.8 x SE;
a report with an estimate inside that band says it is underpowered, it does not say there is no effect.

A lens that itself decides one of the matching keys cannot be matched on it (every control would share the
flag), so it is matched on the keys that remain; LENS_KEYS lists those cases and each row names its keys.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..lenses.delivery import log_factor
from ..live import costs as C

HORIZONS = (5, 10, 20, 60)
DRAWS = 2000
SEED = 20261212
TRADE_VALUE = 100_000.0
MDE_FACTOR = 1.96 + 0.84


def round_trip_log_cost(day, value=TRADE_VALUE) -> float:
    buy = C.charges("buy", value, day).total / value + C.SLIPPAGE
    sell = C.charges("sell", value, day).total / value + C.SLIPPAGE
    return math.log(1 - sell) - math.log(1 + buy)


def outcomes(panel, h) -> np.ndarray:
    """[T,N] net log return from the open of t+1 to the open of t+1+h; NaN when the window is incomplete."""
    T, N = panel.T, panel.N
    bo = np.asarray(panel.raw["open"], float) * np.exp(-log_factor(panel.factor))
    out = np.full((T, N), np.nan)
    if T > h + 1:
        with np.errstate(invalid="ignore", divide="ignore"):
            out[:T - h - 1] = np.log(bo[h + 1:] / bo[1:T - h])
    cost = np.array([round_trip_log_cost(d) for d in panel.sessions])
    return out + cost[:, None]


def terciles(x, within) -> np.ndarray:
    """[T,N] 0/1/2 tercile of x among the day's `within` stocks (by mid-rank), -1 outside or unknown."""
    x = np.asarray(x, float)
    T, N = x.shape
    out = np.full((T, N), -1)
    for t in range(T):
        ok = np.asarray(within[t], bool) & np.isfinite(x[t])
        v = x[t][ok]
        if v.size < 3:
            continue
        below = (v[None, :] < v[:, None]).sum(axis=1)
        eq = (v[None, :] == v[:, None]).sum(axis=1)
        q = (below + 0.5 * eq) / v.size
        out[t, np.flatnonzero(ok)] = np.minimum((q * 3).astype(int), 2)
    return out


def median_split(x, within) -> np.ndarray:
    """1 above the day's median among `within`, 0 below, NaN at the median, outside or unknown."""
    x = np.asarray(x, float)
    out = np.full(x.shape, np.nan)
    for t in range(x.shape[0]):
        ok = np.asarray(within[t], bool) & np.isfinite(x[t])
        if ok.sum() < 2:
            continue
        m = np.median(x[t][ok])
        out[t][ok & (x[t] > m)] = 1.0
        out[t][ok & (x[t] < m)] = 0.0
    return out


KEYS = ("sector", "liquidity", "volatility", "lane")


@dataclass
class Strata:
    sector: np.ndarray         # [T,N] object
    liquidity: np.ndarray      # [T,N] tercile, -1 unknown
    volatility: np.ndarray
    lane: np.ndarray           # [T,N] object
    leadership: np.ndarray | None = None   # [T,N] object, used in place of the lane for lenses that set it
    resilience: np.ndarray | None = None


def strata(inp) -> Strata:
    """Matching keys from a replay.Inputs."""
    uni = inp.uni.member
    return Strata(inp.sector, terciles(inp.uni.median_traded_value, uni), terciles(inp.vol, uni),
                  np.asarray(inp.lanes.category, dtype=object), np.asarray(inp.lead.state, dtype=object),
                  np.asarray(inp.res.state, dtype=object))


def _known(name, a):
    if name in ("liquidity", "volatility"):
        return a >= 0
    known = np.array([v is not None for v in a])
    if name in ("leadership", "resilience"):
        known &= np.isin(a, ("positive", "not_positive"))
    return known


def pair_effects(flag, y, st: Strata, keys=KEYS):
    """{t: [effects]} and the counts of flagged, matched pairs and controls used. `keys` names the Strata
    fields a control must share; a lens that sets a key itself (a lane, a sector) is matched without it."""
    f = np.asarray(flag, float)
    T, N = f.shape
    cols = [getattr(st, k) for k in keys]
    by_date, flagged, matched, controls = {}, 0, 0, 0
    for t in range(T):
        yt = y[t]
        known = np.isfinite(f[t]) & np.isfinite(yt)
        for k, c in zip(keys, cols):
            known &= _known(k, c[t])
        if not known.any():
            continue
        pool = {}
        for j in np.flatnonzero(known & (f[t] == 0)):
            pool.setdefault(tuple(c[t, j] for c in cols), []).append(j)
        for j in np.flatnonzero(known & (f[t] == 1)):
            flagged += 1
            ctl = pool.get(tuple(c[t, j] for c in cols))
            if not ctl:
                continue
            matched += 1
            controls += len(ctl)
            by_date.setdefault(t, []).append(float(yt[j] - np.mean(yt[ctl])))
    return by_date, flagged, matched, controls


def block_bootstrap(series, block, draws=DRAWS, seed=SEED):
    """Means of NaN-skipping resamples of `series` (one value per session, NaN where none) in moving blocks."""
    x = np.asarray(series, float)
    n = len(x)
    rng = np.random.default_rng(seed)
    if n == 0:
        return np.array([])
    block = max(1, min(block, n))
    k = math.ceil(n / block)
    starts = rng.integers(0, n - block + 1, size=(draws, k))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(draws, -1)[:, :n]
    s = x[idx]
    with np.errstate(invalid="ignore"):
        return np.nanmean(s, axis=1)


@dataclass
class Comparison:
    lens: str
    horizon: int
    keys: tuple
    estimate: float
    se: float
    ci_low: float
    ci_high: float
    p: float
    p_adjusted: float
    dates: int
    effective_dates: float
    pairs_flagged: int
    pairs_matched: int
    controls_per_pair: float
    mde: float
    underpowered: bool


def compare(lens, flag, panel, st: Strata, h, *, draws=DRAWS, seed=SEED, y=None, keys=KEYS) -> Comparison:
    y = outcomes(panel, h) if y is None else y
    keys = tuple(keys)
    by_date, flagged, matched, controls = pair_effects(flag, y, st, keys)
    T = panel.T
    d = np.full(T, np.nan)
    for t, e in by_date.items():
        d[t] = np.mean(e)
    n = int(np.isfinite(d).sum())
    nan = float("nan")
    if n < 2:
        return Comparison(lens, h, keys, nan if n == 0 else float(np.nanmean(d)), nan, nan, nan, nan, nan, n, nan,
                          flagged, matched, controls / matched if matched else nan, nan, True)
    z = date_summary(d, h, draws, seed)
    return Comparison(lens, h, keys, z["estimate"], z["se"], z["ci_low"], z["ci_high"], z["p"], z["p"], n,
                      z["effective_dates"], flagged, matched, controls / matched, z["mde"], z["underpowered"])


def date_summary(d, h, draws=DRAWS, seed=SEED) -> dict:
    """Mean of a per-session series (NaN where no value; each date counts once) with a moving-block bootstrap
    (blocks of h sessions): standard error, 95% interval, two-sided p against zero, effective dates and the
    minimum detectable effect. Shared by the matched comparisons and the discovery tests."""
    d = np.asarray(d, float)
    n = int(np.isfinite(d).sum())
    nan = float("nan")
    if n < 2:
        est = nan if n == 0 else float(np.nanmean(d))
        return dict(estimate=est, se=nan, ci_low=nan, ci_high=nan, p=nan, dates=n, effective_dates=nan, mde=nan,
                    underpowered=True)
    first, last = np.flatnonzero(np.isfinite(d))[[0, -1]]
    seq = d[first:last + 1]
    est = float(np.nanmean(seq))
    boot = block_bootstrap(seq, h, draws, seed)
    boot = boot[np.isfinite(boot)]
    se = float(np.std(boot, ddof=1))
    lo, hi = (float(v) for v in np.percentile(boot, [2.5, 97.5]))
    centred = boot - boot.mean()
    p = float(min(1.0, (np.abs(centred) >= abs(est)).mean() + 1.0 / len(boot)))
    var_d = float(np.nanvar(seq, ddof=1))
    eff = min(float(n), var_d / se ** 2) if se > 0 else nan   # never more than the dates themselves
    mde = MDE_FACTOR * se
    return dict(estimate=est, se=se, ci_low=lo, ci_high=hi, p=p, dates=n, effective_dates=eff, mde=mde,
                underpowered=abs(est) < mde)


def benjamini_hochberg(p) -> np.ndarray:
    p = np.asarray(p, float)
    out = np.full(p.shape, np.nan)
    ok = np.isfinite(p)
    m = int(ok.sum())
    if m == 0:
        return out
    v = p[ok]
    order = np.argsort(v)
    ranked = v[order] * m / np.arange(1, m + 1)
    adj = np.minimum.accumulate(ranked[::-1])[::-1]
    res = np.empty(m)
    res[order] = np.minimum(adj, 1.0)
    out[ok] = res
    return out


# A lens that decides a matching key is matched on what is left: the lane is the leadership x resilience
# category, so a leadership flag is matched on the resilience state instead (and the other way round), and a
# sector-level flag is the same for every stock of a sector on a date, so it is matched across sectors.
LENS_KEYS = {
    "leadership_positive": ("sector", "liquidity", "volatility", "resilience"),
    "resilience_positive": ("sector", "liquidity", "volatility", "leadership"),
    "leader_and_resilient": ("sector", "liquidity", "volatility"),
    "sector_leading_or_improving": ("liquidity", "volatility", "lane"),
}


def report(flags: dict, panel, st: Strata, horizons=HORIZONS, *, draws=DRAWS, seed=SEED) -> list:
    """Every lens at every horizon, with Benjamini-Hochberg adjustment across the whole report."""
    ys = {h: outcomes(panel, h) for h in horizons}
    rows = [compare(name, f, panel, st, h, draws=draws, seed=seed, y=ys[h], keys=LENS_KEYS.get(name, KEYS))
            for name, f in flags.items() for h in horizons]
    adj = benjamini_hochberg([r.p for r in rows])
    for r, a in zip(rows, adj):
        r.p_adjusted = float(a)
    return rows


def _state_flag(state):
    s = np.asarray(state, dtype=object)
    return np.where(s == "positive", 1.0, np.where(s == "not_positive", 0.0, np.nan))


def lens_flags(inp, extras) -> dict:
    """The logged lenses as 1 (flagged), 0 (comparison pool) or NaN (unknown or outside the universe).

    Cut-offs are signs or the day's median, never tuned numbers. The joint accumulation state is plan 5.13's
    priority 1: more delivery than expected (ED20 > 0), compression in the lower half and R+.
    """
    member = np.asarray(inp.uni.member, bool)
    lead, res = _state_flag(inp.lead.state), _state_flag(inp.res.state)
    both = np.where(np.isfinite(lead) & np.isfinite(res), lead * res, np.nan)
    sector = np.where(np.isfinite(lead) | np.isfinite(res), np.asarray(extras.sector_ok, float), np.nan)
    ed = np.asarray(extras.ed20, float)
    cr_low = 1.0 - median_split(extras.cr, member)
    acc = np.where(np.isfinite(ed) & np.isfinite(cr_low) & np.isfinite(res), (ed > 0) * cr_low * res, np.nan)
    flags = {
        "leadership_positive": lead,
        "resilience_positive": res,
        "leader_and_resilient": both,
        "sector_leading_or_improving": sector,
        "delivery_only_upper_half": median_split(extras.delivery_only, member),
        "oi_only_upper_half": median_split(extras.oi_only, member),
        "compression_lower_half": cr_low,
        "accumulation_joint_state": acc,
    }
    dl = getattr(extras, "delivery", None)
    if dl is not None and getattr(dl, "signed_sum", None) is not None:   # fix 3: the sign, not the positive part
        sg = np.asarray(dl.signed_sum, float)
        pos = np.where(np.isfinite(sg), (sg > 0).astype(float), np.nan)
        flags["delivery_signed_sum_positive"] = pos
        pct = np.asarray(dl.ed20_fallback_pct, float)
        flags["excess_delivery_above_own_median"] = np.where(np.isfinite(pct), (pct > 50).astype(float), np.nan)
        flags["accumulation_joint_state_signed"] = np.where(np.isfinite(pos) & np.isfinite(cr_low) & np.isfinite(res),
                                                            pos * cr_low * res, np.nan)
        crb = getattr(extras, "cr_before", None)
        if crb is not None:                                   # fix 4: compression known before the delivery window
            crb_low = 1.0 - median_split(crb, member)
            flags["compression_before_lower_half"] = crb_low
            flags["accumulation_after_compression"] = np.where(
                np.isfinite(pos) & np.isfinite(crb_low) & np.isfinite(res), pos * crb_low * res, np.nan)
    ab = getattr(extras, "absorption", None)
    if ab is not None:                                        # fix 2: A20 beside the displacement residual
        flags["absorption_a20_upper_half"] = median_split(ab.a20, member)
        flags["displacement_residual_positive"] = np.where(np.isfinite(ab.d20), (ab.d20 > 0).astype(float), np.nan)
    return {k: np.where(member, v, np.nan) for k, v in flags.items()}


def as_rows(rows) -> list:
    import dataclasses
    return [dataclasses.asdict(r) for r in rows]


def main(argv=None):
    """Matched comparisons of every logged lens on Arhaan's research database (research only)."""
    import argparse
    import datetime as dt
    import json
    from pathlib import Path

    import duckdb

    from .. import kernels, pit, replay as RP, universe as U
    from ..lenses import delivery as DL, oi as OI
    from . import books as B
    ap = argparse.ArgumentParser(description="Matched comparisons of the logged lenses (research only)")
    ap.add_argument("--db", default="data/research/rulebook.duckdb")
    ap.add_argument("--as-of", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--sessions", type=int, default=1500)
    ap.add_argument("--draws", type=int, default=DRAWS)
    ap.add_argument("--out", default="runtime/rulebook/matched")
    a = ap.parse_args(argv)
    con = duckdb.connect(a.db, read_only=True)
    panel = pit.load(con, a.as_of, a.sessions)
    inp = RP.prepare(panel, kernels.assumed_reference(panel), U.restrict_from_db(con, panel.sessions, unknown="allow"))
    fut = OI.load(con, panel)
    dl = DL.measure(panel, deal_day=DL.deal_days(con, panel), short_sold=DL.short_sold(con, panel))
    x = B.prepare_extras(inp, oi=(fut, OI.measure(panel, fut)), delivery=dl)
    rows = report(lens_flags(inp, x), panel, strata(inp), draws=a.draws)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"matched_{a.as_of.isoformat()}.json").write_text(json.dumps(as_rows(rows), indent=2, default=str))
    for r in rows:
        print(f"{r.lens:30s} h={r.horizon:2d} est={r.estimate:+.4f} se={r.se:.4f} q={r.p_adjusted:.3f} "
              f"dates={r.dates} eff={r.effective_dates:.0f}{' underpowered' if r.underpowered else ''}")


if __name__ == "__main__":
    main()
