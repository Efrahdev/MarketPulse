"""Candidate selection (config/rotation_selection.json, block "selection"): four mutually exclusive stock buckets,
a funnel and a capped shortlist. Research heuristics on top of the core scores; nothing here changes a score.

Buckets, in precedence order (each stock gets at most one primary bucket, plus secondary tags):
  fading      historically strong (M >= 65 at some point in the previous 10 completed sessions), relative
              acceleration now negative, and either M down >= 10 points over 5 sessions or peer RS20 that was
              positive 5 sessions ago and is negative now. Missing data never counts as fading.
  extended    price more than 3 ATR above its 20-session average (the setup engine's own extension_atr), only for
              a stock with underlying strength (it would pass the emerging or leadership strength test).
  leadership  common gates + M >= 65, RS20 > 0, peer RS20 > 0, 20-session return > 0, RS5 > 0 (a pullback setup is
              exempt), and its primary group confirmed accelerating or established with breadth >= 60% and
              participation >= 55 (when valid).
  emerging    common gates + M >= 60, RS5 > 0, stock acceleration > 0, 5-session return > 0, peer RS5 > 0, and its
              primary group with emergence >= 70, acceleration > 0, breadth up >= 10 points over 5 sessions and
              participation >= 50 (when valid). When RS20, peer RS20 or the 20-session return is not positive it is
              an "emerging recovery", which also needs RS5 and acceleration scores >= 70 and positive directional
              volume.
  early_observation  passes every emerging test except the setup: shown, never shortlisted.
Common gates: eligible and valid today, data coverage >= 80, entry quality >= 65, risk < 60 (unknown risk fails),
participation >= 55 when valid, a qualifying setup, sector not confirmed weakening. The F&O ban is a futures flag
(reason code futures_flag_fno_ban), not a gate: cash is the execution instrument (plan B2, 15 Dec 2026).

Group breadth confirms a stock from its peers only (plan B4, 15 Dec 2026): the leadership breadth and the emerging
breadth change are recomputed without the stock (leave-one-out) and need at least `min_confirming_peers` peers, or
the group test fails with the reason too_few_peers_to_confirm. The group's own breadth, as shown for the group,
keeps every member.

Primary group: the industry; the sector only when the industry is structurally too small (fewer than the
configured eligible members). An industry that is big enough but lacks today's evidence is not replaced: the
stock then fails the group test with that reason.

Shortlist: separate ranked pools; alternate, starting with emerging; at most 7 in total, 3 per sector and 2 per
industry; no minimum. Emerging rank: group emergence, stock acceleration, entry quality, momentum, symbol.
Leadership rank: momentum, peer RS20, group momentum, entry quality, symbol.
"""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json

import numpy as np

from . import opportunities
from .settings import ROOT, _clean, model

CONFIG = ROOT / "config" / "rotation_selection.json"
BUCKETS = ("fading", "extended", "leadership", "emerging", "early_observation")
FUNNEL = ("tracked", "eligible", "valid", "sector_context", "group_context", "strength", "participation",
          "entry_risk", "setup", "monitoring", "caps", "shortlist")
FUNNEL_LABEL = {
    "tracked": "Tracked universe", "eligible": "Eligible (price, liquidity, history)",
    "valid": "Valid data today and data coverage", "sector_context": "Sector not weakening",
    "group_context": "Industry (or sector) qualifies", "strength": "Relative strength and momentum",
    "participation": "Participation", "entry_risk": "Entry quality and risk", "setup": "Qualifying setup",
    "monitoring": "Not fading or extended", "caps": "Sector and industry caps", "shortlist": "Shortlist (maximum)",
}


@lru_cache(maxsize=1)
def config():
    return _clean(json.loads(CONFIG.read_text(encoding="utf-8")))


def block_version(name, cfg=None):
    block = (cfg or config())[name]
    digest = hashlib.sha256(json.dumps(block, sort_keys=True).encode()).hexdigest()[:8]
    return f"{block['version']}+{digest}"


