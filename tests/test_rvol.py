"""RVOL on the dashboard (8 Dec 2026): the forming candle and the 15:15-15:30 slot added on 7 Dec 2026.

Before the fix the newest scan of a live day (the forming 15-minute candle) and the 15:15-15:30 slot showed no
RVOL for any stock: the first because a bucket had to hold all 15 minutes, the second because no earlier session
had that slot (cash closed at 15:15 until 6 Dec 2026).

15 Dec 2026: RVOL compares the buckets of the day that were really observed with the usual volume of the same
buckets, so one short or uncounted bucket blanks only its own scan instead of the rest of the day."""
from collections import defaultdict
from datetime import date, datetime, time as clock_time
from pathlib import Path
import sys
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.connectors.kite import history
from market_pulse.web.market_view import CLOSE_KEY, Candle, DashboardData, rvol_point, rvol_reference

PAST = [date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1),
        date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)]   # cash closed at 15:15: 24 slots
TODAY = date(2026, 12, 8)                                          # cash closes at 15:30: 25 slots


def bar(slot, minutes=15, volume=1000):
    return Candle(slot, 100.0, 100.0, 101.0, 99.0, volume, None, None if volume is None else 100.0 * volume, minutes, True)


def board(today_bars, now):
    data = DashboardData.__new__(DashboardData)
    data.day, data.now, data.slot = TODAY, now, None
    data.include_open_slot, data.compact_history = True, True
    data.delivery, data.eod = {}, defaultdict(dict)
    data.candles, data.yardsticks, data.intraday, data.points = defaultdict(dict), defaultdict(dict), {}, {}
    data.rolls, data.past_states, data.cycle_start = set(), {}, PAST[0]
    data.days = [*PAST, TODAY]
    buckets = {("NSE:SBIN", d): [bar(s) for s in range(24)] for d in PAST}
    buckets["NSE:SBIN", TODAY] = today_bars
    item = {"symbol": "SBIN", "cash": "NSE:SBIN"}
    data.fill_stock(item, buckets, [])
    return data.intraday["SBIN", TODAY]


def ist(hour, minute):
    return datetime.combine(TODAY, clock_time(hour, minute), tzinfo=history.IST)


