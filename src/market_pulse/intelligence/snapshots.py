"""L7 snapshots: every published reading is one immutable generation (20.2, 27).

A snapshot holds the market, every macro sector, sector, industry and stock of one calculation, with raw
values, scores, percentiles, states, reason codes and each score's component contributions. It is written
in one transaction together with its signal changes and the `current_snapshot` pointer, so every view reads
one generation. A failed calculation publishes nothing: the previous snapshot stays current.

- Daily snapshot of session D: decided at the next open (availability.py), uses D's end-of-day reports.
  The first daily snapshot of D is what was known then; a later one with different inputs is a correction
  (summary.correction_of) and both stay. Snapshots built later from stored data are flagged `replayed`.
- Intraday snapshot during D: completed sessions before D plus the provisional row (`provisional`).
  Stocks keep their scores in columns only; groups keep full payloads. After D's daily snapshot exists,
  intraday generations of D are thinned to one per `retain_every_slots` slots (retention, config intraday).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math

import numpy as np

from market_pulse.admission import ADMISSION
from market_pulse.taxonomy import UNMAPPED

from . import availability, modules, normalisation as nz, opportunities, rotation
from .features import REGISTRY, percentile_rank
from .scoring import STOCK_SCORED
from .settings import model, version

PRICE_OI = {1.0: "price_up_oi_up", -1.0: "price_down_oi_up", 0.5: "price_up_oi_down", -0.5: "price_down_oi_down", 0.0: "neutral"}
DELIVERY = {0.0: "normal", 1.0: "abnormal_outperforming", 2.0: "abnormal_underperforming", 3.0: "abnormal_flat"}


def num(x, digits=4):
    if x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    if math.isnan(x) or math.isinf(x):
        return None
    return round(x, digits)


def clean(value):
    """JSON-safe copy: NaN and infinity become null (a missing value is never shown as a number)."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, np.generic):
        return clean(value.item())
    return value


def pct(x, digits=2):
    x = num(x, 8)
    return None if x is None else round(100 * x, digits)


def _reference_identity(timeline, t):
    """Only observations selected through the requested row."""
    return [
        {
            "decision": timeline.decisions[k].isoformat(),
            "provenance": timeline.provenance[k],
            "observed_at": (
                obs.observed_at.isoformat() if obs else None
            ),
            "sha256": obs.content_sha256 if obs else None
        }
        for k, obs in enumerate(timeline.observations[:t + 1])
    ]



def _temporal_fingerprint(result, t, timeline):
    from .panel import ARRAYS

    p = result.inputs.panel

    cols = np.flatnonzero(
        timeline.included[:t + 1].any(axis=0)
    )

    symbols = [p.symbols[j] for j in cols]
    symbol_set = set(symbols)

    h = hashlib.sha256()

    def add_json(value):
        payload = json.dumps(
            value, sort_keys=True,
            separators=(",",":"), ensure_ascii=False
        ).encode("utf-8")

        h.update(len(payload).to_bytes(8,"big"))
        h.update(payload)

    def add_array(name, value):
        array = np.ascontiguousarray(value)

        add_json([
            name,list(array.shape),array.dtype.str
        ])

        h.update(array.tobytes())

    add_json({
        "format": "temporal-reference-v2",
        "model_version": result.model_version,
        "sessions": [
            day.isoformat()
            for day in p.sessions[:t + 1]
        ],
        "symbols": symbols,
        "reference": _reference_identity(timeline,t),
        "adjustments": sorted(
            (s,d.isoformat())
            for s,d in result.inputs.adjustments
            if s in symbol_set and d <= p.sessions[t]
        )
    })

    add_array(
        "membership",
        timeline.membership[:t + 1,cols]
    )

    for name in sorted(
        set(ARRAYS) | {"ret","fno","in_ban"}
    ):
        add_array(
            name,
            getattr(p,name)[:t + 1,cols]
        )

    add_array("expiry",p.expiry[:t + 1])

    for name,series in sorted(p.index_close.items()):
        add_array("index:"+name,series[:t + 1])

    return h.hexdigest()[:24]