def _gt(x, k):
    with np.errstate(invalid="ignore"):
        return np.asarray(x > k) & ~np.isnan(x)


def _ge(x, k):
    with np.errstate(invalid="ignore"):
        return np.asarray(x >= k) & ~np.isnan(x)


def primary_groups(result, t, cfg=None, settings=None):
    """Per stock: (level, group index in that level, reason). Industry unless structurally too small."""
    settings = settings or model()
    ind, sec = result.evidence["industry"], result.evidence["sector"]
    cls = result.inputs.classification
    p = result.inputs.panel
    min_ind = settings["taxonomy"]["min_industry_members"]

    timeline = getattr(result.inputs, "reference_timeline", None)

    if timeline is not None:
        im = ind.matrix_at(t)
        sm = sec.matrix_at(t)
        out = []

        for j in range(p.N):
            if not timeline.included[t, j]:
                out.append((None, None, None, "not tracked"))
                continue

            ii = np.flatnonzero(im[:, j])
            si = np.flatnonzero(sm[:, j])

            if ii.size > 1 or si.size > 1:
                raise ValueError("Ambiguous primary group")

            gi = int(ii[0]) if ii.size else None
            gs = int(si[0]) if si.size else None

            if gs is None:
                out.append((
                    None, None, None,
                    "sector classification unavailable"
                ))
                continue

            if gi is None:
                out.append((
                    "sector", gs, None,
                    "industry classification unavailable: sector used"
                ))
                continue

            members = ind.values["eligible_members"][t, gi]

            if members >= min_ind:
                out.append(("industry", gi, gs, None))
            else:
                out.append((
                    "sector", gs, gi,
                    f"industry has {int(members or 0)} eligible stocks (< {min_ind}): sector used"
                ))

        return out

    ind_pos = {gid: g for g, gid in enumerate(ind.ids)}
    sec_pos = {gid: g for g, gid in enumerate(sec.ids)}
    from .snapshots import _gid
    out = []
    for symbol in p.symbols:
        c = cls[symbol]
        gi, gs = ind_pos[_gid("industry", c.industry)], sec_pos[_gid("sector", c.sector)]
        members = ind.values["eligible_members"][t, gi]
        if not (members >= min_ind):
            out.append(("sector", gs, gi, f"industry has {int(members or 0)} eligible stocks (< {min_ind}): sector used"))
        else:
            out.append(("industry", gi, gs, None))
    return out


