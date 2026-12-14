"""L8 API: every /api/rotation reply is read from the published generation in memory.

The engine thread builds a `Bundle` when it publishes a snapshot: the list views are serialised once, and
entity replies are serialised on first request and kept with the bundle. No reply opens the database or
recalculates a score, so a request costs a dictionary lookup (target: <= 20 ms p95, measured by perf.py).

Both clocks are kept: `?clock=daily` (completed sessions; the swing view) and `?clock=intraday` (provisional,
today). Default `auto`: today's intraday reading while one exists for the current session, else daily.
"""
from __future__ import annotations

from datetime import date as Date
import json
from threading import Condition, Lock

import numpy as np

from market_pulse.admission import ADMISSION

from .settings import model, version
from .snapshots import num, pct

GROUP_LEVELS = ("market", "macro", "sector", "industry")


def dumps(payload):
    return json.dumps(payload, default=str, allow_nan=False, separators=(",", ":")).encode()


class Bundle:
    """One published generation: snapshot + the Result it came from (for history and constituents)."""
    def __init__(self, snap, result, journal=None, research=None, extras=None):
        self.snap = snap
        self.result = result
        # Rotation workspace extras (engine.py): {"live": LiveList view, "events": {session: [candidate events]},
        # "lists": {session: recorded live list}, "impulse": {...}}
        self.extras = extras or {}
        self.selected = {}
        self.by_id = {e["id"]: e for e in snap.entities}
        self.journal = journal or []
        self.research = research
        self.lock = Lock()
        self.cache = {}
        self.meta = {"snapshot_id": snap.snapshot_id, "clock": snap.clock, "session": snap.session.isoformat(),
                     "as_of": snap.as_of_time.isoformat(), "decision_time": snap.decision_time.isoformat(),
                     "provisional": snap.provisional, "replayed": snap.replayed,
                     "model_version": snap.summary["model_version"]}

    def cached(self, key):
        with self.lock:
            return self.cache.get(key)

    def get(self, key, build):
        with self.lock:
            hit = self.cache.get(key)
        if hit is not None:
            return hit
        body = dumps({"meta": self.meta, **build()})
        with self.lock:
            self.cache[key] = body
        return body

    # ---- Rotation workspace (board.py): any session row of this generation ---------------------------
    def row_of(self, day):
        """Row index for a session date (None: the generation's own row). A date without a session (a holiday,
        a weekend, or after the newest session) resolves to the newest session on or before it; a date before
        the panel raises KeyError."""
        if day is None:
            return self.snap.row
        sessions = self.result.inputs.panel.sessions
        last = self.snap.row
        if day >= sessions[last]:  # a date after the newest session: the newest reading available then
            return last
        k = int(np.searchsorted(np.array(sessions[:last + 1], dtype="datetime64[D]"), np.datetime64(day), "right")) - 1
        if k < 1:
            raise KeyError(f"{day} is before the first session kept in memory ({sessions[1]})")
        return k

    def selection_at(self, t):
        from . import selection
        with self.lock:
            hit = self.selected.get(t)
        if hit is None:
            hit = selection.evaluate(self.result, t)
            with self.lock:
                self.selected[t] = hit
        return hit

    def _extras_at(self, t):
        day = self.result.inputs.panel.sessions[t].isoformat()
        x = self.extras
        live_now = x.get("live") if t == self.snap.row and self.snap.clock == "intraday" else None
        snap = (x.get("snapshots") or {}).get(day)
        if t == self.snap.row:
            snap = {"snapshot_id": self.snap.snapshot_id, "replayed": bool(self.snap.replayed),
                    "corrected": bool(self.snap.summary.get("correction_of")), "clock": self.snap.clock,
                    "provisional": bool(self.snap.provisional)}
        return {"live": live_now or (x.get("lists") or {}).get(day),
                "journal": (x.get("events") or {}).get(day, []),
                "snapshot": snap, "recorded": (x.get("recorded") or {}).get(day),
                "impulse": x.get("impulse") if t == self.snap.row else None}

    def board(self, name, t, *args):
        """Serialised board reply for row t (cached with the generation; the engine warms recent rows)."""
        session = self.result.inputs.panel.sessions[t].isoformat()
        return self.get((name, t, *args), lambda: {"session": session, **getattr(self, name)(*args, t)})

    def workspace(self, t):
        from . import board
        return {"workspace": board.workspace(self.result, t, self._extras_at(t), selected=self.selection_at(t),
                                             selected_pre=self.selection_at(t - 1) if t >= 1 else None)}

    def stock_intel(self, symbol, t):
        from . import board
        live = self._extras_at(t)["live"] or {}
        member = next((m for m in live.get("live", []) if m["symbol"] == symbol), None)
        imp = self._extras_at(t)["impulse"] or {}
        return {"stock": board.stock(self.result, t, symbol, {"live_member": member,
                                                               "impulse": (imp.get("stocks") or {}).get(symbol),
                                                               "impulse_status": {k: imp.get(k) for k in ("status", "detail", "slot", "history_sessions")} if imp else None},
                                     selected=self.selection_at(t))}

    def group_view(self, gid, t):
        from . import board
        return {"group": board.group(self.result, t, gid, self._extras_at(t))}

    # ---- views -----------------------------------------------------------------------------------
    def groups(self, level):
        return [e for e in self.snap.entities if e["type"] == level]

    def overview(self):
        market = self.groups("market")[0]["payload"]
        sectors = sorted(self.groups("sector"), key=lambda e: -(e["momentum"] or -1))
        return {"regime": market.get("regime"), "market": {k: market[k] for k in ("scores", "breadth", "relative",
                                                                                 "concentration", "activity")},
                "sectors": [_row(e) for e in sectors],
                "emerging": [_row(e) for e in sorted(self.groups("sector") + self.groups("industry"),
                                                     key=lambda e: -(e["emergence"] or -1))[:8]],
                "signals": self.signals(limit=12)["signals"], "health": self.health_brief()}

    def map(self):
        res, t = self.result, self.snap.row
        out = {}
        for level in ("sector", "industry"):
            ev, sc = res.evidence[level], res.group[level]
            confirmed = res.states[level][0]
            items = []
            for g, gid in enumerate(ev.ids):
                trail = []
                for k in range(max(0, t - 7), t + 1):
                    x, y = ev.values["rs_20"][k, g], ev.values["acceleration"][k, g]
                    if not (np.isnan(x) or np.isnan(y)):
                        trail.append([res.inputs.panel.sessions[k].isoformat(), pct(x), pct(y)])
                items.append({"id": gid, "name": ev.names[g], "parent_id": ev.parent_at(t).get(gid),
                              "x_rs_20_pct": pct(ev.values["rs_20"][t, g]),
                              "y_acceleration_pct": pct(ev.values["acceleration"][t, g]),
                              "breadth_pct": pct(ev.values["breadth_20"][t, g], 1),
                              "n_eff": num(ev.values["n_eff"][t, g], 2),
                              "members": int(ev.values["valid_members"][t, g]),
                              "momentum": num(sc["momentum"][t, g], 1), "emergence": num(sc["emergence"][t, g], 1),
                              "state": confirmed[t][g], "thin": bool(sc["thin"][t, g]), "trail": trail})
            out[level] = items
        return {"axes": {"x": "20-session return relative to the universe equal-weight index (%)",
                         "y": "Relative acceleration: last 5 sessions minus the 20-session pace (%)",
                         "size": "Effective number of positive contributors"}, **out}

    def sectors(self):
        return {"sectors": [_row(e) for e in self.groups("sector")],
                "industries": [_row(e) for e in self.groups("industry")],
                "macro": [_row(e) for e in self.groups("macro")]}

    def entity(self, entity_id, kinds):
        e = self.by_id.get(entity_id)
        if e is None or e["type"] not in kinds:
            raise KeyError(entity_id)
        out = {"entity": e["payload"]}
        if e["type"] in ("sector", "macro", "industry"):
            out["children"] = [_row(self.by_id[c]) for c in e["payload"].get("children", []) if c in self.by_id]
            out["constituents"] = self.constituents(entity_id)["constituents"]
        return out

    def constituents(self, entity_id):
        e = self.by_id.get(entity_id)
        if e is None or e["type"] == "stock":
            raise KeyError(entity_id)
        level = e["type"]
        ev = self.result.evidence[level]
        g = ev.ids.index(entity_id)
        t = self.snap.row
        cols = np.flatnonzero(ev.matrix_at(t)[g])
        rs = self.result.feats.values["rs_market_20"][t]
        n = ev.values["valid_members"][t, g]
        rows = []
        for j in cols:
            symbol = self.result.inputs.panel.symbols[j]
            s = self.by_id[symbol]
            valid = bool(self.result.eligible[t, j]) and not np.isnan(rs[j])
            rows.append({**_stock_row(s), "rs_20_pct": pct(rs[j]),
                         "contribution_pct": pct(rs[j] / n, 3) if valid and n else None, "valid": valid})
        rows.sort(key=lambda r: -(r["contribution_pct"] if r["contribution_pct"] is not None else -1e9))
        return {"entity_id": entity_id, "constituents": rows}

    def contributions(self, entity_id):
        e = self.by_id.get(entity_id)
        if e is None:
            raise KeyError(entity_id)
        p = e["payload"]
        return {"entity_id": entity_id, "scores": p.get("scores"), "explain": p.get("explain"),
                "components": p.get("components"),
                "weights": model()["weights"], "note": "Each contribution = weight x (component - 50) / available "
                                                       "weight; contributions add up to score - 50."}

    def explain(self, entity_id):
        e = self.by_id.get(entity_id)
        if e is None:
            raise KeyError(entity_id)
        p = e["payload"]
        lines = []
        if e["type"] != "stock":
            b = p.get("breadth", {})
            if b.get("valid_members"):
                lines.append(f"{b['outperforming_members']} of {b['valid_members']} valid constituents outperform the "
                             f"universe over 20 sessions.")
            if b.get("five_day_change_pp") is not None:
                word = "expanded" if b["five_day_change_pp"] >= 0 else "contracted"
                lines.append(f"Relative breadth {word} by {abs(b['five_day_change_pp']):.0f} points over 5 sessions "
                             f"(same members both days).")
            missing = b.get("eligible_members", 0) - b.get("valid_members", 0)
            if missing > 0:
                lines.append(f"{missing} eligible constituent(s) lack a valid current observation.")
            c = p.get("concentration", {})
            if c.get("n_eff") is not None:
                lines.append(f"Effective positive contributors: {c['n_eff']:.1f}.")
            for flag in p.get("divergence", []):
                from .modules import DIVERGENCE_RULES
                lines.append("Warning: " + DIVERGENCE_RULES.get(flag, flag) + ".")
        else:
            if p.get("gate"):
                lines.append(f"Not ranked as an opportunity: {p['gate']}.")
            if p.get("setups"):
                lines.append("Qualifying setups: " + ", ".join(p["setups"]) + ".")
            if p.get("peer_benchmark"):
                lines.append(f"Peer benchmark: its {p['peer_benchmark']} without the stock itself.")
            if p.get("lagged_features"):
                lines.append("Delivery features are from the last completed session (NSE publishes them after the close).")
        return {"entity_id": entity_id, "name": p.get("name"), "type": e["type"], "scores": p.get("scores"),
                "explain": p.get("explain"), "reason_codes": p.get("reason_codes", []), "evidence": lines,
                "state": p.get("state"), "note": "Generated from recorded evidence only. A score is not a probability."}

    def history(self, entity_id):
        res = self.result
        sessions = res.inputs.panel.sessions
        last = self.snap.row
        e = self.by_id.get(entity_id)
        if e is None:
            raise KeyError(entity_id)
        if e["type"] == "stock":
            j = res.inputs.panel.symbols.index(entity_id)
            s = res.stock
            series = [{"session": sessions[t].isoformat(), "momentum": num(s["momentum"][t, j], 1),
                       "participation": num(s["participation"][t, j], 1),
                       "entry_quality": num(s["entry_quality"][t, j], 1), "risk": num(s["risk"][t, j], 1),
                       "rs_20_pct": pct(res.feats.values["rs_market_20"][t, j])} for t in range(last + 1)]
        else:
            level = e["type"]
            ev, sc, st = res.evidence[level], res.group[level], res.states[level]
            g = ev.ids.index(entity_id)
            series = [{"session": sessions[t].isoformat(), "momentum": num(sc["momentum"][t, g], 1),
                       "emergence": num(sc["emergence"][t, g], 1), "participation": num(sc["participation"][t, g], 1),
                       "state": st[0][t][g], "candidate": st[1][t][g], "rs_20_pct": pct(ev.values["rs_20"][t, g]),
                       "breadth_pct": pct(ev.values["breadth_20"][t, g], 1),
                       "index_level": num(ev.values["index_level"][t, g], 2)} for t in range(last + 1)]
        return {"entity_id": entity_id, "series": series,
                "note": "Every point is the value as calculated for that session from data available then."}

    def signals(self, limit=200):
        items = list(self.journal)[:limit]
        return {"signals": items, "preliminary": self.snap.summary.get("preliminary_signals", [])}

    def opportunities(self):
        stocks = [e for e in self.snap.entities if e["type"] == "stock"]
        return {"stocks": [_stock_row(e) for e in stocks],
                "gates": "valid and eligible -> not in ban -> risk < 80 -> data coverage >= 50 -> a setup qualifies"}

    def health_brief(self):
        d = self.snap.summary["data"]
        return {"coverage": d["coverage"], "eligible_stocks": d["eligible_stocks"], "tracked": d["tracked_stocks"],
                "issues": sum(d["issues"].values()) if d["issues"] else 0, "calibration": self.snap.summary["calibration"]}

    def health(self):
        s = self.snap.summary
        res = self.result
        quality = [{"session": c["session"].isoformat(), **{k: (num(v, 4) if isinstance(v, float) else v)
                                                              for k, v in c.items() if k != "session"}}
                   for c in res.coverage[-10:]]
        return {"data": s["data"], "calibration": s["calibration"], "calibration_features": s["calibration_features"],
                "classification": s["classification"], "availability_rules": s["availability_rules"],
                "unavailable": s["unavailable"], "institutional": s["institutional"], "quality_by_session": quality,
                "issues": [{"session": i[0].isoformat(), "source": i[1], "symbol": i[2], "check": i[3],
                            "severity": i[4], "detail": i[5]} for i in res.issues if i[0] == self.snap.session][:200],
                "timings_ms": s["timings_ms"]}

    def model_info(self):
        from .features import REGISTRY
        from .compute import GRAPH, check_graph
        settings = model()
        return {"model_version": version(settings), "settings": settings, "graph": {k: list(v) for k, v in GRAPH.items()},
                "graph_order": check_graph(),
                "features": [{"id": k, **{f: getattr(s, f) for f in ("family", "role", "kind", "horizon", "benchmark",
                                                                    "min_history", "direction", "intraday",
                                                                    "description", "version")}}
                             for k, s in REGISTRY.items()],
                "variants": {"V0": "Naive: 5- and 20-session relative returns",
                             "V1": "Relative momentum: volatility-adjusted relative return and persistence",
                             "V2": "Rotation: momentum plus acceleration and breadth expansion (no participation)",
                             "V3": "Participation enhanced: V2 plus directional volume, OI and delivery (deployed)",
                             "V4": "Institutional: V3 plus FPI flow (needs FPI files)",
                             "V5": "Adaptive: gated until %d sessions of history" % settings["research"]["adaptive_min_sessions"]},
                "governance": "Changing config/rotation_model.json changes the settings hash in model_version; "
                              "snapshots of different versions are never compared silently."}


