"""Plan B3: net expectancy, for backtests only (the live app's R is gross; costs belong here, see costs.py).

Gross R comes from the execution rule (nse/execution.py: evening plan, morning execution record at the official
open). Net R deducts from each filled long the Zerodha delivery charges of its two legs, each at the cost era in
force on that leg's day (the buy on the execution date, the sell on the exit date), and an adverse slippage on both
legs, all in R of the trade's own risk. The position is the whole shares a stated notional buys at the entry:
charges have a fixed part (the DP charge per scrip sold), so net R depends on size, and the size is an argument,
never hidden.

Left out of the net figure, and counted:
  shorts       a cash short cannot be held overnight, so NSE cash gives them no instrument; they stay signal
               evidence (gross only)
  not costed   no cost era covers a leg's day, or the notional buys no whole share
A trade with a leg in an era marked verified: false is costed and counted in `unverified`; the result says so.
Slippage is 0 until plan B7 measures it.
"""
from __future__ import annotations

import math
from datetime import date

import pandas as pd

from ..nse import execution as X
from . import costs


def _day(x) -> date:
    return pd.Timestamp(x).date()


def net_r(trade, *, notional_rupees: float, slippage_bps: float = 0.0, rates: dict | None = None) -> dict:
    """Net R of one filled long trade (a past case with entry, stop, exit_price, r_multiple, execution_date or
    signal_date, exit_date). Returns net_r (None with a reason when it cannot be costed), the rupee charges and
    slippage, the shares, the eras of both legs and whether both are verified."""
    entry, stop, exit_ = float(trade["entry"]), float(trade["stop"]), float(trade["exit_price"])
    risk = entry - stop
    out = {"net_r": None, "reason": None, "shares": 0, "charges": None, "slippage": None, "eras": None,
           "verified": None}
    shares = math.floor(notional_rupees / entry) if entry > 0 else 0
    if shares < 1 or risk <= 0:
        out["reason"] = "the notional buys no whole share" if shares < 1 else "no risk between entry and stop"
        return out
    buy_day = trade.get("execution_date")
    buy_day = _day(trade["signal_date"] if buy_day is None or pd.isna(buy_day) else buy_day)
    try:
        buy = costs.charges("delivery", entry * shares, 0.0, day=buy_day, rates=rates)
        sell = costs.charges("delivery", 0.0, exit_ * shares, day=_day(trade["exit_date"]), rates=rates)
    except ValueError as e:
        out["reason"] = f"not costed: {e}"
        return out
    slip = slippage_bps / 1e4 * (entry + exit_) * shares
    cost = buy.total + sell.total + slip
    out.update(net_r=float(trade["r_multiple"]) - cost / (shares * risk), shares=shares,
               charges=buy.total + sell.total, slippage=slip, eras=sorted({buy.era, sell.era}),
               verified=buy.verified and sell.verified)
    return out


def expectancy_net(outcomes: pd.DataFrame, *, notional_rupees: float, slippage_bps: float = 0.0,
                   rates: dict | None = None, **interval) -> dict:
    """Gross and net expectancy (execution.expectancy: per filled trade, per signal, date-block interval) over the
    same long cases, finished or not filled; no-fills cost nothing and count 0 R. `interval`: level, resamples,
    seed."""
    g = outcomes[outcomes["result"].isin(X.FINISHED + ("unfilled",))].reset_index(drop=True) \
        if outcomes is not None and len(outcomes) else pd.DataFrame(columns=["result", "side", "r_multiple"])
    shorts = int((g["side"] != "long").sum()) if len(g) else 0
    longs = g[g["side"] == "long"].reset_index(drop=True) if len(g) else g
    keep, net, not_costed, unverified, eras = [], [], {}, 0, set()
    for i, t in longs.iterrows():
        if t["result"] == "unfilled":
            keep.append(i)
            net.append(None)
            continue
        r = net_r(t, notional_rupees=notional_rupees, slippage_bps=slippage_bps, rates=rates)
        if r["net_r"] is None:
            not_costed[r["reason"]] = not_costed.get(r["reason"], 0) + 1
            continue
        keep.append(i)
        net.append(r["net_r"])
        unverified += 0 if r["verified"] else 1
        eras.update(r["eras"])
    same = longs.loc[keep].reset_index(drop=True)
    return {"gross": X.expectancy(same, **interval),
            "net": X.expectancy(same.assign(r_multiple=net), **interval),
            "notional_rupees": notional_rupees, "slippage_bps": slippage_bps, "segment": "delivery",
            "costed": int((same["result"] != "unfilled").sum()) if len(same) else 0, "not_costed": not_costed,
            "shorts_left_out": shorts, "unverified": unverified, "eras": sorted(eras)}
