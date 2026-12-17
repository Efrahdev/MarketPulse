"""Latency plan Phase 5: the chart sees the collector's unsaved minutes, Kite history works by priority
and saves several instruments per transaction, and open charts get their updates pushed."""
from datetime import datetime, time, timedelta
import http.client
import json
from pathlib import Path
import sys
from threading import Event, Thread
from time import monotonic
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from market_pulse.connectors.kite import collector, history
from market_pulse import market_calendar
from market_pulse.focus import FOCUS
from market_pulse.live_minutes import LIVE
from market_pulse.revisions import REVISIONS
from market_pulse.web import bar_store
from market_pulse.web.bar_store import BarStore
from market_pulse.web.server import serve

import test_chart_bars as chart
from test_phase3 import Fixture, TODAY, at

AFTER_HOURS = datetime(2026, 12, 7, 20, 0, tzinfo=history.IST)  # history passes outside market hours

TRADES_SQL = """CREATE TABLE market.live_heaviest_trade_1m (instrument_id VARCHAR, bar_start TIMESTAMPTZ,
    trade_time TIMESTAMPTZ, price DECIMAL(18,6), quantity BIGINT, session_volume BIGINT,
    PRIMARY KEY(instrument_id, bar_start))"""


def without_versions(reply):
    return {k: v for k, v in reply.items() if k not in ("version", "revision")}


class LiveCandleFromMemory(TestCase):
    def setUp(self):
        REVISIONS.reset()
        self.db = chart.database()
        self.db.execute(TRADES_SQL)
        self.refresh, bar_store.REFRESH_SECONDS = bar_store.REFRESH_SECONDS, 0
        self.addCleanup(setattr, bar_store, "REFRESH_SECONDS", self.refresh)
        self.addCleanup(LIVE.detach)
        self.builder = collector.MinuteBuilder({101: {"exchange": "NSE", "tradingsymbol": "TEST",
                                                      "instrument_type": "EQ"}})
        LIVE.attach(self.builder)

    def ticks(self):
        """Ticks for the 11:07 minute (already saved once by the WebSocket) and its heaviest trade."""
        minute = int(history.session_time(chart.DAYS[-1], time(11, 7)).timestamp())
        self.builder.trade_stream_from = minute
        for second, price, volume, quantity in ((5, 130.25, 10_000, 40), (20, 131.5, 10_900, 900), (29, 129.75, 11_000, 100)):
            quote = {"token": 101, "price": price, "trade_quantity": quantity, "volume": volume, "oi": None,
                     "timestamp": minute + second, "trade_time": minute + second}
            self.builder.accept(quote, minute + second)
        return minute

    def read(self, store, interval):
        return json.loads(store.bars(chart.CASH, interval))

    def test_unsaved_minutes_show_and_match_the_saved_result(self):
        store = BarStore(self.db, clock=lambda: chart.NOW)
        before = self.read(store, 3)
        minute = self.ticks()
        bucket = minute - 60  # the 3-minute bar 11:06 to 11:09
        shown = {interval: self.read(BarStore(self.db, clock=lambda: chart.NOW), interval) for interval in (3, 15)}
        bar = next(b for b in shown[3]["bars"] if b[0] == bucket)
        self.assertEqual(bar[4], 129.75)  # close from memory, not yet on disk
        self.assertEqual(bar[2], max(131.5, next(b for b in before["bars"] if b[0] == bucket)[2]))
        self.assertEqual(len(bar), 13)  # the chart no longer carries heaviest-trade dots
        # Save exactly what the collector would save, stop reading memory, and build again from disk only.
        collector.write_batch(self.db, self.builder.batch())
        LIVE.detach()
        for interval in (3, 15):
            saved = self.read(BarStore(self.db, clock=lambda: chart.NOW), interval)
            self.assertEqual(without_versions(saved), without_versions(shown[interval]), interval)

    def test_kite_history_still_wins_over_memory(self):
        minute = self.ticks()
        start = datetime.fromtimestamp(minute, history.IST)
        history.store(self.db, chart.CASH, start, start + history.MINUTE,
                      {start: (start, 140, 141, 139, 140.5, 77, None)}, [], False)
        bar = next(b for b in self.read(BarStore(self.db, clock=lambda: chart.NOW), 3)["bars"] if b[0] == minute - 60)
        self.assertEqual(bar[4], 140.5)

    def test_nothing_changed_means_no_query(self):
        store = BarStore(self.db, clock=lambda: chart.NOW)
        first = self.read(store, 3)
        calls = []
        original = store._query
        store._query = lambda *args: calls.append(args) or original(*args)
        again = json.loads(store.bars(chart.CASH, 3, version=first["version"], revision=first["revision"]))
        self.assertEqual((again["kind"], again["bars"], calls), ("changes", [], []))
        self.ticks()  # a tick for this instrument: today's bars are read again
        moved = json.loads(store.bars(chart.CASH, 3, version=first["version"], revision=first["revision"]))
        self.assertTrue(calls)
        self.assertEqual([b[4] for b in moved["bars"]], [129.75])


