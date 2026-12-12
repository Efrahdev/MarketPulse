"""R5 position size.

Each new position is the smallest of four amounts, rounded down to whole shares at the evening's close, and
must pass the minimum size:
  stressed risk     0.5% of equity / stressed loss fraction, where the fraction = max(8%, the stock's 99th
                    percentile adverse overnight gap over the last 500 sessions) + 0.3% for costs;
  sleeve share      equity x allowed gross exposure (R6) / 5 / 3;
  single-stock cap  10% of equity;
  liquidity cap     1% of the stock's 20-day median traded value (R2's value).
Minimum: below Rs 25,000 (or 2.5% of starting capital, if smaller) the stock is skipped and the next one tried.

Overnight gap on session t = official open / NSE's previous close - 1; NSE adjusts the previous close for
corporate actions on the ex-date, so a split or bonus is not a gap. Adverse gap = -gap. The 99th percentile is
taken by linear interpolation over the 500 sessions ending at the evening. With fewer than 500 known gaps the
largest adverse gap seen is used instead (a stricter figure than a percentile from a short sample), and flagged.
The checklist recomputes each stock's 99th-percentile gap on the first session of the month, so the caller passes
the 500 gaps ending at the month's refresh session, not tonight's.

Entry limit (fix 1, after the outside review of 12 Dec 2026): R7 buys with an order in the pre-open session, so the
share count is fixed before the open is known. Sizing at the evening close let a gap-up overspend the budget by the
size of the gap (a 12% gap spent 12% more). Now every buy is a pre-open limit order:

    u     = the stock's 99th-percentile favourable overnight gap over the same 500 sessions (the mirror of the
            adverse gap above; with fewer than 500 known gaps the largest favourable gap seen; with none, 8%)
    limit = evening close x (1 + u)
    shares = floor(amount / (limit x (1 + paper slippage)))

So a fill at any open up to the limit spends at most the R5 amount, and an open above the limit is a no-fill
(about 1 buy in 100). The cost is a position about u smaller than before on ordinary days. Nothing after the
evening is read: u comes from past gaps and the limit is known when the sheet is frozen.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

LIVE_INPUTS = ()

RISK_BUDGET = 0.005
LOSS_FLOOR = 0.08
COST_ALLOWANCE = 0.003
GAP_WINDOW = 500
GAP_QUANTILE = 0.99
SLEEVES, PER_SLEEVE = 5, 3
SINGLE_CAP = 0.10
LIQUIDITY_SHARE = 0.01
MIN_AMOUNT, MIN_SHARE_OF_START = 25_000.0, 0.025
# Review 3, point 5: span and count are checked separately. The span (500 sessions from the first known gap) says
# the stock has two years of history; the count says how many of the last 500 gaps were actually observed. 450 (90%)
# is a policy choice made explicit here, not a rulebook number: the rulebook names only the 500-session window. It
# keeps a stock that missed a few sessions (a halt, a suspension) and refuses a window that is mostly empty, where
# the 99th percentile would rest on a handful of points. Arhaan may set it; changing it changes the engine version.
# Track B: Arhaan accepted 450 on 12 December 2026 as a provisional research default only, not an empirically
# validated threshold. With 450 to 500 observations the empirical Q99 rests on about the five largest adverse gaps,
# and missing gaps may cluster in stress (suspensions, halts). rulebook/gap_study.py measures 450, 475, 490 and 500
# against estimate stability and stress-concentrated missingness; the choice should follow risk-estimation quality,
# not how many stocks qualify.
MIN_GAP_OBSERVATIONS = 450
GAP_THRESHOLD_STATUS = "provisional research default (not empirically validated)"


def overnight_gaps(open_, prev_close):
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.asarray(open_, float) / np.asarray(prev_close, float) - 1


def gap_history(gaps_window) -> int:
    """Sessions of gap history in the window: from the first known gap to the end (a missing day inside the window,
    such as a session after a halt, does not shorten the history; a stock listed 120 sessions ago has 120)."""
    g = np.asarray(gaps_window, float)
    known = np.isfinite(g)
    return int(g.size - np.argmax(known)) if known.any() else 0


def gap_qualification(gaps_window, min_observations: int | None = None) -> tuple[bool, int, int, str]:
    """(qualified, span, observed gaps in the last 500 sessions, why). Both must hold: a span of 500 sessions and
    at least MIN_GAP_OBSERVATIONS known gaps among the last 500 (review 3, point 5). One known gap at the start of an
    otherwise empty window gives a span of 500 and still fails."""
    need = MIN_GAP_OBSERVATIONS if min_observations is None else int(min_observations)
    g = np.asarray(gaps_window, float)
    span = gap_history(g)
    count = int(np.isfinite(g[-GAP_WINDOW:]).sum()) if g.size else 0
    if span < GAP_WINDOW:
        return False, span, count, f"unknown gap risk: {span} of {GAP_WINDOW} sessions of history"
    if count < need:
        return False, span, count, (f"unknown gap risk: {count} observed gaps in the last {GAP_WINDOW} sessions, "
                                    f"fewer than {need}")
    return True, span, count, ""


def stressed_loss(gaps_window, min_observations: int | None = None) -> tuple[float, str]:
    """(stressed loss fraction, how it was found) from the gaps of the last 500 sessions of one stock.

    A stock without a qualified gap history (gap_qualification) has unknown gap risk (NaN): it is skipped, never
    sized on a short or sparse window or a floor (build plan 6.3; reviews 2 and 3). Before 12 December 2026 the
    largest gap seen, or the 8% floor with no history, stood in."""
    g = np.asarray(gaps_window, float)
    ok, _, count, why = gap_qualification(g, min_observations)
    if not ok:
        return float("nan"), why
    w = g[-GAP_WINDOW:]
    adverse = -w[np.isfinite(w)]
    tail = float(np.quantile(adverse, GAP_QUANTILE, method="linear"))
    return max(LOSS_FLOOR, tail) + COST_ALLOWANCE, f"Q99 of {count} gaps in {GAP_WINDOW} sessions"


@dataclass(frozen=True)
class Size:
    shares: int
    amount: float
    binding: str
    amounts: dict
    loss_fraction: float
    loss_basis: str
    skipped: str | None = None


def entry_limit(price, gaps_window) -> tuple[float, float, str]:
    """(limit price, u, how u was found) for a pre-open buy at the evening close `price`: u is the 99th percentile
    of the favourable gaps over 500 sessions, floored at 0. NaN with fewer than 500 sessions of history (the stock
    is not bought, as in stressed_loss)."""
    g = np.asarray(gaps_window, float)
    ok, _, _, why = gap_qualification(g)
    if not ok:
        return float("nan"), float("nan"), why
    up = g[-GAP_WINDOW:][np.isfinite(g[-GAP_WINDOW:])]
    u = max(float(np.quantile(up, GAP_QUANTILE, method="linear")), 0.0)
    return price * (1 + u), u, f"Q99 of {up.size} gaps in {GAP_WINDOW} sessions"


def size(*, equity, exposure, start_capital, price, gaps_window, median_traded_value) -> Size:
    loss, basis = stressed_loss(gaps_window)
    if not np.isfinite(loss):
        return Size(0, 0.0, "unknown gap risk", {}, loss, basis, basis)
    amounts = {
        "stressed risk": RISK_BUDGET * equity / loss,
        "sleeve share": equity * exposure / SLEEVES / PER_SLEEVE,
        "single-stock cap": SINGLE_CAP * equity,
        "liquidity cap": (LIQUIDITY_SHARE * median_traded_value if np.isfinite(median_traded_value)
                          else 0.0),
    }
    binding = min(amounts, key=amounts.get)
    cap = amounts[binding]
    if not (np.isfinite(price) and price > 0):
        return Size(0, 0.0, binding, amounts, loss, basis, "no valid price")
    shares = int(math.floor(cap / price + 1e-9))
    amount = shares * price
    # Rulebook R5, verbatim: "Minimum size (new in v2.0): if the amount is below ₹25,000 (or 2.5% of starting
    # capital, if that is smaller), skip the stock and try the next one on the list. If none qualifies, leave the
    # slot in cash." The smaller of the two, so a small account can still trade; a larger account is held to
    # Rs 25,000. (Review P1.1 read it as the larger; the build plan's summary had misquoted it that way.)
    minimum = min(MIN_AMOUNT, MIN_SHARE_OF_START * start_capital)
    if amount < minimum:
        return Size(0, 0.0, binding, amounts, loss, basis, f"below the minimum of Rs {minimum:,.0f}")
    return Size(shares, amount, binding, amounts, loss, basis)
