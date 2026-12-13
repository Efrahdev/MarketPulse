"""Qualified F20 overnight-gap input (research only; never read by `live/`).

The gap study needs a gap series qualified the way the accepted F20 feature is, built here independently from the
research database and dated evidence, before any comparison with a reference corpus. Nothing in this module reads
a reference corpus, today's taxonomy or universe, strategy buyability, or any hard-coded date or symbol; the corpus
(gap/1) is only compared against afterwards (`compare`), never substituted in.

One output key per (scheduled session, dated security id) in scope: the sessions are the analysis sessions from the
declared history start to as_of, the ids are the panel's (ISIN where the database has symbol history). Each key
carries a status, every reason flag that applied, the predecessor session, and the sources used. A gap is

    g = expm1(log(open / previous close))       (a simple-return fraction; exactly 0 on a truly flat open)

and only where every condition below holds; otherwise it is null (NaN), never zero:

  eligibility        the security is eligible on the session, from dated eligibility evidence (missing evidence is
                     "unknown", never assumed eligible); known ineligible and unknown are different statuses;
  boundary           the predecessor is on or after the declared history start (`Context.history_start`, taken
                     from the research context, never from where an array happens to begin);
  predecessor        the predecessor is the immediately preceding exchange session of any kind; it must be an
                     analysis session (a Muhurat or other excluded special session is a disallowed predecessor:
                     never jumped past, never searched back to the last traded session), loaded, the security
                     eligible and traded there, under the same identity;
  price basis        no registered corporate action on the session (share-count changes start a new price-basis
                     epoch whether or not the source rebased its previous close; complex actions are unresolved;
                     a verified market extreme is a real move and kept);
  prices             finite positive open, high, low, close and previous close with high >= max(open, close) and
                     low <= min(open, close);
  continuity         the published previous close equals the predecessor session's close to half a paisa (so the
                     open and the previous close are on one basis).

Raw prices are never changed, and nothing here touches pit.apply_actions or the daily returns (TECHM keeps its
+4.8018% daily return there while its 30 November gap is null here).

Timing: retrospective evidence (eligibility without a receipt time, the corporate-action register, whose admission
times are unverified) qualifies the research series but is not point-in-time knowledge. `known_by_evening` says
whether every piece of evidence a key used was received by that session's 23:59 IST deadline;
`point_in_time()` nulls the rest.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

F20_VERSION = "MarketPulse.F20.qualified/1"
PRICE_TOLERANCE = 0.005            # half a paisa: NSE prices are rounded to 0.01
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

# reason flag -> status, in precedence order (the first flag that applies names the status; all flags are kept)
PRECEDENCE = (
    ("ineligible", "known_ineligible"),
    ("eligibility_unknown", "unknown_eligibility"),
    ("no_trade", "no_trade"),
    ("boundary", "boundary_no_predecessor"),
    ("predecessor_session_excluded", "disallowed_predecessor_session"),
    ("predecessor_not_loaded", "predecessor_not_loaded"),
    ("predecessor_ineligible", "predecessor_not_admitted"),
    ("predecessor_eligibility_unknown", "predecessor_not_admitted"),
    ("identity_reset", "identity_reset"),
    ("no_trade_predecessor", "no_trade_predecessor"),
    ("unresolved_action", "unresolved_action"),
    ("price_basis_reset", "price_basis_reset"),
    ("invalid_price", "invalid_price"),
    ("price_continuity_break", "price_continuity_break"),
)
BLOCKING = {f for f, _ in PRECEDENCE}
STATUSES = ("available",) + tuple(dict.fromkeys(s for _, s in PRECEDENCE))
# how each status reads against the gap/1 corpus vocabulary (diagnostic only; the pass test is values and
# availability, `compare`)
CORPUS_KIND = {"known_ineligible": "ineligible", "boundary_no_predecessor": "warmup_or_reset",
               "disallowed_predecessor_session": "warmup_or_reset", "predecessor_not_admitted": "warmup_or_reset",
               "identity_reset": "warmup_or_reset", "price_basis_reset": "warmup_or_reset"}


@dataclass(frozen=True)
class Context:
    """The research context the F20 policy is declared for."""
    history_start: dt.date
    predecessor_rule: str = ("immediately preceding exchange session of any kind; admitted only if an analysis "
                             "session on or after history_start, loaded, with the security eligible and traded "
                             "there under the same identity, and no registered corporate action on the session")
    price_tolerance: float = PRICE_TOLERANCE

    def as_dict(self):
        return {"history_start": self.history_start.isoformat(), "predecessor_rule": self.predecessor_rule,
                "price_tolerance": self.price_tolerance}


# ------------------------------------------------------------------------------------------------ eligibility
@dataclass(frozen=True)
class Eligibility:
    """Dated eligibility evidence: (session, security id) -> (eligible, received_at or None). A key that is absent
    is unknown, never eligible. `source` names the files and their SHA-256."""
    values: dict
    source: dict
    aliases: dict = field(default_factory=dict)   # symbol -> security id, from the source's own identity file

    def get(self, day, sid):
        return self.values.get((day, sid))


def _sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_eligibility_csv(path) -> Eligibility:
    """CSV with columns session, security_id, eligible (true/false) and optionally received_at (ISO 8601 with a
    UTC offset). Fails closed on a missing column, an unparseable value or a duplicate key."""
    path = Path(path)
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        need = {"session", "security_id", "eligible"}
        if reader.fieldnames is None or not need <= set(reader.fieldnames):
            raise ValueError(f"eligibility file needs columns {sorted(need)}")
        values = {}
        for n, r in enumerate(reader, 2):
            try:
                day = dt.date.fromisoformat(r["session"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"eligibility line {n}: bad session {r['session']!r}") from exc
            sid = (r["security_id"] or "").strip()
            if not sid:
                raise ValueError(f"eligibility line {n}: empty security_id")
            flag = (r["eligible"] or "").strip().lower()
            if flag not in ("true", "false"):
                raise ValueError(f"eligibility line {n}: eligible must be true or false, not {r['eligible']!r}")
            at = (r.get("received_at") or "").strip()
            if at:
                try:
                    at = dt.datetime.fromisoformat(at)
                except ValueError as exc:
                    raise ValueError(f"eligibility line {n}: bad received_at {at!r}") from exc
                if at.tzinfo is None:
                    raise ValueError(f"eligibility line {n}: received_at needs a UTC offset")
            else:
                at = None
            if (day, sid) in values:
                raise ValueError(f"eligibility line {n}: duplicate key {day} {sid}")
            values[(day, sid)] = (flag == "true", at)
    return Eligibility(values, {"format": "csv", "file": path.name, "sha256": _sha(path), "rows": len(values)})


def load_eligibility_c05(npz_path, identity_path) -> Eligibility:
    """The dated eligibility of the C05 reference package (accepted_math_inputs.npz `eligible`, sessions x symbols),
    keyed by security id through its identity.csv (column, accepted_symbol, security_id). No receipt times: the
    evidence is retrospective."""
    z = np.load(npz_path, allow_pickle=False)
    for k in ("sessions", "symbols", "eligible"):
        if k not in z:
            raise ValueError(f"{Path(npz_path).name} has no {k!r} array")
    sessions = [dt.date.fromisoformat(str(d)) for d in z["sessions"]]
    symbols = [str(s) for s in z["symbols"]]
    elig = np.asarray(z["eligible"])
    if elig.dtype != bool or elig.shape != (len(sessions), len(symbols)):
        raise ValueError("eligible must be a boolean sessions x symbols array")
    if len(set(sessions)) != len(sessions) or len(set(symbols)) != len(symbols):
        raise ValueError("duplicate session or symbol in the eligibility package")
    with Path(identity_path).open(newline="", encoding="utf-8") as fh:
        ident = list(csv.DictReader(fh))
    by_col = {}
    for r in ident:
        c = int(r["column"])
        if c in by_col:
            raise ValueError(f"identity.csv repeats column {c}")
        by_col[c] = (r["accepted_symbol"], r["security_id"])
    if sorted(by_col) != list(range(len(symbols))):
        raise ValueError("identity.csv does not cover every eligibility column exactly once")
    ids = []
    for j, s in enumerate(symbols):
        sym, sid = by_col[j]
        if sym != s:
            raise ValueError(f"identity.csv column {j} is {sym}, the eligibility package has {s}")
        ids.append(sid)
    if len(set(ids)) != len(ids):
        raise ValueError("identity.csv maps two columns to one security id")
    values = {(d, ids[j]): (bool(elig[t, j]), None) for t, d in enumerate(sessions) for j in range(len(ids))}
    prov = {str(k): int(v) for k, v in zip(*np.unique(z["provenance"], return_counts=True))} \
        if "provenance" in z else None
    return Eligibility(values, {"format": "C05 accepted_math_inputs eligible", "file": Path(npz_path).name,
                                "sha256": _sha(npz_path), "identity_file": Path(identity_path).name,
                                "identity_sha256": _sha(identity_path), "rows": len(values),
                                "sessions": [sessions[0].isoformat(), sessions[-1].isoformat()],
                                "provenance": prov, "received_at": "not recorded: retrospective evidence"},
                       {s: sid for s, sid in zip(symbols, ids)})


# ------------------------------------------------------------------------------------------------ the input
@dataclass
class F20Input:
    sessions: tuple                 # the panel's sessions (rows)
    ids: tuple                      # the panel's dated security ids (columns)
    in_scope: np.ndarray            # [T] session is an output session
    gap: np.ndarray                 # [T, N] simple-return fraction, NaN where unavailable or out of scope
    status: np.ndarray              # [T, N] object
    flags: np.ndarray               # [T, N] object: tuple of reason flags
    symbol: np.ndarray              # [T, N] object
    predecessor: tuple              # [T] predecessor session (date) or None
    known_by_evening: np.ndarray    # [T, N] bool
    context: Context
    sources: dict
    counts: dict = field(default_factory=dict)
    built: str = ""                 # fingerprint recorded when built; `bind` refuses an input changed since

    def keys(self):
        return [(self.sessions[t], self.ids[j]) for t in np.flatnonzero(self.in_scope) for j in range(len(self.ids))]

    def matrix(self) -> np.ndarray:
        return self.gap.copy()

    def point_in_time(self) -> np.ndarray:
        g = self.gap.copy()
        g[~self.known_by_evening] = np.nan
        return g

    @property
    def fingerprint(self) -> str:
        h = hashlib.sha256()
        h.update(json.dumps({"version": F20_VERSION, "context": self.context.as_dict(), "sources": self.sources},
                            sort_keys=True, default=str).encode())
        for t in np.flatnonzero(self.in_scope):
            for j in range(len(self.ids)):
                g = self.gap[t, j]
                h.update(f"{self.sessions[t]}|{self.ids[j]}|{self.status[t, j]}|"
                         f"{'' if math.isnan(g) else g.hex()}\n".encode())
        return h.hexdigest()

    def report(self) -> dict:
        return {"version": F20_VERSION, "context": self.context.as_dict(), "sources": self.sources,
                "fingerprint": self.fingerprint, **self.counts}

    def write_exceptions(self, path) -> str:
        """Every unavailable key with its status and flags, as CSV; returns its SHA-256."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(["session", "security_id", "symbol", "status", "flags", "predecessor"])
            for t in np.flatnonzero(self.in_scope):
                for j in range(len(self.ids)):
                    if self.status[t, j] != "available":
                        p = self.predecessor[t]
                        w.writerow([self.sessions[t].isoformat(), self.ids[j], self.symbol[t, j] or "",
                                    self.status[t, j], ";".join(self.flags[t, j]), p.isoformat() if p else ""])
        return _sha(path)


