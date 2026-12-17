"""Market hours (17 Dec 2026): heavy work waits, the session keeps Windows awake.

Times come from config/market_calendar.json busy_hours; every test drives a fake clock."""
from datetime import date, datetime, time, timedelta
from pathlib import Path
import sys
from threading import Event, current_thread
from time import monotonic, sleep
from unittest import TestCase, main
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from market_pulse import keep_awake, market_calendar
from market_pulse.connectors.kite import history
from market_pulse.nse import pipeline

IST = history.IST
WEDNESDAY = date(2026, 12, 16)


def at(hour, minute=0, day=WEDNESDAY):
    return datetime.combine(day, time(hour, minute), IST)


class Calendar(TestCase):
    def test_heavy_work_waits_from_nine_until_quarter_to_four_on_trading_days_only(self):
        self.assertEqual((market_calendar.BUSY_HOURS["heavy_work_from"], market_calendar.BUSY_HOURS["heavy_work_until"]),
                         (time(9, 0), time(15, 45)))
        self.assertFalse(market_calendar.heavy_work_paused(at(8, 59)))
        self.assertTrue(market_calendar.heavy_work_paused(at(9, 0)))
        self.assertTrue(market_calendar.heavy_work_paused(at(15, 44)))
        self.assertFalse(market_calendar.heavy_work_paused(at(15, 45)))
        self.assertFalse(market_calendar.heavy_work_paused(at(11, 0, date(2026, 12, 19))), "a Saturday")
        self.assertFalse(market_calendar.heavy_work_paused(at(11, 0, date(2026, 12, 25))), "Christmas, an NSE holiday")
        self.assertEqual(market_calendar.heavy_work_resumes(at(11, 7)), at(15, 45))

    def test_keep_awake_hours_run_to_half_past_four(self):
        self.assertFalse(market_calendar.keep_awake_hours(at(8, 59)))
        self.assertTrue(market_calendar.keep_awake_hours(at(16, 29)), "the 16:00 stop, forward log and backup run inside it")
        self.assertFalse(market_calendar.keep_awake_hours(at(16, 30)))
        self.assertFalse(market_calendar.keep_awake_hours(at(11, 0, date(2026, 12, 20))), "a Sunday")


class PullAllDataQueue(TestCase):
    def setUp(self):
        self.now = [at(11, 0)]
        self.runs = []
        with patch.object(pipeline, "read_snapshot", lambda name: {}):
            self.night = pipeline.Nightly(None, clock=lambda: self.now[0])
        self.night.QUEUE_POLL = 0.01
        done = Event()
        self.done = done

        def run(mode, allow_missing, offline):
            self.runs.append((mode, allow_missing, offline, self.now[0]))
            with self.night.lock:
                self.night.rc, self.night.worker = 0, None
            done.set()
        self.night.run = run

    def tearDown(self):
        self.night.cancel()

    def test_in_market_hours_the_run_waits_and_starts_by_itself_at_quarter_to_four(self):
        state = self.night.start("full")
        self.assertFalse(state["running"])
        self.assertEqual(state["queued"], {"mode": "full", "allow_missing": False, "offline": False, "starts_at": "15:45"})
        self.assertFalse(self.done.wait(0.1), "nothing runs while the market is open")
        self.assertEqual(self.runs, [])
        self.now[0] = at(15, 45)
        self.assertTrue(self.done.wait(5), "the queued run starts at 15:45")
        self.assertEqual(self.runs, [("full", False, False, at(15, 45))])
        self.assertIsNone(self.night.status()["queued"])

    def test_force_runs_now_and_drops_the_queue(self):
        self.night.start("full")
        state = self.night.start("full", force=True)
        self.assertIsNone(state["queued"])
        self.assertTrue(self.done.wait(5))
        self.assertEqual(self.runs, [("full", False, False, at(11, 0))])
        self.now[0] = at(15, 45)
        self.done.clear()
        self.assertFalse(self.done.wait(0.2), "the dropped queue does not run a second time")
        self.assertEqual(len(self.runs), 1)

    def test_a_queued_run_can_be_cancelled(self):
        self.night.start("full")
        result = self.night.cancel()
        self.assertTrue(result["cancelled"])
        self.assertIsNone(result["queued"])
        self.now[0] = at(15, 46)
        self.assertFalse(self.done.wait(0.2))
        self.assertEqual(self.runs, [])
        self.assertFalse(self.night.cancel()["cancelled"])

    def test_outside_market_hours_it_starts_at_once(self):
        self.now[0] = at(19, 40)
        self.night.start("full")
        self.assertTrue(self.done.wait(5))
        self.assertEqual(self.runs, [("full", False, False, at(19, 40))])
        self.now[0] = at(11, 0, date(2026, 12, 19))  # Saturday
        self.done.clear()
        self.night.start("strategy")
        self.assertTrue(self.done.wait(5))
        self.assertEqual(self.runs[-1][0], "strategy")