def fingerprint(result, t):
    """Hash of every input of row t (all rows <= t of the panel, classification, adjustments, model)."""
    timeline = getattr(result.inputs, "reference_timeline", None)

    if timeline is not None:
        return _temporal_fingerprint(result,t,timeline)

    p = result.inputs.panel
    h = hashlib.sha256()
    h.update(version().encode())
    h.update(repr([d.isoformat() for d in p.sessions[: t + 1]]).encode())
    h.update(repr(list(p.symbols)).encode())
    for name in ("open", "high", "low", "close", "prev_close", "volume", "turnover", "delivery_qty", "vwap",
                 "fut_oi", "fut_oi_change"):
        h.update(np.ascontiguousarray(np.round(getattr(p, name)[: t + 1], 6)).tobytes())
    for name, series in sorted(p.index_close.items()):
        h.update(name.encode())
        h.update(np.ascontiguousarray(np.round(series[: t + 1], 6)).tobytes())
    h.update(repr(sorted(
        (s, c.industry_code)
        for s, c in result.inputs.classification.items()
    )).encode())
    h.update(repr(sorted((s, str(d)) for s, d in result.inputs.adjustments)).encode())
    if p.provisional and t == p.T - 1 and p.rvol_time_adjusted is not None:
        h.update(np.ascontiguousarray(np.round(p.rvol_time_adjusted, 6)).tobytes())
    return h.hexdigest()[:24]


@dataclass
class Snapshot:
    clock: str
    session: object
    row: int
    as_of_time: datetime
    decision_time: datetime
    provisional: bool
    replayed: bool
    fingerprint: str
    summary: dict
    entities: list                      # dicts: type, id, parent, columns..., payload
    signals: list = field(default_factory=list)
    snapshot_id: int | None = None


def _explain(parts, weights, index):
    return {k: num(v, 2) for k, v in nz.contributions(parts, weights, index).items()}


def _features_payload(result, t, j, pct_rows):
    v = result.feats.values
    s = result.stock
    out = {}
    for fid, spec in REGISTRY.items():
        raw = v[fid][t, j]
        item = {"raw": num(raw, 6)}
        if fid in STOCK_SCORED:
            item["score"] = num(s[fid][t, j], 1)
        if fid in pct_rows:
            item["pct"] = num(pct_rows[fid][j], 1)
        out[fid] = item
    return out


