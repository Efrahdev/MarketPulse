"""RVOL on the dashboard (8 Dec 2026): the forming candle and the 15:15-15:30 slot added on 7 Dec 2026.

Before the fix the newest scan of a live day (the forming 15-minute candle) and the 15:15-15:30 slot showed no
RVOL for any stock: the first because a bucket had to hold all 15 minutes, the second because no earlier session
had that slot (cash closed at 15:15 until 6 Dec 2026)."""
from collections import defaultdict
from datetime import date, datetime, time as clock_time
from pathlib import Path
import sys
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.connectors.kite import history
from market_pulse.web.market_view import CLOSE_KEY, Candle, DashboardData, rvol_reference

PAST = [date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1),
        date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)]   # cash closed at 15:15: 24 slots
TODAY = date(2026, 12, 8)                                          # cash closes at 15:30: 25 slots


def bar(slot, minutes=15, volume=1000):
    return Candle(slot, 100.0, 100.0, 101.0, 99.0, volume, None, 100.0 * volume, minutes, True)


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

    def test_a_gap_still_blanks_the_rest_of_the_day(self):
        snaps = board([bar(0), bar(1, minutes=12), bar(2), bar(3)], ist(10, 30))
        self.assertIsNotNone(snaps[0]["rvol"])
        self.assertIsNone(snaps[2]["rvol"])
        self.assertIsNone(snaps[3]["rvol"])

    def test_reference_needs_five_sessions(self):
        volumes = defaultdict(list, {0: [10] * 4})
        self.assertIsNone(rvol_reference(volumes, 0, 15, False))
        volumes[0].append(10)
        self.assertEqual(rvol_reference(volumes, 0, 15, False), 10)
        self.assertAlmostEqual(rvol_reference(volumes, 0, 3, False), 2)
        self.assertIsNone(rvol_reference(volumes, 5, 15, True))
        volumes[CLOSE_KEY] = [50] * 5
        self.assertEqual(rvol_reference(volumes, 5, 15, True), 50)
