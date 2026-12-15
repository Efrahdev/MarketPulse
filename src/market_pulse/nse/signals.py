"""Build the sig shelf from the clean shelf: the lenses, as numbers.

Fills: sig.stock_price_1d, sig.stock_volume_delivery_1d, sig.stock_oi_1d, sig.stock_relative_1d,
sig.sector_1d, sig.market_1d, sig.market_tide_1d, sig.stock_setup_1d.
(The five ingredients and phases are in engine.py; intraday tables in intraday.py.)

Rules: analysis days only (the 8 Nov Muhurat session is left out); look-backs at most 60 sessions; daily returns
come from the one price kernel (market_pulse/price_kernel.py: a Muhurat session folds into the next analysis day, a
blocked day blocks every return window across it); price levels and quantities are split- and bonus-adjusted from
the corporate-action register (adjust.py);
"normal" means the PREVIOUS N sessions (today is never part of its own yardstick); a missing value stays NULL.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from market_pulse import oi_states, price_kernel, relative_strength as K
from market_pulse.intelligence.settings import model as rotation_model

from . import adjust
from .common import cfg, log

PRICE_COLS = ["ret_1d_pct", "ret_5d_pct", "ret_10d_pct", "ret_20d_pct", "ret_40d_pct", "ret_60d_pct", "sma_10",
              "sma_20", "sma_40", "sma_50", "ema_9", "ema_21", "close_vs_sma20_pct", "close_vs_sma50_pct", "rsi_14",
              "atr_14", "atr_14_pct", "atr_pct_rank_60d", "close_location", "high_20d", "low_20d", "high_60d",
              "low_60d", "dist_to_high_60d_pct", "inside_day", "inside_week", "gap_pct"]


# ----------------------------------------------------------------------------- helpers
def own_rank(s: pd.Series, window: int = 60, min_periods: int = 10) -> pd.Series:
    """Percentile (0-100) of today's value within the stock's own last `window` sessions (today included)."""
    def f(a):
        x = a[-1]
        if np.isnan(x):
            return np.nan
        v = a[~np.isnan(a)]
        return 100.0 * ((v < x).sum() + 0.5 * ((v == x).sum() - 1)) / max(len(v) - 1, 1)
    return s.rolling(window, min_periods=min_periods).apply(f, raw=True)


def peer_rank(df: pd.DataFrame, col: str) -> pd.Series:
    """Percentile (0-100) among F&O peers on the same day."""
    return df.groupby("trade_date")[col].rank(pct=True) * 100.0


def wilder(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def per_symbol(df: pd.DataFrame, fn) -> pd.DataFrame:
    return df.groupby("symbol", group_keys=False, sort=False)[df.columns.tolist()].apply(fn)


# ----------------------------------------------------------------------------- inputs
def load_inputs(con) -> dict:
    days = con.execute("SELECT trade_date FROM ref.trading_day WHERE use_in_analysis ORDER BY 1").df()["trade_date"]
    inst = con.execute("SELECT symbol, is_fno, is_nifty500, excluded, tv_sector, tv_industry FROM ref.instrument").df()
    eod = con.execute("""
        SELECT e.* FROM clean.stock_eod_1d e JOIN ref.trading_day t USING (trade_date)
        JOIN ref.instrument i USING (symbol)
        WHERE t.use_in_analysis AND (i.is_fno OR i.is_nifty500 OR e.symbol IN (
            SELECT DISTINCT symbol FROM clean.fno_stock_1d))
        ORDER BY symbol, trade_date""").df()
    fno = con.execute("""
        SELECT f.* FROM clean.fno_stock_1d f JOIN ref.trading_day t USING (trade_date)
        WHERE t.use_in_analysis ORDER BY symbol, trade_date""").df()
    idx = con.execute("""
        SELECT trade_date, index_name, close, change_pct FROM clean.index_eod_1d JOIN ref.trading_day t USING (trade_date)
        WHERE t.use_in_analysis AND index_name IN ('Nifty 50', 'India VIX')""").df()
    part = con.execute("""
        SELECT trade_date, participant, long_contracts, short_contracts FROM clean.participant_position_1d
        WHERE measure = 'oi' AND instrument = 'future_index'""").df()
    returns = price_kernel.load(con, sorted(eod["symbol"].unique()), *_span(eod)) if not eod.empty else None
    eod = with_returns(eod, returns)
    # splits and bonuses restated in the last day's share terms; a stock starts again after a complex action or a
    # basis break (nse/adjust.py)
    eod, fno = adjust.apply(eod, fno, breaks=returns.break_days() if returns else None)
    return {"days": days, "inst": inst, "eod": eod, "fno": fno, "idx": idx, "part": part}


def _span(frame):
    days = pd.to_datetime(frame["trade_date"])
    return days.min().date(), days.max().date()


def with_returns(eod: pd.DataFrame, returns) -> pd.DataFrame:
    """eod with `ret`: the kernel's accepted daily return of each row (a fraction; missing when blocked)."""
    ret = np.full(len(eod), np.nan)
    if returns is not None and returns.sessions and len(eod):
        t = pd.Index(pd.to_datetime(list(returns.sessions))).get_indexer(pd.to_datetime(eod["trade_date"]))
        j = pd.Index(returns.symbols).get_indexer(eod["symbol"])
        ok = (t >= 0) & (j >= 0)
        ret[ok] = returns.ret[t[ok], j[ok]]
    return eod.assign(ret=ret)


