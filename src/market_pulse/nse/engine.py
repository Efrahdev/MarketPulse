"""The Market Pulse short-term strategy engine (STRATEGY_SPEC.md), on end-of-day data.

Stages: gate (tide, vetoes) -> setup (phase, playbook, levels) -> evidence (five ingredients, conviction)
-> odds and payoff (past cases, shrinkage, R:R, expected value) -> decision, size and the three buckets.
Every number comes from strategy_config.json. A reading with no data is NULL and its weight is shared out.
"""
from __future__ import annotations

import datetime as dt
import json
import math

import numpy as np
import pandas as pd

from .common import cfg, log
from .signals import own_rank, per_symbol

SIDES = ("long", "short")


# ----------------------------------------------------------------------------- percentiles
def blended_pct(df: pd.DataFrame, col: str, c: dict, invert: bool = False) -> pd.Series:
    """Average of the stock's own percentile (last 60 sessions) and its F&O peer percentile today."""
    pc = c["percentile"]
    own = df.groupby("symbol", sort=False)[col].transform(
        lambda s: own_rank(s.astype(float), pc["own_window_days"], pc["own_min_days"]))
    peers = df["eligible"] if "eligible" in df else pd.Series(True, index=df.index)
    peer = df[col].where(peers).groupby(df["trade_date"]).rank(pct=True) * 100.0
    w_o, w_p = pc["own_weight"], pc["peer_weight"]
    out = (own * w_o + peer * w_p) / (w_o + w_p)
    out = out.where(own.notna(), peer)
    out = out.where(df[col].notna())
    return 100.0 - out if invert else out


def wmean(parts: dict, weights: dict) -> tuple[pd.Series, pd.Series]:
    """Weighted mean of the readings that exist; a missing reading's weight is shared among the others."""
    num = None
    den = None
    for k, s in parts.items():
        w = float(weights.get(k, 0))
        if w <= 0:
            continue
        have = s.notna()
        term = s.fillna(0) * w
        num = term if num is None else num + term
        d = have.astype(float) * w
        den = d if den is None else den + d
    score = num / den.replace(0, np.nan)
    return score.clip(0, 100), den


# ----------------------------------------------------------------------------- readings and ingredients
def intraday_inputs(con) -> tuple[pd.DataFrame, pd.DataFrame]:
    at = con.execute("SELECT * FROM sig.stock_algo_trail_1d").df()
    l90 = con.execute("SELECT trade_date, symbol, side, score, qualifies FROM sig.stock_last90_1d "
                      "WHERE scan_time = (SELECT max(scan_time) FROM sig.stock_last90_1d x "
                      "WHERE x.trade_date = sig.stock_last90_1d.trade_date AND x.symbol = sig.stock_last90_1d.symbol)").df()
    return at, l90


def steady_inputs(con) -> pd.DataFrame:
    """Module 3: the day's steady build-up per stock (sig.stock_steady_buildup_1d), empty before the first run."""
    try:
        return con.execute("SELECT * FROM sig.stock_steady_buildup_1d").df()
    except Exception:  # noqa: BLE001  the table appears with the first run after 29 Nov 2026
        return pd.DataFrame()


def attach_steady(f: pd.DataFrame, sb: pd.DataFrame | None) -> pd.DataFrame:
    """Copy each day's steady build-up (side, score, strong) onto the signals frame as sb_side, sb_score, sb_strong."""
    for col in ("sb_side", "sb_score", "sb_strong"):
        if col in f.columns:
            f = f.drop(columns=col)
    if sb is None or not len(sb):
        f["sb_side"], f["sb_score"], f["sb_strong"] = None, np.nan, False
        return f
    s = sb[["trade_date", "symbol", "side", "score", "strong"]].rename(
        columns={"side": "sb_side", "score": "sb_score", "strong": "sb_strong"}).copy()
    s["trade_date"] = pd.to_datetime(s["trade_date"])
    keep = f["trade_date"]
    f = f.assign(trade_date=pd.to_datetime(f["trade_date"])).merge(s, on=["trade_date", "symbol"], how="left")
    f["trade_date"] = keep.values if len(keep) == len(f) else f["trade_date"]
    f["sb_strong"] = f["sb_strong"].fillna(False).astype(bool)
    return f


