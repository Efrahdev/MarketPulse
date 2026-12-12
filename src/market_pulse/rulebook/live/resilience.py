"""R+: supported H40 conditional resilience, averaged by completed stress episode (thesis F10; R3).

Inputs are the audited daily kernel outputs (`conditional_return`, `conditional_resilience.daily`): broad
stress flags (market or peer factor negative and at or below its prior-90 20th percentile, known only when
both factor flags are known), expected-loss flags on stress days (expected return < 0), and the residual
Z = residual / (1.4826 x MAD of the preceding 60 residuals).

For a stock on the evening of session t, with window rows [t-39, t]:
  completeness   stable non-empty identity across the window; eligible today; every stress state known;
                 the expected-loss flag known on every stress day; a reliable Z on every expected-loss day
                 (finite, with a daily scale of at least 20 bp). This applies to unfinished runs too: a missing
                 expected-loss Z anywhere in the window makes the evidence incomplete.
  episode        a maximal run of stress days with a known non-stress day immediately before (it may be the
                 row just outside the window, but only when that row carries the same peer identity as the
                 window, as the audited kernel's `conditional_resilience.persistence` requires) and immediately
                 after (inside the window). Runs touching an
                 unknown boundary, or still open at t, are not completed.
  qualifying     a completed episode with at least one expected-loss day. Its mean is the average Z over its
                 expected-loss days only (non-loss days are not required to have a Z).
  score          the equal-weight average of qualifying episode means. With at least 5 qualifying episodes the
                 score is supported; below that it is a diagnostic value only. R+ iff supported and > 0.

Gold (thesis): one four-day episode with Z = -1 on every day and four one-day episodes with Z = +1 give
(-1 + 1 + 1 + 1 + 1) / 5 = 0.6; pooling the eight days would give 0.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

LIVE_INPUTS = ("stock.resilience_h40",)

WINDOW = 40
MIN_EPISODES = 5
MIN_DAILY_SCALE = 0.0020          # 20 bp, inclusive and exact (thesis F10: daily scale >= 20 bp; no tolerance)

POSITIVE, NOT_POSITIVE, UNKNOWN, INELIGIBLE = "positive", "not_positive", "unknown", "ineligible"


@dataclass(frozen=True, slots=True)
class Window:
    status: str               # supported | insufficient_episodes | incomplete_evidence
    reason: str | None
    episodes: int             # qualifying completed episodes
    positive_episodes: int
    loss_days: int            # expected-loss days inside qualifying episodes
    diagnostic: float         # mean of episode means (NaN with no qualifying episode)
    score: float              # supported mean, NaN unless supported


def score_window(event, loss, z, scale, before) -> Window:
    """One stock, one window. `event`/`loss` int8 (-1 unknown, 0, 1), `z`/`scale` float, all length WINDOW;
    `before` is the stress state of the row just before the window (-1 when unknown or absent)."""
    nan = float("nan")
    if (event < 0).any():
        return Window("incomplete_evidence", "a stress state is unknown in the window", 0, 0, 0, nan, nan)
    stress = event == 1
    if (loss[stress] < 0).any():
        return Window("incomplete_evidence", "an expected-loss flag is unknown on a stress day", 0, 0, 0, nan, nan)
    el = stress & (loss == 1)
    with np.errstate(invalid="ignore"):
        reliable = np.isfinite(z) & np.isfinite(scale) & (scale >= MIN_DAILY_SCALE)
    if (el & ~reliable).any():
        return Window("incomplete_evidence", "an expected-loss day has no reliable Z", 0, 0, 0, nan, nan)
    means, loss_days = [], 0
    n = len(event)
    i = 0
    while i < n:
        if not stress[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and stress[j + 1]:
            j += 1
        opened = (event[i - 1] == 0) if i > 0 else (before == 0)
        closed = j + 1 < n and event[j + 1] == 0
        if opened and closed:
            days = el[i:j + 1]
            if days.any():
                means.append(float(np.mean(z[i:j + 1][days])))
                loss_days += int(days.sum())
        i = j + 1
    k = len(means)
    diag = float(np.mean(means)) if k else nan
    positive = sum(m > 0 for m in means)
    if k < MIN_EPISODES:
        return Window("insufficient_episodes", f"{k} completed stress episodes (5 needed)", k, positive,
                      loss_days, diag, nan)
    return Window("supported", None, k, positive, loss_days, diag, diag)


@dataclass
class Resilience:
    state: np.ndarray            # [T, N] object: positive | not_positive | unknown | ineligible
    reason: np.ndarray
    status: np.ndarray           # [T, N] object: Window.status, or warmup / identity / ineligible
    score: np.ndarray            # supported episode-averaged Z (H40 score)
    diagnostic: np.ndarray
    episodes: np.ndarray
    positive_episodes: np.ndarray
    loss_days: np.ndarray
    beta_market: np.ndarray      # stress beta for R6: market slope of the prior-90 fit
    beta_peer: np.ndarray


def measure(run, rows=None) -> Resilience:
    """H40 for every row (or the rows listed) of a `rulebook.kernels.KernelRun`."""
    res, cond = run.resilience, run.conditional
    ev, el = np.asarray(res["event"]), np.asarray(res["expected_loss"])
    z, sc, ident = np.asarray(res["z"]), np.asarray(res["scale"]), np.asarray(res["identity"])
    eligible = np.asarray(run.relative["eligible"], dtype=bool)
    T, N = z.shape
    state = np.full((T, N), UNKNOWN, dtype=object)
    reason = np.full((T, N), None, dtype=object)
    status = np.full((T, N), None, dtype=object)
    f = lambda: np.full((T, N), np.nan)  # noqa: E731
    score, diag = f(), f()
    episodes, positive, days = (np.zeros((T, N), np.int16) for _ in range(3))
    for t in (range(T) if rows is None else rows):
        for j in range(N):
            if not eligible[t, j]:
                state[t, j], status[t, j], reason[t, j] = INELIGIBLE, "ineligible", "not eligible today"
                continue
            if t < WINDOW - 1:
                status[t, j], reason[t, j] = "warmup", "fewer than 40 sessions"
                continue
            s = t - WINDOW + 1
            w = ident[s:t + 1, j]
            if w[-1] == "" or not (w == w[-1]).all():
                status[t, j], reason[t, j] = "identity", "peer identity not stable over the 40 sessions"
                continue
            # The opening boundary just outside the window counts only under the same identity (episode
            # identity continuity): a stress state computed for another peer identity is not this episode's.
            before = int(ev[s - 1, j]) if s > 0 and ident[s - 1, j] == w[-1] else -1
            out = score_window(ev[s:t + 1, j], el[s:t + 1, j], z[s:t + 1, j], sc[s:t + 1, j], before)
            status[t, j], reason[t, j] = out.status, out.reason
            episodes[t, j], positive[t, j], days[t, j] = out.episodes, out.positive_episodes, out.loss_days
            diag[t, j], score[t, j] = out.diagnostic, out.score
            if out.status == "supported":
                state[t, j] = POSITIVE if out.score > 0 else NOT_POSITIVE
                if out.score <= 0:
                    reason[t, j] = "supported score not above 0"
    return Resilience(state, reason, status, score, diag, episodes, positive, days,
                      np.asarray(cond["beta_market"]), np.asarray(cond["beta_peer"]))
