"""Promotion report for the challenger books (rulebook "Promotion rule", build plan 5.15, step 25). Paper only.

The rule, as written: after 6 months a challenger can replace a live rule only if
  1. its net return beat the live book by at least 3 percentage points,
  2. its worst fall was no more than 1 point deeper than the live book's, and
  3. it beat both control books (C2: random neither-positive stocks, random leaders without resilience);
then it has to pass the same three tests again over the next 6 months before real money follows it.

Net return is the simple return of the book's equity over the window (every book already pays charges,
slippage and no-fills); worst fall is the maximum drawdown inside the window, as a positive depth. A book that
started late (C8 waits for point-in-time free float) is judged from its start date, against the live book and
controls over the same dates. Windows are calendar months from the start: the first window runs to the last
session before start + 6 months, the second from there to the last session before start + 12 months.

Evidence beside the rule (the rule decides; these say how far to trust it):
  * P(gap > 0): a moving-block bootstrap of the daily log-return differences (challenger minus live) in blocks
    of 5 sessions (one weekly rebalance), 2000 draws, fixed seed; the share of draws whose summed difference
    is above zero.
  * Family-wise check: with ten related books one will usually look better by chance. White's reality check
    resamples every challenger's difference series with the same blocks and asks how often the best centred
    resampled gap reaches the best observed gap. A small value means the best book's lead is unlikely to be the
    luck of picking the best of ten.
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass

import numpy as np

from .matched import block_bootstrap

WINDOW_MONTHS = 6
MIN_GAP = 0.03
MAX_DEEPER = 0.01
BLOCK = 5
DRAWS = 2000
SEED = 20261212
CONTROLS = ("C2_neither", "C2_leaders_without_resilience")
NOT_CHALLENGERS = ("live", "C3") + CONTROLS


def add_months(d: dt.date, months: int) -> dt.date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    last = (dt.date(y + m // 12, m % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(y, m, min(d.day, last))


def window(sessions, a: int, months=WINDOW_MONTHS):
    """(a, b): b is the last session before sessions[a] + months; None when the data ends before that date."""
    end = add_months(sessions[a], months)
    if sessions[-1] < end:
        return None
    b = int(np.searchsorted(np.array(sessions, dtype=object), end, side="left")) - 1
    return (a, b) if b > a else None


def net_return(c, a, b) -> float:
    return float(c[b] / c[a] - 1)


def worst_fall(c, a, b) -> float:
    x = np.asarray(c[a:b + 1], float)
    return float((1 - x / np.maximum.accumulate(x)).max())


def log_diff(c, live, a, b) -> np.ndarray:
    return np.diff(np.log(np.asarray(c[a:b + 1], float))) - np.diff(np.log(np.asarray(live[a:b + 1], float)))


def p_gap_positive(c, live, a, b, draws=DRAWS, seed=SEED) -> float:
    d = log_diff(c, live, a, b)
    if d.size < 2:
        return float("nan")
    boot = block_bootstrap(d, BLOCK, draws, seed) * d.size
    return float((boot > 0).mean())


@dataclass
class Window:
    start: dt.date
    end: dt.date
    sessions: int
    net_return: float
    live_return: float
    gap: float
    worst_fall: float
    live_worst_fall: float
    deeper_by: float
    control_returns: dict
    beat_live: bool
    fall_ok: bool
    beat_controls: bool
    passed: bool
    p_gap_positive: float


def judge(curves, sessions, name, a, b, draws=DRAWS, seed=SEED) -> Window:
    c, live = np.asarray(curves[name], float), np.asarray(curves["live"], float)
    r, rl = net_return(c, a, b), net_return(live, a, b)
    f, fl = worst_fall(c, a, b), worst_fall(live, a, b)
    ctl = {k: net_return(np.asarray(curves[k], float), a, b) for k in CONTROLS if k in curves}
    beat_live = r - rl >= MIN_GAP - 1e-12
    fall_ok = f - fl <= MAX_DEEPER + 1e-12
    beat_controls = len(ctl) == len(CONTROLS) and all(r > v for v in ctl.values())
    return Window(sessions[a], sessions[b], b - a, r, rl, r - rl, f, fl, f - fl, ctl, beat_live, fall_ok,
                  beat_controls, beat_live and fall_ok and beat_controls, p_gap_positive(c, live, a, b, draws, seed))


def _finite(c, a, b) -> bool:
    x = np.asarray(c[a:b + 1], float)
    return bool(np.isfinite(x).all() and (x > 0).all())


NOT_STARTED = "not started"


NO_STOCK = "unknown (held no stock in the window: its inputs were unknown, so the window says nothing about its rule)"


def _held_stock(exposure, name, a, b) -> bool:
    """True when the book held stock on some close in [a, b], or when its exposure is not recorded."""
    x = None if exposure is None else exposure.get(name)
    if x is None:
        return True
    x = np.asarray(x, float)[a:b + 1]
    return bool(np.any(x > 0))


def verdict(curves, sessions, name, started=None, draws=DRAWS, seed=SEED, exposure=None) -> dict:
    """One challenger's status: promote, passed the first window and waiting, failed, not complete or unknown.
    `started`: None judges from the first session, NOT_STARTED for a book still waiting for its input.
    `exposure`: {book: share in stocks at each close}; a window in which the challenger held no stock at all is
    no evidence for or against its rule (a cash book "wins" any falling window), so it reads unknown."""
    if started == NOT_STARTED:
        return {"book": name, "status": "not started", "windows": []}
    a = 0 if started is None else int(np.searchsorted(np.array(sessions, dtype=object), started, side="left"))
    if a >= len(sessions) - 1:
        return {"book": name, "status": "not started", "windows": []}
    out = {"book": name, "judged_from": str(sessions[a]), "windows": []}
    for k in range(2):
        w = window(sessions, a)
        if w is None:
            out["status"] = "first window not complete" if k == 0 else "won the first window; second not complete"
            return out
        a0, b0 = w
        names = ["live", name, *CONTROLS]
        if not all(n in curves and _finite(curves[n], a0, b0) for n in names):
            out["status"] = "unknown (missing values or a missing control)"
            return out
        if not _held_stock(exposure, name, a0, b0):
            out["status"] = NO_STOCK
            return out
        j = judge(curves, sessions, name, a0, b0, draws, seed)
        out["windows"].append(j)
        if not j.passed:
            out["status"] = "failed the first window" if k == 0 else "won the first window; failed the second"
            return out
        a = b0
    out["status"] = "promote: won both windows"
    return out


def reality_check(curves, sessions, names, a, b, draws=DRAWS, seed=SEED) -> dict:
    """White's reality check over `names` on one common window: P(best centred resampled gap >= best gap)."""
    live = np.asarray(curves["live"], float)
    names = [n for n in names if _finite(curves[n], a, b)]
    if not names or not _finite(live, a, b) or b - a < 2:
        return {"books": names, "best": None, "p": float("nan")}
    d = np.vstack([log_diff(curves[n], live, a, b) for n in names])        # [K, n]
    n = d.shape[1]
    stat = d.sum(axis=1)
    rng = np.random.default_rng(seed)
    k = math.ceil(n / BLOCK)
    starts = rng.integers(0, n - BLOCK + 1, size=(draws, k)) if n >= BLOCK else rng.integers(0, n, (draws, n))
    width = BLOCK if n >= BLOCK else 1
    idx = (starts[:, :, None] + np.arange(width)[None, None, :]).reshape(draws, -1)[:, :n]
    boot = d[:, idx].sum(axis=2)                                           # [K, draws]
    centred = (boot - stat[:, None]).max(axis=0)
    best = int(np.argmax(stat))
    return {"books": names, "best": names[best], "best_log_gap": float(stat[best]),
            "p": float((centred >= stat[best]).mean())}