def evaluate(result, t, cfg=None, settings=None):
    """Classify every stock at row t. Returns a dict with per-stock rows, the shortlist and the funnel."""
    cfg = cfg or config()
    settings = settings or model()
    sel = cfg["selection"]
    com, em, ld, fd, ex = sel["common"], sel["emerging"], sel["leadership"], sel["fading"], sel["extended"]
    p = result.inputs.panel
    ss, fv = result.stock, result.feats.values
    N = p.N
    M, P, Q, R, C = (ss[k][t] for k in ("momentum", "participation", "entry_quality", "risk", "data_coverage"))
    rs5, rs20 = fv["rs_market_5"][t], fv["rs_market_20"][t]
    peer5, peer20 = fv["rs_peer_5"][t], fv["rs_peer_20"][t]
    acc, abs5, abs20 = fv["acceleration"][t], fv["abs_ret_5"][t], fv["abs_ret_20"][t]
    dvol, ext = fv["directional_volume_10"][t], fv["extension_atr"][t]
    timeline = getattr(result.inputs, "reference_timeline", None)
    groups = primary_groups(result, t, cfg, settings)

    tracked_count = (
        int(timeline.included[t].sum())
        if timeline is not None else N
    )

    row_cls = (
        timeline.classifications[t]
        if timeline is not None
        else result.inputs.classification
    )

    def gval(level, key, source="group"):
        arr = (result.group[level] if source == "group" else result.evidence[level].values)[key][t]
        return arr

    gE, gM, gP, gAcc, gBc, gB = (np.full(N, np.nan) for _ in range(6))
    gN, gK, gC = (np.full(N, np.nan) for _ in range(3))      # valid members, outperformers, breadth-change cohort
    member_then = np.zeros(N, dtype=bool)
    gState, gName, gId = [None] * N, [None] * N, [None] * N
    sector_state = [None] * N
    sec_ev = result.evidence["sector"]
    for j, (level, g, other, _) in enumerate(groups):
        if level is None:
            continue
        gE[j], gM[j], gP[j] = gval(level, "emergence")[g], gval(level, "momentum")[g], gval(level, "participation")[g]
        gAcc[j], gBc[j], gB[j] = (gval(level, k, "ev")[g] for k in ("acceleration", "breadth_change_5", "breadth_20"))
        gN[j], gK[j], gC[j] = (gval(level, k, "ev")[g] for k in ("valid_members", "outperforming_20", "breadth_cohort_5"))
        ev_l = result.evidence[level]
        member_then[j] = t >= 5 and bool(ev_l.matrix_at(t - 5)[g][j])
        gState[j] = result.states[level][0][t][g]
        gName[j], gId[j] = result.evidence[level].names[g], result.evidence[level].ids[g]
        gs = g if level == "sector" else other
        sector_state[j] = result.states["sector"][0][t][gs]
    sector_ok = np.array([
        s not in com["sector_veto_states"]
        for s in sector_state
    ])

    if timeline is not None:
        sector_ok &= np.array([
            group[0] is not None for group in groups
        ], dtype=bool)

    # setups and the engine's own gates, with the primary group's emergence as context
    ranked = opportunities.rank(p, result.eligible, result.valid, result.feats, ss, gM, gE, t, settings)
    setups = [r["setups"] for r in ranked]
    has_setup = np.array([bool(s) for s in setups])
    eligible = result.eligible[t] & result.valid[t]      # the F&O ban is a futures flag, not a cash gate (plan B2)
    valid = eligible & _ge(C, com["min_data_coverage"])
    p_ok = np.isnan(P) | _ge(P, com["min_participation"])
    entry_risk = _ge(Q, com["min_entry_quality"]) & (_gt(com["max_risk"] - R, 0))  # unknown risk fails
    setup_ok = has_setup if com["require_setup"] else np.ones(N, dtype=bool)

    # group tests. Plan B4: the group's breadth confirms a stock from its peers only (leave-one-out) and needs at
    # least min_confirming_peers of them; the group's own breadth (shown for the group) keeps every member.
    peers_min = com.get("min_confirming_peers", 3)
    rs20_then = fv["rs_market_20"][t - 5] if t >= 5 else np.full(N, np.nan)
    own_now = (result.eligible[t] & np.isfinite(rs20)).astype(float)
    # the stock's place in the fixed cohort, exactly as aggregation.build counts it (the static-matrix path does not
    # ask for eligibility 5 sessions ago)
    legacy = result.evidence["sector"].matrix.ndim == 2
    was_eligible = np.ones(N, dtype=bool) if legacy else (result.eligible[t - 5] if t >= 5 else np.zeros(N, dtype=bool))
    own_then = own_now * member_then * was_eligible * np.isfinite(rs20_then)
    peers = gN - own_now
    cohort_peers = gC - own_then
    with np.errstate(invalid="ignore", divide="ignore"):
        gB_peer = np.where(peers >= peers_min, (gK - own_now * (rs20 > 0)) / peers, np.nan)
        moved = gBc / 100.0 * gC - own_then * ((rs20 > 0).astype(float) - (rs20_then > 0).astype(float))
        gBc_peer = np.where(cohort_peers >= peers_min, moved / cohort_peers * 100.0, np.nan)
    few_peers = ~(peers >= peers_min)
    g_em = _ge(gE, em["min_group_emergence"]) & _gt(gAcc, 0) & _ge(gBc_peer, em["min_group_breadth_change_pp"]) & \
        (np.isnan(gP) | _ge(gP, em["min_group_participation"]))
    g_ld = np.array([s in ld["group_states"] for s in gState]) & _ge(gB_peer, ld["min_group_breadth"]) & \
        (np.isnan(gP) | _ge(gP, ld["min_group_participation"]))
    # stock strength tests
    s_em_core = _ge(M, em["min_momentum"]) & _gt(rs5, 0) & _gt(acc, 0) & _gt(abs5, 0) & _gt(peer5, 0)
    long_ok = _gt(rs20, 0) & _gt(peer20, 0) & _gt(abs20, 0)
    rec = em["recovery"]
    s_recovery = s_em_core & ~long_ok & _ge(ss["rs_market_5"][t], rec["min_rs5_score"]) & \
        _ge(ss["acceleration"][t], rec["min_acceleration_score"]) & _gt(dvol, rec["min_directional_volume"])
    s_em = (s_em_core & long_ok) | s_recovery
    exempt = np.array([any(x in ld["rs5_exempt_setups"] for x in s) for s in setups], dtype=bool)
    s_ld = _ge(M, ld["min_momentum"]) & long_ok & (_gt(rs5, 0) | exempt)
    gates = valid & sector_ok & p_ok & entry_risk
    leadership = gates & g_ld & s_ld & setup_ok
    emerging = gates & g_em & s_em & setup_ok
    early = gates & g_em & s_em & ~setup_ok

    # monitoring buckets
    T0 = max(0, t - fd["lookback_sessions"])
    hist = ss["momentum"][T0:t]
    with np.errstate(invalid="ignore"):
        strong_before = (np.nanmax(np.where(np.isnan(hist), -np.inf, hist), axis=0) >= fd["strong_momentum"]) \
            if t > T0 else np.zeros(N, dtype=bool)
        k = t - fd["drop_sessions"]
        m_then = ss["momentum"][k] if k >= 0 else np.full(N, np.nan)
        peer_then = fv["rs_peer_20"][k] if k >= 0 else np.full(N, np.nan)
        drop = _ge(m_then - M, fd["momentum_drop_points"])
        peer_cross = _gt(peer_then, 0) & (peer20 < 0)
    fading = eligible & strong_before & (acc < 0) & ~np.isnan(acc) & (drop | peer_cross)
    strength = (_ge(M, em["min_momentum"]) & _gt(rs5, 0)) | (_ge(M, ld["min_momentum"]) & _gt(rs20, 0))
    extended = eligible & strength & _gt(ext, ex["max_extension_atr"])

    bucket = np.full(N, None, dtype=object)
    bucket[early] = "early_observation"
    bucket[emerging] = "emerging"
    bucket[leadership] = "leadership"
    bucket[extended] = "extended"
    bucket[fading] = "fading"

    rows = []
    for j, symbol in enumerate(p.symbols):
        c = row_cls.get(symbol)
        level, g, other, fallback = groups[j]

        if timeline is None:
            sector_name, industry_name = c.sector, c.industry
        else:
            gs = g if level == "sector" else other
            gi = g if level == "industry" else other

            sector_name = (
                sec_ev.names[gs] if gs is not None else None
            )

            industry_name = (
                result.evidence["industry"].names[gi]
                if gi is not None else None
            )
        tags = []
        if bucket[j] in ("leadership", "emerging", "extended", "fading"):
            if bucket[j] != "leadership" and leadership[j]:
                tags.append("also_leadership")
            if bucket[j] != "emerging" and emerging[j]:
                tags.append("also_emerging")
            if bucket[j] != "extended" and extended[j]:
                tags.append("also_extended")
            if _gt(acc[j:j + 1], 0)[0]:
                tags.append("accelerating")
        label = None
        if bucket[j] == "emerging":
            label = "emerging_recovery" if s_recovery[j] else "emerging"
        elif bucket[j] == "leadership":
            label = leadership_code(gState[j], gAcc[j])
        rows.append({
            "symbol": symbol, "bucket": bucket[j], "label": label, "tags": tags,
            "sector": sector_name, "industry": industry_name, "group_level": level, "group_id": gId[j],
            "group_name": gName[j], "group_fallback": fallback, "group_state": gState[j],
            "group_emergence": _num(gE[j]), "group_momentum": _num(gM[j]),
            "momentum": _num(M[j]), "participation": _num(P[j]), "entry_quality": _num(Q[j]), "risk": _num(R[j]),
            "data_coverage": _num(C[j]), "rs5_pct": _pct(rs5[j]), "rs20_pct": _pct(rs20[j]),
            "peer_rs20_pct": _pct(peer20[j]), "acceleration_pct": _pct(acc[j]), "extension_atr": _num(ext[j], 2),
            "group_peers": None if not np.isfinite(peers[j]) else int(peers[j]),
            "group_peer_breadth_pct": _pct(gB_peer[j]), "group_peer_breadth_change_pp": _num(gBc_peer[j], 2),
            "setups": setups[j],
            "reasons": reasons(j, locals()),
        })
    shortlist, capped = build_shortlist(rows, sel["shortlist"], acc, ss, t)
    funnel = funnel_counts(tracked_count, result.eligible[t], eligible, valid, sector_ok, g_em, g_ld, s_em, s_ld, p_ok,
                           entry_risk, setup_ok, emerging | leadership, rows, shortlist)
    return {"rows": rows, "shortlist": shortlist, "capped": capped, "funnel": funnel,
            "counts": {b: int(sum(1 for r in rows if r["bucket"] == b)) for b in BUCKETS},
            "versions": {"selection": block_version("selection", cfg)}}


