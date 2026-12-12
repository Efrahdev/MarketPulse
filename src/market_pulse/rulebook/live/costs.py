"""Zerodha equity delivery charges, paper fills (R7, R8) and the post-tax line.

Charges (checked on zerodha.com/charges on 12 December 2026, retail individual, NSE):
  brokerage 0; STT 0.1% on buy and on sell; NSE transaction charge 0.00307% (0.00322% before 1 October 2024;
  Zerodha's bulletin gives 0.00297% from that date, the current page 0.00307%, and the date of that last change
  is not known, so the higher current figure is used from 1 October 2024); SEBI Rs 10 per crore; IPFT Rs 0.01 per
  crore; GST 18% on brokerage + SEBI + transaction + IPFT; stamp duty 0.015% on the buy side (uniform since
  1 July 2020); DP charge Rs 15.34 per stock per day it is sold (GST included). Charges are kept unrounded; the
  contract note rounds STT and stamp duty to the rupee.

Paper fills: buy at the official open + 0.05%, sell at the official open - 0.05%. The official open is the
pre-open equilibrium price where the stock is in the pre-open session.
No-fill at the open:
  buy   the stock opens locked at its upper price band (R7). With the band known: open at or above the band
        price less one tick. With no band captured (history): a proxy, the stock traded at one price all day
        (high == low) above the previous close. Proxy cases are counted and reported.
  sell  the stock opens locked at its lower band (same tests, mirrored). No rule covers this; a locked sell
        cannot fill, so the engine keeps the stock and tries again at the next open.

Post-tax line (shown, never a gate): short-term capital gains tax on each financial year's net positive
realised gain, 20% from 23 July 2024 and 15% before.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

LIVE_INPUTS = ("entry.next_open",)

STT = 0.001
STAMP_BUY = 0.00015
SEBI_PER_RUPEE = 10 / 1e7
IPFT_PER_RUPEE = 0.01 / 1e7
GST = 0.18
DP_PER_SELL = 15.34
SLIPPAGE = 0.0005
TICK = 0.05
TXN_CHANGE = dt.date(2024, 10, 1)
STCG_CHANGE = dt.date(2024, 7, 23)


def transaction_rate(day: dt.date) -> float:
    return 0.0000322 if day < TXN_CHANGE else 0.0000307


@dataclass(frozen=True)
class Charges:
    stt: float
    transaction: float
    sebi: float
    ipft: float
    gst: float
    stamp: float
    dp: float

    @property
    def total(self):
        return self.stt + self.transaction + self.sebi + self.ipft + self.gst + self.stamp + self.dp


def charges(side: str, value: float, day: dt.date, dp_already_charged: bool = False) -> Charges:
    """Charges on one fill of `value` rupees. `dp_already_charged`: another sale of this stock today."""
    if side not in ("buy", "sell"):
        raise ValueError(side)
    txn = value * transaction_rate(day)
    sebi = value * SEBI_PER_RUPEE
    ipft = value * IPFT_PER_RUPEE
    return Charges(stt=value * STT, transaction=txn, sebi=sebi, ipft=ipft, gst=GST * (txn + sebi + ipft),
                   stamp=value * STAMP_BUY if side == "buy" else 0.0,
                   dp=DP_PER_SELL if side == "sell" and not dp_already_charged else 0.0)


def locked(side, open_, high, low, prev_close, band_pct=None) -> tuple[bool, bool]:
    """(locked at the open, decided by the proxy) for a buy (upper band) or a sell (lower band)."""
    if not all(x == x for x in (open_, high, low, prev_close)):   # NaN: no trade, cannot fill
        return True, False
    if band_pct is not None:
        if side == "buy":
            return open_ >= prev_close * (1 + band_pct / 100) - TICK, False
        return open_ <= prev_close * (1 - band_pct / 100) + TICK, False
    one_price = high == low
    return (one_price and (open_ > prev_close if side == "buy" else open_ < prev_close)), True


def fill_price(side, open_):
    return open_ * (1 + SLIPPAGE) if side == "buy" else open_ * (1 - SLIPPAGE)


def stcg_rate(day: dt.date) -> float:
    return 0.20 if day >= STCG_CHANGE else 0.15


def financial_year(day: dt.date) -> int:
    return day.year if day.month >= 4 else day.year - 1


def post_tax(realised) -> dict:
    """{financial year: tax} from [(sale day, realised gain after charges)]; losses offset within a year."""
    by_year = {}
    for day, gain in realised:
        fy = financial_year(day)
        by_year.setdefault(fy, []).append((day, gain))
    out = {}
    for fy, rows in by_year.items():
        net = sum(g for _, g in rows)
        # each sale at its own date's rate (only financial year 2024 spans the 23 July 2024 change)
        gains = sum(g * stcg_rate(d) for d, g in rows)
        out[fy] = max(0.0, gains) if net > 0 else 0.0
    return out
