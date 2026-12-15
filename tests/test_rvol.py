"""RVOL on the dashboard (8 Dec 2026): the forming candle and the 15:15-15:30 slot added on 7 Dec 2026.

Before the fix the newest scan of a live day (the forming 15-minute candle) and the 15:15-15:30 slot showed no
RVOL for any stock: the first because a bucket had to hold all 15 minutes, the second because no earlier session
had that slot (cash closed at 15:15 until 6 Dec 2026).

15 Dec 2026 (owner's brief): the legacy value is kept wherever it is defined. Only where it is blank because an
earlier bucket of today is missing, short or of unknown volume does a later valid scan get a coverage-matched value
(rvol_recovered): today's observed buckets against the same buckets of earlier sessions in which all of them are
whole. The missing bucket stays blank and OI is not touched."""
from collections import defaultdict
from datetime import date, datetime, time as clock_time
from unittest import mock
from pathlib import Path
import sys
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.connectors.kite import history
from market_pulse.web import market_view
from market_pulse.web.market_view import CLOSE_KEY, Candle, DashboardData, rvol_recovered, rvol_reference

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

    def test_a_short_bucket_stays_blank_and_later_scans_are_recovered(self):
        # before 15 Dec 2026 a short bucket at 09:30 blanked RVOL for the rest of the day while OI carried on
        snaps = board([bar(0), bar(1, minutes=12), bar(2, volume=2000), bar(3)], ist(10, 30))
        self.assertAlmostEqual(snaps[0]["rvol"], 100.0)
        self.assertIsNone(snaps[1]["rvol"])
        self.assertAlmostEqual(snaps[2]["rvol"], 100 * (1000 + 2000) / 2000)
        self.assertAlmostEqual(snaps[3]["rvol"], 100 * (1000 + 2000 + 1000) / 3000)
        # cumulative volume and VWAP still need every minute from 09:15: unchanged, blank after the gap
        self.assertIsNone(snaps[3]["volume"])
        self.assertIsNone(snaps[3]["vwap"])

    def test_an_uncounted_volume_stays_blank(self):
        snaps = board([bar(0), bar(1), bar(2, volume=None), bar(3), bar(4)], ist(10, 45))
        self.assertIsNone(snaps[2]["rvol"])
        for s in (0, 1, 3, 4):
            self.assertAlmostEqual(snaps[s]["rvol"], 100.0)

    def test_reference_needs_five_sessions(self):
        volumes = defaultdict(list, {0: [10] * 4})
        self.assertIsNone(rvol_reference(volumes, 0, 15, False))
        volumes[0].append(10)
        self.assertEqual(rvol_reference(volumes, 0, 15, False), 10)
        self.assertAlmostEqual(rvol_reference(volumes, 0, 3, False), 2)
        self.assertIsNone(rvol_reference(volumes, 5, 15, True))
        volumes[CLOSE_KEY] = [50] * 5
        self.assertEqual(rvol_reference(volumes, 5, 15, True), 50)


# Mixed reference history (owner's repro, 15 Dec 2026): five earlier sessions whole in 09:15-09:45 with 100 and
# 100, five with 09:15-09:30 missing and 300 in 09:30-09:45. Slot 2 differs too (1000 against 2000), so a per-slot
# reference and a coverage-matched one give different values.
FULL_DAYS = [date(2026, 11, 18), date(2026, 11, 19), date(2026, 11, 20), date(2026, 11, 23), date(2026, 11, 24)]
GAP_DAYS = PAST[3:]
MIXED_PAST = [*FULL_DAYS, *GAP_DAYS]


def full_day():
    return [bar(0, volume=100), bar(1, volume=100), *(bar(s) for s in range(2, 24))]


def gap_day():
    return [bar(1, volume=300), bar(2, volume=2000), *(bar(s) for s in range(3, 24))]


def futures(day, slots):
    """Two futures legs with OI rising by slot, so OI, OI % and delta are defined for every bucket."""
    base = 1_000_000 + 1000 * (day - FULL_DAYS[0]).days
    return [Candle(s, 100.0, 100.0, 101.0, 99.0, 500, base + 100 * s, 50_000.0, 15, True) for s in slots]


