"""Early-discovery test and the four-arm factorial test (fix 8). Research only; nothing here feeds the live book.

Two questions the matched comparisons (step 24) do not answer.

1. Does the system find stocks early, or after the move?

   Events, both known at t's close:
     fresh_resilience   R+ today from a known not-positive R state yesterday (lanes.freshness == "fresh")
     fresh_leadership   L+ today from a known not-positive L state yesterday

   For each event on a universe member:
     excess outcome   the net open-to-open return of matched.outcomes (t+1 to t+1+h) less that date's mean
                      over the universe members with a known outcome (market-relative)
     false alarm      excess outcome <= 0
     run-up           the basis-free 60-session close-to-close log return up to t, less that date's member mean:
                      how much of the move had already happened when the event fired
     after a large / small run-up
                      the excess outcome of events whose run-up was above / below the day's member median: if the
                      first is clearly worse, the event mostly arrives after the move is gone

   For fresh_resilience only, against leadership (the lens the market already sees):
     already a leader the share of events that were L+ on the event day itself (no head start possible)
     reached L+       the share of the rest that turned L+ within 60 sessions (counted only where the 60 sessions
                      after the event exist, so late events do not look like misses)
     lead time        sessions from the event to the first L+ day, among those that reached it
     head start       the market-relative open-to-open return from t+1 to the open after the first L+ day: what a
                      buyer on the resilience signal had already earned when a buyer on leadership could enter

   Every mean is taken per date first (each date counts once), then over dates, with the moving-block bootstrap
   of matched.date_summary (blocks of h sessions, or of 60 sessions for the lead-time measures).

2. Do delivery and compression each add something among R+ stocks, and do they add more together?

   Among R+ universe members with both flags known:
     D   signed delivery sum over 20 sessions > 0 (fix 3)
     C   compression measured before the delivery window in the lower half of the day's universe (fix 4;
         compression at t when cr_before was not supplied, and the report says so)

   On each date with all four cells non-empty, the cell means m00, m10 (D only), m01 (C only), m11 (both):
     main effect of D      ((m10 - m00) + (m11 - m01)) / 2
     main effect of C      ((m01 - m00) + (m11 - m10)) / 2
     interaction           m11 - m10 - m01 + m00
   Each date counts once, so every arm is judged on the same days with the same opportunity budget, and a date
   where any cell is empty is left out rather than filled in. Benjamini-Hochberg runs across all contrasts and
   horizons in the report; the minimum detectable effect is reported beside each estimate, and an estimate
   inside it is called underpowered, not "no effect".
"""
from __future__ import annotations

import numpy as np

from ..lenses.delivery import log_factor
from ..live import lanes as LN, leadership as L, resilience as R
from .matched import DRAWS, SEED, benjamini_hochberg, date_summary, median_split, outcomes

HORIZONS = (20, 60)
FOLLOW = 60          # sessions a fresh-resilience event is followed for an L+ turn
RUN_UP = 60          # sessions of run-up before an event


def _demean(x, within) -> np.ndarray:
    """x less the day's mean over `within` rows with a known x; NaN outside `within` or where unknown."""
    x = np.where(within, np.asarray(x, float), np.nan)
    return x - _per_date_mean(x, np.isfinite(x))[:, None]


def _per_date_mean(value, mask) -> np.ndarray:
    """[T] mean of value over mask rows with a known value; NaN on dates with none."""
    v = np.where(mask & np.isfinite(value), value, np.nan)
    n = np.isfinite(v).sum(axis=1)
    out = np.full(v.shape[0], np.nan)
    ok = n > 0
    out[ok] = np.nansum(v[ok], axis=1) / n[ok]
    return out


def run_up(panel, within, sessions=RUN_UP) -> np.ndarray:
    """[T,N] basis-free close log return over the last `sessions` sessions, less the day's member mean."""
    bc = np.asarray(panel.raw["close"], float) * np.exp(-log_factor(panel.factor))
    out = np.full(bc.shape, np.nan)
    if bc.shape[0] > sessions:
        with np.errstate(invalid="ignore", divide="ignore"):
            out[sessions:] = np.log(bc[sessions:] / bc[:-sessions])
    return _demean(out, within)


def events(inp) -> dict:
    """{name: [T,N] bool} the two discovery events on universe members, known at t's close."""
    member = np.asarray(inp.uni.member, bool)
    lead = np.asarray(inp.lead.state, dtype=object)
    turned = np.zeros(lead.shape, bool)
    turned[1:] = (lead[1:] == L.POSITIVE) & (lead[:-1] == L.NOT_POSITIVE)
    fresh = np.asarray(LN.freshness(np.asarray(inp.res.state, dtype=object)), dtype=object) == "fresh"
    return {"fresh_resilience": fresh & member, "fresh_leadership": turned & member}


