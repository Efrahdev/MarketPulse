"""Deterministic analytics for one trading day of scans.

Everything the dashboard shows is computed here, from stored values only, and sent as one
JSON payload. Nothing looks ahead: a value at scan t uses scans 0..t only.

Vocabulary
  scan       one ingested snapshot (capture time, timeframe, N completed candles)
  interval   the candles between the previous scan and this one: (N[t-1], N[t]]
             span = N[t] - N[t-1]; span 1 means "the last completed candle", more is a gap
  matched    a stock present in both scans of an interval (used for interval breadth)
  location   0 = at/below PD low, 1 = above PD low only, 2 = above PD VWAP, 3 = above PD high
  OI events  each scan reads one candle: the one that closed at its capture time (candle number N[t]).
             OI added % / OI reduced % = that candle's addition / cut as a % of its own average
             (100 = average). Above `oi_event_above` (100) it is an unusual event (a "tremor"; a big one
             is a "shock"). Screener 2 version 2.05 also sends the day's count directly: OI added bars /
             OI reduced bars = candles from 09:15 up to and including the selected one that were unusual.
             When a scan has that count it is the event count (k of N candles), complete even across
             missed scans. Without it, events are counted once per candle from the readings the day's
             scans made; a candle no scan read is unknown, never zero.
  Cross-check the two must agree: across two neighbouring candles the count rises by exactly 1 when the
             newer candle's reading is above 100 and by 0 otherwise; it never falls, never exceeds N, and
             is never below the number of unusual readings already seen. Breaks are listed per scan.
"""
from __future__ import annotations

import json
from collections import defaultdict

from . import db
from .util import quantile, r4

LOC_NAMES = ["At/below PD low", "Above PD low", "Above PD VWAP", "Above PD high"]
STOCK_CLASSES = ("stock", "unmapped")


# ---------------------------------------------------------------- per stock

PATTERN_DEFAULTS = {"shock_min": 200, "shock_max_bars": 2, "steady_min_bars": 3, "steady_min_share": 0.3,
                    "window_candles": 4, "window_min_bars": 2}


def _count(x):
    """A screener bar count as an int, or None when blank or not a whole number >= 0."""
    if x is None or x < 0 or abs(x - round(x)) > 1e-6:
        return None
    return int(round(x))


def _oi_side(t, scans, b_now, b_prev, x, bad, rec_k, rec_new, n_read, thr):
    """One side (additions or reductions) at scan t. Returns k, den, src, new, gap, chk.
    k/den = unusual candles out of the candles it covers; src 1 = Screener 2's own count, 0 = rebuilt from the
    readings; new = unusual candles in this interval; gap = unusual candles among the interval's unread
    candles (known only from the count); chk = None or the cross-check that failed."""
    n, span = scans[t]["candles"], scans[t]["span"]
    if b_now is None:
        return rec_k, n_read, 0, rec_new, None, None
    chk = None
    if n and b_now > n:
        chk = "over"
    elif b_now < (rec_k or 0):
        chk = "short"
    this = None if bad else 0 if x is None else int(x > thr)   # blank reading = no valid ΔOI = not counted
    sharp = this is not None and (x is None or abs(x - thr) > 1e-6)
    new = gap = None
    if b_prev is not None or t == 0:  # first scan of the day: the interval runs from the open
        d = b_now - (b_prev or 0)
        if d < 0:
            chk = chk or "fell"
        else:
            new = d
            if span == 0:  # the same candle read again
                if d != 0:
                    chk = chk or "step"
            elif span == 1:
                if sharp and d != this:
                    chk = chk or "step"
            elif this is not None:
                gap = d - this
                if gap < 0 or gap > span - 1:
                    chk, gap = chk or "step", None
    else:
        new = rec_new
    return b_now, n, 1, new, gap, chk