def readings(f: pd.DataFrame, c: dict, at: pd.DataFrame, l90: pd.DataFrame, sb: pd.DataFrame | None = None) -> dict:
    """All readings 0-100 for both sides. Returns {side: {ingredient: {reading: Series}}}."""
    g = c["ingredients"]
    s = c["signals"]
    j = c["judgement"]
    out = {}
    # side-neutral helpers
    prev_atr_pct = f.groupby("symbol")["atr_14_pct"].shift(1)
    flat = f["ret_1d_pct"].abs() < s["flat_price_atr"] * prev_atr_pct
    arb_day = (f["oi_chg_1d_pct"] > 0) & (f["basis_rank_60d"] >= s["rich_premium_rank"]) & flat & (f["deliv_rvol_20"] > 1)
    f["arbitrage_day"] = arb_day.fillna(False)
    pos_excess = f["excess_deliv_qty"].clip(lower=0)
    inside10 = f.groupby("symbol")["inside_day"].transform(
        lambda x: x.astype(float).rolling(g["inside_days_window"], min_periods=1).sum())
    energy = {
        "atr_rank": blended_pct(f, "atr_14_pct", c, invert=True),
        "range_in_atr": blended_pct(f, "range_20d_atr", c, invert=True),
        "inside_days_weeks": (inside10 * g["inside_day_points"] + f["inside_week"].astype(float) * g["inside_week_points"]).clip(0, 100),
        "iv_rank": pd.Series(np.nan, index=f.index),   # NSE's file has no implied volatility yet
    }
    # intraday lookups (empty until the 15-minute history is loaded)
    # one vectorised lookup per column (was one Python lookup per row: about 45 s per run)
    def keyed(df):
        if df is None or not len(df):
            return None
        d = df.copy()
        d["trade_date"] = pd.to_datetime(d["trade_date"]).astype("datetime64[ns]")
        return d.drop_duplicates(["trade_date", "symbol"], keep="last").set_index(["trade_date", "symbol"])
    key = pd.MultiIndex.from_arrays([pd.to_datetime(f["trade_date"]).astype("datetime64[ns]"), f["symbol"]])
    at_i, l90_i = keyed(at), keyed(l90)

    def at_val(col):
        if at_i is None or col not in at_i.columns:
            return pd.Series(np.nan, index=f.index)
        return pd.Series(at_i[col].reindex(key).values, index=f.index)

    def as_float(s):  # True/False/NA/None -> 1.0/0.0/NaN
        return s.map(lambda v: np.nan if v is None or v is pd.NA or (isinstance(v, float) and np.isnan(v)) else float(v))

    trail_side, trail_conf = at_val("trail_side"), at_val("trail_confirmed")
    trail_score = as_float(at_val("trail_score"))
    trail_side = trail_side.map(lambda v: v if isinstance(v, str) else np.nan)
    low_impact_share = as_float(at_val("low_impact"))
    l90_side, l90_q, l90_score = (pd.Series(l90_i[x].reindex(key).values, index=f.index).astype(object) if l90_i is not None
                                  else pd.Series(np.nan, index=f.index) for x in ("side", "qualifies", "score"))
    l90_score = pd.to_numeric(l90_score, errors="coerce")
    # Module 3, steady build-up (one row per stock per day; NaN where there were no 15-minute scans that day)
    if "sb_side" not in f.columns:
        f_sb = attach_steady(f[["trade_date", "symbol"]].copy(), sb)
        for col in ("sb_side", "sb_score", "sb_strong"):
            f[col] = f_sb[col].values
    have_sb = f["sb_score"].notna()
    sb_n = c["steady_buildup"]["tendency_sessions"]
    for side in SIDES:
        L = side == "long"
        agree = (f["close_location"] >= 0.5) if L else (f["close_location"] < 0.5)
        q_excess = pos_excess.where(agree, 0) * np.where(f["arbitrage_day"], j["arbitrage_discount"], 1.0)
        f[f"_qx_{side}"] = q_excess
        f[f"_qx20_{side}"] = f.groupby("symbol")[f"_qx_{side}"].transform(lambda x: x.rolling(20, min_periods=5).sum()) / f["deliv_qty_median_20"]
        dq = f["delivery_qty"].astype(float)
        f["_dqcl"] = dq * f["close_location"]
        dw = (f.groupby("symbol")["_dqcl"].transform(lambda x: x.rolling(20, min_periods=5).sum())
              / f.groupby("symbol")["delivery_qty"].transform(lambda x: x.astype(float).rolling(20, min_periods=5).sum()))
        f[f"_dwcl_{side}"] = dw if L else 1 - dw
        dayside = (f["ret_1d_pct"] < 0) if L else (f["ret_1d_pct"] > 0)
        f[f"_evr_{side}"] = f.groupby("symbol", group_keys=False)[["effort_vs_result"]].apply(
            lambda x: x["effort_vs_result"].where(dayside.loc[x.index]).rolling(10, min_periods=2).mean())
        dry = f["dry_up"] if L else f["dry_up_up"]
        f[f"_dry_{side}"] = f.groupby("symbol", group_keys=False)[["symbol"]].apply(
            lambda x: dry.loc[x.index].astype(float).rolling(g["dry_up_window"], min_periods=1).sum())
        absorption = {
            "excess_delivery": blended_pct(f, f"_qx20_{side}", c),
            "delivery_weighted_close": blended_pct(f, f"_dwcl_{side}", c),
            "effort_vs_result": blended_pct(f, f"_evr_{side}", c),
            "dry_up_days": (f[f"_dry_{side}"] * g["dry_up_points_per_day"]).clip(0, 100),
            "algo_low_impact": (low_impact_share.astype(float) * 100).where(trail_side.notna()),
        }
        bu = "price_up_oi_up_days_20" if L else "price_down_oi_up_days_20"
        # The app's one RS (market_pulse/relative_strength.py): against the equal-weight F&O market and against peers.
        rs = (blended_pct(f, "rs_market_20", c).fillna(50) + blended_pct(f, "rs_peer_20", c).fillna(50)) / 2
        rs = rs.where(f["rs_market_20"].notna())
        roll = blended_pct(f, "rollover_vs_usual", c)
        prem = f["basis_rank_60d"] if L else 100 - f["basis_rank_60d"]
        l90_tend = f.groupby("symbol", group_keys=False)[["symbol"]].apply(
            lambda x: ((l90_side.loc[x.index] == side) & (l90_q.loc[x.index] == True)).astype(float)  # noqa: E712
            .where(l90_side.loc[x.index].notna()).rolling(10, min_periods=1).mean() * 100)
        sb_same = (f["sb_side"] == side)
        sb_today = f["sb_score"].where(sb_same, 0).where(have_sb)
        strong_same = (f["sb_strong"] & sb_same).astype(float).where(have_sb)
        sb_tend = strong_same.groupby(f["symbol"]).transform(lambda x: x.rolling(sb_n, min_periods=1).mean() * 100)
        sponsorship = {
            "steady_buildup": sb_today,
            "steady_tendency": sb_tend,
            "algo_trail": trail_score.where(trail_side == side, 0).where(trail_side.notna()),
            "last90_tendency": l90_tend,
            "buildup_persistence": blended_pct(f, bu, c),
            "relative_strength": rs if L else 100 - rs,
            "red_day_resilience": blended_pct(f, "red_day_resilience_60d" if L else "green_day_failure_60d", c),
            "rollover_premium": pd.concat([roll, prem], axis=1).mean(axis=1, skipna=True),
            "oi_carried_to_close": pd.Series(np.nan, index=f.index),  # from the 15-minute scans, later
        }
        trap = (f["short_trap_atr"] if L else f["long_trap_atr"])
        held = (f["short_held_share"] if L else f["long_held_share"])
        dtc = (f["short_dtc"] if L else f["long_dtc"])
        f[f"_trapv_{side}"] = trap.clip(lower=0) * held
        trapped = (trap > 0) & (held > 0)
        wall = f["top_call_oi_strike"] if L else f["top_put_oi_strike"]
        near_wall = ((wall - f["close"]) if L else (f["close"] - wall)).between(0, g["option_wall_atr"] * f["atr_14"])
        wall_move = (f["call_wall_change"] > 0) if L else (f["put_floor_change"] < 0)
        f[f"_dtc_{side}"] = dtc.where(trapped)
        fuel = {
            "trapped_opposite": blended_pct(f, f"_trapv_{side}", c).where(f[f"_trapv_{side}"] > 0, 0).where(trap.notna()),
            "days_to_cover": blended_pct(f, f"_dtc_{side}", c).where(trapped, 0).where(trap.notna()),
            "crowding_when_trapped": f["mwpl_used_pct"].clip(0, 100).where(trapped, 0).where(f["mwpl_used_pct"].notna()),
            "option_wall_giving_way": (near_wall.astype(float) * 50 + (near_wall & wall_move).astype(float) * 50).where(wall.notna()),
        }
        f[f"crowded_in_profit_{side}"] = (trap < 0) & (f["mwpl_used_pct"] >= 60)
        edge = f["prior_high_20d"] if L else f["prior_low_20d"]
        broke = (f["close"] > edge) if L else (f["close"] < edge)
        bo = np.where(broke & (f["rvol_20"] >= g["breakout_rvol"]), 100,
                      np.where(broke & (f["rvol_20"] >= g["breakout_partial_rvol"]), 50, 0))
        ds = np.where((f["deliv_rvol_20"] >= c["signals"]["delivery_spike_ratio"]) & agree, 100,
                      np.where((f["deliv_rvol_20"] >= c["signals"]["delivery_spike_partial_ratio"]) & agree, 60, 0))
        want_bu = "price_up_oi_up" if L else "price_down_oi_up"
        oiw = np.where(f["buildup"] == want_bu, np.where(f["oi_chg_1d_pct"] >= g["oi_rising_strong_pct"], 100, 60), 0)
        l90_today = np.where(l90_side.isna(), np.nan, np.where((l90_side == side) & (l90_q == True), 100,  # noqa: E712
                                                               np.where(l90_side == side, l90_score, 0)))
        wb = ((f["call_wall_change"] > 0) if L else (f["put_floor_change"] < 0)).astype(float) * 100
        ignition = {
            "steady_buildup_today": pd.Series(np.where(f["sb_strong"] & sb_same, 100.0,
                                                       0.5 * f["sb_score"].where(sb_same, 0).fillna(0)),
                                              index=f.index).where(have_sb),
            "breakout_on_rvol": pd.Series(bo, index=f.index, dtype=float).where(edge.notna()),
            "delivery_spike": pd.Series(ds, index=f.index, dtype=float).where(f["deliv_rvol_20"].notna()),
            "oi_rising_with_price": pd.Series(oiw, index=f.index, dtype=float).where(f["buildup"].notna() | f["oi_chg_1d_pct"].notna()),
            "last90_same_side": pd.Series(l90_today, index=f.index, dtype=float),
            "call_wall_bought_back": wb.where((f["call_wall_change"] if L else f["put_floor_change"]).notna()),
        }
        out[side] = {"energy": energy, "absorption": absorption, "sponsorship": sponsorship, "fuel": fuel,
                     "ignition": ignition}
        f[f"_first_{side}"] = f["first_price_up_oi_up" if L else "first_price_down_oi_up"].fillna(False)
        f[f"_trail_block_{side}"] = (trail_conf == True) & (trail_side.notna()) & (trail_side != side)  # noqa: E712
    return out


