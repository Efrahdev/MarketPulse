"""Sector rotation and momentum intelligence (the eight-layer architecture of 7 Dec 2026).

The dashboard is a consumer of this package's published snapshots, never a producer: every score is
computed here, in a background thread at `snapshot` priority (admission.py), and the API only serves
what was published.

Layers and modules (dependencies only point downwards; compute.check_graph proves the graph has no loop):

    L1 data foundation      reference.py (identity, taxonomy, price adjustments), universe.py (membership)
                            availability.py (point-in-time rules), quality.py (validation, coverage)
                            panel.py (point-in-time daily panel), intraday.py (provisional intraday row)
    L2 benchmarks           benchmarks.py (equal-weight, liquidity-weighted, leave-one-out, beta)
    L3 stock features       features.py (registry + calculations), normalisation.py
    L4 aggregation          aggregation.py (sufficient statistics, breadth, N_eff, contributions)
    L5 scores and rotation  scoring.py (M, E, P, Q, R, C), rotation.py (states, signals, reason codes),
                            modules.py (propagation, resilience, migration, divergence, themes, regime)
    L6 context and stocks   institutional.py (FPI files dropped by hand), opportunities.py (setups, gates)
    L7 snapshot store       snapshots.py (immutable generations, atomic publication, corrections)
    L8 serving              api.py (in-memory replies), web/static/rotation (the /rotation page)
       orchestration        compute.py (one calculation, explicit graph), engine.py (thread, both clocks)
       research             research.py (replay, forward returns, model comparison, ablation)
       settings             settings.py (config/rotation_model.json, model version = name + settings hash)

Numerical functions take arrays and return arrays: no database, HTTP or page code inside them, so the
live engine and historical research run the same calculation.
"""

import warnings as _warnings

# All-missing windows are expected here (a missing value stays NaN = unavailable); numpy's notices about them
# would only fill the server log. Limited to this package's modules.
_warnings.filterwarnings("ignore", category=RuntimeWarning, module=r"market_pulse\.intelligence\.")