def derive_stock(m: dict, pres: list, scans: list, cfg: dict) -> dict:
    T = len(scans)
    none = [None] * T
    price, oi, rvol = m.get("price_pct", none), m.get("oi_pct", none), m.get("rvol_pct", none)
    fa, fr = m.get("oi_added_pct", none), m.get("oi_reduced_pct", none)
    fab, frb = m.get("oi_added_bars", none), m.get("oi_reduced_bars", none)
    fv, fh, fl = m.get("above_pd_vwap", none), m.get("above_pd_high", none), m.get("above_pd_low", none)
    thr = cfg["rvol_active"]
    ev_thr = cfg.get("oi_event_above", 100)
    pat = {**PATTERN_DEFAULTS, **(cfg.get("oi_patterns") or {})}

    loc, loc_bad, dprice, drvol, doi = [], [], [], [], []
    add_k, red_k, add_new, red_new, ev_obs, ev_den, ev_src, ev_both = [], [], [], [], [], [], [], []
    add_pk, red_pk, add_pk_c, red_pk_c, add_gap, red_gap, add_chk, red_chk = [], [], [], [], [], [], [], []
    pat_shock, pat_steady, pat_conv, pat_unw, win_from, win_doi, win_dadd, win_dred = [], [], [], [], [], [], [], []
    read = {}  # candle number -> (added %, reduced %) as read by the latest scan of that candle
    bull, bear, bull_streak, bear_streak = [], [], [], []
    for t in range(T):
        v, h, l = fv[t], fh[t], fl[t]
        bad = False
        if not pres[t] or v is None or h is None or l is None:
            lc = None
        elif (h == 1 and v == 0) or (v == 1 and l == 0) or (h == 1 and l == 0):
            lc, bad = None, True  # impossible: PD VWAP always sits inside the PD low-high range
        else:
            lc = 3 if h == 1 else 2 if v == 1 else 1 if l == 1 else 0
        loc.append(lc)
        loc_bad.append(bad)

        comparable = t > 0 and scans[t]["comparable"]
        both = comparable and pres[t] and pres[t - 1]
        dprice.append(price[t] - price[t - 1] if both and price[t] is not None and price[t - 1] is not None else None)
        drvol.append(rvol[t] - rvol[t - 1] if both and rvol[t] is not None and rvol[t - 1] is not None else None)
        doi.append(oi[t] - oi[t - 1] if both and oi[t] is not None and oi[t - 1] is not None else None)

        # ---- OI events: one reading per candle, counted once per candle
        n = scans[t]["candles"]
        ax = fa[t] if pres[t] else None
        rx = fr[t] if pres[t] else None
        both_bad = ax is not None and rx is not None and ax > 0 and rx > 0
        ev_both.append(both_bad)
        fresh = n >= 1 and n not in read
        if n >= 1 and not both_bad and (ax is not None or rx is not None):
            read[n] = (ax, rx)
        ea = None if both_bad or ax is None else int(ax > ev_thr)
        er = None if both_bad or rx is None else int(rx > ev_thr)
        av = [(x[0], c) for c, x in read.items() if x[0] is not None]
        rv_ = [(x[1], c) for c, x in read.items() if x[1] is not None]
        rk_a = sum(1 for x, _ in av if x > ev_thr) if av else None
        rk_r = sum(1 for x, _ in rv_ if x > ev_thr) if rv_ else None
        ev_obs.append(len(read))
        pa, pr = max(av, default=None), max(rv_, default=None)
        add_pk.append(pa[0] if pa else None); add_pk_c.append(pa[1] if pa else None)
        red_pk.append(pr[0] if pr else None); red_pk_c.append(pr[1] if pr else None)

        ba = _count(fab[t]) if pres[t] else None
        br = _count(frb[t]) if pres[t] else None
        pa_ = _count(fab[t - 1]) if both else None
        pr_ = _count(frb[t - 1]) if both else None
        ka, den, src, na_, ga, ca = _oi_side(t, scans, ba, pa_, ax, both_bad, rk_a,
                                             None if ea is None else ea if fresh else 0, len(read), ev_thr)
        kr, _, _, nr_, gr, cr = _oi_side(t, scans, br, pr_, rx, both_bad, rk_r,
                                         None if er is None else er if fresh else 0, len(read), ev_thr)
        add_k.append(ka); red_k.append(kr); add_new.append(na_); red_new.append(nr_)
        ev_den.append(den); ev_src.append(src); add_gap.append(ga); red_gap.append(gr)
        add_chk.append(ca); red_chk.append(cr)

        # ---- the four readings (see reference/config.json, oi_patterns)
        shock = steady = conv = unw = False
        wf = wo = wa = wr = None
        if pres[t] and ka is not None:
            shock = add_pk[t] is not None and add_pk[t] >= pat["shock_min"] and ka <= pat["shock_max_bars"]
            steady = den > 0 and ka >= pat["steady_min_bars"] and ka >= pat["steady_min_share"] * den
            ref, target = None, n - pat["window_candles"]
            if target <= 0:
                ref = (0, 0.0, 0, 0)  # the open: nothing counted yet and OI % at zero
            else:
                for u in range(t - 1, -1, -1):
                    if scans[u]["tf"] != scans[t]["tf"]:
                        break
                    if scans[u]["candles"] <= target:
                        if pres[u] and oi[u] is not None and add_k[u] is not None and red_k[u] is not None and ev_src[u] == src:
                            ref = (scans[u]["candles"], oi[u], add_k[u], red_k[u])
                        break
            if ref and oi[t] is not None and kr is not None:
                wf, wo, wa, wr = ref[0], oi[t] - ref[1], ka - ref[2], kr - ref[3]
                conv = wo > 0 and wa >= pat["window_min_bars"]
                unw = wo < 0 and wr >= pat["window_min_bars"]
        pat_shock.append(shock); pat_steady.append(steady); pat_conv.append(conv); pat_unw.append(unw)
        win_from.append(wf); win_doi.append(wo); win_dadd.append(wa); win_dred.append(wr)

        p, rv = price[t], rvol[t]
        b = s = 0
        if pres[t] and p is not None and rv is not None and v is not None:
            if p > 0 and v == 1 and rv > thr:
                b = 2 if h == 1 else 1
            if p < 0 and v == 0 and rv > thr:
                s = 2 if l == 0 else 1
        bull.append(b)
        bear.append(s)
        bull_streak.append((bull_streak[-1] + 1 if t and bull_streak[-1] and pres[t - 1] else 1) if b else 0)
        bear_streak.append((bear_streak[-1] + 1 if t and bear_streak[-1] and pres[t - 1] else 1) if s else 0)

    return {"loc": loc, "loc_bad": loc_bad, "dprice": dprice, "drvol": drvol, "doi": doi,
            "add_k": add_k, "red_k": red_k, "add_new": add_new, "red_new": red_new,
            "ev_obs": ev_obs, "ev_den": ev_den, "ev_src": ev_src, "ev_both": ev_both,
            "add_pk": add_pk, "red_pk": red_pk, "add_pk_c": add_pk_c, "red_pk_c": red_pk_c,
            "add_gap": add_gap, "red_gap": red_gap, "add_chk": add_chk, "red_chk": red_chk,
            "pat_shock": pat_shock, "pat_steady": pat_steady, "pat_conv": pat_conv, "pat_unw": pat_unw,
            "win_from": win_from, "win_doi": win_doi, "win_dadd": win_dadd, "win_dred": win_dred,
            "bull": bull, "bear": bear, "bull_streak": bull_streak, "bear_streak": bear_streak}


