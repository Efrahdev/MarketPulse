"""The Rotation workspace payloads, built from one Result in memory (one generation, one row).

    workspace(result, t)   market, radar (both levels), group table, breadth strip, candidates and funnel
    stock(result, t, sym)  the compact stock-intelligence module of the stock card
    group(result, t, gid)  the linked views of one selected sector or industry

Row t is the reading in view; row t - 1 is the "pre-market" reading: the evidence at the previous completed
close, before row t's session traded. For an intraday result t is the provisional row; for a completed session t
is that session's close. The radar's display range comes from the completed sessions before t only, so it never
moves while the session trades. Nothing here changes a score; the selection is selection.py.
"""
from __future__ import annotations

import numpy as np

from . import availability, modules, normalisation as nz, selection
from .settings import model, version
from .snapshots import num, pct

LEVELS = ("sector", "industry")
WEIGHT_KEYS = {"momentum": "stock_momentum", "participation": "participation", "entry_quality": "entry_quality",
               "risk": "risk"}


def _f(x, d=1):
    return num(x, d)


def radar_range(result, level, t, cfg=None):
    """Fixed half-ranges (x: RS20 %, y: acceleration %) from completed rows before t (robust quantile)."""
    cfg = cfg or selection.config()
    r = cfg["radar"]
    ev, thin = result.evidence[level], result.group[level]["thin"]
    lo = max(0, t - r["range_sessions"])
    out = {}
    for axis, key in (("x", "rs_20"), ("y", "acceleration")):
        block = ev.values[key][lo:t]
        ok = ~np.isnan(block) & ~thin[lo:t]
        vals = np.abs(block[ok]) * 100.0
        q = float(np.quantile(vals, r["range_quantile"])) if vals.size else 0.0
        half = max(q * r["range_padding"], r["min_half_range_pct"][axis])
        out[axis] = round(float(np.ceil(half * 2) / 2), 1)  # to the next 0.5 %
    out["sessions"] = int(t - lo)
    out["from"] = result.inputs.panel.sessions[lo].isoformat() if t > lo else None
    out["to"] = result.inputs.panel.sessions[t - 1].isoformat() if t >= 1 else None
    return out


def _group_rows(result, level, t, cfg):
    ev, sc = result.evidence[level], result.group[level]
    v = ev.values
    confirmed, candidate, _ = result.states[level]
    sessions = result.inputs.panel.sessions
    trail_n = cfg["radar"]["trail_sessions"]
    rows = []
    for g, gid in enumerate(ev.ids):
        trail = []
        for k in range(max(0, t - trail_n), t):  # completed sessions before the reading in view
            x, y = v["rs_20"][k, g], v["acceleration"][k, g]
            trail.append(None if np.isnan(x) or np.isnan(y) else [sessions[k].isoformat(), pct(x), pct(y)])
        pre = t - 1 if t >= 1 else None

        def at(arr, k, d=1):
            return None if k is None else _f(arr[k, g], d)
        rows.append({
            "id": gid, "name": ev.names[g], "parent_id": ev.parent_at(t).get(gid), "level": level,
            "x": pct(v["rs_20"][t, g]), "y": pct(v["acceleration"][t, g]), "rs5": pct(v["rs_5"][t, g]),
            "x_pre": None if pre is None else pct(v["rs_20"][pre, g]),
            "y_pre": None if pre is None else pct(v["acceleration"][pre, g]),
            "trail": trail,
            "n_eff": _f(v["n_eff"][t, g], 2), "valid": int(v["valid_members"][t, g]),
            "eligible": int(v["eligible_members"][t, g]),
            "top_share": None,
            "breadth": pct(v["breadth_20"][t, g], 1), "breadth_pre": None if pre is None else pct(v["breadth_20"][pre, g], 1),
            "breadth_change_5": _f(v["breadth_change_5"][t, g], 1),
            "abs_20": pct(v["abs_20"][t, g]),
            "M": at(sc["momentum"], t), "M_pre": at(sc["momentum"], pre),
            "E": at(sc["emergence"], t), "E_pre": at(sc["emergence"], pre),
            "P": at(sc["participation"], t), "P_pre": at(sc["participation"], pre),
            "D": at(sc["data_coverage"], t),
            "state": confirmed[t][g], "candidate": candidate[t][g],
            "state_pre": None if pre is None else confirmed[pre][g],
            "thin": bool(sc["thin"][t, g]),
        })
    return rows


