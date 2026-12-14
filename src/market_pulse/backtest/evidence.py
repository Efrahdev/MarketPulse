"""Evidence ledger (tracker 26): judge a signal by what prices did next, with honest counts.

Built and tested on synthetic data only. No backtest has been run: real data waits for the data vendor
(tracker 28), and `Ledger.record` refuses any source but "synthetic" while `real_data_enabled` is false in
`config/evidence_ledger.json`.

What it measures

    outcome(t)  = excess log return of a stock from its entry after the signal to the close h sessions later,
                  against the equal-weight return of the F&O members at t (the same members, same window).
                  Entry is the next session's open by default (a signal seen at the close cannot buy that close).

Two kinds of hypothesis:
- rank:  a score for every stock every day. Statistic: the rank correlation (information coefficient, IC) of
         the score with the outcome, per date. Only every h-th date is used, because h-session windows that start
         on neighbouring dates share h - 1 days and are not separate evidence.
- event: a yes/no flag per stock per day (for example "unusual OI add"). A stock's flag within h sessions of
         its previous counted flag is the same trade, so it is dropped. Flags whose windows overlap in time
         (one market move) form one cluster; each cluster counts once.

Every result carries: the number of cases and of independent cases, the estimate, a 90% interval, a
permutation p-value (scores shuffled across stocks within each date, or events moved to random stocks of
the same date), the first-half and second-half estimates, and a grade:

    too few cases   fewer than `min_independent` independent cases (30): nothing to say yet
    no evidence     the interval covers zero, or p is above alpha / trials
    evidence for    the right sign and p below alpha / trials
    evidence against the wrong sign and p below alpha / trials

`trials` is every test the ledger has recorded on the same data source plus this one (Bonferroni), so trying
many ideas raises the bar for each: the ledger remembers the failed attempts too.

Returns are gross. Costs belong to `backtest/costs.py`; a test may pass `cost_pct` (a round trip, in percent
of the trade) to also report the mean excess after costs.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path

import numpy as np

from market_pulse import stats

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "config" / "evidence_ledger.json"
LEDGER = ROOT / "data" / "research" / "evidence_ledger.duckdb"

GRADES = ("too few cases", "no evidence", "evidence for", "evidence against")


def settings(path: Path = CONFIG) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Hypothesis:
    """A pre-registered idea: written down before it is tested, never edited after (a new idea gets a new name)."""
    name: str
    kind: str                       # "rank" or "event"
    horizons: tuple[int, ...]
    side: int = 1                   # +1: high score / flag should beat the market; -1: should lag it
    rationale: str = ""
    data: str = ""

    def __post_init__(self):
        if self.kind not in ("rank", "event"):
            raise ValueError("kind must be 'rank' or 'event'")
        if self.side not in (1, -1):
            raise ValueError("side must be +1 or -1")
        if not self.horizons or any(int(h) < 1 for h in self.horizons):
            raise ValueError("horizons must be whole sessions, at least 1")

    def fingerprint(self) -> str:
        body = json.dumps({"name": self.name, "kind": self.kind, "horizons": list(self.horizons),
                           "side": self.side, "rationale": self.rationale, "data": self.data}, sort_keys=True)
        return hashlib.sha256(body.encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------------------------------------------
# outcomes

def forward_excess(close, members, h: int, open_=None):
    """[T, N] excess log return from entry to close[t + h] against the equal-weight return of the stocks that
    were members at t and have both prices. Entry is open[t + 1] when `open_` is given (h >= 1), else close[t].
    NaN where the window runs past the data or a price is missing (counted as lost, never filled)."""
    close = np.asarray(close, dtype=float)
    members = np.asarray(members, dtype=bool)
    T, N = close.shape
    out = np.full((T, N), np.nan)
    if T <= h:
        return out
    exit_ = close[h:]
    entry = close[:T - h] if open_ is None else np.asarray(open_, dtype=float)[1:T - h + 1]
    with np.errstate(invalid="ignore", divide="ignore"):
        simple = exit_ / entry - 1.0
    simple = np.where(members[:T - h] & np.isfinite(simple), simple, np.nan)
    counted = np.sum(~np.isnan(simple), axis=1)
    bench = np.where(counted > 0, np.nansum(simple, axis=1) / np.maximum(counted, 1), np.nan)
    with np.errstate(invalid="ignore"):
        out[:T - h] = np.log1p(simple) - np.log1p(bench)[:, None]
    return out


# ---------------------------------------------------------------------------------------------------------------
# rank hypotheses

def independent_dates(score, fwd, h: int, min_pairs: int = 10):
    """Every h-th date, from the first date with at least `min_pairs` scored outcomes."""
    valid = [t for t in range(score.shape[0])
             if np.sum(~np.isnan(score[t]) & ~np.isnan(fwd[t])) >= min_pairs]
    if not valid:
        return []
    out, nxt = [], valid[0]
    for t in valid:
        if t >= nxt:
            out.append(t)
            nxt = t + h
    return out


def _z(x):
    sd = x.std()
    return (x - x.mean()) / sd if sd > 0 else None


def rank_test(score, fwd, h: int, *, side: int = 1, quantile: float = 1 / 3, cfg: dict | None = None) -> dict:
    cfg = cfg or settings()
    score, fwd = np.asarray(score, dtype=float) * side, np.asarray(fwd, dtype=float)
    rng = np.random.default_rng(cfg["seed"])
    P = cfg["permutations"]
    ics, spreads, perm, cases = [], [], np.zeros(P), 0
    for t in independent_dates(score, fwd, h, cfg["min_pairs_per_date"]):
        m = ~np.isnan(score[t]) & ~np.isnan(fwd[t])
        x, y = score[t][m], fwd[t][m]
        za, zb = _z(stats.rank(x)), _z(stats.rank(y))
        if za is None or zb is None:
            continue
        ics.append(float(np.mean(za * zb)))                       # Spearman = Pearson on ranks
        perm += (za[rng.random((P, za.size)).argsort(axis=1)] * zb).mean(axis=1)
        cases += int(m.sum())
        lo, hi = np.quantile(x, [quantile, 1 - quantile])
        top, bottom = np.expm1(y[x >= hi]), np.expm1(y[x <= lo])
        if top.size and bottom.size:
            spreads.append(float(top.mean() - bottom.mean()))
    if not ics:
        return {"kind": "rank", "horizon": h, "cases": 0, "independent": 0, "estimate": None}
    ics = np.array(ics)
    perm /= ics.size
    est = float(ics.mean())
    half = ics.size // 2
    return {"kind": "rank", "horizon": h, "statistic": "mean information coefficient",
            "cases": cases, "independent": int(ics.size), "estimate": est,
            "interval": stats.bootstrap_mean_ci(ics, cfg["level"], cfg["bootstrap"], cfg["seed"]),
            **_p_values(est, perm),
            "first_half": float(ics[:half].mean()) if half else None,
            "second_half": float(ics[half:].mean()) if half else None,
            "top_minus_bottom_pct": float(100 * np.mean(spreads)) if spreads else None}


# ---------------------------------------------------------------------------------------------------------------
# event hypotheses

def deoverlap(events, h: int):
    """(t, i) of each counted event: a stock's flag within h sessions of its previous counted flag is dropped."""
    events = np.asarray(events, dtype=bool)
    kept, last = [], {}
    for t, i in zip(*np.nonzero(events)):
        if i in last and t - last[i] < h:
            continue
        kept.append((int(t), int(i)))
        last[i] = t
    kept.sort()
    return kept


