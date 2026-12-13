"""Challenger and control books C1 to C10 (rulebook section 2, build plan step 23). Paper only, never traded.

Every book is the live portfolio engine (`live.portfolio.Engine`) with the same R1 and R4-R9 rules, charges,
slippage, locked-open no-fills and corporate-action handling, run on the same evenings and opens as the live
book. Only what the table changes differs:

  C1  Uncapped           the stress-regime cap and the R9 drawdown ladder are off (R6 crash and volatility caps
                         stay; they are not drawdown caps)
  C2  Controls           two books, each 3 random stocks per sleeve from a pool, fixed seed: "neither" (L and R
                         both known, neither positive) and "leaders without resilience" (L+ R-). A pick stays
                         while it is in its pool and under the 20-session limit; its random order is drawn per
                         evening from numpy's generator seeded by (seed, row), over the pool sorted by id
  C3  Equal weight       the R2 universe, equal weight, rebalanced daily, no costs (benchmark, from replay)
  C4  Hedged             live daily return minus book stress beta x exposure x the Nifty 50 return, less 0.07%
                         of the hedge per monthly roll (assumed); beta and exposure from the previous close
  C5  Delivery-ranked    R+ ranked by the delivery-only participation score
  C6  OI-ranked          R+ F&O stocks ranked by the OI-only participation score
  C7  Sector rotation    live order, only R+ stocks in Leading or Improving sectors with breadth >= 50%
  C8  Absorption         R+ stocks with CR below the day's universe median, ranked by ED20; with no
                         point-in-time free float, ED20 is unknown and C8 holds cash, its start logged as not yet
  C9  OI persistence     R+ F&O stocks with series-matched OI change above 0, ranked by the positioning count N20
  C10 Breakout entry     the live book's buys, each bought only after a close above its frozen prior-5-session
                         high (the high of the signal evening and the 4 before, split-free), within 5 sessions;
                         held stocks are reviewed against the live ranking, as in the live book

A score that is unknown leaves the stock off that book's list (unknown is not a rank). Ties keep the live rank.
"""
from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass, field

import numpy as np

from .. import replay as RP
from ..lenses import participation as PT, sectors as SC, structure as ST
from ..lenses.delivery import log_factor
from ..live import exposure as X, lanes as LN, portfolio as P

SEED = 20261212
BREAKOUT_LOOKBACK, BREAKOUT_WAIT = 5, 5
HEDGE_ROLL_COST = 0.0007
SECTOR_BREADTH = 0.5
LATE_START = ("C8",)
BOOKS = (                                          # C3 and C4 are computed in report()
    "live", "C1", "C2_neither", "C2_leaders_without_resilience", "C5", "C6", "C7", "C8", "C9",
    "C10")


@dataclass
class Extras:
    """Lens inputs the challenger books rank on, [T, N], NaN unknown; all causal."""
    delivery_only: np.ndarray
    oi_only: np.ndarray
    cr: np.ndarray
    ed20: np.ndarray
    sm: np.ndarray
    n20: np.ndarray
    fno: np.ndarray            # bool
    sector_ok: np.ndarray      # bool: Leading or Improving with breadth >= 50%
    nifty50: np.ndarray | None  # [T] close
    notes: list = field(default_factory=list)
    absorption: object = None  # lenses.absorption.Absorption when delivery was passed (fix 2), else None
    delivery: object = None    # lenses.delivery.Delivery as passed (fix 3: signed sum, percentiles)
    cr_before: np.ndarray = None  # fix 4: CR on the session before the delivery window starts