def _deadline(day):
    return dt.datetime.combine(day, dt.time(23, 59), tzinfo=IST)


def build(panel, calendar_sessions, eligibility: Eligibility, context: Context, actions=None) -> F20Input:
    """The qualified F20 input over a pit.Panel. `calendar_sessions`: the exchange sessions (calendar.Session: day,
    kind, in_analysis), at least from the predecessor of the first output session to the panel's last session.
    `actions`: the corporate-action register (intelligence.corporate_actions, or gap_study.load_actions)."""
    sessions, ids = tuple(panel.sessions), tuple(panel.ids)
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate security id in the panel")
    T, N = len(sessions), len(ids)
    cal = sorted(calendar_sessions, key=lambda s: s.day)
    days = [s.day for s in cal]
    if len(set(days)) != len(days):
        raise ValueError("duplicate session in the calendar")
    kind = {s.day: s for s in cal}
    for d in sessions:
        if d not in kind or not kind[d].in_analysis:
            raise ValueError(f"panel session {d} is not an analysis session in the calendar")
    row = {d: t for t, d in enumerate(sessions)}
    raw = panel.raw
    O, H, L, C, P = (np.asarray(raw[k], float) for k in ("open", "high", "low", "close", "prev_close"))
    sym = np.asarray(panel.symbol, dtype=object)
    traded = (sym != None) & np.isfinite(C)    # noqa: E711  (elementwise on an object array)

    events = {}
    if actions is not None:
        for e in actions.events:
            events.setdefault((e.ex_date, e.symbol), []).append(e)

    # eligibility key of each panel column: its own id, or, where the database has no ISIN for it, the security id
    # the eligibility source's identity file gives its symbol (never onto an id the panel already has)
    covered = {sid for _, sid in eligibility.values}
    ekey, by_symbol = [], 0
    for sid in ids:
        alias = eligibility.aliases.get(sid)
        if sid not in covered and alias is not None and alias not in ids:
            ekey.append(alias)
            by_symbol += 1
        else:
            ekey.append(sid)
    if not any(k in covered for k in ekey):
        raise ValueError("no panel security is in the eligibility source: its ids and the panel's differ")

    in_scope = np.array([d >= context.history_start for d in sessions], dtype=bool)
    if not in_scope.any():
        raise ValueError(f"no panel session on or after the history start {context.history_start}")
    gap = np.full((T, N), np.nan)
    status = np.full((T, N), None, dtype=object)
    flags = np.empty((T, N), dtype=object)
    for ix in np.ndindex(T, N):
        flags[ix] = ()
    known = np.zeros((T, N), bool)
    preds = []
    tol = context.price_tolerance
    for t, d in enumerate(sessions):
        k = days.index(d)
        pred = cal[k - 1] if k > 0 else None
        preds.append(pred.day if pred is not None else None)
        if not in_scope[t]:
            continue
        tp = row.get(pred.day) if pred is not None else None
        # who traded each symbol on the predecessor session (identity check)
        pred_owner = {}
        if tp is not None:
            for j2 in range(N):
                if traded[tp, j2]:
                    pred_owner[sym[tp, j2]] = j2
        for j, sid in enumerate(ids):
            f = []
            ev = eligibility.get(d, ekey[j])
            if ev is None:
                f.append("eligibility_unknown")
            elif not ev[0]:
                f.append("ineligible")
            if not traded[t, j]:
                f.append("no_trade")
            if pred is None or pred.day < context.history_start:
                f.append("boundary")
            elif not pred.in_analysis:
                f.append("predecessor_session_excluded")
            elif tp is None:
                f.append("predecessor_not_loaded")
            else:
                pe = eligibility.get(pred.day, ekey[j])
                if pe is None:
                    f.append("predecessor_eligibility_unknown")
                elif not pe[0]:
                    f.append("predecessor_ineligible")
                s_now = sym[t, j]
                if s_now is not None and s_now in pred_owner and pred_owner[s_now] != j:
                    f.append("identity_reset")
                elif not traded[tp, j]:
                    f.append("no_trade_predecessor")
            for e in events.get((d, sym[t, j]), ()) if sym[t, j] is not None else ():
                if e.kind == "complex":
                    f.append("unresolved_action")
                elif e.kind == "share_count":
                    f.append("price_basis_reset")
                else:
                    f.append("verified_extreme")
            o, h, lo, c, p = O[t, j], H[t, j], L[t, j], C[t, j], P[t, j]
            if traded[t, j]:
                ok = all(np.isfinite(x) and x > 0 for x in (o, h, lo, c, p))
                if not ok or h < max(o, c) or lo > min(o, c):
                    f.append("invalid_price")
                elif tp is not None and traded[tp, j] and "boundary" not in f \
                        and "predecessor_session_excluded" not in f:
                    cp = C[tp, j]
                    if not (np.isfinite(cp) and cp > 0 and abs(p - cp) <= tol + 1e-9):
                        f.append("price_continuity_break")
            blocking = [x for x in f if x in BLOCKING]
            if blocking:
                st = next(s for flag, s in PRECEDENCE if flag in blocking)
            else:
                st = "available"
                gap[t, j] = math.expm1(math.log(o / p))
            status[t, j], flags[t, j] = st, tuple(f)
            # timing: every piece of eligibility evidence used received by the evening; register-touched keys are
            # retrospective (admission times unverified)
            pe = eligibility.get(pred.day, ekey[j]) if pred is not None and pred.day >= context.history_start \
                else None
            used = [x for x in (ev, pe) if x is not None]
            known[t, j] = bool(used) and all(x[1] is not None and x[1] <= _deadline(d) for x in used) and not any(
                x in f for x in ("unresolved_action", "price_basis_reset", "verified_extreme"))

    out = F20Input(sessions, ids, in_scope, gap, status, flags, sym, tuple(preds), known, context, {
        "eligibility": eligibility.source,
        "corporate_actions": None if actions is None else {
            "register": getattr(actions, "fingerprint", "unnamed"), "source": getattr(actions, "source", None)},
        "calendar": hashlib.sha256("|".join(f"{s.day}:{s.kind}:{int(s.in_analysis)}" for s in cal
                                            if s.day <= sessions[-1]).encode()).hexdigest(),
        "panel_sessions": [sessions[0].isoformat(), sessions[-1].isoformat()],
    })
    out.built = out.fingerprint
    sc = status[in_scope]
    fl = flags[in_scope]
    out.counts = {
        "keys": int(sc.size), "sessions_in_scope": int(in_scope.sum()), "securities": N,
        "by_status": {s: int((sc == s).sum()) for s in STATUSES if (sc == s).any()},
        "by_flag": {k: int(v) for k, v in sorted(_count_flags(fl).items())},
        "zero_gaps": int(np.sum(gap[in_scope] == 0.0)),
        "eligibility_matched_by_symbol": by_symbol,
        "known_by_evening": int(known[in_scope].sum()),
        "excluded_predecessor_sessions": sorted({p.isoformat() for t, p in enumerate(preds)
                                                if in_scope[t] and p is not None and not kind[p].in_analysis}),
    }
    return out


