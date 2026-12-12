"""Lanes, never-bought states, fresh or persistent, and the R3 ranked list (rulebook section 2 and R3).

  lane A   R+ and L+
  lane B   R+, L known not positive
  lane C   R+, L not yet measurable
  never bought (watch list and control books):
           "L+R-" leaders without resilience, "L+R?" leaders whose resilience cannot be measured yet,
           "neither" (both known, neither positive)

Fresh: R+ today from a known non-positive R state on the previous session (the newly emerging case).
Persistent: R+ on the previous session too. R+ today after an unknown or ineligible previous state is
"from_unknown" (neither; logged). Fresh entries get no bonus and no penalty.

Rank (R3): lanes A to C together by H40 score, highest first; ties to the higher 20-day median traded value;
any remaining tie by security id so the list is reproducible. Lane, sector quadrant and positioning scores do
not change the live rank.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import numpy as np

from . import leadership as L, resilience as R

LIVE_INPUTS = ("stock.lanes", "stock.leadership_h20", "stock.resilience_h40")

CATEGORIES = ("both_positive", "r_only", "l_only", "neither", "r_positive_l_unknown", "l_positive_r_unknown",
              "otherwise_unavailable", "ineligible")

# Thesis C05: the accepted Phase 5 panel (229 sessions x 220 stocks, frozen fingerprint
# 22eac2be98892971ebeccac01b309ef9f1c7c62f3a5e213d9a2d83ae4ad2bfd6). A rebuild on the same data must give these.
C05_PANEL = dict(both_positive=843, r_only=2421, l_only=400, neither=2772, r_positive_l_unknown=529,
                 l_positive_r_unknown=3774, otherwise_unavailable=37791, ineligible=1850)
C05_LATEST = dict(both_positive=27, r_only=63, l_only=12, neither=74, r_positive_l_unknown=17,
                  l_positive_r_unknown=1, otherwise_unavailable=24, ineligible=2)


def category(l_state, r_state) -> np.ndarray:
    """[T, N] C05 category of every cell."""
    lp, ln = l_state == L.POSITIVE, l_state == L.NOT_POSITIVE
    rp, rn = r_state == R.POSITIVE, r_state == R.NOT_POSITIVE
    lk, rk = lp | ln, rp | rn
    inel = (l_state == L.INELIGIBLE) | (r_state == R.INELIGIBLE)
    return np.select(
        [inel, lp & rp, rp & ln, lp & rn, ln & rn, rp & ~lk, lp & ~rk],
        ["ineligible", "both_positive", "r_only", "l_only", "neither", "r_positive_l_unknown",
         "l_positive_r_unknown"], default="otherwise_unavailable").astype(object)


def lane(cat) -> np.ndarray:
    return np.select([cat == "both_positive", cat == "r_only", cat == "r_positive_l_unknown",
                      cat == "l_only", cat == "l_positive_r_unknown", cat == "neither"],
                     ["A", "B", "C", "L+R-", "L+R?", "neither"], default=None).astype(object)


def freshness(r_state) -> np.ndarray:
    out = np.full(r_state.shape, None, dtype=object)
    pos = r_state == R.POSITIVE
    out[pos] = "from_unknown"
    prev = r_state[:-1]
    today = pos[1:]
    out[1:][today & (prev == R.POSITIVE)] = "persistent"
    out[1:][today & (prev == R.NOT_POSITIVE)] = "fresh"
    return out


def counts(cat, rows=None) -> dict:
    c = Counter((cat if rows is None else cat[rows]).ravel().tolist())
    return {k: int(c.get(k, 0)) for k in CATEGORIES}


def reconcile(found: dict, target: dict) -> dict:
    """{category: (found, target, difference)} for every category that differs."""
    return {k: (found[k], target[k], found[k] - target[k]) for k in CATEGORIES if found[k] != target[k]}


@dataclass(frozen=True, slots=True)
class Candidate:
    rank: int
    security_id: str
    symbol: str
    lane: str
    fresh: str
    h40_score: float
    median_traded_value: float
    episodes: int


@dataclass
class Lanes:
    category: np.ndarray
    lane: np.ndarray
    fresh: np.ndarray


def classify(l: L.Leadership, r: R.Resilience) -> Lanes:
    cat = category(l.state, r.state)
    return Lanes(cat, lane(cat), freshness(r.state))


def ranked(lanes: Lanes, r: R.Resilience, t: int, ids, symbols, mtv) -> list[Candidate]:
    """The R3 ranked list for the evening of row t (lanes A to C only)."""
    cols = [j for j in range(len(ids)) if lanes.lane[t, j] in ("A", "B", "C")]
    def key(j):
        m = mtv[t, j]
        return (-r.score[t, j], -(m if np.isfinite(m) else -np.inf), ids[j])
    out = []
    for k, j in enumerate(sorted(cols, key=key), start=1):
        out.append(Candidate(k, ids[j], symbols[t, j], lanes.lane[t, j], lanes.fresh[t, j],
                             float(r.score[t, j]), float(mtv[t, j]), int(r.episodes[t, j])))
    return out