def _row(e):
    p = e["payload"]
    return {"id": e["id"], "name": p.get("name"), "level": e["type"], "parent_id": p.get("parent_id"),
            "scores": p.get("scores"), "state": (p.get("state") or {}).get("confirmed"),
            "candidate": (p.get("state") or {}).get("candidate"), "thin": p.get("thin"),
            "breadth_pct": (p.get("breadth") or {}).get("relative_breadth_pct"),
            "breadth_change_pp": (p.get("breadth") or {}).get("five_day_change_pp"),
            "members": (p.get("breadth") or {}).get("valid_members"),
            "rs_5_pct": (p.get("relative") or {}).get("rs_5_pct"), "rs_20_pct": (p.get("relative") or {}).get("rs_20_pct"),
            "rs_60_pct": (p.get("relative") or {}).get("rs_60_pct"),
            "n_eff": (p.get("concentration") or {}).get("n_eff"), "reason_codes": p.get("reason_codes", []),
            "divergence": p.get("divergence", []), "institutional": p.get("institutional")}


def _stock_row(e):
    p = e["payload"]
    f = p.get("features", {})
    get = lambda k: (f.get(k) or {}).get("raw")
    return {"id": e["id"], "name": p.get("name"), "sector": p.get("sector"), "industry": p.get("industry"),
            "sector_id": p.get("sector_id"), "industry_id": p.get("industry_id"), "scores": p.get("scores"),
            "setups": p.get("setups", []), "gate": p.get("gate"), "eligible": p.get("eligible"),
            "price": p.get("price"), "return_1d_pct": p.get("return_1d_pct"),
            "rs_5_pct": pct(get("rs_market_5")), "rs_20_pct": pct(get("rs_market_20")),
            "rs_peer_20_pct": pct(get("rs_peer_20")), "rvol": num(get("rvol"), 2),
            "price_oi_today": p.get("price_oi_today"), "delivery": p.get("delivery"),
            "context": p.get("context")}


