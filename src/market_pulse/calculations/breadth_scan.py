"""Expiry-cycle Scan score and rollups ported from the legacy breadth calculation."""
import math
import statistics
from market_pulse.taxonomy import is_unmapped

DEFAULTS = {
    "weights": {"fresh": 25, "dq": 20, "dp": 15, "trend": 20, "noi": 20},
    "part_weight": 15,
    "base_sessions": 20,
    "fresh_lo": 0.10, "fresh_hi": 0.32, "fresh_share_mix": 0.6, "persist_min": 3,
    "dq_full_x": 1.8, "dq_day_cap": 3.0,
    "dp_full": 0.20,
    "noi_full_z": 2.0, "noi_hist": 40,
    "part_min_score": 50, "part_full_n": 5, "shrink_k": 2,
    "min_weight_share": 0.6,
}


def _cfg(cfg):
    c = {**DEFAULTS, **((cfg or {}).get("breadth") or {})}
    c["weights"] = {**DEFAULTS["weights"], **(c.get("weights") or {})}
    return c


def _clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def _lin(x, lo, hi):
    return None if x is None else _clamp((x - lo) / (hi - lo))


def _r(x, d=4):
    return None if x is None else round(x, d)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _sma(closes, n):
    return sum(closes[-n:]) / n if len(closes) >= n else None


def score_of(f: dict, w: dict, min_share: float):
    """(score 0..100 or None, points per factor) from factor readings 0..1 (None = unreadable)."""
    avail = sum(w[k] for k in w if f.get(k) is not None)
    tot = sum(w.values())
    if not tot or avail < min_share * tot:
        return None, {k: None for k in w}
    pts = {k: (f[k] * w[k] * tot / avail if f.get(k) is not None else None) for k in w}
    return round(sum(p for p in pts.values() if p is not None), 1), {k: _r(p, 2) for k, p in pts.items()}