def clusters(dates, h: int) -> list[int]:
    """Cluster number of each (sorted) event date: a new cluster starts h sessions after the last one began."""
    out, start, n = [], None, -1
    for t in dates:
        if start is None or t - start >= h:
            start, n = t, n + 1
        out.append(n)
    return out


def event_test(events, fwd, h: int, *, side: int = 1, members=None, break_even: float = 0.5,
               cost_pct: float | None = None, cfg: dict | None = None) -> dict:
    cfg = cfg or settings()
    fwd = np.asarray(fwd, dtype=float)
    cases = [(t, i) for t, i in deoverlap(events, h) if not np.isnan(fwd[t, i])]
    lost = len(deoverlap(events, h)) - len(cases)
    if not cases:
        return {"kind": "event", "horizon": h, "cases": 0, "independent": 0, "lost": lost, "estimate": None}
    x = np.array([side * fwd[t, i] for t, i in cases])
    cl = np.array(clusters([t for t, _ in cases], h))
    k = int(cl.max()) + 1
    mean_by = np.array([x[cl == c].mean() for c in range(k)])
    hit_by = np.array([np.mean(x[cl == c] > 0) for c in range(k)])
    est = float(np.expm1(mean_by.mean()))
    hits = float(hit_by.sum())
    # permutation: each case's outcome replaced by a random member's outcome on the same date, same clusters
    rng = np.random.default_rng(cfg["seed"])
    pool = ~np.isnan(fwd) if members is None else (np.asarray(members, dtype=bool) & ~np.isnan(fwd))
    rows = [np.flatnonzero(pool[t]) for t, _ in cases]
    sizes = np.array([r.size for r in rows])
    padded = np.zeros((len(rows), sizes.max()), dtype=int)
    for c, r in enumerate(rows):
        padded[c, :r.size] = r
    t_idx = np.array([t for t, _ in cases])
    pick = rng.integers(0, sizes, size=(cfg["permutations"], len(cases)))
    y = side * fwd[t_idx[None, :], padded[np.arange(len(cases))[None, :], pick]]
    onehot = np.zeros((len(cases), k))
    onehot[np.arange(len(cases)), cl] = 1.0
    perm = ((y @ onehot) / onehot.sum(axis=0)).mean(axis=1)
    half = k // 2
    out = {"kind": "event", "horizon": h, "statistic": "mean excess return per independent case",
           "cases": len(cases), "independent": k, "lost": lost, "estimate": est,
           "interval": _expm1(stats.bootstrap_mean_ci(mean_by, cfg["level"], cfg["bootstrap"], cfg["seed"])),
           **_p_values(float(mean_by.mean()), perm),
           "hit_rate": hits / k, "hit_interval": stats.jeffreys_interval(hits, k, cfg["level"]),
           "break_even": break_even,
           "first_half": float(np.expm1(mean_by[:half].mean())) if half else None,
           "second_half": float(np.expm1(mean_by[half:].mean())) if half else None}
    if cost_pct is not None:
        out["estimate_after_costs"] = est - cost_pct / 100.0
    return out


