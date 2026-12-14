"""The weekly picture: every F&O stock's last 5 sessions as one score (-100 to +100) and one of five categories.

Arhaan's ask (29 Nov 2026): a rolling score from last week's data, shown as a small card in a side tray when a stock
is clicked. It reads only data the strategy already has (one row per stock per day in the signals frame):

    trend     where the close sat against its 20-day average on each of the last 5 sessions, and the average's slope
    vwap      where the close sat against that day's VWAP (NSE's own day VWAP)
    levels    closes above the previous day's high, minus closes below the previous day's low
    run_up    the 5-session move in ATRs (2 ATRs = full marks)
    delivery  delivery against its normal, signed by the day's direction (heavy delivery on up days = bullish)
    oi        the daily build-up types (long build-up, short build-up, covering, unwinding) and strong steady
              build-up days from the 15-minute scans

Each reading is from -1 (bearish) to +1 (bullish). The score is their weighted mean x 100 (weights in
strategy_config.json "weekly"); a missing reading's weight is shared out. Categories: Strong bullish, Bullish,
Range, Bearish, Strong bearish.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

CATS = ["Strong bearish", "Bearish", "Range", "Bullish", "Strong bullish"]


def category(score: float, bands: dict) -> str | None:
    if score is None or (isinstance(score, float) and np.isnan(score)):
        return None
    if score >= bands["strong_bullish"]:
        return "Strong bullish"
    if score >= bands["bullish"]:
        return "Bullish"
    if score <= bands["strong_bearish"]:
        return "Strong bearish"
    if score <= bands["bearish"]:
        return "Bearish"
    return "Range"


def build(f: pd.DataFrame, c: dict, sb: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per (trade_date, symbol): the six readings, the score and the category, as of that day's close."""
    wk = c["weekly"]
    n = wk["sessions"]
    f = f.sort_values(["symbol", "trade_date"]).copy()
    if sb is not None and len(sb):
        s = sb[["trade_date", "symbol", "side", "strong"]].copy()
        s["trade_date"] = pd.to_datetime(s["trade_date"])
        s["_sb"] = np.where(s["strong"].fillna(False).astype(bool), np.where(s["side"] == "long", 1.0,
                            np.where(s["side"] == "short", -1.0, 0.0)), 0.0)
        f["trade_date"] = pd.to_datetime(f["trade_date"])
        f = f.merge(s[["trade_date", "symbol", "_sb"]], on=["trade_date", "symbol"], how="left")
    else:
        f["_sb"] = np.nan

    def per(g):
        g = g.copy()
        roll = lambda x: x.rolling(n, min_periods=max(3, n - 2)).mean()  # noqa: E731
        above = (g["close"] > g["sma_20"]).astype(float).where(g["sma_20"].notna())
        slope = np.sign(g["sma_20"] - g["sma_20"].shift(n))
        g["w_trend"] = (0.7 * (2 * roll(above) - 1) + 0.3 * slope).clip(-1, 1)
        av = (g["close"] > g["vwap"]).astype(float).where(g["vwap"].notna())
        g["w_vwap"] = 2 * roll(av) - 1
        brk = ((g["close"] > g["high"].shift(1)).astype(float) - (g["close"] < g["low"].shift(1)).astype(float))
        g["w_levels"] = (brk.rolling(n, min_periods=3).sum() / 3.0).clip(-1, 1)
        g["w_run_up"] = (g["ret_5d_pct"] / (wk["run_up_full_atr"] * g["atr_14_pct"])).clip(-1, 1)
        dv = ((g["deliv_rvol_20"] - 1).clip(-1, 1) * np.sign(g["ret_1d_pct"])).where(g["deliv_rvol_20"].notna())
        g["w_delivery"] = roll(dv)
        bt = g["buildup"].map({"price_up_oi_up": 1.0, "price_up_oi_down": 0.5, "price_down_oi_up": -1.0,
                               "price_down_oi_down": -0.5}).astype(float)
        mix = roll(bt.fillna(0).where(g["buildup"].notna() | g["fut_oi_shares"].notna()))
        steady = g["_sb"].rolling(n, min_periods=1).mean()
        g["w_oi"] = np.where(steady.notna(), 0.7 * mix + 0.3 * steady, mix)
        return g
    out = f.groupby("symbol", group_keys=False, sort=False)[f.columns.tolist()].apply(per)
    w = wk["weights"]
    keys = ["trend", "vwap", "levels", "run_up", "delivery", "oi"]
    num = sum(out[f"w_{k}"].fillna(0) * w[k] for k in keys)
    den = sum(out[f"w_{k}"].notna().astype(float) * w[k] for k in keys)
    out["weekly_score"] = (100.0 * num / den.replace(0, np.nan)).round(1)
    out["weekly_category"] = out["weekly_score"].map(lambda x: category(x, wk["bands"]))
    return out[["trade_date", "symbol", "weekly_score", "weekly_category"] + [f"w_{k}" for k in keys]]


