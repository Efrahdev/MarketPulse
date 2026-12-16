"""OI participation: how many stocks of an index's universe made an unusual futures OI move in each chart bar.

Scope (owner, 16 Dec 2026): only two charts have it, each with its own universe.
    NIFTY 50 (the index chart, not its futures)    every configured F&O stock (config/universe.json, "stocks")
    NIFTY BANK                                     the configured F&O stocks in NSE's "Banks" industry
                                                   (config/stock_reference.csv -> config/nse_industries.csv)
Every other chart (stocks, futures, other indices) has no participation: /api/participation answers 404 and the
page neither draws the pane nor asks. The universe size is the denominator the page reports ("N of universe").

What counts (owner, 16 Dec 2026: "unusual" moves only, at every timeframe, no "steady" count). For every 3-, 15-
and 75-minute bar time, each stock of the universe counts once, from two values of its own cash chart bar, exactly
as /api/bars serves them for that stock (web/bar_store.py):
    change   wire field 9, the bar's futures OI change (near + next monthly futures, MAIN's leg rule)
    average  wire field 10, the same chart's OI change average for that timeframe: the dashed step line its OI
             change pane draws and shades against (MAIN's average of OI additions, 750 / 150 / 30 bars at 3 / 15 /
             75 minutes, fixed at the session's open from sessions that had ended: no look-ahead)

    A  added     change >= average                  (an OI rise at least as large as the stock's own average)
    R  reduced   -change >= average                 (an OI fall at least as large as that same average)
    U  the rest  any other observed change, 0 included (wire only: the page does not show it)
    N  valid     A + R + U: stocks with an observed change and an average > 0
    M  missing   universe - N: no bar, a change that is not observable (a futures leg did not print, a bad print,
                 no futures mapped), or no average yet (no OI addition in the chart's history). Never counted as
                 a stock without an unusual move.

That is exactly the chart's own shading rule (static/chart/app.js strength(): a bar with |change| / average < 1 is
drawn faded, at 1 or more at full strength), so a stock counts as added or reduced exactly when its own chart draws
that bar at full strength, at "1.0× avg" or more in its legend. Both directions use the one average the chart
shows, which MAIN builds from additions only. The Home page's 15-minute Added / Reduced counts use their own
yardstick (legacy_view, 19 sessions), so at 15 minutes the two need not match exactly.

Wire format of one row (a JSON array): [time, A, R, U, N, flags]; time is the bar start (Unix seconds) and
matches the chart bar of the same start; flags bit 1 = every counted stock's bar is closed, bit 2 = at least one
is provisional (WebSocket minutes not yet replaced by Kite history). The page derives percentages (A/N, R/N) and
breadth 100 x (A - R) / N from these integers (static/chart/layout.js): N, the base, is every stock with usable
data, not only the unusual ones.

The universe is today's list applied to every past session: a stock that joined F&O later is missing before it
joined, and a stock that has left is not counted at all (survivorship). Built in the background from the
stocks' chart bars (BarStore.ready_days), at chart warm-up priority; finished sessions are tallied once and
kept until any stock's bars for that session change. Replies never run SQL.

First counts. The average depends on the chart's own history read (weeks of minutes before the session; a
shorter read gives a different average), so no short read can give the exact count: a universe's counts are
published once every stock's chart is loaded, and the reply stays "pending" until then, with the number of its
stocks whose charts are loaded ("ready"). The start-up warm-up loads every stock's chart anyway; a pass holds it
and loads the universe's stocks first. The banks go before the 220, a universe asked for mid-pass goes before
the rest of the other's pass, and older sessions a chart scrolled back to come last (Participation.update).

Lifecycle: nothing runs at start-up. The first request from one of the two charts starts the background passes,
which cover only the universes asked for in the last IDLE_STOP seconds and end when none has been asked for;
Participation.stop() (server_close) ends them before the database is checkpointed and closed.
"""
import json
from datetime import datetime, timedelta
from threading import Event, Lock, Thread
from time import monotonic, sleep

from market_pulse.admission import ADMISSION
from market_pulse.connectors.kite import history
from market_pulse.perf import note
from market_pulse.web.bar_store import CLOSED, INTERVALS, PROVISIONAL, SCOPED, page_end

