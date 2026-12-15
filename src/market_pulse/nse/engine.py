"""The Market Pulse short-term strategy engine (STRATEGY_SPEC.md), on end-of-day data.

Stages: gate (tide, vetoes) -> setup (phase, playbook, levels) -> evidence (four ingredients, conviction)
-> odds and payoff (past cases, shrinkage, R:R, expected value) -> decision, size and the three buckets.
Every number comes from strategy_config.json. A reading with no data is NULL and its weight is shared out.

Cash is the execution instrument; futures data is evidence only (plan B2, 15 Dec 2026). The F&O ban and thin futures
turnover are futures flags on a candidate, never cash vetoes. Every candidate has one of four states (STATES), and
sizing or portfolio limits never remove one: they only decide whether a qualified candidate gets a hypothetical
whole-share cash execution (`execute`).
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from . import execution as X
from .common import cfg, log
from .signals import own_rank, per_symbol
from .. import stats

SIDES = ("long", "short")
# Fuel (the "trapped" side's cost basis, days to cover, crowding), the trapped-short squeeze, Algo Trail and the Last 90
# lens were removed on 15 Dec 2026 (tracker 19): the data cannot identify who is trapped or which flow is an algorithm,
# and nothing wrote the two intraday tables, so those readings were always empty.
INGREDIENTS = ("energy", "absorption", "sponsorship", "ignition")

# Plan B2: nested candidate states, each candidate in the furthest one it reached.
#   observed      every candidate, with the reasons it fell short
#   qualified     passes every analytical test (no cash veto, conviction, reward to risk, odds, expected value)
#   hypothetical  qualified and given a whole-share cash size inside the capital and risk limits (paper only)
#   authorised    hypothetical while act is not frozen; empty while it is (tracker 17)
STATES = ("observed", "qualified", "hypothetical", "authorised")
# Futures evidence flags: shown on the candidate, never a reason to drop the cash trade.
FUTURES_FLAGS = {
    "fno_ban": "F&O ban or no fresh futures positions for the planned entry (the cash stock still trades)",
    "thin_futures": "futures turnover below Rs {min_avg_futures_turnover_cr} cr a day (thin futures evidence)",
}


def futures_flag_text(codes, c: dict) -> list[str]:
    """Display text for a comma-separated list of futures flag codes."""
    return [FUTURES_FLAGS[x].format(**c["vetoes"]) for x in (codes or "").split(",") if x in FUTURES_FLAGS]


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


def readings(f: pd.DataFrame, c: dict, sb: pd.DataFrame | None = None) -> dict:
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
        }
        bu = "price_up_oi_up_days_20" if L else "price_down_oi_up_days_20"
        # The app's one RS (market_pulse/relative_strength.py): against the equal-weight F&O market and against peers.
        rs = (blended_pct(f, "rs_market_20", c).fillna(50) + blended_pct(f, "rs_peer_20", c).fillna(50)) / 2
        rs = rs.where(f["rs_market_20"].notna())
        roll = blended_pct(f, "rollover_vs_usual", c)
        prem = f["basis_rank_60d"] if L else 100 - f["basis_rank_60d"]
        sb_same = (f["sb_side"] == side)
        sb_today = f["sb_score"].where(sb_same, 0).where(have_sb)
        strong_same = (f["sb_strong"] & sb_same).astype(float).where(have_sb)
        sb_tend = strong_same.groupby(f["symbol"]).transform(lambda x: x.rolling(sb_n, min_periods=1).mean() * 100)
        sponsorship = {
            "steady_buildup": sb_today,
            "steady_tendency": sb_tend,
            "buildup_persistence": blended_pct(f, bu, c),
            "relative_strength": rs if L else 100 - rs,
            "red_day_resilience": blended_pct(f, "red_day_resilience_60d" if L else "green_day_failure_60d", c),
            "rollover_premium": pd.concat([roll, prem], axis=1).mean(axis=1, skipna=True),
            "oi_carried_to_close": pd.Series(np.nan, index=f.index),  # from the 15-minute scans, later
        }
        edge = f["prior_high_20d"] if L else f["prior_low_20d"]
        broke = (f["close"] > edge) if L else (f["close"] < edge)
        bo = np.where(broke & (f["rvol_20"] >= g["breakout_rvol"]), 100,
                      np.where(broke & (f["rvol_20"] >= g["breakout_partial_rvol"]), 50, 0))
        ds = np.where((f["deliv_rvol_20"] >= c["signals"]["delivery_spike_ratio"]) & agree, 100,
                      np.where((f["deliv_rvol_20"] >= c["signals"]["delivery_spike_partial_ratio"]) & agree, 60, 0))
        want_bu = "price_up_oi_up" if L else "price_down_oi_up"
        oiw = np.where(f["buildup"] == want_bu, np.where(f["oi_chg_1d_pct"] >= g["oi_rising_strong_pct"], 100, 60), 0)
        wb = ((f["call_wall_change"] > 0) if L else (f["put_floor_change"] < 0)).astype(float) * 100
        ignition = {
            "steady_buildup_today": pd.Series(np.where(f["sb_strong"] & sb_same, 100.0,
                                                       0.5 * f["sb_score"].where(sb_same, 0).fillna(0)),
                                              index=f.index).where(have_sb),
            "breakout_on_rvol": pd.Series(bo, index=f.index, dtype=float).where(edge.notna()),
            "delivery_spike": pd.Series(ds, index=f.index, dtype=float).where(f["deliv_rvol_20"].notna()),
            "oi_rising_with_price": pd.Series(oiw, index=f.index, dtype=float).where(f["buildup"].notna() | f["oi_chg_1d_pct"].notna()),
            "call_wall_bought_back": wb.where((f["call_wall_change"] if L else f["put_floor_change"]).notna()),
        }
        out[side] = {"energy": energy, "absorption": absorption, "sponsorship": sponsorship, "ignition": ignition}
        f[f"_first_{side}"] = f["first_price_up_oi_up" if L else "first_price_down_oi_up"].fillna(False)
    return out


def coverage_of(parts: dict, weights: dict) -> pd.Series:
    """The share of the positive weights in `weights` whose part in `parts` has a value (0 to 1), per row."""
    total, have = 0.0, None
    for k, s in parts.items():
        w = float(weights.get(k, 0))
        if w <= 0:
            continue
        total += w
        h = s.notna().astype(float) * w
        have = h if have is None else have + h
    return have / total if total else have * np.nan


def real_weights(row: dict, side: str, c: dict) -> dict:
    """The blend weights conviction really used for one stock-day: the ingredients with a score, renormalised."""
    blend = {k: float(v) for k, v in c["ingredients"]["blend"].items() if float(v) > 0}
    have = {k: v for k, v in blend.items() if pd.notna(row.get(f"{k}_{side}"))}
    total = sum(have.values())
    return {k: round(have.get(k, 0.0) / total, 4) if total else 0.0 for k in blend}


def rolling_rank(values: pd.Series, pool: pd.Series, dates: pd.Series, sessions: int) -> pd.Series:
    """Each value's mid-rank percentile (0-100) against the pool values of the last `sessions` sessions, its own
    session included. Values outside the pool (incomplete scores) are ranked against it, never added to it."""
    ranks = pd.Series(np.nan, index=values.index)
    have = values.notna()
    in_pool = pool.fillna(False).astype(bool) & have
    by_day = {d: g.to_numpy(dtype=float) for d, g in values[in_pool].groupby(dates[in_pool])}
    rows = {d: g for d, g in values[have].groupby(dates[have])}
    window: list = []
    for d in sorted(dates.unique()):                       # every session moves the window, even an empty one
        window = (window + [by_day.get(d, np.empty(0))])[-sessions:]
        g = rows.get(d)
        if g is None:
            continue
        ordered = np.sort(np.concatenate(window))
        if not len(ordered):
            continue
        x = g.to_numpy(dtype=float)
        left, right = ordered.searchsorted(x, side="left"), ordered.searchsorted(x, side="right")
        ranks.loc[g.index] = 50.0 * (left + right + in_pool.loc[g.index].to_numpy(dtype=float)) / len(ordered)
    return ranks.clip(0, 100)


def score(f: pd.DataFrame, c: dict, R: dict) -> pd.DataFrame:
    """Ingredients and conviction for both sides; writes columns <ingredient>_<side>, conviction_<side>, its coverage
    conviction_coverage_<side> (plan B4: the share of the blend weight whose ingredient has a score) and
    conviction_rank_<side> (against complete scores of eligible stocks over the last
    percentile.conviction_rank_sessions sessions)."""
    w = c["ingredients"]
    sessions = int(c["percentile"].get("conviction_rank_sessions", 60))
    for side in SIDES:
        ing_scores = {}
        for ing, parts in R[side].items():
            sc, _ = wmean(parts, w[ing])
            if ing == "ignition":
                sc = (sc + f[f"_first_{side}"].astype(float) * w["first_bonus_points"]).clip(0, 100)
            f[f"{ing}_{side}"] = sc
            ing_scores[ing] = sc
        f[f"conviction_{side}"], _ = wmean(ing_scores, w["blend"])
        cov = coverage_of(ing_scores, w["blend"])
        f[f"conviction_coverage_{side}"] = cov
        f[f"conviction_raw_{side}"] = f[f"conviction_{side}"]
        eligible = f["eligible"] if "eligible" in f else pd.Series(True, index=f.index)
        complete = eligible.fillna(False).astype(bool) & (cov >= 1 - 1e-9)
        f[f"conviction_rank_{side}"] = rolling_rank(f[f"conviction_{side}"], complete, f["trade_date"], sessions)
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
                # 3. markup pullback (the trapped-short squeeze was removed on 15 Dec 2026, tracker 19)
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
EVENT_STATES = ("detected", "verified_none", "unknown")


def event_state(k, results: pd.DataFrame | None) -> tuple[str, str | None]:
    """Plan B4: one of three states for company results in a candidate's holding window, with its text.
    detected: a result inside the window. verified_none: none inside, and the calendar lists the stock's next result
    after the window, so the calendar covers it. unknown: an empty calendar, or no later result date for the stock
    (absence of a row is not evidence of no result)."""
    if results is None or not len(results):
        return "unknown", "results: coverage unknown (the results calendar is empty)"
    day = pd.Timestamp(k["trade_date"])
    end = day + pd.Timedelta(days=int(math.ceil((k["time_stop_sessions"] or 10) * 7 / 5)) + 1)
    when = pd.to_datetime(results.loc[results.symbol == k["symbol"], "result_date"])
    hit = when[(when > day) & (when <= end)]
    if len(hit):
        return "detected", f"results on {hit.min().date()} inside the holding window"
    if (when > end).any():
        return "verified_none", None
    return "unknown", "results: coverage unknown (the calendar has no later result date for this stock)"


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
        reasons, notes, futures = [], [], []
        if r["rvol_20"] > v["cooked_volume_ratio"] and (r["deliv_rvol_20"] if pd.notna(r["deliv_rvol_20"]) else 9) < v["cooked_delivery_ratio"]:
            reasons.append("cooked data: volume over 3x normal with delivery below normal")
        c5 = f"{'up' if L else 'down'}"
        move5 = r["ret_5d_pct"] / r["atr_14_pct"] * (1 if L else -1) if pd.notna(r["ret_5d_pct"]) and r["atr_14_pct"] else np.nan
        thin_cash = r.get("cash_turnover_rank")
        if L and move5 > v["pump_move_atr_5d"] and bool(r["deliv_pct_falling"]) and pd.notna(thin_cash) and \
                thin_cash <= v["pump_thin_turnover_rank"]:
            reasons.append(f"cooked data: price {c5} more than {v['pump_move_atr_5d']} ATR in 5 days on falling delivery in a thin stock")
        # futures evidence flags, not cash vetoes (plan B2)
        ban_key = "in_ban" if k.get("intraday_entry", False) else "in_ban_next"
        if pd.notna(r.get(ban_key)) and bool(r.get(ban_key)):
            futures.append("fno_ban")
        if pd.isna(r["fut_turnover_avg_cr"]) or r["fut_turnover_avg_cr"] < v["min_avg_futures_turnover_cr"]:
            futures.append("thin_futures")
        cov = r.get(f"conviction_coverage_{side}")
        need = float(v.get("min_conviction_coverage", 1.0))
        if not (pd.notna(cov) and cov >= need - 1e-9):
            reasons.append(f"incomplete conviction: its scores cover {0 if pd.isna(cov) else cov:.0%} of the ingredients "
                           f"(a decision needs {need:.0%})")
        event, event_note = event_state(k, results)
        if event == "detected":
            reasons.append(event_note)
        elif event == "unknown":
            notes.append(event_note)
        both = r["conviction_long"] >= j["conflict_both_sides_min"] and r["conviction_short"] >= j["conflict_both_sides_min"]
        if both:
            reasons.append("conflict: strong cases on both sides, wait")
        rs_pct = r.get("rs_rank_all", np.nan)
        if L and r["absorption_long"] >= j["conflict_absorption_min"] and pd.notna(rs_pct) and rs_pct <= j["conflict_rs_max_pct"]:
            reasons.append("conflict: strong absorption but relative strength collapsing, wait")
        if not L and r["absorption_short"] >= j["conflict_absorption_min"] and pd.notna(rs_pct) and rs_pct >= 100 - j["conflict_rs_max_pct"]:
            reasons.append("conflict: strong distribution but relative strength rising, wait")
        wk = r.get("weekly_category")
        if isinstance(wk, str):
            against = wk in (("Bearish", "Strong bearish") if L else ("Bullish", "Strong bullish"))
            if against and k["playbook"] in c["intraday_engine"]["weekly_against_veto_playbooks"]:
                reasons.append(f"the weekly picture is against this side ({wk})")
            elif against:
                notes.append(f"the weekly picture is {wk}: this trade goes against last week")
        if bool(r.get("arbitrage_day", False)):
            notes.append("arbitrage discount applied to today's delivery (flat price, rising OI, rich premium)")
        t = ti.loc[k["trade_date"]] if k["trade_date"] in ti.index else None
        tide_s = t["tide"] if t is not None and isinstance(t["tide"], str) else "neutral"
        thr = float(t[f"{side}_threshold"]) if t is not None else float(c["tide"]["thresholds"]["neutral"][side])
        out.append({"veto": "; ".join(reasons) or None, "notes": "; ".join(notes) or None,
                    "futures_flags": ",".join(futures) or None, "tide": tide_s,
                    "side_threshold": thr, "conviction": r[f"conviction_rank_{side}"],
                    "conviction_raw": r[f"conviction_raw_{side}"], "conviction_coverage": cov,
                    "conviction_weights": json.dumps(real_weights(r, side, c)), "event_state": event,
                    **{ing: r[f"{ing}_{side}"] for ing in INGREDIENTS},
                    "phase": r["phase"], "sector": r.get("tv_sector"), "lot_size": r.get("lot_size")})
    res = pd.concat([cands.reset_index(drop=True), pd.DataFrame(out)], axis=1)
    for col in ("veto", "notes", "futures_flags", "trigger_text"):  # keep "nothing" as None, never NaN
        res[col] = res[col].astype(object).where(res[col].notna(), None)
    return res


def band_of(x: float, bands: list) -> str:
    for lo, hi in zip(bands[:-1], bands[1:]):
        if pd.notna(x) and lo <= x < hi:
            return f"{lo}-{min(hi, 100)}"
    return "unknown"


# ----------------------------------------------------------------------------- outcomes and odds
def play_forward(trig: pd.DataFrame, f: pd.DataFrame, c: dict) -> pd.DataFrame:
    """Each past trigger: its evening plan, the morning execution record at the next session's open under the B3
    execution rule (execution.py: no fill on a missing open, an open through the stop or beyond the target, or a
    reward to risk at the open below `execution.min_rr_at_entry`), then the filled trade followed on daily bars."""
    o = c["odds"]
    by = {s: g.sort_values("trade_date").reset_index(drop=True) for s, g in f.groupby("symbol")}
    nxt = X.next_sessions(f["trade_date"])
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
        rec = X.execute(X.evening_plan(k), X.morning_bar(fut, nxt.get(pd.Timestamp(k["trade_date"]))), c)
        entry, risk = rec["entry"], rec["risk_per_share"] or 0.0
        direction = 1 if L else -1
        if rec["execution_date"] is not None and not rec["filled"]:
            result, exit_d = "unfilled", rec["execution_date"]
        elif rec["filled"]:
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
                    "r_multiple": r_mult, "sessions_held": held, "execution_date": rec["execution_date"],
                    "rr_at_entry": rec["rr_at_entry"], "skip_reason": None if rec["filled"] else rec["reason"]})
    return pd.DataFrame(res)


def independent(g: pd.DataFrame) -> tuple[int, float]:
    """(independent cases, wins counted once per case) for finished past trades. Trades whose holding windows
    overlap in time (signal date to exit date, any stock) ride one market move, so together they are one case,
    and it counts as a win in proportion to its wins. Tracker 16."""
    if not len(g):
        return 0, 0.0
    d = g.sort_values("signal_date")
    starts = pd.to_datetime(d["signal_date"]).to_numpy()
    ends = pd.to_datetime(d["exit_date"]).fillna(pd.to_datetime(d["signal_date"])).to_numpy()
    won = (d["result"] == "win").to_numpy()
    n, wins, end, cw, cn = 0, 0.0, None, 0, 0
    for s, e, w in zip(starts, ends, won):
        if end is not None and s > end:
            n, wins, cw, cn = n + 1, wins + cw / cn, 0, 0
            end = None
        end = e if end is None else max(end, e)
        cw, cn = cw + int(w), cn + 1
    return n + 1, wins + cw / cn


def odds_table(outc: pd.DataFrame, as_of, c: dict) -> pd.DataFrame:
    """Past win rates per playbook and side (tide "all") and per tide and score band, from finished trades only.
    `independent` / `independent_wins` count overlapping trades once (see `independent`); p is the Jeffreys
    posterior mean and p_low / p_high its equal-tailed interval (level `odds.interval`), with no prior: the
    break-even prior is added per trade in `lookup_odds`, because it depends on the trade's reward to risk."""
    o = c["odds"]
    level = o["interval"]
    done = outc[outc.result.isin(["win", "loss", "timeout"])] if len(outc) else outc
    if len(done) and "exit_date" in done:
        done = done[pd.to_datetime(done["exit_date"]) <= pd.Timestamp(as_of)]
    cols = ["as_of", "playbook", "side", "tide", "score_band", "cases", "wins", "timeouts", "playbook_cases",
            "playbook_rate", "p", "p_low", "p_high", "provisional", "independent", "independent_wins"]
    if not len(done):
        return pd.DataFrame(columns=cols)
    rows = []

    def row(tide, band, b, n_pb, rate_pb):
        n_i, w_i = independent(b)
        lo, hi = stats.jeffreys_interval(w_i, n_i, level)
        return {"as_of": as_of, "playbook": pbk, "side": side, "tide": tide, "score_band": band, "cases": len(b),
                "wins": int((b.result == "win").sum()), "timeouts": int((b.result == "timeout").sum()),
                "playbook_cases": n_pb, "playbook_rate": rate_pb, "p": (w_i + 0.5) / (n_i + 1), "p_low": lo,
                "p_high": hi, "provisional": n_pb < o["min_independent_cases"], "independent": n_i,
                "independent_wins": w_i}
    for (pbk, side), g in done.groupby(["playbook", "side"]):
        n_pb, w_pb = independent(g)
        rate_pb = (w_pb + 0.5) / (n_pb + 1)
        for (tide, band), b in g.groupby(["tide", "score_band"]):
            rows.append(row(tide, band, b, n_pb, rate_pb))
        rows.append(row("all", "all", g, n_pb, rate_pb))
    return pd.DataFrame(rows, columns=cols)