def prepare_extras(inp: RP.Inputs, *, oi=None, delivery=None, index50="Nifty 50") -> Extras:
    """oi: lenses.oi.OI with its Futures (pass (Futures, OI)), delivery: lenses.delivery.Delivery."""
    p = inp.panel
    T, N = p.T, p.N
    notes = []
    fut, oim = oi if oi is not None else (None, None)
    part = PT.measure(p, None if fut is None else fut.oi, () if fut is None else fut.expiries,
                      eligible=inp.uni.covered)
    cr = ST.compression_ratio(ST.true_range(ST.basis_free(p)))
    if delivery is None:
        ed20 = np.full((T, N), np.nan)
        notes.append("C8: no delivery lens passed; ED20 unknown")
    else:
        ed20 = np.asarray(delivery.ed20, float)
        if not np.isfinite(ed20).any():
            notes.append("C8: ED20 unknown everywhere (no point-in-time free float); C8 not started")
    if oim is None:
        sm = n20 = np.full((T, N), np.nan)
        fno = np.zeros((T, N), bool)
        notes.append("C6, C9: no futures data passed")
    else:
        sm, n20 = np.asarray(oim.sm, float), np.asarray(oim.n20, float)
        fno = np.isfinite(np.asarray(fut.oi, float))
    sec = SC.measure(inp.run)
    ok = np.zeros((T, N), bool)
    for t in range(T):
        for j in range(N):
            g = sec.stock_sector[t, j]
            if g >= 0:
                q, b = sec.quadrant[t, g], sec.breadth[t, g]
                ok[t, j] = q in ("Leading", "Improving") and np.isfinite(b) and b >= SECTOR_BREADTH
    n50 = p.index_close.get(index50)
    if n50 is None:
        notes.append(f"C4: no {index50} series; hedged book unknown")
    ab = None
    if delivery is not None:
        from ..lenses import absorption as AB
        ab = AB.measure(p, delivery, np.asarray(inp.run.resilience["z"], float))
        notes.extend(f"absorption: {n}" for n in ab.d_notes)
    return Extras(part.delivery_only, part.oi_only, cr, ed20, sm, n20, fno, ok,
                  None if n50 is None else np.asarray(n50, float), notes, ab, delivery,
                  None if delivery is None else ST.compression_before(cr, delivery.surprise))


# ------------------------------------------------------------------------------------------- engines
class NoLadder(X.Ladder):
    """C1: the R9 ladder never caps or stops; drawdown is still measured."""

    def cap(self):
        return 1.0

    def step(self, row, equity, review_written=False):
        if equity > self.peak:
            self.peak = equity
        dd = 1 - equity / self.peak if self.peak > 0 else 0.0
        if dd >= X.FAIL_LINE:
            self.failed = True
        return dd


class EntryFilter(P.Engine):
    """C10: the live ranking and exits, but a new buy only for the stocks in `only` tonight."""
    only: set = frozenset()

    def _eligible_buy(self, c, snap, t, held_after):
        return c.security_id in self.only and super()._eligible_buy(c, snap, t, held_after)


@dataclass
class Book:
    name: str
    engine: P.Engine
    equity: list = field(default_factory=list)
    exposure: list = field(default_factory=list)
    picks: list = field(default_factory=list)          # (row, id) of every buy order
    last_close: dict = field(default_factory=dict)
    halted_at: int | None = None
    started: object = None                             # session of the first buy order
    betas: list = field(default_factory=list)          # book stress beta at each close (C4 uses the live one)
    binding: list = field(default_factory=list)        # the cap that bound each evening


def _renumber(cands):
    return [dataclasses.replace(c, rank=k) for k, c in enumerate(cands, start=1)]


def _rerank(ranked, col, score, t, keep=None):
    """R+ candidates with a known score, best first, ties by live rank."""
    out = []
    for c in ranked:
        j = col[c.security_id]
        if keep is not None and not keep[t, j]:
            continue
        v = score[t, j]
        if np.isfinite(v):
            out.append((-v, c.rank, c))
    return _renumber([c for _, _, c in sorted(out, key=lambda x: (x[0], x[1]))])


def _pool_candidates(inp, t, pool_mask, held, seed, label):
    p = inp.panel
    ids = p.ids
    js = [j for j in np.flatnonzero(pool_mask[t])]
    js.sort(key=lambda j: ids[j])
    rng = np.random.default_rng([seed, t])
    order = [js[k] for k in rng.permutation(len(js))] if js else []
    held_js = [j for j in order if ids[j] in held]
    rest = [j for j in order if ids[j] not in held]
    out = []
    for k, j in enumerate(held_js + rest, start=1):
        out.append(LN.Candidate(k, ids[j], p.symbol[t, j], label, None, float("nan"),
                                float(inp.uni.median_traded_value[t, j]), 0))
    return out


