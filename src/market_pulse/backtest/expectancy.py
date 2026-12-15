"""Plan B3: net expectancy, for backtests only (the live app's R is gross; costs belong here, see costs.py).

Gross R comes from the execution rule (nse/execution.py: evening plan, morning execution record at the official
open). Net R deducts from each filled long the Zerodha delivery charges of its two legs, each at the cost era in
force on that leg's day (the buy on the execution date, the sell on the exit date), and an adverse slippage on both
legs (costs.slippage, plan B7), all in R of the trade's own risk. The position is the whole shares a stated notional buys at the entry:
charges have a fixed part (the DP charge per scrip sold), so net R depends on size, and the size is an argument,
never hidden.

Left out of the net figure, and counted:
  shorts       a cash short cannot be held overnight, so NSE cash gives them no instrument; they stay signal
               evidence (gross only)
  not costed   no cost era covers a leg's day, or the notional buys no whole share
A trade with a leg in an era marked verified: false is costed and counted in `unverified`; the result says so.

Slippage by order size (plan B7): by default each leg pays costs.slippage on its own order value, from the stock's
average daily traded value and daily volatility as of the signal close (`liquidity` builds both from the signals
frame). A trade without them pays the half spread only and is counted in `half_spread_only`. A fixed
`slippage_bps` replaces the model (0 for none). The model's numbers are assumptions until measured; the result
carries `slippage_verified`.
"""
from __future__ import annotations

import math
from datetime import date

import pandas as pd

from ..nse import execution as X
from . import costs


def _day(x) -> date:
    return pd.Timestamp(x).date()


VOL_SESSIONS = 20


def liquidity(features: pd.DataFrame, vol_sessions: int = VOL_SESSIONS) -> pd.DataFrame:
    """Per stock and signal day, as known at that close: adv_rupees (the cash traded value averaged by the signals,
    cash_turnover_avg_cr) and daily_vol_pct (the standard deviation of the last `vol_sessions` daily returns, %)."""
    f = features.sort_values(["symbol", "trade_date"])
    vol = f.groupby("symbol")["ret_1d_pct"].transform(
        lambda r: r.astype(float).rolling(vol_sessions, min_periods=max(5, vol_sessions // 2)).std())
    return pd.DataFrame({"symbol": f["symbol"].to_numpy(), "signal_date": pd.to_datetime(f["trade_date"]).to_numpy(),
                         "adv_rupees": f["cash_turnover_avg_cr"].astype(float).to_numpy() * 1e7,
                         "daily_vol_pct": vol.to_numpy()})


def net_r(trade, *, notional_rupees: float, slippage_bps: float | None = None, rates: dict | None = None) -> dict:
    """Net R of one filled long trade (a past case with entry, stop, exit_price, r_multiple, execution_date or
    signal_date, exit_date; adv_rupees and daily_vol_pct when known). Returns net_r (None with a reason when it
    cannot be costed), the rupee charges and slippage, how slippage was set, the shares, the eras of both legs and
    whether both are verified. slippage_bps None: the order-size model per leg; a number: that many bps per leg."""
    entry, stop, exit_ = float(trade["entry"]), float(trade["stop"]), float(trade["exit_price"])
    risk = entry - stop
    out = {"net_r": None, "reason": None, "shares": 0, "charges": None, "slippage": None, "slippage_model": None,
           "eras": None, "verified": None}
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
    if slippage_bps is None:
        legs = [costs.slippage(v * shares, adv_rupees=trade.get("adv_rupees"), daily_vol_pct=trade.get("daily_vol_pct"),
                               rates=rates) for v in (entry, exit_)]
        slip, model = legs[0].rupees + legs[1].rupees, legs[0].model
    else:
        slip, model = slippage_bps / 1e4 * (entry + exit_) * shares, f"fixed {slippage_bps:g} bps"
    cost = buy.total + sell.total + slip
    out.update(net_r=float(trade["r_multiple"]) - cost / (shares * risk), shares=shares,
               charges=buy.total + sell.total, slippage=slip, slippage_model=model, eras=sorted({buy.era, sell.era}),
               verified=buy.verified and sell.verified)
    return out


def expectancy_net(outcomes: pd.DataFrame, *, notional_rupees: float, slippage_bps: float | None = None,
                   liquidity: pd.DataFrame | None = None, rates: dict | None = None, **interval) -> dict:
    """Gross and net expectancy (execution.expectancy: per filled trade, per signal, date-block interval) over the
    same long cases, finished or not filled; no-fills cost nothing and count 0 R. liquidity: `liquidity(features)`,
    joined on symbol and signal day, for the slippage model. `interval`: level, resamples, seed."""
    g = outcomes[outcomes["result"].isin(X.FINISHED + ("unfilled",))].reset_index(drop=True) \
        if outcomes is not None and len(outcomes) else pd.DataFrame(columns=["result", "side", "r_multiple"])
    shorts = int((g["side"] != "long").sum()) if len(g) else 0
    longs = g[g["side"] == "long"].reset_index(drop=True) if len(g) else g
    if liquidity is not None and len(longs):
        liq = liquidity.assign(signal_date=pd.to_datetime(liquidity["signal_date"])).drop_duplicates(
            ["symbol", "signal_date"], keep="last")
        longs = longs.drop(columns=[c for c in ("adv_rupees", "daily_vol_pct") if c in longs]).assign(
            signal_date=pd.to_datetime(longs["signal_date"])).merge(liq, on=["symbol", "signal_date"], how="left")
    keep, net, not_costed, unverified, eras, half_only = [], [], {}, 0, set(), 0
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
        half_only += r["slippage_model"] == "half spread only"
        eras.update(r["eras"])
    same = longs.loc[keep].reset_index(drop=True)
    return {"gross": X.expectancy(same, **interval),
            "net": X.expectancy(same.assign(r_multiple=net), **interval),
            "notional_rupees": notional_rupees, "segment": "delivery",
            "slippage": "order-size model" if slippage_bps is None else f"fixed {slippage_bps:g} bps",
            "slippage_verified": bool((rates or costs.table())["slippage"].get("verified"))
            if slippage_bps is None else None, "half_spread_only": int(half_only),
            "costed": int((same["result"] != "unfilled").sum()) if len(same) else 0, "not_costed": not_costed,
            "shorts_left_out": shorts, "unverified": unverified, "eras": sorted(eras)}