def missing_inputs(f: F20Input, eligibility: Eligibility, actions) -> list:
    """Evidence the qualification needed and did not have (each such gap is null; a run with any is not a pass).
    Securities the eligibility source does not cover at all are outside its universe, counted, not missing."""
    out = []
    if actions is None:
        out.append("corporate-action register (--actions): price-basis resets cannot be qualified without it")
    covered = {sid for _, sid in eligibility.values}
    covered |= {s for s, sid in eligibility.aliases.items() if sid in covered}
    holes, days = 0, set()
    for t in np.flatnonzero(f.in_scope):
        for j, sid in enumerate(f.ids):
            if sid in covered and ("eligibility_unknown" in f.flags[t, j]
                                   or "predecessor_eligibility_unknown" in f.flags[t, j]):
                holes += 1
                days.add(f.sessions[t])
    if holes:
        out.append(f"dated eligibility for {holes} keys on {len(days)} sessions from {min(days)} to {max(days)} "
                   "(securities the eligibility source covers elsewhere; the session or its predecessor is "
                   "unknown): those gaps stay null")
    f.counts["securities_outside_eligibility_source"] = int(sum(sid not in covered for sid in f.ids))
    return out


def _count_flags(fl):
    out = {}
    for x in fl.ravel():
        for f in x:
            out[f] = out.get(f, 0) + 1
    return out


