"""Rotation Impulse (config/rotation_selection.json, block "impulse"): a research diagnostic of today's intraday
push, for groups and stocks. It is independent of M, E, P and Q and never feeds a score or the selection.

Stock atoms at the newest completed slot k (all relative to the tracked-universe equal-weight mean of the same
slot, so a market-wide move is not an impulse):
  relative_today       log(close_k / previous close) minus the universe mean                 (return units)
  directional_volume   sign(relative_today) x log(time-adjusted relative volume through k)   (log units)
  acceleration         relative return over the last `acceleration_slots` slots minus the day's pace for as
                       many slots: rel_last_n - rel_today x n / (k + 1)                       (return units)
  price_oi             sign(relative_today) x today's futures OI change (fraction of yesterday's OI): new
                       positions in the direction of the move score positive, unwinding against it negative
  persistence_today    share of slots 0..k with a positive relative slot return, minus 0.5  (stock variant only)
Group atoms: the equal-weight mean of the valid members' atoms; breadth_today = share of valid members with a
positive relative_today, minus 0.5 (the group variant's breadth component).

Calibration at equal elapsed time: each atom is divided by a robust scale, the median absolute value of the
same atom at the same slot k over the previous sessions (pooled across stocks, or across groups of the level),
floored at `scale_floor_pct` (returns) or 0.05 (the other units). Component score = 50 + 50 tanh(z / divisor).
Price-OI has no stored same-time history of futures OI: its scale is today's cross-section (median absolute
value across stocks, or groups), and the payload says so.
Impulse = weighted mean of the available components (50 = neutral). Missing inputs: the weights of the
available components are reported; below `min_coverage`, or without the critical component, it is suppressed.
Fewer than `min_history_sessions` same-time sessions: suppressed for every entity (no uncalibrated scores).
"""
from __future__ import annotations

import numpy as np

from . import selection

RETURN_ATOMS = ("relative_today", "acceleration")


def _lr(close, prev):
    with np.errstate(divide="ignore", invalid="ignore"):
        x = np.log(close / prev)
    return np.where(np.isfinite(x), x, np.nan)


def _demean(x):
    ok = ~np.isnan(x)
    return x - np.nanmean(x) if ok.sum() >= 5 else np.full_like(x, np.nan)


def stock_atoms(slot_close, prev_close, rvol, oi_change, k, n_acc, oi_now=None):
    """Atoms of one session at slot k. slot_close [slots, N]; prev_close [N]; rvol [N] (or None)."""
    lr_k = _lr(slot_close[k], prev_close)
    rel = _demean(lr_k)
    out = {"relative_today": rel}
    if rvol is not None:
        with np.errstate(divide="ignore", invalid="ignore"):
            lv = np.log(rvol)
        out["directional_volume"] = np.where(np.isfinite(lv), np.sign(rel) * lv, np.nan)
    else:
        out["directional_volume"] = np.full_like(rel, np.nan)
    if k >= n_acc:
        recent = _demean(_lr(slot_close[k], slot_close[k - n_acc]))
        out["acceleration"] = recent - rel * n_acc / (k + 1)
    else:
        out["acceleration"] = np.full_like(rel, np.nan)
    # persistence: share of slots with a positive relative slot return (slot 0 against the previous close)
    prev_slot = np.vstack([prev_close[None, :], slot_close[:k]])
    steps = np.vstack([_demean(_lr(slot_close[i], prev_slot[i])) for i in range(k + 1)])
    seen = ~np.isnan(steps)
    with np.errstate(invalid="ignore"):
        share = np.where(seen.sum(0) > 0, (np.where(seen, steps > 0, False)).sum(0) / np.maximum(seen.sum(0), 1), np.nan)
    out["persistence_today"] = share - 0.5
    if oi_change is not None and oi_now is not None:
        with np.errstate(divide="ignore", invalid="ignore"):
            frac = oi_change / (oi_now - oi_change)
        frac = np.where(np.isfinite(frac), frac, np.nan)
        out["price_oi"] = np.sign(rel) * frac
    else:
        out["price_oi"] = np.full_like(rel, np.nan)
    return out