class RvolTests(TestCase):
    def test_calendar_slots(self):
        self.assertEqual(history.regular_close(PAST[-1]), clock_time(15, 15))
        self.assertEqual(history.regular_close(TODAY), clock_time(15, 30))

    def test_whole_candles(self):
        snaps = board([bar(s) for s in range(4)], ist(10, 30))
        for s in range(4):
            self.assertAlmostEqual(snaps[s]["rvol"], 100.0)

    def test_forming_candle_is_compared_by_the_minute(self):
        # 10:20: three whole candles and 5 minutes of the fourth, at the usual pace
        snaps = board([bar(0), bar(1), bar(2), bar(3, minutes=5, volume=500)], ist(10, 20))
        self.assertAlmostEqual(snaps[3]["rvol"], 100 * 3500 / (3000 + 1000 * 5 / 15))
        self.assertEqual(snaps[3]["volume"], 3500)

    def test_new_closing_slot_uses_whole_day_volume(self):
        snaps = board([bar(s) for s in range(25)], ist(15, 31))
        self.assertAlmostEqual(snaps[24]["rvol"], 100 * 25000 / 24000)
        snaps = board([*(bar(s) for s in range(24)), bar(24, minutes=7, volume=700)], ist(15, 22))
        self.assertAlmostEqual(snaps[24]["rvol"], 100 * 24700 / 24000)

    def test_a_short_bucket_blanks_only_its_own_scan(self):
        # 15 Dec 2026 (owner's brief): a short bucket at 09:30 used to blank RVOL for the rest of the day while OI
        # carried on. Now only its own scan is blank; later scans compare the observed buckets with the usual
        # volume of the same buckets.
        snaps = board([bar(0), bar(1, minutes=12), bar(2, volume=2000), bar(3)], ist(10, 30))
        self.assertAlmostEqual(snaps[0]["rvol"], 100.0)
        self.assertIsNone(snaps[1]["rvol"])
        self.assertAlmostEqual(snaps[2]["rvol"], 100 * (1000 + 2000) / 2000)
        self.assertAlmostEqual(snaps[3]["rvol"], 100 * (1000 + 2000 + 1000) / 3000)
        # cumulative volume and VWAP still need every minute from 09:15, so they stay blank after the gap
        self.assertIsNone(snaps[3]["volume"])
        self.assertIsNone(snaps[3]["vwap"])

    def test_an_uncounted_volume_blanks_only_its_own_scan(self):
        # the live feed could not count a minute's volume (first minute after a start or reconnect): the bucket's
        # volume is unknown, so its scan is blank and nothing is filled in
        snaps = board([bar(0), bar(1), bar(2, volume=None), bar(3), bar(4)], ist(10, 45))
        self.assertIsNone(snaps[2]["rvol"])
        for s in (0, 1, 3, 4):
            self.assertAlmostEqual(snaps[s]["rvol"], 100.0)

    def test_a_missing_bucket_blanks_nothing_else(self):
        snaps = board([bar(0), bar(2), bar(3, minutes=5, volume=500)], ist(10, 20))
        self.assertNotIn(1, snaps)
        self.assertAlmostEqual(snaps[2]["rvol"], 100.0)
        self.assertAlmostEqual(snaps[3]["rvol"], 100 * 2500 / (2000 + 1000 * 5 / 15))

    def test_whole_day_without_gaps_matches_the_cumulative_definition(self):
        volumes = [700 + 37 * s for s in range(25)]
        snaps = board([bar(s, volume=v) for s, v in enumerate(volumes)], ist(15, 31))
        for s in range(24):
            self.assertAlmostEqual(snaps[s]["rvol"], 100 * sum(volumes[:s + 1]) / (1000 * (s + 1)))

    def test_reference_needs_five_sessions(self):
        volumes = defaultdict(list, {0: [10] * 4})
        self.assertIsNone(rvol_reference(volumes, 0, 15, False))
        volumes[0].append(10)
        self.assertEqual(rvol_reference(volumes, 0, 15, False), 10)
        self.assertAlmostEqual(rvol_reference(volumes, 0, 3, False), 2)
        self.assertIsNone(rvol_reference(volumes, 2, 15, True))
        volumes[CLOSE_KEY] = [50] * 5
        self.assertIsNone(rvol_reference(volumes, 2, 15, True))      # slot 1 has no reference
        volumes[1] = [15] * 5
        self.assertEqual(rvol_reference(volumes, 2, 15, True), 25)   # whole day less the earlier buckets
        self.assertIsNone(rvol_reference(volumes, 2, 15, False))

    def test_reference_is_per_bucket_and_never_holds_the_day_itself(self):
        volumes = defaultdict(list, {0: [10, 20, 30, 40, 50, 60]})
        self.assertEqual(rvol_reference(volumes, 0, 15, False), 35)
        self.assertEqual(rvol_point({0: (70, 35), 1: (10, 5)}, 1), 200)
        self.assertIsNone(rvol_point({0: (70, 35)}, 1))
        # a heavy first bucket today does not move its own reference
        snaps = board([bar(0, volume=9000), bar(1)], ist(9, 45))
        self.assertAlmostEqual(snaps[0]["rvol"], 900.0)
        self.assertAlmostEqual(snaps[1]["rvol"], 100 * 10000 / 2000)

    def test_a_short_bucket_in_an_earlier_session_keeps_its_later_buckets(self):
        data = DashboardData.__new__(DashboardData)
        data.day, data.now, data.slot = TODAY, ist(10, 30), None
        data.include_open_slot, data.compact_history = True, True
        data.delivery, data.eod = {}, defaultdict(dict)
        data.candles, data.yardsticks, data.intraday, data.points = defaultdict(dict), defaultdict(dict), {}, {}
        data.rolls, data.past_states, data.cycle_start = set(), {}, PAST[0]
        data.days = [*PAST, TODAY]
        # every earlier session missed a minute at 09:30-09:45: before the fix none of them was a reference
        # after 09:30, so no scan after 09:45 had RVOL on any later day
        buckets = {("NSE:SBIN", d): [bar(0), bar(1, minutes=14), *(bar(s) for s in range(2, 24))] for d in PAST}
        buckets["NSE:SBIN", TODAY] = [bar(s) for s in range(4)]
        data.fill_stock({"symbol": "SBIN", "cash": "NSE:SBIN"}, buckets, [])
        snaps = data.intraday["SBIN", TODAY]
        self.assertAlmostEqual(snaps[0]["rvol"], 100.0)
        self.assertIsNone(snaps[1]["rvol"])            # no usual volume for 09:30-09:45: blank
        self.assertAlmostEqual(snaps[2]["rvol"], 100.0)
        self.assertAlmostEqual(snaps[3]["rvol"], 100.0)
