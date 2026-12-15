"""One price kernel (plan step A2): raw NSE prices and the corporate-action register in, returns out.

Every daily return in the app comes from here: Rotation (intelligence/panel.py), Atlas
(intelligence/validated_returns.py), the end-of-day strategy (nse/signals.py), the PWM board and the day-change
displays (nse/readings.py, web/bar_store.py). The rules are the ones Atlas already used; this module makes them the
only ones.

Exchange session u (every exchange session, Muhurat included), stock s:

    reference_u = close_(u-1) x f_u        f_u: the register's share-count price factor with ex-date u, else 1
    r_u         = close_u / reference_u - 1

NSE's previous close must state the basis: equal to close_(u-1) (raw), or on an ex-date equal to reference_u within
5 paise (adjusted). Anything else is an unknown basis. r_u is accepted only when
  - the basis is stated, and no complex action (demerger and the like) falls on u,
  - the rows on u and u-1 have complete, consistent OHLC (intelligence/quality.price_anchor_mask),
  - |r_u| <= 25%, or the register binds the move to the exact prices (verified_extreme, e.g. POLICYBZR 24 Sep 2026).
An analysis session t (Muhurat excluded) folds the exchange sessions since the previous one:
R_t = prod(1 + r_u) - 1, missing when any of them is missing. A window holding a missing R_t is missing, so a
blocked day blocks every return window across it.

Two values per stock-day:
  ret   R_t, accepted: what every calculation uses.
  move  the same fold without the 25% gate: what a display shows (a real crash with a stated basis is shown).
Where ret exists, move equals it. `reference = close / (1 + move)` is the previous close in the row's own share
terms; it is missing when the basis is unknown.
A basis break (unknown basis, complex action, factor or evidence mismatch) also means the stock's earlier prices
are not comparable with later ones: level history restarts after it (nse/adjust.py, nse/readings.py, the Rotation
price line).

Levels and quantities are restated in the share terms of a cut-off: a row before an ex-date that is on or before
the cut-off has prices x f and quantities / f. An action after the cut-off is not applied, so a replay of a past day
sees that day's prices.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from functools import lru_cache
import math

import numpy as np
import pandas as pd

from market_pulse.intelligence import quality, return_continuity
from market_pulse.intelligence.corporate_actions import REGISTER, Registry

VERSION = "price-kernel/1"
EXTREME_RETURN = quality.EXTREME_RETURN
# exchange reasons that leave the price basis itself unknown
BASIS_BREAKS = ("unverified_reference_change", "confirmed_factor_mismatch", "invalid_confirmed_factor",
                "unresolved_corporate_action", "extreme_evidence_mismatch")


def register(path=REGISTER) -> Registry:
    """The register, read again only when its file changes."""
    stat = path.stat()
    return _load(str(path), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=4)
def _load(path, _mtime, _size):
    return Registry.load(path)


@dataclass(frozen=True)
class Evidence:
    """The register projected on an exchange axis, and the price checks."""
    factor: np.ndarray       # share-count factor on its ex-date, NaN elsewhere
    verified: np.ndarray     # a verified extreme bound to the exact prices
    blocked: np.ndarray      # "", unresolved_corporate_action, extreme_evidence_mismatch
    anchor: np.ndarray       # complete, consistent OHLC (and not contradicting register evidence)
    quality_ok: np.ndarray   # anchor, a stated basis and |r| <= 25% (or verified)
    candidate: np.ndarray    # the return on a stated basis, before the 25% gate


def evidence(exchange, symbols, open_, high, low, close, previous, volume, registry: Registry) -> Evidence:
    """Atlas's rules, unchanged: validated_returns.load_research reads them from here."""
    c, p = np.asarray(close, float), np.asarray(previous, float)
    factor, verified, blocked = registry.project(tuple(exchange), tuple(symbols), c, p)
    candidate = return_continuity.reconcile(c, p, confirmed_factor=factor, allow_unadjusted_reference=True).accepted
    anchor = quality.price_anchor_mask(open_, high, low, c, volume) & (blocked != "extreme_evidence_mismatch")
    quality_ok = anchor & np.isfinite(candidate) & ((np.abs(candidate) <= EXTREME_RETURN) | verified)
    return Evidence(factor, verified, blocked, anchor, quality_ok, candidate)