# ------------------------------------------------------------------------------------------------ comparator
def compare(f20: F20Input, panel, g1, tol=None) -> dict:
    """Pre-overlay comparison with a gap/1 corpus (gap_study.load_gap1): values, availability and keys, plus a
    status crosstab. The corpus is a comparator only; nothing is substituted."""
    from . import gap_study as GS
    tol = GS.GAP1_VALUE_TOL if tol is None else tol
    chk = GS.check_gap1(f20.matrix(), panel, g1, tol)
    cross, agree, differ = {}, 0, 0
    for t, j, key, kind, _g in GS._gap1_cells(panel, g1):
        if t is None or j is None:
            ours = "not_in_panel"
        elif not f20.in_scope[t]:
            ours = "out_of_scope"
        else:
            ours = str(f20.status[t, j])
        corpus_status = _corpus_status(g1, key)
        label = kind if kind != "canonical_unavailable" else f"{kind}:{corpus_status}"
        cross.setdefault(label, {}).setdefault(ours, 0)
        cross[label][ours] += 1
        if kind == "equivalent":
            ok = ours == "available"
        elif kind == "share_reset":
            ok = ours == "price_basis_reset"
        else:
            ok = CORPUS_KIND.get(ours) == corpus_status
        agree += ok
        differ += not ok
    corpus_sessions = {s for s, _ in g1["records"]}
    corpus_ids = {i for _, i in g1["records"]}
    extra = sorted((str(f20.sessions[t]), f20.ids[j]) for t in np.flatnonzero(f20.in_scope)
                   for j in range(len(f20.ids))
                   if str(f20.sessions[t]) in corpus_sessions and f20.ids[j] in corpus_ids
                   and (str(f20.sessions[t]), f20.ids[j]) not in g1["records"])
    chk["ours_not_in_corpus"] = {"count": len(extra), "first": [list(k) for k in extra[:20]]}
    chk["passed"] = bool(chk["passed"] and not extra)
    return {"check": chk, "status_crosstab": cross,
            "reason_agreement": {"agree": agree, "differ": differ,
                                 "note": "diagnostic only: corpus statuses read through CORPUS_KIND; the pass test is "
                                         "values, availability and keys"}}