# Seconds between passes over the universe while the market is open, and otherwise (Kite history repairs).
LIVE_SECONDS = 30
IDLE_SECONDS = 300
# The passes stop when no chart has asked for a universe for this long, and start again on the next request.
IDLE_STOP = 600
BANK_INDUSTRY = "Banks"


def tally(stock_bars):
    """Rows [time, A, R, U, N, flags] from each stock's bars of one session and interval (module docstring).

    stock_bars: one list of wire bars per stock (None or empty for a stock with no bars). Only the bar's time
    (0), flags (8), OI change (9) and OI change average (10) are read. A time appears when at least one stock
    has a bar there."""
    counts = {}
    for bars in stock_bars:
        for bar in bars or ():
            row = counts.get(bar[0])
            if row is None:
                row = counts[bar[0]] = [0, 0, 0, True, False]
            change, average = bar[9], bar[10]
            if change is not None and average is not None and average > 0:
                if change >= average:
                    row[0] += 1
                elif -change >= average:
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


def universes(symbols, classify):
    """The two scopes' universes from the configured F&O stocks. classify(symbol) -> (company, sector, industry)
    as market_view.reference() gives it, or None. NSE's classification has no "Banking" sector: the banks are the
    industry "Banks" (private, public and other banks) of the Financial Services sector."""
    symbols = list(dict.fromkeys(symbols))
    return {"NIFTY": symbols,
            "BANKNIFTY": [s for s in symbols if (classify(s) or ("", "", ""))[2] == BANK_INDUSTRY]}