@dataclass(frozen=True)
class Returns:
    sessions: tuple          # analysis sessions, oldest first
    symbols: tuple
    close: np.ndarray        # [T, N] raw NSE close
    ret: np.ndarray          # [T, N] accepted return
    move: np.ndarray         # [T, N] return on a stated basis, before the 25% gate
    reason: np.ndarray       # [T, N] "accepted" or the first reason a session of the interval was not
    breaks: np.ndarray       # [T, N] a basis break inside the interval
    fingerprint: str
    version: str = VERSION

    @property
    def reference(self):
        """[T, N] the previous analysis close in the row's own share terms (missing when the basis is unknown)."""
        with np.errstate(invalid="ignore", divide="ignore"):
            return self.close / (1.0 + self.move)

    def column(self, symbol):
        return self.symbols.index(symbol)

    def row(self, day):
        return self.sessions.index(day)

    def at(self, symbol, day):
        """(ret, move, reason) of one stock-day."""
        i, j = self.row(day), self.column(symbol)
        return _num(self.ret[i, j]), _num(self.move[i, j]), str(self.reason[i, j])

    def break_days(self):
        """{symbol: [analysis sessions holding a basis break]}"""
        out = {}
        for i, j in zip(*np.nonzero(self.breaks)):
            out.setdefault(self.symbols[j], []).append(self.sessions[i])
        return out


def _num(x):
    return float(x) if np.isfinite(x) else None


def empty(symbols=()) -> Returns:
    shape = (0, len(symbols))
    blank = np.full(shape, np.nan)
    return Returns((), tuple(symbols), blank, blank, blank, np.full(shape, "", dtype="U40"),
                   np.zeros(shape, bool), "")


def compute(exchange, analysis, symbols, open_, high, low, close, previous, volume,
            registry: Registry | None = None, source_context="price_kernel") -> Returns:
    """Returns on the analysis sessions from exchange-axis arrays [E, N] (every exchange session, explicit NaN
    for a stock with no row). The axis must start and end on an analysis session."""
    from market_pulse.intelligence import returns as R, validated_returns
    exchange, analysis, symbols = tuple(exchange), tuple(analysis), tuple(symbols)
    if not exchange or not analysis or not symbols:
        return empty(symbols)
    registry = _on_axis(registry or register(), exchange)
    c = np.asarray(close, float)
    e = evidence(exchange, symbols, open_, high, low, c, previous, volume, registry)
    v = validated_returns.prepare(
        exchange, analysis, symbols, c, previous, quality_ok=e.quality_ok, anchor_ok=e.anchor,
        confirmed_factor=e.factor, action_aware=True, blocked_reason=e.blocked, verified_extreme=e.verified,
        source_context=f"{VERSION};{source_context};registry_sha256={registry.fingerprint}")
    endpoints = np.asarray(v.endpoints)
    # the same fold without the 25% gate: the candidate where the basis is stated and nothing is quarantined
    stated = np.where(e.blocked == "", e.candidate, np.nan)
    stated[0] = np.nan
    move = R.fold_intervals(stated, endpoints)
    ret = np.array(v.analytical, dtype=float)
    reason_x = np.array(v.exchange_reason, dtype="U40")
    reason_x[np.isfinite(e.candidate) & ~e.quality_ok & e.anchor & np.isnan(np.asarray(v.accepted_exchange))
             & (reason_x == "quality_rejected")] = "unverified_extreme"
    reason_x[(reason_x == "quality_rejected") & ~e.anchor] = "incomplete_ohlc"
    accepted_x = np.isfinite(np.asarray(v.accepted_exchange))
    breaking = np.isin(reason_x, BASIS_BREAKS)
    T, N = len(analysis), len(symbols)
    reason = np.full((T, N), "no_prior_session", dtype="U40")
    breaks = np.zeros((T, N), bool)
    single = np.flatnonzero(np.diff(endpoints) == 1) + 1      # an interval of one exchange session (most days)
    rows = endpoints[single]
    reason[single] = np.where(accepted_x[rows], "accepted", reason_x[rows])
    breaks[single] = breaking[rows]
    for t in np.flatnonzero(np.diff(endpoints) > 1) + 1:      # a Muhurat session folded in
        start, stop = endpoints[t - 1] + 1, endpoints[t] + 1
        block = reason_x[start:stop]
        bad = ~accepted_x[start:stop]
        first = np.argmax(bad, axis=0)
        reason[t] = np.where(bad.any(axis=0), block[first, np.arange(N)], "accepted")
        breaks[t] = breaking[start:stop].any(axis=0)
    reason[np.isfinite(ret)] = "accepted"
    return Returns(analysis, symbols, c[endpoints], ret, move, reason, breaks, v.fingerprint)