# ----------------------------------------------------------------------------- price
def price_signals(eod: pd.DataFrame, c: dict) -> pd.DataFrame:
    n_atr, n_rsi = c["signals"]["atr_days"], c["signals"]["rsi_days"]

    def f(g):
        g = g.copy()
        cl, hi, lo = g["close"], g["high"], g["low"]
        pc = cl.shift(1)
        # the kernel's daily returns, chained: a window holding a blocked day is missing (price_kernel.py)
        growth = np.log1p(g["ret"].astype(float))
        g["ret_1d_pct"] = 100.0 * g["ret"].astype(float)
        for n in (5, 10, 20, 40, 60):
            g[f"ret_{n}d_pct"] = 100.0 * np.expm1(growth.rolling(n, min_periods=n).sum())
        for n in (10, 20, 40, 50):
            g[f"sma_{n}"] = cl.rolling(n, min_periods=n).mean()
        g["ema_9"] = cl.ewm(span=9, adjust=False, min_periods=9).mean()
        g["ema_21"] = cl.ewm(span=21, adjust=False, min_periods=21).mean()
        g["close_vs_sma20_pct"] = 100.0 * (cl / g["sma_20"] - 1)
        g["close_vs_sma50_pct"] = 100.0 * (cl / g["sma_50"] - 1)
        d = cl.diff()
        up, dn = wilder(d.clip(lower=0), n_rsi), wilder(-d.clip(upper=0), n_rsi)
        g["rsi_14"] = (100 - 100 / (1 + up / dn.replace(0, np.nan))).mask(
            dn.eq(0) & up.notna(), np.where(up.gt(0), 100.0, 50.0))
        tr = pd.concat([hi - lo, (hi - pc).abs(), (lo - pc).abs()], axis=1).max(axis=1)
        g["atr_14"] = wilder(tr, n_atr)
        g["atr_14_pct"] = 100.0 * g["atr_14"] / cl
        g["atr_pct_rank_60d"] = own_rank(g["atr_14_pct"])
        rng = (hi - lo).replace(0, np.nan)
        g["close_location"] = ((cl - lo) / rng).fillna(0.5)
        g["high_20d"] = hi.rolling(20, min_periods=5).max()
        g["low_20d"] = lo.rolling(20, min_periods=5).min()
        g["high_60d"] = hi.rolling(60, min_periods=5).max()
        g["low_60d"] = lo.rolling(60, min_periods=5).min()
        g["dist_to_high_60d_pct"] = 100.0 * (g["high_60d"] / cl - 1)
        g["inside_day"] = (hi <= hi.shift(1)) & (lo >= lo.shift(1))
        wk = pd.to_datetime(g["trade_date"]).dt.strftime("%G-%V")
        wh, wl = hi.groupby(wk).cummax(), lo.groupby(wk).cummin()
        weekly = pd.DataFrame({"wk": wk, "h": hi, "l": lo}).groupby("wk").agg(h=("h", "max"), l=("l", "min"))
        prev = weekly.shift(1)
        g["inside_week"] = (wh <= wk.map(prev["h"])) & (wl >= wk.map(prev["l"]))
        g["gap_pct"] = 100.0 * (g["open"] / pc - 1)
        return g
    return per_symbol(eod, f)