def score(f: pd.DataFrame, c: dict, R: dict) -> pd.DataFrame:
    """Ingredients and conviction for both sides; writes columns <ingredient>_<side> and conviction_<side>."""
    w = c["ingredients"]
    for side in SIDES:
        ing_scores = {}
        for ing, parts in R[side].items():
            sc, _ = wmean(parts, w[ing])
            if ing == "ignition":
                sc = (sc + f[f"_first_{side}"].astype(float) * w["first_bonus_points"]).clip(0, 100)
            f[f"{ing}_{side}"] = sc
            ing_scores[ing] = sc
        f[f"conviction_{side}"], _ = wmean(ing_scores, w["blend"])
        # Rank against eligible readings from the same session and earlier sessions.
        f[f"conviction_raw_{side}"] = f[f"conviction_{side}"]
        values = f[f"conviction_{side}"]
        eligible = f["eligible"] if "eligible" in f else pd.Series(True, index=f.index)
        past = []
        ranks = pd.Series(np.nan, index=f.index)
        for _, group in values[eligible & values.notna()].groupby(f["trade_date"], sort=True):
            past.extend(group.tolist())
            ordered = np.sort(past)
            left = ordered.searchsorted(group.to_numpy(), side="left")
            right = ordered.searchsorted(group.to_numpy(), side="right")
            ranks.loc[group.index] = 50.0 * (left + right + 1) / len(ordered)
        f[f"conviction_rank_{side}"] = ranks
    return f


# ----------------------------------------------------------------------------- phases
def phases(f: pd.DataFrame, c: dict) -> pd.DataFrame:
    ph = c["phases"]

    def per(g):
        g = g.copy()
        g["base_today"] = g["base_range_ok"].fillna(False) & (g["energy_long"] >= ph["base_energy_min"])
        run = g["base_today"].astype(int)
        g["base_days"] = run.groupby((run != run.shift()).cumsum()).cumsum() * run
        r20, d20 = g["rvol_20"], g["deliv_rvol_20"]
        g["ign_up"] = (g["close"] > g["prior_high_20d"]) & (r20 >= ph["ignition_rvol"]) & (
            (d20 >= c["signals"]["delivery_spike_ratio"]) | (g["buildup"] == "price_up_oi_up"))
        g["ign_dn"] = (g["close"] < g["prior_low_20d"]) & (r20 >= ph["ignition_rvol"]) & (
            (d20 >= c["signals"]["delivery_spike_ratio"]) | (g["buildup"] == "price_down_oi_up"))
        k = ph["shakeout_reclaim_days"]
        below = (g["close"] < g["prior_low_20d"]) & (d20 < 1)
        above = (g["close"] > g["prior_high_20d"]) & (d20 < 1)
        g["shake_low"] = np.nan
        g["shake_up"] = False
        g["shake_dn"] = False
        lows, closes, base_lo, base_hi = g["low"].values, g["close"].values, g["prior_low_20d"].values, g["prior_high_20d"].values
        hi = g["high"].values
        su, sd, sl = np.zeros(len(g), bool), np.zeros(len(g), bool), np.full(len(g), np.nan)
        bl, bh = np.full(len(g), np.nan), np.full(len(g), np.nan)
        b_arr, a_arr = below.values, above.values
        for i in range(len(g)):
            for lag in range(1, k + 1):
                j = i - lag
                if j < 0:
                    break
                if b_arr[j] and closes[i] > base_lo[j] and not (closes[i - 1] > base_lo[j] if i - 1 > j else False):
                    su[i], sl[i], bl[i], bh[i] = True, np.nanmin(lows[j:i + 1]), base_lo[j], base_hi[j]
                    break
                if a_arr[j] and closes[i] < base_hi[j] and not (closes[i - 1] < base_hi[j] if i - 1 > j else False):
                    sd[i], sl[i], bl[i], bh[i] = True, np.nanmax(hi[j:i + 1]), base_lo[j], base_hi[j]
                    break
        g["shake_up"], g["shake_dn"], g["shake_extreme"], g["shake_base_lo"], g["shake_base_hi"] = su, sd, sl, bl, bh
        sma_up = g["sma_20"] > g["sma_20"].shift(ph["sma_rising_days"])
        hl = g["low"].rolling(5, min_periods=5).min() > g["low"].shift(5).rolling(5, min_periods=5).min()
        lh = g["high"].rolling(5, min_periods=5).max() < g["high"].shift(5).rolling(5, min_periods=5).max()
        n = ph["markup_ignition_lookback"]
        g["markup"] = (g["close"] > g["sma_20"]) & sma_up & hl & (g["ign_up"].astype(float).rolling(n, min_periods=1).max() > 0)
        g["markdown"] = (g["close"] < g["sma_20"]) & ~sma_up & lh & (g["ign_dn"].astype(float).rolling(n, min_periods=1).max() > 0)
        rs5 = g["rs_market_5"]  # 5-session RS against the equal-weight F&O market
        g["distribution"] = ((g["dist_to_high_60d_pct"] <= ph["distribution_near_high_pct"])
                             & (g["evr_rank_60d"] >= ph["distribution_evr_rank"])
                             & (g["close_location"].rolling(5, min_periods=3).mean() < ph["distribution_weak_close"])
                             & (g["price_down_oi_up_days_20"] >= g["price_up_oi_up_days_20"]) & (rs5 < 0))
        return g
    f = per_symbol(f, per)
    f["phase"] = np.select(
        [f.ign_up, f.ign_dn, f.shake_up, f.shake_dn, f.distribution, f.markup, f.markdown, f.base_today],
        ["ignition", "ignition", "shakeout", "shakeout", "distribution", "markup", "markdown", "base"], default="none")
    f["direction"] = np.select(
        [f.ign_up | f.shake_up | f.markup, f.ign_dn | f.shake_dn | f.markdown | f.distribution],
        ["up", "down"], default="none")
    return f


