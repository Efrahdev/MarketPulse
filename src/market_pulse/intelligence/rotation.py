"""L5 rotation lifecycle: group states with hysteresis, and the Watch -> Confirmed -> Active -> Invalidated
signal journal. Both are deterministic functions of the score history, so a replay of any past session
gives the same states and signals the live engine gave (snapshots record what was known at the time).

States (13.1; thresholds in config "states", provisional research rules, not calibrated):
  candidate on a session = the first that qualifies in priority order
      weakening    (confirmed state was accelerating or established; acceleration score below 35 and breadth
                    down more than 10 points over 5 sessions)
      accelerating (M >= 60, E >= 70, breadth >= 60%, positive relative acceleration)
      emerging     (M < 70, E >= 70, positive 5-session relative return, breadth up >= 10 points)
      established  (M >= 70, breadth >= 50%, persistence >= 55%)
      dormant      (M < 50, breadth < 50%, acceleration <= 0)
      neutral      (none qualifies)
  confirmed state = a candidate that held for `confirm_sessions` consecutive completed sessions; until then
  the previous confirmed state stays (hysteresis). Intraday readings give a provisional candidate only.

Signals (13.2; config "signals"):
  Watch        E >= watch_emergence and a positive 5-session relative return (may start intraday: shown as
               preliminary, journalled only from completed sessions)
  Confirmed    held `confirm_sessions` completed sessions with a positive 20-session relative return and
               breadth >= confirm_breadth on each, and M at least invalidate_momentum_below today
  Active       confirmed, and the confirmed state is accelerating or established
  Invalidated  M below invalidate_momentum_below once confirmed; a watch lapses when E stays below
               watch_lapse_emergence for 2 sessions or it is not confirmed within watch_expiry_sessions
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .settings import model

ORDER = ("weakening", "accelerating", "emerging", "established", "dormant")


def candidates(sc, ev, settings=None):
    """Candidate state per row and group (strings; weakening is resolved in `path`, needing history)."""
    settings = settings or model()
    st = settings["states"]
    v = ev.values
    M, E = sc["momentum"], sc["emergence"]
    B, bc = v["breadth_20"], v["breadth_change_5"]
    acc_s, acc = sc["acceleration"], v["acceleration"]
    pers, rs5 = v["persistence_20"], v["rs_5"]
    T, G = M.shape
    with np.errstate(invalid="ignore"):
        q = {
            "weakening": (acc_s < st["weakening"]["acceleration_score_below"]) &
                         (bc < st["weakening"]["breadth_change_pp_below"]),
            "accelerating": (M >= st["accelerating"]["momentum_at_least"]) &
                            (E >= st["accelerating"]["emergence_at_least"]) &
                            (B >= st["accelerating"]["breadth_at_least"]) & (acc > 0),
            "emerging": (M < st["emerging"]["momentum_below"]) & (E >= st["emerging"]["emergence_at_least"]) &
                        (rs5 > 0) & (bc >= st["emerging"]["breadth_expansion_pp_at_least"]),
            "established": (M >= st["established"]["momentum_at_least"]) &
                           (B >= st["established"]["breadth_at_least"]) &
                           (pers >= st["established"]["persistence_at_least"]),
            "dormant": (M < st["dormant"]["momentum_below"]) & (B < st["dormant"]["breadth_below"]) &
                       (acc <= st["dormant"]["acceleration_at_most"]),
        }
    missing = np.isnan(M) | np.isnan(E)
    return q, missing


def path(sc, ev, provisional=False, settings=None):
    """(confirmed [T][G], candidate [T][G], since [T][G] session index the confirmed state began)."""
    settings = settings or model()
    need = settings["states"]["confirm_sessions"]
    q, missing = candidates(sc, ev, settings)
    T, G = missing.shape
    confirmed = [[None] * G for _ in range(T)]
    candidate = [[None] * G for _ in range(T)]
    since = [[None] * G for _ in range(T)]
    for g in range(G):
        state, start, run_state, run = "unclassified", None, None, 0
        for t in range(T):
            if missing[t, g]:
                cand = "insufficient_data"
            else:
                cand = "neutral"
                for name in ORDER:
                    if name == "weakening" and state not in ("accelerating", "established"):
                        continue
                    if q[name][t, g]:
                        cand = name
                        break
            candidate[t][g] = cand
            last_row_provisional = provisional and t == T - 1
            if not last_row_provisional:
                run = run + 1 if cand == run_state else 1
                run_state = cand
                if cand != state and (run >= need or cand == "insufficient_data"):
                    state, start = cand, t - run + 1
            confirmed[t][g] = state
            since[t][g] = start
    return confirmed, candidate, since


@dataclass
class Signal:
    group_id: str
    level: str
    opened: int                    # row index
    status: str = "watch"
    confirmed: int | None = None
    activated: int | None = None
    closed: int | None = None
    reason: str = ""
    events: list = field(default_factory=list)   # (row, status, reason)
    evidence: dict = field(default_factory=dict)


def signals(sc, ev, confirmed_states, provisional=False, settings=None, through=None):
    """Signal episodes for every group of one level, from the completed sessions up to `through` (default:
    the last completed one), plus a preliminary watch on the provisional row, flagged."""
    settings = settings or model()
    cfg = settings["signals"]
    v = ev.values
    M, E = sc["momentum"], sc["emergence"]
    T, G = M.shape
    last_completed = T - 2 if provisional else T - 1
    if through is not None:
        last_completed = min(last_completed, through)
        provisional = provisional and through >= T - 1
    out, preliminary = [], []
    for g in range(G):
        open_signal = None
        lapse = 0
        for t in range(last_completed + 1):
            m, e = M[t, g], E[t, g]
            if np.isnan(m) or np.isnan(e):
                continue
            rs5, rs20, b = v["rs_5"][t, g], v["rs_20"][t, g], v["breadth_20"][t, g]
            if open_signal is None:
                if e >= cfg["watch_emergence"] and rs5 > 0:
                    open_signal = Signal(ev.ids[g], ev.level, t, evidence={
                        "emergence": round(float(e), 1), "momentum": round(float(m), 1),
                        "breadth_pct": round(100 * float(b), 1), "rs_5_pct": round(100 * float(rs5), 2)})
                    open_signal.events.append((t, "watch", "EMERGENCE_AT_LEAST_%d" % cfg["watch_emergence"]))
                    lapse = 0
                continue
            s = open_signal
            if s.status == "watch":
                lapse = lapse + 1 if e < cfg["watch_lapse_emergence"] else 0
                window = range(max(s.opened, t - cfg["confirm_sessions"] + 1), t + 1)
                held = (t - s.opened + 1 >= cfg["confirm_sessions"] and m >= cfg["invalidate_momentum_below"] and
                        all(v["rs_20"][k, g] > 0 and v["breadth_20"][k, g] >= cfg["confirm_breadth"] for k in window))
                if held:
                    s.status, s.confirmed = "confirmed", t
                    s.events.append((t, "confirmed", "RELATIVE_STRENGTH_AND_BREADTH_HELD"))
                elif lapse >= 2:
                    s.status, s.closed, s.reason = "invalidated", t, "EMERGENCE_LAPSED"
                elif t - s.opened >= cfg["watch_expiry_sessions"]:
                    s.status, s.closed, s.reason = "invalidated", t, "NOT_CONFIRMED_IN_TIME"
            if s.status in ("confirmed", "active"):
                if m < cfg["invalidate_momentum_below"]:
                    s.status, s.closed, s.reason = "invalidated", t, "MOMENTUM_BELOW_%d" % cfg["invalidate_momentum_below"]
                elif confirmed_states[t][g] == "weakening":
                    s.status, s.closed, s.reason = "invalidated", t, "STATE_WEAKENING"
                elif s.status == "confirmed" and confirmed_states[t][g] in ("accelerating", "established"):
                    s.status, s.activated = "active", t
                    s.events.append((t, "active", "STATE_" + confirmed_states[t][g].upper()))
            if s.status == "invalidated":
                s.events.append((t, "invalidated", s.reason))
                out.append(s)
                open_signal = None
        if open_signal is not None:
            out.append(open_signal)
        if provisional and T:
            t = T - 1
            e, rs5 = E[t, g], v["rs_5"][t, g]
            has_open = open_signal is not None
            if not has_open and not np.isnan(e) and e >= cfg["watch_emergence"] and rs5 > 0:
                preliminary.append({"group_id": ev.ids[g], "level": ev.level, "emergence": round(float(e), 1),
                                    "status": "preliminary_watch"})
    return out, preliminary


def reason_codes(sc, ev, g, t):
    """Deterministic reason codes from the recorded evidence of group g at row t."""
    v = ev.values
    codes = []

    def val(name, source=v):
        x = source[name][t, g]
        return None if np.isnan(x) else float(x)
    acc, bc, rs20 = val("acceleration"), val("breadth_change_5"), val("rs_20")
    b, div, cov = val("breadth_20"), val("diversity"), val("coverage")
    p = val("participation", sc)
    if acc is not None:
        codes.append("RELATIVE_ACCELERATION_POSITIVE" if acc > 0 else "RELATIVE_ACCELERATION_NEGATIVE")
    if bc is not None:
        if bc >= 10:
            codes.append("BREADTH_EXPANDING")
        elif bc <= -10:
            codes.append("BREADTH_CONTRACTING")
    if rs20 is not None:
        codes.append("RELATIVE_STRENGTH_POSITIVE" if rs20 > 0 else "RELATIVE_STRENGTH_NEGATIVE")
    if b is not None and b >= 0.6:
        codes.append("BREADTH_BROAD")
    if p is not None:
        if p >= 60:
            codes.append("PARTICIPATION_CONFIRMING")
        elif p <= 40:
            codes.append("PARTICIPATION_OPPOSING")
    if div is not None and rs20 is not None and rs20 > 0 and div < 0.25:
        codes.append("LEADERSHIP_CONCENTRATED")
    if cov is not None and cov < 0.8:
        codes.append("LOW_COVERAGE")
    if sc["thin"][t, g]:
        codes.append("THIN_GROUP")
    return codes
