"""Pre-market and live shortlists (config/rotation_selection.json, block "transitions").

Pre-market shortlist of session D: the shortlist of the daily snapshot of the previous completed session. It is
frozen: nothing during D changes it.

Live shortlist of D: starts as the pre-market list and is updated at every intraday reading:
  - entry: a stock must qualify (strict thresholds, selection.evaluate) on every reading for `confirm_minutes`
    before it enters; until then it is "pending". It enters only while the caps (7 total, 3 per sector,
    2 per industry) leave room.
  - hold: a member stays while it still qualifies with the relaxed exit thresholds (`exit_margin`: entry
    threshold minus a few points), so 65.1 then 64.9 does not flip it in and out.
  - removal: after failing the relaxed test for `remove_minutes` (fading or extended counts as failing: an
    intraday deterioration is provisional until it persists); at once on a hard failure (not eligible,
    invalid data or data coverage below the floor; the F&O ban is a futures flag, not a failure, since plan B2).
  - status: existing (from pre-market) or new; strengthening / deteriorating when momentum moved by at least
    the configured points against its reading at entry (pre-market reading for existing ones); removed.
Every change is journalled (intel.candidate_event). The state is stored (intel.live_shortlist) so a restart
during the session continues it. Intraday qualification is provisional: the next daily snapshot decides the
next pre-market list.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime
import json

from . import selection

HARD = ("not_eligible", "not_data_coverage")


def relaxed(cfg):
    """The selection config with exit thresholds: entry thresholds eased by `exit_margin`."""
    out = copy.deepcopy(cfg)
    m = cfg["transitions"]["exit_margin"]
    s = out["selection"]
    s["common"]["min_entry_quality"] -= m["entry_quality"]
    s["common"]["max_risk"] += m["risk"]
    s["common"]["min_participation"] -= m["participation"]
    s["common"]["min_data_coverage"] -= m["data_coverage"]
    s["emerging"]["min_momentum"] -= m["momentum"]
    s["leadership"]["min_momentum"] -= m["momentum"]
    return out


@dataclass
class Member:
    symbol: str
    bucket: str
    status: str                  # existing | new | strengthening | deteriorating | removed | pending
    origin: str                  # premarket | live
    sector: str
    industry: str
    entered_at: str | None = None
    pending_since: str | None = None
    failing_since: str | None = None
    removed_at: str | None = None
    reason: str | None = None
    base_momentum: float | None = None
    momentum: float | None = None

    def as_dict(self):
        return dict(self.__dict__)


@dataclass
class LiveList:
    session: object
    premarket: list                                   # frozen [{symbol, bucket, label, ...}]
    members: dict = field(default_factory=dict)       # symbol -> Member (in, pending or removed)
    events: list = field(default_factory=list)        # new events not yet written
    last_at: str | None = None

    @classmethod
    def start(cls, session, premarket_rows, at):
        live = cls(session, [dict(r) for r in premarket_rows])
        for r in premarket_rows:
            live.members[r["symbol"]] = Member(r["symbol"], r["bucket"], "existing", "premarket", r["sector"],
                                               r["industry"], entered_at=None, base_momentum=r.get("momentum"),
                                               momentum=r.get("momentum"))
            live.events.append(event(session, at, r["symbol"], "premarket", r["bucket"], "existing",
                                     "on the pre-market shortlist"))
        return live

    def inside(self):
        return [m for m in self.members.values() if m.status not in ("removed", "pending")]

    def view(self):
        order = {"existing": 0, "strengthening": 0, "deteriorating": 0, "new": 1, "pending": 2, "removed": 3}
        return {"session": self.session.isoformat(), "as_of": self.last_at, "premarket": self.premarket,
                "live": sorted((m.as_dict() for m in self.members.values()),
                               key=lambda m: (order.get(m["status"], 9), m["symbol"]))}


def event(session, at, symbol, kind, bucket, status, reason):
    return {"session": session, "at": at, "symbol": symbol, "event": kind, "bucket": bucket, "status": status,
            "reason": reason}


def _minutes(a, b):
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60.0


def step(live: LiveList, strict, loose, at: str, cfg):
    """Advance the live list with one intraday reading. `strict` / `loose`: selection.evaluate outputs with the
    entry and exit thresholds. Returns the events of this step."""
    tcfg, caps = cfg["transitions"], cfg["selection"]["shortlist"]
    by_strict = {r["symbol"]: r for r in strict["rows"]}
    by_loose = {r["symbol"]: r for r in loose["rows"]}
    before = len(live.events)
    live.last_at = at
    qualified = lambda r: r is not None and r["bucket"] in ("emerging", "leadership")
    # 1. members: hold, deteriorate, remove
    for m in list(live.members.values()):
        if m.status in ("removed", "pending"):
            continue
        s, l = by_strict.get(m.symbol), by_loose.get(m.symbol)
        m.momentum = (s or {}).get("momentum")
        hard = None
        if s is None or any(x in s["reasons"] for x in HARD):  # safety, eligibility, data quality: at once
            hard = "not eligible or invalid data"
        if hard:
            _remove(live, m, at, hard)
            continue
        if qualified(l):
            m.failing_since = None
            m.bucket = l["bucket"]
            new_status = _trend(m, tcfg)
            if new_status != m.status:
                live.events.append(event(live.session, at, m.symbol, "status", m.bucket, new_status,
                                         f"momentum {m.base_momentum} -> {m.momentum}"))
                m.status = new_status
        else:
            m.failing_since = m.failing_since or at
            if _minutes(m.failing_since, at) >= tcfg["remove_minutes"]:
                _remove(live, m, at, "no longer qualifies: " + ", ".join(x for x in (l or {}).get("reasons", [])
                                                                          if x.startswith("not_"))[:200])
    # 2. pending and new entries, in the selection's own order (pool ranks, alternating)
    inside = live.inside()
    per_sec, per_ind = {}, {}
    for m in inside:
        per_sec[m.sector] = per_sec.get(m.sector, 0) + 1
        per_ind[m.industry] = per_ind.get(m.industry, 0) + 1
    ordered = _alternate(strict["rows"], caps["start_with"])
    for r in ordered:
        m = live.members.get(r["symbol"])
        if m is not None and m.status not in ("pending", "removed"):
            continue
        if m is None or m.status == "removed":
            m = Member(r["symbol"], r["bucket"], "pending", "live", r["sector"], r["industry"], pending_since=at,
                       base_momentum=r["momentum"], momentum=r["momentum"])
            live.members[r["symbol"]] = m
            live.events.append(event(live.session, at, m.symbol, "pending", m.bucket, "pending",
                                     "qualifies; waiting %d minutes for confirmation" % tcfg["confirm_minutes"]))
            continue
        m.momentum, m.bucket = r["momentum"], r["bucket"]
        if _minutes(m.pending_since, at) < tcfg["confirm_minutes"]:
            continue
        room = (len(live.inside()) < caps["max_total"] and per_sec.get(m.sector, 0) < caps["max_per_sector"]
                and per_ind.get(m.industry, 0) < caps["max_per_industry"])
        if not room:
            m.reason = "qualified, but the shortlist or its sector/industry cap is full"
            continue
        m.status, m.entered_at, m.reason, m.base_momentum = "new", at, None, r["momentum"]
        per_sec[m.sector] = per_sec.get(m.sector, 0) + 1
        per_ind[m.industry] = per_ind.get(m.industry, 0) + 1
        live.events.append(event(live.session, at, m.symbol, "entered", m.bucket, "new",
                                 "qualified for %d minutes" % tcfg["confirm_minutes"]))
    # 3. pending stocks that stopped qualifying
    strict_q = {r["symbol"] for r in strict["rows"] if qualified(r)}
    for m in list(live.members.values()):
        if m.status == "pending" and m.symbol not in strict_q:
            live.events.append(event(live.session, at, m.symbol, "dropped_pending", m.bucket, "removed",
                                     "stopped qualifying before confirmation"))
            del live.members[m.symbol]
    return live.events[before:]


def _trend(m, tcfg):
    base = "existing" if m.origin == "premarket" else "new"
    if m.base_momentum is None or m.momentum is None:
        return base
    d = m.momentum - m.base_momentum
    if d >= tcfg["strengthening_points"]:
        return "strengthening"
    if d <= tcfg["deteriorating_points"]:
        return "deteriorating"
    return base


def _remove(live, m, at, reason):
    m.status, m.removed_at, m.reason = "removed", at, reason
    live.events.append(event(live.session, at, m.symbol, "removed", m.bucket, "removed", reason))


def _alternate(rows, start):
    pools = {b: sorted([r for r in rows if r["bucket"] == b], key=lambda r: r.get("pool_rank", 1e9))
             for b in ("emerging", "leadership")}
    order = [start, "leadership" if start == "emerging" else "emerging"]
    out, i = [], 0
    while any(pools[b] for b in order):
        b = order[i % 2]
        i += 1
        if pools[b]:
            out.append(pools[b].pop(0))
    return out


# ---- persistence ------------------------------------------------------------------------------------------
def save(conn, live: LiveList, snapshot_id, versions):
    """Write new events and the current state (one transaction)."""
    conn.execute("BEGIN TRANSACTION")
    try:
        for e in live.events:
            conn.execute("INSERT INTO intel.candidate_event VALUES (?,?,?,?,?,?,?,?,?)",
                         [e["session"], e["at"], e["symbol"], e["event"], e["bucket"], e["status"], e["reason"],
                          snapshot_id, json.dumps(versions)])
        conn.execute("DELETE FROM intel.live_shortlist WHERE session = ?", [live.session])
        for m in live.members.values():
            conn.execute("INSERT INTO intel.live_shortlist VALUES (?,?,?)",
                         [live.session, m.symbol, json.dumps(m.as_dict())])
        conn.execute("INSERT OR REPLACE INTO intel.live_shortlist VALUES (?,?,?)",
                     [live.session, "__meta__", json.dumps({"premarket": live.premarket, "last_at": live.last_at})])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    live.events = []


def load(conn, session):
    rows = conn.execute("SELECT symbol, state_json FROM intel.live_shortlist WHERE session = ?", [session]).fetchall()
    if not rows:
        return None
    meta = next((json.loads(j) for s, j in rows if s == "__meta__"), None)
    if meta is None:
        return None
    live = LiveList(session, meta["premarket"], last_at=meta["last_at"])
    for s, j in rows:
        if s != "__meta__":
            live.members[s] = Member(**json.loads(j))
    return live


def ist(at):
    """A stored observation time as an IST ISO string."""
    from .availability import IST
    return at.astimezone(IST).isoformat() if hasattr(at, "astimezone") else at


def journal(conn, session):
    return [{"at": ist(at), "symbol": s, "event": ev, "bucket": b,
             "status": st, "reason": r}
            for at, s, ev, b, st, r in conn.execute("""SELECT observed_at, symbol, event, bucket, status, reason
                FROM intel.candidate_event WHERE session = ? ORDER BY observed_at, symbol""", [session]).fetchall()]