# ---------------------------------------------------------------- groups

def _share(vals, test):
    vv = [x for x in vals if x is not None]
    return sum(1 for x in vv if test(x)), len(vv)


def group_stats(members: list, t: int, cfg: dict, extra_metrics: list) -> dict:
    """Statistics for one group at one scan. members: list of stock dicts present or not."""
    here = [s for s in members if s["pres"][t]]
    prices = [s["m"]["price_pct"][t] for s in here if s["m"].get("price_pct") and s["m"]["price_pct"][t] is not None]
    n = len(prices)
    out = {"n": n, "rows": len(here)}
    if n:
        sp = sorted(prices)
        up = sum(1 for x in prices if x > 0)
        down = sum(1 for x in prices if x < 0)
        med = quantile(sp, 0.5)
        mean = sum(prices) / n
        out.update(up=up, down=down, flat=n - up - down, ad=(up / down) if down else None,
                   pct_up=100.0 * up / n, med=med, mean=mean, skew=mean - med,
                   p25=quantile(sp, 0.25), p75=quantile(sp, 0.75), lo=sp[0], hi=sp[-1])
    # interval breadth: matched names only
    d = [s["d"]["dprice"][t] for s in here if s["d"]["dprice"][t] is not None]
    if d:
        sd = sorted(d)
        out.update(i_n=len(d), i_up=sum(1 for x in d if x > 0), i_down=sum(1 for x in d if x < 0),
                   i_med=quantile(sd, 0.5))
        out["i_flat"] = out["i_n"] - out["i_up"] - out["i_down"]
    flag = lambda key: [s["m"][key][t] if s["m"].get(key) else None for s in here]
    out["vwap_k"], out["vwap_n"] = _share(flag("above_pd_vwap"), lambda x: x == 1)
    out["pdh_k"], out["pdh_n"] = _share(flag("above_pd_high"), lambda x: x == 1)
    out["pdl_k"], out["pdl_n"] = _share(flag("above_pd_low"), lambda x: x == 0)  # at or below PD low
    out["pdla_k"], _ = _share(flag("above_pd_low"), lambda x: x == 1)  # above PD low (same denominator)
    rv = flag("rvol_pct")
    out["rvol_k"], out["rvol_n"] = _share(rv, lambda x: x > cfg["rvol_active"])
    rvs = sorted(x for x in rv if x is not None)
    out["rvol_med"] = quantile(rvs, 0.5) if rvs else None
    # RVOL bands around the active threshold (default 100): quiet <= 50, 50-100, above 100 to 200, above 200
    act = cfg["rvol_active"]
    out["rv_bands"] = [sum(1 for x in rvs if x <= act / 2), sum(1 for x in rvs if act / 2 < x <= act),
                       sum(1 for x in rvs if act < x <= 2 * act), sum(1 for x in rvs if x > 2 * act)]
    ois = sorted(x for x in flag("oi_pct") if x is not None)
    if ois:
        out.update(oi_med=quantile(ois, 0.5), oi_up=sum(1 for x in ois if x > 0),
                   oi_down=sum(1 for x in ois if x < 0), oi_n=len(ois))
    # since the previous scan (matched names only): is RVOL / net OI rising or falling?
    for key, (k_up, k_dn, k_n) in (("drvol", ("rv_up", "rv_dn", "rv_in")), ("doi", ("oi_rise", "oi_fall", "oi_in"))):
        dv = [s["d"][key][t] for s in here if s["d"][key][t] is not None]
        out[k_up], out[k_dn], out[k_n] = sum(1 for v in dv if v > 0), sum(1 for v in dv if v < 0), len(dv)
    for key, name in (("ov_fut_pct", "ovf"), ("ov_cash_pct", "ovc")):
        ov = sorted(x for x in flag(key) if x is not None)
        out[name + "_med"], out[name + "_n"] = (quantile(ov, 0.5) if ov else None), len(ov)
    locs = [s["d"]["loc"][t] for s in here if s["d"]["loc"][t] is not None]
    out["loc_mean"] = sum(locs) / len(locs) if locs else None
    out["loc_counts"] = [sum(1 for x in locs if x == i) for i in range(4)]
    for key in ("add_k", "red_k", "add_new", "red_new"):
        vals = [s["d"][key][t] for s in here if s["d"][key][t] is not None]
        out[key] = sum(vals) if vals else None
        out[key + "_names"] = sum(1 for x in vals if x > 0)
    out["bull"] = sum(1 for s in here if s["d"]["bull"][t])
    out["bear"] = sum(1 for s in here if s["d"]["bear"][t])
    # who is moving it
    ranked = sorted(((s["m"]["price_pct"][t], s["sym"]) for s in here
                     if s["m"].get("price_pct") and s["m"]["price_pct"][t] is not None),
                    key=lambda x: (-x[0], x[1]))
    out["top_up"] = [[sym, r4(p)] for p, sym in ranked[:2] if p > 0]
    out["top_down"] = [[sym, r4(p)] for p, sym in reversed(ranked[-2:]) if p < 0]
    for m in extra_metrics:
        vals = [x for x in flag(m["key"]) if x is not None]
        if m["kind"] == "flag":
            out["x:" + m["key"]] = 100.0 * sum(1 for x in vals if x == 1) / len(vals) if vals else None
        elif m["kind"] != "text":
            out["x:" + m["key"]] = quantile(sorted(vals), 0.5) if vals else None
    return out


