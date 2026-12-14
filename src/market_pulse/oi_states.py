"""The four daily price-OI states, named by what the data shows (tracker item 20).

A day's futures reading is only two signs: did the price rise or fall, and did open interest rise or fall. The
usual trader words ("long build-up", "short covering" ...) claim to know who traded, which the data cannot
show: every new contract has a buyer and a seller. So code, the database and the API use the neutral names
below, and the trader words appear only as display labels on the pages.

    price up,   OI up    price_up_oi_up       label "Long build-up"
    price down, OI up    price_down_oi_up     label "Short build-up"
    price up,   OI down  price_up_oi_down     label "Short covering"
    price down, OI down  price_down_oi_down   label "Long unwinding"

A flat price or flat OI is no state (None).
"""
from __future__ import annotations

PRICE_UP_OI_UP = "price_up_oi_up"
PRICE_DOWN_OI_UP = "price_down_oi_up"
PRICE_UP_OI_DOWN = "price_up_oi_down"
PRICE_DOWN_OI_DOWN = "price_down_oi_down"

STATES = (PRICE_UP_OI_UP, PRICE_DOWN_OI_UP, PRICE_UP_OI_DOWN, PRICE_DOWN_OI_DOWN)

# display labels only: never a key, column or API field
LABEL = {PRICE_UP_OI_UP: "Long build-up", PRICE_DOWN_OI_UP: "Short build-up",
         PRICE_UP_OI_DOWN: "Short covering", PRICE_DOWN_OI_DOWN: "Long unwinding"}

# the names used before 15 Dec 2026, for migrating stored rows and columns
FORMER = {"long_buildup": PRICE_UP_OI_UP, "short_buildup": PRICE_DOWN_OI_UP,
          "short_covering": PRICE_UP_OI_DOWN, "long_unwinding": PRICE_DOWN_OI_DOWN}


def state(price_change: float | None, oi_change: float | None) -> str | None:
    """The state for one reading; None when either change is missing or exactly zero."""
    if price_change is None or oi_change is None or price_change != price_change or oi_change != oi_change:
        return None
    if price_change == 0 or oi_change == 0:
        return None
    if oi_change > 0:
        return PRICE_UP_OI_UP if price_change > 0 else PRICE_DOWN_OI_UP
    return PRICE_UP_OI_DOWN if price_change > 0 else PRICE_DOWN_OI_DOWN
