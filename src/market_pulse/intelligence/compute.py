"""The calculation graph (20): one pure function from point-in-time inputs to every layer's output.

The live engine (engine.py) and the research replay (research.py) both call `run`, so a replayed session
uses exactly the functions the live snapshot used. Nodes run in the declared order; `check_graph` proves
the declaration has no loop and that no group-level node reads a selection feature.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
import time

import numpy as np

from market_pulse.admission import ADMISSION

from . import (aggregation, availability, benchmarks, features, panel as panel_mod, quality, reference,
               rotation, scoring, universe)
from .settings import model, version

GRAPH = {
    "inputs": (),
    "quality": ("inputs",),
    "universe": ("quality",),
    "benchmarks": ("universe", "inputs"),
    "features": ("benchmarks", "universe"),
    "stock_discovery_scores": ("features",),
    "group_evidence": ("stock_discovery_scores", "benchmarks"),
    "group_scores": ("group_evidence",),
    "states": ("group_scores", "group_evidence"),
    "signals": ("states", "group_scores"),
    "stock_selection_scores": ("features", "stock_discovery_scores"),
    "opportunities": ("stock_selection_scores", "group_scores"),
    "modules": ("group_evidence", "features", "benchmarks"),
    "institutional": ("inputs", "group_evidence"),
    "snapshot": ("opportunities", "signals", "states", "modules", "institutional"),
}
# what each group-level node may read from the stock layer (discovery only: see features.REGISTRY roles)
GROUP_READS = ("rs_market_5", "rs_market_20", "acceleration", "abs_ret_20", "rel_breakout_20",
               "directional_volume_10", "directional_delivery_5", "price_oi_alignment_5",
               "participation_persistence_10", "turnover_migration")


def check_graph(graph=GRAPH):
    """Topological order of the graph; raises ValueError on a loop or on a group node reading selection data."""
    order, state = [], {}

    def visit(node, trail=()):
        if state.get(node) == "done":
            return
        if state.get(node) == "active":
            raise ValueError("calculation loop: " + " -> ".join(trail + (node,)))
        state[node] = "active"
        for dep in graph[node]:
            visit(dep, trail + (node,))
        state[node] = "done"
        order.append(node)
    for node in graph:
        visit(node)
    roles = {k: s.role for k, s in features.REGISTRY.items()}
    leaked = [k for k in GROUP_READS if roles.get(k) != "discovery"]
    if leaked:
        raise ValueError(f"group evidence reads non-discovery features: {leaked}")
    return order


@dataclass
class Inputs:
    panel: object
    classification: dict
    assumed: list
    adjustments: list
    session: date
    clock: str                  # daily | intraday
    decision_time: datetime
    intraday_coverage: dict | None = None


@dataclass
class Result:
    inputs: Inputs
    valid: np.ndarray
    coverage: list
    issues: list
    eligible: np.ndarray
    reason: np.ndarray
    median_turnover: np.ndarray
    groups: dict
    bench: object
    feats: object
    stock: dict
    stock_cals: dict
    evidence: dict              # level -> Evidence (market, macro, sector, industry)
    group: dict                 # level -> scores
    group_cals: dict
    states: dict                # level -> (confirmed, candidate, since)
    signals: dict               # level -> [Signal]
    preliminary: list
    timings: dict = field(default_factory=dict)
    model_version: str = ""


def load_inputs(conn, session: date, clock="daily", as_of: datetime | None = None, intraday_row=None, base=None):
    """Point-in-time inputs for a daily snapshot of `session` (decided at the next open), or an intraday
    reading during `session` at `as_of` (completed sessions before it, plus the provisional row).
    `intraday_row(conn, panel, session, as_of)` -> (values, rvol, coverage) | None (intraday.provisional_row).
    `base`: the daily panel of the previous session, already in memory (the engine's); used for an intraday
    reading instead of reading the same completed sessions again (it is never changed: rows are copied)."""
    symbols = list(reference.configured_universe())
    if clock == "daily":
        decision = availability.daily_decision_time(session)
        panel = panel_mod.load_daily(conn, symbols, session, decision)
        coverage = None
    else:
        decision = as_of
        previous = availability.previous_session(session)
        if base is not None and base.sessions and base.sessions[-1] == previous and list(base.symbols) == symbols \
                and not base.provisional:
            panel = base
        else:
            panel = panel_mod.load_daily(conn, symbols, previous, as_of)
        row = intraday_row(conn, panel, session, as_of) if intraday_row else None
        if row is None:
            raise LookupError("no completed 15-minute slot yet")
        values, rvol, coverage = row
        panel = panel_mod.with_provisional_row(panel, session, as_of, values, rvol)
    classification, assumed = reference.classification_as_of(conn, session) \
        if reference.has_table(conn, "intel", "classification_history") else (reference.taxonomy(), [])
    adjustments = []
    if reference.has_table(conn, "intel", "price_adjustment"):
        adjustments = [(s, d) for s, d in conn.execute(
            "SELECT symbol, ex_date FROM intel.price_adjustment").fetchall()]
    return Inputs(panel, classification, assumed, adjustments, session, clock, decision, coverage)


def _reusable(previous, panel, settings):
    """A daily result whose sessions are exactly this panel's completed rows (same model)."""
    return (previous is not None and panel.provisional and previous.model_version == version(settings)
            and list(previous.inputs.panel.sessions) == list(panel.sessions[:-1])
            and list(previous.inputs.panel.symbols) == list(panel.symbols))


def _graft(new, old):
    """Rows 0..T-2 of every [T, ...] array in `new` come from `old` (same inputs, so the same values:
    every feature is causal and each row is calibrated on earlier rows only; parity is tested)."""
    for key, value in new.items():
        if isinstance(value, np.ndarray) and key in old and isinstance(old[key], np.ndarray) \
                and value.shape[1:] == old[key].shape[1:] and value.shape[0] == old[key].shape[0] + 1:
            value[:-1] = old[key]
        elif isinstance(value, dict) and isinstance(old.get(key), dict):
            _graft(value, old[key])


def run(inputs: Inputs, settings=None, rows=None, reuse=None):
    """Every layer for every row (rows=None) or only the rows listed (scores; features are always whole).

    `reuse`: the daily Result of the previous session. For an intraday reading only the provisional row is
    scored and the earlier rows are taken from it (incremental; tests compare it with a full run)."""
    settings = settings or model()
    incremental = _reusable(reuse, inputs.panel, settings) and inputs.classification == reuse.inputs.classification
    if incremental:
        rows = [inputs.panel.T - 1]
    check_graph()
    t0 = time.perf_counter()
    timings = {}

    def lap(name):
        nonlocal t0
        now = time.perf_counter()
        timings[name] = round((now - t0) * 1000, 1)
        ADMISSION.pause()  # inside the engine: let a user's request run first (no-op elsewhere)
        t0 = time.perf_counter()
    p = inputs.panel
    valid, coverage, issues = quality.panel_checks(p, inputs.adjustments)
    eligible, reason, median_turnover = universe.membership(p, valid, settings)
    lap("quality_universe")
    groups = benchmarks.build_groups(p.symbols, inputs.classification)
    bench = benchmarks.compute(p, eligible, median_turnover, groups, settings)
    lap("benchmarks")
    feats = features.compute(p, bench, eligible, median_turnover, settings)
    lap("features")
    stock, stock_cals = scoring.stock_scores(p, feats, eligible, median_turnover, settings, rows)
    if incremental:
        _graft(stock, reuse.stock)
        for fid, cals in reuse.stock_cals.items():
            stock_cals[fid] = {**cals, **stock_cals.get(fid, {})}
    lap("stock_scores")
    levels = {"market": aggregation.market_groups(p.N), **groups}
    evidence = {name: aggregation.build(name, g, p, bench, feats, stock, eligible) for name, g in levels.items()}
    # sector intensity on an equal-industry basis, reported beside the equal-stock one (worked example 12)
    ind, sec = evidence["industry"], evidence["sector"]
    eq_ind = np.full(sec.values["intensity"].shape, np.nan)
    for g, gid in enumerate(sec.ids):
        kids = [k for k, i in enumerate(ind.ids) if ind.parent.get(i) == gid]
        if kids:
            with np.errstate(invalid="ignore"):
                block = ind.values["intensity"][:, kids]
                has = (~np.isnan(block)).any(axis=1)
                eq_ind[has, g] = np.nanmean(block[has], axis=1)
    sec.values["intensity_equal_industry"] = eq_ind
    lap("group_evidence")
    group, group_cals, states, sigs, prelim = {}, {}, {}, {}, []
    for name, ev in evidence.items():
        group[name], group_cals[name] = scoring.group_scores(ev, p.provisional, settings, rows)
        if incremental:
            _graft(group[name], reuse.group[name])
        states[name] = rotation.path(group[name], ev, p.provisional, settings)
        if name in ("sector", "industry", "macro"):
            sigs[name], pre = rotation.signals(group[name], ev, states[name][0], p.provisional, settings)
            prelim.extend(pre)
    lap("group_scores_states_signals")
    timings["total"] = round(sum(v for k, v in timings.items()), 1)
    timings["incremental"] = incremental
    return Result(inputs, valid, coverage, issues, eligible, reason, median_turnover, groups, bench, feats,
                  stock, stock_cals, evidence, group, group_cals, states, sigs, prelim, timings,
                  version(settings))