def cards(f: pd.DataFrame, wkf: pd.DataFrame, sb: pd.DataFrame | None, l90: pd.DataFrame | None,
          at: pd.DataFrame | None, as_of, c: dict, tvmap: dict) -> dict:
    """The tray cards: for each stock, its category and score as of `as_of`, why, and its last 5 sessions."""
    n = c["weekly"]["sessions"]
    f = f.copy()
    f["trade_date"] = pd.to_datetime(f["trade_date"])
    wkf = wkf.copy()
    wkf["trade_date"] = pd.to_datetime(wkf["trade_date"])
    idx = lambda d: d.set_index(["trade_date", "symbol"]) if d is not None and len(d) else None  # noqa: E731
    sbi, l9i, ati = idx(_dated(sb)), idx(_dated(l90)), idx(_dated(at))
    wi = wkf.set_index(["trade_date", "symbol"])
    days = sorted(f.trade_date.unique())
    last_days = [d for d in days if d <= pd.Timestamp(as_of)][-n:]
    out = {}
    for sym, g in f[f.trade_date.isin(last_days)].groupby("symbol"):
        g = g.sort_values("trade_date")
        key = (pd.Timestamp(as_of), sym)
        if key not in wi.index:
            continue
        wr = wi.loc[key]
        rows = []
        for _, r in g.iterrows():
            k = (r["trade_date"], sym)
            s = sbi.loc[k] if sbi is not None and k in sbi.index else None
            l9 = l9i.loc[k] if l9i is not None and k in l9i.index else None
            a = ati.loc[k] if ati is not None and k in ati.index else None
            if l9 is not None and isinstance(l9, pd.DataFrame):
                l9 = l9.iloc[-1]
            rows.append({
                "date": str(r["trade_date"])[:10], "close": _f(r["close"]), "ret_pct": _f(r["ret_1d_pct"]),
                "high": _f(r["high"]), "low": _f(r["low"]), "vwap": _f(r.get("vwap")),
                "above_sma20": None if pd.isna(r.get("sma_20")) else bool(r["close"] > r["sma_20"]),
                "above_vwap": None if pd.isna(r.get("vwap")) else bool(r["close"] > r["vwap"]),
                "delivery_pct": _f(r.get("delivery_pct")), "deliv_vs_normal": _f(r.get("deliv_rvol_20")),
                "oi_chg_pct": _f(r.get("oi_chg_1d_pct")), "buildup": r.get("buildup") if isinstance(r.get("buildup"), str) else None,
                "steady": None if s is None else {"side": s["side"] if isinstance(s["side"], str) else None,
                                                  "score": _f(s["score"]), "strong": bool(s["strong"])},
                "last90": None if l9 is None else {"side": l9["side"] if isinstance(l9["side"], str) else None,
                                                   "score": _f(l9["score"]), "qualifies": bool(l9["qualifies"])},
                "algo_day": None if a is None else {"algo": bool(a["algo_day"]), "side": a["side"] if isinstance(a["side"], str) else None},
            })
        first, lastr = g.iloc[0], g.iloc[-1]
        pc = first["close"] / (1 + (first["ret_1d_pct"] or 0) / 100) if pd.notna(first["ret_1d_pct"]) else None
        out[sym] = {
            "symbol": sym, "tv_symbol": tvmap.get(sym, sym), "as_of": str(pd.Timestamp(as_of))[:10],
            "category": wr["weekly_category"], "score": _f(wr["weekly_score"]),
            "readings": {k: _f(wr[f"w_{k}"]) for k in ("trend", "vwap", "levels", "run_up", "delivery", "oi")},
            "week_move_pct": None if pc is None else round(100 * (lastr["close"] / pc - 1), 2),
            "week_high": _f(g["high"].max()), "week_low": _f(g["low"].min()),
            "range_atr": _f((g["high"].max() - g["low"].min()) / lastr["atr_14"]) if pd.notna(lastr.get("atr_14")) and lastr["atr_14"] else None,
            "sma20": _f(lastr.get("sma_20")), "atr": _f(lastr.get("atr_14")), "sector": lastr.get("tv_sector"),
            "days": rows, "why": why(wr, rows),
        }
    return out


def why(wr, rows) -> list[str]:
    """Plain-English reasons, strongest first."""
    names = {"trend": ("above its 20-day average", "below its 20-day average"),
             "vwap": ("closing above the day's VWAP", "closing below the day's VWAP"),
             "levels": ("breaking previous-day highs", "breaking previous-day lows"),
             "run_up": ("a strong run-up", "a strong fall"),
             "delivery": ("heavy delivery on up days", "heavy delivery on down days"),
             "oi": ("long build-up in futures", "short build-up in futures")}
    items = []
    for k, (up, dn) in names.items():
        v = wr.get(f"w_{k}")
        if v is None or pd.isna(v) or abs(v) < 0.3:
            continue
        items.append((abs(v), up if v > 0 else dn))
    items.sort(reverse=True)
    out = [t for _, t in items[:4]]
    strong = [r["date"][5:] for r in rows if r.get("steady") and r["steady"]["strong"]]
    if strong:
        out.append(f"strong steady OI build-up on {', '.join(strong)}")
    return out or ["no clear direction over the week"]


def _dated(d):
    if d is None or not len(d):
        return None
    d = d.copy()
    d["trade_date"] = pd.to_datetime(d["trade_date"])
    return d


def _f(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if not np.isfinite(v) else round(v, 4)
