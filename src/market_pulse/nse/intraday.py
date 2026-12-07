"""Module 1 (Last 90) and Module 2 (Algo Trail): pure rules on 15-minute candles. No database here.

Used live by Market Pulse on every scan, and at night by intraday_daily.py on the stored scans.

A candle is a dict with the scan's columns for ONE stock at ONE capture time (candle END, India time):
    time 'HH:MM', close, volume, doi_k, avg_oi_added_k, oi_added_pct, oi_reduced_pct, ov_pct_avg, price_pct,
    and, once Screener 2 has them: candle_high, candle_low, day_high, day_low, vwap, fut_volume, fut_close.
Missing columns use the documented fallbacks, and every result lists the fallbacks it used. The rules switch to
the real columns automatically as soon as they appear.
"""
from __future__ import annotations

import datetime as dt
import csv
import math


def _num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def result_dates(path) -> dict[str, set[dt.date]]:
    out: dict[str, set[dt.date]] = {}
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as source:
            for row in csv.DictReader(line for line in source if not line.lstrip().startswith("#") and line.strip()):
                try:
                    symbol = row["symbol"].strip().upper()
                    day = dt.date.fromisoformat(row["result_date"].strip())
                except (KeyError, ValueError, AttributeError):
                    continue
                if symbol:
                    out.setdefault(symbol, set()).add(day)
    return out


def results_next_session(symbol, day, dates, holidays, trading_days=()):
    if not dates:
        return None
    next_day = day + dt.timedelta(days=1)
    while next_day.weekday() >= 5 or next_day.isoformat() in holidays:
        next_day += dt.timedelta(days=1)
    next_day = min((d for d in trading_days if day < d < next_day), default=next_day)
    return next_day in dates.get(symbol, ())


def last90_context(row):
    return {"atr": row["atr_14"], "conviction_long": row.get("conviction_rank_long"),
            "conviction_short": row.get("conviction_rank_short"), "in_ban_next": bool(row.get("in_ban_next") or False),
            "fut_turnover_avg_cr": row.get("fut_turnover_avg_cr"), "cooked": False, "trail_block": None,
            "lot_size": row.get("lot_size"), "sector": row.get("tv_sector")}


def effective_doi(candles: list[dict]) -> list[dict]:
    """Give every candle of ONE stock's day (oldest first) its effective ΔOI, in place, and return the list.

    Why (rule change of 29 Nov 2026): Screener 2 marks a candle's ΔOI invalid when EITHER futures month has no OI
    print in that candle. After a roll the next month is thin: on 27 Nov 2026 only 47% of candles were valid, so
    steady build-ups were badly undercounted. OI can only change with a trade, and v2.09 exports each month's own OI,
    so the change is rebuilt month by month:
        a month with a print now   -> its change since its last print TODAY (or Screener 2's own Near/Next ΔOI)
        a month with no print now  -> 0 for this candle (its change shows at its next print)
        the first candle of the day uses Screener 2's Near/Next ΔOI (against yesterday's last print).
    A candle Screener 2 marks valid keeps Screener 2's own ΔOI exactly. The roll morning (roll day, first candle)
    and a first candle with no Near ΔOI stay unusable. Adds: doi_eff_k (thousands of shares) and
    oi_added_eff_pct (100 x ΔOI / Screener 2's average addition, 0 when the candle cut OI)."""
    last = {"near": None, "next": None}
    for i, c in enumerate(candles):
        eff = None
        roll_morning = _num(c.get("roll_day")) == 1 and i == 0
        if _num(c.get("doi_valid")) == 1 and _num(c.get("doi_k")) is not None and not roll_morning:
            n1, n2 = _num(c.get("near_doi")), _num(c.get("next_doi"))
            eff = ((n1 or 0) + (n2 or 0)) / 1000.0 if (n1 is not None or n2 is not None) else _num(c.get("doi_k"))
        elif not roll_morning and (c.get("near_oi") is not None or c.get("near_doi") is not None
                                   or c.get("doi_valid") is not None):
            parts = []
            for leg in ("near", "next"):
                oi, d = _num(c.get(f"{leg}_oi")), _num(c.get(f"{leg}_doi"))
                if d is not None:
                    parts.append(d)
                elif oi is None:
                    parts.append(0.0 if i > 0 else (0.0 if leg == "next" else None))
                elif last[leg] is not None:
                    parts.append(oi - last[leg])
                else:
                    parts.append(None if i == 0 else 0.0)
            if all(p is not None for p in parts):
                eff = sum(parts) / 1000.0
        if eff is None and c.get("near_oi") is None and c.get("doi_valid") is None:
            eff = _num(c.get("doi_k"))            # an older export: Screener 2's ΔOI (k) as given
        for leg in ("near", "next"):
            if _num(c.get(f"{leg}_oi")) is not None:
                last[leg] = _num(c.get(f"{leg}_oi"))
        c["doi_eff_k"] = eff
        avg = yardstick(c)
        c["oi_added_eff_pct"] = None if eff is None or not avg else (100.0 * eff / avg if eff > 0 else 0.0)
    return candles