class KeepAwakeSchedule(TestCase):
    def make(self, now, calls, threads=None, result=1):
        def kernel(flags):
            calls.append(flags)
            if threads is not None:
                threads.append(current_thread().name)
            return result
        return keep_awake.KeepAwake(kernel=kernel, clock=lambda: now[0], interval=0.01)

    def test_asks_from_nine_to_half_past_four_on_trading_days_and_lets_go_outside_and_on_stop(self):
        now, calls, threads = [at(8, 59)], [], []
        awake = self.make(now, calls, threads)
        on, off = keep_awake.ES_CONTINUOUS | keep_awake.ES_SYSTEM_REQUIRED, keep_awake.ES_CONTINUOUS
        self.assertEqual(on, 0x80000001, "ES_SYSTEM_REQUIRED only, never the display flag")
        with awake:
            deadline = monotonic() + 5
            while not calls and monotonic() < deadline:
                sleep(0.005)
            self.assertEqual(calls[0], off)
            self.assertFalse(awake.requested)
            now[0] = at(9, 0)
            self.wait_for(lambda: awake.requested)
            self.assertEqual(calls[-1], on)
            now[0] = at(16, 30)
            self.wait_for(lambda: not awake.requested)
            self.assertEqual(calls[-1], off)
            now[0] = at(12, 0, date(2026, 12, 25))  # an NSE holiday
            calls.clear()
            self.wait_for(lambda: len(calls) >= 2)
            self.assertNotIn(on, calls)
            now[0] = at(12, 0)
            self.wait_for(lambda: awake.requested)
        self.assertEqual(calls[-1], off, "stop lets Windows sleep again")
        self.assertFalse(awake.requested)
        self.assertEqual(set(threads), {"keep-awake"}, "the request belongs to one thread: every call is made there")

    def test_does_nothing_when_disabled_or_off_windows(self):
        calls = []
        awake = keep_awake.KeepAwake(enabled=False, kernel=calls.append, clock=lambda: at(11, 0))
        with awake:
            sleep(0.05)
        self.assertIsNone(awake.thread)
        self.assertEqual(calls, [])
        with patch.object(keep_awake.sys, "platform", "linux"):
            self.assertIsNone(keep_awake.windows_kernel())

    def test_a_refused_call_is_recorded_once_and_not_reported_as_held(self):
        now, calls, records = [at(11, 0)], [], []
        awake = self.make(now, calls, result=0)
        awake.record = lambda *a, **k: records.append(a[:2])
        awake.check()
        awake.check()
        self.assertFalse(awake.requested)
        self.assertEqual(records, [("keep_awake", "refused")])

    def wait_for(self, condition):
        deadline = monotonic() + 5
        while not condition():
            self.assertLess(monotonic(), deadline, "the keep-awake thread did not react")
            sleep(0.005)


if __name__ == "__main__":
    main()