def lookup_odds(odds: pd.DataFrame, playbook, side, tide, band, rr, c: dict) -> dict:
    """The win probability for one trade: the playbook's independent past cases on top of a prior centred on the
    trade's break-even win rate 1 / (1 + R:R), worth `odds.prior_strength` cases. With few cases the answer stays
    near break-even (no edge assumed); only evidence moves it. The bucket (tide, score band) is shown, not used:
    slicing a few dozen cases into buckets finds patterns in noise."""
    o = c["odds"]
    be = 1 / (1 + rr) if rr is not None and rr > 0 else 0.5
    base = odds[(odds.playbook == playbook) & (odds.side == side) & (odds.tide == "all")] if len(odds) else odds
    b = odds[(odds.playbook == playbook) & (odds.side == side) & (odds.tide == tide) & (odds.score_band == band)] \
        if len(odds) else odds
    nb, wb = (int(b.cases.iloc[0]), int(b.wins.iloc[0])) if len(b) else (0, 0)
    if not len(base):
        return {"p": None, "p_low": None, "p_high": None, "break_even": be, "independent": 0, "playbook_cases": 0,
                "playbook_rate": None, "provisional": True, "bucket_cases": nb, "bucket_wins": wb}
    n, w = int(base.independent.iloc[0]), float(base.independent_wins.iloc[0])
    k = o["prior_strength"]
    a, bb = w + 0.5 + k * be, n - w + 0.5 + k * (1 - be)
    tail = (1 - o["interval"]) / 2
    return {"p": a / (a + bb), "p_low": stats.beta_ppf(tail, a, bb), "p_high": stats.beta_ppf(1 - tail, a, bb),
            "break_even": be, "independent": n, "playbook_cases": n, "playbook_rate": float(base.playbook_rate.iloc[0]),
            "provisional": n < o["min_independent_cases"], "bucket_cases": nb, "bucket_wins": wb}