def roll_window(day: dt.date, expiries: list, holidays: list | None = None, before: int = 4) -> bool:
    """True on the rollover sessions: the last `before` + 1 sessions up to and including a stock expiry, and the
    first session after it. Why (checked on the 16-27 Nov 2026 history): in those sessions TradingView's intraday OI
    shows next-month additions while most of the near-month unwinding only appears after 15:00 or overnight
    (RELIANCE, 18 Nov: TradingView +36 million shares by 15:00, NSE's final +3.8 million). So intraday ΔOI then
    overstates fresh positions: the steady build-up is not trusted, and these days stay out of the yardstick."""
    hol = [str(h) for h in (holidays or [])]
    exps = sorted(e if isinstance(e, dt.date) else dt.date.fromisoformat(str(e)[:10]) for e in expiries)
    import numpy as np
    for e in exps:
        if e >= day and np.busday_count(day, e, holidays=hol) <= before:
            return True
        if e < day and np.busday_count(e, day, holidays=hol) == 1:
            return True
    return False


def apply_yardstick(candles: list[dict], ys_k: float | None, note: str | None = None) -> list[dict]:
    """Use our own yardstick (average OI addition in thousands of shares, rollover sessions left out) for these
    candles: sets yardstick_k and recomputes oi_added_eff_pct. None keeps Screener 2's Avg OI added (k)."""
    if not ys_k:
        return candles
    for c in candles:
        c["yardstick_k"] = ys_k
        if note:
            c["yardstick_note"] = note
        eff = c.get("doi_eff_k")
        c["oi_added_eff_pct"] = None if eff is None else (100.0 * eff / ys_k if eff > 0 else 0.0)
    return candles


def yardstick(c: dict):
    """The average addition a candle is measured against: ours (rollover left out) when set, else Screener 2's."""
    return _num(c.get("yardstick_k")) or _num(c.get("avg_oi_added_k"))


def day_additions(candles: list[dict]) -> tuple[float, int]:
    """(sum, count) of the day's OI-adding candles (effective ΔOI, thousands of shares): one day's share of a yardstick."""
    pos = [c["doi_eff_k"] for c in candles if c.get("doi_eff_k") is not None and c["doi_eff_k"] > 0]
    return float(sum(pos)), len(pos)


def doi_ok(c: dict) -> bool:
    """True when this candle's ΔOI can be used. With the effective ΔOI (effective_doi) a candle is usable unless it
    is the roll morning or its first-candle ΔOI is unknown; without it, Screener 2's own 'ΔOI valid' flag and the
    roll-day flag decide (as before). An unusable candle never counts as a slice, a spike or late build."""
    if "doi_eff_k" in c:
        return c["doi_eff_k"] is not None
    return _num(c.get("doi_valid")) != 0 and _num(c.get("roll_day")) != 1


def doi_k(c: dict):
    """This candle's ΔOI in THOUSANDS OF SHARES (near + next), or None when it must not be used.
    v2.09 gives Near ΔOI and Next ΔOI in shares; older files give ΔOI (k), also in thousands of shares.
    TradingView OI is always in shares: never multiply it by a lot size."""
    if "doi_eff_k" in c:
        return c["doi_eff_k"]
    if not doi_ok(c):
        return None
    n1, n2 = _num(c.get("near_doi")), _num(c.get("next_doi"))
    if n1 is not None or n2 is not None:
        return ((n1 or 0) + (n2 or 0)) / 1000.0
    return _num(c.get("doi_k"))


def added_pct(c: dict):
    """OI added % of the candle: the effective one when there is one, else Screener 2's column."""
    if "oi_added_eff_pct" in c:
        return c["oi_added_eff_pct"]
    return _num(c.get("oi_added_pct"))