CONTRACTS = [("NFO:SBIN26NOVFUT", history.monthly_expiry(2026, 11)), ("NFO:SBIN26DECFUT", history.monthly_expiry(2026, 12)),
             ("NFO:SBIN27JANFUT", history.monthly_expiry(2027, 1))]


def mixed(today_bars, now, days=None, day=TODAY, compact=True, with_futures=False):
    data = DashboardData.__new__(DashboardData)
    data.day, data.now, data.slot = day, now, None
    data.include_open_slot, data.compact_history = True, compact
    data.delivery, data.eod = {}, defaultdict(dict)
    data.candles, data.yardsticks, data.intraday, data.points = defaultdict(dict), defaultdict(dict), {}, {}
    data.rolls, data.past_states, data.cycle_start = set(), {}, MIXED_PAST[0]
    data.days = days or [*MIXED_PAST, TODAY]
    buckets = {("NSE:SBIN", d): full_day() for d in FULL_DAYS}
    buckets.update({("NSE:SBIN", d): gap_day() for d in GAP_DAYS})
    buckets["NSE:SBIN", TODAY] = today_bars
    contracts = CONTRACTS if with_futures else []
    if with_futures:
        for d in data.days:
            for key in market_view.daily_contracts(d, contracts):
                if key:
                    buckets[key, d] = futures(d, range(25 if d >= TODAY else 24))
    data.fill_stock({"symbol": "SBIN", "cash": "NSE:SBIN"}, buckets, contracts)
    return data


