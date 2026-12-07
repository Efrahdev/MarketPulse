"""Legacy momentum calculations using official NSE EOD observations."""
from __future__ import annotations

import math
import statistics

from market_pulse.calculations import oic as OIC


DEFAULTS = {
    "sessions": 3,
    "weights": {"oi_close": 30, "price": 20, "vwap": 15, "oi_price": 15, "build": 10, "delivery": 10},
    "bias_mix": 0.7,          # bias = 0.7 x oi_close + 0.3 x price
    "bias_band": 0.2,         # |bias| below this is neutral
    "oi_close_full_atr": 0.75,
    "price_full_atr": 1.5,
    "vwap_full_atr": 1.0,
    "oi_full_x": 2.0,         # OI change at twice the usual 3-session change counts in full
    "oi_usual_fallback_pct": 3.0,
    "delivery_full_pp": 8.0,
    "atr_days": 14,
    "oi_hist_days": 40,
    "price_flat_atr": 0.1,    # a 3-session move smaller than this many ATRs is flat: OI is then read as neither side
    "min_weight_share": 0.5,  # score a stock only when at least half the weight can be read
}
FACTORS = ["oi_close", "price", "vwap", "oi_price", "build", "delivery"]
def _cfg(cfg: dict) -> dict:
    c = {**DEFAULTS, **((cfg or {}).get("momentum") or {})}
    c["weights"] = {**DEFAULTS["weights"], **(((cfg or {}).get("momentum") or {}).get("weights") or {})}
    c["event_above"] = float((cfg or {}).get("oi_event_above", 100))
    c["shock_min"] = float(((cfg or {}).get("oi_patterns") or {}).get("shock_min", 200))
    c["steady_share"] = float(((cfg or {}).get("oi_patterns") or {}).get("steady_min_share", 0.3))
    c["steady_bars"] = float(((cfg or {}).get("oi_patterns") or {}).get("steady_min_bars", 3))
    open_hm = str((cfg or {}).get("market_open", "09:15"))
    c["open_min"] = int(open_hm[:2]) * 60 + int(open_hm[3:5])
    return c


def _clamp(x, lo=-1.0, hi=1.0):
    return max(lo, min(hi, x))


def _r(x, d=4):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(x, d)


def _sign(x, eps=0.0):
    return 0 if x is None or abs(x) <= eps else (1 if x > 0 else -1)


def _atr(eod: dict, dates: list[str]):
    trs = []
    prev = None
    for d in dates:
        r = eod.get(d)
        if not r or r["close"] is None:
            prev = None
            continue
        pc = r["prev_close"] if r["prev_close"] is not None else prev
        if r["high"] is not None and r["low"] is not None:
            tr = r["high"] - r["low"]
            if pc is not None:
                tr = max(tr, abs(r["high"] - pc), abs(r["low"] - pc))
            trs.append(tr)
        prev = r["close"]
    return statistics.fmean(trs) if len(trs) >= 5 else None


def _usual_oi3(eod: dict, dates: list[str]):
    """The stock's usual 3-session futures OI change, % (median of |change| over 3-session stretches that hold no
    expiry after their start)."""
    oi = [(d, eod[d]["oi"], eod[d]["near_expiry"]) for d in dates if d in eod and eod[d]["oi"]]
    xs = []
    for i in range(3, len(oi)):
        d0, o0, _ = oi[i - 3]
        stretch = oi[i - 2:i + 1]
        if any(ne == d for d, _, ne in stretch):
            continue
        xs.append(abs(100.0 * (oi[i][1] / o0 - 1)))
    return statistics.median(xs) if len(xs) >= 5 else None


