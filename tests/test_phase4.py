"""Latency plan Phase 4: one priority order for background work, a chart cursor pool, a chart memory budget."""
import json
from pathlib import Path
import sys
from threading import Event, Lock, Thread
import time
from unittest import TestCase
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.admission import Admission, BUDGET
from market_pulse.web import bar_store
from market_pulse.web.bar_store import BarStore
from market_pulse.web.server import serve
from test_chart_bars import CASH, NEAR, NOW, database


class Priorities(TestCase):
    def setUp(self):
        self.gate = Admission()

    def hold(self, kind, release):
        """Another thread doing `kind` work until `release` is set."""
        started = Event()

        def run():
            with self.gate.working(kind):
                started.set()
                release.wait(5)
        Thread(target=run, daemon=True).start()
        started.wait(2)

    def test_background_waits_for_a_request_and_resumes_when_it_ends(self):
        release = Event()
        self.hold("foreground", release)
        Thread(target=lambda: (time.sleep(0.15), release.set()), daemon=True).start()
        with self.gate.background("snapshot"):
            waited = self.gate.pause()
        self.assertGreater(waited, 0.1)
        self.assertLess(waited, BUDGET["snapshot"][0])

    def test_a_pause_never_exceeds_its_budget(self):
        release = Event()
        self.addCleanup(release.set)
        self.hold("foreground", release)
        with self.gate.background("snapshot"):
            first = self.gate.pause()
            spent = first
            while spent < BUDGET["snapshot"][1]:
                spent += self.gate.pause()
            self.assertEqual(self.gate.pause(), 0.0)  # the task's total budget is used up: no more waiting
        self.assertAlmostEqual(first, BUDGET["snapshot"][0], delta=0.1)

    def test_order_ingest_then_requests_then_builds_then_history_then_warm_up(self):
        release = Event()
        self.addCleanup(release.set)
        self.hold("snapshot", release)
        with self.gate.background("snapshot"):
            self.assertEqual(self.gate.pause(), 0.0)  # its own kind is not more urgent than itself
        with self.gate.background("history", mark=False):
            self.assertGreater(self.gate.pause(), 0.5)  # a dashboard build goes before history
        release.set()
        time.sleep(0.05)
        ingest = Event()
        self.addCleanup(ingest.set)
        self.hold("ingest", ingest)
        with self.gate.background("warm", mark=False):
            self.assertGreater(self.gate.pause(), 1.0)  # the collector's write goes before everything

    def test_a_request_waiting_for_a_shared_build_does_not_hold_back_that_build(self):
        with self.gate.request():
            with self.gate.waiting():
                self.assertEqual(self.gate.active["foreground"], 0)
            self.assertEqual(self.gate.active["foreground"], 1)
        self.assertEqual(self.gate.active["foreground"], 0)

    def test_pause_points_outside_background_work_do_nothing(self):
        release = Event()
        self.addCleanup(release.set)
        self.hold("foreground", release)
        started = time.monotonic()
        self.assertEqual(self.gate.pause(), 0.0)
        with self.gate.request():
            self.assertEqual(self.gate.pause(), 0.0)
        self.assertLess(time.monotonic() - started, 0.05)


class SlowCursor:
    """Stands in for a DuckDB cursor and counts how many queries run at the same time."""
    lock, running, most = Lock(), 0, 0

    def execute(self, *_):
        with SlowCursor.lock:
            SlowCursor.running += 1
            SlowCursor.most = max(SlowCursor.most, SlowCursor.running)
        time.sleep(0.1)
        with SlowCursor.lock:
            SlowCursor.running -= 1
        return self

    def fetchall(self):
        return []


class ChartCursors(TestCase):
    def setUp(self):
        self.db = database()
        self.addCleanup(self.db.close)

    def concurrent(self, store, count=6):
        SlowCursor.most = 0
        store.pool = [SlowCursor() for _ in store.pool]
        store.free = list(store.pool)
        threads = [Thread(target=store._query, args=("SELECT 1",)) for _ in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return SlowCursor.most

    def test_cursor_limit_caps_queries_running_at_once(self):
        for limit in (1, 2, 3):
            with self.subTest(limit=limit):
                store = BarStore(self.db, clock=lambda: NOW, cursors=limit)
                self.assertEqual(self.concurrent(store), limit)

    def test_limit_changes_without_a_restart(self):
        store = BarStore(self.db, clock=lambda: NOW, cursors=1)
        self.assertEqual(store.set_cursors(3), 3)
        self.assertEqual(self.concurrent(store), 3)
        self.assertEqual(store.set_cursors(9), bar_store.MAX_CURSORS)

    def test_real_cursors_give_the_same_bars(self):
        one = BarStore(self.db, clock=lambda: NOW, cursors=1)
        three = BarStore(self.db, clock=lambda: NOW, cursors=3)
        for key in (CASH, NEAR):
            for interval in (3, 15):
                self.assertEqual(json.loads(one.bars(key, interval))["bars"], json.loads(three.bars(key, interval))["bars"])


class ChartMemory(TestCase):
    def setUp(self):
        self.db = database()
        self.addCleanup(self.db.close)

    def test_least_recently_used_chart_leaves_when_over_budget(self):
        store = BarStore(self.db, clock=lambda: NOW)
        store.bars(CASH, 3)
        size = store.entries[CASH].bytes
        self.assertGreater(size, 0)
        store.budget = size + 1  # room for about one chart
        store.bars(NEAR, 3)
        self.assertEqual(list(store.entries), [NEAR])
        self.assertEqual(store.evicted, 1)
        again = json.loads(store.bars(CASH, 3))  # an evicted chart is simply built again
        self.assertTrue(again["bars"])
        self.assertEqual(list(store.entries), [CASH])
        self.assertLessEqual(store.memory()["bytes"], store.budget + size)


class CursorEndpoint(TestCase):
    def test_benchmark_can_set_chart_cursors(self):
        db = database()
        self.addCleanup(db.close)
        server = serve(db, 0)
        server.prebuild.stop()
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host = f"127.0.0.1:{server.server_port}"
        request = Request(f"http://{host}/api/perf/chart-cursors", data=b'{"cursors": 2}', method="POST",
                          headers={"Origin": f"http://{host}", "Content-Type": "application/json"})
        with urlopen(request, timeout=10) as reply:
            self.assertEqual(json.loads(reply.read()), {"cursors": 2})
        self.assertEqual(server.bar_store.limit, 2)
        with urlopen(f"http://{host}/api/build", timeout=10) as reply:
            build = json.loads(reply.read())
        self.assertEqual(build["chart_memory"]["cursors"], 2)
        self.assertIn("admission", build)