# ----------------------------------------------------------------------------- volume and delivery
def volume_signals(p: pd.DataFrame, c: dict) -> pd.DataFrame:
    s = c["signals"]

    def f(g):
        g = g.copy()
        v, dq, dp = g["volume"].astype(float), g["delivery_qty"].astype(float), g["delivery_pct"].astype(float)
        for n in (5, 10, 20, 40, 60):
            g[f"vol_avg_{n}"] = v.shift(1).rolling(n, min_periods=min(n, 5)).mean()
            g[f"deliv_qty_avg_{n}"] = dq.shift(1).rolling(n, min_periods=min(n, 5)).mean()
        for n in (20, 40, 60):
            g[f"deliv_qty_median_{n}"] = dq.shift(1).rolling(n, min_periods=5).median()
            g[f"deliv_pct_avg_{n}"] = dp.shift(1).rolling(n, min_periods=5).mean()
        g["rvol_20"] = v / g["vol_avg_20"]
        g["deliv_rvol_20"] = dq / np.fmax(g["deliv_qty_avg_20"], g["deliv_qty_median_20"])
        g["deliv_rvol_40"] = dq / np.fmax(g["deliv_qty_avg_40"], g["deliv_qty_median_40"])
        g["excess_deliv_qty"] = dq - g["deliv_qty_median_20"]
        g["excess_deliv_cum_20"] = g["excess_deliv_qty"].rolling(20, min_periods=5).sum()
        g["excess_deliv_cum_60"] = g["excess_deliv_qty"].rolling(60, min_periods=5).sum()
        move_atr = (g["ret_1d_pct"].abs() / g["atr_14_pct"].shift(1))
        g["effort_vs_result"] = g["rvol_20"] / np.fmax(move_atr, s["evr_min_move_atr"])
        upd, dnd = g["ret_1d_pct"] > 0, g["ret_1d_pct"] < 0
        g["up_down_vol_ratio_20"] = (v.where(upd, 0).rolling(20, min_periods=5).sum()
                                     / v.where(dnd, 0).rolling(20, min_periods=5).sum().replace(0, np.nan))
        g["deliv_on_up_days_20"] = g["deliv_rvol_20"].where(upd).rolling(20, min_periods=3).mean()
        g["deliv_on_down_days_20"] = g["deliv_rvol_20"].where(dnd).rolling(20, min_periods=3).mean()
        g["dry_up"] = dnd & (v < s["dry_up_volume_ratio"] * g["vol_avg_20"]) & (
            dq < s["dry_up_delivery_ratio"] * g["deliv_qty_avg_20"])
        w = dq * (2 * g["close_location"] - 1)
        g["accum_dist_score"] = 100.0 * w.rolling(20, min_periods=5).sum() / dq.rolling(20, min_periods=5).sum()
        # extras for setups and vetoes
        g["dry_up_up"] = upd & (v < s["dry_up_volume_ratio"] * g["vol_avg_20"]) & (
            dq < s["dry_up_delivery_ratio"] * g["deliv_qty_avg_20"])
        g["evr_rank_60d"] = own_rank(g["effort_vs_result"])
        g["deliv_pct_falling"] = dp.rolling(5, min_periods=5).mean() < dp.shift(5).rolling(15, min_periods=8).mean()
        # cash traded value, for the thin-stock test of the pump veto (plan B2: futures turnover is evidence only)
        traded = (g["turnover_rs"].astype(float) if "turnover_rs" in g else pd.Series(np.nan, index=g.index)).fillna(
            v * g["close"].astype(float))
        g["cash_turnover_avg_cr"] = traded.rolling(c["vetoes"]["cash_turnover_days"], min_periods=5).mean() / 1e7
        return g
    out = per_symbol(p, f)
    fno = out["is_fno"].fillna(False).astype(bool) if "is_fno" in out else pd.Series(True, index=out.index)
    out["cash_turnover_rank"] = out["cash_turnover_avg_cr"].where(fno).groupby(out["trade_date"]).rank(pct=True) * 100.0
    return out


