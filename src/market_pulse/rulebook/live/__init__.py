"""Live path: kernels and the portfolio engine whose outputs can reach the order sheet.

Every module in this package declares LIVE_INPUTS, the registry ids of the lenses it uses, and every one of
them must have role LIVE. Modules here may import the core (market_pulse.rulebook.*) and existing tested
kernels outside the rulebook, but never market_pulse.rulebook.lenses or market_pulse.rulebook.challengers.
"""

LIVE_INPUTS = ()