def fut_vol(c: dict):
    """This candle's near + next futures volume in SHARES, or None."""
    v1, v2 = _num(c.get("near_fut_volume")), _num(c.get("next_fut_volume"))
    if v1 is not None or v2 is not None:
        return (v1 or 0) + (v2 or 0)
    return _num(c.get("fut_volume"))


def _mins(t: str) -> int:
    h, m = t.split(":")[:2]
    return int(h) * 60 + int(m)


def is_pre_holiday(day: dt.date, holidays: list[str]) -> bool:
    """True when the next weekday is a known NSE holiday (Fridays are counted separately)."""
    nxt = day + dt.timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += dt.timedelta(days=1)
    return nxt.isoformat() in set(holidays or [])


# ============================================================================ Module 1: LAST 90
def last90(candles: list[dict], nifty: list[dict] | None, ctx: dict | None, cfg: dict, *, day: dt.date,
           history_units: list[float] | None = None, tide: str | None = None, side_threshold: dict | None = None,
           is_expiry_today: bool = False, results_next_morning: bool | None = None, roll: bool = False) -> dict | None:
    """Score the late session for one stock. Returns None when there is nothing late to read yet.

    history_units: this stock's net late OI build (in average-addition units) on earlier sessions,
    newest last, used for the 'top 20% of the last 20 sessions' test (the stock's own late-session normal).
    """
    c = cfg["last90"]
    w = c["weights"]
    start = _mins(c["window_start"])
    cs = sorted((x for x in candles if x.get("time")), key=lambda x: _mins(x["time"]))
    base = [x for x in cs if _mins(x["time"]) <= start]
    late = [x for x in cs if _mins(x["time"]) > start]
    if not late:
        return None
    fallbacks, notes = [], []
    ref = _num(base[-1].get("close")) if base else None
    if ref is None:
        ref = _num(late[0].get("close"))
        fallbacks.append("no 14:00 scan: the first late close is the starting price")
    now = late[-1]
    close = _num(now.get("close"))
    if close is None or ref is None:
        return None
    gain = close - ref
    side = "long" if gain > 0 else ("short" if gain < 0 else None)
    sgn = 1 if side == "long" else -1
    avg = yardstick(now) or next((yardstick(x) for x in reversed(late)
                                                   if yardstick(x)), None)
    dois = [doi_k(x) for x in late]
    excluded = [x["time"] for x in late if not doi_ok(x)]
    if excluded:
        notes.append(f"ΔOI left out for {', '.join(excluded)} (ΔOI not valid, or a roll day)")
    net = sum(d for d in dois if d is not None)
    units = (net / avg) if avg else None
    five = late[:5]
    readings = {}

    # 1. late build (25): 3+ units AND top 20% of the stock's last 20 sessions
    provisional = False
    lb = units is not None and units >= c["late_build_min_units"]
    hist = [h for h in (history_units or []) if h is not None][-c["late_normal_sessions"]:]
    if lb:
        if len(hist) >= c["late_normal_sessions"]:
            rank = 100.0 * sum(h < units for h in hist) / len(hist)
            lb = rank >= c["late_build_top_rank"]
        else:
            provisional = True
            notes.append(f"own late-session normal has {len(hist)} of {c['late_normal_sessions']} sessions: "
                         f"the top-20% test is not applied yet (provisional)")
    readings["late_build"] = {"pass": bool(lb), "units": None if units is None else round(units, 2)}

    # 2. persistence (20): 3+ of the 5 late candles with an above-average addition
    above = sum(1 for x in five if doi_ok(x) and (added_pct(x) or 0) > 100)
    readings["persistence"] = {"pass": above >= c["persistence_min_candles"], "candles": above}

    # 3. evenness (10): no single candle holds more than half of the late additions
    pos = [d for d in dois if d is not None and d > 0]
    share = (max(pos) / sum(pos)) if pos and sum(pos) > 0 else None
    readings["evenness"] = {"pass": share is not None and share <= c["evenness_max_share"],
                            "largest_share": None if share is None else round(share, 2)}

    # 4. close strength (20): top quarter of the day's range, above today's VWAP, small give-back in the last candle
    hi = _num(now.get("day_high"))
    lo = _num(now.get("day_low"))
    if hi is None or lo is None:
        closes = [_num(x.get("close")) for x in cs if _num(x.get("close")) is not None]
        hi, lo = max(closes), min(closes)
        fallbacks.append("day range from the scans' closes (no day high/low column yet)")
    pos_in_range = (close - lo) / (hi - lo) if hi > lo else 0.5
    sub = {"range": (pos_in_range >= 1 - c["close_top_share"]) if side == "long" else (pos_in_range <= c["close_top_share"])}
    vwap = _num(now.get("vwap"))
    if vwap is not None:
        sub["vwap"] = (close > vwap) if side == "long" else (close < vwap)
    else:
        fallbacks.append("VWAP test skipped (no VWAP column yet); its weight is shared within close strength")
    prev_close = _num(late[-2].get("close")) if len(late) >= 2 else ref
    last_move = close - prev_close
    if side and abs(gain) > 0:
        sub["giveback"] = (-last_move * sgn) < c["giveback_max_share"] * abs(gain)
    cs_pass = bool(side) and all(sub.values())
    readings["close_strength"] = {"pass": cs_pass, "position_in_range": round(pos_in_range, 2), "tests": sub}

    # 5. direction (15): price up since 14:00 AND up more than Nifty over the same window
    nifty_ret = None
    if nifty:
        nb = [x for x in nifty if _mins(x["time"]) <= start]
        nl = [x for x in nifty if start < _mins(x["time"]) <= _mins(now["time"])]
        if nb and nl and _num(nb[-1].get("close")) and _num(nl[-1].get("close")):
            nifty_ret = _num(nl[-1]["close"]) / _num(nb[-1]["close"]) - 1
    stock_ret = close / ref - 1
    if nifty_ret is None:
        fallbacks.append("no Nifty row in the scans: direction checks the price only")
        dir_pass = side is not None
    else:
        dir_pass = side is not None and (stock_ret - nifty_ret) * sgn > 0
    readings["direction"] = {"pass": bool(dir_pass), "stock_pct": round(100 * stock_ret, 2),
                             "nifty_pct": None if nifty_ret is None else round(100 * nifty_ret, 2)}

    # 6. holding (10): late ΔOI / late futures volume (both near + next, both in SHARES) above its usual level
    valid_late = [x for x in late if doi_ok(x)]
    fv = [fut_vol(x) for x in valid_late]
    usual = next((_num(x.get("avg_ov_ratio_pct")) for x in reversed(late) if _num(x.get("avg_ov_ratio_pct")) is not None), None)
    if valid_late and all(v is not None for v in fv) and sum(fv) > 0:
        late_doi_shares = 1000.0 * sum(doi_k(x) or 0 for x in valid_late)
        hold_ratio = 100.0 * late_doi_shares / sum(fv)          # the late OV ratio %, shares / shares
        if usual is not None:
            hold = late_doi_shares > 0 and hold_ratio > usual
        else:
            hold = late_doi_shares > 0
            fallbacks.append("no Avg OV ratio % column: holding passes on any positive late carry")
    else:
        ov = [_num(x.get("ov_pct_avg")) for x in late if _num(x.get("ov_pct_avg")) is not None]
        hold_ratio = (sum(ov) / len(ov)) if ov else None
        hold = hold_ratio is not None and hold_ratio > 100 and net > 0
        fallbacks.append("holding uses OV % of avg (no futures volume column yet)")
    readings["holding"] = {"pass": bool(hold), "value": None if hold_ratio is None else round(hold_ratio, 4),
                           "usual": usual}

    score = sum(w[k] for k, r in readings.items() if r["pass"])
    # hard rule: direction and close disagree -> no BTST; record late absorption for the swing engine
    disagree = readings["direction"]["pass"] != readings["close_strength"]["pass"]
    late_absorption = bool(disagree and readings["late_build"]["pass"])
    # context from the daily engine
    ctx_pts = 0
    if ctx and side and side_threshold:
        opp = "short" if side == "long" else "long"
        if (ctx.get(f"conviction_{side}") or 0) >= side_threshold.get(side, 999):
            ctx_pts = c["context_same_side"]
        elif (ctx.get(f"conviction_{opp}") or 0) >= side_threshold.get(opp, 999) or ctx.get("trail_block") == side:
            ctx_pts = c["context_against"]
    total = score + ctx_pts

    vetoes = []
    if disagree:
        vetoes.append("direction and close disagree (hard rule)")
    if side is None:
        vetoes.append("price flat since 14:00")
    if ctx:
        if ctx.get("in_ban_next"):
            vetoes.append("F&O ban")
        if ctx.get("cooked"):
            vetoes.append("cooked data yesterday")
        turnover = _num(ctx.get("fut_turnover_avg_cr"))
        if turnover is None or turnover < cfg["vetoes"]["min_avg_futures_turnover_cr"]:
            vetoes.append("futures liquidity below the minimum")
        if ctx.get("trail_block") == side:
            vetoes.append("block rule: confirmed Algo Trail on the other side")
    else:
        notes.append("no end-of-day context for this stock yet")
    if is_expiry_today:
        vetoes.append("expiry day: never trade BTST/STBT")
    elif roll and c.get("veto_in_roll_window", True):
        vetoes.append("rollover session: late OI is mostly rolls, and TradingView shows the near-month unwinding late")
    if tide == ("risk_off" if side == "long" else "risk_on"):
        vetoes.append(f"tide against ({tide.replace('_', '-')})")
    if results_next_morning:
        vetoes.append("results next morning")
    elif results_next_morning is None:
        notes.append("results date not checked")
    special = day.weekday() == 4 or is_pre_holiday(day, c.get("known_holidays", []))
    need = c["qualify_score_friday_preholiday"] if special else c["qualify_score"]

    plan = None
    atr = _num((ctx or {}).get("atr"))
    if side and atr:
        lows = [_num(x.get("candle_low" if side == "long" else "candle_high")) for x in late]
        if any(v is None for v in lows):
            lows = [_num(x.get("close")) for x in late] + [ref]
            fallbacks.append("stop from the late closes (no candle high/low column yet)")
        ext = min(v for v in lows if v is not None) if side == "long" else max(v for v in lows if v is not None)
        stop = ext - c["stop_atr_buffer"] * atr if side == "long" else ext + c["stop_atr_buffer"] * atr
        risk = (close - stop) * sgn
        target = close + sgn * c["target_atr"] * atr
        plan = {"entry": round(close, 2), "stop": round(stop, 2), "target": round(target, 2),
                "risk_atr": round(risk / atr, 2), "rr": round(c["target_atr"] * atr / risk, 2) if risk > 0 else None,
                "time_exit": f"next session {c['time_exit']}", "instrument": "futures" if side == "short" else "futures (preferred) or cash",
                "entry_window": "15:15 to 15:30"}
        if risk <= 0 or risk > c["max_stop_atr"] * atr:
            vetoes.append(f"stop is {risk / atr:.2f} ATR away (more than {c['max_stop_atr']})")
    elif side:
        notes.append("no ATR yet: plan needs the nightly run")
    qualifies = bool(side) and total >= need and not vetoes
    return {"side": side, "score": score, "context": ctx_pts, "total": total, "need": need, "qualifies": qualifies,
            "late_absorption": late_absorption, "readings": readings, "vetoes": vetoes, "notes": notes,
            "fallbacks": sorted(set(fallbacks)), "provisional": provisional or bool(fallbacks), "plan": plan,
            "scan_time": now["time"], "late_candles": len(late), "special_day": special,
            "units": None if units is None else round(units, 2), "excluded_candles": excluded}