def apply_scores(series: list, scans: list, cfg: dict) -> None:
    """Group score, written into each scan's stats. Deterministic and explainable:

    direction d: +1 when the median is above zero and at least `score_breadth_share` of the names are up,
                 -1 when the median is below zero and at least that share is down, otherwise 0 (mixed).
    OI building: the median net OI % is at least `score_oi_high_pct` (high), or it rose by at least
                 `score_oi_rise_pp` points since the previous comparable scan (rising).
    score = d x (2 if OI is building else 1), so it runs from -2 (down, OI building) to +2 (up, OI building).
    """
    share = cfg["score_breadth_share"]
    for t, x in enumerate(series):
        n = x.get("n") or 0
        if not n:
            continue
        d = 1 if x["med"] > 0 and x["up"] / n >= share else -1 if x["med"] < 0 and x["down"] / n >= share else 0
        oim = x.get("oi_med")
        prev = series[t - 1].get("oi_med") if t > 0 and scans[t]["comparable"] else None
        doi = oim - prev if oim is not None and prev is not None else None
        high = oim is not None and oim >= cfg["score_oi_high_pct"]
        rising = doi is not None and doi >= cfg["score_oi_rise_pp"]
        x.update(score=d * (2 if high or rising else 1), score_d=d, oi_hi=int(high), oi_rising=int(rising),
                 oi_med_d=doi)