# ----------------------------------------------------------------------------- open interest
def oi_signals(p: pd.DataFrame, fno: pd.DataFrame, c: dict) -> pd.DataFrame:
    m = p.merge(fno, on=["trade_date", "symbol"], how="inner", suffixes=("", "_f"))
    m = m.sort_values(["symbol", "trade_date"])

    def f(g):
        g = g.copy()
        doi = g["fut_oi_change_shares"].astype(float)
        oi = g["fut_oi_shares"].astype(float)
        pr = g["ret_1d_pct"]
        g["buildup"] = np.select(
            [(pr > 0) & (doi > 0), (pr < 0) & (doi > 0), (pr > 0) & (doi < 0), (pr < 0) & (doi < 0)],
            list(oi_states.STATES), default=None)          # neutral names: market_pulse/oi_states.py
        for k in oi_states.STATES:
            g[f"{k}_days_20"] = (g["buildup"] == k).astype(float).rolling(20, min_periods=5).sum()
        g["oi_chg_1d_pct"] = 100.0 * doi / (oi - doi).replace(0, np.nan)
        for n in (5, 20):
            add = doi.rolling(n, min_periods=min(n, 3)).sum()
            g[f"oi_chg_{n}d_pct"] = 100.0 * add / (oi - add).replace(0, np.nan)
        g["oi_rank_60d"] = own_rank(oi)
        px = g["near_close"].fillna(g["close"])
        lb, sb = g["buildup"] == "price_up_oi_up", g["buildup"] == "price_down_oi_up"
        # The trapped-side cost basis, held share and days to cover were removed on 15 Dec 2026 (tracker 19): which side
        # opened a contract, and at what price it is still held, cannot be identified from daily OI and price.
        g["holding_intensity_10"] = (doi.rolling(10, min_periods=5).sum()
                                     / g["fut_volume_shares"].astype(float).rolling(10, min_periods=5).sum())
        g["basis_rank_60d"] = own_rank(g["near_basis_pct"])
        g["next_month_oi_share_pct"] = g["rollover_pct"]
        g["call_wall_change"] = g["top_call_oi_strike"].diff()
        g["put_floor_change"] = g["top_put_oi_strike"].diff()
        g["fut_turnover_avg_cr"] = (g["fut_volume_shares"].astype(float) * px).rolling(
            c["vetoes"]["futures_turnover_days"], min_periods=5).mean() / 1e7
        limit = g["limit_next_day"].astype("string").str.strip()
        known = limit.notna() & limit.ne("")
        g["in_ban_next"] = limit.str.contains("No Fresh", case=False, na=False).where(
            known, g["in_ban"].fillna(False)).astype(bool)
        prev10_l = (g["buildup"] == "price_up_oi_up").astype(float).shift(1).rolling(10, min_periods=10).sum()
        prev10_s = (g["buildup"] == "price_down_oi_up").astype(float).shift(1).rolling(10, min_periods=10).sum()
        g["first_price_up_oi_up"] = lb & (prev10_l == 0)
        g["first_price_down_oi_up"] = sb & (prev10_s == 0)
        return g
    out = per_symbol(m, f)
    out["rollover_vs_usual"] = out["rollover_pct"] - out.groupby("trade_date")["rollover_pct"].transform("median")
    out["fut_turnover_rank"] = peer_rank(out, "fut_turnover_avg_cr")
    return out


# ----------------------------------------------------------------------------- relative strength
def _panel(m: pd.DataFrame):
    """[T, N] daily returns (the price kernel's, from load_inputs) and F&O membership, with the row positions."""
    days, symbols = pd.Index(np.sort(m["trade_date"].unique())), pd.Index(np.sort(m["symbol"].unique()))
    t, j = days.get_indexer(m["trade_date"]), symbols.get_indexer(m["symbol"])
    ret = np.full((len(days), len(symbols)), np.nan)
    ret[t, j] = m["ret"].to_numpy(float)
    fno = np.zeros(ret.shape, dtype=bool)
    fno[t, j] = m["is_fno"].fillna(False).astype(bool).to_numpy()
    return days, symbols, t, j, ret, fno


def _membership(names: pd.Series):
    """[G, N] membership matrix of one classification level (stocks without one belong to no group)."""
    groups = sorted(x for x in names.dropna().unique() if x)
    matrix = np.zeros((len(groups), len(names)), dtype=bool)
    where = {g: k for k, g in enumerate(groups)}
    for n, name in enumerate(names):
        if name in where:
            matrix[where[name], n] = True
    return groups, matrix


