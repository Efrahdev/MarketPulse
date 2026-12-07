from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from threading import Event
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from market_pulse.web.shared_reads import SharedReads


class SharedReadTests(TestCase):
    def test_tabs_share_work_and_prices_can_finish_while_indicators_are_busy(self):
        reads = SharedReads()
        started, release = Event(), Event()
        calls = []

        def chart():
            calls.append(1)
            started.set()
            self.assertTrue(release.wait(5))
            return b"indicators"

        with ThreadPoolExecutor(8) as pool:
            jobs = [pool.submit(reads.get, "SBIN 3m", "chart", 15, chart) for _ in range(8)]
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(reads.get("SBIN 3m prices", "price", 15, lambda: b"prices"), b"prices")
            finally:
                release.set()
            self.assertEqual([job.result(5) for job in jobs], [b"indicators"] * 8)
        self.assertEqual(calls, [1])

    def test_invalidation_during_read_and_cache_limits(self):
        reads = SharedReads(max_bytes=5, max_entries=2)

        def superseded():
            reads.invalidate()
            return b"old"

        self.assertEqual(reads.get(1, "dashboard", 60, superseded), b"old")
        self.assertEqual(reads.get(1, "dashboard", 60, lambda: b"new"), b"new")
        reads.get(2, "dashboard", 60, lambda: b"more")
        self.assertEqual(reads.size, 4)
        with self.assertRaises(ValueError):
            reads.get(1, "dashboard", 60, lambda: int("bad"))
        self.assertEqual(reads.get(1, "dashboard", 60, lambda: b"ok"), b"ok")