# ----------------------------------------------------------------------------- playbooks
def playbook_rows(f: pd.DataFrame, c: dict, only_date=None) -> pd.DataFrame:
    """Every (day, stock, side, playbook) that is a setup or a trigger, with its plan levels.
    only_date: look at that day only (the intraday engine); earlier days are still read as history."""
    pb = c["playbooks"]
    rows = []
    f = f.sort_values(["symbol", "trade_date"])
    for sym, g in f.groupby("symbol", sort=False):
        g = g.reset_index(drop=True)
        for i in range(len(g)):
            if only_date is not None and g.at[i, "trade_date"] != only_date:
                continue
            r = g.iloc[i]
            if not r.get("eligible", True):
                continue
            p = g.iloc[i - 1] if i > 0 else None
            atr = r["atr_14"]
            if not (isinstance(atr, float) and atr > 0):
                continue
            for side in SIDES:
                L = side == "long"
                sgn = 1 if L else -1
                absn, spon = r[f"absorption_{side}"], r[f"sponsorship_{side}"]
                # 1. coiled breakout
                cb = pb["coiled_breakout"]
                bh, bl = r["prior_high_20d"], r["prior_low_20d"]
                if p is not None and pd.notna(bh) and pd.notna(bl):
                    setup_prev = (p["base_days"] >= cb["base_min_sessions"] and p[f"absorption_{side}"] >= cb["absorption_min"]
                                  and p[f"sponsorship_{side}"] >= cb["sponsorship_min"])
                    trig = r["ign_up"] if L else r["ign_dn"]
                    height = bh - bl
                    mid = (bh + bl) / 2
                    if setup_prev and trig:
                        stop = mid - sgn * cb["stop_atr_buffer"] * atr
                        tgt = (bh + height) if L else (bl - height)
                        rows.append(_row(r, side, "coiled_breakout", "triggered", stop, tgt, None, cb["time_stop_sessions"],
                                         flags={"low_absorption": bool(absn < c["judgement"]["low_absorption_for_breakout"])}))
                setup_now = (r["base_days"] >= cb["base_min_sessions"] and absn >= cb["absorption_min"] and spon >= cb["sponsorship_min"])
                if setup_now and not (r["ign_up"] if L else r["ign_dn"]) and pd.notna(r["high_20d"]):
                    lvl = r["high_20d"] if L else r["low_20d"]
                    rows.append(_row(r, side, "coiled_breakout", "setup", None, None, None, cb["time_stop_sessions"],
                                     trigger=f"close {'above' if L else 'below'} {lvl:,.2f} on {cb.get('rvol', c['phases']['ignition_rvol']):.0f}x volume "
                                             f"(at least {c['phases']['ignition_rvol'] * (r['vol_avg_20'] or 0):,.0f} shares), with a delivery spike or "
                                             f"{'long' if L else 'short'} build-up"))
                # 2. shakeout reclaim
                sr = pb["shakeout_reclaim"]
                trig = r["shake_up"] if L else r["shake_dn"]
                if trig and p is not None and p[f"absorption_{side}"] >= sr["absorption_min"] and pd.notna(r["oi_chg_1d_pct"]) \
                        and abs(r["oi_chg_1d_pct"]) <= sr["oi_steady_max_pct"]:
                    ext = r["shake_extreme"]
                    b_hi, b_lo = r["shake_base_hi"], r["shake_base_lo"]
                    stop = ext - sgn * sr["stop_atr_buffer"] * atr
                    t1 = b_hi if L else b_lo
                    t2 = (b_hi + (b_hi - b_lo)) if L else (b_lo - (b_hi - b_lo))
                    if (t1 - r["close"]) * sgn <= 0:
                        t1 = t2
                    rows.append(_row(r, side, "shakeout_reclaim", "triggered", stop, t1, t2, sr["time_stop_sessions"]))
                broke_base = (r["close"] < bl) if L else (r["close"] > bh)
                if (pd.notna(bl) and broke_base and r["deliv_rvol_20"] < 1 and absn >= sr["absorption_min"]
                        and r["base_range_ok"] if pd.notna(r["base_range_ok"]) else False):
                    lvl = bl if L else bh
                    rows.append(_row(r, side, "shakeout_reclaim", "setup", None, None, None, sr["time_stop_sessions"],
                                     trigger=f"close back {'above' if L else 'below'} {lvl:,.2f} within "
                                             f"{c['phases']['shakeout_reclaim_days']} sessions, with OI steady"))
                # 3. trapped squeeze (long = trapped shorts; short = trapped longs)
                sq = pb["trapped_short_squeeze"]
                trap, held, dtcr = ((r["short_trap_atr"], r["short_held_share"], r["short_dtc_rank"]) if L else
                                    (r["long_trap_atr"], r["long_held_share"], r["long_dtc_rank"]))
                ptrap = None
                if p is not None:
                    ptrap = ((p["short_trap_atr"], p["short_held_share"], p["short_dtc_rank"]) if L else
                             (p["long_trap_atr"], p["long_held_share"], p["long_dtc_rank"]))

                def sq_ok(t):
                    return t is not None and all(pd.notna(x) for x in t) and t[0] >= sq["min_atr_in_profit"] \
                        and t[1] >= sq["min_oi_still_open"] and t[2] >= sq["dtc_top_rank"]
                swing = r["swing_high_10d"] if L else r["swing_low_10d"]
                if sq_ok(ptrap) and pd.notna(swing):
                    trig = ((r["close"] > swing) if L else (r["close"] < swing)) and r["rvol_20"] >= sq["trigger_rvol"] \
                        and pd.notna(r["oi_chg_1d_pct"]) and r["oi_chg_1d_pct"] < 0
                    if trig:
                        stop = r["low"] if L else r["high"]
                        t1 = r["close"] + sgn * sq["target_atr_low"] * atr
                        hi3 = r["close"] + sgn * sq["target_atr_high"] * atr
                        prior = r["high_60d"] if L else r["low_60d"]
                        t2 = prior if pd.notna(prior) and (prior - t1) * sgn > 0 and (hi3 - prior) * sgn >= 0 else hi3
                        rows.append(_row(r, side, "trapped_short_squeeze", "triggered", stop, t1, t2, sq["time_stop_sessions"]))
                if sq_ok((trap, held, dtcr)) and pd.notna(swing):
                    rows.append(_row(r, side, "trapped_short_squeeze", "setup", None, None, None, sq["time_stop_sessions"],
                                     trigger=f"close {'above' if L else 'below'} {swing:,.2f} on {sq['trigger_rvol']}x volume "
                                             f"while OI starts falling (the trapped {'shorts' if L else 'longs'} covering)"))
                # 4. markup pullback
                mp = pb["markup_pullback"]
                lb = mp["dip_lookback"]
                if i >= lb + 1:
                    win = g.iloc[i - lb:i]      # the dip sessions before today
                    trend = bool(g.iloc[max(0, i - lb - 5):i]["markup" if L else "markdown"].any())
                    tol = mp["dip_tolerance_pct"] / 100
                    dipped = win[((win["low"] <= win["sma_20"] * (1 + tol)) if L else (win["high"] >= win["sma_20"] * (1 - tol)))
                                 & (win["rvol_20"] < mp["low_volume_ratio"]) & (win["deliv_rvol_20"] < mp["low_volume_ratio"])
                                 & (win["oi_chg_1d_pct"].abs() <= mp["oi_steady_max_pct"])]
                    if trend and len(dipped):
                        trig = (r["close"] > p["high"]) if L else (r["close"] < p["low"])
                        if trig:
                            ext = dipped["low"].min() if L else dipped["high"].max()
                            stop = ext - sgn * mp["stop_atr_buffer"] * atr
                            tgt = g.iloc[max(0, i - 20):i]["high"].max() if L else g.iloc[max(0, i - 20):i]["low"].min()
                            rows.append(_row(r, side, "markup_pullback", "triggered", stop, tgt, None, mp["time_stop_sessions"],
                                             flags={"then_trail": True}))
                trend_now = bool(g.iloc[max(0, i - 5):i + 1]["markup" if L else "markdown"].any())
                tol = mp["dip_tolerance_pct"] / 100
                dip_now = ((r["low"] <= r["sma_20"] * (1 + tol)) if L else (r["high"] >= r["sma_20"] * (1 - tol))) \
                    and r["rvol_20"] < mp["low_volume_ratio"] and (r["deliv_rvol_20"] or 9) < mp["low_volume_ratio"]
                if trend_now and dip_now:
                    lvl = r["high"] if L else r["low"]
                    rows.append(_row(r, side, "markup_pullback", "setup", None, None, None, mp["time_stop_sessions"],
                                     trigger=f"close {'above' if L else 'below'} {lvl:,.2f} (today's {'high' if L else 'low'}), "
                                             f"or a Last 90 {'long' if L else 'short'} signal"))
                # 5. steady build-up (Module 3): OI added in above-average slices all day, OV good, price agreeing
                sbp = pb.get("steady_buildup")
                sb_here = sbp is not None and r.get("sb_side") == side and pd.notna(r.get("sb_score"))
                if sb_here and bool(r.get("sb_strong")) and r["sb_score"] >= sbp["min_score"]:
                    vw = r.get("vwap")
                    pc = p["close"] if p is not None else None
                    conf = pc is not None and (r["close"] - pc) * sgn > 0 and (pd.isna(vw) or (r["close"] - vw) * sgn > 0)
                    if conf:
                        ext = r["low"] if L else r["high"]
                        stop = ext - sgn * sbp["stop_atr_buffer"] * atr
                        capped = abs(r["close"] - stop) > sbp["max_stop_atr"] * atr
                        if capped:
                            stop = r["close"] - sgn * sbp["max_stop_atr"] * atr
                        tgt = r["close"] + sgn * sbp["target_atr"] * atr
                        rows.append(_row(r, side, "steady_buildup", "triggered", stop, tgt, None, sbp["time_stop_sessions"],
                                         flags={"stop_capped_at_atr": bool(capped), "steady_score": float(r["sb_score"])}))
                elif sb_here and r["sb_score"] >= 50:
                    rows.append(_row(r, side, "steady_buildup", "setup", None, None, None, sbp["time_stop_sessions"],
                                     trigger=f"the steady OI build-up (score {r['sb_score']:.0f}) turns strong: at least "
                                             f"{c['steady_buildup']['min_candles']} above-average candles making "
                                             f"{c['steady_buildup']['min_share']:.0%}+ of the day, OV at or above its usual "
                                             f"level, score {sbp['min_score']}+, with the price {'above' if L else 'below'} "
                                             f"VWAP and the previous close"))
    return pd.DataFrame(rows)