class Runner:
    """Runs the books over rows start..end. `state` (from `Runner.state()` of an earlier run on the same panel rows)
    carries the books forward from the row after the saved one, with their stored history, never recomputing it
    (review 3, point 4): the nightly paper log keeps the forward books in rb.paper_challenger_ledger. `authorised`
    as in replay.walk: only those evenings' orders are executed, so every book works under the live book's
    operational constraints."""

    def __init__(self, inp: RP.Inputs, extras: Extras, start_capital=1_000_000.0, start=None, end=None, *,
                 seed=SEED, books=BOOKS, review_after=10, state=None, authorised=None):
        self.inp, self.x, self.seed, self.review_after = inp, extras, seed, review_after
        p = inp.panel
        self.start = RP.first_row(inp) if start is None else start
        self.end = p.T - 1 if end is None else end
        self.capital = start_capital
        self.col = {i: j for j, i in enumerate(p.ids)}
        self.authorised = authorised
        self.unauthorised = []
        self.resumed = state is not None
        if state is not None:
            if int(state["start"]) != self.start:
                raise ValueError(f"the saved books start at row {state['start']}, not {self.start}")
            self.books, self.signals = state["books"], state["signals"]
            self.c10_skipped = state["c10_skipped"]
            self.first = int(state["row"]) + 1
        else:
            self.books, self.signals, self.c10_skipped, self.first = {}, {}, 0, self.start
            for name in books:
                eng = (EntryFilter if name == "C10" else P.Engine)(start_capital, start_row=self.start)
                if name == "C1":
                    eng.ladder = NoLadder()
                self.books[name] = Book(name, eng)
        cat = LN.category(inp.lead.state, inp.res.state)
        self.pool = {"C2_neither": (cat == "neither") & inp.uni.member,
                     "C2_leaders_without_resilience": (cat == "l_only") & inp.uni.member}
        L = log_factor(p.factor)                           # C10 signals: id -> (signal row, frozen level, candidate)
        self.high_bf = p.raw["high"] * np.exp(-L)
        self.close_bf = p.raw["close"] * np.exp(-L)

    def state(self) -> dict:
        """What Runner(state=) needs to carry every book forward from the run's last row."""
        return {"books": self.books, "signals": self.signals, "c10_skipped": self.c10_skipped, "row": self.end,
                "start": self.start}

    # one evening of one book, mirroring replay.walk
    def _evening(self, book: Book, t, ranked, live_sheet):
        inp, p, eng = self.inp, self.inp.panel, book.engine
        if (t > self.first or self.resumed) and eng.pending is not None:
            want = {o.security_id for o in eng.pending.orders} | set(eng.positions)
            eng.open_session(t, p.sessions[t], RP.open_prices(inp, t, [i for i in want if i in self.col]),
                             factors={i: float(p.factor[t, self.col[i]]) for i in eng.positions})
        if eng.ladder.level == 3 and eng.ladder.review_needed:
            book.halted_at = t if book.halted_at is None else book.halted_at
            review = t - book.halted_at >= self.review_after
        else:
            book.halted_at, review = None, False
        cands, extra, r_pos = self._candidates(book, t, ranked, live_sheet)
        snap = RP.snapshot(inp, t, held=tuple(eng.positions), last_close=book.last_close, review_written=review,
                           extra=extra, ranked=ranked)
        changes = {"ranked": cands}
        if r_pos is not None:
            changes["r_positive"] = r_pos
        if book.name == "C1":
            changes["stress_state"] = "calm"
        snap = dataclasses.replace(snap, **changes)
        allowed_here = self.authorised is None or t in self.authorised
        if not allowed_here:
            kept_retry, kept_wait = list(eng.retry), dict(eng.wait_until)
        sheet = eng.evening(snap)
        if not allowed_here:                     # no frozen decision this evening: nothing executes (replay.walk)
            eng.pending = None
            eng.retry, eng.wait_until = kept_retry, kept_wait
        for i in eng.positions:
            c = p.raw["close"][t, self.col[i]]
            if math.isfinite(c):
                book.last_close[i] = float(c)
        for o in (sheet.orders if allowed_here else ()):
            if o.side == "buy":
                book.picks.append((t, o.security_id))
                if book.started is None:
                    book.started = p.sessions[t]
        marks = {**book.last_close, **{k: v for k, v in snap.close.items() if math.isfinite(v)}}
        value = eng.value(marks)
        vals = [pos.shares * marks.get(i, pos.buy_price) for i, pos in eng.positions.items()]
        beta = X.book_beta(vals, [snap.beta.get(i, float("nan")) for i in eng.positions]) if vals else 0.0
        book.betas.append(float("nan") if beta is None else beta)
        book.binding.append(sheet.allowed.binding)
        book.equity.append(sheet.equity)
        book.exposure.append(value / sheet.equity if sheet.equity > 0 else 0.0)
        return sheet

    def _candidates(self, book, t, ranked, live_sheet):
        x, col, name = self.x, self.col, book.name
        if name in ("live", "C1"):
            return ranked, (), None
        if name == "C5":
            return _rerank(ranked, col, x.delivery_only, t), (), None
        if name == "C6":
            return _rerank(ranked, col, x.oi_only, t, keep=x.fno), (), None
        if name == "C7":
            return _renumber([c for c in ranked if x.sector_ok[t, col[c.security_id]]]), (), None
        if name == "C8":
            uni = self.inp.uni.member[t] & np.isfinite(x.cr[t])
            if not uni.any():
                return [], (), None
            med = np.median(x.cr[t][uni])
            low = np.zeros_like(x.cr, dtype=bool)
            with np.errstate(invalid="ignore"):
                low[t] = x.cr[t] < med
            return _rerank(ranked, col, x.ed20, t, keep=low), (), None
        if name == "C9":
            with np.errstate(invalid="ignore"):
                keep = x.fno & (x.sm > 0)
            return _rerank(ranked, col, x.n20, t, keep=keep), (), None
        if name.startswith("C2_"):
            pool = self.pool[name]
            held = set(book.engine.positions)
            cands = _pool_candidates(self.inp, t, pool, held, self.seed, name)
            ids = {c.security_id for c in cands}
            return cands, tuple(ids), ids
        if name == "C10":
            book.engine.only = {c.security_id for c in self._breakouts(t, ranked)}
            return ranked, (), None
        raise ValueError(name)

    def _breakouts(self, t, ranked):
        rank = {c.security_id: c for c in ranked}
        fired = []
        for i, (row, level, cand) in list(self.signals.items()):
            j = self.col[i]
            if t - row > BREAKOUT_WAIT:
                del self.signals[i]
                self.c10_skipped += 1
                continue
            if t > row and np.isfinite(self.close_bf[t, j]) and self.close_bf[t, j] > level:
                fired.append((cand.rank, rank.get(i, cand)))
                del self.signals[i]
        return _renumber([c for _, c in sorted(fired, key=lambda x: x[0])])

    def _note_live_buys(self, t, sheet, ranked):
        rank = {c.security_id: c for c in ranked}
        for o in sheet.orders:
            if o.side != "buy" or o.security_id in self.signals:
                continue
            j = self.col[o.security_id]
            w = self.high_bf[max(0, t - BREAKOUT_LOOKBACK + 1):t + 1, j]
            if w.size == BREAKOUT_LOOKBACK and np.isfinite(w).all():
                self.signals[o.security_id] = (t, float(w.max()), rank[o.security_id])

    def run(self) -> dict:
        inp, p = self.inp, self.inp.panel
        live_book = self.books.get("live")
        for t in range(self.first, self.end + 1):
            ranked = LN.ranked(inp.lanes, inp.res, t, p.ids, p.symbol, inp.uni.median_traded_value)
            live_sheet = None
            if self.authorised is not None and t not in self.authorised:
                self.unauthorised.append(t)
            if live_book is not None:
                live_sheet = self._evening(live_book, t, ranked, None)
                if self.authorised is None or t in self.authorised:
                    self._note_live_buys(t, live_sheet, ranked)
            for name, book in self.books.items():
                if name != "live":
                    self._evening(book, t, ranked, live_sheet)
        return self.report()

    # ------------------------------------------------------------------------------------- results
    def hedged(self):
        """C4 from the live book: daily r - beta x exposure x r_nifty50, less roll cost each new month."""
        live = self.books.get("live")
        n50 = self.x.nifty50
        if live is None or n50 is None:
            return None
        p = self.inp.panel
        eq = np.asarray(live.equity, float)
        curve = [1.0]
        for k in range(1, len(eq)):
            t = self.start + k
            r = eq[k] / eq[k - 1] - 1
            a, b = n50[t - 1], n50[t]
            m = b / a - 1 if np.isfinite(a) and np.isfinite(b) and a > 0 else np.nan
            hedge = live.betas[k - 1] * live.exposure[k - 1] if live.exposure[k - 1] > 0 else 0.0
            if not np.isfinite(m) or not np.isfinite(hedge):
                curve.append(np.nan)
                continue
            roll = HEDGE_ROLL_COST * hedge if p.sessions[t].month != p.sessions[t - 1].month else 0.0
            curve.append(curve[-1] * (1 + r - hedge * m - roll))
        return np.array(curve) * self.capital

    def curves(self) -> dict:
        """Equity curves on the run's sessions: every engine book, C4 (when known) and the C3 benchmark."""
        out = {name: np.asarray(b.equity, float) for name, b in self.books.items()}
        h = self.hedged() if "live" in self.books else None
        if h is not None:
            out["C4"] = h
        out["C3"] = RP.benchmarks(self.inp, self.start, self.end)["universe_equal_weight"] * self.capital
        return out

    def exposures(self) -> dict:
        """Share in stocks at each close for every engine book (C4 follows the live book's)."""
        out = {name: np.asarray(b.exposure, float) for name, b in self.books.items()}
        if "live" in out:
            out["C4"] = out["live"]
        return out

    def started(self) -> dict:
        """Books that wait for an input before they can start (C8 waits for ED20): first buy date, or None while
        not started. Every other book is judged from the run's first session."""
        return {name: self.books[name].started for name in LATE_START if name in self.books}

    def report(self) -> dict:
        p = self.inp.panel
        sessions = list(p.sessions[self.start:self.end + 1])
        out = {"sessions": sessions, "books": {}, "seed": self.seed, "notes": list(self.x.notes)}
        for name, b in self.books.items():
            out["books"][name] = summary(np.asarray(b.equity), sessions, self.capital, b)
        h = self.hedged() if "live" in self.books else None
        if h is not None:
            out["books"]["C4"] = summary(h, sessions, self.capital, None)
        bench = RP.benchmarks(self.inp, self.start, self.end)
        out["books"]["C3"] = summary(bench["universe_equal_weight"] * self.capital, sessions, self.capital, None,
                                     note="no costs; benchmark")
        if self.books.get("C8") is not None and self.books["C8"].started is None:
            out["notes"].append("C8 did not start: no ED20 in this window")
        out["c10_signals_expired"] = self.c10_skipped
        live = out["books"].get("live")
        for name, s in out["books"].items():
            if live and name != "live" and s.get("cagr") is not None and live.get("cagr") is not None:
                s["cagr_minus_live"] = s["cagr"] - live["cagr"]
                s["max_drawdown_minus_live"] = s["max_drawdown"] - live["max_drawdown"]
        return out