def _rolling_sum(x: np.ndarray, n: int) -> np.ndarray:
    return pd.DataFrame(x).rolling(n, min_periods=1).sum().to_numpy()


def relative_signals(p: pd.DataFrame, idx: pd.DataFrame, inst: pd.DataFrame, c: dict) -> pd.DataFrame:
    """Relative strength with the app's one kernel (market_pulse/relative_strength.py), in percent (100 x log):
    rs_market_N against the equal-weight F&O market, rs_peer_20 against leave-one-out industry (else sector) peers.
    Nifty 50 is not a benchmark here; it stays in sig.market_1d as context."""
    s = c["signals"]
    m = p.merge(inst[["symbol", "tv_sector", "tv_industry"]], on="symbol", how="left")
    days, symbols, t, j, ret, fno = _panel(m)
    named = inst.drop_duplicates("symbol").set_index("symbol").reindex(symbols)
    _, industry = _membership(named["tv_industry"])
    _, sector = _membership(named["tv_sector"])
    market = K.market(ret, fno)
    peer, _ = K.peers(ret, fno, industry, sector, rotation_model()["benchmarks"]["peer_min_members"])
    rel, peer_rel = K.relative(ret, market), K.relative(ret, peer)
    out = {f"rs_market_{h}": 100.0 * K.rs(rel, h) for h in (5, 20, 60)}
    out["rs_peer_20"] = 100.0 * K.rs(peer_rel, 20)
    line = np.where(np.isnan(rel), np.nan, K.line(rel))
    high = pd.DataFrame(line).rolling(60, min_periods=10).max().to_numpy()
    out["rs_new_high_60d"] = np.where(np.isnan(line) | np.isnan(high), False, line >= high - 1e-12)
    # Market down / up days: the equal-weight F&O market's own return (the old keys name Nifty; they now mean it).
    red = s.get("red_day_market_pct", s.get("red_day_nifty_pct"))
    green = s.get("green_day_market_pct", s.get("green_day_nifty_pct"))
    valid = ~np.isnan(rel)
    is_red, is_green = (valid & (100.0 * market < red)[:, None]), (valid & (100.0 * market > green)[:, None])
    n_red, n_green = _rolling_sum(is_red.astype(float), 60), _rolling_sum(is_green.astype(float), 60)
    with np.errstate(invalid="ignore", divide="ignore"):
        out["red_day_resilience_60d"] = np.where(n_red >= 3, _rolling_sum((is_red & (rel > 0)).astype(float), 60) / n_red, np.nan)
        out["green_day_failure_60d"] = np.where(n_green >= 3, _rolling_sum((is_green & (rel < 0)).astype(float), 60) / n_green, np.nan)
    out["corr_peer_20d"] = pd.DataFrame(ret).rolling(20, min_periods=10).corr(pd.DataFrame(peer)).to_numpy()
    for name, values in out.items():
        m[name] = values[t, j]
    m["market_ret_pct"] = (100.0 * market)[t]
    fmask = m.is_fno == True  # noqa: E712
    m.loc[fmask, "rs_rank_all"] = m[fmask].groupby("trade_date")["rs_market_20"].rank(pct=True) * 100
    m.loc[fmask, "rs_rank_sector"] = m[fmask].groupby(["trade_date", "tv_sector"])["rs_market_20"].rank(pct=True) * 100
    return m.sort_values(["symbol", "trade_date"]).reset_index(drop=True)


# ----------------------------------------------------------------------------- sector, market and the tide
def _sector_rs(allp: pd.DataFrame) -> pd.DataFrame:
    """Each sector's equal-weight return against the equal-weight F&O market over 20 sessions (100 x log)."""
    days, symbols, t, j, ret, fno = _panel(allp)
    named = allp.drop_duplicates("symbol").set_index("symbol")["tv_sector"].reindex(symbols)
    groups, matrix = _membership(named)
    if not groups:
        return pd.DataFrame(columns=["trade_date", "tv_sector", "rs_market_20"])
    rs20 = 100.0 * K.rs(K.relative(K.sector_returns(ret, fno, matrix), K.market(ret, fno)), 20)
    return pd.DataFrame({"trade_date": np.repeat(days.to_numpy(), len(groups)), "tv_sector": groups * len(days),
                         "rs_market_20": rs20.reshape(-1)})


