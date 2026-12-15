"""Forward Atlas map producer: canonical resilience (x) and strength (y), built at publication, never on a request.

Axes (MPZ canonical display binding, 13 Dec 2026):
  x = R  supported H40 expected-loss episode resilience (thesis F10): the equal-weight average, over completed
         stress episodes in the last 40 sessions, of the mean residual Z on expected-loss days. Residuals come from
         the prior-90 fit r = a + b_m m + b_p p on target-excluded market and economic-peer factors, scaled by
         1.4826 x the MAD of the prior 60 residuals. Supported with at least 5 completed episodes.
  y = L  continuous H20 robust peer-relative strength: the 20-session peer-relative log sum divided by
         1.4826 x prior-60 MAD x sqrt(20).
  Neither axis is a percentage.
  x5, x20 (the Relative Strength tab's X, tracker item 14): RS over 5 and 20 sessions from the one RS kernel
         (relative_strength.py), in % (100 x the sum of daily log relative returns against the equal-weight market),
         computed from these same returns and this same eligibility, so both axes of that chart share one universe,
         one return definition and one freeze. Sector x5/x20: the median over the same eligible members as R.

Stage (ring, crossings, ladder) is the gated canonical state, never the sign of a score: L+ needs an H20 peer rank
of at least 80, positive absolute and peer-relative logs and a daily scale of at least 20 bp; R+ needs a supported
score above zero. A coordinate is only drawn when its gate state is known (positive or not_positive).

Code. The audited Phase 1-4 kernels are the ones already on main (`stock_leadership`, `stock_ranking`,
`conditional_return`, `conditional_resilience`). The gates are byte-identical copies of the pinned rulebook files
(GitHub fea461a, `atlas_pinned/`; a test checks the git blob hashes). Nothing else from the research branch is used.

Sector point (approved artifact semantics): the median of L over the freeze's eligible members whose L is known,
and separately the median of R over those whose R is known; a sector's stage word is the quadrant of those two
medians. The ring is the members' gated stages, unknown counted apart. Coverage is reported per axis and paired.
Eligibility and sector membership are those of each freeze (causal), not today's.

Freezes are the latest completed daily sessions, oldest first, after a few earlier baseline sessions. Each carries
its reference provenance (verified | assumed | unknown) and evidence "reconstructed": computed after the fact from
stored inputs, never presented as a decision observed at the time.

The output is immutable JSON bytes keyed by code version and source fingerprint, swapped in whole.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np

CONTRACT = "MarketPulse.atlas/1"
GATES = {"commit": "fea461acfd1d776d70574822e8b0dba68b55a1bb",
         "blobs": {"lanes.py": "3db2ad19dc4765248683326a9f4761acc9ff9312",
                   "leadership.py": "f941b52e26600cb7083c7b32ed86494702a07773",
                   "resilience.py": "99073bb5dba434107f3cbab7f8f5ed66fe4a217c"}}
FREEZES = 10                       # stepper: the last ten completed sessions
BASELINE = 5                       # earlier sessions for "since", the 5-freeze drift and crossings
KNOWN = ("positive", "not_positive")
STATES = ("positive", "not_positive", "unknown", "ineligible")
STAGE_OF = {("positive", "positive"): "lead", ("not_positive", "positive"): "emer",
            ("positive", "not_positive"): "frag", ("not_positive", "not_positive"): "none"}
COLUMNS = ("L", "R", "l_state", "r_state", "sector", "eligible", "l_reason", "r_reason", "category",
           "r_diagnostic", "r_episodes", "x5", "x20")
RS_HORIZONS = (5, 20)
XCOL = COLUMNS.index("x5")
HERE = Path(__file__).resolve().parent


@dataclass(frozen=True)
class MathInputs:
    """Dated inputs on one panel axis (oldest row first): everything the canonical kernels read, nothing more.

    returns:          [T, N] accepted analytical one-session simple returns (NaN when not accepted)
    eligible:         [T, N] Phase eligibility
    sector, industry: [T, N] group id per cell ('' when unknown)
    provenance:       [T] reference provenance per row: verified | assumed | unknown
    """
    sessions: tuple
    symbols: tuple
    returns: np.ndarray
    eligible: np.ndarray
    sector: np.ndarray
    industry: np.ndarray
    provenance: tuple
    sector_names: dict
    source: str
    fingerprint: str


def fingerprint(sessions, symbols, returns, eligible, sector, industry, provenance) -> str:
    h = hashlib.sha256()
    h.update(json.dumps([[str(s) for s in sessions], [str(s) for s in symbols],
                         [str(p) for p in provenance]]).encode())
    r = np.array(returns, dtype="<f8")
    r[~np.isfinite(r)] = np.nan
    h.update(np.ascontiguousarray(r).tobytes())
    h.update(np.ascontiguousarray(eligible, dtype=np.uint8).tobytes())
    for m in (sector, industry):
        h.update("\x1f".join(str(v) for v in np.asarray(m, dtype=object).ravel()).encode())
    return h.hexdigest()


def code_version() -> str:
    """sha256 over this module, the pinned gates and the kernels they read (any edit changes the version)."""
    from . import (benchmarks, conditional_resilience, conditional_return, rolling_statistics, stock_leadership,
                   stock_ranking, temporal_groups)
    from market_pulse import relative_strength
    mods = [stock_leadership, stock_ranking, conditional_return, conditional_resilience, rolling_statistics,
            temporal_groups, benchmarks, relative_strength]
    h = hashlib.sha256(CONTRACT.encode())
    for p in [Path(__file__), *(HERE / "atlas_pinned" / n for n in sorted(GATES["blobs"])),
              *(Path(m.__file__) for m in mods)]:
        h.update(p.name.encode() + b"\0" + p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def _groups(level, ids, sessions):
    from .temporal_groups import TemporalGroups
    ids = np.asarray(ids, dtype=object)
    gid = tuple(sorted({str(v) for v in ids.ravel() if v}))
    mask = (np.stack([ids == g for g in gid], axis=1) if gid
            else np.zeros((ids.shape[0], 0, ids.shape[1]), bool))
    return TemporalGroups(level, gid, gid, mask, tuple({} for _ in sessions))


def compute(m: MathInputs, pause=None):
    """The canonical cells for every row: (Leadership, Resilience, Lanes). Pure numpy over the given inputs.

    pause: called between kernels (the engine passes ADMISSION.pause so a user's request runs first)."""
    pause = pause or (lambda: None)
    from . import conditional_resilience, conditional_return, stock_leadership, stock_ranking
    from .atlas_pinned import lanes, leadership, resilience
    r = np.array(m.returns, dtype=float)
    r[~np.isfinite(r) | (r <= -1)] = np.nan
    eligible = np.asarray(m.eligible, dtype=bool)
    rel = stock_leadership.compute(r, eligible, _groups("industry", m.industry, m.sessions),
                                   _groups("sector", m.sector, m.sessions), provenance=np.asarray(m.provenance))
    pause()
    ranking = stock_ranking.compute(rel)
    pause()
    cond = conditional_return.compute(r, rel)
    pause()
    res = conditional_resilience.daily(cond["residual"], rel["market"].benchmark, rel["peer"].benchmark,
                                       cond["expected"], rel["peer"].identity, eligible)
    pause()
    run = NS(eligible=eligible, relative=rel, ranking=ranking, conditional=cond, resilience=res)
    L = leadership.measure(run)
    pause()
    R = resilience.measure(run)
    return L, R, lanes.classify(L, R)


def market_rs(m: MathInputs) -> dict:
    """{h: [T, N] RS over h sessions in %} from the one RS kernel on the Atlas's own returns and eligibility.

    The benchmark is the equal-weight return of the stocks eligible at the previous close with a valid return
    (relative_strength.market); a stock counts only on days it was itself eligible at the previous close."""
    from market_pulse import relative_strength as K
    from .benchmarks import prior_eligible
    r = np.array(m.returns, dtype=float)
    r[~np.isfinite(r) | (r <= -1)] = np.nan
    eligible = np.asarray(m.eligible, dtype=bool)
    rel = K.relative(np.where(prior_eligible(eligible), r, np.nan), K.market(r, eligible))
    return {h: 100.0 * K.rs(rel, h) for h in RS_HORIZONS}


DIGITS = 6     # published precision; medians are taken at full precision first, then rounded


def _num(v, digits=DIGITS):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    return round(x, digits) if digits is not None else x


def median(values):
    b = sorted(v for v in values if v is not None)
    n = len(b)
    if not n:
        return None
    return b[(n - 1) // 2] if n % 2 else (b[n // 2 - 1] + b[n // 2]) / 2


def quad(L, R):
    if L is None or R is None:
        return None
    return ("lead" if L > 0 else "emer") if R > 0 else ("frag" if L > 0 else "none")


def domain(values, q=0.99, pad=1.1, floor=0.1):
    """Half-width of one map axis: the q-quantile of |value| over every row sent, padded, rounded up to a tidy
    number. Values beyond it sit on the edge (the approved map clamps). Each axis has its own unit, so its own range."""
    a = np.abs(np.array([v for v in values if v is not None], dtype=float))
    raw = max(float(np.quantile(a, q)) * pad if a.size else floor, floor)
    for step in (0.05, 0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 5.0):
        if raw <= step * 8:
            return round(math.ceil(raw / step - 1e-9) * step, 6)
    return round(math.ceil(raw), 6)


def stage(l_state, r_state):
    return STAGE_OF.get((l_state, r_state))


def build(m: MathInputs, cells=None, *, published_at: datetime | None = None, effective=None,
          freezes: int = FREEZES, baseline: int = BASELINE, digits: int | None = DIGITS, pause=None) -> dict:
    """The map payload for the last `freezes` sessions plus `baseline` earlier ones. JSON-safe, no NaN.

    effective: session -> decision time (when a freeze may first be used), or None.
    digits: published rounding of scores and medians (None = full precision, for verification). Sector medians are
    always computed from unrounded scores, so rounding never moves a median beyond its own last digit.
    pause: called every 256 stocks and per sector (a yield-or-cancel point; it changes no value)."""
    L, R, LN = cells if cells is not None else compute(m)
    X = market_rs(m)
    T = len(m.sessions)
    rows = list(range(max(0, T - freezes - baseline), T))
    eligible = np.asarray(m.eligible, dtype=bool)
    reasons, reason_code, cats, cat_code = [], {}, [], {}

    def intern(text, table, index):
        if text is None:
            return None
        text = str(text)
        if text not in index:
            index[text] = len(table)
            table.append(text)
        return index[text]

    stocks, cells_out = [], {}
    last = rows[-1]
    for j, sym in enumerate(m.symbols):
        if pause is not None and j and j % 256 == 0:
            pause()
        seq = []
        for t in rows:
            ls, rs = str(L.state[t, j]), str(R.state[t, j])
            ep = R.episodes[t, j]
            seq.append([_num(L.score[t, j], None) if ls in KNOWN else None,
                        _num(R.score[t, j], None) if rs in KNOWN else None,
                        STATES.index(ls), STATES.index(rs), str(m.sector[t, j] or "") or None,
                        bool(eligible[t, j]), intern(L.reason[t, j], reasons, reason_code),
                        intern(R.reason[t, j], reasons, reason_code),
                        intern(LN.category[t, j], cats, cat_code),
                        _num(R.diagnostic[t, j], digits) if rs not in KNOWN else None,
                        int(ep) if np.isfinite(ep) else None,
                        *(_num(X[h][t, j], None) for h in RS_HORIZONS)])
        if not any(c[4] for c in seq):
            continue
        cells_out[str(sym)] = seq
        stocks.append({"sym": str(sym), "sector": str(m.sector[last, j] or "") or None,
                       "eligible": bool(eligible[last, j])})

    ids = sorted({c[4] for seq in cells_out.values() for c in seq if c[4]})
    sector_points = {}
    for g in ids:
        if pause is not None:
            pause()
        pts = []
        for k in range(len(rows)):
            mem = [seq[k] for seq in cells_out.values() if seq[k][4] == g]
            el = [c for c in mem if c[5]]
            Lm, Rm = median([c[0] for c in el]), median([c[1] for c in el])
            mix = {"lead": 0, "emer": 0, "frag": 0, "none": 0, "unk": 0}
            for c in el:
                mix[stage(STATES[c[2]], STATES[c[3]]) or "unk"] += 1
            pt = {"L": _num(Lm, digits), "R": _num(Rm, digits), "q": quad(Lm, Rm), "mix": mix, "elig": len(el), "inel": len(mem) - len(el),
                  "lk": sum(c[0] is not None for c in el), "rk": sum(c[1] is not None for c in el),
                  "pk": sum(c[0] is not None and c[1] is not None for c in el)}
            for i, h in enumerate(RS_HORIZONS, start=XCOL):
                pt[f"x{h}"] = _num(median([c[i] for c in el]), digits)
                pt[f"x{h}k"] = sum(c[i] is not None for c in el)
            pts.append(pt)
        sector_points[g] = pts

    for seq in cells_out.values():                       # round the published scores only after the medians
        for c in seq:
            c[0], c[1] = _num(c[0], digits), _num(c[1], digits)
            for i in range(XCOL, XCOL + len(RS_HORIZONS)):
                c[i] = _num(c[i], digits)

    eff = [effective(m.sessions[t]) if effective else None for t in rows]
    sec_pts = [p for pts in sector_points.values() for p in pts]
    ranges = {"sectors": {"x": domain(p["R"] for p in sec_pts), "y": domain(p["L"] for p in sec_pts)},
              "stocks": {"x": domain(c[1] for seq in cells_out.values() for c in seq),
                         "y": domain(c[0] for seq in cells_out.values() for c in seq)}}
    return {
        "contract": CONTRACT,
        "model": {"version": code_version(), "gates": GATES},
        "source": {"procedure": m.source, "fingerprint": m.fingerprint, "sessions": T,
                   "first": str(m.sessions[0]), "last": str(m.sessions[-1])},
        "published_at": published_at.isoformat() if published_at else None,
        "baseline": len(rows) - min(freezes, len(rows)),
        "freezes": [{"session": str(m.sessions[t]), "effective": e.isoformat() if hasattr(e, "isoformat") else e,
                     "reference": str(m.provenance[t]), "evidence": "reconstructed"} for t, e in zip(rows, eff)],
        "sectors": [{"id": g, "name": m.sector_names.get(g, g)} for g in ids],
        "stocks": stocks,
        "columns": list(COLUMNS),
        "cells": cells_out,
        "states": list(STATES),
        "reasons": reasons,
        "categories": cats,
        "sector_points": sector_points,
        "ranges": ranges,
    }


def encode(payload: dict) -> bytes:
    return json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()


# ---------------------------------------------------------------- switch and published map (one per process)
SWITCH = HERE.parents[2] / "config" / "atlas.json"


def producer_enabled(path: Path = SWITCH) -> bool:
    """config/atlas.json {"producer_enabled": true}. Anything else (missing, unreadable, malformed, false, or a
    value that is not the JSON literal true) means off: the switch fails closed."""
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(cfg, dict) and cfg.get("producer_enabled") is True


class Store:
    """The published map and what it must match before a request may see it.

    `current` is the last good map: (key, body bytes, meta). `target` is what the engine says the map must be for
    now: {"session", "daily_generation"} of the daily publication it belongs to. A request is served the bytes only
    when the switch is on, the state is ready, and the map's own target and source fingerprint are the ones the
    status names. Otherwise it is refused (503) with the status, which dates the last good map as not current.
    Every change is one assignment of an immutable view, so a reader never mixes two states. No lock, no compute."""

    def __init__(self, switch: Path = SWITCH):
        self.switch = Path(switch)
        self._seen = None              # (stat signature, enabled): the switch is re-read only when the file changes
        self._view = (None, None, {"state": "waiting", "detail": "No Atlas map published yet."})

    # read side -------------------------------------------------------------------------------------
    @property
    def current(self):
        return self._view[0]

    @property
    def target(self):
        return self._view[1]

    @property
    def status(self):
        return self._view[2]

    def enabled(self) -> bool:
        try:
            st = self.switch.stat()
            sig = (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            return False
        seen = self._seen
        if seen is None or seen[0] != sig:
            seen = (sig, producer_enabled(self.switch))
            self._seen = seen
        return seen[1]

    @staticmethod
    def _last_good(view):
        cur = view[0]
        if cur is None:
            return None
        meta = cur[2]
        return {k: meta.get(k) for k in ("last_session", "published_at", "model_version", "source_fingerprint",
                                         "target")}

    @staticmethod
    def _matches(view, target) -> bool:
        cur, tgt, status = view
        return (target is not None and tgt == target and cur is not None and status.get("state") == "ready"
                and cur[2].get("target") == target
                and status.get("source_fingerprint") == cur[2].get("source_fingerprint"))

    def last_good(self):
        return self._last_good(self._view)

    def matches(self, target) -> bool:
        return self._matches(self._view, target)

    def _reply(self):
        """(http status, body, effective status), all from ONE immutable view read once: a swap during the switch
        check can never pair one map's bytes with another map's status (or a newer target)."""
        view = self._view
        cur, tgt, status = view
        if not self.enabled():
            status = {"state": "disabled", "detail": "Atlas producer is switched off.",
                      "last_good": self._last_good(view)}
            return 503, {"error": "The Atlas map is switched off.", "atlas": status}, status
        if cur is not None and self._matches(view, tgt):
            return 200, cur[1], status
        if cur is None:
            st = {**status, "last_good": None}
            return 503, {"error": "No Atlas map is published yet.", "atlas": st}, st
        if status.get("state") == "ready":   # a ready status that does not match its own map: never serve it
            status = {**status, "state": "pending", "detail": "The published map does not match the current daily data."}
        st = {**status, "last_good": self._last_good(view)}
        return 503, {"error": "The Atlas map is not current.", "atlas": st}, st

    def serve(self):
        """(http status, body) for GET /api/rotation/atlas. 200 only for a ready map of the current target."""
        code, body, _ = self._reply()
        return code, body

    def effective_status(self):
        """The status a request should act on: the stored one when the map would be served, else the refusal's."""
        return self._reply()[2]

    def readiness(self):
        """The small part of the effective status a page needs to follow the map; it rides on /api/version."""
        st = self.effective_status() or {}
        lg = st.get("last_good")
        pr = st.get("progress") if st.get("state") != "ready" else None
        return {"state": st.get("state"), "model_version": st.get("model_version"),
                "source_fingerprint": st.get("source_fingerprint"), "published_at": st.get("published_at"),
                "detail": st.get("detail"), "retry": st.get("retry"),
                # where an unpublished map stands (queued, reading, building or failed, since when), so the page
                # can say why Stocks ranked is empty without a second request (Stocks ranked readiness, 15 Dec 2026)
                "progress": {k: pr.get(k) for k in ("phase", "at", "queued_at", "target_session")}
                if isinstance(pr, dict) else None,
                "last_good": {k: lg.get(k) for k in ("last_session", "published_at")} if lg else None}

    # write side (engine thread only) -----------------------------------------------------------------
    def expect(self, target):
        """New daily data: the map must now match `target`. The last good map stays only as a dated record."""
        cur = self.current
        if cur is not None and cur[2].get("target") == target:
            self._view = (cur, target, {"state": "ready", **cur[2]})
        else:
            self._view = (cur, target, {"state": "pending", "detail": f"Building the map for {target.get('session')}.",
                                        "target": target})

    def put(self, key, body: bytes, meta: dict, target=None):
        meta = {**meta, "target": target if target is not None else self.target}
        self._view = ((key, body, meta), meta["target"], {"state": "ready", **meta})

    def retarget(self, target):
        """Same code and inputs as the last good map: it is the map for `target` too, without recomputing."""
        key, body, meta = self.current
        self.put(key, body, meta, target)

    def fail(self, detail: str):
        cur, tgt, status = self._view
        base = {k: v for k, v in status.items() if k not in ("state", "detail")}
        self._view = (cur, tgt, {**base, "state": "stale" if cur else "failed", "detail": detail, "target": tgt})

    def disable(self, detail: str = "Atlas producer is switched off."):
        cur, tgt, _ = self._view
        self._view = (cur, tgt, {"state": "disabled", "detail": detail, "target": tgt})

    def note(self, **fields):
        cur, tgt, status = self._view
        self._view = (cur, tgt, {**status, **fields})


STORE = Store()


# The map body is encoded once, with this placeholder where the publication time goes. The time is written in at
# the atomic swap (Prepared.body_at), so the body and the status carry the same instant: the moment it went live.
PUBLISHED_AT = "__atlas_published_at_placeholder__"
_PLACEHOLDER = json.dumps(PUBLISHED_AT).encode()


@dataclass(frozen=True)
class Prepared:
    """A computed map waiting to be published: everything but the publication time. `skip`: the same code and
    inputs as the map already published (it is re-labelled for the new target without recomputing)."""
    key: tuple
    template: bytes | None
    meta: dict
    skip: bool = False

    def body_at(self, at: datetime) -> bytes:
        return self.template.replace(_PLACEHOLDER, json.dumps(at.isoformat()).encode(), 1)


def prepare(m: MathInputs, *, effective=None, pause=None, current_key=None) -> Prepared:
    """Compute and encode the map for these inputs (no store, no clock). Pure: the same as `publish` up to the swap."""
    import time
    key = (code_version(), m.fingerprint)
    if current_key == key:
        return Prepared(key, None, {"skipped": True}, skip=True)
    t0 = time.perf_counter()
    cells = compute(m, pause)
    if pause is not None:
        pause()
    t1 = time.perf_counter()
    payload = build(m, cells, published_at=None, effective=effective, pause=pause)
    check_not_empty(payload)
    payload["published_at"] = PUBLISHED_AT
    body = encode(payload)
    if body.count(_PLACEHOLDER) != 1:
        raise ValueError("The map body must hold the publication-time placeholder exactly once")
    t2 = time.perf_counter()
    meta = {"model_version": key[0], "source_fingerprint": key[1], "last_session": str(m.sessions[-1]),
            "compute_ms": round((t1 - t0) * 1000, 1), "encode_ms": round((t2 - t1) * 1000, 1), "bytes": len(body)}
    return Prepared(key, body, meta)


def commit(prepared: Prepared, *, at: datetime, store: Store, target=None, extra=None) -> dict:
    """The atomic swap: write the publication time into the body and put body and status in at once (one view)."""
    if prepared.skip:
        store.retarget(target if target is not None else store.target)
        return {"skipped": True}
    body = prepared.body_at(at)
    meta = {**prepared.meta, **(extra or {}), "published_at": at.isoformat(), "bytes": len(body)}
    store.put(prepared.key, body, meta, target)
    return meta


def publish(m: MathInputs, *, published_at: datetime, effective=None, store: Store = STORE, pause=None,
            target=None) -> dict:
    """Compute and swap in the map for these inputs, unless the same inputs and code are already published (then
    the published map is re-labelled for `target` without recomputing). Synchronous: tests, scripts and parity
    checks; the engine publishes through atlas_publisher.Publisher, off its step lock."""
    current = store.current
    prepared = prepare(m, effective=effective, pause=pause, current_key=current[0] if current is not None else None)
    return commit(prepared, at=published_at, store=store, target=target)


class EmptyMap(ValueError):
    """The latest freeze has no stock with both a known L and a known R: never published (a too-short history)."""


def check_not_empty(payload: dict):
    paired = sum(pts[-1]["pk"] for pts in payload["sector_points"].values() if pts)
    if paired == 0:
        last = payload["freezes"][-1]["session"] if payload["freezes"] else None
        raise EmptyMap(f"No stock has both a known L and a known R on {last} "
                       f"({payload['source']['sessions']} sessions of history): the map is not published")
    return paired


class Retry:
    """When the engine tries to publish the map, independent of the daily publication.

    The daily snapshot is published once per daily key; the map has its own target and is retried on a bounded
    backoff until it is published for that target. A step on an unchanged, published target does nothing (no read,
    no compute). A new target, or the switch going from off to on, starts again at once. After the last delay the
    map waits for new daily data or a switch change: no storm of retries on a broken input."""

    DELAYS = (60, 120, 300, 600, 900, 1800, 1800)    # seconds after attempts 1..7; attempt 8 is the last

    def __init__(self, store: Store = STORE, delays=DELAYS):
        self.store = store
        self.delays = tuple(delays)
        self.target = None
        self.done = None
        self.attempts = 0
        self.next_at = 0.0
        self.off = False
        self.last = None

    def due(self, target):
        """The daily publication changed: the map must now match `target`."""
        if target == self.target:
            return
        self.target, self.attempts, self.next_at = target, 0, 0.0
        if self.store.enabled():
            self.store.expect(target)

    def decide(self, now: float) -> str:
        """"run" when the map should be built now; otherwise what the step did instead (the policy, no work)."""
        store = self.store
        if not store.enabled():
            if store.status.get("state") != "disabled":
                store.disable()
            self.off = True
            self.last = "disabled"
            return self.last
        if self.off:
            self.reenable()
        target = self.target
        if target is None:
            self.last = "no target"
        elif self.done == target and store.matches(target):
            self.last = "current"
        elif self.attempts > len(self.delays):
            self.last = "gave up"
        elif now < self.next_at:
            self.last = "waiting"
        else:
            return "run"
        return self.last

    def reenable(self):
        """Switched back on: a fresh start for the same target."""
        self.off, self.attempts, self.next_at = False, 0, 0.0
        if self.target is not None:
            self.store.expect(self.target)

    def record(self, meta, now: float, target=None) -> str:
        """The outcome of one build for `target` (meta, or None on failure); `now`: monotonic s."""
        store = self.store
        if meta is None:
            self.attempts += 1
            if self.attempts > len(self.delays):
                store.note(retry=f"Stopped after {self.attempts} attempts; tries again when new daily data "
                                 "arrives or the switch is turned off and on.")
            else:
                delay = self.delays[self.attempts - 1]
                self.next_at = now + delay
                store.note(retry=f"Attempt {self.attempts} failed; next try in {delay} s.")
            self.last = "failed"
        else:
            self.done, self.attempts, self.next_at = (target if target is not None else self.target), 0, 0.0
            self.last = "skipped" if meta.get("skipped") else "published"
        return self.last

    def step(self, run, now: float) -> str:
        """`run(target)` reads the inputs and publishes (returns meta, or None on failure). `now`: monotonic s."""
        if self.decide(now) != "run":
            return self.last
        target = self.target
        return self.record(run(target), now, target)


def from_arrays(sessions, symbols, returns, eligible, sector_codes, sector_ids, industry_codes, industry_ids,
                provenance, sector_names=None, source="arrays") -> MathInputs:
    """MathInputs from coded arrays (the C05 package layout: code -1 is unknown)."""
    def lab(codes, names):
        codes = np.asarray(codes)
        out = np.full(codes.shape, "", dtype=object)
        ok = codes >= 0
        out[ok] = np.asarray([str(n) for n in names], dtype=object)[codes[ok]]
        return out
    sessions = tuple(s if isinstance(s, date) else date.fromisoformat(str(s)) for s in sessions)
    symbols = tuple(str(s) for s in symbols)
    sec, ind = lab(sector_codes, sector_ids), lab(industry_codes, industry_ids)
    ret, el, prov = np.asarray(returns, float), np.asarray(eligible, bool), tuple(str(p) for p in provenance)
    return MathInputs(sessions, symbols, ret, el, sec, ind, prov, dict(sector_names or {}), source,
                      fingerprint(sessions, symbols, ret, el, sec, ind, prov))