# ----------------------------------------------------------------------------- decision and size
def known_outcomes(outcomes: pd.DataFrame | None, as_of) -> pd.DataFrame:
    """Past cases whose result was known by `as_of`: finished trades and no-fills (by their exit or execution date)."""
    if outcomes is None or not len(outcomes):
        return pd.DataFrame(columns=["playbook", "side", "result", "r_multiple", "signal_date", "exit_date"])
    done = outcomes[outcomes["result"].isin(X.FINISHED + ("unfilled",))]
    if as_of is not None and "exit_date" in done:
        done = done[pd.to_datetime(done["exit_date"]) <= pd.Timestamp(as_of)]
    return done


def decide(trig: pd.DataFrame, odds: pd.DataFrame, open_trades: list, c: dict, outcomes: pd.DataFrame | None = None,
           as_of=None) -> pd.DataFrame:
    """Each triggered plan's tests and state. The expected value is the realised mean R per signal of the playbook's
    past cases known by `as_of` (plan B3: no-fills count 0 R, time and gap exits keep their real R), not
    p x R:R - (1 - p), which counted every non-win as -1R and priced the plan at the close it never filled at."""
    o = c["odds"]
    known = known_outcomes(outcomes, as_of)
    realised = {}
    rows = []
    for _, k in trig.iterrows():
        L = k["side"] == "long"
        entry, stop, t1 = float(k["entry"]), k["stop"], k["target1"]
        risk = (entry - stop) if L else (stop - entry)
        reward = (t1 - entry) if L else (entry - t1)
        band = band_of(k["conviction"], o["score_bands"])
        rr = reward / risk if risk and risk > 0 else None
        od = lookup_odds(odds, k["playbook"], k["side"], k["tide"], band, rr, c)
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
        elif od["independent"] < o["min_independent_cases"]:
            why_reject.append(f"only {od['independent']} independent past cases of this playbook: "
                              f"acting needs {o['min_independent_cases']}")
        key = (k["playbook"], k["side"])
        if key not in realised:
            realised[key] = X.expectancy(known[(known["playbook"] == key[0]) & (known["side"] == key[1])])
        ex = realised[key]
        if rr and rr > 0 and od["p"] is not None:
            ev = ex["per_signal"]                          # gross: costs belong to the backtest (backtest/expectancy.py)
            if ev is None:
                why_reject.append("no finished past cases of this playbook: realised expectancy unknown")
            else:
                passes = ev >= o["min_expected_value_r"] and od["p_low"] > od["break_even"]
                if not passes:
                    why_reject.append(f"realised expectancy {ev:+.2f}R per signal or the low end of the win range "
                                      f"({od['p_low']:.0%}) does not beat break-even {od['break_even']:.0%}")
        rows.append({**k.to_dict(), "score_band": band, "risk_per_share": risk if risk and risk > 0 else None, "rr": rr,
                     **{x: od[x] for x in ("p", "p_low", "p_high", "playbook_rate", "provisional", "break_even",
                                           "independent")},
                     "cases": od["bucket_cases"], "bucket_wins": od["bucket_wins"], "playbook_cases": od["playbook_cases"],
                     "ev_r": ev, "ev_per_trade": ex["per_trade"], "ev_low": ex["low"], "ev_high": ex["high"],
                     "ev_signals": ex["signals"], "ev_filled": ex["filled"],
                     "passes": bool(passes) and not why_reject, "reject_reason": "; ".join(why_reject) or None})
    d = pd.DataFrame(rows)
    if not len(d):
        return d
    return execute(d, open_trades, c)


