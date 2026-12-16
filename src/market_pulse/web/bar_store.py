"""Chart bars for the 3-, 15- and 75-minute charts, built once and then updated in place.

The chart used to rebuild weeks of one-minute data, plus every indicator, on each request.
This store reads the minutes once per instrument, keeps the finished 3-, 15- and 75-minute bars in
memory as ready-to-send JSON, and on each poll re-reads only today's minutes for that
instrument. A browser that already has the bars receives only the bars that changed.

Wire format of one bar (a JSON array, so replies stay small):
    [time, open, high, low, close, volume, oi, vwap, flags, doi, doi_avg, ov, ov_avg]
time is Unix seconds of the bar start; flags bit 1 = closed, bit 2 = provisional
(WebSocket minutes not yet replaced by Kite history). Missing values are null.
Cash and index charts take open interest from the near + next monthly futures (same roll rule as before).
doi is the bar's open-interest change (the MAIN pane's rule, calculations/main_oi.leg_changes): per futures leg,
close minus its close in the previous bar, or minus its own first print in this bar for the session's first bar
and the first bar after a gap. Every leg must print, or the bar has no change; a leg move over a quarter of the
previous session's OI is a bad print that blanks the bar and moves no leg (plan step A3).
doi_avg and ov_avg are the MAIN pane's averages as they stood when the bar's session opened (a step line):
EMA of the positive bar OI changes, and EMA of their OV ratio (100 x change / futures volume, kept when
0 < ratio <= 100), each updated once per completed session (main_oi.finish_session), length 750 bars at
3 minutes, 150 at 15 minutes and 30 at 75 minutes (the same span of time); until that many samples exist it is their mean.
ov is the bar's own OV ratio. Chart builds read WARM_DAYS of extra history first so the averages are warm.
"""
from array import array
from bisect import bisect_left
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, time, timedelta
import json
from threading import Condition, Event, Lock, Thread, current_thread
from time import monotonic, perf_counter, sleep

from market_pulse.connectors.kite import history
from market_pulse.admission import ADMISSION
from market_pulse.calculations.main_oi import EMA_LENGTH, Average, finish_session, leg_changes
from market_pulse.focus import FOCUS
from market_pulse.live_minutes import LIVE
from market_pulse.perf import RECORDER, note, stage
from market_pulse import price_kernel
from market_pulse.revisions import REVISIONS