def leadership_code(state, group_acc):
    if state == "accelerating":
        return "accelerating_leadership"
    if state == "established":
        return "established_leadership_slowing" if group_acc is not None and group_acc < 0 else "established_leadership"
    return "leadership"


def reasons(j, scope):
    """Short reason codes for one stock: what passed and what failed."""
    s = scope
    out = []
    checks = (("eligible", s["eligible"]), ("data_coverage", s["valid"]), ("sector_not_weakening", s["sector_ok"]),
              ("participation", s["p_ok"]), ("entry_quality_and_risk", s["entry_risk"]), ("setup", s["setup_ok"]),
              ("group_emerging", s["g_em"]), ("group_leading", s["g_ld"]),
              ("stock_emerging", s["s_em"]), ("stock_leading", s["s_ld"]))
    for name, mask in checks:
        out.append(name if mask[j] else "not_" + name)
    if s["s_recovery"][j]:
        out.append("recovery_evidence")
    if s["fading"][j]:
        out.append("fading_momentum_drop" if s["drop"][j] else "fading_peer_rs_turned_negative")
    if s["extended"][j]:
        out.append("extended_over_%.1f_atr" % s["ex"]["max_extension_atr"])
    if s["few_peers"][j]:
        out.append("too_few_peers_to_confirm")
    if s["p"].in_ban[s["t"], j]:
        out.append("futures_flag_fno_ban")
    if s["groups"][j][3]:
        if s["groups"][j][0] == "sector":
            out.append("sector_fallback")
        else:
            out.append("group_context_unavailable")
    return out