def _p_values(est: float, perm: np.ndarray) -> dict:
    """Two-sided p-values against the permutation null. `p_permutation` counts draws at least as extreme (it
    cannot go below 1 / (draws + 1)); `p_value` uses the normal shape of that null (a mean over many dates or
    clusters), so it can still separate results when many trials push the bar below the count's floor."""
    sd = float(perm.std(ddof=1)) if perm.size > 1 else 0.0
    z = (est - float(perm.mean())) / sd if sd > 0 else (math.inf if est != perm.mean() else 0.0)
    return {"p_value": float(math.erfc(abs(z) / math.sqrt(2.0))),
            "p_permutation": float((1 + np.sum(np.abs(perm - perm.mean()) >= abs(est - perm.mean()))) / (1 + perm.size)),
            "z_vs_null": None if math.isinf(z) else float(z)}


def _expm1(ci):
    return None if ci is None else (float(np.expm1(ci[0])), float(np.expm1(ci[1])))


# ---------------------------------------------------------------------------------------------------------------
# grading

def grade(result: dict, trials: int, cfg: dict | None = None) -> str:
    cfg = cfg or settings()
    if result.get("independent", 0) < cfg["min_independent"] or result.get("estimate") is None:
        return "too few cases"
    ci, p = result.get("interval"), result.get("p_value")
    covers_zero = ci is None or ci[0] <= 0 <= ci[1]
    if covers_zero or p is None or p > cfg["alpha"] / max(1, trials):
        return "no evidence"
    return "evidence for" if result["estimate"] > 0 else "evidence against"


# ---------------------------------------------------------------------------------------------------------------
# the ledger: insert-only, its own file, never the live database

class RealDataRefused(RuntimeError):
    pass


SCHEMA = """
CREATE SCHEMA IF NOT EXISTS evidence;
CREATE TABLE IF NOT EXISTS evidence.hypothesis (
    name VARCHAR PRIMARY KEY, fingerprint VARCHAR NOT NULL, registered_at TIMESTAMP NOT NULL, body JSON NOT NULL);
CREATE TABLE IF NOT EXISTS evidence.test (
    test_id INTEGER PRIMARY KEY, name VARCHAR NOT NULL, horizon INTEGER NOT NULL, tested_at TIMESTAMP NOT NULL,
    data_source VARCHAR NOT NULL, data_first DATE, data_last DATE, code_version VARCHAR,
    cases INTEGER, independent INTEGER, estimate DOUBLE, p_value DOUBLE, trials INTEGER NOT NULL,
    grade VARCHAR NOT NULL, result JSON NOT NULL);
"""


