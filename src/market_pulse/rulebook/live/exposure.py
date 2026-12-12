"""R6 allowed gross exposure and the R9 drawdown ladder.

Allowed gross exposure (share of equity invested) for the evening is the smallest of four caps; it applies to
new buys, and existing positions run off as their sleeves roll (R8 "when caps fall").

  crash cap        while the account is less than 2% below its peak: 6% / (10% x book stress beta), at most 75%;
                   book stress beta = value-weighted average market slope (beta_m of the prior-90 fit) of the
                   stocks held and to be bought, never below 0.8. From 2% down: 60%. If any of those stocks has
                   no known beta the book beta is unknown and the cap is 60% (the v1.0 value, beta 1).
  volatility cap   exposure x average yearly 60-session volatility x sqrt(0.4 + 0.6 / n) <= 8%, n = number of
                   stocks held and to be bought, correlation 0.4 fixed. Yearly volatility = sample standard
                   deviation of the 60 daily log returns x sqrt(analysis sessions in the 365 days to that
                   evening). A stock without a complete 60-session window is counted at the highest volatility
                   in the book (conservative; flagged).
  stress cap       30% in the stress regime, and when the regime is unknown (live/tide.py).
  drawdown cap     the R9 ladder below.

R9, on closing equity against its highest close so far: under 4% no limit; at 4% at most 45%; at 6% at most
30%; at 8% 0% (sell everything at the next open, no new buys until a written review); at 10% the live test has
failed. Step back up one level only after equity recovers half the fall since the last step (trough since the
step back towards the peak) and at least 10 sessions have passed since that step. After an 8% stop, restart at
30% once the review is written.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

LIVE_INPUTS = ("stock.resilience_h40", "tide.stress_regime")

CRASH_LOSS, CRASH_SHOCK, CRASH_MAX, CRASH_FALLBACK = 0.06, 0.10, 0.75, 0.60
BETA_FLOOR = 0.8
CRASH_PEAK_BAND = 0.02
VOL_TARGET, CORRELATION, VOL_WINDOW = 0.08, 0.4, 60
LADDER = ((0.04, 0.45), (0.06, 0.30), (0.08, 0.0))   # fall from peak -> cap
FAIL_LINE = 0.10
STEP_UP_SESSIONS = 10


def book_beta(values, betas):
    """Value-weighted beta_m floored at 0.8; None when any beta is unknown or the book is empty."""
    v, b = np.asarray(values, float), np.asarray(betas, float)
    if v.size == 0 or v.sum() <= 0 or not np.isfinite(b).all():
        return None
    return max(BETA_FLOOR, float((v * b).sum() / v.sum()))


def crash_cap(beta, drawdown):
    if drawdown >= CRASH_PEAK_BAND:
        return CRASH_FALLBACK, "2% or more below peak"
    if beta is None:
        return CRASH_FALLBACK, "book beta unknown"
    return min(CRASH_MAX, CRASH_LOSS / (CRASH_SHOCK * beta)), f"book beta {beta:.2f}"


def yearly_vol(log_returns, sessions_per_year):
    """Sample sd of the last 60 daily log returns x sqrt(sessions per year); NaN if incomplete."""
    w = np.asarray(log_returns, float)[-VOL_WINDOW:]
    if len(w) < VOL_WINDOW or not np.isfinite(w).all():
        return float("nan")
    return float(np.std(w, ddof=1) * math.sqrt(sessions_per_year))


def sessions_per_year(sessions, t):
    """Analysis sessions in the 365 calendar days ending at row t (point in time)."""
    end = sessions[t]
    return sum(1 for d in sessions[:t + 1] if (end - d).days < 365)


def vol_cap(vols):
    v = np.asarray(vols, float)
    n = len(v)
    if n == 0:
        return 1.0, "no stocks"
    flagged = int((~np.isfinite(v)).sum())
    if flagged == n:
        return 0.0, "no stock has a 60-session volatility"
    v = np.where(np.isfinite(v), v, np.nanmax(v))
    est = float(v.mean()) * math.sqrt(CORRELATION + (1 - CORRELATION) / n)
    why = f"average volatility {v.mean():.1%}, {n} stocks" + (f", {flagged} counted at the book maximum"
                                                               if flagged else "")
    return (VOL_TARGET / est if est > 0 else 1.0), why


@dataclass
class Ladder:
    """R9 state, stepped once per evening with closing equity."""
    level: int = 0                      # 0 none, 1 = 45%, 2 = 30%, 3 = 0%
    peak: float = 0.0
    trough: float = math.inf
    step_row: int = 0
    review_needed: bool = False
    failed: bool = False
    history: list = field(default_factory=list)

    def cap(self):
        return 1.0 if self.level == 0 else LADDER[self.level - 1][1]

    def step(self, row, equity, review_written=False):
        if equity > self.peak:
            self.peak = equity
        dd = 1 - equity / self.peak if self.peak > 0 else 0.0
        self.trough = min(self.trough, equity)
        if dd >= FAIL_LINE:
            self.failed = True
        target = sum(1 for k, _ in LADDER if dd >= k - 1e-12)
        if target > self.level:
            self.level, self.step_row, self.trough = target, row, equity
            if target == 3:
                self.review_needed = True
            self.history.append((row, "down", self.level, dd))
        elif self.level == 3:
            if self.review_needed and review_written:
                self.review_needed = False
                self.level, self.step_row, self.trough = 2, row, equity
                self.history.append((row, "restart after review", 2, dd))
        elif self.level > 0 and row - self.step_row >= STEP_UP_SESSIONS:
            half = self.trough + 0.5 * (self.peak - self.trough)
            if equity >= half - 1e-9 and target < self.level:
                self.level, self.step_row, self.trough = self.level - 1, row, equity
                self.history.append((row, "up", self.level, dd))
        return dd


@dataclass(frozen=True)
class Allowed:
    exposure: float
    binding: str
    caps: dict           # name -> (cap, why)


def allowed(*, values, betas, vols, drawdown, stress_state, ladder: Ladder) -> Allowed:
    """The evening's allowed gross exposure for the stocks held and to be bought (values in rupees)."""
    from .tide import cap as stress_cap
    caps = {
        "crash": crash_cap(book_beta(values, betas), drawdown),
        "volatility": vol_cap(vols),
        "stress": stress_cap(stress_state),
        "drawdown": (ladder.cap(), "review required" if ladder.review_needed else f"ladder level {ladder.level}"),
    }
    name = min(caps, key=lambda k: caps[k][0])
    return Allowed(max(0.0, min(1.0, caps[name][0])), name, caps)