# ============================================================================ Module 2: ALGO TRAIL
def algo_day(candles: list[dict], cfg: dict, *, atr: float | None, prev_close: float | None,
             impact_history: list[float] | None = None, basis_change: float | None = None,
             arbitrage: bool = False) -> dict:
    """Classify one stock's day from its 15-minute candles (Module 2)."""
    a = cfg["algo_trail"]
    cs = sorted((x for x in candles if x.get("time")), key=lambda x: _mins(x["time"]))
    n = len(cs)
    ok = [doi_ok(x) for x in cs]  # invalid-ΔOI and roll-day candles are never slices or spikes
    pct = [(added_pct(x) or 0) if ok[i] else 0 for i, x in enumerate(cs)]
    slices = [i for i, p in enumerate(pct) if a["slice_min_pct"] <= p <= a["slice_max_pct"]]
    spikes = sum(1 for p in pct if p > a["slice_max_pct"])
    avg = next((yardstick(x) for x in reversed(cs) if yardstick(x)), None)
    dois = [doi_k(x) or 0 for x in cs]
    net_units = (sum(dois) / avg) if avg else None
    is_algo = bool(n and len(slices) / n >= a["algo_day_min_slice_share"] and spikes <= a["algo_day_max_spikes"]
                   and net_units is not None and net_units >= a["algo_day_min_net_units"])
    # side: price direction of each slice candle
    closes = [_num(x.get("close")) for x in cs]
    ups = downs = 0
    for i in slices:
        prev = closes[i - 1] if i > 0 else prev_close
        if prev is None or closes[i] is None:
            continue
        ups += closes[i] > prev
        downs += closes[i] < prev
    side = None
    tot = ups + downs
    day_close = next((c for c in reversed(closes) if c is not None), None)
    move = (day_close - prev_close) if (day_close is not None and prev_close) else None
    flat = move is not None and atr and abs(move) < cfg["signals"]["flat_price_atr"] * atr
    if tot and ups / tot >= a["side_min_share"]:
        side = "long"
    elif tot and downs / tot >= a["side_min_share"]:
        side = "short"
    if flat and basis_change is not None and side is None:
        side = "long" if basis_change > 0 else ("short" if basis_change < 0 else None)
    pos = [d for d in dois if d > 0]
    even = bool(pos) and max(pos) / sum(pos) <= cfg["last90"]["evenness_max_share"]
    impact = (abs(move) / atr / net_units) if (move is not None and atr and net_units and net_units > 0) else None
    hist = [h for h in (impact_history or []) if h is not None][-a["low_impact_days"]:]
    low_impact = None
    if impact is not None and len(hist) >= 5:
        low_impact = (sum(h < impact for h in hist) / len(hist)) <= a["low_impact_calm_share"]
    if arbitrage and flat:
        is_algo = False
    return {"candles": n, "slice_candles": len(slices), "spikes": spikes,
            "net_units": None if net_units is None else round(net_units, 2), "algo_day": is_algo, "side": side,
            "low_impact": low_impact, "impact": impact, "arbitrage": bool(arbitrage and flat), "even": even,
            "excluded_candles": sum(1 for x in ok if not x),
            "provisional": len(hist) < a["low_impact_days"]}