def summary(curve, sessions, capital, book, note=None) -> dict:
    """CAGR, maximum drawdown and final value of an equity curve; unknown once any value is unknown."""
    c = np.asarray(curve, float)
    if c.size < 2 or not np.isfinite(c).all():
        return {"cagr": None, "max_drawdown": None, "final": None, "note": note or "unknown (missing values)"}
    out = {"cagr": RP.cagr(c, sessions), "max_drawdown": RP.max_drawdown(c)[0], "final": float(c[-1]),
           "start_value": float(capital)}
    if book is not None:
        out["buys"] = len(book.picks)
        out["started"] = None if book.started is None else str(book.started)
        out["average_exposure"] = float(np.mean(book.exposure)) if book.exposure else None
    if note:
        out["note"] = note
    return out


def main(argv=None):
    """Run the live book and every challenger on Arhaan's research database (paper only)."""
    import argparse
    import datetime as dt
    import json
    from pathlib import Path

    import duckdb

    from .. import kernels, pit, universe as U
    from ..lenses import delivery as DL, oi as OI
    ap = argparse.ArgumentParser(description="Challenger and control books of rulebook v3.0 (paper only)")
    ap.add_argument("--db", default="data/research/rulebook.duckdb")
    ap.add_argument("--as-of", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--sessions", type=int, default=1500)
    ap.add_argument("--capital", type=float, default=1_000_000.0)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--out", default="runtime/rulebook/challengers")
    from .. import gap_study as GS
    GS.add_replay_gap_arguments(ap)
    a = ap.parse_args(argv)
    GS.clear_outputs(Path(a.out) / f"challengers_{a.as_of.isoformat()}.json")
    con = duckdb.connect(a.db, read_only=True)
    panel = pit.load(con, a.as_of, a.sessions)
    panel, actions, binding, qual = GS.replay_gap_binding(ap, a, con, panel,
                                                          Path(a.out) / f"challengers_{a.as_of.isoformat()}.json")
    inp = RP.prepare(panel, kernels.assumed_reference(panel), U.restrict_from_db(con, panel.sessions, unknown="allow"),
                     actions=actions, qualified=binding)
    fut = OI.load(con, panel)
    dl = DL.measure(panel, deal_day=DL.deal_days(con, panel), short_sold=DL.short_sold(con, panel))
    x = prepare_extras(inp, oi=(fut, OI.measure(panel, fut)), delivery=dl)
    runner = Runner(inp, x, a.capital, seed=a.seed)
    report = runner.run()
    from . import promotion as PR
    sessions = list(panel.sessions[runner.start:runner.end + 1])
    report["promotion"] = PR.to_json(PR.report(runner.curves(), sessions, runner.started(), seed=a.seed,
                                               exposure=runner.exposures()))
    report["status"] = "F20 gaps bound" if binding else "unqualified: legacy gap kernel"
    report["gap_input_consumed"] = inp.gap_source
    report["f20"] = qual
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"challengers_{a.as_of.isoformat()}.json").write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps({k: {m: v.get(m) for m in ("cagr", "max_drawdown")} for k, v in report["books"].items()},
                     indent=2, default=str))


if __name__ == "__main__":
    main()
