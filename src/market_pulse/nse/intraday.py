"""Module 3 (steady build-up) and its helpers: pure rules on intraday candles. No database here.

Used live by Market Pulse on every scan (web/market_view.py).

A candle is a dict with the scan's columns for ONE stock at ONE capture time (candle END, India time):
    time 'HH:MM', close, volume, doi_k, avg_oi_added_k, oi_added_pct, oi_reduced_pct, ov_pct_avg, price_pct,
    and, once Screener 2 has them: candle_high, candle_low, day_high, day_low, vwap, fut_volume, fut_close.
Missing columns use the documented fallbacks, and every result lists the fallbacks it used. The rules switch to
the real columns automatically as soon as they appear.
"""
from __future__ import annotations

import datetime as dt
import math


def _num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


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


# Module 1 (Last 90) and Module 2 (Algo Trail) were removed on 15 Dec 2026 (tracker 19): nothing called them, their
# tables were never written, and "which flow is an algorithm" cannot be checked from 15-minute OI slices.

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