def streak_of_sign(series: list) -> list:
    out, prev_sign, run = [], 0, 0
    for v in series:
        sign = 0 if v is None or v == 0 else (1 if v > 0 else -1)
        run = run + 1 if sign != 0 and sign == prev_sign else (1 if sign != 0 else 0)
        prev_sign = sign
        out.append(run * sign)
    return out


# ---------------------------------------------------------------- change log

def _names(lst, k=6):
    lst = sorted(lst)
    return ", ".join(lst[:k]) + (f" +{len(lst) - k} more" if len(lst) > k else "")


def _pc(k, n):
    return f"{100.0 * k / n:.0f}%" if n else "–"


def change_log(T, scans, stocks, display_groups, market, cfg) -> list:
    """Deterministic list of state changes per scan. Each event has a tone, a kind and a plain sentence;
    list events also carry `label` and `items` (symbols or group names) so the page can show them as chips."""
    log = []
    for t in range(T):
        ev = []

        def add(tone, kind, text, label=None, items=None):
            e = {"tone": tone, "kind": kind, "text": text}
            if label is not None:
                e["label"], e["items"] = label, sorted(items or [])
            ev.append(e)

        mk = market[t]
        if mk.get("n"):
            ad = f"A/D {mk['ad']:.2f}" if mk.get("ad") else "no decliners"
            add("neutral", "breadth",
                f"Day breadth {mk['up']} up ({_pc(mk['up'], mk['n'])}) · {mk['down']} down ({_pc(mk['down'], mk['n'])})"
                f" · {mk['flat']} unchanged · {ad}.")
        if t == 0:
            add("neutral", "info", f"First scan of the day: {scans[0]['candles']} completed candle(s).")
        elif not scans[t]["comparable"]:
            add("warn", "gap", "Not comparable with the previous scan (different timeframe); interval views skipped.")
        else:
            span = scans[t]["span"]
            when = "last candle" if span == 1 else f"last {span} candles, a scan was missed"
            if mk.get("i_n"):
                add("neutral", "interval",
                    f"Since {scans[t - 1]['time']} ({when}): {mk['i_up']} up ({_pc(mk['i_up'], mk['i_n'])}) · "
                    f"{mk['i_down']} down ({_pc(mk['i_down'], mk['i_n'])}) of {mk['i_n']} matched names.")
                day_net = mk["up"] - mk["down"]
                int_net = mk["i_up"] - mk["i_down"]
                if day_net > 0 and int_net < 0:
                    add("down", "divergence", "Day breadth still positive, but more names fell than rose in this interval.")
                elif day_net < 0 and int_net > 0:
                    add("up", "divergence", "Day breadth still negative, but more names rose than fell in this interval.")
            prev = market[t - 1]
            parts = []
            for key, nkey, label in (("pdh_k", "pdh_n", "above PD high"), ("vwap_k", "vwap_n", "above PD VWAP"),
                                     ("pdl_k", "pdl_n", "at/below PD low")):
                if prev.get(key) is not None and mk.get(key) is not None and prev[key] != mk[key]:
                    parts.append(f"{label} {prev[key]} → {mk[key]} ({_pc(mk[key], mk[nkey])})")
            if parts:
                add("neutral", "location", "Location: " + " · ".join(parts) + ".")
            if prev.get("rvol_k") is not None and mk.get("rvol_k") is not None and prev["rvol_k"] != mk["rvol_k"]:
                add("neutral", "activity", f"RVOL above {cfg['rvol_active']}: {prev['rvol_k']} → {mk['rvol_k']} "
                                           f"({_pc(mk['rvol_k'], mk['rvol_n'])}).")
            turned_up, turned_down = [], []
            for g in display_groups:
                sr = g["series"]
                a, b = sr[t - 1].get("med"), sr[t].get("med")
                if a is None or b is None or sr[t].get("n", 0) < cfg["thin_group_n"]:
                    continue
                if a <= 0 < b:
                    turned_up.append(g["label"])
                elif a > 0 >= b:
                    turned_down.append(g["label"])
            if turned_up:
                add("up", "sector", f"Median turned positive: {_names(turned_up, 8)}.", "Median turned positive", turned_up)
            if turned_down:
                add("down", "sector", f"Median turned negative: {_names(turned_down, 8)}.", "Median turned negative", turned_down)
            lead = lambda tt: max((g for g in display_groups if g["series"][tt].get("med") is not None
                                   and g["series"][tt].get("n", 0) >= cfg["thin_group_n"]),
                                  key=lambda g: (g["series"][tt]["med"], g["label"]), default=None)
            l0, l1 = lead(t - 1), lead(t)
            if l0 and l1 and l0["key"] != l1["key"]:
                add("neutral", "leader", f"Strongest group now {l1['label']} (was {l0['label']}).")
            new_pdh, lost_pdh, new_pdl, left_pdl = [], [], [], []
            new_bull, new_bear, drop_bull, drop_bear, oi_add, oi_red = [], [], [], [], [], []
            for st in stocks:
                if not (st["pres"][t] and st["pres"][t - 1]):
                    continue
                hh = st["m"].get("above_pd_high", [None] * T)
                ll = st["m"].get("above_pd_low", [None] * T)
                if hh[t - 1] == 0 and hh[t] == 1: new_pdh.append(st["sym"])
                if hh[t - 1] == 1 and hh[t] == 0: lost_pdh.append(st["sym"])
                if ll[t - 1] == 1 and ll[t] == 0: new_pdl.append(st["sym"])
                if ll[t - 1] == 0 and ll[t] == 1: left_pdl.append(st["sym"])
                d = st["d"]
                if d["bull"][t] and not d["bull"][t - 1]: new_bull.append(st["sym"])
                if d["bear"][t] and not d["bear"][t - 1]: new_bear.append(st["sym"])
                if d["bull"][t - 1] and not d["bull"][t]: drop_bull.append(st["sym"])
                if d["bear"][t - 1] and not d["bear"][t]: drop_bear.append(st["sym"])
                if d["add_new"][t]: oi_add.append(st["sym"])
                if d["red_new"][t]: oi_red.append(st["sym"])
            for lst, tone, kind, text in ((new_pdh, "up", "stocks", "Closed above PD high"),
                                          (lost_pdh, "down", "stocks", "Fell back to/below PD high"),
                                          (new_pdl, "down", "stocks", "Closed at/below PD low"),
                                          (left_pdl, "up", "stocks", "Back above PD low"),
                                          (new_bull, "up", "picks", "New bullish"),
                                          (new_bear, "down", "picks", "New bearish"),
                                          (drop_bull, "neutral", "picks", "No longer bullish"),
                                          (drop_bear, "neutral", "picks", "No longer bearish")):
                if lst:
                    add(tone, kind, f"{text}: {_names(lst)}.", text, lst)
            gap = scans[t]["span"] - 1 if scans[t]["comparable"] else 0
            where = "in the last candle" if gap <= 0 else \
                f"in the last candle ({gap} earlier candle{'s' if gap > 1 else ''} not uploaded)"
            if oi_add:
                add("oi-add", "oi", f"Unusual OI addition {where}: {_names(oi_add)}.", f"Unusual OI addition {where}", oi_add)
            if oi_red:
                add("oi-red", "oi", f"Unusual OI reduction {where}: {_names(oi_red)}.", f"Unusual OI reduction {where}", oi_red)
        log.append({"t": t, "time": scans[t]["time"], "events": ev})
    return log