class FakeClient:
    def __init__(self):
        self.stop = Event()
        self.asked = []

    def get(self, token, start, end, futures):
        self.asked.append(token)
        return {}


class HistoryPriority(TestCase):
    def setUp(self):
        REVISIONS.reset()
        FOCUS.reset()
        self.db = chart.database()
        self.cutoff = history.session_time(chart.DAYS[-1], time(11, 0))
        day = chart.DAYS[-1] - timedelta(days=2)
        self.jobs = {n: (f"NSE:R{n}", day, day, False, None) for n in (1, 2, 3, 4)}  # routine
        self.jobs[5] = ("NSE:GAP", day, day, False, None)  # nothing stored yet: a known gap
        self.jobs[6] = ("NSE:SEEN", day, day, False, None)  # routine, but open on the chart
        for n in (1, 2, 3, 4, 6):
            identity = self.jobs[n][0]
            self.db.execute("INSERT INTO market.history_requests VALUES (?, ?, ?, ?, 0, 0, 0, NULL, NULL, NULL)",
                            [identity, history.session_time(day, time.min), self.cutoff - timedelta(minutes=5),
                             self.cutoff])

    def test_gaps_first_then_the_chart_on_screen_then_routine_in_one_transaction(self):
        client, saved = FakeClient(), []
        original = history.store_many
        with patch.object(history, "get_gaps", lambda *a: []), \
                patch.object(history, "store_many", lambda db, items: saved.append([i[0] for i in items]) or original(db, items)):
            covered = history.Coverage(self.db)
            history.backfill(self.db, client, self.jobs, self.cutoff, covered, focus=lambda: ["NSE:SEEN"], now=AFTER_HOURS)
        self.assertEqual(client.asked, [5, 6, 1, 2, 3, 4])
        self.assertEqual(saved, [["NSE:GAP"], ["NSE:SEEN"], ["NSE:R1", "NSE:R2", "NSE:R3", "NSE:R4"]])
        # Coverage is kept in memory: the next pass at the same cutoff asks for nothing.
        for identity in ("NSE:GAP", "NSE:R1", "NSE:SEEN"):
            self.assertEqual(covered.get(identity)[-1][1], self.cutoff)
        client.asked.clear()
        history.backfill(self.db, client, self.jobs, self.cutoff, covered, now=AFTER_HOURS)
        self.assertEqual(client.asked, [])
        state = dict(self.db.execute("SELECT instrument_id, covered_through FROM market.history_state").fetchall())
        self.assertEqual(len(state), 6)
        self.assertEqual(state["NSE:R1"], self.cutoff)

    def test_market_hours_fetch_only_today_in_small_saves_below_everything(self):
        # 17 Dec 2026: a 184,044-row catch-up and 45-day windows ran in market hours and held the collector up.
        today = chart.DAYS[-1]
        now = history.session_time(today, time(11, 2))
        self.assertTrue(market_calendar.heavy_work_paused(now))
        self.assertFalse(market_calendar.heavy_work_paused(history.session_time(today, time(15, 45))))
        self.assertFalse(market_calendar.heavy_work_paused(history.session_time(today, time(8, 59))))

        class Client(FakeClient):
            def get(self, token, start, end, futures):
                self.asked.append((token, start, end))
                return {start + timedelta(minutes=i): None for i in range(3000)}  # 3,000 rows per window

        older = self.cutoff - timedelta(minutes=40)
        self.jobs[7] = ("NSE:HOLE", today, today, False, None)  # covered until 40 minutes ago, nothing stored since
        self.jobs[8] = ("NSE:LIVE", today, today, False, None)  # the same, but the WebSocket saved every minute
        for identity in ("NSE:HOLE", "NSE:LIVE"):
            self.db.execute("INSERT INTO market.history_requests VALUES (?, ?, ?, ?, 0, 0, 0, NULL, NULL, NULL)",
                            [identity, history.session_time(today, time.min), older, self.cutoff])
        for n in range(40):
            minute = older + timedelta(minutes=n)
            self.db.execute("INSERT INTO market.bars_1m VALUES (?, ?, 20, 21, 19, 20, 5, NULL, NULL, 'kite_websocket', "
                            "'sampled', true, ?)", ["NSE:LIVE", minute, minute])

        def run(at, client):
            saved, kinds = [], []
            record = lambda db, items: saved.append([(i[0], len(i[3])) for i in items])
            working = history.ADMISSION.working
            with patch.object(history, "get_gaps", lambda *a: []), patch.object(history, "store_many", record), \
                    patch.object(history, "BUSY_PAUSE", 0), \
                    patch.object(history.ADMISSION, "working", lambda kind: kinds.append(kind) or working(kind)):
                history.backfill(self.db, client, self.jobs, self.cutoff, history.Coverage(self.db),
                                 focus=lambda: ["NSE:SEEN"], now=at)
            return {token: (start, end) for token, start, end in client.asked}, saved, kinds

        asked, saved, kinds = run(now, Client())
        midnight = history.session_time(today, time.min)
        self.assertEqual(asked[5], (midnight, self.cutoff), "a hole from the open: today only, never earlier days")
        self.assertEqual(asked[7], (older, self.cutoff), "a hole: its uncovered range, no overlap")
        self.assertEqual(asked[6], (self.cutoff - timedelta(minutes=10), self.cutoff), "on screen: the overlap again")
        self.assertNotIn(8, asked, "every minute is stored from the WebSocket: no hole, waits until 15:45")
        self.assertFalse({1, 2, 3, 4} & set(asked), "the live tail (under GAP_AGE) is no hole: no routine re-check")
        self.assertTrue(all(sum(rows for _, rows in batch) <= history.BUSY_ROWS for batch in saved))
        self.assertEqual(sum(len(batch) for batch in saved), 3)
        self.assertEqual(set(kinds), {"trickle"}, "the lowest admission priority")

        asked, _saved, kinds = run(history.session_time(today, time(15, 45)), Client())
        self.assertEqual(asked[8], (older - timedelta(minutes=5), self.cutoff), "after 15:45: fetched as before")
        self.assertTrue({1, 2, 3, 4} <= set(asked))
        self.assertNotIn("trickle", kinds)

    def test_one_grouped_read_finds_the_holes(self):
        today = chart.DAYS[-1]
        jobs = {1: ("NSE:A", today, today, False, None), 2: ("NSE:B", today, today, False, None)}
        start, cutoff = history.session_time(today, time(10, 0)), history.session_time(today, time(11, 0))
        for n in range(30):
            minute = start + timedelta(minutes=n)
            for identity in ("NSE:A", "NSE:B"):
                if identity == "NSE:A" or n != 17:  # B misses one minute
                    self.db.execute("INSERT INTO market.bars_1m VALUES (?, ?, 20, 21, 19, 20, 5, NULL, NULL, "
                                    "'kite_websocket', 'sampled', true, ?)", [identity, minute, minute])
        calls = []
        execute = self.db.execute
        db = type("Counting", (), {"execute": lambda _s, sql, params=None: calls.append(sql) or execute(sql, params)})()
        found = history.holes(db, jobs, [(1, [(start, cutoff)]), (2, [(start, cutoff)])], cutoff, today)
        self.assertEqual(found, {"NSE:B"})
        self.assertEqual(len(calls), 1, "one query for every instrument")

    def test_the_chart_reports_what_is_on_screen(self):
        store = BarStore(self.db, clock=lambda: chart.NOW)
        store.bars(chart.CASH, 3)
        self.assertEqual(set(FOCUS.recent()), {chart.CASH, chart.NEAR, chart.NEXT})


