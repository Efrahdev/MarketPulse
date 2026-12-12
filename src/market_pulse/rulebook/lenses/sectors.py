"""Layer 2: sector quadrants and breadth (logged; inputs to challenger C7 "sector rotation").

For each sector of the dated hierarchy (kernel `groups["sector"]`):
  daily sector return   equal weight of the stocks eligible at the previous close (the return interval's
                        members) with a valid return, only when every such member has one and there are at
                        least 3 (the same completeness rule as the kernel's inclusive tracked market);
  relative log wealth   log(1 + sector) - log(1 + inclusive tracked market), summed over exactly 20 (H20)
                        and 60 (H60) complete sessions;
  breadth               share of the sector's stocks eligible today whose own H20 relative log wealth against
                        the inclusive tracked market is positive (denominator: those with a known value).
Quadrant: Leading (H60 > 0, H20 > 0), Improving (H60 <= 0, H20 > 0), Weakening (H60 > 0, H20 <= 0),
Lagging (both <= 0), unknown if either is unknown. It describes where money has gone, not where it goes next.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ...intelligence import benchmarks as B, returns as RT

LENSES = ("sector.quadrant", "sector.breadth")
MIN_MEMBERS = 3
QUADRANTS = ("Leading", "Improving", "Weakening", "Lagging")


@dataclass
class Sectors:
    ids: tuple
    names: tuple
    daily: np.ndarray          # [T, G] sector simple return
    h20: np.ndarray            # [T, G]
    h60: np.ndarray
    breadth: np.ndarray        # [T, G]
    breadth_n: np.ndarray
    quadrant: np.ndarray       # [T, G] object
    stock_sector: np.ndarray   # [T, N] int, -1 when unclassified today

    def for_stock(self, t, j):
        g = self.stock_sector[t, j]
        if g < 0:
            return None, None, float("nan")
        return self.names[g], self.quadrant[t, g], float(self.breadth[t, g])


def quadrant(h20, h60):
    q = np.full(np.shape(h20), "unknown", dtype=object)
    known = np.isfinite(h20) & np.isfinite(h60)
    with np.errstate(invalid="ignore"):
        q[known & (h60 > 0) & (h20 > 0)] = "Leading"
        q[known & (h60 <= 0) & (h20 > 0)] = "Improving"
        q[known & (h60 > 0) & (h20 <= 0)] = "Weakening"
        q[known & (h60 <= 0) & (h20 <= 0)] = "Lagging"
    return q


def measure(run) -> Sectors:
    rel = run.relative
    sec = run.groups["sector"]
    r = np.where(np.isfinite(run.panel.ret) & (run.panel.ret > -1), run.panel.ret, np.nan)
    e = np.asarray(rel["eligible"], dtype=bool)
    interval = np.asarray(sec.interval_matrix)            # [T, G, N] previous row's classification
    expected = B.prior_eligible(e)
    observed = expected & RT.valid_returns(r)
    T, G, N = interval.shape
    daily = np.full((T, G), np.nan)
    for g in range(G):
        intended = expected & interval[:, g, :]
        valid = observed & interval[:, g, :]
        n, v = intended.sum(axis=1), valid.sum(axis=1)
        tot = np.where(valid, r, 0.0).sum(axis=1)
        ok = (n >= MIN_MEMBERS) & (n == v)
        daily[ok, g] = tot[ok] / n[ok]
    market = np.asarray(rel["tracked_market_return"], dtype=float)
    rlog = RT.relative_log_returns(daily, market[:, None])
    h20, h60 = RT.rolling_log_sum(rlog, 20), RT.rolling_log_sum(rlog, 60)
    stock20 = rel["tracked_market_horizon_log"][20]
    current = np.asarray(sec.matrix)                      # today's classification
    breadth = np.full((T, G), np.nan)
    bn = np.zeros((T, G), dtype=int)
    for g in range(G):
        members = current[:, g, :] & e & np.isfinite(stock20)
        bn[:, g] = members.sum(axis=1)
        with np.errstate(invalid="ignore"):
            pos = (members & (stock20 > 0)).sum(axis=1)
        breadth[:, g] = np.where(bn[:, g] > 0, pos / np.maximum(bn[:, g], 1), np.nan)
    has = current.any(axis=1)
    stock_sector = np.where(has, current.argmax(axis=1), -1)
    return Sectors(tuple(sec.ids), tuple(sec.names), daily, h20, h60, breadth, bn, quadrant(h20, h60),
                   stock_sector)