INTERVALS = (3, 15, 75)
# Sessions sent on first load and per page when scrolling back (about 1,000, 625 and 125 bars).
PAGE_SESSIONS = {3: 8, 15: 25, 75: 25}
# Calendar days of minutes read per chunk from DuckDB.
CHUNK_DAYS = 45
OLDEST_DAYS = 400
REFRESH_SECONDS = 0.7
MAX_ENTRIES = 300
# Calendar days read before a chunk only to warm the ΔOI and OV averages (about 20 sessions).
WARM_DAYS = 30
# What session_days reads before one session for its carried OI level: first only the previous regular trading
# session (None), then a month of calendar days. The carried level is all the OI change needs from before the session.
SHORT_READS = (None, 30)
# Average length per chart interval: the MAIN pane's 750 three-minute slots, as the same span of time.
AVG_LENGTH = {interval: EMA_LENGTH * 3 // interval for interval in INTERVALS}
MAX_CURSORS = 3  # chart SQL can run on up to this many cursors at once; how many is set by `cursors`
CLOSED, PROVISIONAL = 1, 2
INDEX = ("NIFTY", "BANKNIFTY")
# The index charts that carry OI participation (web/participation.py), by underlying: the index chart itself only.
SCOPED = ("NIFTY", "BANKNIFTY")

# One-minute rows -> 3-, 15- and 75-minute bars inside DuckDB, with the same rules as
# pine_indicators.aggregate (tested against it): only regular sessions, buckets from 09:15,
# a bar ends at the session close, Kite history preferred over WebSocket minutes.
# `mem` holds the live collector's minutes that are not on disk yet (live_minutes.py; empty for older
# sessions). Each replaces the saved WebSocket row of the same minute, exactly as the writer's upsert will
# when it saves it, so the chart shows now what it will show after the save. Kite history still wins.
BARS_SQL = f"""
WITH s AS (SELECT unnest(?::VARCHAR[]) AS id, unnest(?::BIGINT[]) AS o, unnest(?::BIGINT[]) AS c),
mem AS (
    SELECT unnest(?::VARCHAR[]) AS instrument_id, to_timestamp(unnest(?::BIGINT[])) AS bar_start,
           unnest(?::DECIMAL(18,6)[]) AS open, unnest(?::DECIMAL(18,6)[]) AS high,
           unnest(?::DECIMAL(18,6)[]) AS low, unnest(?::DECIMAL(18,6)[]) AS close,
           unnest(?::BIGINT[]) AS volume, unnest(?::BIGINT[]) AS open_interest, unnest(?::BOOLEAN[]) AS closed,
           'kite_websocket' AS source, to_timestamp(unnest(?::DOUBLE[])) AS last_observed_at
),
u AS (
    SELECT instrument_id, bar_start, open, high, low, close, volume, open_interest, closed, source,
           last_observed_at
    FROM market.bars_1m b
    WHERE instrument_id IN (SELECT DISTINCT id FROM s) AND bar_start >= ? AND bar_start < ?
      AND NOT (source = 'kite_websocket' AND EXISTS (
          SELECT 1 FROM mem WHERE mem.instrument_id = b.instrument_id AND mem.bar_start = b.bar_start))
    UNION ALL
    SELECT * FROM mem
),
m AS (
    SELECT instrument_id AS id, epoch(bar_start)::BIGINT AS t, open::DOUBLE AS op, high::DOUBLE AS hi,
           low::DOUBLE AS lo, close::DOUBLE AS cl, volume AS v, open_interest AS oi, closed, source
    FROM u
    {history.PREFERRED_CANDLES}
),
j AS (
    SELECT m.*, s.c, n.minutes, s.o + (m.t - s.o) // (n.minutes * 60) * (n.minutes * 60) AS b
    FROM m JOIN s ON m.id = s.id AND m.t >= s.o AND m.t < s.c
    CROSS JOIN (SELECT unnest(?::INTEGER[]) AS minutes) n
)
SELECT id, minutes, b, arg_min(op, t), max(hi), min(lo), arg_max(cl, t),
       CASE WHEN count(v) = count(*) THEN sum(v) END,
       arg_max(oi, t) FILTER (WHERE oi IS NOT NULL),
       CASE WHEN count(v) = count(*) THEN sum((hi + lo + cl) / 3 * v) END,
       count(*), (least(b + minutes * 60, max(c)) - b) // 60,
       bool_and(closed) AND least(b + minutes * 60, max(c)) <= ?,
       bool_or(source != 'kite_historical'),
       arg_min(oi, t) FILTER (WHERE oi > 0)
FROM j GROUP BY id, minutes, b ORDER BY id, minutes, b
"""


def _num(value, places=None):
    if value is None:
        return None
    value = float(value)
    if places is not None:
        value = round(value, places)
    return int(value) if value.is_integer() else value


def _month(n):
    year, month = divmod(n, 12)
    return year, month + 1


class Spec:
    """What the chart needs to know about an instrument and, for cash, its futures legs."""

    def __init__(self, instrument, symbol, underlying, expiry, legs):
        self.id = instrument
        self.symbol = symbol
        self.underlying = underlying
        self.expiry = expiry
        self.contract = expiry is not None
        self.index = underlying in INDEX
        self.scope = underlying if underlying in SCOPED and not self.contract else None
        self.legs = legs  # futures id -> expiry, used for cash open interest
        self.months = {(e.year, e.month): key for key, e in legs.items()}
        self.ids = [instrument] if self.contract else [instrument, *legs]

    def describe(self):
        return {"id": self.id, "symbol": self.symbol, "underlying": self.underlying,
                "expiry": self.expiry, "exchange": self.id.split(":", 1)[0], "participation": self.scope}

    def oi_legs(self, day):
        """Near and next monthly futures for a cash session."""
        raw = day.year * 12 + day.month - 1
        key = self.months.get((day.year, day.month))
        actual = self.legs.get(key) or history.monthly_expiry(day.year, day.month)
        first = raw + (day > actual)
        return tuple(self.months.get(_month(first + offset)) for offset in range(2))


class DayBars:
    """One session of one interval, kept compact: the bars' JSON text joined into one string,
    where each bar starts (cuts), bar times, and for today a change stamp per bar."""
    __slots__ = ("times", "blob", "cuts", "stamps")

    def __init__(self, times, texts, stamps):
        self.times = array("q", times)
        self.blob = ",".join(texts)
        cuts, at = array("I"), 0
        for text in texts:
            cuts.append(at)
            at += len(text) + 1
        cuts.append(at)
        self.cuts = cuts
        self.stamps = array("I", stamps) if any(stamps) else None

    def text(self, stop=None):
        """Bars [0, stop) as JSON text without the surrounding brackets."""
        stop = len(self.times) if stop is None else stop
        return self.blob[:max(0, self.cuts[stop] - 1)]

    def bar(self, i):
        return self.blob[self.cuts[i]:self.cuts[i + 1] - 1]

    def stamp(self, i):
        return self.stamps[i] if self.stamps is not None else 0


def sessions(spec, ids, first_day, last_day):
    """Open and close (Unix seconds) of every regular session per instrument id."""
    names, opens, closes = [], [], []
    day = first_day
    while day <= last_day:
        if history.regular_day(day):
            opening = int(history.session_time(day, history.OPEN).timestamp())
            for key in ids:
                expiry = spec.expiry if key == spec.id else spec.legs.get(key)
                futures = expiry is not None
                close = history.regular_close(day, futures, spec.index and futures and day == expiry)
                names.append(key)
                opens.append(opening)
                closes.append(int(history.session_time(day, close).timestamp()))
        day += timedelta(days=1)
    return names, opens, closes


def oi_change(prints, same_day, opening_total):
    """One bar's open-interest change from (close, first) per futures leg: MAIN's rule (calculations/main_oi.py,
    leg_changes), all legs moving as one."""
    return leg_changes(prints, same_day, opening_total)


class Carry:
    """What one chart interval carries from session to session: the last OI level (for the bad-print
    check) and the two MAIN averages."""
    __slots__ = ("level", "add", "ov")

    def __init__(self, level=None, add=Average(), ov=Average()):
        self.level, self.add, self.ov = level, add, ov

    def value(self, average):
        return average.value if average.count else None


def assemble(spec, rows, now, carry=None):
    """SQL bucket rows -> ({interval: {session date: [bar arrays]}}, {interval: {session date: Carry}}).
    `carry` is each interval's Carry before the first row; the second result is the Carry after each day."""
    price = {interval: [] for interval in INTERVALS}
    legs_of = {}
    for key, minutes, stamp, *values in rows:
        if key == spec.id:
            price[minutes].append((stamp, *values))
        else:
            legs_of[key, minutes, stamp] = values[5], values[-1], values[4]
    result, carried = {}, {}
    stop = int(now.timestamp())
    for interval, bars in price.items():
        days = result[interval] = {}
        ends = carried[interval] = {}
        state = (carry or {}).get(interval) or Carry()
        length = AVG_LENGTH[interval]
        day = None
        step, last_stamp = interval * 60, None

        def finish():
            # MAIN updates its averages only with sessions that have ended.
            close = history.regular_close(day, spec.contract, spec.index and spec.contract and day == spec.expiry)
            add, ov = state.add, state.ov
            if history.session_time(day, close).timestamp() <= stop:
                if additions:
                    add = finish_session(add, tuple(additions), length)
                if ratios:
                    ov = finish_session(ov, tuple(ratios), length)
            ends[day] = Carry(level, add, ov)
            return ends[day]

        level = state.level
        for stamp, op, hi, lo, cl, volume, oi, pv, coverage, expected, closed, provisional, oi_first in bars:
            bar_day = datetime.fromtimestamp(stamp, history.IST).date()
            if bar_day != day:
                if day is not None:
                    state = finish()
                opening = history.session_time(bar_day, history.OPEN).timestamp()
                day, day_pv, day_volume, vwap_ok = bar_day, 0.0, 0, stamp == opening
                legs = spec.oi_legs(bar_day) if not spec.contract else ()
                opening_total, same_day, additions, ratios = state.level, {}, [], []
                last_stamp = None
                add_avg, ov_avg = state.value(state.add), state.value(state.ov)
            # Session VWAP (typical price x volume), stopped for the day once a minute is missing.
            if pv is not None:
                day_pv += pv
                day_volume += volume
            elif volume is None:
                vwap_ok = False
            if closed and coverage != expected and not spec.contract:
                vwap_ok = False
            vwap = day_pv / day_volume if day_volume and vwap_ok else None
            if spec.contract:
                prints, legs_volume = [(oi, oi_first)], volume
                bar_level = oi if oi and oi > 0 else None
            else:
                found = [legs_of.get((key, interval, stamp), (None, None, None)) if key else (None, None, None)
                         for key in legs]
                prints = [(close, first) for close, first, _ in found]
                volumes = [v for _, _, v in found if v is not None]
                legs_volume = sum(volumes) if volumes else None
                levels = [close for close, _ in prints]
                bar_level = sum(levels) if len(levels) == 2 and all(v and v > 0 for v in levels) else None
            if last_stamp is not None and stamp - last_stamp != step:
                same_day.clear()  # a missing bar: no leg has an adjacent print
            last_stamp = stamp
            delta = oi_change(prints, same_day, opening_total)
            ov = 100 * delta / legs_volume if delta is not None and legs_volume else None
            if delta is not None and delta > 0:
                additions.append(delta)
                if ov is not None and 0 < ov <= 100:
                    ratios.append(ov)
            if bar_level is not None:
                level = bar_level
            flags = (CLOSED if closed else 0) | (PROVISIONAL if provisional else 0)
            days.setdefault(bar_day, []).append(
                [stamp, _num(op), _num(hi), _num(lo), _num(cl), volume, bar_level, _num(vwap, 2), flags,
                 delta, _num(add_avg, 0), _num(ov, 3), _num(ov_avg, 3)])
        if day is not None:
            finish()
    return result, carried


def as_day(bars, old=None, stamp=0):
    """Pack a session's bars. A bar keeps its old stamp unless its text changed."""
    previous = {t: (old.bar(i), old.stamp(i)) for i, t in enumerate(old.times)} if old else {}
    times, texts, stamps = [], [], []
    for bar in bars:
        text = json.dumps(bar, separators=(",", ":"))
        known = previous.get(bar[0])
        times.append(bar[0])
        texts.append(text)
        stamps.append(known[1] if known and known[0] == text else stamp)
    return DayBars(times, texts, stamps)


class Entry:
    def __init__(self, spec):
        self.spec = spec
        self.bytes = 0  # memory held by the ready bars, about (see size())
        self.lock = Lock()
        self.days = {interval: {} for interval in INTERVALS}  # interval -> {date: DayBars}
        self.carry = {interval: {} for interval in INTERVALS}  # interval -> {date: Carry after that session}
        self.loaded_from = None  # earliest calendar date read
        self.exhausted = False
        self.today = None
        self.refreshed = 0.0
        self.ledger_checked = 0.0
        self.ledger = None
        self.version = 0  # bumps when any of today's bars changes
        self.inputs = None  # what today's bars were last built from (see BarStore._inputs)
        self.revision = 1  # bumps when older sessions are rebuilt; the browser then reloads

    def size(self):
        """Bytes held by this chart's ready bars: the JSON text plus the small arrays beside it."""
        total = 0
        for days in self.days.values():
            for item in days.values():
                total += len(item.blob) + 8 * len(item.times) + 4 * len(item.cuts) + (
                    4 * len(item.stamps) if item.stamps is not None else 0) + 200
        return total


class BarStore:
    def __init__(self, db, clock=lambda: datetime.now(history.IST), cursors=1, budget_mb=300):
        # Cursors of its own, made now on the calling thread: later threads never touch `db`. Up to
        # `cursors` chart queries run at once (latency plan Phase 4 benchmarks 1, 2 and 3).
        self.pool = [db.cursor() for _ in range(MAX_CURSORS)]
        self.free = list(self.pool)
        self.limit = max(1, min(MAX_CURSORS, int(cursors)))
        self.busy = 0
        self.pool_lock = Condition()
        self.budget = int(budget_mb * 1024 * 1024)  # memory for ready bars; least recently used go first
        self.evicted = 0
        self.clock = clock
        self.lock = Lock()
        self.entries = OrderedDict()
        self.specs = {}
        self.specs_read = 0.0
        self.warming = None
        self.stopping = Event()  # set at shutdown: the warm-up ends before its next chart
        self.held = 0  # OI participation passes running: the warm-up waits for them (see holding())

    def set_cursors(self, count):
        """How many chart queries may run at once (1 to MAX_CURSORS). Takes effect for the next query."""
        with self.pool_lock:
            self.limit = max(1, min(MAX_CURSORS, int(count)))
            self.pool_lock.notify_all()
        return self.limit

    def _query(self, statement, parameters=()):
        # Waiting for a free cursor is recorded apart from the query ("lock").
        with stage("lock"), ADMISSION.waiting():
            with self.pool_lock:
                while self.busy >= self.limit or not self.free:
                    self.pool_lock.wait()
                self.busy += 1
                cursor = self.free.pop()
        try:
            with stage("sql"):
                return cursor.execute(statement, parameters).fetchall()
        finally:
            with self.pool_lock:
                self.free.append(cursor)
                self.busy -= 1
                self.pool_lock.notify()

    def cash_quotes(self):
        """Latest cash/index price from warmed chart bars and the existing collector.
        Never build a chart, query DuckDB, or wait for a chart being built.
        """
        quotes = LIVE.cash_quotes()
        with self.lock:
            entries = [(key, entry) for key, entry in self.entries.items() if not entry.spec.contract]
        for key, entry in entries:
            if not entry.lock.acquire(blocking=False):
                continue
            try:
                days = entry.days[3]
                recent = sorted((day for day, bars in days.items() if len(bars.times)), reverse=True)[:2]
                if not recent:
                    continue
                latest = json.loads(days[recent[0]].bar(len(days[recent[0]].times) - 1))
                previous = (json.loads(days[recent[1]].bar(len(days[recent[1]].times) - 1))[4]
                            if len(recent) > 1 else None)
                if previous is not None:
                    # the previous close in today's share terms (price kernel): a split is not a crash
                    factor = price_kernel.live_factor(entry.spec.symbol, recent[0])
                    previous = None if factor is None else previous * factor
                live = quotes.get(key)
                if live is None or live["as_of"] < latest[0]:
                    quotes[key] = {"price": latest[4], "previous_close": previous, "as_of": latest[0]}
            finally:
                entry.lock.release()
        return quotes

    def memory(self):
        with self.lock:
            entries = list(self.entries.values())
        return {"entries": len(entries), "bytes": sum(e.bytes for e in entries), "budget": self.budget,
                "evicted": self.evicted, "cursors": self.limit}

    def _fit(self, keep):
        """Drop the least recently used charts while the ready bars use more than the budget."""
        with self.lock:
            total = sum(e.bytes for e in self.entries.values())
            for key in list(self.entries):
                if total <= self.budget or len(self.entries) <= 1:
                    break
                if key == keep:
                    continue
                total -= self.entries.pop(key).bytes
                self.evicted += 1

    # ---- instruments ---------------------------------------------------------------------
    def spec(self, instrument):
        with self.lock:
            if monotonic() - self.specs_read < 60 and instrument in self.specs:
                return self.specs[instrument]
        specs = self._read_specs()
        if instrument not in specs:
            raise ValueError("Choose an instrument from the active list.")
        return specs[instrument]

    def all_specs(self):
        """Every instrument's Spec, read again at most once a minute (OI participation maps its universe here)."""
        with self.lock:
            if monotonic() - self.specs_read < 60 and self.specs:
                return self.specs
        return self._read_specs()

    def _read_specs(self):
        rows = self._query("""
            SELECT i.instrument_id, i.trading_symbol, u.underlying, i.expiry
            FROM market.instruments i JOIN market.instrument_underlying u USING (instrument_id)
            QUALIFY row_number() OVER (PARTITION BY i.instrument_id ORDER BY u.mapped_on DESC) = 1
        """)
        futures = {}
        for identity, _, underlying, expiry in rows:
            if expiry is not None:
                futures.setdefault(underlying, {})[identity] = expiry
        specs = {identity: Spec(identity, symbol, underlying, expiry,
                                {} if expiry is not None else futures.get(underlying, {}))
                 for identity, symbol, underlying, expiry in rows}
        with self.lock:
            self.specs, self.specs_read = specs, monotonic()
        return specs

    def entry(self, instrument):
        with self.lock:
            entry = self.entries.get(instrument)
            if entry:
                self.entries.move_to_end(instrument)
                return entry
        spec = self.spec(instrument)
        with self.lock:
            entry = self.entries.setdefault(instrument, Entry(spec))
            self.entries.move_to_end(instrument)
            while len(self.entries) > MAX_ENTRIES:
                self.entries.popitem(last=False)
            return entry

    # ---- reading minutes -------------------------------------------------------------------
    def _build(self, spec, start, end, now, carry=None, live=False):
        """({interval: {session date: [bar arrays]}}, {interval: {session date: Carry}}) for minutes in
        [start, end). `carry` is the state before `start`; without it WARM_DAYS of older minutes are read
        first to warm the averages, and their bars are dropped. `live` adds the collector's minutes that
        are not on disk yet (today's build only)."""
        first_day = start.date()
        if carry is None:
            start = history.session_time(first_day - timedelta(days=WARM_DAYS), time.min)
        ids = [spec.id]
        if not spec.contract:
            # Only the futures that can be the near or next month inside the range.
            ids += [k for k, e in spec.legs.items()
                    if start.date() - timedelta(days=5) <= e <= end.date() + timedelta(days=70)]
        names, opens, closes = sessions(spec, ids, start.date(), end.date())
        if not names:
            return {interval: {} for interval in INTERVALS}, {interval: {} for interval in INTERVALS}
        memory = LIVE.rows(ids, int(start.timestamp()), int(end.timestamp())) if live else [[] for _ in range(10)]
        rows = self._query(BARS_SQL, [names, opens, closes, *memory, start, end, list(INTERVALS),
                                      int(now.timestamp())])
        built, carried = assemble(spec, rows, now, carry)
        for interval in INTERVALS:
            for day in [d for d in built[interval] if d < first_day]:
                del built[interval][day]
            for day in [d for d in carried[interval] if d < first_day]:
                del carried[interval][day]
        return built, carried

    @staticmethod
    def _carry_before(entry, day):
        """Each interval's Carry at the end of the last stored session before `day`, or None (then the
        build warms up from older minutes itself)."""
        carry = {}
        for interval in INTERVALS:
            earlier = [d for d in entry.carry[interval] if d < day]
            if not earlier:
                return None
            carry[interval] = entry.carry[interval][max(earlier)]
        return carry

    def _store(self, entry, built):
        bars, carried = built
        for interval in INTERVALS:
            for day, rows in bars[interval].items():
                entry.days[interval][day] = as_day(rows)
            entry.carry[interval].update(carried[interval])

    def _load_back(self, entry, now):
        """Read the next older chunk of minutes. Returns False once nothing older exists."""
        if entry.exhausted:
            return False
        end_day = entry.loaded_from or now.date() + timedelta(days=1)
        start_day = end_day - timedelta(days=CHUNK_DAYS)
        start = history.session_time(start_day, time.min)
        built = self._build(entry.spec, start, history.session_time(end_day, time.min), now,
                            live=end_day > now.date())
        self._store(entry, built)
        entry.loaded_from = start_day
        if not any(built[0].values()):
            older = self._query("""SELECT max(bar_start) FROM market.bars_1m
                WHERE instrument_id=? AND bar_start < ?""", [entry.spec.id, start])[0][0]
            if older is None or (now.date() - start_day).days > OLDEST_DAYS:
                entry.exhausted = True
                return False
            # Skip the empty stretch straight to the older data.
            entry.loaded_from = older.astimezone(history.IST).date() + timedelta(days=1)
        return True

    @staticmethod
    def _inputs(entry, now):
        """Everything today's bars depend on, read before the query (so never newer than the data): saved
        live minutes, Kite history, the collector's unsaved minutes of these instruments, and the clock
        minute (a bar closes when its time is up, even with no new tick)."""
        return (REVISIONS.live, REVISIONS.history, LIVE.stamp(entry.spec.ids), int(now.timestamp()) // 60)

    @staticmethod
    def _ledger(spec):
        """The Kite history change counter (revisions.py), read before the minutes it labels."""
        return REVISIONS.history

    def _refresh(self, entry, now):
        """Bring today's bars up to date and rebuild older sessions that Kite history revised."""
        clock = monotonic()
        today = now.date()
        if entry.loaded_from is None:
            started = perf_counter()
            entry.ledger, entry.ledger_checked = self._ledger(entry.spec), clock
            entry.inputs = self._inputs(entry, now)  # read before the minutes (see _inputs)
            self._load_back(entry, now)
            while len(entry.days[15]) < PAGE_SESSIONS[15] and self._load_back(entry, now):
                pass
            entry.today, entry.refreshed = today, clock
            note("chart", "built")
            RECORDER.record("chart", "build", perf_counter() - started, instrument=entry.spec.id,
                            sessions=len(entry.days[15]), thread=current_thread().name)
            return
        if clock - entry.refreshed < REFRESH_SECONDS:
            return
        rebuild_from = entry.today if entry.today != today else None
        ledger = self._ledger(entry.spec)
        if ledger != entry.ledger:
            # Kite history changed rows; rebuild the older sessions of this chart it really changed.
            first = REVISIONS.history_first_day(entry.spec.ids, entry.ledger or 0)
            if first is not None:
                first_day = max(first, entry.loaded_from)
                if first_day < today:
                    rebuild_from = min(rebuild_from or first_day, first_day)
            entry.ledger = ledger
        entry.ledger_checked = clock
        if rebuild_from is not None:
            built = self._build(entry.spec, history.session_time(rebuild_from, time.min),
                                history.session_time(today, time.min), now, self._carry_before(entry, rebuild_from))
            for interval in INTERVALS:
                for day in [d for d in entry.days[interval] if rebuild_from <= d < today]:
                    del entry.days[interval][day]
                for day in [d for d in entry.carry[interval] if rebuild_from <= d]:
                    del entry.carry[interval][day]
            self._store(entry, built)
            entry.revision += 1
        inputs = self._inputs(entry, now)
        if rebuild_from is None and inputs == entry.inputs and entry.today == today:
            # Nothing that today's bars are built from has changed: no SQL.
            entry.refreshed = clock
            note("chart", "unchanged")
            return
        fresh, carried = self._build(entry.spec, history.session_time(today, time.min), now, now,
                                     self._carry_before(entry, today), live=True)
        for interval in INTERVALS:
            entry.carry[interval].update(carried[interval])
        entry.inputs = inputs
        stamp, changed = entry.version + 1, False
        for interval in INTERVALS:
            built = fresh[interval].get(today, [])
            old = entry.days[interval].get(today)
            day = as_day(built, old, stamp)
            if built:
                entry.days[interval][today] = day
            else:
                entry.days[interval].pop(today, None)
            changed |= (day.stamps is not None and stamp in day.stamps) or bool(old and len(old.times) > len(day.times))
        if changed:
            entry.version = stamp
        entry.today, entry.refreshed = today, clock

    # ---- replies -----------------------------------------------------------------------------
    def bars(self, instrument, interval, *, version=None, revision=None, before=None, until=None):
        """JSON bytes for the chart. See the module docstring for the bar format."""
        if interval not in INTERVALS:
            raise ValueError("The chart offers 3-, 15- and 75-minute bars.")
        now = self.clock()
        entry = self.entry(instrument)
        FOCUS.seen(entry.spec.ids)  # a person is looking: Kite history repairs it first
        with stage("lock"), ADMISSION.waiting():
            entry.lock.acquire()
        try:
            return self._bars(entry, interval, now, version, revision, before, until)
        finally:
            entry.bytes = entry.size()
            entry.lock.release()
            self._fit(instrument)

    def _bars(self, entry, interval, now, version, revision, before, until):
        self._refresh(entry, now)
        days = entry.days[interval]
        head = {"instrument": entry.spec.describe(), "interval": interval,
                "revision": entry.revision, "version": entry.version}
        if before is not None:
            texts, more = self._page(entry, interval, now, end=before)
            return self._reply(head | {"kind": "older", "more": more}, texts)
        if until is not None:
            until = page_end(entry.spec, interval, until)
            texts, more = self._page(entry, interval, now, end=until)
            return self._reply(head | {"kind": "full", "more": more, "live": False}, texts)
        if version is not None and revision == entry.revision:
            texts = [item.bar(i) for item in (days[d] for d in sorted(days)) if item.stamps is not None
                     for i, s in enumerate(item.stamps) if s > version]
            return self._reply(head | {"kind": "changes"}, texts)
        texts, more = self._page(entry, interval, now, end=None)
        return self._reply(head | {"kind": "full", "more": more, "live": True}, texts)

    def _page(self, entry, interval, now, end):
        """The newest PAGE_SESSIONS sessions whose bars start before `end` (Unix seconds)."""
        wanted = PAGE_SESSIONS[interval]
        end_day = datetime.fromtimestamp(end, history.IST).date() if end is not None else None
        while True:
            days = entry.days[interval]
            order = sorted(d for d in days if end_day is None or d <= end_day)
            if len(order) > wanted or not self._load_back(entry, now):
                break
        texts = []
        for day in order[-wanted:]:
            item = days[day]
            text = item.text(None if end is None else bisect_left(item.times, end))
            if text:
                texts.append(text)
        return texts, len(order) > wanted or not entry.exhausted

    @staticmethod
    def _reply(head, texts):
        note("reply", head.get("kind"))
        body = json.dumps(head, separators=(",", ":"), default=str)[:-1]
        return (body + ',"bars":[' + ",".join(texts) + "]}").encode()

    def ready_days(self, instrument, refresh=True, back_to=None):
        """{interval: {session date: DayBars}} as this instrument's chart serves them now: the very bar objects
        /api/bars sends (OI participation counts each stock's own OI change from these). `refresh` brings
        today's bars up to date first, as a poll would; `back_to` (a date) reads older chunks until that day is
        loaded or nothing older exists. Background callers only: this can run chart SQL."""
        entry = self.entry(instrument)
        with entry.lock:
            now = self.clock()
            if refresh or entry.loaded_from is None:
                self._refresh(entry, now)
            while back_to is not None and entry.loaded_from > back_to and self._load_back(entry, now):
                pass
            # DayBars are replaced, never changed in place, so a shallow copy is a consistent snapshot.
            days = {interval: dict(entry.days[interval]) for interval in INTERVALS}
            entry.bytes = entry.size()
        self._fit(instrument)
        return days

    def session_days(self, instrument, day):
        """One stock's session_days_many()."""
        return self.session_days_many([instrument], day)[instrument]

    def session_days_many(self, instruments, day):
        """{instrument: {interval: {day: DayBars}} or None}: one session of each chart, with the same time, flags and
        OI change (wire fields 0, 8 and 9) as the chart serves, read without loading the charts' weeks of history
        (OI participation's first counts, web/participation.py). The charts not loaded yet are read together, in
        one query. Fields 10 and 12, the MAIN averages, are not warmed here: callers read only 0, 8 and 9. None for
        a chart where this short read cannot guarantee those fields; the caller then loads the chart (ready_days).

        Why a short read is exact: a bar's OI change depends only on its own session's prints and on the OI level
        carried into the session, which is used only for the bad-print check. That level is the last valid bar
        level before the session, so a read that starts at the previous trading session and finds a valid level there
        carries exactly the level the chart's longer read carries. Where no earlier session in the read has one,
        the read is widened once (SHORT_READS), then None. A stock missing a futures leg that day has no OI change
        whatever level is carried. A chart that has already loaded `day` answers from its own bars, with no SQL."""
        result, cold = {}, []
        now = self.clock()
        for instrument in instruments:
            entry = self.entry(instrument)
            with entry.lock:
                if entry.loaded_from is not None and entry.loaded_from <= day:
                    if day >= now.date():
                        self._refresh(entry, now)
                    result[instrument] = {interval: ({day: entry.days[interval][day]} if day in entry.days[interval]
                                                     else {}) for interval in INTERVALS}
                    continue
            if day > now.date():
                result[instrument] = {interval: {} for interval in INTERVALS}
            else:
                cold.append(entry.spec)
        live = day == now.date()
        end = now if live else history.session_time(day + timedelta(days=1), time.min)
        for lookback in SHORT_READS:
            if not cold:
                break
            first = day - timedelta(days=lookback or 1)
            while lookback is None and not history.regular_day(first):
                first -= timedelta(days=1)  # back over a weekend or holiday to the session before
            start = history.session_time(first, time.min)
            built = self._build_many(cold, start, end, now, live)
            widen = []
            for spec in cold:
                bars, carried = built[spec.id]
                legs = spec.oi_legs(day) if not spec.contract else (spec.id,)
                exact = True
                for interval in INTERVALS:
                    if day not in bars[interval] or not (legs and all(legs)):
                        continue
                    earlier = [d for d in carried[interval] if d < day]
                    if not earlier or carried[interval][max(earlier)].level is None:
                        exact = False  # the carried level could come from further back: read more
                        break
                if exact:
                    result[spec.id] = {interval: ({day: as_day(bars[interval][day])} if day in bars[interval] else {})
                                       for interval in INTERVALS}
                else:
                    widen.append(spec)
            cold = widen
        for spec in cold:
            note("chart", "session read widened to the chart")
            result[spec.id] = None
        return result

    def _build_many(self, specs, start, end, now, live):
        """{instrument: assemble() result} for minutes in [start, end), every chart from an empty Carry, in one
        query (BARS_SQL groups rows by instrument id, so each chart gets exactly its own rows)."""
        owner, names, opens, closes = {}, [], [], []
        for spec in specs:
            ids = [spec.id]
            if not spec.contract:
                ids += [k for k, e in spec.legs.items()
                        if start.date() - timedelta(days=5) <= e <= end.date() + timedelta(days=70)]
            if any(owner.get(key, spec.id) != spec.id for key in ids) and len(specs) > 1:
                # Two charts reading one instrument (never two stocks): each on its own, so each gets every row.
                return {k: v for one in specs for k, v in self._build_many([one], start, end, now, live).items()}
            for key in ids:
                owner[key] = spec.id
            n, o, c = sessions(spec, ids, start.date(), end.date())
            names += n
            opens += o
            closes += c
        rows_of = {spec.id: [] for spec in specs}
        if names:
            ids = list(dict.fromkeys(names))
            memory = LIVE.rows(ids, int(start.timestamp()), int(end.timestamp())) if live else [[] for _ in range(10)]
            for row in self._query(BARS_SQL, [names, opens, closes, *memory, start, end, list(INTERVALS),
                                              int(now.timestamp())]):
                rows_of[owner[row[0]]].append(row)
        return {spec.id: assemble(spec, rows_of[spec.id], now, {i: Carry() for i in INTERVALS}) for spec in specs}

    # ---- warming -------------------------------------------------------------------------------
    def warm(self, instruments, pause=0.05, delay=0):
        """Build the given instruments in the background so their first open is instant."""
        def run():
            sleep(delay)
            # Lowest priority: each chart waits while anything more urgent runs (admission.py).
            with ADMISSION.background("warm", mark=False):
                for instrument in instruments:
                    while self.held and not self.stopping.is_set():
                        sleep(0.1)  # a participation pass, which a person asked for, goes first
                    if self.stopping.is_set():
                        return
                    ADMISSION.pause("warm")
                    try:
                        entry = self.entry(instrument)
                        with entry.lock:
                            self._refresh(entry, self.clock())
                            entry.bytes = entry.size()
                        self._fit(instrument)
                    except Exception:
                        continue
                    sleep(pause)
        if self.warming and self.warming.is_alive():
            return
        self.warming = Thread(target=run, name="chart-warm", daemon=True)
        self.warming.start()

    @contextmanager
    def holding(self):
        """While inside, the warm-up waits before its next chart. OI participation passes hold it: a person is
        looking at the NIFTY 50 or NIFTY BANK chart, and the pass loads the same stock charts the warm-up would."""
        with self.lock:
            self.held += 1
        try:
            yield
        finally:
            with self.lock:
                self.held -= 1

    def stop(self, wait=5):
        """Stop the warm-up before its next chart and wait for it a little: a chart it is building now is cut
        short at shutdown by the database gate (storage/db_gate.py), which interrupts its query."""
        self.stopping.set()
        warming = self.warming
        if warming is not None and warming.is_alive():
            warming.join(wait)


def page_end(spec, interval, until):
    """Where a replay that ends at `until` (Unix seconds) stops showing bars of `interval`.

    A dashboard replay can end between 75-minute boundaries. Never return a cached full candle containing
    prices or OI after that point. Show completed buckets only until the relevant regular session(s) have ended."""
    if interval != 75:
        return until
    cut = datetime.fromtimestamp(until, history.IST)
    opening = history.session_time(cut.date(), history.OPEN)
    _, _, closes = sessions(spec, spec.ids, cut.date(), cut.date())
    if closes and opening <= cut and until < max(closes):
        span = interval * 60
        start = int(opening.timestamp())
        until = start + (until - start) // span * span
    return until


def cutoff(day, slot):
    """Unix seconds where a selected day (and optional 15-minute slot) ends."""
    if slot is not None:
        return int((history.session_time(day, history.OPEN) + timedelta(minutes=15 * (slot + 1))).timestamp())
    return int(history.session_time(day + timedelta(days=1), time.min).timestamp())