class FakeBuilder:
    """Stands in for the collector's MinuteBuilder: one unsaved minute for NSE:SBIN."""

    def __init__(self, minute, close):
        self.selected = {5: {"exchange": "NSE", "tradingsymbol": "SBIN"}}
        self.minute, self.close = minute, close

    def touch_count(self, tokens):
        return 1

    def unsaved(self, tokens):
        bar = {"open": 600.0, "high": self.close, "low": 600.0, "close": self.close, "volume": 25, "oi": None,
               "last_exchange": self.minute + 30}
        return [(5, self.minute, bar, False)]

    def unsaved_trades(self, tokens):
        return []


class PushedUpdates(Fixture):
    def setUp(self):
        super().setUp()
        self.server = serve(self.db, 0)
        self.server.prebuild.stop()
        self.server.bar_store.clock = lambda: self.now
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(LIVE.detach)

    def events(self, path, timeout=10):
        """Yield (event name, data) from a Server-Sent Events reply until `timeout` seconds pass."""
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=timeout)
        self.addCleanup(connection.close)
        connection.request("GET", path)
        reply = connection.getresponse()
        self.assertEqual(reply.getheader("Content-Type"), "text/event-stream; charset=utf-8")
        ends, event = monotonic() + timeout, "message"
        while monotonic() < ends:
            line = reply.fp.readline().decode().rstrip("\n")
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                yield event, json.loads(line[6:])
            elif line == "":
                event = "message"

    def test_a_new_tick_is_pushed_to_the_open_chart(self):
        stream = self.events("/api/stream?instrument=NSE:SBIN&interval=3")
        seen = []
        for event, data in stream:
            seen.append((event, data.get("kind")))
            if event == "message" and data["kind"] == "full":
                minute = int(at(TODAY, 11, 16).timestamp())
                LIVE.attach(FakeBuilder(minute, 777.5))  # a tick the writer has not saved yet
            elif event == "message" and data["kind"] == "changes":
                self.assertEqual([b[4] for b in data["bars"]], [777.5])
                return
        self.fail(f"no pushed change; saw {seen}")