def _row(r, side, playbook, stage, stop, t1, t2, tstop, trigger=None, flags=None) -> dict:
    return {"trade_date": r["trade_date"], "symbol": r["symbol"], "side": side, "playbook": playbook, "stage": stage,
            "entry": float(r["close"]), "stop": stop, "target1": t1, "target2": t2, "time_stop_sessions": tstop,
            "trigger_text": trigger, "flags": json.dumps(flags or {}), "atr": float(r["atr_14"])}


# ----------------------------------------------------------------------------- gate: tide, vetoes, judgement
def gate(cands: pd.DataFrame, f: pd.DataFrame, tide: pd.DataFrame, c: dict, results: pd.DataFrame | None) -> pd.DataFrame:
    v = c["vetoes"]
    j = c["judgement"]
    fi = f.set_index(["trade_date", "symbol"])
    ti = tide.set_index("trade_date")
    out = []
    for _, k in cands.iterrows():
        r = fi.loc[(k["trade_date"], k["symbol"])]
        side = k["side"]
        L = side == "long"
        reasons, notes = [], []
        if r["rvol_20"] > v["cooked_volume_ratio"] and (r["deliv_rvol_20"] if pd.notna(r["deliv_rvol_20"]) else 9) < v["cooked_delivery_ratio"]:
            reasons.append("cooked data: volume over 3x normal with delivery below normal")
        c5 = f"{'up' if L else 'down'}"
        move5 = r["ret_5d_pct"] / r["atr_14_pct"] * (1 if L else -1) if pd.notna(r["ret_5d_pct"]) and r["atr_14_pct"] else np.nan
        if L and move5 > v["pump_move_atr_5d"] and bool(r["deliv_pct_falling"]) and (r["fut_turnover_rank"] or 100) <= v["pump_thin_turnover_rank"]:
            reasons.append(f"cooked data: price {c5} more than {v['pump_move_atr_5d']} ATR in 5 days on falling delivery in a thin stock")
        ban_key = "in_ban" if k.get("intraday_entry", False) else "in_ban_next"
        if pd.notna(r.get(ban_key)) and bool(r.get(ban_key)):
            reasons.append("F&O ban or no fresh positions for the planned entry")
        if pd.isna(r["fut_turnover_avg_cr"]) or r["fut_turnover_avg_cr"] < v["min_avg_futures_turnover_cr"]:
            reasons.append(f"futures liquidity below Rs {v['min_avg_futures_turnover_cr']} cr a day")
        if results is None:
            notes.append("results date not checked: no results calendar yet")
        else:
            hit = results[(results.symbol == k["symbol"]) & (results.result_date > k["trade_date"]) &
                          (results.result_date <= k["trade_date"] + dt.timedelta(days=int(math.ceil((k["time_stop_sessions"] or 10) * 7 / 5)) + 1))]
            if len(hit):
                reasons.append(f"results on {hit.result_date.iloc[0]} inside the holding window")
        both = r["conviction_long"] >= j["conflict_both_sides_min"] and r["conviction_short"] >= j["conflict_both_sides_min"]
        if both:
            reasons.append("conflict: strong cases on both sides, wait")
        rs_pct = r.get("rs_rank_all", np.nan)
        if L and r["absorption_long"] >= j["conflict_absorption_min"] and pd.notna(rs_pct) and rs_pct <= j["conflict_rs_max_pct"]:
            reasons.append("conflict: strong absorption but relative strength collapsing, wait")
        if not L and r["absorption_short"] >= j["conflict_absorption_min"] and pd.notna(rs_pct) and rs_pct >= 100 - j["conflict_rs_max_pct"]:
            reasons.append("conflict: strong distribution but relative strength rising, wait")
        if bool(r.get(f"_trail_block_{side}", False)):
            reasons.append("block rule: a confirmed Algo Trail on the other side")
        wk = r.get("weekly_category")
        if isinstance(wk, str):
            against = wk in (("Bearish", "Strong bearish") if L else ("Bullish", "Strong bullish"))
            if against and k["playbook"] in c["intraday_engine"]["weekly_against_veto_playbooks"]:
                reasons.append(f"the weekly picture is against this side ({wk})")
            elif against:
                notes.append(f"the weekly picture is {wk}: this trade goes against last week")
        if bool(r.get(f"crowded_in_profit_{side}", False)):
            notes.append("crowded and in profit on the other side: that crowd is a risk, not fuel")
        if bool(r.get("arbitrage_day", False)):
            notes.append("arbitrage discount applied to today's delivery (flat price, rising OI, rich premium)")
        t = ti.loc[k["trade_date"]] if k["trade_date"] in ti.index else None
        tide_s = t["tide"] if t is not None and isinstance(t["tide"], str) else "neutral"
        thr = float(t[f"{side}_threshold"]) if t is not None else float(c["tide"]["thresholds"]["neutral"][side])
        out.append({"veto": "; ".join(reasons) or None, "notes": "; ".join(notes) or None, "tide": tide_s,
                    "side_threshold": thr, "conviction": r[f"conviction_rank_{side}"],
                    "conviction_raw": r[f"conviction_raw_{side}"],
                    **{ing: r[f"{ing}_{side}"] for ing in ("energy", "absorption", "sponsorship", "fuel", "ignition")},
                    "phase": r["phase"], "sector": r.get("tv_sector"), "lot_size": r.get("lot_size")})
    res = pd.concat([cands.reset_index(drop=True), pd.DataFrame(out)], axis=1)
    for col in ("veto", "notes", "trigger_text"):  # keep "nothing" as None, never NaN
        res[col] = res[col].astype(object).where(res[col].notna(), None)
    return res


