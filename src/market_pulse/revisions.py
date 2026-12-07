"""Change counters for stored data (latency plan Phase 2).

Readers used to find out whether anything changed by scanning and hashing up to 100 days of one-minute
rows. Every writer in this process now reports what it changed, and readers compare small counters.

Counters (all in memory, one set per process):
- live       the live collector saved minutes (collector.write_batch)
- history    Kite minute history really changed or added rows (history.store; only rows that differed,
             found with RETURNING), kept per instrument and per session day
- delivery   a delivery report was uploaded (server, /api/setup/delivery)
- instruments the instrument list or underlying map was saved (sign-in)
- eod        the nightly NSE workflow finished or capital changed (pipeline.Nightly, with Nightly.revision)

Ordering rule that makes this safe without a database table: a writer bumps its counter only after its
COMMIT, and a reader reads the counters before it opens its read transaction. So a result labelled with
counter N always contains at least the data of N. At worst it contains a little more and is rebuilt once
more when the counter moves; it is never labelled newer than its data.

The writers of market.bars_1m are only the collector and Kite history, both in this process, so the
counters see every change. Anything that survives a restart (the 15-minute parquet cache) is checked once
against the data itself when the process starts (market_view.MarketHistory).
"""
from datetime import datetime, timedelta, timezone
from threading import Lock
import os

IST = timezone(timedelta(hours=5, minutes=30))


class Revisions:
    def __init__(self):
        self.lock = Lock()
        self.process = f"{os.getpid()}.{datetime.now(IST):%H%M%S}"
        self.live = 0
        self.history = 0
        self.delivery = 0
        self.instruments = 0
        self.eod = 0
        self.latest_closed = None  # newest closed minute (bar_start) saved by any writer
        self.loaded = False
        self.by_day = {}  # session date -> history counter of its last change (any instrument)
        self.by_instrument = {}  # instrument id -> {session date: history counter}

    def reset(self):
        """Tests only: forget every counter (each test builds its own database)."""
        fresh = Revisions()
        with self.lock:
            for name in ("live", "history", "delivery", "instruments", "eod", "latest_closed", "loaded", "by_day",
                         "by_instrument"):
                setattr(self, name, getattr(fresh, name))

    # ---- writers (call after COMMIT) -------------------------------------------------------------
    def saved_live(self, latest_closed=None):
        with self.lock:
            self.live += 1
            self._closed(latest_closed)
            return self.live

    def saved_history(self, instrument, minutes):
        """`minutes`: bar_start of each row Kite history inserted or changed (empty: nothing changed)."""
        if not minutes:
            return None
        days = {minute.astimezone(IST).date() for minute in minutes}
        with self.lock:
            self.history += 1
            mine = self.by_instrument.setdefault(instrument, {})
            for day in days:
                mine[day] = self.by_day[day] = self.history
            self._closed(max(minutes))
            return self.history

    def saved_delivery(self):
        with self.lock:
            self.delivery += 1

    def saved_instruments(self):
        with self.lock:
            self.instruments += 1

    def saved_eod(self):
        with self.lock:
            self.eod += 1

    def _closed(self, minute):
        if minute is not None and (self.latest_closed is None or minute > self.latest_closed):
            self.latest_closed = minute

    # ---- readers -----------------------------------------------------------------------------------
    def load(self, db):
        """Once per process: the newest closed minute already stored (later writes keep it current)."""
        with self.lock:
            if self.loaded:
                return
        latest = db.execute("SELECT max(bar_start) FROM market.bars_1m WHERE closed").fetchone()[0]
        with self.lock:
            self._closed(latest)
            self.loaded = True

    def history_through(self, day):
        """Counter of the newest Kite history change to any session on or before `day` (0: none)."""
        with self.lock:
            return max((rev for d, rev in self.by_day.items() if d <= day), default=0)

    def history_first_day(self, instruments, since):
        """Earliest session changed for these instruments after counter `since`, or None."""
        with self.lock:
            days = [d for key in instruments for d, rev in self.by_instrument.get(key, {}).items() if rev > since]
        return min(days, default=None)

    def frozen(self):
        """An unchanging copy of the counters. Take it before opening a read transaction."""
        with self.lock:
            return Frozen(self.process, self.live, self.history, self.delivery, self.instruments, self.eod,
                          self.latest_closed, dict(self.by_day))

    def snapshot(self):
        with self.lock:
            return {"process": self.process, "live": self.live, "history": self.history,
                    "delivery": self.delivery, "instruments": self.instruments, "eod": self.eod,
                    "latest_closed": self.latest_closed, "changed_days": len(self.by_day)}


class Frozen:
    """Counters as they were at one moment (Revisions.frozen)."""
    __slots__ = ("process", "live", "history", "delivery", "instruments", "eod", "latest_closed", "by_day")

    def __init__(self, process, live, history, delivery, instruments, eod, latest_closed, by_day):
        self.process, self.live, self.history = process, live, history
        self.delivery, self.instruments, self.eod = delivery, instruments, eod
        self.latest_closed, self.by_day = latest_closed, by_day

    def history_through(self, day):
        return max((rev for d, rev in self.by_day.items() if d <= day), default=0)


REVISIONS = Revisions()
