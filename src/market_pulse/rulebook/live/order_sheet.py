"""The evening order sheet: its payload, the engine version, the 23:59 IST freeze and the daily checklist.

The payload holds the decision group of the live log (date, engine version, tide and regime state, every cap
and the allowed exposure), the orders with their planned shares and value, the ranked list with every label
and the watch list. It is serialised with `hashing.canonical_json` and hashed with SHA-256. A nightly freeze
must happen on the session's own date before 23:59 IST (`hashing.may_freeze`); a replay is stored with kind
"replay" and the time it actually ran, never presented as a live freeze. Rows are written once: freezing the
same session, artifact and engine version twice is refused.
"""
from __future__ import annotations

import datetime as dt
import uuid
from pathlib import Path

from .. import hashing
from . import costs, exposure, lanes, leadership, portfolio, resilience, sizing, tide

LIVE_INPUTS = ("entry.next_open",)

ENGINE = "rulebook-v3.0"


def settings() -> dict:
    """Every number the live path uses; its hash is the engine version recorded on day 1 (R3, R10)."""
    return {
        # gate semantics are part of the version (UP-1R9): exact 20 bp comparison, no rounding allowance, and the
        # window-opening boundary counted only under the window's identity
        "leadership": dict(horizon=leadership.HORIZON, rank=leadership.RANK_THRESHOLD,
                           min_daily_scale=leadership.MIN_DAILY_SCALE, scale_comparison="exact"),
        "resilience": dict(window=resilience.WINDOW, min_episodes=resilience.MIN_EPISODES,
                           min_daily_scale=resilience.MIN_DAILY_SCALE, scale_comparison="exact",
                           opening_boundary="same_identity"),
        "tide": dict(index=tide.INDEX, sma=tide.SMA, vol_window=tide.VOL_WINDOW, vol_history=tide.VOL_HISTORY,
                     quantile=tide.VOL_QUANTILE, cap=tide.STRESS_CAP),
        "exposure": dict(crash=[exposure.CRASH_LOSS, exposure.CRASH_SHOCK, exposure.CRASH_MAX,
                                exposure.CRASH_FALLBACK], beta_floor=exposure.BETA_FLOOR,
                         peak_band=exposure.CRASH_PEAK_BAND, vol=[exposure.VOL_TARGET, exposure.CORRELATION,
                                                                  exposure.VOL_WINDOW],
                         ladder=[list(x) for x in exposure.LADDER], fail=exposure.FAIL_LINE,
                         step_up=exposure.STEP_UP_SESSIONS),
        "sizing": dict(risk=sizing.RISK_BUDGET, floor=sizing.LOSS_FLOOR, costs=sizing.COST_ALLOWANCE,
                       gaps=sizing.GAP_WINDOW, q=sizing.GAP_QUANTILE, single=sizing.SINGLE_CAP,
                       liquidity=sizing.LIQUIDITY_SHARE, minimum=[sizing.MIN_AMOUNT, sizing.MIN_SHARE_OF_START],
                       min_gap_observations=sizing.MIN_GAP_OBSERVATIONS, gap_input=sizing.GAP_INPUT),
        "portfolio": dict(sleeves=portfolio.SLEEVES, per_sleeve=portfolio.PER_SLEEVE, keep_top=portfolio.KEEP_TOP,
                          max_hold=portfolio.MAX_HOLD, wait=portfolio.WAIT_AFTER_LIMIT,
                          disaster=portfolio.DISASTER, sector=portfolio.SECTOR_CAP,
                          industry=portfolio.PER_INDUSTRY, bank=portfolio.BANK_TARGET),
        "costs": dict(stt=costs.STT, stamp=costs.STAMP_BUY, dp=costs.DP_PER_SELL, slippage=costs.SLIPPAGE,
                      gst=costs.GST),
        "lanes": dict(categories=list(lanes.CATEGORIES)),
    }


def engine_version() -> str:
    return hashing.model_version(ENGINE, settings())