def band_of(x: float, bands: list) -> str:
    for lo, hi in zip(bands[:-1], bands[1:]):
        if pd.notna(x) and lo <= x < hi:
            return f"{lo}-{min(hi, 100)}"
    return "unknown"


# ----------------------------------------------------------------------------- outcomes and odds
def play_forward(trig: pd.DataFrame, f: pd.DataFrame, c: dict) -> pd.DataFrame:
    """Each past trigger, entered at the next session's open, then followed on daily bars."""
    o = c["odds"]
    by = {s: g.sort_values("trade_date").reset_index(drop=True) for s, g in f.groupby("symbol")}
    res = []
    for _, k in trig.iterrows():
        g = by[k["symbol"]]
        idx = g.index[g.trade_date == k["trade_date"]]
        if not len(idx) or pd.isna(k["stop"]) or pd.isna(k["target1"]):
            continue
        i = int(idx[0])
        L = k["side"] == "long"
        stop, tgt = float(k["stop"]), float(k["target1"])
        n = int(k["time_stop_sessions"])
        fut = g.iloc[i + 1:i + 1 + n]
        result, exit_p, exit_d, held = "open", None, None, 0
        if len(fut):
            entry = float(fut.iloc[0]["open"])
        else:
            entry = float(k["entry"])
        direction = 1 if L else -1
        risk = (entry - stop) * direction
        if len(fut) and (not np.isfinite(entry) or risk <= 0 or (tgt - entry) * direction <= 0):
            result, exit_d = "unfilled", fut.iloc[0]["trade_date"]
            entry = None
        elif len(fut):
            for m, (_, b) in enumerate(fut.iterrows(), start=1):
                hit_s = (b["low"] <= stop) if L else (b["high"] >= stop)
                hit_t = (b["high"] >= tgt) if L else (b["low"] <= tgt)
                if (b["open"] - stop) * direction <= 0:
                    result, exit_p = "loss", float(b["open"])
                elif (b["open"] - tgt) * direction >= 0:
                    result, exit_p = "win", float(b["open"])
                elif hit_s and hit_t:
                    result, exit_p = ("loss", stop) if o["same_day_stop_and_target"] == "loss" else ("win", tgt)
                elif hit_s:
                    result, exit_p = "loss", (min(stop, b["open"]) if L else max(stop, b["open"]))
                elif hit_t:
                    result, exit_p = "win", tgt
                if result != "open":
                    exit_d, held = b["trade_date"], m
                    break
            if result == "open" and len(fut) == n:
                result, exit_p, exit_d, held = "timeout", float(fut.iloc[-1]["close"]), fut.iloc[-1]["trade_date"], n
        r_mult = None
        if exit_p is not None and risk > 0:
            r_mult = ((exit_p - entry) if L else (entry - exit_p)) / risk
        res.append({"signal_date": k["trade_date"], "symbol": k["symbol"], "side": k["side"], "playbook": k["playbook"],
                    "tide": k["tide"], "score_band": band_of(k["conviction"], o["score_bands"]),
                    "conviction": k["conviction"], "entry": entry, "stop": stop, "target": tgt,
                    "time_stop_sessions": n, "exit_date": exit_d, "exit_price": exit_p, "result": result,
                    "r_multiple": r_mult, "sessions_held": held})
    return pd.DataFrame(res)