class Participation:
    def __init__(self, store, universes, clock=None, autostart=True):
        """universes: scope key ("NIFTY", "BANKNIFTY") -> configured symbols, in order. autostart: a request
        starts the background passes (tests pass False and call update() themselves)."""
        unknown = set(universes) - set(SCOPED)
        if unknown:
            raise ValueError(f"No participation scope {sorted(unknown)}.")
        self.store = store
        self.universes = {key: list(dict.fromkeys(symbols)) for key, symbols in universes.items()}
        self.clock = clock or store.clock
        self.lock = Lock()
        self.members = {key: {} for key in self.universes}  # scope -> {symbol: cash instrument id}
        self.snapshots = {}  # instrument -> last good {interval: {day: DayBars}}
        # scope -> interval -> {day: (DayBars per stock, rows)}
        self.tallies = {key: {interval: {} for interval in INTERVALS} for key in self.universes}
        self.asked = {}  # scope -> monotonic time of the last request for it
        self.wanted = None  # oldest session asked for that the stocks' charts may not have loaded yet
        self.first_asked = {}  # scope -> monotonic time of its first request since start
        self.first_counts = {}  # scope -> seconds from that request to its first published counts
        self.passes = 0
        self.failures = 0
        self.last_pass = {key: None for key in self.universes}  # Unix seconds of the last pass covering it
        self.thread = None
        self.stopping = Event()
        self.autostart = autostart

    # ---- scope -----------------------------------------------------------------------------------
    def scope(self, instrument):
        """The scope key of a chart instrument, or None: only the NIFTY and BANKNIFTY index charts have one."""
        try:
            spec = self.store.spec(instrument) if instrument else None
        except ValueError:  # not an active instrument
            return None
        key = spec.scope if spec is not None else None
        return key if key in self.universes else None

    def _universe(self, key):
        """symbol -> cash chart instrument for each stock of a scope's universe found among the instruments."""
        cash = {}
        for spec in self.store.all_specs().values():
            if not spec.contract and not spec.index and spec.id.startswith("NSE:"):
                cash.setdefault(spec.underlying, spec.id)
        return {symbol: cash[symbol] for symbol in self.universes[key] if symbol in cash}

    def _active_locked(self):
        now = monotonic()
        return [key for key in self.universes if key in self.asked and now - self.asked[key] < IDLE_STOP]

    def _active(self):
        with self.lock:
            return self._active_locked()

    # ---- one pass ----------------------------------------------------------------------------------
    def update(self, refresh=True, scopes=None, follow=False):
        """Refresh the stocks' chart bars of the given scopes (default: every scope) and tally the sessions whose
        bars changed. Returns the number of session tallies built. `follow` adds, between two reads, a scope a
        chart asked for after the pass began (the background passes).

        Order of work, chosen afresh before each read: each stock's chart (ready_days), published per scope as
        soon as that scope's stocks are done, then older sessions a chart scrolled back to. Smaller universes go
        first (NIFTY BANK's banks before the 220), and a universe asked for mid-pass joins ahead of the rest of
        the other's pass. Counting is tally() of each stock's wire fields 9 and 10 (module docstring): the exact
        average needs the chart's own history read, so there is no shorter first read (Dot's archive QA, 16 Dec
        2026: a cold chart build is about 1.5 s a stock on the Windows archive)."""
        keys = list(self.universes) if scopes is None else [key for key in scopes if key in self.universes]
        back_to = self.wanted
        members, published, older_published, built = {}, set(), set(), 0
        refreshed, older = set(), set()  # this pass: instruments done per step
        while not self.stopping.is_set():
            if follow:
                keys += [key for key in self._active() if key not in keys]
            order = sorted(keys, key=lambda key: len(self.universes[key]))
            for key in order:
                if key not in members:
                    members[key] = self._universe(key)
            task = self._next(order, members, refreshed, older, published, older_published, back_to)
            if task is None:
                break
            kind, key, instrument = task
            if kind == "publish":
                built += self._publish(key, members[key])
                (older_published if back_to is not None and key in published else published).add(key)
                continue
            # A universe's first counts wait like a pre-build (at most 0.5 s a stock, only behind a person's request or
            # the live collector) while it has none: a person is looking at its chart. Later passes wait at warm
            # priority (up to 5 s a stock, 60 s a pass), behind every other kind of work (admission.py).
            ADMISSION.pause("snapshot" if kind == "full" and self.last_pass[key] is None else "warm")
            try:
                if kind == "full":
                    self.snapshots[instrument] = self.store.ready_days(instrument, refresh=refresh)
                else:
                    self.snapshots[instrument] = self.store.ready_days(instrument, refresh=False, back_to=back_to)
            except Exception:
                # A stock that failed keeps its last good bars (a failure is not a missing stock).
                self.failures += 1
            (refreshed if kind == "full" else older).add(instrument)
        else:
            return built  # stopped mid-pass: not a pass
        with self.lock:
            if back_to is not None and self.wanted == back_to:
                self.wanted = None
            self.passes += 1
        note("participation", "pass")
        return built

    def _next(self, order, members, refreshed, older, published, older_published, back_to):
        """The next piece of work, in the order update() describes: (kind, scope, instrument) or None."""
        for key in order:
            if key in published:
                continue
            for instrument in members[key].values():
                if instrument not in refreshed:
                    return "full", key, instrument
            return "publish", key, None
        if back_to is not None:
            for key in order:
                if key in older_published:
                    continue
                for instrument in members[key].values():
                    if instrument not in older:
                        return "older", key, instrument
                return "publish", key, None
        return None

    def _publish(self, key, found):
        """Publish one scope's tallies from the stocks' charts (steps 2 and 3 of update())."""
        built = 0
        tallies = {interval: {} for interval in INTERVALS}
        instruments = list(found.values())
        for interval in INTERVALS:
            days = sorted({day for instrument in instruments
                           for day in self.snapshots.get(instrument, {}).get(interval, {})})
            old = self.tallies[key][interval]
            for day in days:
                items = tuple(self.snapshots.get(instrument, {}).get(interval, {}).get(day) for instrument in instruments)
                kept = old.get(day)
                # Same DayBars objects (held by the cache, so never reused) means the same bars: keep the tally.
                if kept is not None and len(kept[0]) == len(items) and all(a is b for a, b in zip(kept[0], items)):
                    tallies[interval][day] = kept
                    continue
                tallies[interval][day] = (items, tally(_bars(item) for item in items))
                built += 1
        stamp = int(self.clock().timestamp())
        with self.lock:
            self.members[key], self.tallies[key] = found, tallies
            self.last_pass[key] = stamp
            if key not in self.first_counts and key in self.first_asked:
                self.first_counts[key] = round(monotonic() - self.first_asked[key], 2)
        return built

    # ---- replies ---------------------------------------------------------------------------------
    def reply(self, interval, start, end, until=None, instrument=None):
        """JSON bytes: the rows with start <= time < end (Unix seconds), cut at `until` as the chart is.
        LookupError for an instrument outside the scope (the server answers 404)."""
        if interval not in INTERVALS:
            raise ValueError("The chart offers 3-, 15- and 75-minute bars.")
        key = self.scope(instrument)
        if key is None:
            raise LookupError("OI participation is shown on the NIFTY 50 and NIFTY BANK charts only.")
        if until is not None:
            end = min(end, page_end(self.store.spec(instrument), interval, until))
        first = datetime.fromtimestamp(start, history.IST).date()
        last = datetime.fromtimestamp(max(start, end - 1), history.IST).date()
        with self.lock:
            self.asked[key] = monotonic()
            self.first_asked.setdefault(key, self.asked[key])
            members, days, last_pass = self.members[key], self.tallies[key][interval], self.last_pass[key]
            loaded = min(days) if days else None
            pending = last_pass is None or loaded is None or first < loaded
            if pending and last_pass is not None and (self.wanted is None or first < self.wanted):
                self.wanted = first  # the next pass reads the stocks' older sessions
            found = {day: rows for day, (_, rows) in days.items() if first <= day <= last}
            rows = [row for day in sorted(found) for row in found[day] if start <= row[0] < end]
        if self.autostart:
            self.start()  # the first request starts the passes (they stop again when no chart asks)
        if last_pass is None:
            members = self._universe(key)  # not published yet: how far the first counts are
        head = {"interval": interval, "scope": key, "universe": len(self.universes[key]), "mapped": len(members),
                "ready": self._loaded(members),
                "pending": pending and not (last_pass is not None and self._exhausted(members)), "as_of": last_pass}
        body = json.dumps(head, separators=(",", ":"))[:-1]
        return (body + ',"rows":' + json.dumps(rows, separators=(",", ":")) + "}").encode()

    def _loaded(self, members):
        """How many of these stocks' charts are loaded (the counts need every one; module docstring)."""
        with self.store.lock:
            entries = [self.store.entries.get(instrument) for instrument in members.values()]
        return sum(1 for entry in entries if entry is not None and entry.loaded_from is not None)

    def _exhausted(self, members):
        """True when every stock's chart has read as far back as it can: older rows will never come."""
        with self.store.lock:
            entries = [self.store.entries.get(instrument) for instrument in members.values()]
        return bool(entries) and all(entry is not None and entry.exhausted for entry in entries)

    def state(self):
        with self.lock:
            running = self.thread is not None
            return {"running": running, "passes": self.passes, "failures": self.failures,
                    "scopes": {key: {"universe": len(self.universes[key]), "mapped": len(self.members[key]),
                                     "last_pass": self.last_pass[key],
                                     "first_counts_seconds": self.first_counts.get(key),
                                     "sessions": {i: len(d) for i, d in self.tallies[key].items()}}
                               for key in self.universes}}

    # ---- background --------------------------------------------------------------------------------
    def start(self):
        """Start the passes if they are not running. They cover the universes asked for in the last IDLE_STOP
        seconds and end when there is none, or on stop()."""
        def run():
            while not self.stopping.is_set():
                with self.lock:
                    scopes = self._active_locked()
                    if not scopes:
                        # Decided under the lock that reply() takes to mark a request, so a request is never lost
                        # between this check and the thread's end: start() sees thread None and starts another.
                        self.thread = None
                        return
                began = monotonic()
                try:
                    with ADMISSION.background("warm", mark=False), self.store.holding():
                        self.update(scopes=scopes, follow=True)
                except Exception as exc:
                    self.failures += 1
                    print(f"OI participation pass failed ({type(exc).__name__}).", flush=True)
                wait = LIVE_SECONDS if market_open(self.clock()) else IDLE_SECONDS
                # A page asking for older sessions, or for a universe not yet covered, is served at the next live
                # cadence, not after the idle wait.
                while not self.stopping.wait(1) and monotonic() - began < wait:
                    if monotonic() - began >= LIVE_SECONDS and (
                            self.wanted is not None or set(self._active()) - set(scopes)):
                        break
            with self.lock:
                self.thread = None  # stopped
        with self.lock:
            if self.stopping.is_set() or self.thread is not None:
                return
            self.thread = Thread(target=run, name="oi-participation", daemon=True)
            self.thread.start()

    def stop(self, wait=10):
        """End the passes (between two stocks) and wait for the thread, so nothing reads the database after."""
        self.stopping.set()
        with self.lock:
            thread = self.thread
        if thread is not None and thread.is_alive():
            thread.join(wait)
