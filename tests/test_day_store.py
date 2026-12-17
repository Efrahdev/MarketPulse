"""The date menu (14 Dec 2026): an earlier day is built once, kept on disk under a fingerprint of its inputs, and
opened from there afterwards, also after a restart. Before, every first pick rebuilt it from 100 days of minutes,
it queued behind today's board in one slot, and the page gave up after a few "server busy" replies."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import shutil
import sys
import tempfile
from threading import Thread
import time
from unittest import TestCase
from unittest.mock import patch
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from market_pulse import perf
from market_pulse.revisions import REVISIONS
from market_pulse.web import day_store
from market_pulse.web.server import serve

import test_phase3 as phase3  # a module name, so its own tests are not collected here again
from test_phase3 import TODAY, at


class DayStoreServer(phase3.Fixture):
    def setUp(self):
        super().setUp()
        clock = patch("market_pulse.web.server.datetime")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.clock.now.side_effect = lambda tz=None: self.now
        self.clock.fromtimestamp = datetime.fromtimestamp
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.start()

    def start(self, folder="default"):
        server = serve(self.db, 0, day_folder=self.folder if folder == "default" else folder)
        server.prebuild.stop()
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.server, self.base = server, f"http://127.0.0.1:{server.server_port}"

    def get(self, path):
        name = path.split("?")[0]
        count = len(self.records(name))
        with urlopen(self.base + path, timeout=30) as reply:
            body = reply.read()
        for _ in range(200):  # the server records a request just after sending it
            if len(self.records(name)) > count:
                break
            time.sleep(0.005)
        return body, self.records(name)[-1]["x"].get("cache")

    @staticmethod
    def records(name):
        return [item for item in perf.RECORDER.items("request") if item["n"] == name]

    def files(self):
        return sorted(p.relative_to(self.folder).as_posix() for p in self.folder.rglob("*.json.gz"))

    def day(self, day):
        return f"/api/day?dataset=live&date={day}&revision=anything"


class EarlierDays(DayStoreServer):
    def test_built_once_then_read_from_disk_also_after_a_restart(self):
        day = self.days[5]
        first, how = self.get(self.day(day))
        self.assertEqual(how, "built")
        self.assertEqual(json.loads(first)["date"], day.isoformat())
        self.assertEqual(len(self.files()), 1)
        self.start()  # a new process: nothing in memory
        again, how = self.get(self.day(day))
        self.assertEqual(how, "disk")
        self.assertTrue(again == first, "the kept reply must be the built one, byte for byte")

    def test_the_kept_reply_is_the_same_as_a_build_without_the_store(self):
        day = self.days[-3]
        self.get(self.day(day))
        kept, how = self.get(self.day(day).replace("anything", "other"))
        self.assertEqual(how, "disk")
        self.start(folder=None)
        fresh, how = self.get(self.day(day))
        self.assertEqual(how, "built")
        self.assertTrue(kept == fresh, "a kept day must match a fresh build byte for byte")

    def test_a_kite_correction_inside_its_window_builds_it_again(self):
        day = self.days[-3]
        before, _ = self.get(self.day(day))
        self.minutes(self.ids[0][0], self.ids[0][1], day, 375, bump=2.0)  # SBIN's cash minutes that day
        self.start()
        after, how = self.get(self.day(day))
        self.assertEqual(how, "built")
        self.assertTrue(after != before, "the corrected minutes must reach the reply")
        self.assertEqual(len(self.files()), 1)  # the older file is removed

    def test_a_correction_after_that_day_leaves_it_alone(self):
        day = self.days[5]
        self.get(self.day(day))
        self.minutes(self.ids[1][0], self.ids[1][1], self.days[-3], 375, bump=2.0)
        self.start()
        self.assertEqual(self.get(self.day(day))[1], "disk")

    def test_new_nse_rows_for_that_day_build_it_again(self):
        day = self.days[-3]
        self.get(self.day(day))
        self.db.execute("UPDATE clean.stock_eod_1d SET close=close+1 WHERE trade_date=?", [day])
        self.start()
        self.assertEqual(self.get(self.day(day))[1], "built")

    def test_today_and_single_stock_products_are_not_kept(self):
        self.get(f"/api/day?dataset=live&date={TODAY}")
        self.get(f"/api/card?date={self.days[5]}&sym=SBIN")
        self.assertEqual(self.files(), [])

    def test_an_earlier_day_does_not_wait_behind_todays_board(self):
        slot = self.server.reads.slots["dashboard"]
        self.assertTrue(slot.acquire(timeout=1))  # today's board is being built
        try:
            body, how = self.get(self.day(self.days[4]))
        finally:
            slot.release()
        self.assertEqual(how, "built")
        self.assertEqual(json.loads(body)["date"], self.days[4].isoformat())


class FingerprintInMemory(DayStoreServer):
    """17 Dec 2026: a repeat pick of the same day ran the fingerprint's SQL (minutes of 110 days) every time."""

    def counting(self):
        calls = []
        real = day_store.fingerprint
        patcher = patch.object(day_store, "fingerprint", lambda db, day, root=None: calls.append(day) or real(db, day, root))
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def test_the_second_pick_of_the_same_day_runs_no_sql(self):
        calls = self.counting()
        day = self.days[-3]
        self.assertEqual(self.get(self.day(day))[1], "built")
        self.assertEqual(calls, [day])
        self.assertEqual(self.get(self.day(day).replace("anything", "again"))[1], "disk")
        self.assertEqual(calls, [day], "the second pick reads the fingerprint from memory")
        self.assertEqual(self.server.day_store.mark_hits, 1)

    def test_a_history_change_to_that_day_or_earlier_forces_a_new_fingerprint(self):
        calls = self.counting()
        day = self.days[-3]
        self.get(self.day(day))
        REVISIONS.saved_history(self.ids[1][0], [at(self.days[-2], 10, 0)])  # after the day: no new fingerprint
        self.get(self.day(day))
        self.assertEqual(calls, [day])
        REVISIONS.saved_live(at(TODAY, 10, 0))  # today's live minutes are never in an earlier day's window
        self.get(self.day(day))
        self.assertEqual(calls, [day])
        REVISIONS.saved_history(self.ids[1][0], [at(day, 10, 0)])  # that day
        self.get(self.day(day))
        self.assertEqual(calls, [day, day])
        REVISIONS.saved_history(self.ids[1][0], [at(self.days[2], 10, 0)])  # an earlier day in its window
        self.get(self.day(day))
        self.assertEqual(calls, [day, day, day])
        for change in (REVISIONS.saved_eod, REVISIONS.saved_delivery, REVISIONS.saved_instruments):
            change()
            self.get(self.day(day))
        self.assertEqual(len(calls), 6, "NSE rows, delivery and the instrument map each force a new fingerprint")

    def test_the_warm_up_fills_the_date_menu_outside_market_hours_only(self):
        calls = self.counting()
        self.assertEqual(self.server.warm_marks(clock=lambda: at(TODAY, 20, 0)), len(self.days) - 1)
        self.assertEqual(sorted(calls, reverse=True), calls, "newest first")
        self.assertEqual(len(calls), min(len(self.days) - 1, day_store.WARM_DAYS))
        calls.clear()
        self.get(self.day(self.days[-2]))
        self.assertEqual(calls, [], "a warmed day's first pick runs no fingerprint SQL")
        times = iter([at(TODAY, 11, 0), at(TODAY, 15, 45), at(TODAY, 15, 45)])
        self.server.day_store.marks.clear()
        calls.clear()
        self.assertEqual(self.server.warm_marks(clock=lambda: next(times, at(TODAY, 15, 45)), poll=0.01),
                         len(self.days) - 1, "waits for 15:45, then runs")