def build(result, t, *, clock, replayed=False, fpi=None, full_stocks=True, settings=None):
    """The snapshot of row t of a compute.Result."""
    settings = settings or model()
    inp = result.inputs
    p = inp.panel
    session = p.sessions[t]
    provisional = p.provisional and t == p.T - 1
    if clock == "daily":
        as_of = availability.at(session, availability.time(15, 30))
        decision = availability.daily_decision_time(session)
    else:
        as_of = p.as_of_time
        decision = p.as_of_time
    w = settings["weights"]
    timeline = getattr(inp, "reference_timeline", None)

    cls = (
        timeline.classifications[t]
        if timeline is not None
        else inp.classification
    )

    tracked = (
        timeline.included[t]
        if timeline is not None
        else np.ones(p.N, dtype=bool)
    )

    memberships = {}

    if timeline is not None:
        for level in ("macro", "sector", "industry"):
            ev = result.evidence[level]
            assigned = {}
            for g, gid in enumerate(ev.ids):
                for j in np.flatnonzero(ev.matrix_at(t)[g]):
                    if j in assigned:
                        raise ValueError("Ambiguous historical group")
                    assigned[j] = (g, gid, ev.names[g])
            memberships[level] = assigned

    def stock_group(level, j):
        return memberships[level].get(j, (None, None, None))

    def group_parent(ev, gid):
        if timeline is not None and ev.level == "macro":
            return result.evidence["market"].ids[0]
        return ev.parent_at(t).get(gid)
    entities, ev_rows = [], {}
    ss, feats = result.stock, result.feats
    # ---- groups -----------------------------------------------------------------------------------
    child_of = {"market": "macro", "macro": "sector", "sector": "industry", "industry": None}
    rs20_by_sector = {}
    for level in ("market", "macro", "sector", "industry"):
        ADMISSION.pause()  # pause points (engine only): a user's request goes first
        ev, sc = result.evidence[level], result.group[level]
        confirmed, candidate, since = result.states[level]
        vals = ev.values
        usable = ~sc["thin"] & ~np.isnan(vals["intensity"])
        mig, _ = modules.migration(ev, usable, t)
        div = modules.divergence(ev, t)
        child = result.evidence.get(child_of[level]) if child_of[level] else None
        prop = modules.propagation(ev, feats, result.eligible, t, child if level == "sector" else None)
        cache = result.__dict__.setdefault("_resilience", {})
        if level not in cache:
            cache[level] = modules.resilience(ev, result.bench)
        res_raw, res_adj, gbeta = cache[level]
        tops = _top_at(ev, feats, result.eligible, t, p.symbols)
        for g, gid in enumerate(ev.ids):
            if (
                timeline is not None
                and level != "market"
                and not ev.matrix_at(t)[g].any()
            ):
                continue

            if g and g % 10 == 0:
                ADMISSION.pause()
            def gv(name, digits=4):
                return num(vals[name][t, g], digits)
            parts_m = {k: x[:, g] for k, x in sc["_parts"]["momentum"].items()}
            parts_e = {k: x[:, g] for k, x in sc["_parts"]["emergence"].items()}
            parts_p = {k: x[:, g] for k, x in sc["_parts"]["participation"].items()}
            prev_state = None
            for k in range(t - 1, -1, -1):
                if confirmed[k][g] != confirmed[t][g]:
                    prev_state = confirmed[k][g]
                    break
            if timeline is None:
                children = [
                    cid for cid, par in (
                        child.parent_at(t).items() if child else []
                    ) if par == gid
                ]
            else:
                children = [
                    cid for k, cid in enumerate(child.ids)
                    if child.matrix_at(t)[k].any()
                    and group_parent(child, cid) == gid
                ] if child else []
            payload = {
                "id": gid, "name": ev.names[g], "level": level, "parent_id": group_parent(ev, gid), "children": children,
                "thin": bool(sc["thin"][t, g]),
                "scores": {"momentum": num(sc["momentum"][t, g], 1), "emergence": num(sc["emergence"][t, g], 1),
                           "participation": num(sc["participation"][t, g], 1),
                           "data_coverage": num(sc["data_coverage"][t, g], 1)},
                "coverage": {"momentum": num(sc["momentum_coverage"][t, g], 3),
                             "emergence": num(sc["emergence_coverage"][t, g], 3),
                             "participation": num(sc["participation_coverage"][t, g], 3),
                             "constituents": gv("coverage", 3)},
                "components": {"momentum": {k: num(x[t], 1) for k, x in parts_m.items()},
                               "emergence": {k: num(x[t], 1) for k, x in parts_e.items()},
                               "participation": {k: num(x[t], 1) for k, x in parts_p.items()}},
                "explain": {"momentum": _explain(parts_m, w["group_momentum"], t),
                            "emergence": _explain(parts_e, w["group_emergence"], t),
                            "participation": _explain(parts_p, w["participation"], t)},
                "breadth": {"eligible_members": int(vals["eligible_members"][t, g]),
                            "valid_members": int(vals["valid_members"][t, g]),
                            "outperforming_members": int(vals["outperforming_20"][t, g]),
                            "relative_breadth_pct": pct(vals["breadth_20"][t, g], 1),
                            "five_day_change_pp": gv("breadth_change_5", 1),
                            "breadth_5_pct": pct(vals["breadth_5"][t, g], 1),
                            "acceleration_pct": pct(vals["breadth_acceleration"][t, g], 1),
                            "absolute_pct": pct(vals["breadth_absolute"][t, g], 1),
                            "breakout_pct": pct(vals["breadth_breakout"][t, g], 1),
                            "participation_pct": pct(vals["breadth_participation"][t, g], 1)},
                "relative": {"rs_5_pct": pct(vals["rs_5"][t, g]), "rs_20_pct": pct(vals["rs_20"][t, g]),
                             "rs_60_pct": pct(vals["rs_60"][t, g]), "acceleration_pct": pct(vals["acceleration"][t, g]),
                             "abs_5_pct": pct(vals["abs_5"][t, g]), "abs_20_pct": pct(vals["abs_20"][t, g]),
                             "liquidity_weighted_rs_20_pct": pct(vals["lw_rs_20"][t, g]),
                             "persistence_pct": pct(vals["persistence_20"][t, g], 1),
                             "median_member_rs_20_pct": pct(vals["median_rs_20"][t, g]),
                             "index_level": gv("index_level", 2)},
                "concentration": {"n_eff": gv("n_eff", 2), "diversity_pct": pct(vals["diversity"][t, g], 1),
                                  "top_contributors": tops[g]},
                "intensity": {"equal_stock": gv("intensity", 1)},
                "activity": {"turnover_share_pct": pct(vals["turnover_share"][t, g], 3),
                             "turnover_migration": gv("turnover_migration", 4),
                             "oi_change_5_pct": pct(vals["oi_change_5"][t, g]),
                             "price_up_oi_up_share_pct": pct(vals["price_up_oi_up_share"][t, g], 1),
                             "price_down_oi_up_share_pct": pct(vals["price_down_oi_up_share"][t, g], 1),
                             "turnover_rs_cr": num(vals["total_turnover"][t, g] / 1e7, 1),
                             "delivered_value_rs_cr_estimate": num(vals["delivered_value"][t, g] / 1e7, 1),
                             "futures_oi_notional_rs_cr": num(vals["oi_notional"][t, g] / 1e7, 1)},
                "sufficient_stats": {f: {"n": int(st["n"][t, g]), "sum": num(st["sum"][t, g], 6),
                                         "sumsq": num(st["sumsq"][t, g], 8)} for f, st in ev.stats.items()},
                "state": {"confirmed": confirmed[t][g], "candidate": candidate[t][g],
                          "since": p.sessions[since[t][g]].isoformat() if since[t][g] is not None else None,
                          "previous": prev_state, "provisional_candidate": provisional},
                "reason_codes": rotation.reason_codes(sc, ev, g, t),
                "divergence": div[g], "propagation": prop[g], "migration": mig[g],
                "resilience": {"down_day_relative_pct": pct(res_raw[t, g], 3),
                               "down_day_beta_adjusted_pct": pct(res_adj[t, g], 3),
                               "beta": num(gbeta[t, g], 2)},
            }
            if level == "sector":
                payload["intensity"]["equal_industry"] = gv("intensity_equal_industry", 1)
                rs20_by_sector[ev.names[g]] = num(vals["rs_20"][t, g], 6)
            entities.append({"type": level, "id": gid, "parent": group_parent(ev, gid),
                             "momentum": payload["scores"]["momentum"], "emergence": payload["scores"]["emergence"],
                             "participation": payload["scores"]["participation"], "entry_quality": None,
                             "risk": None, "data_coverage": payload["scores"]["data_coverage"], "opportunity": None,
                             "state": confirmed[t][g], "payload": payload})
            ev_rows[gid] = payload
    # institutional overlay (sector level, context only)
    fpi_view = fpi(rs20_by_sector) if fpi else {"status": "unavailable", "sectors": {}}
    for e in entities:
        if e["type"] == "sector" and e["payload"]["name"] in fpi_view.get("sectors", {}):
            e["payload"]["institutional"] = fpi_view["sectors"][e["payload"]["name"]]
    # market regime on the market entity
    market = next(e for e in entities if e["type"] == "market")
    market["payload"]["regime"] = modules.regime(p, result.bench, feats, result.evidence["market"],
                                                 result.evidence["sector"], result.eligible, t)
    # ---- stocks -----------------------------------------------------------------------------------
    ind_ev, sec_ev = result.evidence["industry"], result.evidence["sector"]
    ind_sc, sec_sc = result.group["industry"], result.group["sector"]
    ctx_m = np.full(p.N, np.nan)
    ctx_e = np.full(p.N, np.nan)
    ctx_from = []
    for j, symbol in enumerate(p.symbols):
        if timeline is None:
            c = cls[symbol]
            gi = ind_ev.ids.index(_gid("industry", c.industry))
            gs = sec_ev.ids.index(_gid("sector", c.sector))
        else:
            gi = stock_group("industry", j)[0]
            gs = stock_group("sector", j)[0]

        if gi is not None and not np.isnan(ind_sc["momentum"][t, gi]):
            ctx_m[j], ctx_e[j] = ind_sc["momentum"][t, gi], ind_sc["emergence"][t, gi]
            ctx_from.append("industry")
        elif gs is not None:
            ctx_m[j], ctx_e[j] = sec_sc["momentum"][t, gs], sec_sc["emergence"][t, gs]
            ctx_from.append("sector")
        else:
            ctx_from.append(None)
    ranked = opportunities.rank(p, result.eligible, result.valid, feats, ss, ctx_m, ctx_e, t, settings)
    pct_rows = {}
    if full_stocks:
        for fid in ("rs_market_5", "rs_market_20", "rs_market_60", "rs_peer_20", "acceleration", "rvol",
                    "directional_volume_10", "oi_change_5", "delivery_surprise", "volatility_20", "beta"):
            pct_rows[fid] = percentile_rank(feats.values[fid][t:t + 1], result.eligible[t:t + 1])[0]
    parts = ss["_parts"]
    from .universe import REASONS
    reasons = REASONS
    for j, symbol in enumerate(p.symbols):
        if j % 20 == 0:
            ADMISSION.pause()
        if not tracked[j]:
            continue

        c = cls.get(symbol)

        if timeline is None:
            sector_id = _gid("sector", c.sector)
            industry_id = _gid("industry", c.industry)
            macro_id = _gid("macro", c.macro_sector)
            sector_name = c.sector
            industry_name = c.industry
        else:
            _, sector_id, sector_name = stock_group("sector", j)
            _, industry_id, industry_name = stock_group("industry", j)
            _, macro_id, _ = stock_group("macro", j)

        opp = ranked[j]
        columns = {"momentum": num(ss["momentum"][t, j], 1), "participation": num(ss["participation"][t, j], 1),
                   "entry_quality": num(ss["entry_quality"][t, j], 1), "risk": num(ss["risk"][t, j], 1),
                   "data_coverage": num(ss["data_coverage"][t, j], 1), "opportunity": num(opp["opportunity"], 1)}
        payload = {"id": symbol, "name": c.company if c else symbol, "scores": columns}
        if full_stocks:
            q = feats.quadrant[t, j]
            dc = feats.delivery_class[t, j]
            payload.update({
                "sector_id": sector_id, "industry_id": industry_id,
                "macro_id": macro_id, "sector": sector_name, "industry": industry_name,
                "basic_industry": c.basic_industry if c and industry_id else None,
                "eligible": bool(result.eligible[t, j]), "eligibility": reasons[int(result.reason[t, j])],
                "fno": bool(p.fno[t, j]), "in_ban": bool(p.in_ban[t, j]),
                "price": num(p.close[t, j], 2), "return_1d_pct": pct(p.ret[t, j]),
                "coverage": {k: num(ss[f"{k}_coverage"][t, j], 3) for k in ("momentum", "participation", "entry", "risk")},
                "components": {k: {n: num(x[t, j], 1) for n, x in d.items()} for k, d in parts.items()},
                "explain": {"momentum": _explain({n: x[:, j] for n, x in parts["momentum"].items()}, w["stock_momentum"], t),
                            "participation": _explain({n: x[:, j] for n, x in parts["participation"].items()}, w["participation"], t),
                            "entry_quality": _explain({n: x[:, j] for n, x in parts["entry_quality"].items()}, w["entry_quality"], t),
                            "risk": _explain({n: x[:, j] for n, x in parts["risk"].items()}, w["risk"], t)},
                "features": _features_payload(result, t, j, pct_rows),
                "peer_benchmark": ("industry", "sector", "market", None)[int(result.bench.peer_level[t, j])]
                if result.bench.peer_level[t, j] >= 0 else None,
                "price_oi_today": None if np.isnan(q) else PRICE_OI.get(float(q)),
                "delivery": None if np.isnan(dc) else DELIVERY.get(float(dc)),
                "lagged_features": sorted(feats.lagged) if provisional else [],
                "context": {"from": ctx_from[j], "momentum": num(ctx_m[j], 1), "emergence": num(ctx_e[j], 1)},
                "setups": opp["setups"], "gate": opp["gate"], "levels": opp["levels"],
                "opportunity_components": opp["components"],
            })
        entities.append({"type": "stock", "id": symbol, "parent": industry_id, **columns,
                         "emergence": None, "state": None, "payload": payload})
    # ---- summary ---------------------------------------------------------------------------------
    cov = result.coverage[t]
    methods = {}
    for fid, cals in result.stock_cals.items():
        cal = cals.get(t)
        if cal is not None:
            methods.setdefault(cal.method, []).append(fid)
    issues_today = [i for i in result.issues if i[0] == session]
    by_check = {}
    for i in issues_today:
        by_check[f"{i[3]} ({i[4]})"] = by_check.get(f"{i[3]} ({i[4]})", 0) + 1
    fp = fingerprint(result, t)

    classification_summary = {
        "source": "config/stock_reference.csv + nse_industries.csv + nse_macro_sectors.csv",
        "assumed_for": len(inp.assumed)
    }

    thematic_eligible = result.eligible
    thematic_sectors = []

    if timeline is None:
        thematic_sectors = [cls[s].sector for s in p.symbols]
    else:
        obs = timeline.observations[t]

        classification_summary = {
            "source": "immutable reference observations",
            "provenance": timeline.provenance[t],
            "reference_cutoff": timeline.decisions[t].isoformat(),
            "observed_at": obs.observed_at.isoformat() if obs else None,
            "reference_sha256": obs.content_sha256 if obs else None,
            "assumed_for": int(tracked.sum()) if timeline.provenance[t] == "assumed" else 0,
            "unknown_membership": int((timeline.membership[t] == -1).sum()),
            "missing_sector": int(tracked.sum()) - len(memberships["sector"]),
            "historical_provenance": {
                status: timeline.provenance[:t + 1].count(status)
                for status in ("verified", "assumed", "unknown")
            }
        }

        thematic_sectors = [
            stock_group("sector", j)[2] or UNMAPPED
            for j in range(p.N)
        ]

        thematic_eligible = result.eligible.copy()
        thematic_eligible[t] &= np.array([
            j in memberships["sector"] for j in range(p.N)
        ], dtype=bool)

    summary = {
        "model_version": result.model_version, "clock": clock, "session": session.isoformat(),
        "as_of_time": as_of.isoformat(), "decision_time": decision.isoformat(), "provisional": provisional,
        "replayed": replayed, "input_fingerprint": fp, "build": _build(),
        "sessions_in_history": t + 1,
        "data": {"coverage": {k: (num(v, 4) if not isinstance(v, (bool, type(None))) and k != "session" else v)
                              for k, v in cov.items() if k != "session"},
                 "issues": by_check, "eligible_stocks": int(result.eligible[t].sum()),
                 "tracked_stocks": int(tracked.sum()), "intraday": inp.intraday_coverage if provisional else None,
                 "notes": list(p.notes) + list(result.bench.notes)},
        "calibration": {m: len(f) for m, f in methods.items()},
        "calibration_features": {m: sorted(f) for m, f in methods.items() if m != "history"},
        "classification": classification_summary,
        "availability_rules": availability.RULES,
        "unavailable": {"capitalisation_weighted_index": "no point-in-time market capitalisation in this app",
                        "earnings_calendar": "event risk uses F&O ban, expiry and opening gaps only",
                        "structural_60_session": None if not np.isnan(result.feats.values["rs_market_60"][t]).all()
                        else "needs 61 sessions of eligible returns"},
        "institutional": {k: v for k, v in fpi_view.items() if k != "sectors"},
        "thematic": modules.thematic(
            feats, result.bench, thematic_eligible,
            thematic_sectors, p.symbols, t
        ) if full_stocks else None,
        "preliminary_signals": result.preliminary if provisional else [],
        "timings_ms": result.timings,
    }
    for e in entities:
        e["payload"] = clean(e["payload"])
    return Snapshot(clock, session, t, as_of, decision, provisional, replayed, fp, clean(summary), entities)