def score_stock(sym: str, W: list[str], B: list[str], hist: list[str], eod: dict, cand: dict, bscan: dict, c: dict,
                ox: "CloseOic") -> dict | None:
    """One stock's PWM. eod: date -> row (NSE end of day); cand: date -> {k: metrics} for W (15-minute candles; a day
    with only 5-minute scans is read as 15-minute candles); bscan: date -> the last stored candle of each B session,
    used only where NSE's end-of-day row is missing; ox: the OIC engine for W (sdash/oic.py)."""
    w_eod = [eod.get(d) for d in W]
    days_c = [cand.get(d) or {} for d in W]
    has_c = all(days_c)
    # the last close of W and of B: NSE's end-of-day close, else the last stored candle
    def last_close(d, cd):
        r = eod.get(d)
        if r and r["close"] is not None:
            return r["close"]
        if cd:
            k = max(cd)
            return cd[k].get("close")
        return None
    close = last_close(W[-1], days_c[-1])
    first = eod.get(W[0])
    base_close = first["prev_close"] if first and first["prev_close"] is not None else last_close(B[-1], None) if B else None
    if base_close is None and days_c[0]:
        base_close = days_c[0][min(days_c[0])].get("pd_close")      # the scan's previous-day close
    if base_close is None and B and bscan.get(B[-1]):
        base_close = bscan[B[-1]].get("close")
    if close is None:
        return None
    atr = _atr(eod, hist + W)
    atr_fb = atr is None
    if atr is None:
        atr = close * 0.015          # no 5 sessions of high and low stored: 1.5% of price stands in, and is named
    atr = round(atr, 4)              # the value shown is the value used (the detail chart rebuilds the OIC with it)
    out = {"sym": sym, "close": close, "base_close": base_close, "atr": _r(atr, 4), "atr_fallback": atr_fb,
           "src": "scan" if has_c else "eod"}

    # ---- the OIC: where big players opened the most new positions in the window (sdash/oic.py)
    o = ox.stock(sym, eod, atr, close)
    oic = o["oic"]
    out["oic"] = _r(oic, 4)
    out["oic_src"] = o["mode"]
    out["oic_side"] = o["side"]
    out["oic_typical"] = o["typical"]                  # counted candles priced at their typical price (no VWAP)
    out["oic_n"] = o["n"]
    out["oic_chunks"], out["oic_prints"] = o["chunks"], o["prints"]
    out["oi_added"] = _r(o["added"], 0)               # the big new OI the OIC counted, in shares
    out["day_share"] = [_r(x, 4) for x in o["day_share"]]
    out["spread_atr"] = _r(o["spread_atr"], 4)
    z0 = o["zones"][0] if o["zones"] else None
    out["oic_zone"] = {"lo": _r(z0["lo"], 2), "hi": _r(z0["hi"], 2), "share": _r(z0["share"], 4), "who": z0["who"]} if z0 else None
    dist = (close - oic) / atr if oic is not None else None
    out["dist_atr"] = _r(dist, 4)

    f: dict = {}
    f["oi_close"] = _clamp(dist / c["oi_close_full_atr"]) if dist is not None else None
    mv = (close - base_close) / atr if base_close is not None else None
    out["move_atr"] = _r(mv, 4)
    out["move_pct"] = _r(100.0 * (close / base_close - 1), 4) if base_close else None
    # each session's own move: its close against the session before (the first against the close before the window)
    closes = [last_close(d, days_c[j]) for j, d in enumerate(W)]
    prevs = [base_close] + closes[:-1]
    out["day_chg"] = [_r(100.0 * (x / p0 - 1), 4) if x is not None and p0 else None for x, p0 in zip(closes, prevs)]
    f["price"] = _clamp(mv / c["price_full_atr"]) if mv is not None else None
    sp = _sign(mv, c["price_flat_atr"]) if mv is not None else 0

    # ---- VWAP of W against B (volume-weighted over each block's sessions)
    def last_scan(d):
        if d in W:
            cd = days_c[W.index(d)]
            return cd[max(cd)] if cd else None
        return bscan.get(d)

    def blk_vwap(ds):
        num = den = 0.0
        for d in ds:
            r = eod.get(d)
            if r and r["vwap"] is not None and r["vol"]:
                vw, vo = r["vwap"], r["vol"]
            else:                                   # no NSE row: the day's VWAP and volume from the last stored scan
                m = last_scan(d) or {}
                vw, vo = m.get("vwap"), m.get("day_cash_volume")
                if vw is None or not vo:
                    return None
            num += vw * vo
            den += vo
        return num / den if den else None
    vw_w, vw_b = blk_vwap(W), blk_vwap(B) if len(B) == len(W) else None
    out["vwap_w"], out["vwap_b"] = _r(vw_w, 4), _r(vw_b, 4)
    f["vwap"] = _clamp((vw_w - vw_b) / atr / c["vwap_full_atr"]) if vw_w is not None and vw_b is not None else None

    # ---- futures OI over W, read with price
    oi_end = (eod.get(W[-1]) or {}).get("oi")
    oi_start = (eod.get(B[-1]) or {}).get("oi") if B else None
    oi_chg = 100.0 * (oi_end / oi_start - 1) if oi_end and oi_start else None
    usual = _usual_oi3(eod, hist)
    out["oi_end"], out["oi_start"] = oi_end, oi_start
    out["oi_chg_pct"] = _r(oi_chg, 4)
    out["oi_usual_pct"] = _r(usual, 4)
    if oi_chg is None:
        f["oi_price"] = None
        out["oi_type"] = None
    else:
        u = usual if usual else c["oi_usual_fallback_pct"]
        mag = min(1.0, abs(oi_chg) / (c["oi_full_x"] * u))
        out["oi_type"] = (None if sp == 0 else
                          ("Long build-up" if sp > 0 else "Short build-up") if oi_chg > 0 else ("Short covering" if sp > 0 else "Long unwinding"))
        f["oi_price"] = sp * mag * (1.0 if oi_chg > 0 else 0.5)

    # ---- steady and unusual build-ups in W
    if has_c:
        n_st = n_un = 0
        lo_w = sh_w = 0.0
        read = 0
        for cd in days_c:
            prev_cl = None
            for k in sorted(cd):
                m = cd[k]
                cl = m.get("close")
                op = m.get("candle_open")
                if op is None:
                    op = prev_cl if prev_cl is not None else m.get("day_open")
                a = m.get("oi_added_pct")
                if a is not None or m.get("oi_reduced_pct") is not None:
                    read += 1
                if a is not None and a > c["event_above"]:
                    wgt = 2.0 if a >= c["shock_min"] else 1.0
                    if wgt == 2.0:
                        n_un += 1
                    else:
                        n_st += 1
                    s = _sign(cl - op) if cl is not None and op is not None else 0
                    if s > 0:
                        lo_w += wgt
                    elif s < 0:
                        sh_w += wgt
                prev_cl = cl if cl is not None else prev_cl
        wtot = n_st + 2.0 * n_un
        full = max(c["steady_bars"], c["steady_share"] * read)     # 30% of the candles read, never fewer than 3
        inten = min(1.0, wtot / full) if read else 0.0
        purity = (lo_w - sh_w) / wtot if wtot else 0.0
        f["build"] = purity * inten if read else None
        out["build"] = {"steady": n_st, "unusual": n_un, "long": _r(lo_w, 1), "short": _r(sh_w, 1), "read": read,
                        "full": _r(full, 1), "intensity": _r(inten, 3)}
    else:
        f["build"] = None
        out["build"] = None

    # ---- delivery % over W against B
    def blk_dlv(ds):
        q = v = 0.0
        for d in ds:
            r = eod.get(d)
            if not r or r["dq"] is None or not r["vol"]:
                return None
            q += r["dq"]
            v += r["vol"]
        return 100.0 * q / v if v else None
    dl_w, dl_b = blk_dlv(W), blk_dlv(B) if len(B) == len(W) else None
    out["dlv_w"], out["dlv_b"] = _r(dl_w, 3), _r(dl_b, 3)
    if dl_w is None or dl_b is None or sp == 0:
        f["delivery"] = None if dl_w is None or dl_b is None else 0.0
    else:
        dpp = dl_w - dl_b
        f["delivery"] = sp * (_clamp(dpp / c["delivery_full_pp"], 0, 1) if dpp >= 0 else 0.5 * _clamp(dpp / c["delivery_full_pp"], -1, 0))

    # ---- the score
    wts = c["weights"]
    sw = sum(wts[k] for k in FACTORS if f.get(k) is not None)
    S = 100.0 * sum(wts[k] * f[k] for k in FACTORS if f.get(k) is not None) / sw if sw else None
    # too little to go on: under half the weight readable, or no futures OI reading at all
    if S is not None and (sw < c["min_weight_share"] * sum(wts.values()) or (f.get("oi_close") is None and f.get("oi_price") is None)):
        out["unscored"] = "no futures OI stored" if f.get("oi_close") is None and f.get("oi_price") is None else "under half the factors readable"
        S = None
    e1, e2 = f.get("oi_close"), f.get("price")
    bias = None if S is None else (c["bias_mix"] * e1 + (1 - c["bias_mix"]) * (e2 or 0.0)) if e1 is not None else e2
    side = None if bias is None else "long" if bias >= c["bias_band"] else "short" if bias <= -c["bias_band"] else "neutral"
    pwm = None
    if S is not None and side:
        pwm = max(0.0, S) if side == "long" else max(0.0, -S) if side == "short" else abs(S)
    out.update({"f": {k: _r(f.get(k), 4) for k in FACTORS}, "pts": {k: _r(wts[k] * f[k] * 100.0 / sw, 2) if f.get(k) is not None and sw else None for k in FACTORS},
                "S": _r(S, 2), "bias": _r(bias, 4), "side": side, "lean": _sign(S) if S is not None else 0,
                "pwm": None if pwm is None else int(round(pwm)), "missing": [k for k in FACTORS if f.get(k) is None]})
    return out