def odds_table(outc: pd.DataFrame, as_of, c: dict) -> pd.DataFrame:
    o = c["odds"]
    k, z = o["prior_strength"], o["range_z_80"]
    done = outc[outc.result.isin(["win", "loss", "timeout"])] if len(outc) else outc
    if len(done) and "exit_date" in done:
        done = done[pd.to_datetime(done["exit_date"]) <= pd.Timestamp(as_of)]
    rows = []
    if not len(done):
        return pd.DataFrame(columns=["as_of", "playbook", "side", "tide", "score_band", "cases", "wins", "timeouts",
                                     "playbook_cases", "playbook_rate", "p", "p_low", "p_high", "provisional"])
    for (pbk, side), g in done.groupby(["playbook", "side"]):
        n_all, w_all = len(g), int((g.result == "win").sum())
        rate = w_all / n_all
        for (tide, band), b in g.groupby(["tide", "score_band"]):
            n, w = len(b), int((b.result == "win").sum())
            p = (w + k * rate) / (n + k)
            half = z * math.sqrt(max(p * (1 - p), 1e-9) / (n + k))
            rows.append({"as_of": as_of, "playbook": pbk, "side": side, "tide": tide, "score_band": band, "cases": n,
                         "wins": w, "timeouts": int((b.result == "timeout").sum()), "playbook_cases": n_all,
                         "playbook_rate": rate, "p": p, "p_low": max(0.0, p - half), "p_high": min(1.0, p + half),
                         "provisional": n_all < o["min_cases_for_proven"]})
        rows.append({"as_of": as_of, "playbook": pbk, "side": side, "tide": "all", "score_band": "all", "cases": n_all,
                     "wins": w_all, "timeouts": int((g.result == "timeout").sum()), "playbook_cases": n_all,
                     "playbook_rate": rate, "p": rate,
                     "p_low": max(0.0, rate - z * math.sqrt(max(rate * (1 - rate), 1e-9) / max(n_all, 1))),
                     "p_high": min(1.0, rate + z * math.sqrt(max(rate * (1 - rate), 1e-9) / max(n_all, 1))),
                     "provisional": n_all < o["min_cases_for_proven"]})
    return pd.DataFrame(rows)


def lookup_odds(odds: pd.DataFrame, playbook, side, tide, band, c: dict) -> dict:
    k, z = c["odds"]["prior_strength"], c["odds"]["range_z_80"]
    base = odds[(odds.playbook == playbook) & (odds.side == side) & (odds.tide == "all")]
    if not len(base):
        return {"p": None, "p_low": None, "p_high": None, "cases": 0, "playbook_cases": 0, "playbook_rate": None,
                "provisional": True, "bucket_cases": 0, "bucket_wins": 0}
    rate, n_all = float(base.p.iloc[0]), int(base.cases.iloc[0])
    b = odds[(odds.playbook == playbook) & (odds.side == side) & (odds.tide == tide) & (odds.score_band == band)]
    n, w = (int(b.cases.iloc[0]), int(b.wins.iloc[0])) if len(b) else (0, 0)
    p = (w + k * rate) / (n + k)
    half = z * math.sqrt(max(p * (1 - p), 1e-9) / (n + k))
    return {"p": p, "p_low": max(0.0, p - half), "p_high": min(1.0, p + half), "cases": n, "bucket_cases": n,
            "bucket_wins": w, "playbook_cases": n_all, "playbook_rate": rate,
            "provisional": n_all < c["odds"]["min_cases_for_proven"]}


