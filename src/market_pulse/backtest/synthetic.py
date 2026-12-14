"""Synthetic market for testing the evidence ledger (tracker 26). Not market data, never stored.

A panel of T sessions and N stocks where the truth is known: a score seen at session t's close moves the
stock's open-to-close return on session t + 1 by `edge` daily standard deviations per unit of score. With
edge = 0 nothing can be found; a test of the ledger checks that it finds a planted edge, misses no sign, and
reports nothing for pure noise.

Realistic awkward parts are planted too: a common market move every day, an overnight gap, stocks that join and
leave the F&O list (point-in-time membership), and a stock whose prices stop (a delisting) so its later
outcomes are lost, not filled.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Panel:
    open: np.ndarray      # [T, N]
    close: np.ndarray     # [T, N]
    members: np.ndarray   # [T, N] bool: in the F&O list at that close
    score: np.ndarray     # [T, N] the planted signal (standard normal)


def panel(T: int = 400, N: int = 120, *, edge: float = 0.0, seed: int = 1, vol: float = 0.02,
          gap_vol: float = 0.006, delist: bool = True) -> Panel:
    rng = np.random.default_rng(seed)
    score = rng.standard_normal((T, N))
    market = rng.normal(0.0003, 0.01, size=T)
    gap = rng.normal(0.0, gap_vol, size=(T, N)) + rng.normal(0.0, gap_vol / 2, size=(T, 1))
    intraday = market[:, None] + rng.normal(0.0, vol, size=(T, N))
    intraday[1:] += edge * vol * score[:-1]
    log_open = np.zeros((T, N))
    log_close = np.zeros((T, N))
    log_close[0] = np.log(100.0) + intraday[0]
    log_open[0] = np.log(100.0)
    for t in range(1, T):
        log_open[t] = log_close[t - 1] + gap[t]
        log_close[t] = log_open[t] + intraday[t]
    open_, close = np.exp(log_open), np.exp(log_close)
    members = np.ones((T, N), dtype=bool)
    members[: T // 4, 0:5] = False             # joined the F&O list a quarter of the way in
    members[3 * T // 4:, 5:10] = False         # left it three quarters of the way in
    if delist:
        open_[T // 2:, 10] = np.nan            # stock 10 stops trading half way
        close[T // 2:, 10] = np.nan
        members[T // 2:, 10] = False
    return Panel(open_, close, members, score)