def group_atoms(atoms, matrix, valid):
    """[G] atoms: member means (valid members with the atom), plus breadth_today."""
    matrix = np.asarray(matrix).astype(bool)
    G = matrix.shape[0]
    out = {}
    for name, x in atoms.items():
        if name == "persistence_today":
            continue
        vals = np.full(G, np.nan)
        for g in range(G):
            m = matrix[g] & valid & ~np.isnan(x)
            if m.sum() >= 2:
                vals[g] = float(np.mean(x[m]))
        out[name] = vals
    rel = atoms["relative_today"]
    br = np.full(G, np.nan)
    for g in range(G):
        m = matrix[g] & valid & ~np.isnan(rel)
        if m.sum() >= 3:
            br[g] = float(np.mean(rel[m] > 0)) - 0.5
    out["breadth_today"] = br
    return out


def _scale(samples, floor):
    vals = np.abs(np.concatenate([s[~np.isnan(s)] for s in samples])) if samples else np.array([])
    if vals.size < 20:
        return None
    return max(float(np.median(vals)), floor)


def _score(atoms, scales, weights, critical, min_cov, divisor, idx):
    comps, avail = {}, 0.0
    total_w = sum(weights.values())
    acc = 0.0
    for name, w in weights.items():
        x = atoms.get(name)
        sc = scales.get(name)
        raw = None if x is None or np.isnan(x[idx]) else float(x[idx])
        if raw is None or sc is None:
            comps[name] = {"raw": raw, "score": None, "weight": w}
            continue
        s = 50.0 + 50.0 * float(np.tanh(raw / sc / divisor))
        comps[name] = {"raw": round(raw, 6), "score": round(s, 1), "weight": w}
        acc += w * s
        avail += w
    coverage = avail / total_w if total_w else 0.0
    missing_critical = [c for c in critical if comps.get(c, {}).get("score") is None]
    if missing_critical or coverage < min_cov or avail == 0:
        note = ("critical input missing: " + ", ".join(missing_critical)) if missing_critical else \
            f"coverage {coverage:.0%} below {min_cov:.0%}"
        return {"score": None, "components": comps, "coverage": round(coverage, 2), "note": "suppressed: " + note}
    eff = {n: round(c["weight"] / avail, 3) for n, c in comps.items() if c["score"] is not None}
    note = None if coverage >= 0.999 else "reduced model: " + ", ".join(n for n, c in comps.items() if c["score"] is None) + " missing"
    return {"score": round(acc / avail, 1), "components": comps, "coverage": round(coverage, 2),
            "effective_weights": eff, "note": note}


def _history(result, history, k, n_acc):
    p = result.inputs.panel
    hist_stock, hist_group = {}, {"sector": {}, "industry": {}}
    days_used = 0
    if history is not None and k < history["close"].shape[1]:
        idx = {d: i for i, d in enumerate(p.sessions)}
        for d, day in enumerate(history["days"]):
            i = idx.get(day)
            if i is None or i < 1:
                continue
            close_d = history["close"][d, :k + 1]
            if np.isnan(close_d[k]).mean() > 0.5:
                continue
            cum = history["cumvol"][d, k]
            with np.errstate(divide="ignore", invalid="ignore"):
                prof = np.nanmedian(history["cumvol"][:, k], axis=0)
                rv = np.where((prof > 0) & np.isfinite(cum), cum / prof, np.nan)
            a = stock_atoms(close_d, p.close[i - 1], rv, None, k, n_acc)
            valid_d = result.eligible[i] & result.valid[i]
            for name, x in a.items():
                hist_stock.setdefault(name, []).append(np.where(valid_d, x, np.nan))
            for level in ("sector", "industry"):
                ev = result.evidence[level]
                for name, x in group_atoms(a, ev.matrix_at(i), valid_d).items():
                    hist_group[level].setdefault(name, []).append(x)
            days_used += 1
    return hist_stock, hist_group, days_used


