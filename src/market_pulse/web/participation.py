"""OI participation: how many F&O stocks added or cut futures open interest in each chart bar.

For every 3-, 15- and 75-minute bar time, each stock in the configured F&O universe (config/universe.json,
"stocks") counts once, from the OI change (doi, wire field 9) of its own cash chart, exactly the value
/api/bars serves for that stock (web/bar_store.py: near + next monthly futures, MAIN's leg rule):

    A  additions   doi > 0
    R  reductions  doi < 0
    U  unchanged   doi == 0
    N  valid       A + R + U: stocks with an observed change in that bar
    M  missing     universe - N: no bar, or a bar whose change is not observable (a futures leg did not print,
                   a bad print, a stock with no futures mapped). Reported, never counted as unchanged.

The counts are signs only: one stock adding 10 contracts counts the same as one adding a million. They are not
the dashboard's "unusual" Added / Reduced counts, which keep only large changes.

Wire format of one row (a JSON array): [time, A, R, U, N, flags]; time is the bar start (Unix seconds) and
matches the chart bar of the same start; flags bit 1 = every counted stock's bar is closed, bit 2 = at least one
is provisional (WebSocket minutes not yet replaced by Kite history). The page derives percentages (A/N, R/N) and
breadth 100 x (A - R) / N from these integers (static/chart/layout.js).

The universe is today's list applied to every past session: a stock that joined F&O later is missing before it
joined, and a stock that has left is not counted at all (survivorship). Built in the background from the
stocks' chart bars (BarStore.ready_days), at chart warm-up priority; finished sessions are tallied once and
kept until any stock's bars for that session change. Replies never run SQL.
"""
import json
from datetime import datetime, timedelta
from threading import Lock, Thread
from time import monotonic, sleep

from market_pulse.admission import ADMISSION
from market_pulse.connectors.kite import history
from market_pulse.perf import note
from market_pulse.web.bar_store import CLOSED, INTERVALS, PROVISIONAL, page_end

# Seconds between passes over the universe while the market is open, and otherwise (Kite history repairs).
LIVE_SECONDS = 30
IDLE_SECONDS = 300
# A pass starts only this long after the chart warm-up (which builds the same stocks) was started.
START_DELAY = 20


def tally(stock_bars):
    """Rows [time, A, R, U, N, flags] from each stock's bars of one session and interval.

    stock_bars: one list of wire bars per stock (None or empty for a stock with no bars). Only the bar's time
    (0), flags (8) and OI change (9) are read. A time appears when at least one stock has a bar there."""
    counts = {}
    for bars in stock_bars:
        for bar in bars or ():
            row = counts.get(bar[0])
            if row is None:
                row = counts[bar[0]] = [0, 0, 0, True, False]
            change = bar[9]
            if change is not None:
                if change > 0:
                    row[0] += 1
                elif change < 0:
                    row[1] += 1
                else:
                    row[2] += 1
            row[3] = row[3] and bool(bar[8] & CLOSED)
            row[4] = row[4] or bool(bar[8] & PROVISIONAL)
    return [[t, a, r, u, a + r + u, (CLOSED if closed else 0) | (PROVISIONAL if provisional else 0)]
            for t, (a, r, u, closed, provisional) in sorted(counts.items())]


def _bars(item):
    return json.loads("[" + item.text() + "]") if item is not None and len(item.times) else []


def market_open(now):
    """Inside a regular session (and five minutes after its close, for the last bar)."""
    day = now.date()
    if not history.regular_day(day):
        return False
    opening = history.session_time(day, history.OPEN)
    close = history.session_time(day, history.regular_close(day)) + timedelta(minutes=5)
    return opening <= now <= close


