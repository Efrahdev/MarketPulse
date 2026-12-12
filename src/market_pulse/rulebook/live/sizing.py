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


def overnight_gaps(open_, prev_close):
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.asarray(open_, float) / np.asarray(prev_close, float) - 1


def stressed_loss(gaps_window) -> tuple[float, str]:
    """(stressed loss fraction, how it was found) from the gaps of the last 500 sessions of one stock."""
    g = np.asarray(gaps_window, float)
    adverse = -g[np.isfinite(g)]
    if adverse.size == 0:
        return LOSS_FLOOR + COST_ALLOWANCE, "no gap history: 8% floor"
    if adverse.size >= GAP_WINDOW:
        tail, how = float(np.quantile(adverse[-GAP_WINDOW:], GAP_QUANTILE, method="linear")), "Q99 of 500 gaps"
    else:
        tail, how = float(adverse.max()), f"largest of {adverse.size} gaps (short history)"
    return max(LOSS_FLOOR, tail) + COST_ALLOWANCE, how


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
    """(limit price, u, how u was found) for a pre-open buy at the evening close `price`."""
    g = np.asarray(gaps_window, float)
    up = g[np.isfinite(g)]
    if up.size == 0:
        u, how = LOSS_FLOOR, "no gap history: 8%"
    elif up.size >= GAP_WINDOW:
        u, how = float(np.quantile(up[-GAP_WINDOW:], GAP_QUANTILE, method="linear")), "Q99 of 500 gaps"
    else:
        u, how = float(up.max()), f"largest of {up.size} gaps (short history)"
    u = max(u, 0.0)
    return price * (1 + u), u, how


def size(*, equity, exposure, start_capital, price, gaps_window, median_traded_value) -> Size:
    loss, basis = stressed_loss(gaps_window)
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
    minimum = min(MIN_AMOUNT, MIN_SHARE_OF_START * start_capital)
    if amount < minimum:
        return Size(0, 0.0, binding, amounts, loss, basis, f"below the minimum of Rs {minimum:,.0f}")
    return Size(shares, amount, binding, amounts, loss, basis)
