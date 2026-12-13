"""Walk-forward replay of rulebook v3.0: evidence, never proof.

Every evening t is decided from data known at t's close and filled at t+1's open, exactly as the live engine
will run it:

    kernels (audited Phase 1-4) -> L+ / R+ -> lanes A-C -> R3 ranked list
    R2 universe (fixed at each month's first session) -> buyable
    tide stress regime, R6 caps, R9 ladder, R5 size, R4 concentration -> portfolio.Engine.evening
    next open: corporate-action factors, then sells, then buys, with Zerodha charges and 0.05% slippage

All the kernels are computed once over the whole panel, which is only safe because each of them is causal
(every value at row t reads rows <= t). `prefix_panel` and the prefix test check that claim: the evening built
from a panel cut at t is identical to the evening built from the full panel.

What the replay cannot know is reported, never hidden (`Result.biases`):
  - survivorship: until dated membership and sector records exist, every row uses today's coverage and
    taxonomy ("assumed"), so stocks that left the index are missing and the result is flattered;
  - restriction lists (bands, ASM/GSM, results dates) not captured for a year are treated as clear
    (unknown="allow"); the share of buys that passed only that way is counted;
  - historical price bands are unknown, so a "locked" open is detected by the one-price-all-day proxy; every
    fill says whether its open was checked that way, and the fills the proxy let through are counted, since a
    stock that opened locked and traded later in the day passes the proxy (optimistic);
  - dividends are not credited (a small underestimate) and idle cash earns nothing (Q7);
  - a held stock with no trade is valued at its last close and cannot be sold until it trades again.
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field

import numpy as np

from . import kernels, universe as U
from .live import costs as C, exposure as X, lanes, leadership as L, portfolio as P, resilience as R, sizing as S
from .live import tide as T

GATE_CAGR, GATE_MAX_DD = 0.25, 0.10          # rulebook target: 25% CAGR, 10% maximum drawdown (pre-tax, Q6)
DATA_OK_SHARE = 0.5                          # an evening with under half the usual closes is "data missing"


# ---------------------------------------------------------------- inputs (computed once, causal by row)
@dataclass
class Inputs:
    panel: object
    ref: kernels.Reference
    run: kernels.KernelRun
    lead: L.Leadership
    res: R.Resilience
    lanes: lanes.Lanes
    uni: U.Universe
    tide: dict
    vol: np.ndarray            # [T, N] yearly volatility from the last 60 log returns
    gaps: np.ndarray           # [T, N] overnight gap open / previous close - 1
    restrict: object
    sector: np.ndarray         # [T, N] object
    industry: np.ndarray       # [T, N] object
    data_ok: np.ndarray        # [T] bool
    index_name: str
    bands: np.ndarray = None   # [T, N] price band % in force at each session's open, NaN unknown (review 3, point 7)
    gap_source: dict = None    # receipt of the gap input every consumer reads (f20.Binding.receipt, or legacy)


def _classification(ref, panel):
    names = kernels._row_symbols(panel)
    sec = np.full((panel.T, panel.N), None, dtype=object)
    ind = np.full((panel.T, panel.N), None, dtype=object)
    for t in range(panel.T):
        cls = ref.classification[t] or {}
        for j in range(panel.N):
            c = cls.get(names[t, j])
            if c is not None:
                sec[t, j], ind[t, j] = c.sector or None, c.industry or None
    return sec, ind


def _vols(panel):
    with np.errstate(invalid="ignore", divide="ignore"):
        lr = np.log1p(panel.ret)
    out = np.full(lr.shape, np.nan)
    for t in range(X.VOL_WINDOW, panel.T):
        spy = X.sessions_per_year(panel.sessions, t)
        w = lr[t - X.VOL_WINDOW + 1:t + 1]
        ok = np.isfinite(w).all(axis=0)
        if ok.any():
            out[t, ok] = np.std(w[:, ok], axis=0, ddof=1) * math.sqrt(spy)
    return out


def _data_ok(panel, covered):
    n = (np.isfinite(panel.raw["close"]) & covered).sum(axis=1).astype(float)
    ok = np.ones(panel.T, dtype=bool)
    for t in range(panel.T):
        base = n[max(0, t - 20):t]
        if base.size and n[t] < DATA_OK_SHARE * np.median(base):
            ok[t] = False
    return ok


def prepare(panel, ref=None, restrict=None, *, index_name=T.INDEX, settings=None, bands=None,
            actions=None, qualified=None) -> Inputs:
    """Run every causal piece once over the panel. `restrict(day, symbols) -> {symbol: events.Check}`;
    None means no restriction data at all, treated as clear and reported. `actions`: the audited corporate-action
    register, applied to returns and factors once (pit.apply_actions) and to the gap input (sizing.action_breaks);
    `Inputs.panel` is the panel with it applied.

    `qualified`: an f20.Binding. When given, its gaps are the only gap input: held sizing, entry limits and the
    challenger books read them through `snapshot`, and its axes must be this panel's, in order. Without it the
    legacy kernel (sizing.panel_gaps) is used and `Inputs.gap_source` labels it unqualified (the nightly paper run's
    default, unchanged)."""
    if actions is not None:
        from . import pit
        if panel.register is None:
            panel = pit.apply_actions(panel, actions)[0]
        elif panel.register != getattr(actions, "fingerprint", "unnamed"):
            raise ValueError("panel carries a different corporate-action register than `actions`")
    ref = ref or kernels.assumed_reference(panel)
    if restrict is None:
        restrict = _assume_clear
    run = kernels.run(panel, ref, settings)
    lead, res = L.measure(run), R.measure(run)
    lan = lanes.classify(lead, res)
    uni = U.build(panel, ref, restrict)
    close = panel.index_close.get(index_name)
    tide = T.stress_regime(close) if close is not None else dict(
        state=np.full(panel.T, "unknown", dtype=object), reason=np.full(panel.T, f"no {index_name} series"))
    if qualified is not None:
        if tuple(qualified.sessions) != tuple(panel.sessions) or tuple(qualified.ids) != tuple(panel.ids):
            raise ValueError("the qualified gap input's axes are not this panel's")
        if np.shape(qualified.gaps) != (panel.T, panel.N):
            raise ValueError("the qualified gap input is not sessions x securities")
        gaps, gap_source = qualified.gaps, dict(qualified.receipt)
    else:
        from . import f20
        gaps = S.panel_gaps(panel, actions)
        gap_source = f20.legacy_receipt(gaps, panel)
    sec, ind = _classification(ref, panel)
    if bands is not None and np.shape(bands) != (panel.T, panel.N):
        raise ValueError(f"bands must be [T, N] = {(panel.T, panel.N)}, not {np.shape(bands)}")
    return Inputs(panel, ref, run, lead, res, lan, uni, tide, _vols(panel), gaps, restrict, sec, ind,
                  _data_ok(panel, uni.covered), index_name, None if bands is None else np.asarray(bands, float),
                  gap_source)


def _assume_clear(day, symbols):
    from .events import Check
    return {s: Check("clear", ("assumed clear: no restriction data in this replay",)) for s in symbols}


# ---------------------------------------------------------------- one evening
def _week_end(sessions, t):
    """True when session t is the last session of its ISO week. The next session comes from the panel when the
    panel has it, else from the exchange calendar (calendar.next_open), never from the panel simply ending: the last
    row of a prefix is not a week end unless the calendar says so (review P1.6)."""
    if t + 1 < len(sessions):
        nxt = sessions[t + 1]
    else:
        from . import calendar as CAL
        nxt = CAL.next_open(sessions[t]).day
    return nxt.isocalendar()[:2] != sessions[t].isocalendar()[:2]


def snapshot(inp: Inputs, t: int, held=(), *, last_close=None, review_written=False, extra=(),
             ranked=None) -> P.Snapshot:
    """Everything the evening of row t reads, all known at t's close. `extra`: more ids to describe (challenger
    books whose candidates are not on the live ranked list); `ranked`: the live list when already built."""
    p, ids = inp.panel, inp.panel.ids
    col = {i: j for j, i in enumerate(ids)}
    if ranked is None:
        ranked = lanes.ranked(inp.lanes, inp.res, t, ids, p.symbol, inp.uni.median_traded_value)
    want = {c.security_id for c in ranked} | set(held) | set(extra)
    js = [col[i] for i in want if i in col]
    close = {}
    for j in js:
        c = p.raw["close"][t, j]
        if not math.isfinite(c) and last_close is not None and ids[j] in held:
            c = last_close.get(ids[j], float("nan"))         # no trade tonight: last known close
        close[ids[j]] = float(c)
    sym = {ids[j]: p.symbol[t, j] for j in js}
    restricted, results = {}, set()
    held_syms = {i: sym[i] for i in held if i in sym and sym[i]}
    if held_syms:
        checks = inp.restrict(p.sessions[t], list(held_syms.values()))
        for i, s in held_syms.items():
            ch = checks.get(s)
            if ch is None:
                continue
            if not ch.buyable:
                restricted[i] = tuple(ch.reasons)
            if any(r.startswith("results meeting") for r in ch.reasons):
                results.add(i)
    refresh = int(inp.uni.refresh_row[t])
    lo = max(0, refresh - S.GAP_WINDOW + 1)
    return P.Snapshot(
        row=t, day=p.sessions[t], ranked=ranked,
        r_positive={ids[j] for j in js if inp.res.state[t, j] == "positive"},
        buyable={ids[j]: bool(inp.uni.buyable[t, j]) for j in js},
        restricted=restricted, results_soon=results, close=close,
        factor={ids[j]: float(p.factor[t, j]) for j in js},
        beta={ids[j]: float(inp.res.beta_market[t, j]) for j in js},
        vol={ids[j]: float(inp.vol[t, j]) for j in js},
        gaps={ids[j]: inp.gaps[lo:refresh + 1, j] for j in js},
        mtv={ids[j]: float(inp.uni.median_traded_value[t, j]) for j in js},
        sector={ids[j]: inp.sector[t, j] for j in js}, industry={ids[j]: inp.industry[t, j] for j in js},
        stress_state=str(inp.tide["state"][t]), symbol=sym, week_end=_week_end(p.sessions, t),
        review_written=review_written, data_ok=bool(inp.data_ok[t]))


def open_bands(inp: Inputs, t: int, ids) -> dict:
    """id -> band % in force at row t's open, for the stocks whose band is known (review 3, point 7). A stock
    without one is checked by the one-price-all-day proxy, and its fill says so."""
    if inp.bands is None:
        return {}
    col = {i: j for j, i in enumerate(inp.panel.ids)}
    out = {}
    for i in ids:
        b = inp.bands[t, col[i]]
        if math.isfinite(b):
            out[i] = float(b)
    return out


def open_prices(inp: Inputs, t: int, ids):
    p, col = inp.panel, {i: j for j, i in enumerate(inp.panel.ids)}
    out = {}
    for i in ids:
        j = col[i]
        out[i] = tuple(float(p.raw[f][t, j]) for f in ("open", "high", "low", "prev_close"))
    return out


# ---------------------------------------------------------------- the walk
@dataclass
class Result:
    sessions: list
    equity: np.ndarray
    exposure: np.ndarray
    allowed: np.ndarray
    binding: list
    benchmark: dict                     # name -> equity curve on the same sessions (1 at start)
    fills: list
    realised: list
    sheets: list
    stats: dict = field(default_factory=dict)
    biases: dict = field(default_factory=dict)
    last_snapshot: object = None         # the final evening's Snapshot (the nightly run freezes it)
    engine: object = None                # the Engine after the final evening (holdings, cash, ladder)
    state: dict = None                   # what walk(state=) needs to carry this book forward
    unauthorised: list = field(default_factory=list)   # rows whose orders were dropped (no frozen decision)


def first_row(inp: Inputs) -> int:
    """The first evening with a ranked candidate (warm-up before that is not tradable)."""
    for t in range(inp.panel.T):
        if np.isin(inp.lanes.lane[t], ["A", "B", "C"]).any():
            return t
    return inp.panel.T - 1


def walk(inp: Inputs, start_capital=1_000_000.0, start=None, end=None, *, review_after=10,
         reviews=None, state=None, authorised=None) -> Result:
    """Run the live engine evening by evening. After an R9 halt the written review is assumed done
    `review_after` sessions later (live, Arhaan writes it; that delay is an assumption of the replay).
    `reviews`: the session dates on which a written review was actually recorded (the paper log). When given,
    no review is assumed: the halt lifts only once a review dated on or after the halt's first session exists.

    `state`: resume from a saved book (`Result.state` of an earlier walk on the same panel rows): the engine, the
    last closes and the halt row as they stood after the evening of `state["row"]`. The walk then starts at the next
    row by filling that evening's orders at its open, so the book is carried forward, never rebuilt (the nightly
    paper ledger, review P0.2).

    `authorised`: the rows whose order sheet may be executed at the next open (the nightly paper log passes the
    evenings that were frozen in time, review 3, points 1 and 3). None: every row (research replays). An evening
    outside it is still marked to market, but its orders are dropped before the next open and nothing it consumed
    (retried sells, waits) is lost; the row is listed in `Result.unauthorised`."""
    p = inp.panel
    end = p.T - 1 if end is None else end
    if state is not None:
        eng, last_close, halted_at = state["engine"], dict(state["last_close"]), state["halted_at"]
        start = int(state["row"]) + 1
        resumed = True
    else:
        start = first_row(inp) if start is None else start
        eng = P.Engine(start_capital, start_row=start)
        last_close, halted_at, resumed = {}, None, False
    col = {i: j for j, i in enumerate(p.ids)}
    eq, ex, al, bind, sheets = [], [], [], [], []
    unknown_allowed_buys = 0
    snap = None
    unauthorised = []
    for t in range(start, end + 1):
        if (t > start or resumed) and eng.pending is not None:
            want = [i for i in {o.security_id for o in eng.pending.orders} | set(eng.positions) if i in col]
            eng.open_session(t, p.sessions[t], open_prices(inp, t, want), bands=open_bands(inp, t, want),
                             factors={i: float(p.factor[t, col[i]]) for i in eng.positions})
        if eng.ladder.level == 3 and eng.ladder.review_needed:
            halted_at = t if halted_at is None else halted_at
            if reviews is None:
                review = t - halted_at >= review_after
            else:
                review = any(p.sessions[halted_at] <= d <= p.sessions[t] for d in reviews)
        else:
            halted_at, review = None, False
        snap = snapshot(inp, t, held=tuple(eng.positions), last_close=last_close, review_written=review)
        allowed_here = authorised is None or t in authorised
        if not allowed_here:
            kept_retry, kept_wait = list(eng.retry), dict(eng.wait_until)
        sheet = eng.evening(snap)
        if not allowed_here:                    # no frozen decision this evening: nothing executes tomorrow
            eng.pending = None
            eng.retry, eng.wait_until = kept_retry, kept_wait
            unauthorised.append(t)
        for i in eng.positions:
            c = p.raw["close"][t, col[i]]
            if math.isfinite(c):
                last_close[i] = float(c)
        for o in sheet.orders:
            if o.side == "buy" and inp.uni.unknown_allowed[t, col[o.security_id]]:
                unknown_allowed_buys += 1
        value = eng.value({**last_close, **{k: v for k, v in snap.close.items() if math.isfinite(v)}})
        eq.append(sheet.equity)
        ex.append(value / sheet.equity if sheet.equity > 0 else 0.0)
        al.append(sheet.allowed.exposure)
        bind.append(sheet.allowed.binding)
        sheets.append(sheet)
    sessions = list(p.sessions[start:end + 1])
    res = Result(sessions, np.array(eq), np.array(ex), np.array(al), bind, benchmarks(inp, start, end),
                 list(eng.fills), list(eng.realised), sheets)
    res.last_snapshot, res.engine = snap, eng
    res.unauthorised = unauthorised
    res.state = {"engine": eng, "last_close": dict(last_close), "halted_at": halted_at, "row": end}
    res.stats = statistics(res, start_capital, eng)
    res.biases = biases(inp, res, eng, start, end, unknown_allowed_buys)
    return res


# ---------------------------------------------------------------- benchmarks and statistics
def benchmarks(inp: Inputs, start, end) -> dict:
    """Equal-weight daily-rebalanced R2 universe (members, no costs) and the tide index, both from 1."""
    p = inp.panel
    out = {}
    daily = np.zeros(end - start + 1)
    for k in range(1, len(daily)):
        prev = inp.uni.member[start + k - 1]
        x = p.ret[start + k][prev]
        x = x[np.isfinite(x)]
        daily[k] = x.mean() if x.size else 0.0
    out["universe_equal_weight"] = np.cumprod(1 + daily)
    close = p.index_close.get(inp.index_name)
    if close is not None:
        c = np.asarray(close[start:end + 1], float)
        if np.isfinite(c[0]):
            out[inp.index_name] = c / c[0]
    return out


def max_drawdown(curve):
    c = np.asarray(curve, float)
    peak = np.maximum.accumulate(c)
    dd = 1 - c / peak
    k = int(np.argmax(dd)) if dd.size else 0
    return float(dd.max()) if dd.size else 0.0, k


def cagr(curve, sessions):
    days = (sessions[-1] - sessions[0]).days
    if days <= 0 or curve[0] <= 0:
        return float("nan")
    return float((curve[-1] / curve[0]) ** (365.25 / days) - 1)


def statistics(res: Result, start_capital, eng) -> dict:
    e = res.equity
    rets = e[1:] / e[:-1] - 1 if len(e) > 1 else np.array([])
    spy = len(res.sessions) / max((res.sessions[-1] - res.sessions[0]).days / 365.25, 1e-9)
    mdd, k = max_drawdown(e)
    fills = [f for f in res.fills if f.shares > 0]
    nofill = [f for f in res.fills if f.shares == 0]
    rounds = [x for _, x in res.realised]
    years = {}
    for d, v in zip(res.sessions, e):
        years.setdefault(d.year, [v, v])[1] = v
    yearly = {}
    prev = None
    for y in sorted(years):
        a, b = years[y]
        base = prev if prev is not None else a
        yearly[str(y)] = b / base - 1
        prev = b
    out = {
        "start": res.sessions[0].isoformat(), "end": res.sessions[-1].isoformat(), "sessions": len(e),
        "start_equity": float(e[0]) if len(e) else start_capital, "end_equity": float(e[-1]) if len(e) else 0.0,
        "cagr": cagr(e, res.sessions), "max_drawdown": mdd, "max_drawdown_on": res.sessions[k].isoformat(),
        "volatility": float(np.std(rets, ddof=1) * math.sqrt(spy)) if len(rets) > 2 else float("nan"),
        "sharpe_zero_rate": float(rets.mean() / rets.std(ddof=1) * math.sqrt(spy)) if len(rets) > 2
        and rets.std(ddof=1) > 0 else float("nan"),
        "average_exposure": float(np.mean(res.exposure)) if len(e) else 0.0,
        "average_allowed": float(np.mean(res.allowed)) if len(e) else 0.0,
        "binding_share": {b: res.binding.count(b) / len(res.binding) for b in sorted(set(res.binding))},
        "fills": len(fills), "no_fills": len(nofill), "no_fills_proxy": sum(1 for f in nofill if f.proxy),
        "fills_open_checked_by_proxy": sum(1 for f in fills if f.proxy),
        "charges": float(sum(f.charges for f in fills)),
        "traded_value": float(sum(f.value for f in fills)),
        "round_trips": len(rounds), "hit_rate": (sum(1 for x in rounds if x > 0) / len(rounds)) if rounds else
        float("nan"),
        "yearly_return": yearly,
        "ladder": [list(h) for h in eng.ladder.history], "failed_10pct": eng.ladder.failed,
        "post_tax": C.post_tax(res.realised),
    }
    out["turnover_per_year"] = out["traded_value"] / max(np.mean(e), 1e-9) / max(len(e) / spy, 1e-9)
    for name, curve in res.benchmark.items():
        out[f"benchmark:{name}"] = dict(cagr=cagr(curve, res.sessions), max_drawdown=max_drawdown(curve)[0])
    out["gates"] = dict(cagr_target=GATE_CAGR, max_drawdown_limit=GATE_MAX_DD,
                        cagr_met=bool(out["cagr"] >= GATE_CAGR), drawdown_met=bool(mdd <= GATE_MAX_DD),
                        note="a replay meeting the gates is evidence, not proof: forward paper trading decides")
    return out


def biases(inp: Inputs, res: Result, eng, start, end, unknown_allowed_buys) -> dict:
    buys = sum(1 for s in res.sheets for o in s.orders if o.side == "buy")
    prov = inp.ref.provenance[start:end + 1]
    stuck = [i for i in eng.positions
             if not math.isfinite(inp.panel.raw["close"][end, list(inp.panel.ids).index(i)])]
    return {
        "survivorship": {"rows_assumed": int((prov == "assumed").sum()), "rows": int(len(prov)),
                         "note": "today's coverage and taxonomy used for every assumed row; delisted and "
                                 "removed stocks are missing, so the result is flattered"},
        "restrictions_unknown_allowed_buys": unknown_allowed_buys, "buys": buys,
        "band_proxy_no_fills": sum(1 for f in res.fills if f.shares == 0 and f.proxy),
        "band_proxy_fills": {"fills": sum(1 for f in res.fills if f.shares > 0 and f.proxy),
                             "of": sum(1 for f in res.fills if f.shares > 0),
                             "band_known": sum(1 for f in res.fills if f.shares > 0 and f.open_check == "band"),
                             "bands_supplied": inp.bands is not None,
                             "note": "no band was known, so the open was checked by the one-price-all-day "
                                     "proxy: a stock that opened locked at its band and traded later in the day "
                                     "is counted as filled at the open, so these fills may be optimistic"},
        "restriction_inputs": _evidence_note(inp),
        "dividends": "not credited (small underestimate)",
        "idle_cash": "earns nothing until a fund is named (Q7)",
        "evenings_data_missing": int((~inp.data_ok[start:end + 1]).sum()),
        "tide_unknown_evenings": int(sum(1 for s in inp.tide["state"][start:end + 1] if s == "unknown")),
        "positions_without_a_last_trade": stuck,
        "review_assumption": "after an R9 halt the written review is assumed 10 sessions later",
    }


def _evidence_note(inp: Inputs) -> dict:
    """Review 3, point 6: how the band, list and event rows behind the restrictions were known."""
    ev = getattr(inp.restrict, "evidence", None)
    if inp.restrict is _assume_clear:
        return {"source": "none: every stock assumed clear"}
    if ev is None:
        return {"source": "supplied restrictions without receipt evidence"}
    from . import receipts
    return {**receipts.summarise(ev), "note": receipts.NOTE}


# ---------------------------------------------------------------- point-in-time check helper
def prefix_panel(panel, t: int):
    """The panel as it would have been loaded on the evening of row t (rows 0..t only)."""
    from . import pit
    cut = slice(0, t + 1)
    return pit.Panel(panel.sessions[t], tuple(panel.sessions[cut]), panel.ids,
                     {k: v[cut] for k, v in panel.raw.items()}, panel.series[cut], panel.symbol[cut],
                     panel.ret[cut], panel.ret_reason[cut], panel.factor[cut],
                     tuple(e for e in panel.events if e[1] <= panel.sessions[t]),
                     {k: np.asarray(v)[cut] for k, v in panel.index_close.items()},
                     {k: np.asarray(v)[cut] for k, v in panel.index_ret.items()}, panel.complete_history,
                     panel.notes, panel.register)


def prefix_reference(ref: kernels.Reference, t: int):
    return kernels.Reference(ref.tracked[:t + 1], ref.classification[:t + 1], ref.provenance[:t + 1])


# ---------------------------------------------------------------- command line (runs on Arhaan's PC)
def main(argv=None):
    import argparse
    import json
    from pathlib import Path

    import duckdb

    from . import pit
    ap = argparse.ArgumentParser(description="Walk-forward replay of rulebook v3.0 on the research database")
    ap.add_argument("--db", default="data/research/rulebook.duckdb")
    ap.add_argument("--as-of", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--sessions", type=int, default=1500, help="panel length, including warm-up")
    ap.add_argument("--capital", type=float, default=1_000_000.0)
    ap.add_argument("--out", default="runtime/rulebook/replay")
    from . import gap_study as GS
    GS.add_replay_gap_arguments(ap)
    a = ap.parse_args(argv)
    out = Path(a.out)
    GS.clear_outputs(out / f"replay_{a.as_of.isoformat()}.json", out / f"equity_{a.as_of.isoformat()}.csv")
    con = duckdb.connect(a.db, read_only=True)
    panel = pit.load(con, a.as_of, a.sessions)
    panel, actions, binding, qual = GS.replay_gap_binding(ap, a, con, panel,
                                                          out / f"replay_{a.as_of.isoformat()}.json")
    restrict = U.restrict_from_db(con, panel.sessions, unknown="allow")
    inp = prepare(panel, kernels.assumed_reference(panel), restrict, actions=actions, qualified=binding)
    res = walk(inp, a.capital)
    out.mkdir(parents=True, exist_ok=True)
    from . import evaluation
    report = dict(status="F20 gaps bound" if binding else "unqualified: legacy gap kernel",
                  gap_input_consumed=inp.gap_source, f20=qual,
                  stats=res.stats, evaluation=evaluation.evaluate(res, a.capital), biases=res.biases)
    (out / f"replay_{a.as_of.isoformat()}.json").write_text(json.dumps(report, indent=2, default=str))
    with (out / f"equity_{a.as_of.isoformat()}.csv").open("w") as fh:
        fh.write("session,equity,exposure,allowed,binding\n")
        for d, e, x, al, b in zip(res.sessions, res.equity, res.exposure, res.allowed, res.binding):
            fh.write(f"{d.isoformat()},{e:.2f},{x:.6f},{al:.6f},{b}\n")
    print(json.dumps(report["stats"]["gates"], indent=2))


if __name__ == "__main__":
    main()