def lead_times(event, leader, follow=FOLLOW):
    """For each event cell (t, i): the sessions to the first L+ day in t+1..t+follow.

    Returns (rows, cols, already, reached, lag): `already` True where the stock was L+ on the event day,
    `reached` True / False where the follow window is complete (NaN-like None where it is not and no L+ was
    seen yet), `lag` the sessions to the first L+ day (0 for `already`, -1 where none was seen)."""
    event, leader = np.asarray(event, bool), np.asarray(leader, bool)
    T = event.shape[0]
    rows, cols = np.nonzero(event)
    already = leader[rows, cols]
    reached = np.full(rows.size, None, dtype=object)
    lag = np.full(rows.size, -1)
    for k, (t, i) in enumerate(zip(rows, cols)):
        if already[k]:
            lag[k] = 0
            continue
        ahead = leader[t + 1:min(T, t + 1 + follow), i]
        hit = np.flatnonzero(ahead)
        if hit.size:
            lag[k] = int(hit[0]) + 1
            reached[k] = True
        elif t + follow <= T - 1:
            reached[k] = False
    return rows, cols, already, reached, lag


def head_start(panel, within, rows, cols, lag) -> np.ndarray:
    """Market-relative log return from the open of t+1 to the open after the first L+ day (t+lag+1), per event;
    NaN where the stock never turned L+ (lag <= 0) or the exit open does not exist yet. Gross: no costs, because
    both buyers would pay the same round trip."""
    bo = np.asarray(panel.raw["open"], float) * np.exp(-log_factor(panel.factor))
    T = bo.shape[0]
    with np.errstate(invalid="ignore", divide="ignore"):
        lo = np.log(np.where(within, bo, np.nan))
    out = np.full(rows.size, np.nan)
    for k, (t, i, g) in enumerate(zip(rows, cols, lag)):
        a, b = t + 1, t + g + 1
        if g <= 0 or b > T - 1:
            continue
        r = lo[b] - lo[a]
        if np.isfinite(r[i]):
            out[k] = r[i] - r[np.isfinite(r)].mean()
    return out


def _dated(rows, values, T) -> np.ndarray:
    """[T] per-date mean of per-event values (NaN-valued events ignored)."""
    s, n = np.zeros(T), np.zeros(T)
    v = np.asarray(values, float)
    ok = np.isfinite(v)
    np.add.at(s, rows[ok], v[ok])
    np.add.at(n, rows[ok], 1)
    out = np.full(T, np.nan)
    out[n > 0] = s[n > 0] / n[n > 0]
    return out


def early_discovery(inp, horizons=HORIZONS, *, draws=DRAWS, seed=SEED, y=None) -> list:
    """Rows of the early-discovery report: one per event type and horizon, plus one lead-time row for
    fresh_resilience. `y` may pass {h: outcomes} to reuse them."""
    panel = inp.panel
    member = np.asarray(inp.uni.member, bool)
    ev = events(inp)
    ru = run_up(panel, member)
    big = median_split(ru, member)
    rows = []
    for h in horizons:
        yh = outcomes(panel, h) if y is None else y[h]
        ex = _demean(yh, member)
        for name, mask in ev.items():
            m = mask & np.isfinite(ex)
            z = date_summary(_per_date_mean(ex, m), h, draws, seed)
            alarm = _per_date_mean(np.where(m, (ex <= 0).astype(float), np.nan), m)
            after_big = date_summary(_per_date_mean(ex, m & (big == 1)), h, draws, seed)
            after_small = date_summary(_per_date_mean(ex, m & (big == 0)), h, draws, seed)
            rows.append(dict(
                test="early_discovery", event=name, horizon=h, events=int(m.sum()), **z,
                false_alarm_share=float(np.nanmean(alarm)) if np.isfinite(alarm).any() else float("nan"),
                run_up_mean=float(np.nanmean(_per_date_mean(ru, m))) if (m & np.isfinite(ru)).any() else float("nan"),
                excess_after_large_run_up=after_big["estimate"], excess_after_small_run_up=after_small["estimate"],
                events_after_large_run_up=int((m & (big == 1)).sum()),
                events_after_small_run_up=int((m & (big == 0)).sum())))
    r, c, already, reached, lag = lead_times(ev["fresh_resilience"], np.asarray(inp.lead.state) == L.POSITIVE)
    T = panel.T
    known = np.array([x is not None for x in reached]) & ~already
    hit = np.array([x is True for x in reached])
    hs = head_start(panel, member, r, c, lag)
    zr = date_summary(_dated(r[known], hit[known].astype(float), T), FOLLOW, draws, seed)
    zh = date_summary(_dated(r, hs, T), FOLLOW, draws, seed)
    rows.append(dict(
        test="lead_time", event="fresh_resilience", horizon=FOLLOW, events=int(r.size),
        already_leader_share=float(already.mean()) if r.size else float("nan"),
        events_followed=int(known.sum()), reached_leadership_share=zr["estimate"], reached_se=zr["se"],
        lead_time_median=float(np.median(lag[hit])) if hit.any() else float("nan"),
        lead_time_mean=float(np.mean(lag[hit])) if hit.any() else float("nan"),
        head_start=zh["estimate"], head_start_se=zh["se"], head_start_p=zh["p"], head_start_mde=zh["mde"],
        head_start_underpowered=zh["underpowered"], head_start_events=int(np.isfinite(hs).sum())))
    return rows