def compute(result, history, cfg=None):
    """Impulse at the provisional row of an intraday Result. `history`: intraday.PROFILE.history.
    Returns {"slot", "history_sessions", "sector": {...}, "industry": {...}, "stocks": {...}, "diagnostics"}
    or {"status": ..., "detail": ...} when it cannot be calibrated."""
    cfg = cfg or selection.config()
    ic = cfg["impulse"]
    p = result.inputs.panel
    if not p.provisional or p.slot_close is None:
        return {"status": "unavailable", "detail": "Impulse is an intraday diagnostic: no provisional row."}
    t = p.T - 1
    k = int(p.slot_close.shape[0] - 1)
    n_acc = int(ic["acceleration_slots"])
    valid = result.eligible[t] & result.valid[t]
    prev_close = p.close[t - 1]
    today = stock_atoms(p.slot_close, prev_close, p.rvol_time_adjusted, p.fut_oi_change[t], k, n_acc, p.fut_oi[t])
    # same-time history (previous sessions, slot k): fixed for the day, so built once per slot and kept
    key = (k, n_acc, tuple(p.sessions[-25:]))
    memo = history.setdefault("_memo", {}) if history is not None else {}
    if key not in memo:
        memo[key] = _history(result, history, k, n_acc)
    hist_stock, hist_group, days_used = memo[key]
    if days_used < ic["min_history_sessions"]:
        return {"status": "suppressed", "slot": k, "history_sessions": days_used,
                "detail": f"Only {days_used} earlier sessions cover slot {k} with minute data "
                          f"(needs {ic['min_history_sessions']}): no same-time calibration, so no Impulse today."}
    floor_ret = ic["scale_floor_pct"] / 100.0

    def scales(hist):
        out = {}
        for name, samples in hist.items():
            out[name] = _scale(samples, floor_ret if name in RETURN_ATOMS else 0.05)
        return out

    def cross(x):  # price-OI: today's cross-section (no same-time OI history is stored)
        v = np.abs(x[~np.isnan(x)])
        return max(float(np.median(v)), 0.002) if v.size >= 8 else None
    s_scales = scales(hist_stock)
    s_scales["price_oi"] = cross(np.where(valid, today["price_oi"], np.nan))
    out = {"status": "ok", "slot": k, "history_sessions": days_used,
           "calibration": "same-time history of the previous sessions; price-OI against today's cross-section", "as_of": p.as_of_time.isoformat(),
           "version": selection.block_version("impulse", cfg)}
    stocks = {}
    for j, sym in enumerate(p.symbols):
        if valid[j]:
            stocks[sym] = _score(today, s_scales, ic["stock_weights"], ic["critical"], ic["min_coverage"],
                                 ic["tanh_divisor"], j)
    out["stocks"] = stocks
    groups_out = {}
    for level in ("sector", "industry"):
        ev = result.evidence[level]
        g_today = group_atoms(today, ev.matrix_at(t), valid)
        g_scales = scales(hist_group[level])
        g_scales["price_oi"] = cross(g_today["price_oi"])
        thin = result.group[level]["thin"][t]
        groups_out[level] = {gid: (_score(g_today, g_scales, ic["weights"], ic["critical"], ic["min_coverage"],
                                          ic["tanh_divisor"], g) if not thin[g] else
                                   {"score": None, "note": "thin group"}) for g, gid in enumerate(ev.ids)}
    out.update(groups_out)
    out["diagnostics"] = diagnostics(out, today, s_scales, valid)
    return out


def diagnostics(out, today, scales, valid):
    """Factor overlap (rank correlation of the stock components today) and the agreement with a simpler
    baseline (relative return and breadth only) across sectors and industries."""
    names = [n for n in ("relative_today", "persistence_today", "directional_volume", "acceleration", "price_oi")
             if n in today]
    mat = np.vstack([today[n] for n in names])
    ok = valid & ~np.isnan(mat).any(axis=0)
    corr = None
    if ok.sum() >= 20:
        ranks = np.vstack([_rank(x[ok]) for x in mat])
        corr = {a: {b: round(float(np.corrcoef(ranks[i], ranks[j])[0, 1]), 2) for j, b in enumerate(names)}
                for i, a in enumerate(names)}
    full, simple = [], []
    for level in ("sector", "industry"):
        for gid, g in out.get(level, {}).items():
            c = g.get("components") or {}
            r, b = (c.get("relative_today") or {}).get("score"), (c.get("breadth_today") or {}).get("score")
            if g.get("score") is not None and r is not None and b is not None:
                full.append(g["score"])
                simple.append((r + b) / 2)
    base = round(float(np.corrcoef(_rank(np.array(full)), _rank(np.array(simple)))[0, 1]), 2) if len(full) >= 8 else None
    return {"stock_component_rank_correlation": corr, "stocks_with_all_components": int(ok.sum()),
            "baseline_rank_correlation": base, "baseline": "mean of the relative-return and breadth components",
            "groups_compared": len(full)}


def _rank(x):
    order = np.argsort(x, kind="stable")
    r = np.empty(len(x))
    r[order] = np.arange(len(x))
    return r