# ----------------------------------------------------------------------------- decision and size
def decide(trig: pd.DataFrame, odds: pd.DataFrame, open_trades: list, c: dict) -> pd.DataFrame:
    o, sz = c["odds"], c["sizing"]
    cap = sz.get("capital_rupees")
    rows = []
    for _, k in trig.iterrows():
        L = k["side"] == "long"
        entry, stop, t1 = float(k["entry"]), k["stop"], k["target1"]
        risk = (entry - stop) if L else (stop - entry)
        reward = (t1 - entry) if L else (entry - t1)
        band = band_of(k["conviction"], o["score_bands"])
        od = lookup_odds(odds, k["playbook"], k["side"], k["tide"], band, c)
        rr = reward / risk if risk and risk > 0 else None
        ev = passes = None
        why_reject = []
        if k["veto"]:
            why_reject.append(k["veto"])
        if not (pd.notna(k["conviction"]) and k["conviction"] >= k["side_threshold"]):
            why_reject.append(f"conviction {k['conviction']:.0f} is below the {k['tide'].replace('_', '-')} bar of {k['side_threshold']:.0f}")
        if rr is None or rr <= 0:
            why_reject.append("the target is not beyond the entry, or the stop is on the wrong side")
        if od["p"] is None:
            why_reject.append("no past cases of this playbook yet: odds unknown")
        if rr and rr > 0 and od["p"] is not None:
            ev = od["p"] * rr - (1 - od["p"])           # gross: costs belong to the backtest (backtest/costs.py)
            passes = ev >= o["min_expected_value_r"] and od["p_low"] > 1 / (1 + rr)
            if not passes:
                why_reject.append(f"expected value {ev:+.2f}R or the low end of the range ({od['p_low']:.0%}) "
                                  f"does not beat {1 / (1 + rr):.0%}")
        rows.append({**k.to_dict(), "score_band": band, "risk_per_share": risk if risk and risk > 0 else None, "rr": rr,
                     **{x: od[x] for x in ("p", "p_low", "p_high", "playbook_rate", "provisional")},
                     "cases": od["bucket_cases"], "bucket_wins": od["bucket_wins"], "playbook_cases": od["playbook_cases"],
                     "ev_r": ev, "passes": bool(passes) and not why_reject, "reject_reason": "; ".join(why_reject) or None})
    d = pd.DataFrame(rows)
    if not len(d):
        return d
    # size and the portfolio caps, best expected value first
    d = d.sort_values("ev_r", ascending=False, na_position="last").reset_index(drop=True)
    used_risk = sum(t.get("risk_rupees") or 0 for t in open_trades)
    per_sector = {}
    for t in open_trades:
        per_sector[t.get("sector")] = per_sector.get(t.get("sector"), 0) + 1
    d["lots"], d["risk_rupees"], d["decision"] = None, None, None
    for i, k in d.iterrows():
        if not k["passes"]:
            d.at[i, "decision"] = "rejected"
            continue
        if per_sector.get(k["sector"], 0) >= sz["max_per_sector"]:
            d.at[i, "decision"], d.at[i, "reject_reason"] = "rejected", f"already {sz['max_per_sector']} stocks in {k['sector']}"
            continue
        if not cap:
            d.at[i, "decision"] = "act"
            per_sector[k["sector"]] = per_sector.get(k["sector"], 0) + 1
            continue
        scale = sz["swing_scale_min"] + (k["ev_r"] - o["min_expected_value_r"]) / (
            sz["swing_ev_for_max_scale"] - o["min_expected_value_r"]) * (sz["swing_scale_max"] - sz["swing_scale_min"])
        scale = min(max(scale, sz["swing_scale_min"]), sz["swing_scale_max"])
        pct = min(sz["swing_risk_pct"] * scale, sz["swing_risk_cap_pct"])
        budget = cap * pct / 100
        lot = k["lot_size"] or 0
        lots = int(budget // (k["risk_per_share"] * lot)) if lot else 0
        if lots < 1:
            d.at[i, "decision"], d.at[i, "reject_reason"] = "rejected", "one lot already breaks the risk limit"
            continue
        risk_r = lots * lot * k["risk_per_share"]
        if used_risk + risk_r > cap * sz["total_open_risk_cap_pct"] / 100:
            d.at[i, "decision"], d.at[i, "reject_reason"] = "rejected", f"total open risk would pass {sz['total_open_risk_cap_pct']}%"
            continue
        used_risk += risk_r
        per_sector[k["sector"]] = per_sector.get(k["sector"], 0) + 1
        d.at[i, "lots"], d.at[i, "risk_rupees"], d.at[i, "decision"] = lots, risk_r, "act"
    return d


NAMES = {"coiled_breakout": "Coiled breakout", "shakeout_reclaim": "Shakeout reclaim",
         "trapped_short_squeeze": "Trapped-short squeeze", "markup_pullback": "Markup pullback",
         "steady_buildup": "Steady long build-up"}
MIRROR = {"coiled_breakout": "Coiled breakdown", "shakeout_reclaim": "Upthrust failure",
          "trapped_short_squeeze": "Trapped-long squeeze", "markup_pullback": "Markdown rally",
          "steady_buildup": "Steady short build-up"}


def playbook_name(pb, side):
    return (NAMES if side == "long" else MIRROR).get(pb, pb)


def why_chain(k: dict, R: dict | None) -> dict:
    """The 'why' chain: base rate -> this bucket -> probability, plus the evidence and the notes."""
    parts = []
    if k.get("playbook_rate") is not None:
        parts.append(f"base rate {k['playbook_rate']:.0%} ({playbook_name(k['playbook'], k['side'])}, "
                     f"{k['playbook_cases']} past cases)")
        if k.get("p") is not None:
            delta = k["p"] - k["playbook_rate"]
            parts.append(f"{k['tide'].replace('_', '-')} tide and score {k['score_band']}: "
                         f"{k.get('bucket_wins', 0)} wins in {k['cases']} cases, {delta * 100:+.0f}")
            parts.append(f"giving {k['p']:.0%} (range {k['p_low']:.0%}-{k['p_high']:.0%})")
    ev = [f"{ing.title()} {k[ing]:.0f}" for ing in ("energy", "absorption", "sponsorship", "fuel", "ignition")
          if pd.notna(k.get(ing))]
    return {"odds": "; ".join(parts) or "no past cases yet", "evidence": ", ".join(ev), "notes": k.get("notes"),
            "readings": R}


# ----------------------------------------------------------------------------- open trades
def read_journal(con) -> list[dict]:
    result = con.execute("SELECT * FROM strategy.open_trade ORDER BY trade_id")
    columns = [column[0] for column in result.description]
    return [dict(zip(columns, row)) for row in result.fetchall()]


def review_open(trades: list, f: pd.DataFrame, as_of, c: dict) -> list:
    last = f[f.trade_date == as_of].set_index("symbol")
    out = []
    for t in trades:
        if t.get("status") != "open":
            continue
        s = t["symbol"]
        r = last.loc[s] if s in last.index else None
        msgs = []
        L = t["side"] == "long"
        if r is not None:
            if t.get("stop") is not None and ((r["close"] <= t["stop"]) if L else (r["close"] >= t["stop"])):
                msgs.append(f"close {r['close']:.2f} is beyond the stop {t['stop']:.2f}: exit")
            if t.get("target") is not None and ((r["high"] >= t["target"]) if L else (r["low"] <= t["target"])):
                msgs.append(f"target {t['target']:.2f} touched today")
            opp = "short" if L else "long"
            if r[f"conviction_rank_{opp}"] >= c["alerts"]["evidence_flip_conviction"]:
                msgs.append(f"evidence flipped: the {opp} case ranks {r[f'conviction_rank_{opp}']:.0f}")
            if (r["direction"] == "down") if L else (r["direction"] == "up"):
                msgs.append(f"phase now {r['phase']} ({r['direction']})")
        risk = abs((t.get("entry_price") or 0) - (t.get("stop") or 0)) * (t.get("lots") or 0) * (
            (r["lot_size"] if r is not None and pd.notna(r.get("lot_size")) else 0))
        out.append({**t, "last_close": None if r is None else float(r["close"]), "messages": msgs,
                    "alert": any("beyond the stop" in m or "flipped" in m for m in msgs),
                    "sector": None if r is None else r.get("tv_sector"), "risk_rupees": risk})
    return out