def _corpus_status(g1, key):
    return g1.get("status", {}).get(key, "unknown")


# ------------------------------------------------------------------------------------------------ binding
def gap_digest(gaps, sessions, ids) -> str:
    """SHA-256 of a gap matrix exactly as a consumer reads it: its axes, then float64 values with one canonical
    NaN, so the receipt names the input actually consumed."""
    g = np.asarray(gaps, dtype="<f8")
    g = np.where(np.isnan(g), np.float64("nan"), g)
    h = hashlib.sha256(json.dumps({"sessions": [d.isoformat() for d in sessions], "ids": [str(i) for i in ids],
                                   "shape": list(g.shape)}, sort_keys=True).encode())
    h.update(np.ascontiguousarray(g).tobytes())
    return h.hexdigest()


@dataclass(frozen=True)
class Binding:
    """One validated qualified F20 input bound to one panel, for the gap study and every research replay
    consumer (held sizing, entry limits, challenger sizing). `gaps` is read-only; `receipt` names what was
    consumed, with its digest."""
    gaps: np.ndarray
    sessions: tuple
    ids: tuple
    receipt: dict


def bind(f: F20Input, panel, eligibility: Eligibility, actions, *, comparison=None,
         min_history: int | None = None) -> Binding:
    """Validate and bind. Fails closed (ValueError naming every reason) when the session or security axes are not
    the panel's in order, the as-of or history scope does not match, the input changed since it was built, a gap
    and its status disagree, the eligibility or corporate-action evidence is not the evidence it was built from
    or is missing, the gap/1 comparison (when given) failed, or fewer than `min_history` (default
    sizing.GAP_WINDOW, 500) sessions are in scope. Unavailable gaps stay NaN."""
    from .live import sizing as SZ
    need = SZ.GAP_WINDOW if min_history is None else int(min_history)
    errs = []
    if tuple(panel.sessions) != tuple(f.sessions):
        errs.append("the session axis is not the panel's")
    if tuple(panel.ids) != tuple(f.ids):
        errs.append("the security axis is not the panel's (ids or their order differ)")
    if any(a >= b for a, b in zip(f.sessions, f.sessions[1:])):
        errs.append("sessions are not strictly increasing")
    if len(set(f.ids)) != len(f.ids):
        errs.append("duplicate security id")
    if panel.as_of != f.sessions[-1]:
        errs.append(f"as-of {panel.as_of} is not the input's last session {f.sessions[-1]}")
    T, N = len(f.sessions), len(f.ids)
    if np.shape(f.gap) != (T, N) or np.shape(f.status) != (T, N):
        errs.append("gap or status matrix is not sessions x securities")
    else:
        scope = np.array([d >= f.context.history_start for d in f.sessions], dtype=bool)
        if not np.array_equal(scope, f.in_scope):
            errs.append("the history scope is not the declared history start")
        if not f.built or f.built != f.fingerprint:
            errs.append("the F20 input changed after it was built (fingerprint differs)")
        finite = np.isfinite(f.gap)
        avail = f.status == "available"
        if (finite != avail).any() or (finite & ~f.in_scope[:, None]).any():
            errs.append("gaps and statuses disagree (a value without an available status, or the reverse)")
    if f.sources.get("eligibility") != eligibility.source:
        errs.append("the eligibility evidence is not the evidence the input was built from")
    if actions is None:
        errs.append("no corporate-action register: price-basis resets cannot be qualified")
    else:
        reg = getattr(actions, "fingerprint", "unnamed")
        if (f.sources.get("corporate_actions") or {}).get("register") != reg:
            errs.append("the corporate-action register is not the one the input was built from")
        if getattr(panel, "register", None) not in (None, reg):
            errs.append("the panel carries a different corporate-action register")
        errs += missing_inputs(f, eligibility, actions)
    n = int(np.sum(f.in_scope))
    if n < need:
        errs.append(f"insufficient qualified history: {n} of {need} sessions in scope")
    if comparison is not None and not comparison.get("check", {}).get("passed"):
        errs.append("the gap/1 comparison failed")
    if errs:
        raise ValueError("; ".join(errs))
    gaps = f.matrix()
    gaps.setflags(write=False)
    receipt = {"kind": "qualified F20", "version": F20_VERSION, "fingerprint": f.fingerprint,
               "consumed_sha256": gap_digest(gaps, f.sessions, f.ids),
               "sessions": [f.sessions[0].isoformat(), f.sessions[-1].isoformat(), T], "securities": N,
               "history_start": f.context.history_start.isoformat(), "sessions_in_scope": n,
               "available": int(np.isfinite(gaps).sum()), "eligibility": f.sources.get("eligibility"),
               "corporate_actions": f.sources.get("corporate_actions"),
               "comparison": None if comparison is None else "passed"}
    return Binding(gaps, tuple(f.sessions), tuple(f.ids), receipt)


