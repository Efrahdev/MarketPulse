"""Rulebook v3.0 signal engine (build plan: "MarketPulse v3.0 signal engine: build plan", 12 Dec 2026).

Built step by step, one reviewed commit per step. This package computes, every night after the NSE files
publish, what rulebook v3.0 says: the tide, sector quadrants, stock leadership (L) and supported resilience
(R), the lanes, the positioning lenses, the challenger books and the frozen order sheet. Nothing here runs on
a dashboard request, and nothing here places orders.

Layout (imports only point the way shown; `fence.py` checks it and a test fails if it is broken):

    rulebook/            core shared by everything: measure.py (known or unknown values), hashing.py
                         (canonical JSON, SHA-256, model versions, the 23:59 IST freeze), registry.py (every
                         lens and its role), schema.py (the `rb` DuckDB schema), fence.py (the import fence)
    rulebook/live/       the only code the order sheet may depend on: lenses whose role is LIVE
    rulebook/lenses/     logged diagnostics and challenger inputs: never imported by live/
    rulebook/challengers/ paper books C1 to C10 and the controls: never imported by live/

Ground rules, in force for every module:
  1. Point in time: a value for session t uses only data frozen by 23:59 IST on t; every fitted parameter,
     scale or percentile uses sessions strictly before t unless the module says otherwise.
  2. Unknown is not zero: a value that cannot be computed is unknown with a reason, never 0 and never filled.
  3. Pure kernels: numerical functions take arrays and return arrays; no database, HTTP or page code inside.
  4. Logged lenses never decide trades: only LIVE lenses may reach live/.
"""