class CloseOic:
    def __init__(self, dates, cfg):
        self.dates = dates
        self.settings = OIC.settings(cfg)

    def stock(self, sym, eod, atr, price=None):
        seq = []
        for day in self.dates:
            row = eod.get(day)
            if not row or row["close"] is None:
                continue
            close, vwap, change = row["close"], row["vwap"], row["doi"]
            seq.append({"d": day, "j": day, "k": 0, "eod": True, "c": close,
                        "pv": vwap if vwap is not None else close, "psrc": "nse_vwap" if vwap is not None else "close",
                        "a": change if change is not None and change > 0 else None, "pc": row["prev_close"]})
        result = OIC.walk(seq, atr, self.settings)
        price = price if price is not None else seq[-1]["c"] if seq else None
        center, added, points = result["oic"], result["added"], result["pts"]
        zones = OIC.zones_of(points, atr, self.settings, price)
        spread = math.sqrt(sum(p["a"] * (p["p"] - center) ** 2 for p in points) / added) / atr if added and atr else None
        return {"mode": "eod", "oic": center, "side": _sign(price - center) if center is not None else 0,
                "zones": zones, "added": added, "n": len(points), "typical": 0, "chunks": 0, "prints": 0,
                "spread_atr": spread,
                "day_share": [sum(p["a"] for p in points if p["d"] == day) / added if added else None
                              for day in self.dates]}


