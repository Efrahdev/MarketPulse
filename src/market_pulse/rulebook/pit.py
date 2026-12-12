"""Point-in-time daily panel for the rulebook: what was known at the close of one session, and nothing more.

`load(conn, as_of, lookback)` returns one row per analysis session (oldest first, the last one is
`as_of`) and one column per security. Four promises, each one tested:

1. Nothing dated after `as_of` is read. Every query is bounded by `trade_date <= as_of`, and the result
   is the same whether later rows exist in the database or not.
2. Unknown stays unknown. A missing value is NaN with a reason, never 0 and never copied from another
   day or another source.
3. Corporate actions are adjusted only from what was public on the day. NSE publishes each day's
   previous close already adjusted for splits, bonuses and rights. So on an ex-date, previous close
   divided by the stored close of the last traded session is the adjustment factor, and it is known
   on that ex-date. Prices before an ex-date are multiplied by the factor, quantities divided by it,
   and only ex-dates on or before `as_of` are applied. A dividend is not adjusted, because NSE does
   not adjust the previous close for it; the return on that day is the price return, as traded.
4. A daily return covers exactly one analysis session. r_t = close_t / prev_close_t - 1 needs a row on
   the previous analysis session too. After a day without trading, the next return would cover
   several sessions, so it is unknown ("gap"), not squeezed into one day. A Muhurat session between
   two normal sessions is folded in: r_t is the product of the Muhurat return and the next day's return,
   so the one-hour session's move is kept and no session is counted twice.

Identity: a security is its ISIN (intel.symbol_history maps each symbol and date to an ISIN). Without
that table the symbol is used, joined across renames with ref.symbol_change, and the panel says so in
`notes`.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
import math

import numpy as np

from market_pulse.intelligence.reference import has_table
from . import calendar as cal_mod

PRICES = ("open", "high", "low", "close", "prev_close", "vwap")
QUANTITIES = ("volume", "delivery_qty")
OTHERS = ("turnover", "trades")
FIELDS = PRICES + QUANTITIES + OTHERS
# |factor - 1| at or below this is treated as no corporate action. NSE prices are in paise, so a real
# split, bonus or rights issue moves the previous close by far more than 0.1%; anything smaller is
# rounding. Every factor above the tolerance is kept in `events`, so a wrong one can be seen.
FACTOR_TOLERANCE = 0.001


@dataclass(frozen=True)
class Panel:
    as_of: date
    sessions: tuple                 # analysis sessions, oldest first; sessions[-1] == as_of
    ids: tuple                      # security ids (ISIN, or symbol; see notes)
    raw: dict                       # field -> [T, N] float, exactly as published, NaN where absent
    series: np.ndarray              # [T, N] object: EQ, BE, BZ ... or None
    symbol: np.ndarray              # [T, N] object: the symbol the security traded under that day
    ret: np.ndarray                 # [T, N] one-session simple return, NaN when unknown
    ret_reason: np.ndarray          # [T, N] object: why ret is unknown, None when known
    factor: np.ndarray              # [T, N] corporate-action factor taking effect at that session (1 = none)
    events: tuple                   # (id, day, factor) for every factor above the tolerance
    index_close: dict               # index name -> [T] close
    index_ret: dict                 # index name -> [T] one-session return
    complete_history: bool          # False when fewer than `lookback` sessions exist
    notes: tuple = field(default_factory=tuple)
    register: str | None = None     # fingerprint of the corporate-action register applied (apply_actions), once

    @property
    def T(self):
        return len(self.sessions)

    @property
    def N(self):
        return len(self.ids)

    def col(self, security_id):
        return self.ids.index(security_id)

    @property
    def present(self):
        return ~np.isnan(self.raw["close"])

    def adjusted(self, name: str) -> np.ndarray:
        """A field restated on the basis of `as_of`: prices before an ex-date times the factor,
        quantities divided by it. Turnover and trade counts need no adjustment."""
        if name not in FIELDS:
            raise KeyError(name)
        if name in OTHERS:
            return self.raw[name].copy()
        # cumulative factor of all ex-dates strictly after each row, up to as_of
        later = np.ones_like(self.factor)
        if self.T > 1:
            later[:-1] = np.cumprod(self.factor[::-1], axis=0)[::-1][1:]
        return self.raw[name] * later if name in PRICES else self.raw[name] / later

    def log_ret(self):
        return np.log1p(self.ret)


def load(conn, as_of: date, lookback: int, ids=None, indexes=("Nifty 500",)) -> Panel:
    """The panel of the `lookback` analysis sessions ending at `as_of`.

    `ids` limits the columns to these securities (in this order); by default every security with a row
    in the window. Raises if `as_of` is not an analysis session: the rulebook runs once per session."""
    if lookback <= 0:
        raise ValueError("lookback must be positive")
    calendar = cal_mod.load(conn, as_of)
    k = calendar.index(as_of)
    first_k = max(0, k + 1 - lookback)
    sessions = calendar.analysis[first_k: k + 1]
    complete = k + 1 >= lookback
    # one extra analysis session before the window, so the first row's return and factor are known
    lo = calendar.analysis[first_k - 1] if first_k > 0 else sessions[0]
    all_days = [s.day for s in calendar.sessions if lo <= s.day <= as_of]
    known_days = set(all_days)
    analysis_set = set(calendar.analysis)

    notes = []
    resolve = _identity(conn, as_of, notes)
    rows = conn.execute(f"""
        SELECT trade_date, symbol, series, {", ".join(_column(f) for f in FIELDS)}
        FROM clean.stock_eod_1d WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date""",
                        [lo, as_of]).fetchall()

    by_id = defaultdict(dict)      # id -> day -> row tuple
    for row in rows:
        day, symbol = row[0], row[1]
        if day > as_of:            # belt and braces: the query already excludes these
            raise AssertionError("A row after as_of reached the panel")
        if day not in known_days:
            continue               # a day ref.trading_day does not know is not a session
        sid = resolve(symbol, day)
        if day in by_id[sid]:
            raise ValueError(f"{sid} has two rows on {day} (symbols {by_id[sid][day][1]} and {symbol})")
        by_id[sid][day] = row

    if ids is None:
        window = set(sessions)
        ids = tuple(sorted(s for s, days in by_id.items() if window & days.keys()))
    else:
        ids = tuple(ids)
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate security ids requested")
    T, N = len(sessions), len(ids)
    row_of = {d: i for i, d in enumerate(sessions)}
    raw = {f: np.full((T, N), np.nan) for f in FIELDS}
    series = np.full((T, N), None, dtype=object)
    symbol = np.full((T, N), None, dtype=object)
    ret = np.full((T, N), np.nan)
    reason = np.full((T, N), "no trade", dtype=object)
    factor = np.ones((T, N))
    events = []

    for j, sid in enumerate(ids):
        days = by_id.get(sid, {})
        last_row = None            # the latest earlier row of this security (any session)
        pending = 1.0              # factor seen on a Muhurat day, applied at the next analysis row
        for day in all_days:
            row = days.get(day)
            if row is None:
                continue
            values = dict(zip(FIELDS, row[3:]))
            f = _factor(values["prev_close"], last_row and dict(zip(FIELDS, last_row[3:]))["close"])
            if f != 1.0:
                events.append((sid, day, f))
            if day in analysis_set:
                i = row_of.get(day)
                if i is not None:
                    factor[i, j] = f * pending
                    for name, v in values.items():
                        raw[name][i, j] = v
                    series[i, j], symbol[i, j] = row[2], row[1]
                    ret[i, j], reason[i, j] = _one_session_return(days, day, calendar)
                pending = 1.0
            else:
                pending *= f
            last_row = row
    reason[~np.isnan(ret)] = None

    index_close, index_ret = _indexes(conn, indexes, sessions, calendar, lo, as_of)
    return Panel(as_of, tuple(sessions), ids, raw, series, symbol, ret, reason, factor, tuple(events),
                 index_close, index_ret, complete, tuple(notes))


def apply_actions(panel: Panel, actions) -> tuple[Panel, dict]:
    """The panel with an audited corporate-action register (intelligence.corporate_actions) applied to returns and
    factors, once. Raw prices are never changed. Events match on the dated symbol and the exact ex-date (never a
    nearby day; an ex-date inside the panel that is not a session is an error). The source's own factor at that
    cell (`panel.factor`, from NSE's previous close against the last traded close) decides:

      * share_count, source did not rebase the previous close (factor 1): the register's factor takes effect at the
        ex-date, so the return is close / (previous close x factor) - 1 and earlier prices are restated by
        `adjusted()` ("applied"). This is the case NSE's EQ bhavcopies show for MCX, KOTAKBANK, ANGELONE, LICI,
        ANANDRATHI, TRENT, CUB and TECHM in 2026 (raw previous close equal to the previous session's raw close).
      * share_count, source already rebased: its factor agrees with the register's to half a paisa on the previous
        close; nothing changes, so the factor is never applied twice ("source_adjusted").
      * share_count, any other source factor: the return is unknown ("factor_mismatch").
      * complex: the return is unknown ("unresolved").  verified_extreme: a real move, kept ("verified_extreme").
    The overnight gap on an unrebased reset stays unknown either way (live.sizing.action_breaks reads the raw
    prices, not this factor). A panel already carrying a register is refused."""
    import dataclasses
    if panel.register is not None:
        raise ValueError(f"corporate-action register {panel.register} already applied to this panel")
    days = {d: t for t, d in enumerate(panel.sessions)}
    ret, reason = panel.ret.copy(), panel.ret_reason.copy()
    factor = panel.factor.copy()
    p = np.asarray(panel.raw["prev_close"], float)
    applied, counts = [], {"applied": 0, "source_adjusted": 0, "factor_mismatch": 0, "unresolved": 0,
                           "verified_extreme": 0, "event_not_in_panel": 0}
    for e in actions.events:
        if not panel.sessions or not panel.sessions[0] <= e.ex_date <= panel.sessions[-1]:
            continue
        if e.ex_date not in days:
            raise ValueError(f"corporate action on a day that is not a session: {e.symbol} {e.ex_date}")
        t = days[e.ex_date]
        cols = [j for j in range(panel.N) if panel.symbol[t, j] == e.symbol]
        if not cols:
            counts["event_not_in_panel"] += 1
            continue
        for j in cols:
            if e.kind == "complex":
                ret[t, j], reason[t, j] = math.nan, "corporate action: unresolved complex action"
                counts["unresolved"] += 1
            elif e.kind == "share_count":
                fs = factor[t, j]
                if fs == 1.0:
                    factor[t, j] = e.factor
                    if np.isfinite(ret[t, j]):
                        ret[t, j] = (1.0 + ret[t, j]) / e.factor - 1.0
                    applied.append((panel.ids[j], e.ex_date, e.factor))
                    counts["applied"] += 1
                elif np.isfinite(p[t, j]) and abs(p[t, j] - e.factor * p[t, j] / fs) <= 0.005 + 1e-9:
                    counts["source_adjusted"] += 1
                else:
                    ret[t, j], reason[t, j] = math.nan, "corporate action: source factor disagrees with register"
                    counts["factor_mismatch"] += 1
            else:
                counts["verified_extreme"] += 1
    fp = getattr(actions, "fingerprint", "unnamed")
    out = dataclasses.replace(panel, ret=ret, ret_reason=reason, factor=factor,
                              events=tuple(sorted(panel.events + tuple(applied), key=lambda x: (x[1], str(x[0])))),
                              notes=panel.notes + (f"corporate-action register {fp} applied: {counts}",),
                              register=fp)
    return out, {"register": fp, "source": getattr(actions, "source", None), **counts}


def _column(name):
    return {"turnover": "turnover_rs"}.get(name, name)


def _finite_positive(x):
    return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0


def _factor(prev_close, last_close):
    if not (_finite_positive(prev_close) and _finite_positive(last_close)):
        return 1.0
    f = prev_close / last_close
    return 1.0 if abs(f - 1.0) <= FACTOR_TOLERANCE else f


def _one_session_return(days, day, calendar):
    """Return over exactly one analysis session, folding in any Muhurat session in between."""
    k = calendar.index(day)
    if k == 0:
        return math.nan, "no earlier session"
    previous = calendar.analysis[k - 1]
    if previous not in days:
        return math.nan, "gap: no trade on the previous session"
    growth = 1.0
    for d in calendar.muhurat_before(day) + (day,):
        row = days.get(d)
        if row is None:
            continue               # did not trade in the Muhurat session: the next prev_close spans it
        values = dict(zip(FIELDS, row[3:]))
        if not (_finite_positive(values["close"]) and _finite_positive(values["prev_close"])):
            return math.nan, "close or previous close missing"
        growth *= values["close"] / values["prev_close"]
    return growth - 1.0, None


def _indexes(conn, names, sessions, calendar, lo, as_of):
    T = len(sessions)
    closes = {n: np.full(T, np.nan) for n in names}
    rets = {n: np.full(T, np.nan) for n in names}
    if not names or not has_table(conn, "clean", "index_eod_1d"):
        return closes, rets
    found = defaultdict(dict)
    for day, name, close in conn.execute("""
        SELECT trade_date, index_name, close FROM clean.index_eod_1d
        WHERE trade_date BETWEEN ? AND ? AND index_name IN (SELECT unnest(?::VARCHAR[]))""",
                                         [lo, as_of, list(names)]).fetchall():
        if _finite_positive(close):
            found[name][day] = close
    for n in names:
        for i, day in enumerate(sessions):
            c = found[n].get(day)
            if c is None:
                continue
            closes[n][i] = c
            k = calendar.index(day)
            if k > 0 and calendar.analysis[k - 1] in found[n]:
                rets[n][i] = c / found[n][calendar.analysis[k - 1]] - 1.0  # an index has no adjustments
    return closes, rets


def _identity(conn, as_of, notes):
    """symbol, day -> security id. ISIN when intel.symbol_history exists, else the latest symbol."""
    if has_table(conn, "intel", "symbol_history"):
        spans = defaultdict(list)
        for sid, sym, start, end in conn.execute("""
            SELECT security_id, symbol, valid_from, valid_to FROM intel.symbol_history
            WHERE valid_from <= ?""", [as_of]).fetchall():
            spans[sym].append((start, end, sid))
        fallback = _renames(conn, as_of)

        def resolve(symbol, day):
            for start, end, sid in spans.get(symbol, ()):
                if start <= day and (end is None or day <= end):
                    return sid
            return fallback(symbol, day)
        notes.append("ids are ISINs from intel.symbol_history; unmapped symbols fall back to symbols")
        return resolve
    notes.append("ids are NSE symbols joined across renames (no intel.symbol_history)")
    return _renames(conn, as_of)


def _renames(conn, as_of):
    """Symbol -> the symbol it became, using renames effective on or before as_of only."""
    nxt = {}
    if has_table(conn, "ref", "symbol_change"):
        for old, new, eff in conn.execute("""
            SELECT old_symbol, new_symbol, effective_date FROM ref.symbol_change
            WHERE effective_date <= ? ORDER BY effective_date""", [as_of]).fetchall():
            nxt[old] = new

    def resolve(symbol, day):
        seen = set()
        while symbol in nxt and symbol not in seen:
            seen.add(symbol)
            symbol = nxt[symbol]
        return symbol
    return resolve
