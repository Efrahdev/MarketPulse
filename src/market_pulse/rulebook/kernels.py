"""Bridge from the rulebook's point-in-time panel to the audited Phase 1-4 research kernels.

The rulebook does not re-implement any formula that already exists, audited, in `market_pulse.intelligence`.
This module only builds the inputs those kernels expect, from a `rulebook.pit.Panel`, and runs them in order:

    universe.membership        Phase eligibility (valid close, price >= Rs 20, prior-20 median traded value
                               >= Rs 5 crore with >= 6 sessions, >= 6 sessions of history, tracked)
    stock_leadership.compute   leave-one-out market, sector, industry and peer benchmarks; H5/H20/H60 logs
    stock_ranking.compute      robust horizon scores (1.4826 x prior-60 MAD x sqrt(h)) and midrank percentiles
    conditional_return.compute prior-90 fit r = a + b_m m + b_p p, expected return and residual
    conditional_resilience.daily  stress flags, expected-loss days and residual Z

Phase eligibility is not the rulebook universe (R2, `rulebook.universe`): it decides which stocks form the
benchmarks and cohorts; R2 decides which of them may be bought.

Reference data. The engine has no dated record of which stocks were tracked, or of their sector, before the
day membership capture began. Until such a record exists every row is built from today's configuration and
marked "assumed" (survivorship: stocks that left the coverage are missing from history). The provenance is
returned and must be reported with any historical result.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..intelligence import (conditional_resilience, conditional_return, stock_leadership, stock_ranking,
                            universe as phase_universe)
from ..intelligence.benchmarks import slug
from ..intelligence.temporal_groups import TemporalGroups, known

LEVELS = (("sector", "sector"), ("industry", "industry"))


@dataclass(frozen=True)
class Reference:
    """Who was tracked, and their classification, on each panel row.

    tracked:        [T, N] int8, 1 tracked, 0 not tracked, -1 unknown
    classification: one {symbol: Classification} per row (or a single mapping used for every row)
    provenance:     [T] 'verified' | 'assumed' | 'unknown'
    """
    tracked: np.ndarray
    classification: tuple
    provenance: np.ndarray


def assumed_reference(panel, members=None, classification=None) -> Reference:
    """Today's configured coverage and taxonomy applied to every row, marked 'assumed'.

    A column is tracked on a row when the symbol it traded under that day (or, on a day it did not trade, its
    latest symbol) is in today's coverage."""
    if members is None or classification is None:
        from ..intelligence import reference
        members = members if members is not None else reference.configured_universe()
        classification = classification if classification is not None else reference.taxonomy()
    members = frozenset(members)
    names = _row_symbols(panel)
    tracked = np.vectorize(lambda s: 1 if s in members else 0, otypes=[np.int8])(names) if names.size else \
        np.zeros(names.shape, np.int8)
    return Reference(tracked, (classification,) * panel.T, np.full(panel.T, "assumed"))


def _row_symbols(panel):
    """[T, N] symbol per row: the traded symbol, or the column's nearest known symbol."""
    sym = np.array(panel.symbol, dtype=object)
    latest = [next((s for s in reversed(sym[:, j]) if s), None) for j in range(panel.N)]
    out = sym.copy()
    for j in range(panel.N):
        last = None
        for t in range(panel.T):
            if sym[t, j]:
                last = sym[t, j]
            out[t, j] = sym[t, j] or last or latest[j] or ""
    return out


def groups(panel, ref: Reference) -> dict:
    """TemporalGroups for sector and industry on the panel's axes. A finer level needs its parent known."""
    names = _row_symbols(panel)
    T, N = panel.T, panel.N
    if ref.tracked.shape != (T, N) or len(ref.classification) != T or ref.provenance.shape != (T,):
        raise ValueError("reference axes do not match the panel")
    rows = {level: [dict() for _ in range(T)] for level, _ in LEVELS}
    labels = {level: set() for level, _ in LEVELS}
    for t in range(T):
        mapping = ref.classification[t]
        for j in range(N):
            if ref.tracked[t, j] != 1:
                continue
            cls = mapping.get(names[t, j])
            if cls is None:
                continue
            for level, attr in LEVELS:
                value = getattr(cls, attr)
                if not known(value):
                    break
                rows[level][t].setdefault(value, []).append(j)
                labels[level].add(value)
    out = {}
    for level, _ in LEVELS:
        ordered = tuple(sorted(labels[level]))
        ids = tuple(f"{level}:{slug(n)}" for n in ordered)
        if len(set(ids)) != len(ids):
            raise ValueError(f"group id collision at {level}")
        pos = {n: g for g, n in enumerate(ordered)}
        matrix = np.zeros((T, len(ordered), N), dtype=bool)
        for t, mapping in enumerate(rows[level]):
            for name, cols in mapping.items():
                matrix[t, pos[name], cols] = True
        matrix.setflags(write=False)
        out[level] = TemporalGroups(level, ids, ordered, matrix, tuple({} for _ in range(T)))
    return out


class _PhasePanel:
    """The three attributes `intelligence.universe.membership` reads."""

    def __init__(self, panel):
        self.close = panel.raw["close"]
        self.turnover = panel.raw["turnover"]
        self.provisional = False


def phase_eligibility(panel, ref: Reference, settings=None):
    """(eligible [T, N], reason [T, N], median traded value [T, N]) from the audited Phase L1 rule."""
    valid = np.isfinite(panel.raw["close"]) & (panel.raw["close"] > 0)
    tracked = ref.tracked.copy()
    tracked[ref.provenance == "unknown", :] = -1
    return phase_universe.membership(_PhasePanel(panel), valid, settings, tracked=tracked)


def accepted_returns(panel):
    """One-session simple returns the kernels may use: finite and above -100%, else NaN."""
    r = np.array(panel.ret, dtype=float)
    r[~np.isfinite(r) | (r <= -1)] = np.nan
    return r


@dataclass
class KernelRun:
    panel: object
    reference: Reference
    eligible: np.ndarray
    reason: np.ndarray
    median_traded_value: np.ndarray
    groups: dict
    relative: dict            # stock_leadership.compute output
    ranking: dict             # stock_ranking.compute output
    conditional: dict         # conditional_return.compute output
    resilience: dict          # conditional_resilience.daily output

    @property
    def provenance(self):
        return self.reference.provenance


def run(panel, ref: Reference | None = None, settings=None, *, min_peers=3) -> KernelRun:
    """Every audited kernel on the panel's completed sessions, oldest row first."""
    ref = ref or assumed_reference(panel)
    eligible, reason, mtv = phase_eligibility(panel, ref, settings)
    g = groups(panel, ref)
    r = accepted_returns(panel)
    rel = stock_leadership.compute(r, eligible, g["industry"], g["sector"],
                                   provenance=ref.provenance, min_peers=min_peers)
    ranking = stock_ranking.compute(rel)
    cond = conditional_return.compute(r, rel)
    res = conditional_resilience.daily(cond["residual"], rel["market"].benchmark, rel["peer"].benchmark,
                                       cond["expected"], rel["peer"].identity, rel["eligible"])
    return KernelRun(panel, ref, eligible, reason, mtv, g, rel, ranking, cond, res)