class Participation:
    def __init__(self, store, symbols, clock=None):
        self.store = store
        self.symbols = list(dict.fromkeys(symbols))  # the configured universe, in order, once each
        self.clock = clock or store.clock
        self.lock = Lock()
        self.members = {}  # symbol -> cash instrument id, for the stocks that have one
        self.snapshots = {}  # instrument -> last good {interval: {day: DayBars}}
        self.tallies = {interval: {} for interval in INTERVALS}  # interval -> {day: (DayBars per stock, rows)}
        self.wanted = None  # oldest session asked for that the stocks' charts may not have loaded yet
        self.passes = 0
        self.failures = 0
        self.last_pass = None  # Unix seconds of the last finished pass
        self.thread = None

    # ---- universe ------------------------------------------------------------------------------
    def _universe(self):
        """symbol -> cash chart instrument for each configured stock found among the instruments."""
        cash = {}
        for spec in self.store.all_specs().values():
            if not spec.contract and not spec.index and spec.id.startswith("NSE:"):
                cash.setdefault(spec.underlying, spec.id)
        return {symbol: cash[symbol] for symbol in self.symbols if symbol in cash}

    # ---- one pass ----------------------------------------------------------------------------------
    def update(self, refresh=True):
        """Refresh every stock's chart bars and tally the sessions whose bars changed. Returns the rows built."""
        members = self._universe()
        back_to = self.wanted
        for instrument in members.values():
            ADMISSION.pause("warm")
            try:
                self.snapshots[instrument] = self.store.ready_days(instrument, refresh=refresh, back_to=back_to)
            except Exception:
                # A stock that failed this pass keeps its last good bars (a failure is not a missing stock).
                self.failures += 1
        built = 0
        tallies = {interval: {} for interval in INTERVALS}
        for interval in INTERVALS:
            days = sorted({day for instrument in members.values()
                           for day in self.snapshots.get(instrument, {}).get(interval, {})})
            old = self.tallies[interval]
            for day in days:
                items = tuple(self.snapshots.get(instrument, {}).get(interval, {}).get(day) for instrument in members.values())
                kept = old.get(day)
                # Same DayBars objects (held by the cache, so never reused) means the same bars: keep the tally.
                if kept is not None and len(kept[0]) == len(items) and all(a is b for a, b in zip(kept[0], items)):
                    tallies[interval][day] = kept
                    continue
                tallies[interval][day] = (items, tally(_bars(item) for item in items))
                built += 1
        with self.lock:
            self.members, self.tallies = members, tallies
            if back_to is not None and self.wanted == back_to:
                self.wanted = None
            self.passes += 1
            self.last_pass = int(self.clock().timestamp())
        note("participation", "pass")
        return built

    # ---- replies ---------------------------------------------------------------------------------
    def reply(self, interval, start, end, until=None, instrument=None):
        """JSON bytes: the rows with start <= time < end (Unix seconds), cut at `until` as the chart is."""
        if interval not in INTERVALS:
            raise ValueError("The chart offers 3-, 15- and 75-minute bars.")
        if until is not None:
            spec = self.store.spec(instrument) if instrument else None
            if spec is not None:
                until = page_end(spec, interval, until)
            end = min(end, until)
        first = datetime.fromtimestamp(start, history.IST).date()
        last = datetime.fromtimestamp(max(start, end - 1), history.IST).date()
        with self.lock:
            members, days = self.members, self.tallies[interval]
            loaded = min(days) if days else None
            pending = self.last_pass is None or loaded is None or first < loaded
            if pending and self.last_pass is not None and (self.wanted is None or first < self.wanted):
                self.wanted = first  # the next pass reads the stocks' older sessions
            rows = [row for day in sorted(days) if first <= day <= last
                    for row in days[day][1] if start <= row[0] < end]
            last_pass = self.last_pass
        head = {"interval": interval, "universe": len(self.symbols), "mapped": len(members),
                "pending": pending and not (last_pass is not None and self._exhausted(members)), "as_of": last_pass}
        body = json.dumps(head, separators=(",", ":"))[:-1]
        return (body + ',"rows":' + json.dumps(rows, separators=(",", ":")) + "}").encode()

    def _exhausted(self, members):
        """True when every stock's chart has read as far back as it can: older rows will never come."""
        with self.store.lock:
            entries = [self.store.entries.get(instrument) for instrument in members.values()]
        return bool(entries) and all(entry is not None and entry.exhausted for entry in entries)

    def state(self):
        with self.lock:
            return {"universe": len(self.symbols), "mapped": len(self.members), "passes": self.passes,
                    "failures": self.failures, "last_pass": self.last_pass,
                    "sessions": {interval: len(days) for interval, days in self.tallies.items()}}

    # ---- background --------------------------------------------------------------------------------
    def start(self, delay=START_DELAY):
        def run():
            sleep(delay)
            while True:
                began = monotonic()
                try:
                    with ADMISSION.background("warm", mark=False):
                        self.update()
                except Exception as exc:
                    self.failures += 1
                    print(f"OI participation pass failed ({type(exc).__name__}).", flush=True)
                wait = LIVE_SECONDS if market_open(self.clock()) else IDLE_SECONDS
                # A page asking for older sessions is served at the next live cadence, not after the idle wait.
                deadline = began + wait
                while monotonic() < deadline:
                    sleep(1)
                    if self.wanted is not None and monotonic() - began >= LIVE_SECONDS:
                        break
        if self.thread and self.thread.is_alive():
            return
        self.thread = Thread(target=run, name="oi-participation", daemon=True)
        self.thread.start()