def _on_axis(registry: Registry, exchange) -> Registry:
    """The register without events dated inside the axis on a day that is not an exchange session. Such an event
    cannot apply to any row; the next row's previous close then shows an unknown basis and is blocked."""
    days = set(exchange)
    keep = tuple(e for e in registry.events if e.ex_date in days or not exchange[0] <= e.ex_date <= exchange[-1])
    return registry if len(keep) == len(registry.events) else Registry(keep, registry.coverage)


def load(conn, symbols, first: date, last: date, registry: Registry | None = None) -> Returns:
    """Returns of `symbols` on the analysis sessions from `first` to `last`, read from clean.stock_eod_1d and
    ref.trading_day. The previous analysis session is read too, so `first` has a return. Rows of the register
    with an ex-date after `last` play no part."""
    symbols = list(dict.fromkeys(symbols))
    if not symbols or first is None or last is None or first > last:
        return empty(symbols)
    before = conn.execute("SELECT max(trade_date) FROM ref.trading_day WHERE use_in_analysis AND trade_date < ?",
                          [first]).fetchone()[0]
    calendar = conn.execute("""
        SELECT trade_date, use_in_analysis FROM ref.trading_day WHERE trade_date BETWEEN ? AND ?
        ORDER BY trade_date""", [before or first, last]).fetchall()
    while calendar and not calendar[0][1]:
        calendar.pop(0)
    while calendar and not calendar[-1][1]:
        calendar.pop()
    if not calendar:
        return empty(symbols)
    exchange = tuple(day for day, _ in calendar)
    analysis = tuple(day for day, use in calendar if use)
    fields = ("open", "high", "low", "close", "prev_close", "volume")
    shape = (len(exchange), len(symbols))
    data = {name: np.full(shape, np.nan) for name in fields}
    frame = conn.execute("""
        SELECT trade_date, symbol, open, high, low, close, prev_close, volume FROM clean.stock_eod_1d
        WHERE trade_date BETWEEN ? AND ? AND symbol IN (SELECT unnest(?::VARCHAR[]))
    """, [exchange[0], exchange[-1], symbols]).df()
    if len(frame):
        i = pd.Index(pd.to_datetime(list(exchange))).get_indexer(pd.to_datetime(frame["trade_date"]))
        j = pd.Index(symbols).get_indexer(frame["symbol"])
        ok = (i >= 0) & (j >= 0)  # a row on a day the calendar does not hold cannot be placed
        for name in fields:
            data[name][i[ok], j[ok]] = pd.to_numeric(frame[name], errors="coerce").to_numpy(float)[ok]
    result = compute(exchange, analysis, symbols, data["open"], data["high"], data["low"], data["close"],
                     data["prev_close"], data["volume"], registry, source_context=f"cutoff={last.isoformat()}")
    return result