@dataclass
class Ledger:
    path: Path = LEDGER
    cfg: dict = field(default_factory=settings)

    def connect(self):
        import duckdb
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        conn = duckdb.connect(str(self.path))
        conn.execute(SCHEMA)
        return conn

    def register(self, hyp: Hypothesis, now: datetime) -> str:
        """Write the hypothesis down once. Re-registering the same name with a changed definition is refused."""
        conn = self.connect()
        try:
            row = conn.execute("SELECT fingerprint FROM evidence.hypothesis WHERE name = ?", [hyp.name]).fetchone()
            fp = hyp.fingerprint()
            if row is None:
                conn.execute("INSERT INTO evidence.hypothesis VALUES (?, ?, ?, ?)",
                             [hyp.name, fp, now, json.dumps(asdict(hyp))])
            elif row[0] != fp:
                raise ValueError(f"{hyp.name} was registered with a different definition; give the new idea a new name")
            return fp
        finally:
            conn.close()

    def trials(self, data_source: str) -> int:
        """Tests already recorded on this data source (synthetic runs never raise the bar for real data)."""
        conn = self.connect()
        try:
            return conn.execute("SELECT count(*) FROM evidence.test WHERE data_source = ?", [data_source]).fetchone()[0]
        finally:
            conn.close()

    def record(self, hyp: Hypothesis, result: dict, *, data_source: str, now: datetime,
               first: date | None = None, last: date | None = None, code_version: str | None = None) -> dict:
        if data_source != "synthetic" and not self.cfg.get("real_data_enabled"):
            raise RealDataRefused("Backtests on real data wait for the data vendor (tracker 28); "
                                  "only synthetic data may be recorded.")
        conn = self.connect()
        try:
            reg = conn.execute("SELECT 1 FROM evidence.hypothesis WHERE name = ?", [hyp.name]).fetchone()
            if reg is None:
                raise ValueError(f"register {hyp.name} before testing it")
            n = conn.execute("SELECT coalesce(max(test_id), 0) FROM evidence.test").fetchone()[0]
            trials = conn.execute("SELECT count(*) FROM evidence.test WHERE data_source = ?",
                                  [data_source]).fetchone()[0] + 1
            g = grade(result, trials, self.cfg)
            body = {**result, "grade": g, "trials": trials}
            conn.execute("INSERT INTO evidence.test VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         [n + 1, hyp.name, int(result["horizon"]), now, data_source, first, last, code_version,
                          result.get("cases"), result.get("independent"), result.get("estimate"),
                          result.get("p_value"), trials, g, json.dumps(body, default=_jsonable)])
            return body
        finally:
            conn.close()

    def rows(self) -> list[dict]:
        conn = self.connect()
        try:
            cur = conn.execute("SELECT test_id, name, horizon, data_source, cases, independent, estimate, "
                               "p_value, trials, grade FROM evidence.test ORDER BY test_id")
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]
        finally:
            conn.close()


def _jsonable(x):
    if isinstance(x, (np.floating, np.integer)):
        return x.item()
    if isinstance(x, (date, datetime)):
        return x.isoformat()
    if isinstance(x, float) and math.isnan(x):
        return None
    raise TypeError(type(x))


def test(hyp: Hypothesis, *, close, members, open_=None, score=None, events=None, cost_pct=None,
         cfg: dict | None = None) -> list[dict]:
    """Run one hypothesis at each of its horizons (nothing recorded: pass each result to Ledger.record)."""
    cfg = cfg or settings()
    out = []
    for h in hyp.horizons:
        fwd = forward_excess(close, members, h, open_)
        if hyp.kind == "rank":
            s = np.where(np.asarray(members, dtype=bool), np.asarray(score, dtype=float), np.nan)
            out.append(rank_test(s, fwd, h, side=hyp.side, cfg=cfg))
        else:
            e = np.asarray(events, dtype=bool) & np.asarray(members, dtype=bool)
            out.append(event_test(e, fwd, h, side=hyp.side, members=members, cost_pct=cost_pct, cfg=cfg))
    return out