def sector_market(allp: pd.DataFrame, oi: pd.DataFrame, idx: pd.DataFrame, part: pd.DataFrame, c: dict):
    f = allp[allp.is_fno == True].copy()  # noqa: E712
    need = [x for x in ("fut_oi_change_shares", "fut_oi_shares", "in_ban") if x not in f.columns]
    if need:
        f = f.merge(oi[["trade_date", "symbol"] + need], on=["trade_date", "symbol"], how="left")
    f["above20"] = f["close"] > f["sma_20"]
    f["above50"] = f["close"] > f["sma_50"]
    f["nh20"] = f["close"] >= f.groupby("symbol")["high"].transform(lambda s: s.shift(1).rolling(20, min_periods=20).max())
    f["nl20"] = f["close"] <= f.groupby("symbol")["low"].transform(lambda s: s.shift(1).rolling(20, min_periods=20).min())
    nifty = idx[idx.index_name == "Nifty 50"].set_index("trade_date")["close"].sort_index()
    sec = f.groupby(["trade_date", "tv_sector"]).agg(
        stocks=("symbol", "count"), median_ret_1d_pct=("ret_1d_pct", "median"),
        median_ret_20d_pct=("ret_20d_pct", "median"),
        breadth_up_pct=("ret_1d_pct", lambda s: 100.0 * (s > 0).mean()),
        above_sma20_pct=("above20", lambda s: 100.0 * s.mean()),
        median_deliv_rvol_20=("deliv_rvol_20", "median"),
        doi=("fut_oi_change_shares", "sum"), oi=("fut_oi_shares", "sum")).reset_index()
    sec["net_oi_chg_pct"] = 100.0 * sec["doi"] / (sec["oi"] - sec["doi"]).replace(0, np.nan)
    sec = sec.merge(_sector_rs(allp), on=["trade_date", "tv_sector"], how="left")
    sec["rs_rank"] = sec.groupby("trade_date")["rs_market_20"].rank(pct=True) * 100
    sec = sec.drop(columns=["doi", "oi"])

    vix = idx[idx.index_name == "India VIX"].set_index("trade_date")["close"].sort_index()
    mk = f.groupby("trade_date").agg(
        fno_stocks=("symbol", "count"), advances=("ret_1d_pct", lambda s: int((s > 0).sum())),
        declines=("ret_1d_pct", lambda s: int((s < 0).sum())),
        above_sma20_pct=("above20", lambda s: 100.0 * s.mean()),
        above_sma50_pct=("above50", lambda s: 100.0 * s.mean()),
        new_high_20d=("nh20", "sum"), new_low_20d=("nl20", "sum"),
        fno_stocks_in_ban=("in_ban", lambda s: int(s.fillna(False).astype(bool).sum()))).reset_index()
    mk["nifty_close"] = mk["trade_date"].map(nifty)
    mk["nifty_ret_pct"] = mk["trade_date"].map(100.0 * nifty.pct_change())
    mk["india_vix"] = mk["trade_date"].map(vix)
    pv = part.assign(share=100.0 * part.long_contracts / (part.long_contracts + part.short_contracts))
    for who, col in (("FII", "fii"), ("Client", "client"), ("Pro", "pro")):
        mk[f"{col}_index_fut_net_long_pct"] = mk["trade_date"].map(pv[pv.participant == who].set_index("trade_date")["share"])
    # the tide
    t = c["tide"]
    sma20 = nifty.rolling(20, min_periods=20).mean()
    vrank = own_rank(vix.astype(float), t["vix_rank_days"], 10)
    tide = mk[["trade_date", "fno_stocks", "above_sma20_pct", "nifty_close", "india_vix"]].copy()
    tide["nifty_sma20"] = tide["trade_date"].map(sma20)
    tide["nifty_above_sma20"] = tide["nifty_close"] > tide["nifty_sma20"]
    tide["vix_rank_60d"] = tide["trade_date"].map(vrank)
    on = ((tide.above_sma20_pct >= t["risk_on_above_sma20_pct"]) & tide.nifty_above_sma20
          & (tide.vix_rank_60d.fillna(100) < t["vix_top_rank"]))
    off = (tide.above_sma20_pct <= t["risk_off_above_sma20_pct"]) & (tide.nifty_close < tide.nifty_sma20)
    tide["tide"] = np.where(tide.nifty_sma20.isna(), None, np.where(on, "risk_on", np.where(off, "risk_off", "neutral")))
    def thr(x, side):  # no tide yet (too little history) = the neutral bar
        return t["thresholds"][x if isinstance(x, str) and x in t["thresholds"] else "neutral"][side]
    tide["long_threshold"] = tide["tide"].map(lambda x: thr(x, "long"))
    tide["short_threshold"] = tide["tide"].map(lambda x: thr(x, "short"))
    return sec, mk, tide


