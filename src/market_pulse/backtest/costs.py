"""One Zerodha cost function and the Indian tax rules, for backtests only (tracker item 21).

The live app never deducts trading costs: its signals, odds and expected values are gross. A backtest calls
`charges` for every round trip and `tax_on_year` once per financial year, so costs are applied in one place.

Rates live in config/zerodha_costs.json, in dated eras (a trade uses the era in force on its day). Charges:

    brokerage   per executed order: min(pct x order value, cap); zero for delivery
    STT         pct of the buy and/or sell value, by segment
    exchange    NSE transaction charge, pct of turnover (buy + sell)
    SEBI        Rs 10 per crore of turnover
    stamp duty  pct of the buy value
    GST         18% of (brokerage + exchange + SEBI)
    DP          a flat charge per scrip sold out of the demat (delivery only)

Nothing is rounded: contract notes round some items to the rupee, which a backtest does not need.

Every era names its dated sources and the day it was checked (plan B7). Exchange charges are NSE's total per side
including the IPFT contribution (Rs 10 per crore), as Zerodha's contract notes show them.

Slippage (`slippage`, plan B7) is not a charge: it is the adverse gap between the price a backtest assumes (the
official open, nse/execution.py) and the price a real order gets, per leg, in basis points of the order value:

    half_spread_bps + impact_k x daily volatility (bps) x sqrt(order value / average daily traded value)

The square-root form makes the cost grow with order size relative to the stock's liquidity. Its two numbers are
assumptions until measured (config block 'slippage', verified: false), and every result says which form was used.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, asdict
from datetime import date
from functools import lru_cache
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[3] / "config" / "zerodha_costs.json"
SEGMENTS = ("delivery", "intraday", "futures")
CRORE = 1e7


@lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def table(path: Path = CONFIG) -> dict:
    return _load(str(path), path.stat().st_mtime)


def era(day: date, rates: dict | None = None) -> dict:
    """The rates in force on `day`. A day before the first era is refused: there is no rate to assume."""
    rates = rates or table()
    eras = sorted(rates["eras"], key=lambda e: e["from"])
    current = None
    for e in eras:
        if date.fromisoformat(e["from"]) <= day:
            current = e
    if current is None:
        raise ValueError(f"No Zerodha rate era covers {day}; the first starts {eras[0]['from']}")
    return current


@dataclass(frozen=True)
class Charges:
    brokerage: float
    stt: float
    exchange: float
    sebi: float
    stamp: float
    gst: float
    dp: float
    era: str
    verified: bool

    @property
    def total(self) -> float:
        return self.brokerage + self.stt + self.exchange + self.sebi + self.stamp + self.gst + self.dp

    def as_dict(self) -> dict:
        return {**asdict(self), "total": self.total}


def charges(segment: str, buy_value: float, sell_value: float, *, day: date, buy_orders: int = 1,
            sell_orders: int = 1, scrips_sold: int | None = None, rates: dict | None = None) -> Charges:
    """Every charge on one round trip, in rupees.

    segment: delivery | intraday | futures. buy_value / sell_value: rupees traded on each side (price x quantity,
    for futures price x lot size x lots). Each side is split evenly over its orders for the brokerage cap.
    scrips_sold: delivery DP charges (one per scrip sold per day); defaults to 1 when something is sold."""
    if segment not in SEGMENTS:
        raise ValueError(f"segment must be one of {SEGMENTS}, not {segment!r}")
    if buy_value < 0 or sell_value < 0:
        raise ValueError("traded values cannot be negative")
    e = era(day, rates)
    b = e["brokerage"][segment]

    def brokerage(value, orders):
        if value <= 0 or orders <= 0:
            return 0.0
        return orders * min(b["pct"] / 100 * value / orders, b["cap_rupees"])

    brk = brokerage(buy_value, buy_orders) + brokerage(sell_value, sell_orders)
    stt = e["stt"][segment]["buy"] / 100 * buy_value + e["stt"][segment]["sell"] / 100 * sell_value
    turnover = buy_value + sell_value
    exchange = e["exchange"][segment] / 100 * turnover
    sebi = e["sebi_per_crore"] * turnover / CRORE
    stamp = e["stamp_buy"][segment] / 100 * buy_value
    gst = e["gst_pct"] / 100 * (brk + exchange + sebi)
    if scrips_sold is None:
        scrips_sold = 1 if sell_value > 0 else 0
    dp = e["dp_per_scrip_sold"] * scrips_sold if segment == "delivery" else 0.0
    return Charges(brk, stt, exchange, sebi, stamp, gst, dp, e["from"], bool(e.get("verified")))


def round_trip(segment: str, entry: float, exit_: float, quantity: float, *, day: date, long: bool = True,
               rates: dict | None = None) -> Charges:
    """Charges for opening and closing `quantity` at `entry` and `exit_` (one order each way). A short sells first."""
    buy, sell = (entry, exit_) if long else (exit_, entry)
    return charges(segment, buy * quantity, sell * quantity, day=day, rates=rates)


def _positive(x) -> float | None:
    """x as a positive finite float, or None (missing, NaN, pandas NA, zero or negative)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