class MixedHistoryTests(TestCase):
    def test_mixed_history_keeps_the_legacy_value(self):
        # complete-prefix (legacy) denominator at 09:45: only the five sessions whole from 09:15, 100 + 100 = 200.
        # A per-slot denominator would be 100 + mean(100 x5, 300 x5) = 300 and give 66.67.
        snaps = mixed([bar(0, volume=100), bar(1, volume=100), bar(2)], ist(10, 0)).intraday["SBIN", TODAY]
        self.assertAlmostEqual(snaps[0]["rvol"], 100.0)
        self.assertAlmostEqual(snaps[1]["rvol"], 100.0)
        self.assertAlmostEqual(snaps[2]["rvol"], 100 * 1200 / 1200)

    def test_legacy_values_are_byte_identical_wherever_defined(self):
        # every scan whose legacy value is defined keeps it exactly (the legacy path is the code before this brief)
        for today in ([bar(0, volume=100), bar(1, volume=100), bar(2), bar(3, minutes=4, volume=300)],
                      [bar(0, volume=100), bar(1, volume=170), bar(2, volume=900), bar(3)],
                      [bar(0, volume=100), bar(1, volume=None), bar(2), bar(3)]):
            new = mixed(today, ist(10, 15)).intraday["SBIN", TODAY]
            with mock.patch.object(market_view, "rvol_recovered", return_value=None):
                old = mixed(today, ist(10, 15)).intraday["SBIN", TODAY]
            for s, snap in old.items():
                if snap["rvol"] is not None:
                    self.assertEqual(new[s]["rvol"], snap["rvol"])

    def test_gap_recovery_is_coverage_matched(self):
        # 09:30 uncounted today, 09:45 whole, 09:45-10:00 forming with 5 minutes
        snaps = mixed([bar(0, volume=100), bar(1, volume=None), bar(2), bar(3, minutes=5, volume=500)],
                      ist(10, 5)).intraday["SBIN", TODAY]
        self.assertAlmostEqual(snaps[0]["rvol"], 100.0)            # legacy
        self.assertIsNone(snaps[1]["rvol"])                         # the missing bucket stays blank
        # only the five sessions whole in 09:15 and 09:45 qualify: 100 + 1000 (a per-slot mean would use 1500)
        self.assertAlmostEqual(snaps[2]["rvol"], 100 * (100 + 1000) / (100 + 1000))
        self.assertAlmostEqual(snaps[3]["rvol"], 100 * (100 + 1000 + 500) / (100 + 1000 + 1000 * 5 / 15))

    def test_gap_at_the_open_uses_every_session_that_covers_the_observed_buckets(self):
        snaps = mixed([bar(1, volume=300), bar(2)], ist(9, 50)).intraday["SBIN", TODAY]
        self.assertNotIn(0, snaps)
        self.assertAlmostEqual(snaps[1]["rvol"], 100 * 300 / 200)                       # all ten sessions
        self.assertAlmostEqual(snaps[2]["rvol"], 100 * 1300 / ((1100 + 2300) / 2))      # same ten, same buckets

    def test_recovery_needs_five_matching_sessions(self):
        self.assertIsNone(rvol_recovered([(1, 2, 3)] * 4, {0: 1}, 2, 15))
        self.assertEqual(rvol_recovered([(1, 2, 3)] * 5, {0: 1}, 2, 15), 4)
        self.assertIsNone(rvol_recovered([(1, None, 3)] * 9, {1: 1}, 2, 15))
        self.assertAlmostEqual(rvol_recovered([(1, 2, 3)] * 5, {0: 1}, 2, 5), 2)

    def test_recovery_reads_no_later_data(self):
        today = [bar(0, volume=100), bar(1, minutes=11), bar(2, volume=1500), bar(3), bar(4)]
        full = mixed(today, ist(10, 30)).intraday["SBIN", TODAY]
        # today's own volume never enters the reference: RVOL moves in proportion to it
        heavier = mixed([*today[:2], bar(2, volume=4500), *today[3:]], ist(10, 30)).intraday["SBIN", TODAY]
        self.assertAlmostEqual(heavier[2]["rvol"], 100 * (100 + 4500) / (100 + 1000))
        self.assertAlmostEqual(full[2]["rvol"], 100 * (100 + 1500) / (100 + 1000))
        # later buckets of the day do not change an earlier scan
        cut = mixed(today[:3], ist(9, 45)).intraday["SBIN", TODAY]
        self.assertEqual(cut[2]["rvol"], full[2]["rvol"])
        # a later session does not change an earlier session's values
        last = GAP_DAYS[-1]
        alone = mixed(today, ist(10, 30), days=[*MIXED_PAST], day=last, compact=False).intraday["SBIN", last]
        later = mixed(today, ist(10, 30), compact=False).intraday["SBIN", last]
        self.assertTrue(any(s["rvol"] is not None for s in alone.values()))
        self.assertEqual({k: s["rvol"] for k, s in alone.items()}, {k: s["rvol"] for k, s in later.items()})

    def test_oi_and_every_other_field_match_the_legacy_build(self):
        # recovery off reproduces the code before this brief; only rvol may differ, and only where it was blank
        for today in ([bar(0, volume=100), bar(1, volume=None), bar(2), bar(3)],
                      [bar(1, volume=300), bar(2), bar(3, minutes=6, volume=400)],
                      [bar(0, volume=100), bar(1, volume=100), bar(2)]):
            new = mixed(today, ist(10, 30), with_futures=True)
            with mock.patch.object(market_view, "rvol_recovered", return_value=None):
                old = mixed(today, ist(10, 30), with_futures=True)
            snaps_new, snaps_old = new.intraday["SBIN", TODAY], old.intraday["SBIN", TODAY]
            self.assertEqual(snaps_new.keys(), snaps_old.keys())
            self.assertTrue(any(s["oi"] is not None and s["doi"] is not None for s in snaps_new.values()))
            for s in snaps_old:
                for field in ("oi", "oiPct", "doi"):
                    self.assertEqual(snaps_new[s][field], snaps_old[s][field])
                a, b = dict(snaps_new[s]), dict(snaps_old[s])
                if b["rvol"] is not None:
                    self.assertEqual(a["rvol"], b["rvol"])
                a.pop("rvol"), b.pop("rvol")
                self.assertEqual(a, b)
            self.assertEqual(new.candles, old.candles)
            self.assertEqual(new.points, old.points)