# ---------------------------------------------------------------- the day payload

def list_days(conn) -> list:
    rows = conn.execute(
        "SELECT dataset, trade_date, COUNT(*), MIN(capture_time), MAX(capture_time), "
        "GROUP_CONCAT(capture_time || '/' || timeframe_min) FROM snapshot "
        "GROUP BY dataset, trade_date ORDER BY trade_date DESC, dataset").fetchall()
    return [{"dataset": r[0], "date": r[1], "scans": r[2], "first": r[3], "last": r[4],
             "times": sorted((r[5] or "").split(",")) if r[5] else []} for r in rows]


def map_layout(conn, cfg, present_sectors: dict) -> dict:
    """Fixed row order: sectors by map size (largest first), industries likewise inside each."""
    counts = defaultdict(lambda: defaultdict(set))
    for sector, industry, nse in conn.execute(
            "SELECT sector, industry, COALESCE(nse_symbol, symbol) FROM instrument WHERE source IN ('map','override') "
            "AND klass = 'stock'"):
        counts[sector][industry].add(nse)
    for sector, inds in present_sectors.items():
        for ind in inds:
            counts[sector][ind]  # make sure every present group has a slot
    def sec_size(s):
        return sum(len(v) for v in counts[s].values())
    sectors = sorted(counts, key=lambda s: (s == "Unmapped", -sec_size(s), s))
    out = []
    for s in sectors:
        inds = sorted(counts[s], key=lambda i: (-len(counts[s][i]), i))
        out.append({"sector": s, "map_n": sec_size(s),
                    "split": sec_size(s) >= cfg["split_sector_min_names"] and s != "Unmapped",
                    "industries": [{"industry": i, "map_n": len(counts[s][i])} for i in inds]})
    return {"sectors": out}