class FillAfterTheClose(DayStoreServer):
    def test_files_the_newest_missing_day_one_per_call_and_only_outside_market_hours(self):
        self.assertIsNone(self.server.fill_days(at(TODAY, 11, 17)))  # trading hours: never
        evening = at(TODAY, 16, 5)
        self.assertEqual(self.server.fill_days(evening), self.days[-2])
        self.assertEqual(self.server.fill_days(evening), self.days[-3])
        self.assertEqual(self.get(self.day(self.days[-2]))[1], "disk")
        built = [self.server.fill_days(evening) for _ in self.days]
        self.assertEqual(len(self.files()), len(self.days) - 1)  # every finished day, once
        self.assertIsNone(built[-1])


class Fingerprint(TestCase):
    def test_product_names(self):
        today = TODAY
        past = (today - timedelta(days=2)).isoformat()
        self.assertIsNone(day_store.product("/api/day", {"date": [today.isoformat()]}, today))
        self.assertIsNone(day_store.product("/api/day", {"date": [past], "overview": ["1"]}, today))
        self.assertIsNone(day_store.product("/api/card", {"date": [past], "sym": ["SBIN"]}, today))
        self.assertIsNone(day_store.product("/api/strategy", {"date": [past]}, today))
        a = day_store.product("/api/day", {"dataset": ["live"], "date": [past], "revision": ["1"]}, today)
        b = day_store.product("/api/day", {"date": [past], "dataset": ["live"], "revision": ["2"]}, today)
        self.assertEqual(a, b)  # the version the page last saw does not name a different product
        self.assertNotEqual(a, day_store.product("/api/market", {"date": [past], "slot": ["3"]}, today))

    def test_quiet_hours(self):
        self.assertFalse(day_store.quiet(at(TODAY, 9, 0)))
        self.assertFalse(day_store.quiet(at(TODAY, 15, 44)))
        self.assertTrue(day_store.quiet(at(TODAY, 8, 59)))
        self.assertTrue(day_store.quiet(at(TODAY, 16, 0)))
        self.assertTrue(day_store.quiet(at(TODAY + timedelta(days=2), 11, 0)))  # Sunday
