"""R2: the tradeable universe, refreshed on the first trading day of each month.

A stock is in the universe for a month when, on the evening of that month's first analysis session:
  - it is in the MarketPulse configured coverage (the kernel reference: tracked == 1);
  - its 20-day median traded value is at least Rs 20 crore;
  - it is not in a 2% or 5% price band, not trade-for-trade, not on the ASM or GSM list, and traded that day
    (a stock with no row is treated as suspended).
A stock that breaks any of these on a later evening of the month cannot be newly bought (`buyable` False) but
stays in the month's universe; R8 decides separately what happens to a holding.

20-day median traded value: the 20 analysis sessions ending at the evening's session (that close is known when
the evening's decisions are made). A session on which a listed stock has no row counts as zero traded value: it
did not trade. A stock needs a row on or before the first of those 20 sessions, otherwise the value is unknown
("short history"). Turnover is in rupees, as published.

Restrictions come from `rulebook.events.restrictions`. A band or list that was not captured for that evening is
"unknown": the live engine blocks (`unknown="block"`); a historical replay, for which no snapshots exist before
capture began, may allow and must report that its universe ignores bands and surveillance for those dates.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

MIN_MEDIAN_TRADED_VALUE = 200_000_000.0     # Rs 20 crore
LOOKBACK = 20


def median_traded_value(panel, lookback: int = LOOKBACK) -> np.ndarray:
    """[T, N] median traded value of the `lookback` sessions ending at each row; NaN for short history."""
    turnover = np.array(panel.raw["turnover"], dtype=float)
    present = np.isfinite(turnover)
    filled = np.where(present, np.maximum(turnover, 0.0), 0.0)
    T, N = turnover.shape
    first = np.where(present.any(axis=0), present.argmax(axis=0), T)
    out = np.full((T, N), np.nan)
    for t in range(lookback - 1, T):
        start = t - lookback + 1
        listed = first <= start
        out[t, listed] = np.median(filled[start:t + 1, listed], axis=0)
    return out


def month_starts(sessions) -> list[int]:
    """Row index of the first panel session in each calendar month."""
    out, seen = [], set()
    for i, d in enumerate(sessions):
        key = (d.year, d.month)
        if key not in seen:
            seen.add(key)
            out.append(i)
    return out


@dataclass
class Universe:
    sessions: tuple
    ids: tuple
    refresh_row: np.ndarray        # [T] row of the month's refresh session
    partial_month: np.ndarray      # [T] True when the panel starts after the month's first trading day
    covered: np.ndarray            # [T, N]
    median_traded_value: np.ndarray
    liquid: np.ndarray             # [T, N] known and >= Rs 20 crore
    clear: np.ndarray              # [T, N] restriction check passed (or unknown and allowed)
    unknown_allowed: np.ndarray    # [T, N] passed only because a list was unknown and the caller allowed it
    member: np.ndarray             # [T, N] in this month's universe
    buyable: np.ndarray            # [T, N] member and still meets every rule this evening
    reasons: dict = field(default_factory=dict)   # (row, col) -> tuple of reasons a member is not buyable

    def at(self, t: int) -> list:
        return [self.ids[j] for j in np.flatnonzero(self.buyable[t])]


def build(panel, reference, restrict, rows=None, *, first_trading_day=None) -> Universe:
    """R2 for every row (or the rows listed). `restrict(day, symbols) -> {symbol: events.Check}`.

    The first panel session of each month is its refresh session. `first_trading_day(year, month) -> date`
    flags a month whose real first trading day is missing from the panel; without it only the panel's first
    month is flagged, and only when its first session falls after the 7th."""
    T, N = panel.T, panel.N
    covered = reference.tracked == 1
    mtv = median_traded_value(panel)
    with np.errstate(invalid="ignore"):
        liquid = np.isfinite(mtv) & (mtv >= MIN_MEDIAN_TRADED_VALUE)
    starts = month_starts(panel.sessions)
    refresh = np.zeros(T, dtype=np.int64)
    partial = np.zeros(T, dtype=bool)
    for k, s in enumerate(starts):
        end = starts[k + 1] if k + 1 < len(starts) else T
        refresh[s:end] = s
        if first_trading_day is not None:
            d = panel.sessions[s]
            partial[s:end] = first_trading_day(d.year, d.month) != d
        elif k == 0:
            partial[s:end] = panel.sessions[s].day > 7
    wanted = set(range(T)) if rows is None else set(rows)
    needed = sorted(wanted | {int(refresh[t]) for t in wanted})
    symbols = np.array(panel.symbol, dtype=object)
    clear = np.zeros((T, N), dtype=bool)
    unknown_allowed = np.zeros((T, N), dtype=bool)
    why = {}
    for t in needed:
        cols = [j for j in range(N) if covered[t, j] and symbols[t, j]]
        checks = restrict(panel.sessions[t], [symbols[t, j] for j in cols]) if cols else {}
        for j in cols:
            c = checks.get(symbols[t, j])
            if c is None:
                why[(t, j)] = ("no restriction check",)
                continue
            clear[t, j] = bool(c.buyable)
            unknown_allowed[t, j] = bool(c.buyable) and any(r.startswith("assumed clear") for r in c.reasons)
            if not c.buyable:
                why[(t, j)] = tuple(c.reasons)
    member = np.zeros((T, N), dtype=bool)
    buyable = np.zeros((T, N), dtype=bool)
    reasons = {}
    for t in sorted(wanted):
        r = int(refresh[t])
        member[t] = covered[r] & liquid[r] & clear[r]
        buyable[t] = member[t] & covered[t] & liquid[t] & clear[t]
        for j in np.flatnonzero(member[t] & ~buyable[t]):
            out = []
            if not covered[t, j]:
                out.append("left the configured coverage")
            if not liquid[t, j]:
                out.append("20-day median traded value below Rs 20 crore" if np.isfinite(mtv[t, j])
                           else "20-day median traded value unknown")
            if not clear[t, j]:
                out.extend(why.get((t, j), ("not traded today (or suspended)",)))
            reasons[(t, j)] = tuple(out)
    return Universe(tuple(panel.sessions), tuple(panel.ids), refresh, partial, covered, mtv, liquid, clear,
                    unknown_allowed, member, buyable, reasons)


def restrict_from_db(con, sessions, unknown="block", *, received_by=None, as_of="deadline", strict=False,
                     snapshots=True):
    """`restrict` callable backed by the rb event tables (rulebook.events).

    Review 3, point 6: with as_of="deadline" (the default) each evening reads every band, list and event row in the
    version that had arrived by that evening's 23:59 IST deadline (and by `received_by`, when given: the nightly
    run's start), so a later revision never leaks into an earlier evening. Rows that arrived later or have no
    receipt time are reconstructed history (left out with `strict`). as_of="latest" reads the stored rows as they
    are (the behaviour before review 3). `restrict.evidence` holds, for each evening, the exact rows the rule used
    and how each was known (G2); receipts.summarise turns it into counts.

    B.2: with `snapshots` (default) each evening's answer and evidence are kept in rb.evidence_snapshot, keyed by the
    rule's policy identity, the evening's cutoff and parameters, the symbols and a watermark of every source row
    version the evening can reach (evidence_store). A later run reuses a snapshot only while that key is unchanged,
    so ordinary nights calculate only new or invalidated evenings. `snapshots=False` recalculates everything: the
    independent audit. `restrict.stats` counts hits and misses."""
    from . import events, hashing
    if as_of not in ("deadline", "latest"):
        raise ValueError("as_of must be deadline or latest")

    ready = []
    ordered = sorted(sessions)

    def restrict(day, symbols):
        if not ready:                          # the tables are prepared once, not on every evening (Track B)
            from . import receipts
            try:
                events.apply(con)
                receipts.apply_revisions(con)
            except Exception:                  # a read-only research copy: the tables must already exist
                if not con.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'rb' "
                                   "AND table_name = 'revision'").fetchone()[0]:
                    raise
            ready.append(None)
            if snapshots:
                from . import evidence_store
                ready[0] = evidence_store.Store(con, ordered[0], ordered[-1])
        store = ready[0]
        by = None
        if as_of == "deadline":
            by = hashing.deadline(day)
            if received_by is not None:
                by = min(by, received_by)
        if store is not None:
            from . import evidence_store
            oldest_ok, window_end = evidence_store.context(ordered, day)
            key, mark = store.key(day, by, strict, unknown, oldest_ok, window_end, symbols)
            got = store.get(key)
            if got is not None:
                store.hits += 1
                checks, used = got
                ev = restrict.evidence.setdefault(day, {})
                for table, rows in used.items():
                    ev.setdefault(table, {}).update(rows)
                return checks
            store.misses += 1
            used = {}
            checks = events.restrictions(con, day, symbols, ordered, unknown=unknown, received_by=by,
                                         strict=strict, evidence=used, ready=True)
            store.put(key, day, by, mark, checks, used)
            ev = restrict.evidence.setdefault(day, {})
            for table, rows in used.items():
                ev.setdefault(table, {}).update(rows)
            return checks
        return events.restrictions(con, day, symbols, ordered, unknown=unknown, received_by=by, strict=strict,
                                   evidence=restrict.evidence.setdefault(day, {}), ready=True)
    restrict.evidence = {}
    restrict.stats = lambda: {"hits": ready[0].hits, "misses": ready[0].misses} if ready and ready[0] else None
    return restrict
