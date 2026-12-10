"""Time-dependent hierarchical group membership.

Current analytical membership and previous-observation
return membership are deliberately separate.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType

import numpy as np

from .benchmarks import slug
from .reference import UNCLASSIFIED
from .reference_timeline import Timeline

LEVELS = (
    ("macro", "macro_sector"),
    ("sector", "sector"),
    ("industry", "industry")
)


@dataclass(frozen=True, slots=True)
class TemporalGroups:
    level: str
    ids: tuple
    names: tuple
    matrix: np.ndarray       # [T, G, N]
    parents: tuple           # one parent mapping per row

    def at(self, t):
        """Classification available at observation t."""
        return self.matrix[t]

    def parent_at(self, t):
        return self.parents[t]

    @property
    def interval_matrix(self):
        """Previous observation's classification for each return."""
        result = np.zeros_like(self.matrix)
        result[1:] = self.matrix[:-1]
        result.setflags(write=False)
        return result


def known(value):
    return (
        isinstance(value, str)
        and bool(value.strip())
        and value.strip().casefold() != UNCLASSIFIED.casefold()
    )


def build(timeline: Timeline):
    """Build a historical taxonomy without inventing classifications.

    Known parent groups may be retained when a finer classification
    is missing. A finer group requires its parent chain to be known.
    """
    T, N = timeline.membership.shape

    if N != len(timeline.symbols):
        raise ValueError("Invalid symbol axis")

    if T != len(timeline.classifications):
        raise ValueError("Invalid classification axis")

    assignments = {
        level: [{} for _ in range(T)]
        for level, _ in LEVELS
    }

    parents = {
        level: [{} for _ in range(T)]
        for level, _ in LEVELS
    }

    all_names = {
        level: set() for level, _ in LEVELS
    }

    included = timeline.included

    for t in range(T):
        mapping = timeline.classifications[t]

        for j, symbol in enumerate(timeline.symbols):
            if not included[t, j]:
                continue

            cls = mapping.get(symbol)

            if cls is None:
                continue

            parent = None

            for level, attribute in LEVELS:
                name = getattr(cls, attribute)

                if not known(name):
                    break

                gid = f"{level}:{slug(name)}"

                if not slug(name):
                    raise ValueError("Invalid group name")

                all_names[level].add(name)

                assignments[level][t].setdefault(
                    name, []
                ).append(j)

                if parent is not None:
                    existing = parents[level][t].setdefault(
                        gid, parent
                    )

                    if existing != parent:
                        raise ValueError(
                            "Conflicting group parents: " + gid
                        )

                parent = gid

    result = {}

    for level, _ in LEVELS:
        names = tuple(sorted(all_names[level]))
        ids = tuple(f"{level}:{slug(n)}" for n in names)

        if len(ids) != len(set(ids)):
            raise ValueError(
                "Group identifier collision at " + level
            )

        matrix = np.zeros(
            (T, len(names), N), dtype=bool
        )

        positions = {
            name: g for g, name in enumerate(names)
        }

        for t, mapping in enumerate(assignments[level]):
            for name, columns in mapping.items():
                matrix[t, positions[name], columns] = True

        if (matrix.sum(axis=1) > 1).any():
            raise ValueError("Multiple memberships at one level")

        matrix.setflags(write=False)

        result[level] = TemporalGroups(
            level, ids, names, matrix,
            tuple(
                MappingProxyType(p)
                for p in parents[level]
            )
        )

    return result