def legacy_receipt(gaps, panel) -> dict:
    """What a consumer read when no qualified input was bound: the legacy kernel, labelled unqualified."""
    return {"kind": "legacy sizing.panel_gaps (unqualified)", "version": None,
            "consumed_sha256": gap_digest(gaps, panel.sessions, panel.ids),
            "sessions": [panel.sessions[0].isoformat(), panel.sessions[-1].isoformat(), len(panel.sessions)],
            "securities": len(panel.ids), "available": int(np.isfinite(gaps).sum())}


def qualify(con, panel, eligibility: Eligibility, history_start: dt.date, actions, g1=None,
            min_history: int | None = None):
    """Build, compare (before any overlay) and bind in one step for a research CLI. Returns (F20Input, Binding or
    None, report); the report says why a binding was refused."""
    from . import calendar as cal_mod
    q = build(panel, cal_mod.load(con, panel.as_of).sessions, eligibility, Context(history_start), actions)
    comparison = compare(q, panel, g1) if g1 is not None else None
    report = {**q.report(), "missing_inputs": missing_inputs(q, eligibility, actions)}
    if g1 is not None:
        report["gap1"] = {**{k: g1[k] for k in ("source", "verified")}, **comparison}
    try:
        b = bind(q, panel, eligibility, actions, comparison=comparison, min_history=min_history)
        report["binding"] = b.receipt
    except ValueError as exc:
        b = None
        report["binding"] = {"refused": str(exc)}
    return q, b, report