def trail(days: list[dict], cfg: dict, size_history: list[float] | None = None) -> dict:
    """Combine the last 10 sessions of algo_day() results (oldest first) into the Algo Trail."""
    a = cfg["algo_trail"]
    win = days[-a["confirm_window"]:]
    algo = [d for d in win if d.get("algo_day")]
    sides = [d["side"] for d in algo if d.get("side")]
    top = max(set(sides), key=sides.count) if sides else None
    same = (sides.count(top) / len(algo)) if algo and top else 0.0
    confirmed = len(algo) >= a["confirm_min_days"] and same >= a["confirm_same_side_share"]
    w = a["weights"]
    size = sum((d.get("net_units") or 0) for d in algo)
    hist = [h for h in (size_history or []) if h is not None][-a["size_window"]:]
    size_top = bool(hist) and (sum(h < size for h in hist) / len(hist)) * 100 >= a["size_top_rank"]
    score = (w["trail_days"] * len(algo) / a["confirm_window"] + w["side_consistency"] * same
             + w["low_impact"] * (sum(1 for d in algo if d.get("low_impact")) / len(algo) if algo else 0)
             + w["evenness"] * (sum(1 for d in algo if d.get("even")) / len(algo) if algo else 0)
             + (w["size"] if size_top else 0))
    return {"trail_days_10": len(algo), "trail_side": top, "trail_same_side_share": round(same, 2),
            "trail_confirmed": confirmed, "trail_score": round(score, 1), "trail_size_units": round(size, 2),
            "provisional": len(days) < a["confirm_window"] or len(hist) < 20}


