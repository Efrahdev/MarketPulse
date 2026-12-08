"""Resolve historical reference observations without future leakage."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from types import MappingProxyType

import numpy as np

from .membership_history import utc

UNKNOWN = -1
EXCLUDED = 0
INCLUDED = 1


@dataclass(frozen=True, slots=True)
class Timeline:
    decisions: tuple
    symbols: tuple
    membership: np.ndarray
    provenance: tuple
    classifications: tuple
    observations: tuple

    @property
    def included(self):
        return self.membership == INCLUDED

    @property
    def verified_included(self):
        verified = np.asarray(self.provenance, dtype=str) == "verified"
        return self.included & verified[:, None]


def build(decisions, observations, *, assumed=None):
    """Build chronological membership with explicit evidence provenance.

    Only resolved observations contribute symbols. Removed stocks remain
    in earlier rows. Unknown membership is never converted to exclusion.
    """
    decisions = tuple(utc(d) for d in decisions)

    if any(a > b for a, b in zip(decisions, decisions[1:])):
        raise ValueError("Decisions must be chronological")

    history = tuple(sorted(observations, key=lambda o: o.observed_at))
    times = tuple(o.observed_at for o in history)

    if len(set(times)) != len(times):
        raise ValueError("Duplicate reference timestamps")

    chosen, provenance, decoded, symbols = [], [], {}, {}

    for decision in decisions:
        index = bisect_right(times, decision) - 1

        if index >= 0:
            obs, kind = history[index], "verified"
        elif assumed is not None:
            obs, kind = assumed, "assumed"
        else:
            obs, kind = None, "unknown"

        chosen.append(obs)
        provenance.append(kind)

        if obs is not None:
            if obs not in decoded:
                members, mapping = obs.decode()
                decoded[obs] = members, MappingProxyType(mapping)

            for symbol in decoded[obs][0]:
                if symbol not in symbols:
                    symbols[symbol] = len(symbols)

    membership = np.full(
        (len(decisions), len(symbols)), UNKNOWN, dtype=np.int8
    )

    classifications = []
    empty = MappingProxyType({})

    for t, obs in enumerate(chosen):
        if obs is None:
            classifications.append(empty)
            continue

        members, mapping = decoded[obs]
        membership[t] = EXCLUDED

        for symbol in members:
            membership[t, symbols[symbol]] = INCLUDED

        classifications.append(mapping)

    membership.setflags(write=False)

    return Timeline(
        decisions, tuple(symbols), membership,
        tuple(provenance), tuple(classifications), tuple(chosen)
    )