def build_day(conn, dataset: str, date: str, cfg: dict) -> dict:
    srows = conn.execute(
        "SELECT id, capture_time, timeframe_min, candles, row_count, warnings, source, ingested_at "
        "FROM snapshot WHERE dataset = ? AND trade_date = ? ORDER BY capture_time", (dataset, date)).fetchall()
    T = len(srows)
    reg = db.metrics(conn)
    base = {"dataset": dataset, "date": date, "config": cfg, "metrics": reg, "loc_names": LOC_NAMES}
    if T == 0:
        return {**base, "scans": [], "stocks": [], "benchmarks": [], "groups": {}, "log": [], "quality": []}

    scans = []
    for i, r in enumerate(srows):
        comparable = i > 0 and r[2] == srows[i - 1][2]
        scans.append({"id": r[0], "time": r[1], "tf": r[2], "candles": r[3], "rows": r[4],
                      "warnings": json.loads(r[5] or "[]"), "source": r[6], "ingested_at": r[7],
                      "comparable": comparable,
                      "span": (r[3] - srows[i - 1][3]) if comparable else r[3]})
    idx = {s["id"]: i for i, s in enumerate(scans)}

    pres = defaultdict(lambda: [False] * T)
    desc = {}
    for sid, sym, d in conn.execute(
            "SELECT r.snapshot_id, r.symbol, r.description FROM snapshot_row r JOIN snapshot s ON s.id = r.snapshot_id "
            "WHERE s.dataset = ? AND s.trade_date = ?", (dataset, date)):
        pres[sym][idx[sid]] = True
        if d:
            desc[sym] = d
    vals = defaultdict(dict)
    for sid, sym, metric, value in conn.execute(
            "SELECT o.snapshot_id, o.symbol, o.metric, o.value FROM observation o JOIN snapshot s ON s.id = o.snapshot_id "
            "WHERE s.dataset = ? AND s.trade_date = ?", (dataset, date)):
        arr = vals[sym].get(metric)
        if arr is None:
            arr = vals[sym][metric] = [None] * T
        arr[idx[sid]] = value

    lookup = db.instrument_lookup(conn)
    ignore = {x.upper() for x in cfg.get("ignore_symbols", [])}
    stocks, benches = [], []
    for sym in sorted(pres):
        if sym.upper() in ignore:
            continue  # e.g. ES1!, USDINR1!: never shown, even in scans stored before the rule existed
        c = db.classify(sym, desc.get(sym, ""), lookup)
        rec = {"sym": sym, "desc": desc.get(sym, c.get("company") or ""), "klass": c["klass"],
               "sector": c["sector"], "industry": c["industry"], "pres": pres[sym], "m": vals.get(sym, {})}
        rec["d"] = derive_stock(rec["m"], rec["pres"], scans, cfg)
        (stocks if c["klass"] in STOCK_CLASSES else benches).append(rec)

    extra = [m for m in reg if not m["builtin"] and m["kind"] != "text"]

    # groups
    members = defaultdict(list)
    for s in stocks:
        members[("market", "all")].append(s)
        if s["klass"] == "stock":
            members[("market", "fo")].append(s)
        members[("sector", s["sector"])].append(s)
        members[("industry", s["sector"] + "|" + s["industry"])].append(s)
    groups = {"market": {}, "sector": {}, "industry": {}}
    for (level, key), mem in members.items():
        series = [group_stats(mem, t, cfg, extra) for t in range(T)]
        apply_scores(series, scans, cfg)
        g = {"key": key, "label": key.split("|")[-1], "series": series,
             "med_streak": streak_of_sign([x.get("med") for x in series]),
             "members": sorted(s["sym"] for s in mem)}
        if level == "industry":
            g["sector"] = key.split("|")[0]
        groups[level][key] = g

    present_sectors = defaultdict(set)
    for s in stocks:
        present_sectors[s["sector"]].add(s["industry"])
    layout = map_layout(conn, cfg, present_sectors)

    display = []  # rows for the change log: sectors, with large sectors split into industries
    for sec in layout["sectors"]:
        if sec["sector"] not in groups["sector"]:
            continue
        if sec["split"]:
            for ind in sec["industries"]:
                g = groups["industry"].get(sec["sector"] + "|" + ind["industry"])
                if g:
                    display.append({**g, "label": f"{sec['sector']} · {ind['industry']}"})
        else:
            display.append(groups["sector"][sec["sector"]])
    log = change_log(T, scans, stocks, display, groups["market"]["all"]["series"] if stocks else [{}] * T, cfg)

    quality = build_quality(T, scans, stocks, benches, groups, cfg)

    def pack(s):
        return {"sym": s["sym"], "desc": s["desc"], "klass": s["klass"], "sector": s["sector"],
                "industry": s["industry"], "pres": [1 if x else 0 for x in s["pres"]],
                "m": {k: [r4(x) for x in v] for k, v in s["m"].items()},
                "d": {k: [r4(x) if not isinstance(x, bool) else (1 if x else 0) for x in v] for k, v in s["d"].items()}}

    def pack_group(g):
        out = {k: v for k, v in g.items() if k != "series"}
        out["series"] = [{k: r4(v) for k, v in st.items()} for st in g["series"]]
        return out

    index_names = cfg.get("index_symbols", {})
    bench_order = {sym: i for i, sym in enumerate(list(index_names) + ["NIFTY1!", "BANKNIFTY1!"])}
    benches.sort(key=lambda s: (bench_order.get(s["sym"], 99), s["klass"] != "index", s["sym"]))
    present = {b["sym"] for b in benches}
    indices = [{"sym": sym, "name": name} for sym, name in index_names.items() if sym in present]
    return {**base, "scans": scans, "layout": layout, "indices": indices,
            "stocks": [pack(s) for s in stocks], "benchmarks": [pack(s) for s in benches],
            "groups": {lvl: {k: pack_group(g) for k, g in d.items()} for lvl, d in groups.items()},
            "log": log, "quality": quality}