# ----------------------------------------------------------------------------- restating levels and quantities
def share_factors(symbols, days, cutoff: date, registry: Registry | None = None) -> np.ndarray:
    """[T, N] factor that restates a row into the share terms of `cutoff`: the product of the share-count factors
    whose ex-date is after the row's day and on or before the cut-off. Prices x factor, quantities / factor."""
    days = list(days)
    out = np.ones((len(days), len(symbols)))
    col = {s: j for j, s in enumerate(symbols)}
    stamps = np.array(days, dtype="datetime64[D]") if days else np.array([], dtype="datetime64[D]")
    for e in (registry or register()).events:
        j = col.get(e.symbol)
        if e.kind == "share_count" and j is not None and e.ex_date <= cutoff:
            out[stamps < np.datetime64(e.ex_date), j] *= e.factor
    return out


def ex_dates(symbols, days, cutoff: date, registry: Registry | None = None) -> np.ndarray:
    """[T, N] True on a share-count ex-date on or before the cut-off (NSE's OI change that day may be against the
    old share count)."""
    days = list(days)
    out = np.zeros((len(days), len(symbols)), bool)
    col, row = {s: j for j, s in enumerate(symbols)}, {d: i for i, d in enumerate(days)}
    for e in (registry or register()).events:
        if e.kind == "share_count" and e.ex_date <= cutoff and e.symbol in col and e.ex_date in row:
            out[row[e.ex_date], col[e.symbol]] = True
    return out


def restart_dates(cutoff: date, registry: Registry | None = None, breaks: dict | None = None) -> dict:
    """{symbol: latest day on or before the cut-off from which the stock starts again}: a complex action in the
    register, or a basis break the kernel found (Returns.break_days)."""
    out = {}
    for e in (registry or register()).events:
        if e.kind == "complex" and e.ex_date <= cutoff:
            out[e.symbol] = max(out.get(e.symbol, e.ex_date), e.ex_date)
    for symbol, days in (breaks or {}).items():
        for day in days:
            if day <= cutoff:
                out[symbol] = max(out.get(symbol, day), day)
    return out


def recorded_days(cutoff: date, registry: Registry | None = None) -> list:
    """[(symbol, ex_date)] of the register's share-count actions and verified extremes on or before the cut-off:
    days whose large move is recorded, so a quality check does not call it unexplained."""
    return [(e.symbol, e.ex_date) for e in (registry or register()).events
            if e.kind in ("share_count", "verified_extreme") and e.ex_date <= cutoff]


# ----------------------------------------------------------------------------- a live reading
def live(symbol, session: date, previous_close, price, registry: Registry | None = None):
    """(ret, move, reference) of an intraday reading against the previous analysis close (raw, in the previous
    session's share terms). A share-count action on `session` restates the reference; a complex action leaves it
    unknown; a move beyond 25% has no accepted return unless the register verifies it."""
    if previous_close is None or price is None or not (previous_close > 0) or not (price > 0):
        return None, None, None
    f, verified = 1.0, False
    for e in (registry or register()).events:
        if e.symbol == symbol and e.ex_date == session:
            if e.kind == "complex":
                return None, None, None
            if e.kind == "share_count":
                f *= e.factor
            verified = verified or e.kind == "verified_extreme"
    reference = previous_close * f
    move = price / reference - 1.0
    if not math.isfinite(move):
        return None, None, None
    ret = move if abs(move) <= EXTREME_RETURN or verified else None
    return ret, move, reference


def live_factor(symbol, session: date, registry: Registry | None = None) -> float | None:
    """The price factor of an action on `session` (1.0 when none; None for a complex action)."""
    f = 1.0
    for e in (registry or register()).events:
        if e.symbol == symbol and e.ex_date == session:
            if e.kind == "complex":
                return None
            if e.kind == "share_count":
                f *= e.factor
    return f