def _gid(level, name):
    from .benchmarks import slug
    return f"{level}:{slug(name)}"


def _top_at(ev, feats, eligible, t, symbols):
    rs = feats.values["rs_market_20"][t]
    valid = eligible[t] & ~np.isnan(rs)
    n = ev.values["valid_members"][t]
    from .aggregation import top_contributors
    if len(symbols) != rs.size:
        raise ValueError("Contributor symbol axis mismatch")
    out = []
    for items in top_contributors(ev.matrix_at(t), rs, valid, n):
        out.append([{"symbol": symbols[j], "contribution_pct": pct(c, 3)} for j, c in items])
    return out


def _build():
    try:
        from market_pulse import perf
        return perf.BUILD
    except Exception:  # tests without the server
        return None


def attach_selection(snap: Snapshot, sel):
    """Record the candidate selection (selection.evaluate at the snapshot's row) with the snapshot: the summary
    keeps the shortlist, counts, funnel and versions; each stock row keeps its bucket and label."""
    by = {r["symbol"]: r for r in sel["rows"]}
    snap.summary["selection"] = {"versions": sel["versions"], "shortlist": sel["shortlist"], "capped": sel["capped"],
                                 "counts": sel["counts"], "funnel": [{k: f[k] for k in ("stage", "count")}
                                                                     for f in sel["funnel"]]}
    for e in snap.entities:
        r = by.get(e["id"]) if e["type"] == "stock" else None
        if r is not None:
            e["payload"]["rotation"] = {"bucket": r["bucket"], "label": r["label"], "shortlisted": r.get("shortlisted")}
    return snap