def unread_candles(scans, t, cfg) -> list:
    """Candles up to scan t that no scan of the day has read, as 'HH:MM-HH:MM'. Their OI events are unknown."""
    tf = scans[t]["tf"]
    got = {s["candles"] for s in scans[:t + 1] if s["tf"] == tf}
    h0, m0 = map(int, cfg["market_open"].split(":"))
    o = h0 * 60 + m0
    hm = lambda x: f"{x // 60:02d}:{x % 60:02d}"
    return [f"{hm(o + (c - 1) * tf)}-{hm(o + c * tf)}" for c in range(1, scans[t]["candles"] + 1) if c not in got]


def build_quality(T, scans, stocks, benches, groups, cfg) -> list:
    out = []
    for t in range(T):
        here = [s for s in stocks if s["pres"][t]]
        missing = {}
        keys = ["price_pct", "oi_pct", "rvol_pct", "oi_added_pct", "oi_reduced_pct",
                "above_pd_vwap", "above_pd_high", "above_pd_low"]
        if any(s["d"]["ev_src"][t] for s in here):  # a Screener 2.05 scan: the bar counts belong in it too
            keys += ["oi_added_bars", "oi_reduced_bars"]
        for key in keys:
            miss = [s["sym"] for s in here if not s["m"].get(key) or s["m"][key][t] is None]
            if miss:
                missing[key] = miss
        q = {
            "t": t, "time": scans[t]["time"], "candles": scans[t]["candles"], "span": scans[t]["span"],
            "comparable": scans[t]["comparable"], "rows": scans[t]["rows"],
            "stocks": sum(1 for s in here if s["klass"] == "stock"),
            "unmapped": sorted(s["sym"] for s in here if s["klass"] == "unmapped"),
            "benchmarks": sorted(s["sym"] for s in benches if s["pres"][t]),
            "missing": missing,
            "loc_bad": sorted(s["sym"] for s in here if s["d"]["loc_bad"][t]),
            "ev_both": sorted(s["sym"] for s in here if s["d"]["ev_both"][t]),
            "bars_chk": [{"sym": s["sym"], "side": side, "code": s["d"][k][t]}
                         for s in here for side, k in (("added", "add_chk"), ("reduced", "red_chk")) if s["d"][k][t]],
            "bars_src": sum(1 for s in here if s["d"]["ev_src"][t]),
            "unread": unread_candles(scans, t, cfg),
            "thin": sorted(k for k, g in groups["sector"].items()
                           if 0 < g["series"][t].get("n", 0) < cfg["thin_group_n"]),
            "warnings": scans[t]["warnings"],
        }
        if t > 0:
            q["new_symbols"] = sorted(s["sym"] for s in stocks if s["pres"][t] and not s["pres"][t - 1])
            q["dropped_symbols"] = sorted(s["sym"] for s in stocks if s["pres"][t - 1] and not s["pres"][t])
        out.append(q)
    return out