def _breadth_strip(result, t, sessions=10, level="sector"):
    """Sector x last sessions breadth (share of members beating the market over 20 sessions), same cohort rule."""
    ev = result.evidence[level]
    lo = max(0, t - sessions + 1)
    days = [result.inputs.panel.sessions[k].isoformat() for k in range(lo, t + 1)]
    rows = []
    for g, gid in enumerate(ev.ids):
        rows.append({"id": gid, "name": ev.names[g],
                     "breadth": [pct(ev.values["breadth_20"][k, g], 1) for k in range(lo, t + 1)],
                     "thin": [bool(result.group[level]["thin"][k, g]) for k in range(lo, t + 1)],
                     "valid": [int(ev.values["valid_members"][k, g]) for k in range(lo, t + 1)],
                     "eligible": [int(ev.values["eligible_members"][k, g]) for k in range(lo, t + 1)],
                     "previous": pct(ev.values["breadth_20"][lo - 1, g], 1) if lo > 0 and not result.group[level]["thin"][lo - 1, g] else None})
    return {"days": days, "provisional_last": bool(result.inputs.panel.provisional and t == result.inputs.panel.T - 1),
            "rows": rows}


def market_block(result, t):
    p = result.inputs.panel
    reg = modules.regime(p, result.bench, result.feats, result.evidence["market"], result.evidence["sector"],
                         result.eligible, t)
    pre = modules.regime(p, result.bench, result.feats, result.evidence["market"], result.evidence["sector"],
                         result.eligible, t - 1) if t >= 1 else None
    msc = result.group["market"]
    return {"regime": reg, "regime_pre": pre,
            "valid_relative_20": int(result.evidence["market"].values["valid_members"][t, 0]),
            "M": _f(msc["momentum"][t, 0]), "E": _f(msc["emergence"][t, 0]),
            "today_return_pct": pct(np.expm1(result.feats.market_lr[t])) if not np.isnan(result.feats.market_lr[t]) else None}


def workspace(result, t, extras=None, cfg=None, selected=None, selected_pre=None):
    """The whole Rotation workspace at row t. `extras`: live list, journal, recorded intraday, impulse.
    `selected` / `selected_pre`: selection.evaluate at t and t - 1 when the caller already has them."""
    cfg = cfg or selection.config()
    p = result.inputs.panel
    extras = extras or {}
    now = selected or selection.evaluate(result, t, cfg)
    pre = selected_pre or (selection.evaluate(result, t - 1, cfg) if t >= 1 else None)
    by_sym_pre = {r["symbol"]: r for r in pre["rows"]} if pre else {}
    for r in now["rows"]:
        q = by_sym_pre.get(r["symbol"])
        r["bucket_pre"] = q["bucket"] if q else None
        r["label_pre"] = q["label"] if q else None
        r["momentum_pre"] = q["momentum"] if q else None
        r["premarket_shortlisted"] = bool(q and q.get("shortlisted"))
    groups = {level: _group_rows(result, level, t, cfg) for level in LEVELS}
    impulse = extras.get("impulse") or {}
    for level, rows in groups.items():
        for row in rows:
            row["impulse"] = (impulse.get(level) or {}).get(row["id"])
    impulse_meta = {k: v for k, v in impulse.items() if k not in ("sector", "industry", "stocks")} if impulse else None
    buckets = {b: [r for r in now["rows"] if r["bucket"] == b] for b in selection.BUCKETS}
    buckets["fading"].sort(key=lambda r: (r.get("momentum_pre") or 0) - (r["momentum"] or 0), reverse=True)
    buckets["extended"].sort(key=lambda r: -(r["extension_atr"] or 0))
    for b in ("emerging", "leadership"):
        buckets[b].sort(key=lambda r: r.get("pool_rank", 1e9))
    # group_emergence, rs20_pct, rs5_pct: the Stocks tab's table columns (8 Dec 2026)
    stocks_index = {r["symbol"]: {k: r[k] for k in ("bucket", "label", "momentum", "group_id", "sector", "industry",
                                                     "bucket_pre", "label_pre", "momentum_pre", "group_emergence",
                                                     "group_name", "group_state", "rs20_pct", "rs5_pct",
                                                     "participation", "entry_quality", "risk", "data_coverage", "setups")}
                    for r in now["rows"]}
    # Actual stock trajectories for the current shortlist only, with the same
    # RS20 and acceleration features used by selection. Null gaps are retained.
    live = (extras.get("live") or {}).get("live") or []
    plotted = set(now["shortlist"]) | {m["symbol"] for m in live if m.get("status") not in ("removed", "pending")}
    lo = max(0, t - cfg["radar"]["trail_sessions"])
    fv = result.feats.values
    candidate_paths = {
        sym: [[p.sessions[k].isoformat(), pct(fv["rs_market_20"][k, j]), pct(fv["acceleration"][k, j])]
              for k in range(lo, t + 1)]
        for j, sym in enumerate(p.symbols) if sym in plotted
    }
    return {
        "row": {"session": p.sessions[t].isoformat(), "provisional": bool(p.provisional and t == p.T - 1),
                "pre_session": p.sessions[t - 1].isoformat() if t >= 1 else None},
        "versions": {"model": version(), "selection": selection.block_version("selection", cfg),
                     "transitions": selection.block_version("transitions", cfg),
                     "impulse": selection.block_version("impulse", cfg), "radar": selection.block_version("radar", cfg)},
        "market": market_block(result, t),
        "radar": {"sessions": [day.isoformat() for day in p.sessions[max(0, t - cfg["radar"]["trail_sessions"]):t + 1]],
                  "ranges": {level: radar_range(result, level, t, cfg) for level in LEVELS},
                  "axes": {"x": "20-session log return relative to the tracked-universe equal-weight index (%)",
                           "y": "Relative acceleration A = RS5 - RS20 / 4 (percentage points)",
                           "size": "Effective number of positive contributors (N_eff), circle area"}},
        "groups": groups,
        "breadth_strip": _breadth_strip(result, t),
        "industry_breadth_strip": _breadth_strip(result, t, level="industry"),
        "candidates": {
            "shortlist": now["shortlist"], "capped": now["capped"], "funnel": now["funnel"], "counts": now["counts"],
            "premarket_shortlist": pre["shortlist"] if pre else [],
            "buckets": buckets, "live": extras.get("live"), "journal": extras.get("journal", []),
            "paths": candidate_paths,
        },
        "stocks": stocks_index,
        "snapshot": extras.get("snapshot"),
        "impulse": impulse_meta,
        "recorded_intraday": extras.get("recorded"),
        "policy": {"selection": cfg["selection"], "transitions": cfg["transitions"], "radar": cfg["radar"]},
        "notes": list(p.notes),
    }


