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

from market_pulse import price_kernel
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
    reference_timeline: object | None = None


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



def _load_temporal_daily(conn, session, assumed_reference=None):
    """Research-only completed daily inputs.

    Reference membership is resolved at each standard session close.
    EOD price reports retain the existing next-open availability rule.
    No implicit reconstruction from today's configuration.
    """
    from . import membership_history as history
    from . import reference_timeline

    decision = availability.daily_decision_time(session)

    sessions = tuple(availability.usable_eod_sessions(
        panel_mod.sessions_through(conn, session), decision
    ))

    if not sessions:
        raise LookupError("No completed daily sessions")

    session_types = dict(conn.execute(
        "SELECT trade_date, session_type FROM ref.trading_day"
    ).fetchall())

    for day in sessions:
        kind = str(session_types.get(day, "")).strip().lower()

        if kind not in ("regular", "normal"):
            raise ValueError(
                f"Unsupported reference session clock: {day} ({kind})"
            )

    decisions = tuple(
        availability.at(day, availability.time(15, 30))
        for day in sessions
    )

    observations = (
        history.load(conn)
        if reference.has_table(
            conn, "intel", "reference_observation"
        )
        else ()
    )

    timeline = reference_timeline.build(
        decisions, observations, assumed=assumed_reference
    )

    if not timeline.symbols:
        raise LookupError(
            "No reference members known at the selected cut-offs"
        )

    panel = panel_mod.load_daily(
        conn, list(timeline.symbols), session, decision
    )

    if tuple(panel.sessions) != sessions:
        raise ValueError("Temporal loader session axis mismatch")

    if tuple(panel.symbols) != timeline.symbols:
        raise ValueError("Temporal loader stock axis mismatch")

    classification = dict(timeline.classifications[-1])

    assumed = (
        list(classification)
        if timeline.provenance[-1] == "assumed"
        else []
    )

    adjustments = price_kernel.recorded_days(session)

    if reference.has_table(conn, "intel", "price_adjustment"):
        adjustments += conn.execute(
            "SELECT symbol, ex_date FROM intel.price_adjustment "
            "WHERE ex_date <= ?", [session]
        ).fetchall()

    return Inputs(
        panel, classification, assumed, adjustments,
        session, "daily", decision, None, timeline
    )


def load_inputs(conn, session: date, clock="daily", as_of: datetime | None = None, intraday_row=None, base=None, *, reference_mode="legacy", assumed_reference=None):
    """Point-in-time inputs for a daily snapshot of `session` (decided at the next open), or an intraday
    reading during `session` at `as_of` (completed sessions before it, plus the provisional row).
    `intraday_row(conn, panel, session, as_of)` -> (values, rvol, coverage) | None (intraday.provisional_row).
    `base`: the daily panel of the previous session, already in memory (the engine's); used for an intraday
    reading instead of reading the same completed sessions again (it is never changed: rows are copied)."""
    if reference_mode not in ("legacy", "temporal"):
        raise ValueError("Unknown reference mode")

    if reference_mode == "temporal":
        if clock != "daily" or as_of is not None or base is not None or intraday_row is not None:
            raise ValueError(
                "Temporal reference loader supports completed daily replay only"
            )

        return _load_temporal_daily(
            conn, session, assumed_reference
        )

    if assumed_reference is not None:
        raise ValueError("Explicit assumption requires temporal mode")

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
    adjustments = price_kernel.recorded_days(session)  # the register's actions and verified extremes
    if reference.has_table(conn, "intel", "price_adjustment"):
        adjustments += [(s, d) for s, d in conn.execute(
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
    timeline = inputs.reference_timeline

    incremental = (
        timeline is None
        and (reuse is None or reuse.inputs.reference_timeline is None)
        and _reusable(reuse, inputs.panel, settings)
        and inputs.classification == reuse.inputs.classification
    )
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
    valid, coverage, issues = (
        quality.panel_checks(p, inputs.adjustments)
        if timeline is None
        else quality.panel_checks(
            p, inputs.adjustments, tracked=timeline.included
        )
    )
    if timeline is None:
        eligible, reason, median_turnover = universe.membership(
            p, valid, settings
        )
    else:
        if p.provisional or inputs.clock != "daily":
            raise ValueError(
                "Temporal reference integration currently supports completed daily replay only"
            )

        if rows is not None or reuse is not None:
            raise ValueError(
                "Temporal reference integration requires a full calculation"
            )

        if tuple(p.symbols) != timeline.symbols:
            raise ValueError("Historical reference symbol axis mismatch")

        if timeline.membership.shape != (p.T, p.N):
            raise ValueError("Historical reference session axis mismatch")

        # This isolated experiment uses standard NSE closing observations.
        # Daily decision-time and intraday clocks are migrated separately.
        from datetime import time as session_time, timedelta, timezone

        ist = timezone(timedelta(hours=5, minutes=30))

        expected_decisions = tuple(
            datetime.combine(day, session_time(15, 30), tzinfo=ist)
            for day in p.sessions
        )

        if timeline.decisions != expected_decisions:
            raise ValueError("Expected session-close reference observations")

        eligible, reason, median_turnover = universe.membership(
            p, valid, settings, tracked=timeline.membership
        )

    lap("quality_universe")

    if timeline is None:
        groups = benchmarks.build_groups(p.symbols, inputs.classification)
    else:
        from . import temporal_groups
        groups = temporal_groups.build(timeline)

    bench = benchmarks.compute(
        p, eligible, median_turnover, groups, settings
    )
    lap("benchmarks")
    feats = features.compute(p, bench, eligible, median_turnover, settings)
    lap("features")
    stock, stock_cals = scoring.stock_scores(p, feats, eligible, median_turnover, settings, rows)
    if incremental:
        _graft(stock, reuse.stock)
        for fid, cals in reuse.stock_cals.items():
            stock_cals[fid] = {**cals, **stock_cals.get(fid, {})}
    lap("stock_scores")
    if timeline is None:
        market_groups = aggregation.market_groups(p.N)
    else:
        market_matrix = timeline.included[:, None, :]
        market_matrix.setflags(write=False)

        market_groups = temporal_groups.TemporalGroups(
            "market",
            ("market:universe",),
            ("Tracked universe",),
            market_matrix,
            tuple({} for _ in range(p.T))
        )

    levels = {"market": market_groups, **groups}
    evidence = {name: aggregation.build(name, g, p, bench, feats, stock, eligible) for name, g in levels.items()}
    # sector intensity on an equal-industry basis, reported beside the equal-stock one (worked example 12)
    ind, sec = evidence["industry"], evidence["sector"]
    eq_ind = np.full(sec.values["intensity"].shape, np.nan)
    if timeline is None:
        for g, gid in enumerate(sec.ids):
            kids = [
                k for k, i in enumerate(ind.ids)
                if ind.parent.get(i) == gid
            ]
            if kids:
                with np.errstate(invalid="ignore"):
                    block = ind.values["intensity"][:, kids]
                    has = (~np.isnan(block)).any(axis=1)
                    eq_ind[has, g] = np.nanmean(block[has], axis=1)
    else:
        for t in range(p.T):
            parents = ind.parent_at(t)
            for g, gid in enumerate(sec.ids):
                kids = [
                    k for k, i in enumerate(ind.ids)
                    if parents.get(i) == gid
                ]
                values = ind.values["intensity"][t, kids]
                values = values[np.isfinite(values)]
                if values.size:
                    eq_ind[t, g] = values.mean()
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
