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
# Rulebook R6, verbatim: "Book stress beta = the value-weighted average market slope (β_m) of the stocks held and to
# be bought, from the frozen H40 fit, never taken below 0.8." The H40 fit is the prior-90 regression
# r = a + b_m m + b_p p of resilience.conditional (kernels.py); b_m is the beta here. The build plan's stress-day
# beta (6.4) is not the rulebook's: it is logged beside this one (stress_day_beta) and never sets a cap.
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


STRESS_DAY_MOVE, STRESS_DAY_WINDOW, STRESS_DAY_MIN = -0.01, 250, 20


def stress_day_beta(stock_ret, market_ret, *, move=STRESS_DAY_MOVE, min_days=STRESS_DAY_MIN):
    """Logged beside R6's H40 beta, never used as a cap (review 2, P1.3; build plan 6.4 had proposed it): the
    slope of each stock's return on the index's return over the window's stress days only (index down more than
    1%), by ordinary least squares with an intercept. Returns (betas [N], stress days); a stock with fewer than `min_days` stress
    days of its own returns gets NaN. Rows are sessions up to tonight only."""
    y = np.asarray(stock_ret, float)
    m = np.asarray(market_ret, float)
    if y.ndim == 1:
        y = y[:, None]
    days = np.isfinite(m) & (m < move)
    out = np.full(y.shape[1], np.nan)
    for j in range(y.shape[1]):
        ok = days & np.isfinite(y[:, j])
        if ok.sum() < min_days:
            continue
        x, z = m[ok], y[ok, j]
        vx = ((x - x.mean()) ** 2).sum()
        if vx > 0:
            out[j] = float(((x - x.mean()) * (z - z.mean())).sum() / vx)
    return out, int(days.sum())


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


def covariance_risk(values, equity, returns, periods_per_year, vols=None) -> dict:
    """Fix 7 (outside review, 12 Dec 2026): the book's volatility from how its stocks actually moved together.

    R6's volatility cap assumes every pair of stocks has correlation 0.4 and every stock the average volatility;
    that is exact only for an equal-weight, equal-volatility book with that correlation. This logs, beside it,

        sigma_P = sqrt(w' S w x periods),  w = rupee value / equity of each stock held and to be bought,
        S = sample covariance (n - 1) of their last 60 daily log returns

    with the average pairwise correlation and the assumed-model figure at the same invested share. It is logged,
    never a cap: the rule keeps its stated assumption until evidence says otherwise. `returns`: [60, n] log
    returns, columns in the order of `values`. Unknown (with the reason) when any stock lacks a full window."""
    v = np.asarray(values, float)
    n = v.size
    out = {"stocks": n, "invested_share": float(v.sum() / equity) if equity > 0 else None,
           "sigma_covariance": None, "sigma_assumed": None, "average_correlation": None,
           "exposure_for_target": None, "reason": None}
    if n == 0 or equity <= 0:
        out["reason"] = "no stocks"
        return out
    R = np.asarray(returns, float)
    if vols is not None:
        vv = np.asarray(vols, float)
        if np.isfinite(vv).all():
            out["sigma_assumed"] = float(out["invested_share"] * vv.mean()
                                         * math.sqrt(CORRELATION + (1 - CORRELATION) / n))
    if R.shape != (VOL_WINDOW, n) or not np.isfinite(R).all():
        out["reason"] = "a stock in the book lacks a complete 60-session return window"
        return out
    w = v / equity
    S = np.atleast_2d(np.cov(R, rowvar=False, ddof=1))
    var = float(w @ S @ w) * periods_per_year
    out["sigma_covariance"] = math.sqrt(max(var, 0.0))
    if n > 1:
        sd = np.sqrt(np.diag(S))
        with np.errstate(invalid="ignore", divide="ignore"):
            C = S / np.outer(sd, sd)
        iu = np.triu_indices(n, 1)
        c = C[iu]
        out["average_correlation"] = float(np.nanmean(c)) if np.isfinite(c).any() else None
    if out["sigma_covariance"] > 0:
        out["exposure_for_target"] = float(VOL_TARGET * out["invested_share"] / out["sigma_covariance"])
    return out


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