def official_rows(data, symbol):
    names = ("open", "high", "low", "prev_close", "vwap", "dq", "dp", "oi", "doi")
    return {day: {**{k: row.get(k) for k in names}, "close": row["c"], "vol": row.get("v"),
                  "near_expiry": str(row.get("near_expiry") or "")}
            for day, row in data.eod.get(symbol, {}).items() if row.get("source") == "NSE EOD"}


def board(data, app_cfg):
    cfg = _cfg(app_cfg)
    stamp = data.day.isoformat()
    dates = sorted({day for days in data.eod.values() for day, row in days.items()
                    if day < stamp and row.get("source") == "NSE EOD"})
    n = int(cfg["sessions"])
    window = dates[-n:] if len(dates) >= n else []
    baseline = dates[-2 * n:-n]
    hist = dates[:-n][-max(cfg["atr_days"], cfg["oi_hist_days"]):]
    stocks = {}
    ox = CloseOic(window, app_cfg)
    if window:
        for item in data.items:
            if item["benchmark"]:
                continue
            sym = item["symbol"]
            eod = official_rows(data, sym)
            row = score_stock(sym, window, baseline, hist, eod, {}, {}, cfg, ox)
            if row is not None:
                row.update({"name": item["company"] or sym, "sector": item["sector"], "industry": item["industry"],
                            "mini": {"c": [[eod.get(day, {}).get("open"), eod.get(day, {}).get("close")] for day in window]}})
                stocks[sym] = row
    return {"day": stamp, "window": window, "base": baseline, "stocks": stocks, "weights": cfg["weights"],
            "cfg": cfg, "candle_tf": None}


def daily_oic(data, symbol, app_cfg):
    eod = official_rows(data, symbol)
    dates = sorted(eod)
    cfg = _cfg(app_cfg)
    n = cfg["sessions"]
    days, latest_zones = [], []
    for i in range(max(0, len(dates) - 20), len(dates)):
        day = dates[i]
        value = None
        if i + 1 >= n:
            window = dates[i + 1 - n:i + 1]
            atr = _atr(eod, dates[max(0, i + 1 - n - max(cfg["atr_days"], cfg["oi_hist_days"])):i + 1])
            if atr is None and eod[day]["close"] is not None:
                atr = 0.015 * eod[day]["close"]
            result = CloseOic(window, app_cfg).stock(symbol, eod, atr)
            latest_zones = result["zones"][:OIC.settings(app_cfg)["zones"]]
            value = _r(result["oic"], 2)
        days.append({"date": day, "oic": value, "mode": "eod" if value is not None else None})
    return {"sym": symbol, "day": data.day.isoformat(), "found": any(row["oic"] is not None for row in days),
            "days": days, "zones": latest_zones, "zones_on": dates[-1] if dates else None}