def execute(d: pd.DataFrame, open_trades: list, c: dict) -> pd.DataFrame:
    """Plan B2: each candidate's state (STATES), and a whole-share cash size for hypothetical execution only.

    Best expected value first, a qualified long gets floor(risk budget / risk per share) shares, no more than the
    capital today's earlier plans left, inside the sector and total open risk limits. A short is not sized: a cash
    short cannot be held overnight. A qualified candidate that sizing or a limit does not fit stays qualified, with
    the reason in `not_executed`: nothing is dropped. Futures lots are retired (`lots` stays empty)."""
    o, sz = c["odds"], c["sizing"]
    cap = sz.get("capital_rupees")
    frozen = o.get("act_frozen", True)
    d = d.sort_values("ev_r", ascending=False, na_position="last").reset_index(drop=True)
    used_risk = sum(t.get("risk_rupees") or 0 for t in open_trades)
    free = float(cap) if cap else 0.0
    per_sector = {}
    for t in open_trades:
        per_sector[t.get("sector")] = per_sector.get(t.get("sector"), 0) + 1
    d["state"] = np.where(d["passes"].astype(bool), "qualified", "observed").astype(object)
    for col in ("lots", "shares", "notional_rupees", "risk_rupees", "not_executed"):
        d[col] = None
    for i, k in d.iterrows():
        if k["state"] != "qualified":
            continue
        why, shares, risk_r = None, 0, 0.0
        if k["side"] != "long":
            why = "not sized: a cash short cannot be held overnight"
        elif not cap:
            why = "not sized: set capital"
        elif per_sector.get(k["sector"], 0) >= sz["max_per_sector"]:
            why = f"not sized: already {sz['max_per_sector']} stocks in {k['sector']}"
        else:
            scale = sz["swing_scale_min"] + (k["ev_r"] - o["min_expected_value_r"]) / (
                sz["swing_ev_for_max_scale"] - o["min_expected_value_r"]) * (sz["swing_scale_max"] - sz["swing_scale_min"])
            scale = min(max(scale, sz["swing_scale_min"]), sz["swing_scale_max"])
            pct = min(sz["swing_risk_pct"] * scale, sz["swing_risk_cap_pct"])
            by_risk = int(cap * pct / 100 // k["risk_per_share"])
            shares = min(by_risk, int(free // k["entry"]))
            risk_r = shares * k["risk_per_share"]
            if by_risk < 1:
                why = "not sized: one share already breaks the risk limit"
            elif shares < 1:
                why = "not sized: no capital left for one share"
            elif used_risk + risk_r > cap * sz["total_open_risk_cap_pct"] / 100:
                why = f"not sized: total open risk would pass {sz['total_open_risk_cap_pct']}%"
        if why:
            d.at[i, "not_executed"] = why
            continue
        used_risk += risk_r
        free -= shares * k["entry"]
        per_sector[k["sector"]] = per_sector.get(k["sector"], 0) + 1
        d.at[i, "state"], d.at[i, "shares"] = "hypothetical", shares
        d.at[i, "notional_rupees"], d.at[i, "risk_rupees"] = shares * k["entry"], risk_r
    if not frozen:
        unknown = (d["event_state"] == "unknown") if "event_state" in d else pd.Series(False, index=d.index)
        hold = (d["state"] == "hypothetical") & unknown            # plan B4: an unknown event is never authorised
        d.loc[hold, "not_executed"] = "not authorised: results coverage unknown"
        d.loc[(d["state"] == "hypothetical") & ~unknown, "state"] = "authorised"
    # the legacy decision column: act only when authorised
    d["decision"] = np.select([d["state"] == "authorised", d["state"].isin(["qualified", "hypothetical"])],
                              ["act", "frozen" if frozen else "watch"], "rejected").astype(object)
    if frozen:
        # Tracker 17: no "act" until a backtest on real data shows evidence for the playbook (backtest/evidence.py).
        # A plan that passes every test stays on the watch list; its cash size is hypothetical (paper) only.
        d.loc[d["decision"] == "frozen", "reject_reason"] = FROZEN
    else:
        watch = d["decision"] == "watch"
        d.loc[watch, "reject_reason"] = d.loc[watch, "not_executed"]
    return d


FROZEN = "act is frozen until a backtest shows evidence for this playbook; kept on the watch list"


NAMES = {"coiled_breakout": "Coiled breakout", "shakeout_reclaim": "Shakeout reclaim",
         "markup_pullback": "Markup pullback",
         "steady_buildup": "Steady long build-up"}
MIRROR = {"coiled_breakout": "Coiled breakdown", "shakeout_reclaim": "Upthrust failure",
          "markup_pullback": "Markdown rally",
          "steady_buildup": "Steady short build-up"}


def playbook_name(pb, side):
    return (NAMES if side == "long" else MIRROR).get(pb, pb)


def why_chain(k: dict, R: dict | None) -> dict:
    """The 'why' chain: base rate -> this bucket -> probability, plus the evidence and the notes."""
    parts = []
    if k.get("playbook_rate") is not None:
        parts.append(f"{playbook_name(k['playbook'], k['side'])}: {k['playbook_rate']:.0%} wins over "
                     f"{k['playbook_cases']} independent past cases")
        if k.get("p") is not None:
            be = k.get("break_even")
            parts.append(f"with a prior at break-even{'' if be is None else f' ({be:.0%})'}: {k['p']:.0%} "
                         f"(range {k['p_low']:.0%}-{k['p_high']:.0%})")
            parts.append(f"{k['tide'].replace('_', '-')} tide and score {k['score_band']}: "
                         f"{k.get('bucket_wins', 0)} wins in {k['cases']} trades (shown, not used)")
    ev = [f"{ing.title()} {k[ing]:.0f}" for ing in INGREDIENTS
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