@dataclass(frozen=True)
class Slippage:
    rupees: float
    bps: float
    half_spread_bps: float
    impact_bps: float
    model: str                                       # "spread + impact" or "half spread only"
    verified: bool

    def as_dict(self) -> dict:
        return asdict(self)


def slippage(order_value: float, *, adv_rupees: float | None = None, daily_vol_pct: float | None = None,
             rates: dict | None = None) -> Slippage:
    """Adverse slippage on one order (one leg), in rupees and basis points of `order_value`.

    adv_rupees: the stock's average daily traded value in rupees; daily_vol_pct: the standard deviation of its daily
    returns, in percent (2.0 means 2%). Both must be known as of the decision (the signal close). Without either,
    only the half spread is charged and `model` says so: the impact part is never guessed."""
    if order_value < 0:
        raise ValueError("order value cannot be negative")
    s = (rates or table())["slippage"]
    half = float(s["half_spread_bps"])
    adv, vol = _positive(adv_rupees), _positive(daily_vol_pct)
    known = adv is not None and vol is not None
    impact = s["impact_k"] * vol * 100 * math.sqrt(order_value / adv) if known else 0.0
    bps = half + impact
    return Slippage(bps / 1e4 * order_value, bps, half, impact, "spread + impact" if known else "half spread only",
                    bool(s.get("verified")))


def tax_on_year(*, stcg: float = 0.0, ltcg: float = 0.0, business: float = 0.0, slab_pct: float | None = None,
                rates: dict | None = None) -> dict:
    """Tax for one financial year, before surcharge, with the health and education cess.

    stcg / ltcg: net short- and long-term gains on listed equity (delivery) for the year; a net loss pays nothing
    here (set-off and carry-forward are the backtest's ledger, not this function). business: net profit from
    intraday equity and futures, taxed at `slab_pct`, which must be given when business is not zero."""
    t = (rates or table())["tax"]
    cess = 1 + t["cess_pct"] / 100
    st = max(stcg, 0.0) * t["stcg_pct"] / 100
    lt = max(ltcg - t["ltcg_exemption_rupees"], 0.0) * t["ltcg_pct"] / 100
    if business and slab_pct is None:
        raise ValueError("business income needs the person's slab rate (slab_pct)")
    bz = max(business, 0.0) * (slab_pct or 0.0) / 100
    return {"stcg_tax": st * cess, "ltcg_tax": lt * cess, "business_tax": bz * cess, "total": (st + lt + bz) * cess}


def is_long_term(bought: date, sold: date) -> bool:
    """Listed equity held for more than 12 months is long term (sold after the first anniversary of the buy)."""
    try:
        anniversary = bought.replace(year=bought.year + 1)
    except ValueError:                               # bought on 29 February
        anniversary = date(bought.year + 1, 3, 1)
    return sold > anniversary