class Published:
    """The current bundles (daily and intraday) and a condition the stream waits on."""
    def __init__(self):
        self.lock = Lock()
        self.changed = Condition(self.lock)
        self.bundles = {}
        self.generation = 0
        self.status = {"state": "starting", "detail": "The rotation engine has not published yet."}

    def put(self, bundle):
        with self.changed:
            self.bundles[bundle.snap.clock] = bundle
            self.generation += 1
            self.changed.notify_all()

    def set_status(self, **status):
        with self.lock:
            self.status = status

    def pick(self, clock, today):
        with self.lock:
            if clock in ("daily", "intraday"):
                return self.bundles.get(clock)
            intraday, daily = self.bundles.get("intraday"), self.bundles.get("daily")
            # today's intraday reading, until the daily snapshot of the same session supersedes it
            if intraday is not None and intraday.snap.session == today and \
                    not (daily is not None and daily.snap.session >= intraday.snap.session):
                return intraday
            return daily or intraday

    def explain_clock(self, requested, served, today, day=None):
        """Why this clock was served: shown on the page (no silent fallbacks)."""
        with self.lock:
            status = dict(self.status)
            intraday = self.bundles.get("intraday")
        if served is None:
            return {"requested": requested, "served": None, "reason": status.get("detail")}
        reason = None
        if served.snap.clock == "daily" and requested != "daily" and (day is None or day >= today):
            if status.get("state") == "waiting":
                reason = status.get("detail")
            elif intraday is not None and intraday.snap.session == served.snap.session:
                reason = "The completed session's daily snapshot supersedes its intraday readings."
            elif served.snap.session < today:
                reason = "No intraday reading for today yet (market closed, before the first 15-minute slot, " \
                         "or a holiday)."
        return {"requested": requested, "served": served.snap.clock, "generation_session": served.snap.session.isoformat(),
                "provisional": served.snap.provisional, "reason": reason}

    def wait(self, generation, timeout):
        with self.changed:
            if self.generation == generation:
                self.changed.wait(timeout)
            return self.generation, {k: b.meta for k, b in self.bundles.items()}