def rank_scan(*, cfg, day, dates, expiry, expiries, roll, base, eod, latest, cand, yardsticks, instruments, live_day):
    c = _cfg(cfg)
    W8 = c["weights"]
    eod_dates = sorted({d for rows in eod.values() for d in rows if d <= day})
    expset = set(expiries)
    before = [d for d in eod_dates if d < dates[0]] if dates else []
    inst, ys = instruments, yardsticks
    if not dates:
        return {"day": day, "dates": [], "stocks": [], "sectors": [], "industries": []}

    stocks = []
    for sym, (company, sector, industry) in sorted(inst.items()):
        e = eod.get(sym) or {}
        hist_dates = [d for d in eod_dates if d in e]
        # ---- per session
        cells = []
        n_tot = of_tot = pers_n = pers_of = 0
        added_val = 0.0
        has_scan = False
        for d in dates:
            cs = (cand.get(d) or {}).get(sym) or []
            oi = None
            native = latest.get(sym, []) if d == live_day else []
            price_live = next((x["close"] for x in reversed(native or cs) if x.get("close") is not None), None)
            if cs:
                y_clean = ys.get(d, {}).get(sym)
                f = 1.0
                if d in roll:
                    gross = sum(x["doi_eff_k"] for x in cs if x.get("doi_eff_k") is not None and x["doi_eff_k"] > 0)
                    nd = (e.get(d) or {}).get("official_doi")
                    f = _clamp((nd / 1000.0) / gross) if gross > 0 and nd is not None else (
                        0.0 if nd is not None else None)
                n = read = 0
                add = 0.0
                for x in cs:
                    v = x.get("doi_eff_k")
                    if v is None or f is None:
                        continue
                    read += 1
                    y = y_clean or ((x.get("avg_oi_added_k") or 0) * 1000.0) or None
                    a = v * 1000.0 * f
                    if y and a > y:
                        n += 1
                        add += a * (x.get("close") or 0)
                if read:
                    has_scan = True
                    oi = {"n": n, "of": read}
                    n_tot += n; of_tot += read; added_val += add
                    pers_of += 1; pers_n += 1 if n >= c["persist_min"] else 0
            r = e.get(d)
            # the day's OI change: NSE's end of day, or the candles so far on the live day
            prev_oi = None
            if r and r.get("doi") is not None and r.get("oi"):
                prev_oi = r["oi"] - r["doi"]
                noi_d = r["doi"] / prev_oi if prev_oi and prev_oi > 0 else None
            elif d == live_day and d not in roll and (native or cs) and hist_dates:
                prev_oi = e[hist_dates[-1]].get("oi")
                changes = [x["doi_eff_k"] for x in (native or cs) if x.get("doi_eff_k") is not None]
                noi_d = sum(changes) * 1000.0 / prev_oi if prev_oi and changes else None
            else:
                noi_d = None
            # price against its 20-day average on that day
            closes = [e[x]["c"] for x in hist_dates if x <= d and e[x].get("c") is not None]
            px = r["c"] if r and r.get("c") is not None else price_live
            if not (r and r.get("c") is not None) and px is not None:
                closes = closes + [px]
            m20 = _sma(closes, 20)
            cells.append({"oi": oi, "q": r.get("dq") if r else None, "p": r.get("dp") if r else None,
                          "val": (r["dq"] * r["c"]) if r and r.get("dq") and r.get("c") else None,
                          "tval": (r["v"] * r["c"]) if r and r.get("v") and r.get("c") else None,
                          "noi": noi_d, "prev_oi": prev_oi, "px": px, "m20": m20,
                          "d20": (px / m20 - 1) if px and m20 else None})
        # ---- baseline
        bq = _mean([(e.get(d) or {}).get("dq") for d in base])
        bp = _mean([(e.get(d) or {}).get("dp") for d in base])
        bval = _mean([(e[d]["dq"] * e[d]["c"]) if e.get(d) and e[d].get("dq") and e[d].get("c") else None for d in base])
        btv = _mean([(e[d]["v"] * e[d]["c"]) if e.get(d) and e[d].get("v") and e[d].get("c") else None for d in base])
        for cl in cells:
            cl["dqx"] = (cl["q"] / bq - 1) if cl["q"] and bq else None
            cl["dpx"] = (cl["p"] / bp - 1) if cl["p"] and bp else None
        # a single huge day (a block deal, an index rebalance) counts at most dq_day_cap times the baseline, so the
        # series reading rewards steady delivery, not one print
        cap = c["dq_day_cap"]
        wq = _mean([min(cl["q"], cap * bq) if cl["q"] is not None and bq else cl["q"] for cl in cells])
        wp = _mean([cl["p"] for cl in cells])
        wval = _mean([min(cl["val"], cap * bval) if cl["val"] is not None and bval else cl["val"] for cl in cells])
        wtv = _mean([cl["tval"] for cl in cells])
        # ---- trend at the latest price
        last = next((cl for cl in reversed(cells) if cl["px"] is not None), None)
        closes = [e[x]["c"] for x in hist_dates if e[x].get("c") is not None]
        if live_day and cells[-1]["px"] is not None:
            closes = closes + [cells[-1]["px"]]
        px = last["px"] if last else (closes[-1] if closes else None)
        m20, m50 = _sma(closes, 20), _sma(closes, 50)
        a20 = None if px is None or m20 is None else px > m20
        a50 = None if px is None or m50 is None else px > m50
        x2050 = None if m20 is None or m50 is None else m20 > m50
        # ---- net OI over the series
        oi0 = (e.get(expiry) or {}).get("oi") if expiry else None
        if oi0 is None and before:
            oi0 = (e.get(before[-1]) or {}).get("oi")
        oi_now = None
        last_eod_in_w = next((d for d in reversed(dates) if (e.get(d) or {}).get("oi") is not None), None)
        if last_eod_in_w:
            oi_now = e[last_eod_in_w]["oi"]
        elif oi0 is not None:
            oi_now = oi0
        if oi_now is not None and live_day and cells and cells[-1]["noi"] is not None and e.get(live_day) is None:
            base_live = e[hist_dates[-1]]["oi"] if hist_dates else None
            if base_live:
                oi_now = oi_now + cells[-1]["noi"] * base_live
        noi = (oi_now / oi0 - 1) if oi0 and oi_now is not None else None
        hist = []
        for j, d in enumerate(hist_dates[-(c["noi_hist"] + 6):]):
            r = e[d]
            if d in expset or r.get("doi") is None or not r.get("oi") or (r["oi"] - r["doi"]) <= 0:
                continue
            hist.append(r["doi"] / (r["oi"] - r["doi"]))
        hist = hist[-c["noi_hist"]:]
        sig = None
        if len(hist) >= 15:
            med = statistics.median(hist)
            sig = statistics.median([abs(x - med) for x in hist]) * 1.4826 or None
        nses = sum(1 for cl in cells if cl["noi"] is not None) or len(dates)
        z = (noi / (sig * math.sqrt(nses))) if noi is not None and sig else None
        # ---- factors
        share = n_tot / of_tot if of_tot else None
        persist = pers_n / pers_of if pers_of else None
        fr = None if share is None else c["fresh_share_mix"] * _lin(share, c["fresh_lo"], c["fresh_hi"]) + (1 - c["fresh_share_mix"]) * persist
        dqr = wq / bq if wq and bq else None
        dpr = wp / bp - 1 if wp and bp else None
        fac = {
            "fresh": fr,
            "dq": None if dqr is None else _clamp(math.log(dqr) / math.log(c["dq_full_x"])) if dqr > 0 else 0.0,
            "dp": _lin(dpr, 0.0, c["dp_full"]),
            "trend": (None if a20 is None else float(a20)) if a50 is None else
                     0.4 * a20 + 0.4 * a50 + 0.2 * x2050,
            "noi": None if z is None else _clamp(z / c["noi_full_z"]),
        }
        stocks.append({
            "sym": sym, "company": company, "sector": sector, "industry": industry, "scan": has_scan,
            "score": None, "pts": None, "fac": {k: _r(v, 3) for k, v in fac.items()}, "_fac": fac,
            "read": {"share": _r(share), "persist": _r(persist), "n": n_tot, "of": of_tot, "dq": _r(dqr - 1 if dqr else None),
                     "dp": _r(dpr), "a20": a20, "a50": a50, "x2050": x2050, "px": px, "m20": _r(m20, 2), "m50": _r(m50, 2),
                     "noi": _r(noi), "z": _r(z, 2), "oi0": oi0, "oi": oi_now, "wq": _r(wq, 0), "bq": _r(bq, 0), "wp": _r(wp, 2), "bp": _r(bp, 2)},
            "_agg": {"added": added_val, "wval": wval, "bval": bval, "wtv": wtv, "btv": btv, "oi0v": oi0 * px if oi0 and px else None,
                     "dv": (oi_now - oi0) * px if oi0 and oi_now is not None and px else None, "z": z,
                     "a20": a20, "a50": a50, "x2050": x2050},
            "cells": [{"oi": cl["oi"], "dq": _r(cl["dqx"]), "dp": _r(cl["dpx"]), "noi": _r(cl["noi"]), "d20": _r(cl["d20"]),
                       "_val": cl["val"], "_tval": cl["tval"],
                       "_oi_base": cl["prev_oi"] * cl["px"] if cl["noi"] is not None and cl["px"] else None} for cl in cells],
        })

    # ---- stock scores. A factor that cannot be read (fresh OI for a stock with no 15-minute scans) is scored at the
    # middle reading of the stocks that have it, not left out: leaving it out would hand its points to the factors that
    # were read, so a stock with no scans could outrank every stock that was measured on all five.
    mid = {}
    for f in W8:
        xs = sorted(m["_fac"][f] for m in stocks if m["_fac"].get(f) is not None)
        mid[f] = statistics.median(xs) if xs else None
    for m in stocks:
        fac = m.pop("_fac")
        tot = sum(W8.values())
        read_w = sum(W8[f] for f in W8 if fac.get(f) is not None)
        if read_w < c["min_weight_share"] * tot:
            m["score"], m["pts"], m["imp"] = None, {f: None for f in W8}, []
            continue
        imp = [f for f in W8 if fac.get(f) is None and mid.get(f) is not None]
        m["score"], m["pts"] = score_of({**fac, **{f: mid[f] for f in imp}}, W8, c["min_weight_share"])
        m["imp"] = imp

    # ---- roll-ups
    def group(members, key, name, sector, prior=None):
        ms = [m for m in members]
        sc = [m for m in ms if m["scan"]]
        n_ = sum(m["read"]["n"] for m in sc); of_ = sum(m["read"]["of"] for m in sc)
        pn = sum(sum(1 for cl in m["cells"] if cl["oi"] and cl["oi"]["n"] >= c["persist_min"]) for m in sc)
        po = sum(sum(1 for cl in m["cells"] if cl["oi"]) for m in sc)
        share = n_ / of_ if of_ else None
        persist = pn / po if po else None
        agg = [m["_agg"] for m in ms]
        sw = sum(a["wval"] for a in agg if a["wval"] and a["bval"]); sb = sum(a["bval"] for a in agg if a["wval"] and a["bval"])
        matched = [a for a in agg if a["wtv"] and a["btv"] and a["wval"] and a["bval"]]
        tw, tb = (sum(a[key] for a in matched) for key in ("wtv", "btv"))
        dw, db = (sum(a[key] for a in matched) for key in ("wval", "bval"))
        dqr = sw / sb if sb else None
        dpr = ((dw / tw) / (db / tb) - 1) if tw and tb and db else None
        t20 = [a["a20"] for a in agg if a["a20"] is not None]
        t50 = [a["a50"] for a in agg if a["a50"] is not None]
        tx = [a["x2050"] for a in agg if a["x2050"] is not None]
        o0 = sum(a["oi0v"] for a in agg if a["oi0v"] and a["dv"] is not None)
        dv = sum(a["dv"] for a in agg if a["oi0v"] and a["dv"] is not None)
        zs = [(a["z"], a["oi0v"]) for a in agg if a["z"] is not None and a["oi0v"]]
        zw = sum(z * w for z, w in zs) / sum(w for _, w in zs) if zs else None
        trend_parts = [(0.4, t20), (0.4, t50), (0.2, tx)]
        trend_weight = sum(w for w, values in trend_parts if values)
        fac = {
            "fresh": None if share is None else c["fresh_share_mix"] * _lin(share, c["fresh_lo"], c["fresh_hi"]) + (1 - c["fresh_share_mix"]) * persist,
            "dq": None if dqr is None else _clamp(math.log(dqr) / math.log(c["dq_full_x"])) if dqr > 0 else 0.0,
            "dp": _lin(dpr, 0.0, c["dp_full"]),
            "trend": sum(w * sum(v) / len(v) for w, v in trend_parts if v) / trend_weight if trend_weight else None,
            "noi": None if zw is None else _clamp(zw / c["noi_full_z"]),
        }
        scored = [m for m in ms if m["score"] is not None]
        strong = sum(1 for m in scored if m["score"] >= c["part_min_score"])
        adds = [a["added"] for a in agg if a["added"] > 0]
        tot = sum(adds)
        neff = (1.0 / sum((x / tot) ** 2 for x in adds)) if tot > 0 else None
        nsc = len(sc)
        even = (0.0 if nsc <= 1 else _clamp((neff - 1) / (nsc - 1))) if neff is not None else None
        part = None
        if scored:
            part = 0.6 * strong / len(scored) + 0.4 * (even if even is not None else strong / len(scored))
            # breadth needs numbers: a group of fewer than part_full_n members cannot show it in full
            part *= min(1.0, len(scored) / c["part_full_n"])
        # the five factors at the stock weights take 85%, participation 15%
        w5 = {k: v * (100 - c["part_weight"]) / 100 for k, v in W8.items()}
        # a small group is pulled toward the whole market, factor by factor (credibility weighting): with n members
        # each reading counts n / (n + k) and the market's k / (n + k), so one stock cannot top the board alone
        raw = {**fac, "part": part}
        if prior is not None:
            k = c["shrink_k"]
            n_ = len(ms)
            raw = {f: (None if v is None else (n_ * v + k * prior[f]) / (n_ + k) if prior.get(f) is not None else v) for f, v in raw.items()}
        sc_, pts = score_of(raw, {**w5, "part": c["part_weight"]}, c["min_weight_share"])
        # each session, rolled up
        cells = []
        for j in range(len(dates)):
            cn = sum(m["cells"][j]["oi"]["n"] for m in sc if m["cells"][j]["oi"])
            co = sum(m["cells"][j]["oi"]["of"] for m in sc if m["cells"][j]["oi"])
            val = sum(m["cells"][j]["_val"] for m in ms if m["cells"][j]["_val"] and m["_agg"]["bval"])
            bv = sum(m["_agg"]["bval"] for m in ms if m["cells"][j]["_val"] and m["_agg"]["bval"])
            tv = sum(m["cells"][j]["_tval"] for m in ms if m["cells"][j]["_val"] and m["cells"][j]["_tval"] and m["_agg"]["bval"] and m["_agg"]["btv"])
            btv = sum(m["_agg"]["btv"] for m in ms if m["cells"][j]["_val"] and m["cells"][j]["_tval"] and m["_agg"]["bval"] and m["_agg"]["btv"])
            vv = sum(m["cells"][j]["_val"] for m in ms if m["cells"][j]["_val"] and m["cells"][j]["_tval"] and m["_agg"]["bval"] and m["_agg"]["btv"])
            bvv = sum(m["_agg"]["bval"] for m in ms if m["cells"][j]["_val"] and m["cells"][j]["_tval"] and m["_agg"]["bval"] and m["_agg"]["btv"])
            nv = [(m["cells"][j]["noi"], m["cells"][j]["_oi_base"]) for m in ms if m["cells"][j]["_oi_base"]]
            ab = [m["cells"][j]["d20"] > 0 for m in ms if m["cells"][j]["d20"] is not None]
            cells.append({"oi": {"n": cn, "of": co, "share": _r(cn / co) if co else None} if co else None,
                          "dq": _r(val / bv - 1) if bv else None,
                          "dp": _r((vv / tv) / (bvv / btv) - 1) if tv and btv and bvv else None,
                          "noi": _r(sum(x * w for x, w in nv) / sum(w for _, w in nv)) if nv else None,
                          "a20": [sum(ab), len(ab)] if ab else None})
        return {"key": key, "name": name, "sector": sector, "n": len(ms), "n_scan": nsc, "thin": len(ms) < 3, "score": sc_, "pts": pts,
                "fac": {k: _r(v, 3) for k, v in raw.items()},
                "read": {"share": _r(share), "persist": _r(persist), "n": n_, "of": of_, "dq": _r(dqr - 1 if dqr else None), "dp": _r(dpr),
                         "a20": [sum(t20), len(t20)], "a50": [sum(t50), len(t50)], "x2050": [sum(tx), len(tx)],
                         "noi": _r(dv / o0) if o0 else None, "z": _r(zw, 2), "strong": strong, "scored": len(scored),
                         "neff": _r(neff, 2), "even": _r(even, 3)},
                "cells": cells}

    by_sec: dict = {}
    by_ind: dict = {}
    for m in stocks:
        if is_unmapped(m["sector"]):
            continue
        by_sec.setdefault(m["sector"], []).append(m)
        by_ind.setdefault((m["sector"], m["industry"]), []).append(m)
    market = group(stocks, "market", "All F&O stocks", None)
    prior = market["fac"]
    sectors = [group(ms, s, s, s, prior) for s, ms in sorted(by_sec.items())]
    industries = [group(ms, f"{s}|{i}", i, s, prior) for (s, i), ms in sorted(by_ind.items())]
    for m in stocks:
        m.pop("_agg", None)
        for cl in m["cells"]:
            for k in ("_val", "_tval", "_oi_base"):
                cl.pop(k, None)
    out = {"day": day, "expiry": expiry, "start": dates[0], "dates": dates, "live": live_day, "roll": sorted(roll),
           "base": [base[0], base[-1]] if base else None, "weights": W8, "part_weight": c["part_weight"],
           "cfg": {k: c[k] for k in ("fresh_lo", "fresh_hi", "dq_full_x", "dp_full", "noi_full_z", "persist_min", "part_min_score")},
           "mid": {k: _r(v, 3) for k, v in mid.items()},
           "market": market, "sectors": sectors, "industries": industries, "stocks": stocks}
    return out