def slim(snap: Snapshot) -> Snapshot:
    """A copy whose stock rows keep only their scores (the score columns stay): intraday generations and
    earlier sessions written in a catch-up. Group rows and the summary are kept whole."""
    summary = {**snap.summary, "stock_detail": "scores"}
    keep = ("scores", "rotation")
    entities = [{**e, "payload": {k: e["payload"][k] for k in keep if k in e["payload"]}} if e["type"] == "stock"
                else e for e in snap.entities]
    return Snapshot(**{**snap.__dict__, "summary": summary, "entities": entities})


# ---- persistence --------------------------------------------------------------------------------------

def publish(conn, snap: Snapshot, signal_rows=(), *, make_current=True):
    """Insert the snapshot, its entities and signal changes, and move the pointer: one transaction."""
    now = datetime.now(timezone.utc)
    conn.execute("BEGIN TRANSACTION")
    try:
        sid = conn.execute("SELECT nextval('intel.snapshot_seq')").fetchone()[0]
        if snap.clock == "daily":
            earlier = conn.execute("""SELECT snapshot_id FROM intel.snapshot WHERE clock='daily' AND as_of_session=?
                                      ORDER BY snapshot_id DESC LIMIT 1""", [snap.session]).fetchone()
            if earlier:
                snap.summary["correction_of"] = earlier[0]
        conn.execute("INSERT INTO intel.snapshot VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     [sid, snap.clock, snap.session, snap.as_of_time, snap.decision_time,
                      snap.summary["model_version"], snap.fingerprint, snap.provisional, snap.replayed, now,
                      (snap.summary.get("timings_ms") or {}).get("total"), json.dumps(snap.summary, default=str)])
        cols = list(zip(*[(e["type"], e["id"], e["parent"], e.get("momentum"), e.get("emergence"),
                           e.get("participation"), e.get("entry_quality"), e.get("risk"), e.get("data_coverage"),
                           e.get("opportunity"), e.get("state"),
                           json.dumps(e["payload"], default=str, allow_nan=False)) for e in snap.entities]))
        conn.execute("""INSERT INTO intel.snapshot_entity
            SELECT ?, unnest(?::VARCHAR[]), unnest(?::VARCHAR[]), unnest(?::VARCHAR[]), unnest(?::DOUBLE[]),
                   unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::DOUBLE[]),
                   unnest(?::DOUBLE[]), unnest(?::DOUBLE[]), unnest(?::VARCHAR[]), unnest(?::VARCHAR[])""",
                     [sid, *[list(c) for c in cols]])
        for row in signal_rows:
            _write_signal(conn, sid, *row)
        if make_current:
            conn.execute("INSERT OR REPLACE INTO intel.current_snapshot VALUES (?,?,?)", [snap.clock, sid, now])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    snap.snapshot_id = sid
    return sid