PUBLISHED = Published()

ROUTES = {
    "overview": ("overview", None), "map": ("map", None), "sectors": ("sectors", None),
    "signals": ("signals", None), "data-health": ("health", None), "model-info": ("model_info", None),
    "opportunities": ("opportunities", None), "research": ("research", None),
}
ENTITY_ROUTES = {
    "sectors": ("entity", ("sector", "macro")), "industries": ("entity", ("industry",)),
    "stocks": ("entity", ("stock",)), "history": ("history", None), "constituents": ("constituents", None),
    "contributions": ("contributions", None), "explain": ("explain", None),
}
BOARD_ROUTES = {"workspace": "workspace", "stock-intel": "stock_intel", "group": "group_view"}


def _board(parts, args, today, clock, published):
    """GET /api/rotation/workspace | stock-intel/<symbol> | group/<id>, with ?date=YYYY-MM-DD (point in time).
    A past date is served from the daily generation's row for that session; today (or no date) follows the
    clock. A cache miss is built on the request thread as a user's request (background work pauses), except
    with ?prepared=1, which answers 503 {"prepared": false} instead of building."""
    raw = (args.get("date") or [None])[0]
    try:
        day = Date.fromisoformat(raw) if raw else None
    except ValueError:
        return 400, dumps({"error": "date must be YYYY-MM-DD"})
    bundle = published.pick(clock, today)
    if day is not None and bundle is not None and day != bundle.snap.session:
        daily = published.pick("daily", today)
        if daily is not None and (bundle.snap.clock == "intraday" or day < bundle.snap.session):
            bundle = daily
    if bundle is None:
        with published.lock:
            status = dict(published.status)
        return 503, dumps({"error": "No rotation snapshot is published yet.", "status": status})
    name = BOARD_ROUTES[parts[0]]
    try:
        t = bundle.row_of(day)
    except KeyError as exc:
        return 404, dumps({"error": str(exc.args[0])})
    clock_info = published.explain_clock(clock, bundle, today, day)
    head = b'{"clock":' + dumps(clock_info) + b',"requested_date":' + dumps(raw) + b','
    hit = bundle.cached((name, t, *parts[1:]))
    if hit is None and (args.get("prepared") or [None])[0] == "1":
        # prepared=1 (the Relative Strength chart): answer only from what the engine has already built, never
        # build on the request thread. The page asks again on its existing status tick.
        return 503, dumps({"error": "This reading is not prepared yet.", "prepared": False,
                           "session": bundle.result.inputs.panel.sessions[t].isoformat(), "clock": clock_info})
    if hit is None:
        with ADMISSION.request():
            try:
                hit = bundle.board(name, t, *parts[1:])
            except (KeyError, ValueError, StopIteration):
                return 404, dumps({"error": f"Unknown id: {parts[-1]}"})
    return 200, head + hit[1:]