# ----------------------------------------------------------------------------- setup levels
def setup_levels(allp: pd.DataFrame, c: dict) -> pd.DataFrame:
    ph = c["phases"]

    def f(g):
        g = g.copy()
        g["prior_high_20d"] = g["high"].shift(1).rolling(20, min_periods=10).max()
        g["prior_low_20d"] = g["low"].shift(1).rolling(20, min_periods=10).min()
        g["range_20d_atr"] = (g["high_20d"] - g["low_20d"]) / g["atr_14"]
        sh = c["signals"]["swing_high_days"]
        g["swing_high_10d"] = g["high"].shift(1).rolling(sh, min_periods=3).max()
        g["swing_low_10d"] = g["low"].shift(1).rolling(sh, min_periods=3).min()
        g["base_range_ok"] = g["range_20d_atr"] <= ph["base_range_atr"]
        return g
    return per_symbol(allp, f)


def write(con, table: str, df: pd.DataFrame) -> int:
    schema, name = table.split(".")
    cols = [r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema=? AND table_name=? ORDER BY ordinal_position",
        [schema, name]).fetchall()]
    out = df[[c for c in cols if c in df.columns]].copy()
    out = out.replace([np.inf, -np.inf], np.nan)
    con.execute(f"DELETE FROM {table}")
    con.register("_w", out)
    col_list = ", ".join(f'"{c}"' for c in out.columns)
    con.execute(f"INSERT INTO {table} ({col_list}) SELECT {col_list} FROM _w")
    con.unregister("_w")
    return len(out)


def compute(d: dict, c: dict) -> dict:
    """Every signal from the inputs (load_inputs' dict), without writing anything. The intraday engine calls this
    with today's provisional row added (run_intraday.py)."""
    p = price_signals(d["eod"], c)
    p = volume_signals(p, c)
    oi = oi_signals(p, d["fno"], c)
    rel = relative_signals(p, d["idx"], d["inst"], c)
    allp = rel.merge(oi[["trade_date", "symbol"] + [x for x in oi.columns if x not in rel.columns]],
                     on=["trade_date", "symbol"], how="left")
    allp = setup_levels(allp, c)
    u = c["universe"]
    avg_volume = allp.groupby("symbol")["volume"].transform(
        lambda s: s.shift(1).rolling(u["liquidity_window_days"], min_periods=1).mean())
    allp["eligible"] = (allp["is_fno"].fillna(False) & allp["close"].ge(u["min_close"])
                        & avg_volume.ge(u["min_avg_volume_shares"]))
    sec, mk, tide = sector_market(allp, oi, d["idx"], d["part"], c)
    return {"p": p, "oi": oi, "rel": rel, "allp": allp, "sec": sec, "mk": mk, "tide": tide}


def build(con) -> dict:
    c = cfg()
    d = load_inputs(con)
    x = compute(d, c)
    p, oi, rel, allp, sec, mk, tide = x["p"], x["oi"], x["rel"], x["allp"], x["sec"], x["mk"], x["tide"]
    counts = {
        "sig.stock_price_1d": write(con, "sig.stock_price_1d", p),
        "sig.stock_volume_delivery_1d": write(con, "sig.stock_volume_delivery_1d", p),
        "sig.stock_oi_1d": write(con, "sig.stock_oi_1d", oi.assign(mwpl_used_pct=oi["mwpl_used_pct"])),
        "sig.stock_relative_1d": write(con, "sig.stock_relative_1d", rel),
        "sig.sector_1d": write(con, "sig.sector_1d", sec),
        "sig.market_1d": write(con, "sig.market_1d", mk),
        "sig.market_tide_1d": write(con, "sig.market_tide_1d", tide),
    }
    log(f"signals built: {counts}")
    return {"frame": allp, "tide": tide, "counts": counts, "inst": d["inst"]}