def signal_rows(result, sessions_known):
    """(level, Signal, sessions) for every signal episode, to be journalled with the snapshot."""
    out = []
    for level, items in result.signals.items():
        for s in items:
            out.append((level, s, sessions_known))
    return out


def _write_signal(conn, sid, level, s, sessions):
    """Upsert one episode (keyed by group and opening session) and add its new events."""
    opened = sessions[s.opened]
    row = conn.execute("SELECT signal_id, status FROM intel.signal WHERE entity_type=? AND entity_id=? AND opened_session=?",
                       [level, s.group_id, opened]).fetchone()
    day = lambda k: sessions[k] if k is not None else None
    payload = json.dumps({"evidence": s.evidence, "events": [(sessions[k].isoformat(), st, r) for k, st, r in s.events]})
    if row is None:
        signal_id = conn.execute("SELECT nextval('intel.signal_seq')").fetchone()[0]
        conn.execute("INSERT INTO intel.signal VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     [signal_id, level, s.group_id, s.status, sid, opened, day(s.confirmed), day(s.closed), sid,
                      s.reason, payload])
        previous = None
    else:
        signal_id, previous = row
        if previous == s.status:
            return
        conn.execute("""UPDATE intel.signal SET status=?, confirmed_session=?, closed_session=?, updated_snapshot=?,
                        reason=?, payload=? WHERE signal_id=?""",
                     [s.status, day(s.confirmed), day(s.closed), sid, s.reason, payload, signal_id])
    conn.execute("INSERT OR REPLACE INTO intel.signal_event VALUES (?,?,?,?)",
                 [signal_id, sid, s.status, s.reason or (s.events[-1][2] if s.events else "")])