def build_shortlist(rows, caps, acc, ss, t):
    """Alternate the two ranked pools, starting with emerging; apply caps. Returns (shortlist, capped)."""
    def key_em(r):
        return (-_nz(r["group_emergence"]), -_nz(r["acceleration_pct"]), -_nz(r["entry_quality"]), -_nz(r["momentum"]),
                r["symbol"])

    def key_ld(r):
        return (-_nz(r["momentum"]), -_nz(r["peer_rs20_pct"]), -_nz(r["group_momentum"]), -_nz(r["entry_quality"]),
                r["symbol"])
    pools = {"emerging": sorted([r for r in rows if r["bucket"] == "emerging"], key=key_em),
             "leadership": sorted([r for r in rows if r["bucket"] == "leadership"], key=key_ld)}
    for name, pool in pools.items():
        for rank, r in enumerate(pool, 1):
            r["pool_rank"] = rank
    order = [caps["start_with"], "leadership" if caps["start_with"] == "emerging" else "emerging"]
    taken, capped, per_sec, per_ind = [], [], {}, {}
    idx = {k: 0 for k in order}
    turn = 0
    while len(taken) < caps["max_total"] and any(idx[k] < len(pools[k]) for k in order):
        name = order[turn % 2]
        turn += 1
        while idx[name] < len(pools[name]):
            r = pools[name][idx[name]]
            idx[name] += 1
            if per_sec.get(r["sector"], 0) >= caps["max_per_sector"]:
                r["cap"] = "sector cap %d" % caps["max_per_sector"]
                capped.append(r["symbol"])
                continue
            if per_ind.get(r["industry"], 0) >= caps["max_per_industry"]:
                r["cap"] = "industry cap %d" % caps["max_per_industry"]
                capped.append(r["symbol"])
                continue
            per_sec[r["sector"]] = per_sec.get(r["sector"], 0) + 1
            per_ind[r["industry"]] = per_ind.get(r["industry"], 0) + 1
            r["shortlisted"] = len(taken) + 1
            taken.append(r["symbol"])
            break
    for name in order:  # anything left after the list is full
        for r in pools[name][idx[name]:]:
            if "shortlisted" not in r and "cap" not in r:
                r["cap"] = "maximum %d reached" % caps["max_total"]
                capped.append(r["symbol"])
    return taken, capped