def stock(result, t, symbol, extras=None, cfg=None, selected=None):
    """The compact stock-intelligence module for one stock at row t (pre-market reading = row t - 1)."""
    settings = model()
    p = result.inputs.panel
    if symbol not in p.symbols:
        raise KeyError(symbol)
    j = p.symbols.index(symbol)
    ss, fv, feats = result.stock, result.feats.values, result.feats
    sel = selected or selection.evaluate(result, t, cfg)
    row = next(r for r in sel["rows"] if r["symbol"] == symbol)
    lo = max(0, t - 20)
    sessions = p.sessions
    provisional = bool(p.provisional and t == p.T - 1)
    hist = [[sessions[k].isoformat(), _f(ss["momentum"][k, j])] for k in range(lo, t + 1)]
    parts = ss["_parts"]
    w = settings["weights"]
    waterfall = {}
    for score, wk in WEIGHT_KEYS.items():
        comp = {n: x[:, j] for n, x in parts[score].items()}
        contrib = nz.contributions(comp, w[wk], t)
        waterfall[score] = {
            "score": _f(ss[score][t, j]),
            "weights": w[wk],
            "parts": [{"name": n, "score": _f(comp[n][t]) if n in comp else None, "weight": w[wk][n],
                       "contribution": None if n not in contrib else round(contrib[n], 2)} for n in w[wk]],
            "missing": [n for n in w[wk] if n not in contrib],
        }
    rel_today = feats.rel[t, j]
    delivery_day = None
    for k in range(t, -1, -1):
        if not np.isnan(p.delivery_qty[k, j]):
            delivery_day = sessions[k].isoformat()
            break
    k5 = t - 5
    return {
        "symbol": symbol, "session": sessions[t].isoformat(), "provisional": provisional,
        "as_of": (p.as_of_time if provisional else availability.at(sessions[t], availability.time(15, 30))).isoformat()
        if (p.as_of_time or not provisional) else None,
        "scores": {"M": _f(ss["momentum"][t, j]), "M_pre": _f(ss["momentum"][t - 1, j]) if t >= 1 else None,
                   "M_change_today": _f(ss["momentum"][t, j] - ss["momentum"][t - 1, j]) if t >= 1 else None,
                   "M_change_5": _f(ss["momentum"][t, j] - ss["momentum"][k5, j]) if k5 >= 0 else None,
                   "P": _f(ss["participation"][t, j]), "Q": _f(ss["entry_quality"][t, j]), "R": _f(ss["risk"][t, j]),
                   "D": _f(ss["data_coverage"][t, j])},
        "momentum_history": hist,
        "relative": {"today_pct": pct(np.expm1(rel_today)) if not np.isnan(rel_today) else None,
                     "rs5_pct": pct(fv["rs_market_5"][t, j]), "rs20_pct": pct(fv["rs_market_20"][t, j]),
                     "rs60_pct": pct(fv["rs_market_60"][t, j]), "peer_rs20_pct": pct(fv["rs_peer_20"][t, j]),
                     "acceleration_pct": pct(fv["acceleration"][t, j]),
                     "extension_atr": _f(fv["extension_atr"][t, j], 2),
                     "benchmark": "tracked-universe equal-weight index",
                     "peer_benchmark": ("industry", "sector", "market", None)[int(result.bench.peer_level[t, j])]
                     if result.bench.peer_level[t, j] >= 0 else None},
        "group": {"level": row["group_level"], "id": row["group_id"], "name": row["group_name"],
                  "emergence": row["group_emergence"], "momentum": row["group_momentum"], "state": row["group_state"],
                  "fallback": row["group_fallback"], "sector": row["sector"], "industry": row["industry"],
                  "note": "Emergence is calculated for groups only; this is the group's score, not the stock's."},
        "classification": {"bucket": row["bucket"], "label": row["label"], "tags": row["tags"],
                           "reasons": row["reasons"], "setups": row["setups"],
                           "shortlisted": row.get("shortlisted"), "cap": row.get("cap")},
        "waterfall": waterfall,
        "sources": {"prices": sessions[t].isoformat() + (" (intraday, provisional)" if provisional else ""),
                    "delivery": delivery_day, "lagged": sorted(feats.lagged) if provisional else [],
                    "model": version(), "selection": sel["versions"]["selection"]},
        "live": (extras or {}).get("live_member"),
        "impulse": (extras or {}).get("impulse"), "impulse_status": (extras or {}).get("impulse_status"),
    }