def prune_intraday(conn, session, keep_every):
    """Keep one intraday generation per `keep_every` slots of a finished session (and the last one)."""
    rows = conn.execute("""SELECT snapshot_id, as_of_time FROM intel.snapshot
                           WHERE clock='intraday' AND as_of_session=? ORDER BY as_of_time""", [session]).fetchall()
    if len(rows) <= 1:
        return 0
    keep, seen = set(), set()
    for sid, at in rows:
        local = at.astimezone(availability.IST)
        slot = ((local.hour * 60 + local.minute) - (9 * 60 + 15)) // 15
        bucket = slot // keep_every
        if bucket not in seen:
            seen.add(bucket)
            keep.add(sid)
    keep.add(rows[-1][0])
    current = conn.execute("SELECT snapshot_id FROM intel.current_snapshot WHERE clock='intraday'").fetchone()
    if current:
        keep.add(current[0])
    drop = [sid for sid, _ in rows if sid not in keep]
    if drop:
        conn.execute("DELETE FROM intel.snapshot_entity WHERE snapshot_id IN (SELECT unnest(?::BIGINT[]))", [drop])
        conn.execute("UPDATE intel.snapshot SET summary_json = json_merge_patch(summary_json, '{\"thinned\": true}') "
                     "WHERE snapshot_id IN (SELECT unnest(?::BIGINT[]))", [drop])
    return len(drop)