def report(curves: dict, sessions, started: dict | None = None, draws=DRAWS, seed=SEED, exposure=None) -> dict:
    """Verdicts for every challenger in `curves` (equity curves on `sessions`), plus the family-wise check on
    the first window for the books that ran from the start and held stock in it. `started`: {book: start date,
    or None while the book waits for its input} for books that start late; every other book is judged from the
    first session. `exposure`: {book: share in stocks at each close} (Runner.exposures())."""
    started = {k: (NOT_STARTED if v is None else v) for k, v in (started or {}).items()}
    names = [n for n in curves if n not in NOT_CHALLENGERS]
    rows = [verdict(curves, sessions, n, started.get(n), draws, seed, exposure) for n in names]
    w = window(sessions, 0)
    fam = None
    if w is not None and "live" in curves:
        family = [n for n in names if n not in started and _held_stock(exposure, n, *w)]
        fam = reality_check(curves, sessions, family, *w, draws=draws, seed=seed)
    notes = ["Backtested results are evidence, not proof; the rule needs two consecutive windows",
             "C3 is a no-cost benchmark and is not a challenger"]
    return {"rule": {"months": WINDOW_MONTHS, "min_gap": MIN_GAP, "max_deeper": MAX_DEEPER,
                     "controls": list(CONTROLS)},
            "verdicts": rows, "family_check": fam, "notes": notes}


def to_json(rep: dict) -> dict:
    import dataclasses
    out = dict(rep)
    out["verdicts"] = [{**v, "windows": [dataclasses.asdict(w) for w in v["windows"]]} for v in rep["verdicts"]]
    return out