def payload(sheet: portfolio.Sheet, snap: portfolio.Snapshot, *, labels=None, watch=None, sizes=None,
            tide_state=None) -> dict:
    """The frozen record of one evening. `labels`: id -> dict of extra logged fields (H60, quadrant, ED20...)."""
    labels = labels or {}
    return {
        "session": snap.day,
        "engine": engine_version(),
        "decision": {
            "equity": round(sheet.equity, 2), "drawdown": round(sheet.drawdown, 6),
            "stress_state": snap.stress_state, "tide": tide_state or {},
            "caps": {k: {"cap": round(v[0], 6), "why": v[1]} for k, v in sheet.allowed.caps.items()},
            "allowed_exposure": round(sheet.allowed.exposure, 6), "binding": sheet.allowed.binding,
            "due_sleeve": sheet.due_sleeve, "data_ok": snap.data_ok,
        },
        "orders": [dict(side=o.side, security_id=o.security_id, symbol=o.symbol, shares=o.shares,
                        planned_value=round(o.shares * snap.close.get(o.security_id, 0.0), 2), reason=o.reason,
                        sleeve=o.sleeve, lane=o.lane, fresh=o.fresh, rank=o.rank,
                        **({"limit": round(o.limit, 2), "most_spent": round(o.shares * o.limit * (1 + costs.SLIPPAGE), 2)}
                           if o.side == "buy" and o.limit is not None else {}),
                        **((sizes or {}).get(o.security_id, {}) if o.side == "buy" else {}))
                   for o in sheet.orders],
        "ranked": [dict(rank=c.rank, security_id=c.security_id, symbol=c.symbol, lane=c.lane, fresh=c.fresh,
                        h40_score=round(c.h40_score, 6), episodes=c.episodes,
                        median_traded_value=round(c.median_traded_value, 2), **labels.get(c.security_id, {}))
                   for c in snap.ranked],
        "watch": watch or [],
        "skipped": [dict(security_id=i, reason=r) for i, r in sheet.skipped],
        "notes": list(sheet.notes),
    }


def _ensure_version(con, now):
    version = engine_version()
    if not con.execute("SELECT 1 FROM rb.model_version WHERE model_version = ?", [version]).fetchone():
        s = settings()
        con.execute("INSERT INTO rb.model_version VALUES (?,?,?,?,?)",
                    [version, ENGINE, hashing.canonical_json(s), hashing.sha256_hex(s), now])
    return version


def freeze(con, body: dict, session: dt.date, *, kind="nightly", at: dt.datetime | None = None,
           artifact="order_sheet", folder: Path | None = None) -> dict:
    """Store the payload once in rb.freeze (and optionally as a file). Returns {sha256, run_id, path}."""
    from .. import schema
    schema.apply(con)
    at = at or dt.datetime.now(hashing.IST)
    if kind == "nightly" and not hashing.may_freeze(session, at):
        raise ValueError(f"too late to freeze {session}: the deadline is 23:59 IST on that day")
    if kind not in ("nightly", "replay", "test"):
        raise ValueError(kind)
    version = _ensure_version(con, at)
    if con.execute("SELECT 1 FROM rb.freeze WHERE session_date = ? AND artifact = ? AND model_version = ?",
                   [session, artifact, version]).fetchone():
        raise ValueError(f"{artifact} for {session} is already frozen under {version}")
    text = hashing.canonical_json(body)
    digest = hashing.sha256_hex(body)
    run_id = f"{kind}-{session.isoformat()}-{uuid.uuid4().hex[:8]}"
    con.execute("INSERT INTO rb.run VALUES (?,?,?,?,?,?,?,?,?,?)",
                [run_id, session, version, kind, at, at, "complete", None, digest, None])
    con.execute("INSERT INTO rb.freeze VALUES (?,?,?,?,?,?,?)", [session, artifact, version, run_id, text, digest, at])
    path = None
    if folder is not None:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{session.isoformat()}_{artifact.replace(':', '_')}.json"
        if path.exists():
            raise ValueError(f"{path.name} already exists")
        path.write_text(text, encoding="utf-8")
        (folder / (path.name + ".sha256")).write_text(f"{digest}  {path.name}\n", encoding="utf-8")
    return dict(sha256=digest, run_id=run_id, path=path, model_version=version)


def verify(con, session: dt.date, artifact="order_sheet") -> bool:
    """Recompute the hash of every stored payload for the session and artifact."""
    import json
    rows = con.execute("SELECT payload_json, sha256 FROM rb.freeze WHERE session_date = ? AND artifact = ?",
                       [session, artifact]).fetchall()
    return bool(rows) and all(hashing.sha256_hex(json.loads(p)) == h for p, h in rows)


def checklist(sheet: portfolio.Sheet, snap: portfolio.Snapshot) -> list[str]:
    """The evening checklist of rulebook section 4, filled in from the sheet."""
    a = sheet.allowed
    sells = [o for o in sheet.orders if o.side == "sell"]
    buys = [o for o in sheet.orders if o.side == "buy"]
    return [
        f"Data: {'loaded and qualified' if snap.data_ok else 'data missing: no new buys, exits still run'}",
        f"Mark to market: equity Rs {sheet.equity:,.0f}, {sheet.drawdown:.2%} below peak",
        f"Exits: {len(sells)} ({', '.join(sorted({o.reason for o in sells})) or 'none'})",
        "Caps: " + ", ".join(f"{k} {v[0]:.0%}" for k, v in a.caps.items())
        + f"; allowed {a.exposure:.1%} ({a.binding})",
        f"Funnel: {len(snap.ranked)} candidates in lanes A to C; stress regime {snap.stress_state}",
        f"Due sleeve {sheet.due_sleeve}: {len(buys)} buys, {len(sheet.skipped)} skipped",
        "Freeze the order sheet before 23:59 IST",
    ]