# ------------------------------------------------------------------------------------------------ CLI
def from_db(con, as_of: dt.date, context: Context, eligibility: Eligibility, actions=None):
    """Panel and F20 input from the research database: the panel starts one analysis session before the history
    start where the database has one, so the first output session's predecessor is loaded whenever it exists."""
    from . import calendar as cal_mod, pit
    cal = cal_mod.load(con, as_of)
    first = [d for d in cal.analysis if d >= context.history_start]
    if not first:
        raise ValueError(f"no analysis session between {context.history_start} and {as_of}")
    k = cal.analysis.index(first[0])
    start = cal.analysis[max(0, k - 1)]
    lookback = cal.analysis.index(as_of) - cal.analysis.index(start) + 1
    panel = pit.load(con, as_of, lookback)
    return panel, build(panel, cal.sessions, eligibility, context, actions)


def main(argv=None):
    import argparse

    import duckdb

    from . import gap_study as GS
    ap = argparse.ArgumentParser(description="Qualified F20 gap input and its pre-overlay gap/1 comparison "
                                             "(research only)")
    ap.add_argument("--db", default="data/research/rulebook.duckdb")
    ap.add_argument("--as-of", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--history-start", type=dt.date.fromisoformat, required=True,
                    help="declared start of the research history: its first session has no admitted predecessor")
    ap.add_argument("--eligibility", help="dated eligibility CSV (session, security_id, eligible[, received_at])")
    ap.add_argument("--eligibility-c05", help="C05 package accepted_math_inputs.npz (with --identity)")
    ap.add_argument("--identity", help="C05 package identity.csv")
    ap.add_argument("--actions", help="corporate-action register or the archived C05 action_evidence.json")
    ap.add_argument("--gap1", help="gap/1 corpus, compared only")
    ap.add_argument("--gap1-acceptance")
    ap.add_argument("--out", default="runtime/rulebook/f20")
    a = ap.parse_args(argv)
    if bool(a.eligibility) == bool(a.eligibility_c05):
        ap.error("give exactly one of --eligibility or --eligibility-c05")
    if a.eligibility_c05 and not a.identity:
        ap.error("--eligibility-c05 needs --identity")
    if bool(a.gap1) != bool(a.gap1_acceptance):
        ap.error("--gap1 and --gap1-acceptance go together")
    elig = load_eligibility_csv(a.eligibility) if a.eligibility else load_eligibility_c05(a.eligibility_c05,
                                                                                          a.identity)
    actions = GS.load_actions(a.actions) if a.actions else None
    con = duckdb.connect(a.db, read_only=True)
    panel, f = from_db(con, a.as_of, Context(a.history_start), elig, actions)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    missing = missing_inputs(f, elig, actions)
    rep = f.report()
    rep["exceptions_sha256"] = f.write_exceptions(out / "f20_exceptions.csv")
    rep["missing_inputs"] = missing
    rep["boundary"] = ("declared history start; the original corpus's predecessor admission at this boundary is not "
                       "authenticated, so parity at the boundary rests on the declaration (unresolved)")
    passed = None
    if a.gap1:
        g1 = GS.load_gap1(a.gap1, a.gap1_acceptance)
        rep["gap1"] = {**{k: g1[k] for k in ("source", "verified")}, **compare(f, panel, g1)}
        passed = rep["gap1"]["check"]["passed"] and not missing
    rep["passed"] = passed
    (out / "f20_report.json").write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    c = rep.get("gap1", {}).get("check", {})
    print(json.dumps({"fingerprint": rep["fingerprint"], "by_status": rep["by_status"],
                      "missing_inputs": missing, "passed": passed,
                      **({k: (c[k]["count"] if isinstance(c.get(k), dict) else c.get(k))
                          for k in ("matched", "value_mismatch", "ours_known_where_unavailable",
                                    "ours_unknown_where_equivalent", "not_in_panel", "ours_not_in_corpus",
                                    "max_abs_difference")} if c else {})}, indent=2))
    return 0 if passed in (True, None) and not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