def atlas_reply(parts, store=None):
    """GET /api/rotation/atlas: the published Forward Atlas map bytes, as built at publication (atlas.py), only
    when that map is ready for the current daily data and the switch is on; otherwise 503 with the status, which
    dates the last good map as not current. /api/rotation/atlas/status: state, target, version, fingerprint and
    build cost. Never computes: a request only reads the current reference."""
    from . import atlas
    store = store or atlas.STORE
    if parts == ["atlas", "status"]:
        return 200, dumps({"atlas": store.effective_status()})
    if parts != ["atlas"]:
        return 404, dumps({"error": "Unknown rotation endpoint."})
    code, body = store.serve()   # 200 only for a ready map of the current daily data, with the switch on
    return (code, body) if code == 200 else (code, dumps(body))


def handle(path, args, today, published=PUBLISHED):
    """(status, bytes) for GET /api/rotation/...; never touches the database."""
    from urllib.parse import unquote
    parts = [unquote(p) for p in path[len("/api/rotation/"):].split("/") if p]
    clock = (args.get("clock") or ["auto"])[0]
    if clock not in ("auto", "daily", "intraday"):
        return 400, dumps({"error": "clock must be auto, daily or intraday"})
    if parts == ["status"]:
        with published.lock:
            body = {"status": published.status, "generation": published.generation,
                    "clocks": {k: b.meta for k, b in published.bundles.items()}}
        return 200, dumps(body)
    if parts and parts[0] == "atlas":
        return atlas_reply(parts)
    if parts and parts[0] in BOARD_ROUTES and len(parts) == (1 if parts[0] == "workspace" else 2):
        return _board(parts, args, today, clock, published)
    bundle = published.pick(clock, today)
    if bundle is None:
        with published.lock:
            status = dict(published.status)
        return 503, dumps({"error": "No rotation snapshot is published yet.", "status": status})
    try:
        if len(parts) == 1 and parts[0] in ROUTES:
            name = ROUTES[parts[0]][0]
            if name == "research":
                return 200, bundle.get(("research",), lambda: {"research": bundle.research or
                                                               {"status": "pending", "detail": "Research runs after the daily snapshot."}})
            return 200, bundle.get((name,), getattr(bundle, name))
        if len(parts) == 2 and parts[0] in ENTITY_ROUTES:
            name, kinds = ENTITY_ROUTES[parts[0]]
            method = getattr(bundle, name)
            build = (lambda: method(parts[1], kinds)) if kinds else (lambda: method(parts[1]))
            return 200, bundle.get((name, parts[1]), build)
    except KeyError:
        return 404, dumps({"error": f"Unknown id: {parts[-1]}"})
    return 404, dumps({"error": "Unknown rotation endpoint."})
