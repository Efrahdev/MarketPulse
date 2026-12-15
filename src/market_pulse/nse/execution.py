"""Plan B3: the evening plan, the morning execution record and expectancy.

Evening plan: fixed from data up to the signal close and never changed afterwards: the entry reference (the
signal close), stop, target and time stop. Nothing in it may use a later price (tests/test_execution.py proves it
by computing the plan from data cut at the signal day and from the full history).

Morning execution record ("B3 execution rule v1", config "execution"): made at the first observable price, the
next session's official NSE open (the equilibrium price of the pre-open call auction, known before the normal market
opens at 09:15). Order: decided once that price is known, then a market order at 09:15; a plan the rule skips is
never sent. Fill assumption: the whole planned quantity at the official open; the distance between that price and a
real 09:15 fill is slippage (plan B7). No fill when there is no open price, when the open is at or through the stop,
when it is at or beyond the target, or when the reward to risk at the open is below `min_rr_at_entry`. Example:
close 100, stop 95, target 110, open 108 gives 2 / 13 = 0.154R at execution, below 1.0, so it is skipped. The bar is
the stock's bar on the first market session after the signal; a stock with no bar that day is not filled, never at a
later session's open.

Expectancy: mean R per filled trade and per signal. No-fills count as 0 R per signal; time exits and gap exits
keep their real R. The interval resamples whole blocks of trades whose holding windows overlap (date blocks, the
clusters engine.independent counts as one case), so trades that rode one market move are drawn together. R here is gross: costs belong to the backtest
(backtest/expectancy.py gives the net figure).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

RULE = "B3 execution rule v1"
FINISHED = ("win", "loss", "timeout")


def evening_plan(k) -> dict:
    """The fields fixed at the signal close."""
    entry, stop, target = float(k["entry"]), k.get("stop"), k.get("target1")
    L = k["side"] == "long"
    risk = (entry - stop) * (1 if L else -1) if stop is not None and pd.notna(stop) else None
    reward = (target - entry) * (1 if L else -1) if target is not None and pd.notna(target) else None
    return {"signal_date": k["trade_date"], "symbol": k["symbol"], "side": k["side"], "playbook": k["playbook"],
            "signal_close": entry, "stop": None if stop is None or pd.isna(stop) else float(stop),
            "target": None if target is None or pd.isna(target) else float(target),
            "time_stop_sessions": None if pd.isna(k.get("time_stop_sessions")) else int(k["time_stop_sessions"]),
            "rr_at_close": reward / risk if risk and risk > 0 and reward is not None else None}


def next_sessions(dates) -> dict:
    """Each market session in `dates` mapped to the one after it (the last maps to nothing)."""
    days = sorted(pd.to_datetime(pd.Series(dates)).dropna().unique())
    return dict(zip(days[:-1], days[1:]))


def morning_bar(after: pd.DataFrame, session):
    """The bar the plan executes against: the stock's bar on `session` (the first market session after the signal);
    a bar with no open when the stock has none that day (suspended, or its data ends), so the plan is not filled
    at a later session's open; None when that session is not in yet."""
    if session is None or pd.isna(session):
        return None
    if len(after) and pd.Timestamp(after.iloc[0]["trade_date"]) == pd.Timestamp(session):
        return after.iloc[0]
    return {"trade_date": pd.Timestamp(session), "open": None}


def execute(plan: dict, bar, c: dict) -> dict:
    """The morning execution record for an evening plan. `bar`: the first session after the signal (a mapping with
    trade_date and open), or None when that session is not in yet."""
    min_rr = float(c["execution"]["min_rr_at_entry"])
    out = {"rule": RULE, "execution_date": None, "open": None, "filled": False, "reason": None, "rr_at_entry": None,
           "entry": None, "risk_per_share": None}
    if bar is None:
        out["reason"] = "pending: the next session is not in yet"
        return out
    out["execution_date"] = bar["trade_date"]
    o = bar.get("open") if hasattr(bar, "get") else bar["open"]
    if o is None or pd.isna(o) or not math.isfinite(float(o)) or float(o) <= 0:
        out["reason"] = "no open price"
        return out
    o = float(o)
    out["open"] = o
    if plan.get("stop") is None or plan.get("target") is None:
        out["reason"] = "no stop or target in the plan"
        return out
    d = 1 if plan["side"] == "long" else -1
    risk, reward = (o - plan["stop"]) * d, (plan["target"] - o) * d
    if risk <= 0:
        out["reason"] = "the open is at or through the stop"
        return out
    out["rr_at_entry"] = reward / risk
    if reward <= 0:
        out["reason"] = "the open is at or beyond the target"
    elif out["rr_at_entry"] < min_rr:
        out["reason"] = f"reward to risk at the open {out['rr_at_entry']:.3f} is below {min_rr:g}"
    else:
        out.update(filled=True, entry=o, risk_per_share=risk)
    return out


def blocks(g: pd.DataFrame) -> np.ndarray:
    """A block id per trade: trades whose holding windows (signal date to exit date) overlap share a block."""
    if not len(g):
        return np.zeros(0, dtype=int)
    order = np.argsort(pd.to_datetime(g["signal_date"]).to_numpy(), kind="stable")
    starts = pd.to_datetime(g["signal_date"]).to_numpy()[order]
    ends = pd.to_datetime(g["exit_date"]).fillna(pd.to_datetime(g["signal_date"])).to_numpy()[order]
    ids = np.zeros(len(g), dtype=int)
    block, end = 0, None
    for i, (s, e) in enumerate(zip(starts, ends)):
        if end is not None and s > end:
            block += 1
            end = None
        end = e if end is None else max(end, e)
        ids[order[i]] = block
    return ids


def expectancy(outcomes: pd.DataFrame, level: float = 0.90, resamples: int = 2000, seed: int = 7) -> dict:
    """Mean R per filled trade and per signal over finished cases (win, loss, timeout) and no-fills, with a
    date-block bootstrap interval for the per-signal mean. Cases still open are left out (not yet known)."""
    if outcomes is None or not len(outcomes):
        return {"signals": 0, "filled": 0, "per_trade": None, "per_signal": None, "low": None, "high": None,
                "blocks": 0}
    g = outcomes[outcomes["result"].isin(FINISHED + ("unfilled",))].reset_index(drop=True)
    if not len(g):
        return {"signals": 0, "filled": 0, "per_trade": None, "per_signal": None, "low": None, "high": None,
                "blocks": 0}
    filled = g["result"].isin(FINISHED).to_numpy()
    r = np.where(filled, pd.to_numeric(g["r_multiple"], errors="coerce").fillna(0.0).to_numpy(), 0.0)
    ids = blocks(g)
    n_blocks = int(ids.max()) + 1
    per_signal = float(r.mean())
    per_trade = float(r[filled].mean()) if filled.any() else None
    low = high = None
    if n_blocks >= 2:
        sums = np.bincount(ids, weights=r, minlength=n_blocks)
        counts = np.bincount(ids, minlength=n_blocks).astype(float)
        draw = np.random.default_rng(seed).integers(0, n_blocks, size=(resamples, n_blocks))
        means = sums[draw].sum(axis=1) / counts[draw].sum(axis=1)
        tail = (1 - level) / 2
        low, high = float(np.quantile(means, tail)), float(np.quantile(means, 1 - tail))
    return {"signals": int(len(g)), "filled": int(filled.sum()), "per_trade": per_trade, "per_signal": per_signal,
            "low": low, "high": high, "blocks": n_blocks}