CONTRASTS = ("main_delivery", "main_compression", "interaction")


def factorial_from(y, d_flag, c_flag, within, h, *, draws=DRAWS, seed=SEED, min_cell=1) -> list:
    """The four-arm contrasts from an outcome panel and two 0/1/NaN flags on the `within` rows (see module
    docstring). Returns one row per contrast with cell counts; p is unadjusted here."""
    y = np.asarray(y, float)
    d, c = np.asarray(d_flag, float), np.asarray(c_flag, float)
    ok = np.asarray(within, bool) & np.isfinite(y) & np.isfinite(d) & np.isfinite(c)
    T = y.shape[0]
    cells = {}
    counts = {}
    for dv in (0, 1):
        for cv in (0, 1):
            m = ok & (d == dv) & (c == cv)
            counts[(dv, cv)] = m.sum(axis=1)
            cells[(dv, cv)] = _per_date_mean(y, m)
    full = np.all([counts[k] >= min_cell for k in counts], axis=0)
    m00, m10, m01, m11 = (np.where(full, cells[k], np.nan) for k in ((0, 0), (1, 0), (0, 1), (1, 1)))
    series = {
        "main_delivery": ((m10 - m00) + (m11 - m01)) / 2,
        "main_compression": ((m01 - m00) + (m11 - m10)) / 2,
        "interaction": m11 - m10 - m01 + m00,
    }
    n_cells = {f"stock_days_d{k[0]}c{k[1]}": int(np.where(full, counts[k], 0).sum()) for k in counts}
    out = []
    for name in CONTRASTS:
        z = date_summary(series[name], h, draws, seed)
        out.append(dict(test="factorial", contrast=name, horizon=h, dates_all_four_cells=int(full.sum()),
                        dates_considered=int(T), **z, **n_cells))
    return out


def factorial(inp, extras, horizons=HORIZONS, *, draws=DRAWS, seed=SEED, y=None) -> list:
    """Resilience x delivery x compression: the contrasts among R+ members, BH-adjusted across the report."""
    member = np.asarray(inp.uni.member, bool)
    rpos = member & (np.asarray(inp.res.state, dtype=object) == R.POSITIVE)
    dl = getattr(extras, "delivery", None)
    if dl is None or getattr(dl, "signed_sum", None) is None:
        return []
    sg = np.asarray(dl.signed_sum, float)
    d_flag = np.where(np.isfinite(sg), (sg > 0).astype(float), np.nan)
    crb = getattr(extras, "cr_before", None)
    source = "cr_before" if crb is not None else "cr"
    c_flag = 1.0 - median_split(crb if crb is not None else extras.cr, member)
    rows = []
    for h in horizons:
        yh = outcomes(inp.panel, h) if y is None else y[h]
        for r in factorial_from(_demean(yh, member), d_flag, c_flag, rpos, h, draws=draws, seed=seed):
            r["compression_source"] = source
            rows.append(r)
    adj = benjamini_hochberg([r["p"] for r in rows])
    for r, q in zip(rows, adj):
        r["p_adjusted"] = float(q)
    return rows


def main(argv=None):
    """Early-discovery and four-arm tests on Arhaan's research database (research only)."""
    import argparse
    import datetime as dt
    import json
    from pathlib import Path

    import duckdb

    from .. import kernels, pit, replay as RP, universe as U
    from ..lenses import delivery as DL, oi as OI
    from . import books as B
    ap = argparse.ArgumentParser(description="Early-discovery and four-arm tests (research only)")
    ap.add_argument("--db", default="data/research/rulebook.duckdb")
    ap.add_argument("--as-of", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--sessions", type=int, default=1500)
    ap.add_argument("--draws", type=int, default=DRAWS)
    ap.add_argument("--out", default="runtime/rulebook/discovery")
    a = ap.parse_args(argv)
    con = duckdb.connect(a.db, read_only=True)
    panel = pit.load(con, a.as_of, a.sessions)
    inp = RP.prepare(panel, kernels.assumed_reference(panel), U.restrict_from_db(con, panel.sessions, unknown="allow"))
    fut = OI.load(con, panel)
    dl = DL.measure(panel, deal_day=DL.deal_days(con, panel), short_sold=DL.short_sold(con, panel))
    x = B.prepare_extras(inp, oi=(fut, OI.measure(panel, fut)), delivery=dl)
    y = {h: outcomes(panel, h) for h in HORIZONS}
    rows = early_discovery(inp, draws=a.draws, y=y) + factorial(inp, x, draws=a.draws, y=y)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"discovery_{a.as_of.isoformat()}.json").write_text(json.dumps(rows, indent=2, default=str))
    for r in rows:
        print(json.dumps(r, default=str))


if __name__ == "__main__":
    main()