def group(result, t, gid, extras=None):
    level = gid.split(":", 1)[0]
    if level not in ("sector", "industry", "macro"):
        raise KeyError(gid)
    ev, sc = result.evidence[level], result.group[level]
    if gid not in ev.ids:
        raise KeyError(gid)
    g = ev.ids.index(gid)
    sessions = result.inputs.panel.sessions
    lo = max(0, t - 20)
    series = [{"session": sessions[k].isoformat(), "rs20": pct(ev.values["rs_20"][k, g]),
               "rs5": pct(ev.values["rs_5"][k, g]), "acc": pct(ev.values["acceleration"][k, g]),
               "breadth": pct(ev.values["breadth_20"][k, g], 1), "M": _f(sc["momentum"][k, g]),
               "E": _f(sc["emergence"][k, g])} for k in range(lo, t + 1)]
    children = []
    if level in ("sector", "macro"):
        child = "industry" if level == "sector" else "sector"
        cev, csc = result.evidence[child], result.group[child]
        for c, cid in enumerate(cev.ids):
            if cev.parent_at(t).get(cid) == gid:
                children.append({"id": cid, "name": cev.names[c], "M": _f(csc["momentum"][t, c]),
                                 "E": _f(csc["emergence"][t, c]), "rs20": pct(cev.values["rs_20"][t, c]),
                                 "rs5": pct(cev.values["rs_5"][t, c]), "breadth": pct(cev.values["breadth_20"][t, c], 1),
                                 "valid": int(cev.values["valid_members"][t, c]), "thin": bool(csc["thin"][t, c]),
                                 "state": result.states[child][0][t][c]})
    cols = np.flatnonzero(ev.matrix_at(t)[g])
    rs = result.feats.values["rs_market_20"][t]
    n = ev.values["valid_members"][t, g]
    members = []
    for j in cols:
        valid = bool(result.eligible[t, j]) and not np.isnan(rs[j])
        members.append({"symbol": result.inputs.panel.symbols[j], "rs20": pct(rs[j]),
                        "contribution": pct(rs[j] / n, 3) if valid and n else None, "valid": valid,
                        "M": _f(result.stock["momentum"][t, j])})
    members.sort(key=lambda r: -(r["contribution"] if r["contribution"] is not None else -1e9))
    pos = [m["contribution"] for m in members if m["contribution"] and m["contribution"] > 0]
    top_share = round(max(pos) / sum(pos), 3) if pos else None
    return {"id": gid, "name": ev.names[g], "level": level, "series": series, "children": children,
            "members": members, "concentration": {"n_eff": _f(ev.values["n_eff"][t, g], 2), "top_share": top_share,
                                                  "valid": int(n)},
            "impulse": ((extras or {}).get("impulse") or {}).get(level, {}).get(gid)}