def funnel_counts(tracked, eligible_raw, eligible, valid, sector_ok, g_em, g_ld, s_em, s_ld, p_ok, entry_risk,
                  setup_ok, qualified, rows, shortlist):
    """Sequential stages; each count is the stocks still in after that stage (either path)."""
    path_em, path_ld = valid.copy(), valid.copy()
    stages = [("tracked", tracked), ("eligible", int(eligible.sum())), ("valid", int(valid.sum()))]
    alive = valid & sector_ok
    stages.append(("sector_context", int(alive.sum())))
    path_em, path_ld = alive & g_em, alive & g_ld
    stages.append(("group_context", int((path_em | path_ld).sum())))
    path_em, path_ld = path_em & s_em, path_ld & s_ld
    stages.append(("strength", int((path_em | path_ld).sum())))
    path_em, path_ld = path_em & p_ok, path_ld & p_ok
    stages.append(("participation", int((path_em | path_ld).sum())))
    path_em, path_ld = path_em & entry_risk, path_ld & entry_risk
    stages.append(("entry_risk", int((path_em | path_ld).sum())))
    path_em, path_ld = path_em & setup_ok, path_ld & setup_ok
    final_q = int((path_em | path_ld).sum())
    stages.append(("setup", final_q))
    assert final_q == int(qualified.sum()), "funnel does not reconcile with the classification"
    primary = [r for r in rows if r["bucket"] in ("emerging", "leadership")]
    stages.append(("monitoring", len(primary)))  # qualified stocks that are fading or extended go to those buckets
    stages.append(("caps", sum(1 for r in primary if not r.get("cap") or r["cap"].startswith("maximum"))))
    stages.append(("shortlist", len(shortlist)))
    out, previous = [], None
    for name, n in stages:
        out.append({"stage": name, "label": FUNNEL_LABEL[name], "count": n,
                    "removed": None if previous is None else previous - n})
        previous = n
    return out


def _nz(x):
    return -1e9 if x is None else x


def _num(x, d=1):
    return None if x is None or not np.isfinite(x) else round(float(x), d)


def _pct(x):
    return None if x is None or not np.isfinite(x) else round(100.0 * float(x), 2)
