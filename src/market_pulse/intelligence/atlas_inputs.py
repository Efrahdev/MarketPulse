"""Forward Atlas inputs from the app's own stored data (read-only; called by the engine or on an immutable copy).

What the canonical kernels need, and where each comes from here:
  sessions      the analytical daily calendar through `session`, each usable at its decision time
                (`compute.load_inputs(..., reference_mode="temporal")`: regular sessions only)
  returns       validated analytical returns, not the reported prevClose panel return
                (`validated_returns.load_research` with the explicit corporate-action register, so a share
                adjustment such as TECHM 30 Nov 2026 is applied exactly once and checked against raw prices)
  membership    the dated reference timeline: the membership observation in force at each session close;
                before the first observation, today's capture marked "assumed" (never "verified")
  eligibility   the audited Phase L1 rule (`universe.membership`): valid positive close, liquidity and history,
                tracked on that row (unknown membership is -1, never treated as excluded)
  groups        sector and industry of each row from the same timeline (`temporal_groups.build`)

Nothing is written. The minute universe is not consulted: the map is a daily map.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import atlas

REGISTER = Path(__file__).resolve().parents[3] / "config" / "quant_corporate_actions_2026_research.json"
PROCEDURE = "atlas-inputs/1: temporal reference + validated returns + Phase L1 eligibility"


def _labels(groups, level, T, N):
    tg = groups[level]
    out = np.full((T, N), "", dtype=object)
    m = np.asarray(tg.matrix)
    for g, gid in enumerate(tg.ids):
        out[m[:, g, :]] = gid
    return out


def _names(groups, level):
    tg = groups[level]
    return {gid: str(name) for gid, name in zip(tg.ids, tg.names)}


def from_database(conn, session, *, assumed=None, register: Path = REGISTER, settings=None) -> atlas.MathInputs:
    from . import compute, temporal_groups, universe, validated_returns
    from .corporate_actions import Registry

    inputs = compute.load_inputs(conn, session, reference_mode="temporal", assumed_reference=assumed)
    p, tl = inputs.panel, inputs.reference_timeline
    v = validated_returns.load_research(conn, p, allow_unverified_history=True,
                                        corporate_actions=Registry.load(register))
    if tuple(v.sessions) != tuple(p.sessions) or tuple(v.symbols) != tuple(p.symbols):
        raise ValueError("validated returns axis does not match the panel")
    returns = np.array(v.analytical, dtype=float)

    tracked = np.array(tl.membership, dtype=np.int8)
    prov = tuple(str(x) for x in tl.provenance)
    tracked[np.asarray(prov) == "unknown", :] = -1
    close = np.asarray(p.close, dtype=float)
    valid = np.isfinite(close) & (close > 0)
    eligible, _reason, _mtv = universe.membership(p, valid, settings, tracked=tracked)

    groups = temporal_groups.build(tl)
    T, N = returns.shape
    sector, industry = _labels(groups, "sector", T, N), _labels(groups, "industry", T, N)
    sessions, symbols = tuple(p.sessions), tuple(p.symbols)
    return atlas.MathInputs(sessions, symbols, returns, np.asarray(eligible, bool), sector, industry, prov,
                            _names(groups, "sector"), PROCEDURE,
                            atlas.fingerprint(sessions, symbols, returns, eligible, sector, industry, prov)
                            + ":" + v.fingerprint[:16])


def effective_time(session):
    """When a daily freeze may first be used: the next open after its end-of-day file (existing rule)."""
    from . import availability
    return availability.daily_decision_time(session)