# ============================================================================ Module 3: STEADY BUILD-UP
def steady_buildup(candles: list[dict], cfg: dict, *, prev_close: float | None = None, roll: bool = False) -> dict | None:
    """Arhaan's strong signal (29 Nov 2026): OI added in above-average slices, candle after candle, through the day,
    with a decent OV ratio (the OI kept per share traded), and the price agreeing. Any interval (5 or 15 minutes):
    every reading is a share of the day's own candles against Screener 2's own yardsticks for that interval.

    Readings (weights in strategy_config.json "steady_buildup"):
      share     added candles / usable candles so far       (an added candle: effective OI added % > 100)
      count     how many added candles                      (full marks at count_full)
      ov        their mean OV ratio against the stock's usual OV ratio (Avg OV ratio %, Screener 2 col 32)
      evenness  no single added candle holds more than half of the added OI
      price     long: above today's VWAP and above the previous close (short: the mirror)
    Side: the price direction of the added candles (60%+ one way). Returns None when there are no candles."""
    s = cfg["steady_buildup"]
    w = s["weights"]
    cs = sorted((x for x in candles if x.get("time")), key=lambda x: _mins(x["time"]))
    if not cs:
        return None
    if not any("doi_eff_k" in x for x in cs):
        effective_doi(cs)
    usable = [x for x in cs if doi_ok(x)]
    closes = [_num(x.get("close")) for x in cs]
    pc = prev_close if prev_close is not None else _num(cs[0].get("pd_close"))
    added, ups, downs, ovs = [], 0, 0, []
    for i, x in enumerate(cs):
        if not doi_ok(x) or (added_pct(x) or 0) <= s["above_pct"]:
            continue
        added.append(x)
        prev = closes[i - 1] if i > 0 else pc
        if prev is not None and closes[i] is not None:
            ups += closes[i] > prev
            downs += closes[i] < prev
        fv = fut_vol(x)
        d = doi_k(x)
        if fv and d is not None:
            ov = 100.0 * d * 1000.0 / fv
            if abs(ov) <= 100:
                ovs.append(ov)
    n_use, n_add = len(usable), len(added)
    share = n_add / n_use if n_use else 0.0
    tot = ups + downs
    side = "long" if tot and ups / tot >= s["side_min_share"] else ("short" if tot and downs / tot >= s["side_min_share"] else None)
    usual = next((_num(x.get("avg_ov_ratio_pct")) for x in reversed(cs) if _num(x.get("avg_ov_ratio_pct"))), None)
    notes = []
    ov_mean = sum(ovs) / len(ovs) if ovs else None
    if ov_mean is not None and usual:
        ov_vs = ov_mean / usual
    else:
        ov_vs = None
        notes.append("the usual OV ratio or futures volume is missing, so OV cannot confirm the build-up")
    pos = [doi_k(x) for x in added if (doi_k(x) or 0) > 0]
    even = bool(pos) and max(pos) / sum(pos) <= s["evenness_max_share"]
    now = cs[-1]
    cl, vw = _num(now.get("close")), _num(now.get("vwap"))
    price_ok = None
    if side and cl is not None:
        sgn = 1 if side == "long" else -1
        tests = [(cl - pc) * sgn > 0] if pc else []
        if vw is not None:
            tests.append((cl - vw) * sgn > 0)
        price_ok = bool(tests) and all(tests)
    avg = next((yardstick(x) for x in reversed(cs) if yardstick(x)), None)
    net = sum(d for d in (doi_k(x) for x in usable) if d is not None)
    parts = {
        "share": min(1.0, share / s["share_full"]),
        "count": min(1.0, n_add / s["count_full"]),
        "ov": None if ov_vs is None else max(0.0, min(1.0, ov_vs / s["ov_full_ratio"])),
        "evenness": 1.0 if even else 0.0,
        "price": None if price_ok is None else float(price_ok),
    }
    have = {k: v for k, v in parts.items() if v is not None}
    wsum = sum(w[k] for k in have)
    score = round(100.0 * sum(w[k] * v for k, v in have.items()) / wsum, 1) if wsum and side else 0.0
    strong = bool(side and score >= s["strong_score"] and n_add >= s["min_candles"] and share >= s["min_share"]
                  and ov_vs is not None and ov_vs >= s["ov_good_ratio"] and net > 0 and not roll)
    if roll:
        notes.append("rollover session: intraday OI overstates fresh positions, so this build-up is not trusted")
    return {"side": side, "score": score, "strong": strong, "candles": len(cs), "usable_candles": n_use,
            "added_candles": n_add, "share": round(share, 3), "ov_mean": None if ov_mean is None else round(ov_mean, 2),
            "ov_usual": usual, "ov_vs_usual": None if ov_vs is None else round(ov_vs, 2), "even": even,
            "price_ok": price_ok, "net_units": None if not avg else round(net / avg, 2), "scan_time": now["time"],
            "parts": {k: None if v is None else round(v, 2) for k, v in parts.items()}, "notes": notes, "roll_window": roll,
            "provisional": ov_vs is None or avg is None}
